"""Write-side operations on the database: dedup'd match upserts, report upserts,
history/audit records, and (re)resolving a match's award."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Config
from .adapters.base import AwardReport, MatchRecord, PlayerRating
from .util import is_http_url, iso, norm_text, parse_date, utcnow
from .verify import Override, Report, resolve

OPEN_STATUSES = ("scheduled", "postponed")


@dataclass
class UpsertResult:
    match_id: str
    created: bool
    changed: bool


class Store:
    def __init__(self, conn: sqlite3.Connection, cfg: Config, now=None):
        self.conn = conn
        self.cfg = cfg
        self._now = now or utcnow

    def now_iso(self) -> str:
        return iso(self._now())

    # ---- matches ---------------------------------------------------------

    def find_match(self, comp_id: str, season_start: int | None, home: str, away: str,
                   on: date | None, tolerance_days: int = 1, include_open: bool = True) -> str | None:
        """Locate an existing match by competition + teams (+ date within tolerance).

        Fixtures that are still scheduled/postponed match regardless of date, because
        rescheduling moves the date but not the match."""
        hn, an = self.cfg.aliases.team(home), self.cfg.aliases.team(away)
        sql = ("SELECT id, match_date, status FROM matches WHERE competition_id=? "
               "AND home_norm=? AND away_norm=?")
        args: list = [comp_id, hn, an]
        if season_start is not None:
            sql += " AND season_start=?"
            args.append(season_start)
        rows = self.conn.execute(sql, args).fetchall()
        best, best_gap = None, None
        for r in rows:
            if r["match_date"] and on:
                gap = abs((date.fromisoformat(r["match_date"]) - on).days)
                if gap <= tolerance_days and (best_gap is None or gap < best_gap):
                    best, best_gap = r["id"], gap
        if best:
            return best
        if include_open:
            open_rows = [r for r in rows if r["status"] in OPEN_STATUSES]
            if len(open_rows) == 1:
                return open_rows[0]["id"]
        return None

    def _new_id(self, rec: MatchRecord, hn: str, an: str) -> str:
        base = hashlib.sha1(f"{rec.competition_id}|{rec.season_start}|{hn}|{an}|{rec.date}".encode()).hexdigest()[:10]
        mid, n = f"m{base}", 1
        while self.conn.execute("SELECT 1 FROM matches WHERE id=?", (mid,)).fetchone():
            n += 1
            mid = f"m{base}{n}"
        return mid

    def upsert_match(self, rec: MatchRecord, demo: bool = False) -> UpsertResult:
        now = self.now_iso()
        hn, an = self.cfg.aliases.team(rec.home), self.cfg.aliases.team(rec.away)
        mid = None
        if rec.ref:
            row = self.conn.execute("SELECT match_id FROM match_refs WHERE provider=? AND ref=?",
                                    (rec.provider, rec.ref)).fetchone()
            mid = row["match_id"] if row else None
        if mid is None:
            on = parse_date(rec.date) if rec.date else None
            mid = self.find_match(rec.competition_id, rec.season_start, rec.home, rec.away, on)
        if mid is None:
            mid = self._new_id(rec, hn, an)
            self.conn.execute(
                """INSERT INTO matches (id, competition_id, season, season_start, match_date, kickoff_utc,
                   home, away, home_norm, away_norm, home_score, away_score, score_detail, status,
                   fixture_source, is_demo, first_seen, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (mid, rec.competition_id, rec.season, rec.season_start, rec.date, rec.kickoff_utc,
                 rec.home, rec.away, hn, an, rec.home_score, rec.away_score, rec.score_detail,
                 rec.status, rec.provider, 1 if demo else 0, now, now))
            created, changed = True, True
        else:
            old = self.conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
            new_vals = {
                "match_date": rec.date, "kickoff_utc": rec.kickoff_utc, "home_score": rec.home_score,
                "away_score": rec.away_score, "score_detail": rec.score_detail, "status": rec.status,
            }
            diffs = {k: (old[k], v) for k, v in new_vals.items() if old[k] != v}
            # A fixture feed that has no date or score must not erase what we already know.
            for k in ("match_date", "kickoff_utc", "home_score", "away_score"):
                if k in diffs and diffs[k][1] is None:
                    del diffs[k]
            created, changed = False, bool(diffs)
            if diffs:
                sets = ", ".join(f"{k}=?" for k in diffs) + ", updated_at=?"
                self.conn.execute(f"UPDATE matches SET {sets} WHERE id=?",
                                  [v[1] for v in diffs.values()] + [now, mid])
                for k, (o, n) in diffs.items():
                    self.conn.execute(
                        "INSERT INTO match_history (match_id, changed_at, field, old, new) VALUES (?,?,?,?,?)",
                        (mid, now, k, None if o is None else str(o), None if n is None else str(n)))
        if rec.ref:
            self.conn.execute("INSERT OR IGNORE INTO match_refs (provider, ref, match_id) VALUES (?,?,?)",
                              (rec.provider, rec.ref, mid))
        self.conn.commit()
        return UpsertResult(mid, created, changed)

    # ---- award reports ---------------------------------------------------

    def upsert_report(self, match_id: str, rep: AwardReport) -> bool:
        """Insert or update one source's report. Returns True if anything changed."""
        if not is_http_url(rep.url):
            raise ValueError("award report needs an http(s) source URL")
        now = self.now_iso()
        row = self.conn.execute(
            "SELECT * FROM award_reports WHERE match_id=? AND source_id=? AND source_name=?",
            (match_id, rep.source_id, rep.source_name)).fetchone()
        if row is None:
            self.conn.execute(
                """INSERT INTO award_reports (match_id, source_id, source_name, tier, player, team,
                   award_name, url, retrieved_at, active) VALUES (?,?,?,?,?,?,?,?,?,1)""",
                (match_id, rep.source_id, rep.source_name, rep.tier, rep.player, rep.team,
                 rep.award_name, rep.url, now))
            self.conn.commit()
            return True
        changes = {}
        for k, v in (("player", rep.player), ("team", rep.team), ("award_name", rep.award_name),
                     ("url", rep.url), ("tier", rep.tier)):
            if row[k] != v:
                changes[k] = (row[k], v)
        reactivated = not row["active"]
        if reactivated:
            changes["active"] = (0, 1)
        # Always refresh the retrieval timestamp: it records when we last saw this claim.
        self.conn.execute(
            "UPDATE award_reports SET player=?, team=?, award_name=?, url=?, tier=?, retrieved_at=?, active=1 WHERE id=?",
            (rep.player, rep.team, rep.award_name, rep.url, rep.tier, now, row["id"]))
        for k, (o, n) in changes.items():
            self.conn.execute(
                "INSERT INTO report_history (report_id, changed_at, field, old, new, reason) VALUES (?,?,?,?,?,?)",
                (row["id"], now, k, None if o is None else str(o), None if n is None else str(n),
                 "source updated its report" if k != "active" else "source reported it again"))
        self.conn.commit()
        return bool(changes)

    def upsert_player_rating(self, match_id: str, rec: PlayerRating) -> bool:
        """Insert/update a source-specific rating without merging provider scales."""
        if not is_http_url(rec.url):
            raise ValueError("a player rating needs an http(s) source URL")
        if not rec.player.strip() or rec.scale_max <= rec.scale_min:
            raise ValueError("a player rating needs a player and a valid scale")
        if not rec.scale_min <= rec.rating <= rec.scale_max:
            raise ValueError("player rating is outside its declared scale")
        if not self.conn.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise KeyError(f"unknown match {match_id}")
        player_key = (rec.provider_player_id or norm_text(rec.player)).strip()
        now = self.now_iso()
        row = self.conn.execute(
            "SELECT * FROM player_ratings WHERE match_id=? AND source_id=? AND source_name=? AND player_key=?",
            (match_id, rec.source_id, rec.source_name, player_key),
        ).fetchone()
        values = (rec.provider_player_id, rec.player, rec.team, rec.rating, rec.scale_min,
                  rec.scale_max, rec.minutes, rec.url, rec.source_logo_url, now)
        if row is None:
            self.conn.execute(
                """INSERT INTO player_ratings
                   (match_id, source_id, source_name, player_key, provider_player_id, player, team,
                    rating, scale_min, scale_max, minutes, url, source_logo_url, retrieved_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (match_id, rec.source_id, rec.source_name, player_key, *values),
            )
            self.conn.commit()
            return True
        self.conn.execute(
            """UPDATE player_ratings SET provider_player_id=?, player=?, team=?, rating=?, scale_min=?,
               scale_max=?, minutes=?, url=?, source_logo_url=?, retrieved_at=? WHERE id=?""",
            (*values, row["id"]),
        )
        self.conn.commit()
        return any(row[k] != v for k, v in zip(
            ("provider_player_id", "player", "team", "rating", "scale_min", "scale_max", "minutes", "url", "source_logo_url"),
            values[:-1],
        ))

    def rating_fixture_ids(self, source_id: str) -> set[str]:
        return {r["provider_fixture_id"] for r in self.conn.execute(
            "SELECT provider_fixture_id FROM rating_fetches WHERE source_id=?", (source_id,))}

    def mark_rating_fetched(self, source_id: str, provider_fixture_id: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO rating_fetches (source_id, provider_fixture_id, fetched_at) VALUES (?,?,?)",
            (source_id, provider_fixture_id, self.now_iso()),
        )
        self.conn.commit()

    def withdraw_missing(self, source_id: str, comp_id: str, season_start: int,
                         keep: set[tuple[str, str]]) -> list[str]:
        """Deactivate reports a (fully-fetched, authoritative) source no longer contains.
        ``keep`` holds (match_id, source_name) pairs seen in this fetch. Returns affected match ids."""
        now = self.now_iso()
        rows = self.conn.execute(
            """SELECT r.id, r.match_id, r.source_name FROM award_reports r JOIN matches m ON m.id=r.match_id
               WHERE r.source_id=? AND r.active=1 AND m.competition_id=? AND m.season_start=?""",
            (source_id, comp_id, season_start)).fetchall()
        affected = []
        for r in rows:
            if (r["match_id"], r["source_name"]) not in keep:
                self.conn.execute("UPDATE award_reports SET active=0 WHERE id=?", (r["id"],))
                self.conn.execute(
                    "INSERT INTO report_history (report_id, changed_at, field, old, new, reason) VALUES (?,?,?,?,?,?)",
                    (r["id"], now, "active", "1", "0", "withdrawn: no longer in source"))
                affected.append(r["match_id"])
        self.conn.commit()
        return affected

    # ---- corrections -----------------------------------------------------

    def set_override(self, match_id: str, player: str, source_url: str, note: str,
                     team: str | None = None, award_name: str | None = None, by: str = "cli") -> None:
        if not is_http_url(source_url):
            raise ValueError("a correction needs an http(s) source URL")
        if not note.strip():
            raise ValueError("a correction needs a note explaining it")
        if not self.conn.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise KeyError(f"unknown match {match_id}")
        self.conn.execute(
            """INSERT INTO overrides (match_id, player, team, award_name, source_url, note, created_at, created_by)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(match_id) DO UPDATE SET player=excluded.player, team=excluded.team,
                 award_name=excluded.award_name, source_url=excluded.source_url, note=excluded.note,
                 created_at=excluded.created_at, created_by=excluded.created_by""",
            (match_id, player, team, award_name, source_url, note, self.now_iso(), by))
        self.conn.commit()
        self.resolve_match(match_id)

    def clear_override(self, match_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM overrides WHERE match_id=?", (match_id,))
        self.conn.commit()
        if cur.rowcount:
            self.resolve_match(match_id)
        return bool(cur.rowcount)

    # ---- resolution ------------------------------------------------------

    def resolve_match(self, match_id: str) -> str:
        m = self.conn.execute("SELECT status FROM matches WHERE id=?", (match_id,)).fetchone()
        rows = self.conn.execute(
            "SELECT * FROM award_reports WHERE match_id=? AND active=1 ORDER BY tier, source_name", (match_id,)
        ).fetchall()
        reports = [Report(r["source_id"], r["source_name"], r["tier"], r["player"], r["award_name"],
                          r["url"], r["team"], r["retrieved_at"]) for r in rows]
        ov = self.conn.execute("SELECT * FROM overrides WHERE match_id=?", (match_id,)).fetchone()
        override = Override(ov["player"], ov["source_url"], ov["note"], ov["team"], ov["award_name"]) if ov else None
        res = resolve(m["status"], reports, override, self.cfg.aliases,
                      int(self.cfg.verification["single_source_max_tier"]))
        self.conn.execute(
            """INSERT INTO resolutions (match_id, status, player, player_slug, team, award_name, verified_by,
                 conflicts, note, resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(match_id) DO UPDATE SET status=excluded.status, player=excluded.player,
                 player_slug=excluded.player_slug, team=excluded.team, award_name=excluded.award_name,
                 verified_by=excluded.verified_by, conflicts=excluded.conflicts, note=excluded.note,
                 resolved_at=excluded.resolved_at""",
            (match_id, res.status, res.player, res.player_slug, res.team, res.award_name,
             json.dumps(res.verified_by), json.dumps(res.conflicts), res.note, self.now_iso()))
        self.conn.commit()
        return res.status

    def resolve_all(self) -> int:
        ids = [r["id"] for r in self.conn.execute("SELECT id FROM matches")]
        for mid in ids:
            self.resolve_match(mid)
        return len(ids)
