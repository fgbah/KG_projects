"""Adapter registry. To add a source, write a module here and register it below."""

from .csv_awards import CsvAwardAdapter
from .csv_ratings import CsvRatingAdapter
from .football_data import FootballDataAdapter
from .json_awards import JsonAwardAdapter
from .api_football_ratings import ApiFootballRatingAdapter

FIXTURE_ADAPTERS = {
    "football_data": FootballDataAdapter,
}

AWARD_ADAPTERS = {
    "csv_awards": CsvAwardAdapter,
    "json_awards": JsonAwardAdapter,
}

RATING_ADAPTERS = {
    "csv_ratings": CsvRatingAdapter,
    "api_football_ratings": ApiFootballRatingAdapter,
}


def build_adapter(source_cfg: dict, settings: dict, root=None):
    name, role = source_cfg["adapter"], source_cfg["role"]
    if role == "fixtures":
        cls = FIXTURE_ADAPTERS.get(name)
        if cls is None:
            raise KeyError(f"no fixtures adapter named {name!r}")
        return cls(source_cfg, settings)
    if role == "ratings":
        cls = RATING_ADAPTERS.get(name)
        if cls is None:
            raise KeyError(f"no ratings adapter named {name!r}")
        return cls(source_cfg, settings, root)
    cls = AWARD_ADAPTERS.get(name)
    if cls is None:
        raise KeyError(f"no awards adapter named {name!r}")
    return cls(source_cfg, settings, root)
