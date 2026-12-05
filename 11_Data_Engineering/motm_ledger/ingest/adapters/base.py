"""Adapter contracts. A source is a small class that turns "competition + season"
into plain records. Adapters never touch the database or the website."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MatchRecord:
    provider: str                    # source id, e.g. "football-data"
    ref: str | None                  # provider's own match id, used for de-duplication
    competition_id: str
    season: str                      # label, e.g. "2025-26"
    season_start: int
    date: str | None                 # YYYY-MM-DD (UTC kickoff date)
    kickoff_utc: str | None
    home: str
    away: str
    home_score: int | None
    away_score: int | None
    status: str                      # scheduled|finished|postponed|abandoned|suspended|cancelled|awarded
    score_detail: str | None = None  # e.g. "a.e.t.", "pens 4-3"


@dataclass
class AwardReport:
    source_id: str
    source_name: str                 # who reported it (shown on the site)
    tier: int
    competition_id: str
    date: str                        # YYYY-MM-DD, matched to a fixture with +/-1 day tolerance
    home: str
    away: str
    player: str
    award_name: str                  # exactly as the source calls it
    url: str                         # evidence link (required)
    team: str | None = None
    season_start: int | None = None
    home_score: int | None = None    # optional: lets a curated row create a missing fixture
    away_score: int | None = None


@dataclass
class PlayerRating:
    """One source's numeric rating for one player in one match.

    Ratings stay source-specific: a 7.4 from one provider is not blended with a
    7.4 from another provider because their scales and algorithms may differ.
    """

    source_id: str
    source_name: str
    competition_id: str
    date: str
    home: str
    away: str
    player: str
    rating: float
    scale_min: float
    scale_max: float
    url: str
    source_logo_url: str | None = None
    team: str | None = None
    minutes: int | None = None
    season_start: int | None = None
    provider_player_id: str | None = None
    provider_fixture_id: str | None = None


@dataclass
class RatingBatch:
    """Player ratings plus provider fixture IDs fully checked by this fetch."""

    ratings: list[PlayerRating]
    fetched_fixture_ids: list[str]
    fixtures: list[MatchRecord]


class AdapterError(Exception):
    """A source-level failure worth logging; the run carries on with other sources."""


class FixtureAdapter:
    """role = "fixtures": matches, scores and statuses only."""

    def __init__(self, source_cfg: dict, settings: dict):
        self.cfg = source_cfg
        self.settings = settings
        self.id = source_cfg["id"]

    def supports(self, comp: dict) -> bool:
        raise NotImplementedError

    def fetch_matches(self, comp: dict, season_start: int, fetcher) -> list[MatchRecord]:
        raise NotImplementedError


class AwardAdapter:
    """role = "awards": who won the player-of-the-match award, with evidence."""

    # True when one successful fetch returns *every* report the source stands behind for
    # that competition+season, so a report that disappears can be treated as withdrawn.
    authoritative = False

    def __init__(self, source_cfg: dict, settings: dict, root=None):
        self.cfg = source_cfg
        self.settings = settings
        self.root = root
        self.id = source_cfg["id"]
        self.authoritative = bool(source_cfg.get("authoritative", self.authoritative))

    def supports(self, comp: dict) -> bool:
        return True

    def fetch_reports(self, comp: dict, season_start: int, fetcher) -> list[AwardReport]:
        raise NotImplementedError


class RatingAdapter:
    """role = "ratings": source-specific numeric player ratings, never awards."""

    def __init__(self, source_cfg: dict, settings: dict, root=None):
        self.cfg = source_cfg
        self.settings = settings
        self.root = root
        self.id = source_cfg["id"]

    def supports(self, comp: dict) -> bool:
        return True

    def fetch_ratings(self, comp: dict, season_start: int, fetcher, *,
                      known_fixture_ids: set[str], request_budget: int) -> RatingBatch:
        raise NotImplementedError
