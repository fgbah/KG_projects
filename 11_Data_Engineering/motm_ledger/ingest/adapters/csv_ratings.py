"""Manually curated player ratings with links back to the original reports.

This is the safe import path for public pages which do not offer a documented,
licensed API. It does not fetch or scrape BBC, L'Equipe, FotMob, SofaScore or
WhoScored pages.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

from .base import AdapterError, PlayerRating, RatingAdapter, RatingBatch
from ..util import is_http_url, parse_date, season_start_year

REQUIRED = ("competition_id", "date", "home", "away", "player", "rating", "source_name", "source_url")


class CsvRatingAdapter(RatingAdapter):
    def __init__(self, source_cfg, settings, root=None):
        super().__init__(source_cfg, settings, root)
        p = Path(source_cfg["path"])
        self.path = p if p.is_absolute() else Path(root or ".") / p
        self.rejected: list[str] = []

    def fetch_ratings(self, comp, season_start, fetcher, *, known_fixture_ids=None, request_budget=0):
        self.rejected = []
        if not self.path.exists():
            return RatingBatch([], [], [])
        out: list[PlayerRating] = []
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
            if missing:
                raise AdapterError(f"{self.path.name}: missing columns {missing}")
            for line, row in enumerate(reader, start=2):
                if (row.get("competition_id") or "").strip() != comp["id"]:
                    continue
                try:
                    values = {c: (row.get(c) or "").strip() for c in REQUIRED}
                    blank = [c for c, v in values.items() if not v]
                    if blank:
                        raise ValueError(f"empty {', '.join(blank)}")
                    if not is_http_url(values["source_url"]):
                        raise ValueError("source_url must be an http(s) URL")
                    day = parse_date(values["date"])
                    start_text = (row.get("season_start") or "").strip()
                    row_season = int(start_text) if start_text.isdigit() else season_start_year(comp, day)
                    if row_season != season_start:
                        continue
                    scale_min_raw = (row.get("scale_min") or str(self.cfg.get("scale_min", 0))).strip()
                    scale_max_raw = (row.get("scale_max") or str(self.cfg.get("scale_max", 10))).strip()
                    scale_min = float(scale_min_raw)
                    scale_max = float(scale_max_raw)
                    rating = float(values["rating"])
                    if not all(map(math.isfinite, (rating, scale_min, scale_max))) or scale_max <= scale_min:
                        raise ValueError("rating scale must be finite and scale_max must exceed scale_min")
                    if rating < scale_min or rating > scale_max:
                        raise ValueError(f"rating {rating} is outside {scale_min}–{scale_max}")
                    minutes_text = (row.get("minutes") or "").strip()
                    minutes = int(minutes_text) if minutes_text.isdigit() else None
                    player_ref = (row.get("provider_player_id") or "").strip() or None
                    logo = (row.get("source_logo_url") or "").strip() or None
                    if logo and not is_http_url(logo):
                        raise ValueError("source_logo_url must be an http(s) URL")
                except (ValueError, OverflowError) as exc:
                    self.rejected.append(f"{self.path.name}:{line}: {exc}")
                    continue
                out.append(PlayerRating(
                    source_id=self.id, source_name=values["source_name"], competition_id=comp["id"],
                    date=day.isoformat(), home=values["home"], away=values["away"], player=values["player"],
                    rating=rating, scale_min=scale_min, scale_max=scale_max, url=values["source_url"],
                    source_logo_url=logo, team=(row.get("team") or "").strip() or None, minutes=minutes,
                    season_start=row_season, provider_player_id=player_ref,
                ))
        return RatingBatch(out, [], [])
