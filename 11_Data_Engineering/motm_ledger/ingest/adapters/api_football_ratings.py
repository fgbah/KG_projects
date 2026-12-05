"""Player match ratings from the documented API-Football v3 API.

The provider's ``fixtures`` endpoint can batch up to 20 fixture IDs and return
embedded player statistics, including its own 0–10 rating. This adapter keeps
those ratings labelled as API-Football; it does not present them as BBC,
L'Equipe, SofaScore, FotMob or WhoScored ratings.
"""

from __future__ import annotations

import math
import os

from .base import AdapterError, MatchRecord, PlayerRating, RatingAdapter, RatingBatch
from ..util import parse_date, season_label

FINISHED = {"FT", "AET", "PEN"}


def _items(payload, label):
    if not isinstance(payload, dict):
        raise AdapterError(f"{label}: expected a JSON object")
    errors = payload.get("errors")
    if errors and not isinstance(errors, dict):
        raise AdapterError(f"{label}: provider returned errors: {errors}")
    if isinstance(errors, dict) and errors:
        raise AdapterError(f"{label}: provider returned errors: {errors}")
    rows = payload.get("response")
    if not isinstance(rows, list):
        raise AdapterError(f"{label}: response is not a list")
    return rows


class ApiFootballRatingAdapter(RatingAdapter):
    def __init__(self, source_cfg, settings, root=None):
        super().__init__(source_cfg, settings, root)
        self.base = source_cfg.get("base_url", "https://v3.football.api-sports.io").rstrip("/")
        self.key_env = source_cfg.get("api_key_env", "API_FOOTBALL_KEY")
        self._remaining: int | None = None

    def begin_run(self, request_budget: int):
        self._remaining = max(0, int(request_budget))

    def supports(self, comp):
        return bool((comp.get("providers") or {}).get("api_football"))

    def _get_json(self, fetcher, url, params):
        if self._remaining is None or self._remaining <= 0:
            return None
        key = os.environ.get(self.key_env)
        if not key:
            raise AdapterError(f"environment variable {self.key_env} is not set")
        before = fetcher.request_count
        try:
            return fetcher.get_json(url, params=params, headers={"x-apisports-key": key}, respect_robots=False)
        finally:
            # Count actual attempts, including retries, against this run's budget.
            self._remaining -= max(1, fetcher.request_count - before)

    def fetch_ratings(self, comp, season_start, fetcher, *, known_fixture_ids, request_budget):
        league = (comp.get("providers") or {}).get("api_football")
        if not league:
            return RatingBatch([], [], [])
        if self._remaining is None:
            self.begin_run(request_budget)
        if self._remaining is None or self._remaining <= 0:
            return RatingBatch([], [], [])

        params = {"league": league, "season": season_start, "page": 1}
        if self.cfg.get("date_from"):
            params["from"] = self.cfg["date_from"]
        if self.cfg.get("date_to"):
            params["to"] = self.cfg["date_to"]
        url = f"{self.base}/fixtures"
        first = self._get_json(fetcher, url, params)
        if first is None:
            return RatingBatch([], [], [])
        fixtures = _items(first, f"{comp['id']} {season_start}")
        paging = first.get("paging") or {}
        total_pages = int(paging.get("total", 1) or 1)
        for page in range(2, total_pages + 1):
            if self._remaining <= 0:
                break
            payload = self._get_json(fetcher, url, {**params, "page": page})
            if payload is None:
                break
            fixtures.extend(_items(payload, f"{comp['id']} {season_start} page {page}"))

        fixture_records: list[MatchRecord] = []

        eligible = []
        for item in fixtures:
            fixture = item.get("fixture") or {}
            fixture_id = fixture.get("id")
            status = (fixture.get("status") or {}).get("short")
            kickoff = fixture.get("date")
            if fixture_id is None or status not in FINISHED or not kickoff:
                continue
            ref = str(fixture_id)
            if ref in known_fixture_ids:
                continue
            kickoff = str(kickoff)
            day = parse_date(kickoff).isoformat()
            teams = item.get("teams") or {}
            home = (teams.get("home") or {}).get("name")
            away = (teams.get("away") or {}).get("name")
            if not home or not away:
                continue
            goals = item.get("goals") or {}
            fixture_records.append(MatchRecord(
                provider=self.id, ref=ref, competition_id=comp["id"],
                season=season_label(comp, season_start), season_start=season_start,
                date=day, kickoff_utc=kickoff, home=str(home), away=str(away),
                home_score=goals.get("home") if isinstance(goals.get("home"), int) else None,
                away_score=goals.get("away") if isinstance(goals.get("away"), int) else None,
                status="finished",
            ))
            eligible.append(item)

        ratings: list[PlayerRating] = []
        fetched: list[str] = []
        for offset in range(0, len(eligible), 20):
            if self._remaining <= 0:
                break
            batch = eligible[offset:offset + 20]
            ids = [str((item.get("fixture") or {}).get("id")) for item in batch]
            payload = self._get_json(fetcher, url, {"ids": "-".join(ids)})
            if payload is None:
                break
            detail_items = _items(payload, f"{comp['id']} ratings")
            for item in detail_items:
                fixture = item.get("fixture") or {}
                fixture_id = fixture.get("id")
                when = fixture.get("date")
                teams = item.get("teams") or {}
                home = (teams.get("home") or {}).get("name")
                away = (teams.get("away") or {}).get("name")
                if fixture_id is None or not when or not home or not away:
                    continue
                fixture_ref = str(fixture_id)
                day = parse_date(str(when)).isoformat()
                fetched.append(fixture_ref)
                for team_block in item.get("players") or []:
                    team_name = (team_block.get("team") or {}).get("name")
                    for player_block in team_block.get("players") or []:
                        player = player_block.get("player") or {}
                        player_name = player.get("name")
                        stats = player_block.get("statistics") or []
                        games = ((stats[0] if stats else {}).get("games") or {})
                        raw = games.get("rating")
                        try:
                            value = float(raw)
                        except (TypeError, ValueError):
                            continue
                        if not math.isfinite(value) or value < 0 or value > 10 or not player_name:
                            continue
                        minutes = games.get("minutes")
                        try:
                            minutes = int(minutes) if minutes is not None else None
                        except (TypeError, ValueError):
                            minutes = None
                        ratings.append(PlayerRating(
                            source_id=self.id, source_name=self.cfg.get("source_name", "API-Football"),
                            competition_id=comp["id"], date=day, home=str(home), away=str(away),
                            player=str(player_name), rating=value, scale_min=0.0, scale_max=10.0,
                            url=self.cfg.get("source_url", "https://www.api-football.com/"),
                            team=str(team_name) if team_name else None, minutes=minutes,
                            season_start=season_start,
                            provider_player_id=str(player.get("id")) if player.get("id") is not None else None,
                            provider_fixture_id=fixture_ref,
                        ))
            returned_ids = {str((item.get("fixture") or {}).get("id")) for item in detail_items}
            fetched.extend(i for i in ids if i in returned_ids and i not in fetched)
        return RatingBatch(ratings, list(dict.fromkeys(fetched)), fixture_records)
