"""Generic adapter for a licensed provider whose JSON API includes a
player-of-the-match field. Configure the mapping in sources.toml; see the
[[source]] block with id "provider-json" for every option.

No real provider is bundled: whether a given provider offers this field, and
what its terms allow, is for you to confirm. Responses are read as JSON only;
this adapter does not scrape HTML.
"""

from __future__ import annotations

import os

from .base import AdapterError, AwardAdapter, AwardReport
from ..util import is_http_url, parse_date


def dig(obj, path: str):
    """Follow a dotted path through dicts/lists; returns None if any step is missing."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
        if cur is None:
            return None
    return cur


def parse_reports(payload, cfg: dict, comp: dict, source_id: str, tier: int) -> tuple[list[AwardReport], list[str]]:
    fields = cfg.get("fields", {})
    items = dig(payload, cfg["results_path"]) if cfg.get("results_path") else payload
    if not isinstance(items, list):
        raise AdapterError(f"results_path {cfg.get('results_path')!r} did not lead to a list")
    out, rejected = [], []
    for i, item in enumerate(items):
        def f(name):
            p = fields.get(name)
            return dig(item, p) if p else None
        player, home, away, when, url = f("player"), f("home"), f("away"), f("date"), f("url")
        if not player:
            continue  # no award reported for this match (yet) - not an error
        try:
            if not (home and away and when):
                raise ValueError("missing home/away/date")
            if not is_http_url(url):
                raise ValueError("no usable evidence URL")
            d = parse_date(str(when))
        except ValueError as exc:
            rejected.append(f"item {i}: {exc}")
            continue
        out.append(AwardReport(
            source_id=source_id, source_name=cfg.get("source_name", source_id), tier=tier,
            competition_id=comp["id"], date=d.isoformat(), home=str(home), away=str(away),
            player=str(player), award_name=str(f("award_name") or "Player of the Match"), url=str(url),
            team=str(f("team")) if f("team") else None,
            home_score=f("home_score") if isinstance(f("home_score"), int) else None,
            away_score=f("away_score") if isinstance(f("away_score"), int) else None,
        ))
    return out, rejected


class JsonAwardAdapter(AwardAdapter):
    def __init__(self, source_cfg, settings, root=None):
        super().__init__(source_cfg, settings, root)
        self.code_key = source_cfg.get("code_key", "provider_json")
        self.rejected: list[str] = []

    def supports(self, comp):
        return bool((comp.get("providers") or {}).get(self.code_key))

    def fetch_reports(self, comp, season_start, fetcher):
        code = comp["providers"][self.code_key]
        url = self.cfg["url_template"].format(code=code, season_start=season_start)
        headers = {}
        env = self.cfg.get("api_key_env")
        if env:
            key = os.environ.get(env)
            if not key:
                raise AdapterError(f"environment variable {env} is not set")
            headers[self.cfg.get("auth_header", "Authorization")] = f"Bearer {key}"
        payload = fetcher.get_json(url, headers=headers, respect_robots=self.cfg.get("kind") != "api")
        reports, self.rejected = parse_reports(payload, self.cfg, comp, self.id, int(self.cfg["tier"]))
        for r in reports:
            r.season_start = season_start
        return reports
