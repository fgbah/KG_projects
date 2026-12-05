"""Command line: python -m ingest <command>"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import sys
from pathlib import Path

from .agent import CollectionAgent
from .config import ROOT, ConfigError, load_config
from .db import connect, sync_competitions
from .export import export_site_data
from .store import Store

DEFAULT_DB = os.environ.get("MOTM_DB", str(ROOT / "var" / "motm.sqlite"))
DEFAULT_OUT = os.environ.get("MOTM_OUT", str(ROOT / "web" / "data"))


def _lock(db_path: str):
    """One writer at a time (cron + manual run, or overlapping schedules)."""
    lock_path = Path(db_path).with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another update is already running; exiting", file=sys.stderr)
        sys.exit(75)
    return fh


def cmd_check_config(args, cfg):
    comps = cfg.enabled_competitions()
    print(f"{len(comps)} enabled competitions, {len(cfg.competitions) - len(comps)} disabled")
    for c in cfg.competitions:
        print(f"  [{'x' if c['enabled'] else ' '}] {c['id']:<18} {c['name']} ({c['gender']}, {c['kind']}) "
              f"providers={c['providers'] or '-'}")
    for s in cfg.sources:
        print(f"  source {s['id']:<14} role={s['role']:<9} tier={s['tier']} enabled={s['enabled']}")
    for w in cfg.warnings:
        print("WARNING:", w)


def cmd_run(args, cfg):
    _lock_fh = _lock(args.db)
    conn = connect(args.db)
    if conn.execute("SELECT 1 FROM matches WHERE is_demo=1 LIMIT 1").fetchone():
        print("this database contains demo data; use a different --db for live collection", file=sys.stderr)
        return 2
    agent = CollectionAgent(conn, cfg, trigger=args.trigger)
    summary = agent.run(only_competitions=args.competition or None, seasons_back=args.seasons_back,
                        dry_run=args.dry_run)
    print(json.dumps(summary, indent=2))
    if not args.dry_run and not args.no_export:
        export_site_data(conn, cfg, args.out)
        print(f"exported site data to {args.out}")
    return 0 if summary["status"] in ("ok", "partial") else 1


def cmd_demo(args, cfg):
    from .demo import generate
    if Path(args.db).exists() and args.fresh:
        Path(args.db).unlink()
    conn = connect(args.db)
    if conn.execute("SELECT 1 FROM matches WHERE is_demo=0 LIMIT 1").fetchone():
        print("this database holds live data; refusing to add demo rows. Use a separate --db.", file=sys.stderr)
        return 2
    stats = generate(conn, cfg)
    print("demo data generated:", json.dumps(stats))
    export_site_data(conn, cfg, args.out)
    print(f"exported site data to {args.out}")
    return 0


def cmd_export(args, cfg):
    conn = connect(args.db)
    sync_competitions(conn, cfg.competitions)
    meta = export_site_data(conn, cfg, args.out)
    print(f"exported {meta['counts']['matches']} matches to {args.out} (mode: {meta['mode']})")
    return 0


def cmd_status(args, cfg):
    conn = connect(args.db)
    n = conn.execute("SELECT COUNT(*) c FROM matches").fetchone()["c"]
    nr = conn.execute("SELECT COUNT(*) c FROM player_ratings").fetchone()["c"]
    print(f"matches: {n}")
    print(f"player ratings: {nr}")
    for r in conn.execute("SELECT status, COUNT(*) c FROM resolutions GROUP BY status ORDER BY c DESC"):
        print(f"  award {r['status']:<15} {r['c']}")
    for r in conn.execute("SELECT * FROM source_state"):
        print(f"  source {r['source_id']:<14} failures={r['consecutive_failures']} "
              f"last_success={r['last_success']} next_allowed_after={r['next_allowed_after']}")
    run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if run:
        print(f"last run: {run['status']} at {run['finished_at']} ({run['trigger']})")
    print("recent problems:")
    for e in conn.execute("SELECT * FROM event_log WHERE level IN ('warn','error') ORDER BY id DESC LIMIT 10"):
        print(f"  {e['at']} {e['level']:<5} {e['message'][:140]}")
    return 0


def cmd_correct(args, cfg):
    conn = connect(args.db)
    store = Store(conn, cfg)
    if args.clear:
        print("override removed" if store.clear_override(args.match) else "no override on that match")
        return 0
    if not (args.player and args.source_url and args.note):
        print("--player, --source-url and --note are all required for a correction", file=sys.stderr)
        return 2
    store.set_override(args.match, args.player, args.source_url, args.note, team=args.team,
                       award_name=args.award_name, by=os.environ.get("USER", "cli"))
    print("correction recorded and match re-resolved; run `export` to publish")
    return 0


def cmd_list(args, cfg):
    conn = connect(args.db)
    q = ("SELECT m.id, m.match_date, m.home, m.away, m.status, r.status rs, r.player FROM matches m "
         "LEFT JOIN resolutions r ON r.match_id=m.id WHERE 1=1")
    params: list = []
    if args.filter:
        q += " AND r.status=?"
        params.append(args.filter)
    q += " ORDER BY m.match_date DESC LIMIT ?"
    params.append(args.limit)
    for r in conn.execute(q, params):
        print(f"{r['id']}  {r['match_date']}  {r['home']} v {r['away']}  [{r['status']}/{r['rs']}] {r['player'] or ''}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m ingest", description=__doc__)
    p.add_argument("--db", default=DEFAULT_DB, help="SQLite file (env MOTM_DB)")
    p.add_argument("--out", default=DEFAULT_OUT, help="directory for site JSON (env MOTM_OUT)")
    p.add_argument("--config-dir", default=None)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check-config", help="validate and list configuration")
    r = sub.add_parser("run", help="collect fixtures and awards, verify, export")
    r.add_argument("--competition", action="append", help="limit to a competition id (repeatable)")
    r.add_argument("--seasons-back", type=int, default=None, help="previous seasons to include (default from config)")
    r.add_argument("--dry-run", action="store_true", help="fetch but do not write")
    r.add_argument("--no-export", action="store_true")
    r.add_argument("--trigger", default="manual", help="label stored with the run (e.g. schedule)")
    d = sub.add_parser("demo", help="generate the fictional demo dataset and export it")
    d.add_argument("--fresh", action="store_true", help="delete the DB first")
    sub.add_parser("export", help="write site JSON from the database")
    sub.add_parser("status", help="show counts, source health and recent problems")
    c = sub.add_parser("correct", help="manually correct (or clear) a match's award")
    c.add_argument("match")
    c.add_argument("--player"); c.add_argument("--team"); c.add_argument("--award-name")
    c.add_argument("--source-url"); c.add_argument("--note"); c.add_argument("--clear", action="store_true")
    l = sub.add_parser("list", help="list matches (to find ids for corrections)")
    l.add_argument("--filter", choices=["verified", "unverified", "disputed", "none", "not_applicable"])
    l.add_argument("--limit", type=int, default=30)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        cfg = load_config(args.config_dir)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    handler = {"check-config": cmd_check_config, "run": cmd_run, "demo": cmd_demo, "export": cmd_export,
               "status": cmd_status, "correct": cmd_correct, "list": cmd_list}[args.cmd]
    return handler(args, cfg) or 0


if __name__ == "__main__":
    sys.exit(main())
