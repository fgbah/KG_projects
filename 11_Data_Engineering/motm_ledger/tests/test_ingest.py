"""Offline tests for the ingestion side. Run: python -m unittest discover -s tests -v"""

from __future__ import annotations

import csv
import http.server
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

from ingest.adapters.base import AwardReport, MatchRecord
from ingest.adapters.football_data import parse_matches
from ingest.adapters.json_awards import parse_reports
from ingest.agent import CollectionAgent
from ingest.config import load_config
from ingest.db import connect, sync_competitions
from ingest.export import export_site_data
from ingest.http import AccessDenied, Fetcher, RetriesExhausted, RobotsDisallowed
from ingest.store import Store
from ingest.util import Aliases, same_player, season_label, season_start_year
from ingest.verify import Override, Report, resolve

CFG = load_config()
AL = CFG.aliases
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)


def rep(player, source="Src A", tier=2, url="https://x.example/a", award="Man of the Match"):
    return Report("id-" + source, source, tier, player, award, url)


class NormalisationTests(unittest.TestCase):
    def test_same_player_variants(self):
        self.assertTrue(same_player("Kylian Mbappé", "kylian mbappe"))
        self.assertTrue(same_player("K. Mbappé", "Kylian Mbappe"))
        self.assertFalse(same_player("J. Mbappé", "Kylian Mbappe"))  # different initial
        # Known limit: same surname + same initial is treated as the same person.
        self.assertFalse(same_player("Marcus Rashford", "Marcus Thuram"))

    def test_team_aliases_and_noise(self):
        self.assertEqual(AL.team("Man United"), AL.team("Manchester United FC"))
        self.assertEqual(AL.team("1. FSV Mainz 05"), AL.team("Mainz"))
        self.assertEqual(AL.team("Paris SG"), AL.team("Paris Saint-Germain FC"))

    def test_seasons(self):
        pl = CFG.competition("premier-league")
        wc = CFG.competition("world-cup")
        from datetime import date
        self.assertEqual(season_start_year(pl, date(2026, 3, 1)), 2025)
        self.assertEqual(season_start_year(pl, date(2026, 8, 20)), 2026)
        self.assertEqual(season_label(pl, 2025), "2025-26")
        self.assertEqual(season_label(wc, 2026), "2026")


class VerificationTests(unittest.TestCase):
    def go(self, reports, override=None, status="finished"):
        return resolve(status, reports, override, AL, 2)

    def test_single_trusted_source_verified(self):
        self.assertEqual(self.go([rep("A. Player", tier=2)]).status, "verified")

    def test_single_curated_source_unverified(self):
        r = self.go([rep("A. Player", tier=3)])
        self.assertEqual(r.status, "unverified")
        self.assertEqual(r.player, "A. Player")

    def test_two_curated_sources_verified(self):
        r = self.go([rep("A. Player", "S1", 3), rep("Adam Player", "S2", 3)])
        self.assertEqual(r.status, "verified")
        self.assertEqual(r.player, "Adam Player")  # fullest spelling wins when tiers tie

    def test_disagreement_is_disputed_and_names_no_winner(self):
        r = self.go([rep("Adam Player", "S1", 1), rep("Ben Other", "S2", 3)])
        self.assertEqual(r.status, "disputed")
        self.assertIsNone(r.player)
        self.assertEqual(len(r.conflicts), 2)

    def test_no_reports(self):
        self.assertEqual(self.go([]).status, "none")

    def test_unfinished_matches_are_not_applicable(self):
        for st in ("abandoned", "postponed", "cancelled", "scheduled", "suspended", "awarded"):
            self.assertEqual(self.go([rep("A. Player")], status=st).status, "not_applicable")

    def test_override_resolves_dispute_and_keeps_conflicts_visible(self):
        ov = Override("Adam Player", "https://official.example/r", "Official report corrected")
        r = self.go([rep("Adam Player", "S1", 1), rep("Ben Other", "S2", 3)], ov)
        self.assertEqual(r.status, "verified")
        self.assertEqual(r.player, "Adam Player")
        self.assertEqual([c["player"] for c in r.conflicts], ["Ben Other"])
        self.assertIn("manual correction", r.verified_by)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        sync_competitions(self.conn, CFG.competitions)
        self.store = Store(self.conn, CFG, now=lambda: NOW)
        self.addCleanup(self.conn.close)

    def rec(self, **kw):
        base = dict(provider="fd", ref="1", competition_id="premier-league", season="2026-27",
                    season_start=2026, date="2026-10-18", kickoff_utc="2026-10-18T14:00:00Z",
                    home="Manchester United FC", away="Arsenal FC", home_score=2, away_score=1,
                    status="finished")
        base.update(kw)
        return MatchRecord(**base)

    def test_no_duplicates_across_providers_and_spellings(self):
        a = self.store.upsert_match(self.rec())
        b = self.store.upsert_match(self.rec(provider="other", ref="zz", home="Man United", away="Arsenal"))
        self.assertTrue(a.created)
        self.assertFalse(b.created)
        self.assertEqual(a.match_id, b.match_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 1)

    def test_rematch_in_same_tournament_is_a_new_match(self):
        a = self.store.upsert_match(self.rec(competition_id="world-cup", season="2026", ref="10", date="2026-06-12"))
        b = self.store.upsert_match(self.rec(competition_id="world-cup", season="2026", ref="99", date="2026-07-04"))
        self.assertNotEqual(a.match_id, b.match_id)

    def test_postponed_then_played_keeps_identity_and_records_history(self):
        a = self.store.upsert_match(self.rec(status="postponed", home_score=None, away_score=None))
        b = self.store.upsert_match(self.rec(date="2026-11-03", kickoff_utc="2026-11-03T19:45:00Z"))
        self.assertEqual(a.match_id, b.match_id)
        hist = [r["field"] for r in self.conn.execute("SELECT field FROM match_history")]
        self.assertIn("status", hist)
        self.assertIn("match_date", hist)

    def test_feed_without_score_does_not_erase_known_score(self):
        a = self.store.upsert_match(self.rec())
        self.store.upsert_match(self.rec(home_score=None, away_score=None))
        row = self.conn.execute("SELECT home_score, away_score FROM matches WHERE id=?", (a.match_id,)).fetchone()
        self.assertEqual((row[0], row[1]), (2, 1))

    def test_report_update_is_recorded_and_resolution_follows(self):
        mid = self.store.upsert_match(self.rec()).match_id
        r = AwardReport("curated-csv", "Club Site", 3, "premier-league", "2026-10-18", "x", "y",
                        "A. Player", "Man of the Match", "https://club.example/r1")
        self.assertTrue(self.store.upsert_report(mid, r))
        self.assertEqual(self.store.resolve_match(mid), "unverified")
        r.player = "B. Other"
        self.assertTrue(self.store.upsert_report(mid, r))
        self.store.resolve_match(mid)
        self.assertEqual(self.conn.execute("SELECT player FROM resolutions").fetchone()[0], "B. Other")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM report_history WHERE field='player'").fetchone()[0], 1)

    def test_report_without_evidence_url_is_rejected(self):
        mid = self.store.upsert_match(self.rec()).match_id
        r = AwardReport("curated-csv", "Club Site", 3, "premier-league", "2026-10-18", "x", "y",
                        "A. Player", "Man of the Match", "")
        with self.assertRaises(ValueError):
            self.store.upsert_report(mid, r)

    def test_override_requires_url_and_note(self):
        mid = self.store.upsert_match(self.rec()).match_id
        with self.assertRaises(ValueError):
            self.store.set_override(mid, "A. Player", "not-a-url", "n")
        with self.assertRaises(ValueError):
            self.store.set_override(mid, "A. Player", "https://x.example", " ")


class AdapterParsingTests(unittest.TestCase):
    def test_football_data_payload(self):
        payload = {"matches": [
            {"id": 1, "utcDate": "2026-10-18T14:00:00Z", "status": "FINISHED",
             "homeTeam": {"name": "Arsenal FC"}, "awayTeam": {"name": "Chelsea FC"},
             "score": {"duration": "REGULAR", "fullTime": {"home": 2, "away": 0}}},
            {"id": 2, "utcDate": "2026-10-19T14:00:00Z", "status": "POSTPONED",
             "homeTeam": {"name": "A"}, "awayTeam": {"name": "B"}, "score": {"fullTime": {"home": None, "away": None}}},
            {"id": 3, "utcDate": "2026-10-20T14:00:00Z", "status": "SUSPENDED",
             "homeTeam": {"name": "C"}, "awayTeam": {"name": "D"}, "score": {"fullTime": {"home": 1, "away": 0}}},
            {"id": 4, "utcDate": "2026-10-21T14:00:00Z", "status": "SCHEDULED",
             "homeTeam": {"name": None}, "awayTeam": {"name": "E"}, "score": {}},
        ]}
        recs = parse_matches(payload, CFG.competition("premier-league"), 2026, "football-data")
        self.assertEqual([r.status for r in recs], ["finished", "postponed", "suspended"])
        self.assertEqual((recs[0].home_score, recs[0].away_score, recs[0].season), (2, 0, "2026-27"))

    def test_json_reports_skip_missing_awards_and_reject_missing_evidence(self):
        cfg = {"results_path": "data", "fields": {"date": "d", "home": "h", "away": "a",
               "player": "p.name", "url": "u"}}
        payload = {"data": [
            {"d": "2026-10-18", "h": "A", "a": "B", "p": {"name": "X Y"}, "u": "https://s.example/1"},
            {"d": "2026-10-18", "h": "C", "a": "D", "p": None, "u": "https://s.example/2"},
            {"d": "2026-10-18", "h": "E", "a": "F", "p": {"name": "Z Z"}, "u": None},
        ]}
        reports, rejected = parse_reports(payload, cfg, CFG.competition("premier-league"), "prov", 2)
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(rejected), 1)


class _Handler(http.server.BaseHTTPRequestHandler):
    hits: dict = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        _Handler.hits[self.path] = _Handler.hits.get(self.path, 0) + 1
        n = _Handler.hits[self.path]
        if self.path == "/robots.txt":
            body = b"User-agent: *\nDisallow: /private\n"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        elif self.path == "/flaky":
            if n < 3:
                self.send_response(429); self.send_header("Retry-After", "0"); self.end_headers()
            else:
                body = b'{"ok": true}'
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
        elif self.path == "/forbidden":
            self.send_response(403); self.end_headers()
        elif self.path == "/down":
            self.send_response(503); self.send_header("Retry-After", "0"); self.end_headers()
        else:
            body = b'{"ok": true}'
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)


class FetcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        _Handler.hits = {}
        self.sleeps = []
        self.f = Fetcher("TestAgent/1.0", max_retries=3, backoff=0.01, default_interval=0,
                         sleep=self.sleeps.append)

    def test_retries_429_then_succeeds(self):
        self.assertEqual(self.f.get_json(f"{self.base}/flaky", respect_robots=False), {"ok": True})
        self.assertEqual(_Handler.hits["/flaky"], 3)

    def test_403_is_not_retried_or_bypassed(self):
        with self.assertRaises(AccessDenied):
            self.f.get(f"{self.base}/forbidden", respect_robots=False)
        self.assertEqual(_Handler.hits["/forbidden"], 1)

    def test_gives_up_after_bounded_retries(self):
        with self.assertRaises(RetriesExhausted):
            self.f.get(f"{self.base}/down", respect_robots=False)
        self.assertEqual(_Handler.hits["/down"], 4)  # 1 try + 3 retries

    def test_robots_disallow_blocks_before_any_request(self):
        with self.assertRaises(RobotsDisallowed):
            self.f.get(f"{self.base}/private/page")
        self.assertNotIn("/private/page", _Handler.hits)
        self.assertEqual(self.f.get(f"{self.base}/public"), '{"ok": true}')

    def test_unreachable_robots_is_treated_as_disallowed(self):
        f = Fetcher("TestAgent/1.0", max_retries=0, default_interval=0, sleep=lambda s: None, timeout=1)
        with self.assertRaises(RobotsDisallowed):
            f.get("http://127.0.0.1:1/page")

    def test_rate_limit_spaces_requests(self):
        clock = [0.0]
        f = Fetcher("T/1", default_interval=5.0, sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                    clock=lambda: clock[0])
        f.get(f"{self.base}/a", respect_robots=False)
        f.get(f"{self.base}/b", respect_robots=False)
        self.assertGreaterEqual(clock[0], 5.0)


class AgentEndToEndTests(unittest.TestCase):
    """Runs the agent with a stub fixture adapter and the real CSV adapter."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data" / "curated").mkdir(parents=True)
        self.csv = self.root / "data" / "curated" / "awards.csv"
        self.conn = connect(":memory:")
        self.cfg = load_config()
        self.cfg.root = self.root
        for c in self.cfg.competitions:
            c["enabled"] = c["id"] == "premier-league"
        for s in self.cfg.sources:
            s["enabled"] = s["id"] in ("football-data", "curated-csv")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def write_csv(self, rows):
        cols = ["competition_id", "date", "home", "away", "player", "award_name", "source_name", "source_url", "tier"]
        with self.csv.open("w", newline="") as fh:
            w = csv.DictWriter(fh, cols)
            w.writeheader()
            w.writerows(rows)

    def agent(self, fixtures):
        import ingest.agent as agent_mod

        class Stub:
            def __init__(s, cfg, settings): s.id = "football-data"
            def supports(s, comp): return True
            def fetch_matches(s, comp, y, fetcher):
                return [r for r in fixtures if r.season_start == y]

        orig = agent_mod.build_adapter

        def fake_build(scfg, settings, root=None):
            return Stub(scfg, settings) if scfg["role"] == "fixtures" else orig(scfg, settings, root)

        agent_mod.build_adapter = fake_build
        self.addCleanup(setattr, agent_mod, "build_adapter", orig)
        return CollectionAgent(self.conn, self.cfg, fetcher=Fetcher("T/1"), now=lambda: NOW, trigger="test")

    def fixtures(self):
        mk = lambda ref, d, h, a, st="finished", hs=1, as_=0: MatchRecord(
            "football-data", ref, "premier-league", "2026-27", 2026, d, d + "T14:00:00Z", h, a,
            hs if st == "finished" else None, as_ if st == "finished" else None, st)
        return [mk("1", "2026-10-18", "Arsenal FC", "Chelsea FC"),
                mk("2", "2026-10-19", "Liverpool FC", "Everton FC", st="postponed")]

    def test_full_cycle_with_correction_and_withdrawal(self):
        row = dict(competition_id="premier-league", date="2026-10-18", home="Arsenal", away="Chelsea",
                   player="Bukayo Saka", award_name="Player of the Match", source_name="Club Report",
                   source_url="https://club.example/report", tier="1")
        self.write_csv([row, dict(row, home="Nowhere", away="Missing")])
        ag = self.agent(self.fixtures())
        s = ag.run(seasons_back=0)
        self.assertEqual(s["status"], "ok")
        self.assertEqual(s["matches_new"], 2)
        self.assertEqual(s["unmatched_reports"], 1)
        res = self.conn.execute("SELECT * FROM resolutions r JOIN matches m ON m.id=r.match_id WHERE m.home='Arsenal FC'").fetchone()
        self.assertEqual((res["status"], res["player"]), ("verified", "Bukayo Saka"))
        postponed = self.conn.execute("SELECT r.status FROM resolutions r JOIN matches m ON m.id=r.match_id WHERE m.home='Liverpool FC'").fetchone()
        self.assertEqual(postponed["status"], "not_applicable")

        # re-run: idempotent, no duplicates
        ag2 = self.agent(self.fixtures())
        s2 = ag2.run(seasons_back=0)
        self.assertEqual(s2["matches_new"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 2)

        # a second source disagrees -> disputed
        self.write_csv([row, dict(row, player="Declan Rice", source_name="Blog", source_url="https://blog.example/x", tier="3")])
        self.agent(self.fixtures()).run(seasons_back=0)
        self.assertEqual(self.conn.execute("SELECT r.status FROM resolutions r JOIN matches m ON m.id=r.match_id WHERE m.home='Arsenal FC'").fetchone()[0], "disputed")

        # the blog row is deleted -> withdrawn -> verified again, with history
        self.write_csv([row])
        self.agent(self.fixtures()).run(seasons_back=0)
        self.assertEqual(self.conn.execute("SELECT r.status FROM resolutions r JOIN matches m ON m.id=r.match_id WHERE m.home='Arsenal FC'").fetchone()[0], "verified")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM award_reports WHERE active=0").fetchone()[0], 1)

    def test_bad_csv_rows_are_rejected_not_imported(self):
        self.write_csv([dict(competition_id="premier-league", date="2026-10-18", home="Arsenal", away="Chelsea",
                             player="X Y", award_name="MotM", source_name="Blog", source_url="javascript:alert(1)", tier="3")])
        s = self.agent(self.fixtures()).run(seasons_back=0)
        self.assertEqual(s["rejected_rows"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM award_reports").fetchone()[0], 0)

    def test_failing_source_is_isolated_and_circuit_breaker_opens(self):
        import ingest.agent as agent_mod
        from ingest.adapters.base import AdapterError

        class Boom:
            id = "football-data"
            def __init__(s, *a): pass
            def supports(s, c): return True
            def fetch_matches(s, *a): raise AdapterError("no key")

        orig = agent_mod.build_adapter
        agent_mod.build_adapter = lambda scfg, st, root=None: Boom() if scfg["role"] == "fixtures" else orig(scfg, st, root)
        self.addCleanup(setattr, agent_mod, "build_adapter", orig)
        self.write_csv([])
        s = CollectionAgent(self.conn, self.cfg, fetcher=Fetcher("T/1"), now=lambda: NOW).run(seasons_back=0)
        self.assertEqual(s["status"], "partial")
        st = self.conn.execute("SELECT * FROM source_state WHERE source_id='football-data'").fetchone()
        self.assertEqual(st["consecutive_failures"], 1)
        s2 = CollectionAgent(self.conn, self.cfg, fetcher=Fetcher("T/1"), now=lambda: NOW).run(seasons_back=0)
        self.assertEqual(s2["sources_skipped"], 1)   # backing off, not hammering

    def test_export_shape_and_freshness(self):
        self.write_csv([])
        ag = self.agent(self.fixtures())
        ag.run(seasons_back=0)
        out = self.root / "site"
        meta = export_site_data(self.conn, self.cfg, out, now=NOW)
        self.assertEqual(meta["mode"], "live")
        self.assertEqual(meta["last_success"], "2026-10-20T12:00:00Z")
        matches = json.loads((out / "matches.json").read_text())
        self.assertEqual(len(matches), 2)
        self.assertEqual(matches[0]["award"]["status"] in ("none", "not_applicable"), True)


if __name__ == "__main__":
    unittest.main()
