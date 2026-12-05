"""Fixtures and scores from football-data.org (documented REST API v4).

Needs a free API key in the environment variable named by ``api_key_env``.
This adapter provides NO awards; it only discovers matches and results.

The response shape follows the v4 documentation
(``GET /competitions/{code}/matches?season={year}``). It has been tested here
against a sample payload written from that documentation, not against the live
service.
"""

from __future__ import annotations

import os

from .base import AdapterError, FixtureAdapter, MatchRecord
from ..util import season_label

STATUS_MAP = {
    "SCHEDULED": "scheduled", "TIMED": "scheduled", "IN_PLAY": "scheduled", "PAUSED": "scheduled",
    "FINISHED": "finished", "POSTPONED": "postponed", "SUSPENDED": "suspended",
    "CANCELLED": "cancelled", "AWARDED": "awarded",
}


def parse_matches(payload: dict, comp: dict, season_start: int, provider: str) -> list[MatchRecord]:
    out: list[MatchRecord] = []
    for m in payload.get("matches", []):
        home = (m.get("homeTeam") or {}).get("name")
        away = (m.get("awayTeam") or {}).get("name")
        if not home or not away:        # knockout slots not yet decided
            continue
        status = STATUS_MAP.get(m.get("status", ""), "scheduled")
        utc = m.get("utcDate")
        score = m.get("score") or {}
        full = score.get("fullTime") or {}
        hs, as_ = full.get("home"), full.get("away")
        detail = None
        duration = score.get("duration")
        if duration == "EXTRA_TIME":
            detail = "a.e.t."
        elif duration == "PENALTY_SHOOTOUT":
            pens = score.get("penalties") or {}
            detail = f"pens {pens.get('home')}-{pens.get('away')}" if pens else "pens"
        if status != "finished":
            hs = as_ = None if status in ("scheduled", "postponed", "cancelled") else hs
        out.append(MatchRecord(
            provider=provider, ref=str(m["id"]) if m.get("id") is not None else None,
            competition_id=comp["id"], season=season_label(comp, season_start), season_start=season_start,
            date=utc[:10] if utc else None, kickoff_utc=utc, home=home, away=away,
            home_score=hs, away_score=as_, status=status, score_detail=detail,
        ))
    return out


class FootballDataAdapter(FixtureAdapter):
    def __init__(self, source_cfg, settings):
        super().__init__(source_cfg, settings)
        self.key_env = source_cfg.get("api_key_env", "FOOTBALL_DATA_API_KEY")
        self.base = source_cfg.get("base_url", "https://api.football-data.org/v4").rstrip("/")

    def _code(self, comp: dict) -> str | None:
        return (comp.get("providers") or {}).get("football_data")

    def supports(self, comp: dict) -> bool:
        return bool(self._code(comp))

    def fetch_matches(self, comp, season_start, fetcher):
        key = os.environ.get(self.key_env)
        if not key:
            raise AdapterError(f"environment variable {self.key_env} is not set")
        url = f"{self.base}/competitions/{self._code(comp)}/matches"
        payload = fetcher.get_json(url, params={"season": season_start},
                                   headers={"X-Auth-Token": key}, respect_robots=False)
        return parse_matches(payload, comp, season_start, self.id)
