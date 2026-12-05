"""Name normalisation, season labelling and small shared helpers."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timezone

# Club-name tokens that differ between sources but carry no identity.
_TEAM_NOISE = {
    "fc", "cf", "afc", "ac", "as", "ssc", "sc", "fk", "sv", "vfl", "vfb", "tsg",
    "us", "ud", "cd", "rc", "ca", "fsv", "bsc", "cfc", "ssd", "usc", "ogc", "rcd",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_text(s: str) -> str:
    """Lowercase, accent-free, punctuation-free, single-spaced."""
    s = strip_accents(s or "").lower().replace("'", "").replace("’", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class Aliases:
    """Alias tables loaded from config/aliases.toml."""

    def __init__(self, teams: dict[str, str] | None = None, players: dict[str, str] | None = None):
        self._teams = {self._team_key(k): self._team_key(v) for k, v in (teams or {}).items()}
        self._players = {norm_text(k): norm_text(v) for k, v in (players or {}).items()}

    @staticmethod
    def _team_key(name: str) -> str:
        tokens = norm_text(name).split()
        kept = [t for t in tokens if t not in _TEAM_NOISE]
        # Drop short numeric tokens ("Mainz 05", "Hoffenheim 1899") unless nothing else remains.
        no_num = [t for t in kept if not (t.isdigit() and len(t) <= 4)]
        out = no_num or kept or tokens
        return " ".join(out)

    def team(self, name: str) -> str:
        key = self._team_key(name)
        return self._teams.get(key, key)

    def player(self, name: str) -> str:
        key = norm_text(name)
        return self._players.get(key, key)


def same_player(a: str, b: str, aliases: Aliases | None = None) -> bool:
    """True when two spellings plausibly name the same player.

    Handles accents/case/punctuation, configured aliases, and the common
    "K. Mbappe" vs "Kylian Mbappe" initial form (same surname, matching initial).
    It deliberately does NOT do fuzzy matching: a false "same" would hide a
    real dispute, while a false "different" is visible and fixable via aliases.
    """
    al = aliases or Aliases()
    na, nb = al.player(a), al.player(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = na.split(), nb.split()

    def initial_form(t: list[str]) -> bool:
        return len(t) >= 2 and len(t[0]) == 1

    for x, y in ((ta, tb), (tb, ta)):
        if initial_form(x) and not initial_form(y) and x[-1] == y[-1] and x[0] == y[0][0]:
            return True
    return False


def slugify(name: str) -> str:
    return norm_text(name).replace(" ", "-") or "unknown"


def season_start_year(comp: dict, d: date) -> int:
    """First calendar year of the season that contains date ``d``."""
    if comp["season_style"] == "calendar":
        return d.year
    start_month = int(comp.get("season_start_month") or 7)
    return d.year if d.month >= start_month else d.year - 1


def season_label(comp: dict, start_year: int) -> str:
    if comp["season_style"] == "calendar":
        return str(start_year)
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def parse_date(value: str) -> date:
    """Accepts YYYY-MM-DD or a full ISO timestamp."""
    value = (value or "").strip()
    if not value:
        raise ValueError("empty date")
    return date.fromisoformat(value[:10])


def is_http_url(u: str | None) -> bool:
    return bool(u) and re.match(r"^https?://[^\s]+$", u or "", re.I) is not None
