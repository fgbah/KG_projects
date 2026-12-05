"""The collection agent.

A rule-based plan -> act -> observe loop (no LLM involved, so every decision is
reproducible and auditable from the event log):

1. PLAN      Work out which competitions and seasons are in scope for this run.
2. DISCOVER  Ask each fixtures source for matches; upsert them without duplicates
             and record changes (postponed, abandoned, rescheduled, score fixes).
3. FIND      Ask each awards source for reports; attach each report to a fixture
             (competition + teams + date +/-1 day). Reports that match nothing are
             logged as unmatched, never invented into matches (unless the report
             itself carries a score, so a curated row can create a missing fixture).
4. WITHDRAW  Where a source is authoritative and stopped listing a report, retract it.
5. VERIFY    Re-resolve every touched match: verified / unverified / disputed / none.
6. REPORT    Persist source health (with a circuit breaker) and a run summary.

One failing source or competition never stops the others.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .adapters import build_adapter
from .adapters.base import AdapterError, AwardReport, MatchRecord
from .config import Config
from .db import log_event, sync_competitions
from .http import Fetcher, FetchError
from .store import Store
from .util import iso, parse_date, season_label, season_start_year, utcnow

log = logging.getLogger("motm.agent")


class CollectionAgent:
    def __init__(self, conn: sqlite3.Connection, cfg: Config, fetcher: Fetcher | None = None,
                 now=None, trigger: str = "manual"):
        self.conn, self.cfg, self.trigger = conn, cfg, trigger
        self._now = now or utcnow
        self.store = Store(conn, cfg, now=self._now)
        s = cfg.settings
        self.fetcher = fetcher or Fetcher(
            s["user_agent"], timeout=s["http_timeout_seconds"],
            max_retries=s["http_max_retries"], backoff=s["http_backoff_seconds"])
        self.run_id: int | None = None
        self.summary = {
            "matches_new": 0, "matches_changed": 0, "reports_new_or_changed": 0, "reports_withdrawn": 0,
            "unmatched_reports": 0, "rejected_rows": 0, "ratings_new_or_changed": 0,
            "unmatched_ratings": 0, "rating_fixtures": 0,
            "source_failures": 0, "sources_skipped": 0, "competitions": 0,
        }
        self._touched: set[str] = set()
        self._source_ok: dict[str, bool] = {}

    # ---- helpers ---------------------------------------------------------

    def _event(self, level, msg, **kw):
        getattr(log, "warning" if level == "warn" else level if level in ("info", "error") else "info")(msg)
        log_event(self.conn, level, msg, run_id=self.run_id, at=iso(self._now()), **kw)

    def _seasons(self, comp: dict, back: int | None, include_previous_calendar: bool = False) -> list[int]:
        cur = season_start_year(comp, self._now().date())
        n = self.cfg.settings["previous_seasons"] if back is None else back
        if comp["season_style"] == "calendar" and back is None and not include_previous_calendar:
            n = 0
        return [cur - i for i in range(n + 1)]

    def _breaker_open(self, source_id: str) -> str | None:
        row = self.conn.execute("SELECT next_allowed_after FROM source_state WHERE source_id=?",
                                (source_id,)).fetchone()
        if row and row["next_allowed_after"] and row["next_allowed_after"] > iso(self._now()):
            return row["next_allowed_after"]
        return None

    def _source_result(self, source_id: str, ok: bool, error: str | None = None):
        now = iso(self._now())
        st = self.conn.execute("SELECT * FROM source_state WHERE source_id=?", (source_id,)).fetchone()
        fails = 0 if ok else (st["consecutive_failures"] if st else 0) + 1
        s = self.cfg.settings
        nxt = None
        if not ok:
            minutes = min(s["failure_backoff_minutes"] * 2 ** (fails - 1), s["failure_backoff_max_minutes"])
            nxt = iso(self._now() + timedelta(minutes=minutes))
        self.conn.execute(
            """INSERT INTO source_state (source_id, consecutive_failures, last_success, last_error, last_attempt, next_allowed_after)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(source_id) DO UPDATE SET consecutive_failures=excluded.consecutive_failures,
                 last_success=COALESCE(excluded.last_success, source_state.last_success),
                 last_error=excluded.last_error, last_attempt=excluded.last_attempt,
                 next_allowed_after=excluded.next_allowed_after""",
            (source_id, fails, now if ok else None, None if ok else error, now, nxt))
        self.conn.commit()

    # ---- main loop -------------------------------------------------------

    def run(self, only_competitions: list[str] | None = None, seasons_back: int | None = None,
            dry_run: bool = False) -> dict:
        started = iso(self._now())
        cur = self.conn.execute("INSERT INTO runs (started_at, trigger, status) VALUES (?,?, 'running')",
                                (started, self.trigger))
        self.run_id = cur.lastrowid
        self.conn.commit()
        sync_competitions(self.conn, self.cfg.competitions)
        for w in self.cfg.warnings:
            self._event("warn", w)

        comps = [c for c in self.cfg.enabled_competitions()
                 if not only_competitions or c["id"] in only_competitions]
        self.summary["competitions"] = len(comps)
        fixture_sources = [(s, build_adapter(s, self.cfg.settings, self.cfg.root))
                           for s in self.cfg.enabled_sources("fixtures")]
        award_sources = [(s, build_adapter(s, self.cfg.settings, self.cfg.root))
                         for s in self.cfg.enabled_sources("awards")]
        rating_sources = [(s, build_adapter(s, self.cfg.settings, self.cfg.root))
                          for s in self.cfg.enabled_sources("ratings")]
        for s, _ in fixture_sources + award_sources + rating_sources:
            host_interval = s.get("min_interval_seconds")
            if host_interval and s.get("base_url"):
                from urllib.parse import urlsplit
                self.fetcher.set_host_interval(urlsplit(s["base_url"]).netloc, float(host_interval))
            elif host_interval and s.get("url_template"):
                from urllib.parse import urlsplit
                self.fetcher.set_host_interval(urlsplit(s["url_template"]).netloc, float(host_interval))

        # DISCOVER
        for scfg, adapter in fixture_sources:
            self._run_source(scfg, lambda c, y, a=adapter: self._discover(a, c, y, dry_run), comps, seasons_back, dry_run)
        # FIND (+ WITHDRAW)
        for scfg, adapter in award_sources:
            self._run_source(scfg, lambda c, y, a=adapter: self._find_awards(a, c, y, dry_run),
                             comps, seasons_back, dry_run)
        for scfg, adapter in rating_sources:
            if scfg.get("manual_only") and self.trigger == "schedule":
                self._event("info", f"{scfg['id']} skipped on scheduled run (manual-only source)",
                            source_id=scfg["id"])
                continue
            begin_run = getattr(adapter, "begin_run", None)
            if begin_run:
                begin_run(int(scfg.get("max_requests_per_run", 20)))
            self._run_source(scfg, lambda c, y, a=adapter, s=scfg:
                             self._find_ratings(a, c, y, int(s.get("max_requests_per_run", 20)), dry_run),
                             comps, seasons_back, dry_run)
        # VERIFY
        if not dry_run:
            for mid in sorted(self._touched):
                self.store.resolve_match(mid)

        status = "ok" if self.summary["source_failures"] == 0 else "partial"
        if not (fixture_sources or award_sources or rating_sources):
            status = "failed"
        self.summary["status"] = status
        self.summary["dry_run"] = dry_run
        self.conn.execute("UPDATE runs SET finished_at=?, status=?, summary=? WHERE id=?",
                          (iso(self._now()), status, json.dumps(self.summary), self.run_id))
        self.conn.commit()
        self._event("info", f"run finished: {status}", detail=self.summary)
        return self.summary

    def _run_source(self, scfg: dict, work, comps, seasons_back, dry_run):
        sid = scfg["id"]
        until = self._breaker_open(sid)
        if until:
            self.summary["sources_skipped"] += 1
            self._event("warn", f"source {sid} skipped: backing off until {until} after repeated failures",
                        source_id=sid)
            return
        failures: list[str] = []
        attempted = 0
        include_previous_calendar = bool(scfg.get("include_previous_calendar", scfg.get("role") == "ratings"))
        for comp in comps:
            adapter_supports = True
            for y in self._seasons(comp, seasons_back, include_previous_calendar):
                try:
                    attempted += 1
                    res = work(comp, y)
                    if res is False:      # adapter does not cover this competition
                        adapter_supports = False
                        attempted -= 1
                        break
                except (AdapterError, FetchError) as exc:
                    failures.append(f"{comp['id']} {y}: {exc}")
                    self._event("error", f"{sid} failed for {comp['id']} {y}: {exc}",
                                source_id=sid, competition_id=comp["id"])
                except Exception as exc:  # noqa: BLE001 - one bad payload must not stop the run
                    failures.append(f"{comp['id']} {y}: unexpected {type(exc).__name__}: {exc}")
                    self._event("error", f"{sid} crashed for {comp['id']} {y}: {type(exc).__name__}: {exc}",
                                source_id=sid, competition_id=comp["id"])
            if not adapter_supports:
                self._event("info", f"{sid} does not cover {comp['id']}; skipped",
                            source_id=sid, competition_id=comp["id"])
        if not dry_run:
            self._source_result(sid, ok=not failures, error="; ".join(failures)[:500] if failures else None)
        if failures:
            self.summary["source_failures"] += 1
        self._source_ok[sid] = not failures

    def _discover(self, adapter, comp, season_start, dry_run=False):
        if not adapter.supports(comp):
            return False
        recs = adapter.fetch_matches(comp, season_start, self.fetcher)
        if dry_run:
            self._event("info", f"[dry run] {adapter.id}: {comp['id']} {season_start}: {len(recs)} fixtures",
                        source_id=adapter.id, competition_id=comp["id"])
            return True
        new = changed = 0
        for rec in recs:
            res = self.store.upsert_match(rec)
            new += res.created
            changed += (res.changed and not res.created)
            if res.created or res.changed:
                self._touched.add(res.match_id)
        self.summary["matches_new"] += new
        self.summary["matches_changed"] += changed
        self._event("info", f"{adapter.id}: {comp['id']} {season_start}: {len(recs)} fixtures "
                            f"({new} new, {changed} changed)", source_id=adapter.id, competition_id=comp["id"])
        return True

    def _find_awards(self, adapter, comp, season_start, dry_run):
        if not adapter.supports(comp):
            return False
        reports = adapter.fetch_reports(comp, season_start, self.fetcher)
        rejected = getattr(adapter, "rejected", [])
        for line in rejected:
            self._event("warn", f"{adapter.id}: rejected row {line}", source_id=adapter.id,
                        competition_id=comp["id"])
        self.summary["rejected_rows"] += len(rejected)
        if dry_run:
            self._event("info", f"[dry run] {adapter.id}: {comp['id']} {season_start}: {len(reports)} reports",
                        source_id=adapter.id, competition_id=comp["id"])
            return True
        keep: set[tuple[str, str]] = set()
        applied = unmatched = 0
        for rep in reports:
            if rep.season_start is not None and rep.season_start != season_start:
                continue  # the row says it belongs to another season's pass
            on = parse_date(rep.date)
            if rep.season_start is None and season_start_year(comp, on) != season_start:
                continue  # belongs to the other season in this competition's window
            mid = self.store.find_match(comp["id"], season_start, rep.home, rep.away, on)
            if mid is None and rep.home_score is not None and rep.away_score is not None:
                res = self.store.upsert_match(MatchRecord(
                    provider=rep.source_id, ref=None, competition_id=comp["id"],
                    season=season_label(comp, season_start), season_start=season_start, date=rep.date,
                    kickoff_utc=None, home=rep.home, away=rep.away, home_score=rep.home_score,
                    away_score=rep.away_score, status="finished"))
                mid = res.match_id
                self.summary["matches_new"] += res.created
            if mid is None:
                unmatched += 1
                self._event("warn", f"unmatched report: {comp['id']} {rep.date} {rep.home} v {rep.away} "
                                    f"({rep.player}, {rep.source_name}) - no fixture found; add a team alias "
                                    f"or wait for the fixture feed", source_id=adapter.id,
                            competition_id=comp["id"])
                continue
            keep.add((mid, rep.source_name))
            if self.store.upsert_report(mid, rep):
                applied += 1
                self._touched.add(mid)
        self.summary["reports_new_or_changed"] += applied
        self.summary["unmatched_reports"] += unmatched
        if adapter.authoritative:
            withdrawn = self.store.withdraw_missing(adapter.id, comp["id"], season_start, keep)
            self.summary["reports_withdrawn"] += len(withdrawn)
            self._touched.update(withdrawn)
            if withdrawn:
                self._event("info", f"{adapter.id}: withdrew {len(withdrawn)} report(s) no longer in source",
                            source_id=adapter.id, competition_id=comp["id"])
        self._event("info", f"{adapter.id}: {comp['id']} {season_start}: {len(reports)} reports "
                            f"({applied} new/changed, {unmatched} unmatched)",
                    source_id=adapter.id, competition_id=comp["id"])
        return True

    def _find_ratings(self, adapter, comp, season_start, request_budget, dry_run):
        if not adapter.supports(comp):
            return False
        batch = adapter.fetch_ratings(
            comp, season_start, self.fetcher,
            known_fixture_ids=self.store.rating_fixture_ids(adapter.id),
            request_budget=request_budget,
        )
        rejected = getattr(adapter, "rejected", [])
        for line in rejected:
            self._event("warn", f"{adapter.id}: rejected rating row {line}", source_id=adapter.id,
                        competition_id=comp["id"])
        self.summary["rejected_rows"] += len(rejected)
        self.summary["rating_fixtures"] += len(batch.fetched_fixture_ids)
        if dry_run:
            self._event("info", f"[dry run] {adapter.id}: {comp['id']} {season_start}: "
                                f"{len(batch.ratings)} player ratings from "
                                f"{len(batch.fetched_fixture_ids)} fixtures",
                        source_id=adapter.id, competition_id=comp["id"])
            return True

        for rec in batch.fixtures:
            self.store.upsert_match(rec)
        applied = unmatched = 0
        for rating in batch.ratings:
            if rating.season_start is not None and rating.season_start != season_start:
                continue
            on = parse_date(rating.date)
            if rating.season_start is None and season_start_year(comp, on) != season_start:
                continue
            mid = self.store.find_match(comp["id"], season_start, rating.home, rating.away, on)
            if mid is None:
                unmatched += 1
                self._event("warn", f"unmatched rating: {comp['id']} {rating.date} "
                                    f"{rating.home} v {rating.away} ({rating.player}, {rating.source_name})",
                            source_id=adapter.id, competition_id=comp["id"])
                continue
            applied += self.store.upsert_player_rating(mid, rating)
        for fixture_id in batch.fetched_fixture_ids:
            self.store.mark_rating_fetched(adapter.id, fixture_id)
        self.summary["ratings_new_or_changed"] += applied
        self.summary["unmatched_ratings"] += unmatched
        self._event("info", f"{adapter.id}: {comp['id']} {season_start}: {len(batch.ratings)} ratings "
                            f"({applied} new/changed, {unmatched} unmatched; "
                            f"{len(batch.fetched_fixture_ids)} fixtures checked)",
                    source_id=adapter.id, competition_id=comp["id"])
        return True
