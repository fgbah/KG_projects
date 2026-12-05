"""Writes the JSON files the website reads. This is the only interface between
ingestion and the site (see README, "Data contract").

Files are written atomically and meta.json last, so a visitor never sees a
freshness stamp for data that has not landed yet.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from .config import Config
from .util import iso, utcnow

SCHEMA = 1


def _atomic_write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def build_matches(conn: sqlite3.Connection) -> list[dict]:
    reports: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT * FROM award_reports WHERE active=1 ORDER BY tier, source_name"):
        reports.setdefault(r["match_id"], []).append({
            "player": r["player"], "team": r["team"], "award_name": r["award_name"],
            "source": r["source_name"], "tier": r["tier"], "url": r["url"],
            "retrieved_at": r["retrieved_at"],
        })
    ratings: dict[str, list[dict]] = {}
    for r in conn.execute(
            "SELECT * FROM player_ratings ORDER BY source_name, player, rating DESC"):
        ratings.setdefault(r["match_id"], []).append({
            "source_id": r["source_id"], "source": r["source_name"],
            "player": r["player"], "player_key": r["player_key"], "team": r["team"],
            "rating": r["rating"], "scale_min": r["scale_min"], "scale_max": r["scale_max"],
            "minutes": r["minutes"], "url": r["url"], "source_logo_url": r["source_logo_url"],
            "retrieved_at": r["retrieved_at"],
        })
    changes: dict[str, list[dict]] = {}
    for h in conn.execute("SELECT * FROM match_history ORDER BY changed_at"):
        changes.setdefault(h["match_id"], []).append(
            {"at": h["changed_at"], "what": f"match {h['field']}", "old": h["old"], "new": h["new"]})
    for h in conn.execute(
            """SELECT h.*, r.match_id, r.source_name FROM report_history h
               JOIN award_reports r ON r.id=h.report_id ORDER BY h.changed_at"""):
        changes.setdefault(h["match_id"], []).append(
            {"at": h["changed_at"], "what": f"{h['source_name']} report {h['field']}",
             "old": h["old"], "new": h["new"], "reason": h["reason"]})
    out = []
    rows = conn.execute(
        """SELECT m.*, res.status AS rstatus, res.player AS rplayer, res.player_slug, res.team AS rteam,
                  res.award_name AS raward, res.verified_by, res.conflicts, res.note AS rnote
           FROM matches m LEFT JOIN resolutions res ON res.match_id = m.id
           ORDER BY m.match_date DESC, m.id""").fetchall()
    for m in rows:
        out.append({
            "id": m["id"], "competition": m["competition_id"], "season": m["season"],
            "date": m["match_date"], "kickoff": m["kickoff_utc"],
            "home": m["home"], "away": m["away"], "home_score": m["home_score"],
            "away_score": m["away_score"], "score_detail": m["score_detail"], "status": m["status"],
            "demo": bool(m["is_demo"]), "updated_at": m["updated_at"], "fixture_source": m["fixture_source"],
            "award": {
                "status": m["rstatus"] or "none", "player": m["rplayer"], "slug": m["player_slug"],
                "team": m["rteam"], "award_name": m["raward"],
                "verified_by": json.loads(m["verified_by"] or "[]"), "note": m["rnote"] or "",
            },
            "reports": reports.get(m["id"], []),
            "ratings": ratings.get(m["id"], []),
            "conflicts": json.loads(m["conflicts"] or "[]"),
            "changes": changes.get(m["id"], [])[-10:],
        })
    return out


def build_meta(conn: sqlite3.Connection, cfg: Config, n_matches: int, demo_count: int, now=None) -> dict:
    now = now or utcnow()
    last_ok = conn.execute(
        """SELECT finished_at, trigger FROM runs WHERE status='ok' AND finished_at IS NOT NULL
           ORDER BY finished_at DESC LIMIT 1""").fetchone()
    last_run = conn.execute("SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1").fetchone()
    states = {r["source_id"]: r for r in conn.execute("SELECT * FROM source_state")}
    sources = []
    for s in cfg.sources:
        st = states.get(s["id"])
        sources.append({
            "id": s["id"], "role": s["role"], "tier": s["tier"], "enabled": bool(s.get("enabled")),
            "last_success": st["last_success"] if st else None,
            "last_error": (st["last_error"] or "")[:200] if st and st["last_error"] else None,
            "consecutive_failures": st["consecutive_failures"] if st else 0,
        })
    issues = [
        {"at": e["at"], "level": e["level"], "source": e["source_id"], "message": e["message"][:240]}
        for e in conn.execute(
            "SELECT * FROM event_log WHERE level IN ('warn','error') ORDER BY id DESC LIMIT 15")
    ]
    mode = "demo" if demo_count and demo_count == n_matches else ("mixed" if demo_count else "live")
    return {
        "schema": SCHEMA,
        "generated_at": iso(now),
        "mode": mode,
        "last_success": last_ok["finished_at"] if last_ok else None,
        "last_run": ({"finished_at": last_run["finished_at"], "status": last_run["status"],
                      "trigger": last_run["trigger"]} if last_run else None),
        "stale_after_hours": cfg.settings["stale_after_hours"],
        "sources": sources,
        "recent_issues": issues,
        "counts": {"matches": n_matches, "demo_matches": demo_count},
        "verification_rules": {"single_source_max_tier": cfg.verification["single_source_max_tier"]},
    }


def export_site_data(conn: sqlite3.Connection, cfg: Config, out_dir: str | Path, now=None) -> dict:
    out = Path(out_dir)
    comps = [dict(r) for r in conn.execute("SELECT * FROM competitions ORDER BY gender, kind, name")]
    by_cfg = {c["id"]: c for c in cfg.competitions}
    for c in comps:
        c["enabled"] = bool(c["enabled"])
        c["providers"] = sorted((by_cfg.get(c["id"], {}).get("providers") or {}).keys())
    matches = build_matches(conn)
    demo_count = sum(1 for m in matches if m["demo"])
    meta = build_meta(conn, cfg, len(matches), demo_count, now)
    _atomic_write(out / "competitions.json", comps)
    _atomic_write(out / "matches.json", matches)
    _atomic_write(out / "meta.json", meta)
    return meta
