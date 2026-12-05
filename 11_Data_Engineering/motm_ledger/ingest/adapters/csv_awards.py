"""Curated award entries from a CSV file.

This is the dependable path for competitions where no licensed feed is
available: a person (or a script that reads an official match report) records
the award together with the URL that proves it.

Columns (header row required; unknown columns are ignored):

  competition_id  date  home  away  player  award_name  source_name  source_url   <- required
  tier  season_start  team  home_score  away_score                                 <- optional

* ``tier`` defaults to the source's tier in sources.toml (3). Use 1 only for an
  official page (competition, governing body or club); 2 for a licensed provider.
* Rows that fail validation are skipped and reported, never half-imported.
* The file is treated as authoritative: deleting a row withdraws that report on the next run.
"""

from __future__ import annotations

import csv
from pathlib import Path

from .base import AdapterError, AwardAdapter, AwardReport
from ..util import is_http_url, parse_date

REQUIRED = ("competition_id", "date", "home", "away", "player", "award_name", "source_name", "source_url")


class CsvAwardAdapter(AwardAdapter):
    authoritative = True

    def __init__(self, source_cfg, settings, root=None):
        super().__init__(source_cfg, settings, root)
        p = Path(source_cfg["path"])
        self.path = p if p.is_absolute() else Path(root or ".") / p
        self.rejected: list[str] = []

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
            if missing:
                raise AdapterError(f"{self.path.name}: missing columns {missing}")
            return [dict(r, _line=i) for i, r in enumerate(reader, start=2)]

    @staticmethod
    def _int(v):
        v = (v or "").strip()
        return int(v) if v.lstrip("-").isdigit() else None

    def fetch_reports(self, comp, season_start, fetcher):
        self.rejected = []
        out: list[AwardReport] = []
        for row in self._read():
            if (row.get("competition_id") or "").strip() != comp["id"]:
                continue
            line = row["_line"]
            try:
                values = {c: (row.get(c) or "").strip() for c in REQUIRED}
                blank = [c for c, v in values.items() if not v]
                if blank:
                    raise ValueError(f"empty {', '.join(blank)}")
                if not is_http_url(values["source_url"]):
                    raise ValueError("source_url must be an http(s) URL")
                d = parse_date(values["date"])
                tier = self._int(row.get("tier")) or int(self.cfg.get("tier", 3))
                if tier not in (1, 2, 3):
                    raise ValueError("tier must be 1, 2 or 3")
                start = self._int(row.get("season_start"))
            except ValueError as exc:
                self.rejected.append(f"{self.path.name}:{line}: {exc}")
                continue
            rep = AwardReport(
                source_id=self.id, source_name=values["source_name"], tier=tier,
                competition_id=comp["id"], date=d.isoformat(), home=values["home"], away=values["away"],
                player=values["player"], award_name=values["award_name"], url=values["source_url"],
                team=(row.get("team") or "").strip() or None, season_start=start,
                home_score=self._int(row.get("home_score")), away_score=self._int(row.get("away_score")),
            )
            out.append(rep)
        return out
