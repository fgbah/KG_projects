"""Demo dataset generator.

Everything produced here is fictional: invented clubs ("Northbridge Demo FC"),
invented players, invented scores and invented source URLs on example.invalid.
Rows are flagged is_demo=1 and the site shows a DEMO banner and badge on them.

It writes through the same Store / verification code as live data, so the demo
exercises the real pipeline (verified, unverified, disputed, postponed, abandoned,
and a correction history).
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

from .adapters.base import AwardReport, MatchRecord
from .config import Config
from .db import set_meta, sync_competitions
from .store import Store
from .util import iso, season_label, season_start_year, utcnow

CITIES = ["Northbridge", "Eastvale", "Marlow Park", "Kingsford", "Ravenhill", "Saltmere", "Oakhaven",
          "Westcombe", "Ironport", "Lakeside", "Stonegate", "Fairwick", "Harrowby", "Dunmere",
          "Ashgrove", "Cobbleton", "Redcliff", "Thornley", "Pinewood", "Highmoor"]
GIVEN = ["A.", "B.", "C.", "D.", "E.", "F.", "G.", "H.", "J.", "K.", "L.", "M.", "N.", "O.", "P.", "R.", "S.", "T."]
FAMILY = ["Quillfeather", "Brannock", "Tolliver", "Ashdown", "Vexley", "Marsh-Doyle", "Okonkwo-Reed", "Lindqvist",
          "Pemberton", "Castellan", "Draycott", "Fenwick", "Halloran", "Imbrie", "Jessop", "Kestrel",
          "Larkspur", "Mowbray", "Nettleton", "Orsini", "Penhallow", "Quarles", "Rudge", "Sandoval",
          "Trevane", "Underhill", "Voss", "Wetherby", "Yardley", "Zeller"]

DEMO_COMPETITIONS = ["premier-league", "la-liga", "bundesliga", "serie-a", "ligue-1", "champions-league"]
TEAMS_PER_COMP = 8
SOURCES = [
    ("Demo Official Report", 1, "https://official.example.invalid/match/{n}"),
    ("Demo Data Provider", 2, "https://provider.example.invalid/m/{n}"),
    ("Demo Curated List", 3, "https://curated.example.invalid/entry/{n}"),
]


def _round_robin(teams: list[str]) -> list[tuple[str, str]]:
    pairs = [(a, b) for a in teams for b in teams if a != b]
    return pairs


def generate(conn, cfg: Config, today: date | None = None, seed: int = 2026) -> dict:
    rnd = random.Random(seed)
    now = utcnow()
    today = today or now.date()
    sync_competitions(conn, cfg.competitions)
    store = Store(conn, cfg, now=lambda: now)
    stats = {"matches": 0, "verified": 0, "unverified": 0, "disputed": 0, "none": 0, "other": 0}
    counter = 0

    for cid in DEMO_COMPETITIONS:
        comp = cfg.competition(cid)
        cities = rnd.sample(CITIES, TEAMS_PER_COMP)
        teams = [f"{c} Demo FC" for c in cities]
        squad = {t: list(dict.fromkeys(f"{rnd.choice(GIVEN)} {rnd.choice(FAMILY)}" for _ in range(7)))
                 for t in teams}
        is_cup = comp["kind"] == "uefa"
        first_start = season_start_year(comp, today) - 1
        # Two seasons: the previous one (spread out, ends in spring) and the current one (in progress).
        for start_year, spacing in ((first_start, 18), (first_start + 1, 9)):
            begin = date(start_year, 8, 9)
            pairs = _round_robin(teams)
            rnd.shuffle(pairs)
            for idx, (home, away) in enumerate(pairs):
                d = begin + timedelta(days=(idx // 4) * spacing + (idx % 4))
                status = "finished" if d < today else "scheduled"
                roll, hs, as_ = rnd.random(), None, None
                if status == "finished":
                    if roll < 0.02:
                        status = "postponed"
                    elif roll < 0.035:
                        status = "abandoned"
                    else:
                        hs, as_ = rnd.choice([0, 1, 1, 2, 2, 3, 4]), rnd.choice([0, 0, 1, 1, 2, 3])
                counter += 1
                rec = MatchRecord(
                    provider="demo", ref=f"{cid}-{counter}", competition_id=cid,
                    season=season_label(comp, start_year), season_start=start_year, date=d.isoformat(),
                    kickoff_utc=f"{d.isoformat()}T19:45:00Z", home=home, away=away,
                    home_score=hs, away_score=as_, status=status)
                mid = store.upsert_match(rec, demo=True).match_id
                stats["matches"] += 1
                if status != "finished":
                    continue
                side = home if hs > as_ else away if as_ > hs else rnd.choice([home, away])
                player = rnd.choice(squad[side])
                award_name = "Player of the Match" if is_cup else rnd.choice(["Man of the Match", "Player of the Match"])

                def report(src_ix, p, n=counter, side=side, home=home, away=away, rec=rec, award_name=award_name, mid=mid):
                    name, tier, tmpl = SOURCES[src_ix]
                    store.upsert_report(mid, AwardReport(
                        source_id="demo-" + name.lower().replace(" ", "-"), source_name=name, tier=tier,
                        competition_id=cid, date=rec.date, home=home, away=away, player=p,
                        award_name=award_name, url=tmpl.format(n=n), team=side))

                kind = rnd.random()
                if kind < 0.55:                      # trusted provider (+ sometimes official): verified
                    report(1, player)
                    if rnd.random() < 0.4:
                        report(0, player)
                elif kind < 0.74:                    # curated plus a second source: verified
                    report(2, player)
                    report(1 if rnd.random() < 0.5 else 0, player)
                elif kind < 0.87:                    # curated only: unverified
                    report(2, player)
                elif kind < 0.95:                    # two sources disagree: disputed
                    others = [p for p in squad[home] + squad[away] if p != player]
                    report(1, player)
                    report(2, rnd.choice(others))
                # else: finished but no report found yet
                res = store.resolve_match(mid)
                stats[res if res in stats else "other"] += 1

    # A visible correction: a provider changed its spelling after first publishing.
    row = conn.execute("SELECT * FROM award_reports WHERE tier=2 AND active=1 ORDER BY id DESC LIMIT 1").fetchone()
    if row:
        store.upsert_report(row["match_id"], AwardReport(
            source_id=row["source_id"], source_name=row["source_name"], tier=row["tier"], competition_id="",
            date="", home="", away="", player=row["player"], award_name=row["award_name"] + " (renamed)",
            url=row["url"], team=row["team"]))
        store.resolve_match(row["match_id"])

    conn.execute("INSERT INTO runs (started_at, finished_at, trigger, status, summary) VALUES (?,?,?,?,?)",
                 (iso(now), iso(now), "demo", "ok", '{"demo": true}'))
    conn.commit()
    set_meta(conn, "mode", "demo")
    return stats
