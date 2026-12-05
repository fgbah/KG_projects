"""SQLite storage: schema, connection helper, small query helpers."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS competitions (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, short TEXT, country TEXT,
    kind TEXT NOT NULL, gender TEXT NOT NULL, season_style TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    competition_id TEXT NOT NULL REFERENCES competitions(id),
    season TEXT NOT NULL,
    season_start INTEGER NOT NULL,
    match_date TEXT,                 -- UTC kickoff date, YYYY-MM-DD (NULL while postponed w/o date)
    kickoff_utc TEXT,
    home TEXT NOT NULL, away TEXT NOT NULL,
    home_norm TEXT NOT NULL, away_norm TEXT NOT NULL,
    home_score INTEGER, away_score INTEGER, score_detail TEXT,
    status TEXT NOT NULL,            -- scheduled|finished|postponed|abandoned|suspended|cancelled|awarded
    fixture_source TEXT,
    is_demo INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_matches_pair ON matches(competition_id, season_start, home_norm, away_norm);
CREATE INDEX IF NOT EXISTS idx_matches_date ON matches(match_date);

CREATE TABLE IF NOT EXISTS match_refs (
    provider TEXT NOT NULL, ref TEXT NOT NULL, match_id TEXT NOT NULL REFERENCES matches(id),
    PRIMARY KEY (provider, ref)
);

CREATE TABLE IF NOT EXISTS award_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT NOT NULL REFERENCES matches(id),
    source_id TEXT NOT NULL,         -- configured source (e.g. curated-csv)
    source_name TEXT NOT NULL,       -- human name of who reported it
    tier INTEGER NOT NULL,
    player TEXT NOT NULL,
    team TEXT,
    award_name TEXT NOT NULL,        -- exactly as the source calls it
    url TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (match_id, source_id, source_name)
);
CREATE INDEX IF NOT EXISTS idx_reports_match ON award_reports(match_id);

CREATE TABLE IF NOT EXISTS player_ratings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT NOT NULL REFERENCES matches(id),
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    player_key TEXT NOT NULL,
    provider_player_id TEXT,
    player TEXT NOT NULL,
    team TEXT,
    rating REAL NOT NULL,
    scale_min REAL NOT NULL,
    scale_max REAL NOT NULL,
    minutes INTEGER,
    url TEXT NOT NULL,
    source_logo_url TEXT,
    retrieved_at TEXT NOT NULL,
    UNIQUE (match_id, source_id, source_name, player_key)
);
CREATE INDEX IF NOT EXISTS idx_player_ratings_match ON player_ratings(match_id);
CREATE INDEX IF NOT EXISTS idx_player_ratings_source_player ON player_ratings(source_id, player_key);

CREATE TABLE IF NOT EXISTS rating_fetches (
    source_id TEXT NOT NULL,
    provider_fixture_id TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (source_id, provider_fixture_id)
);

CREATE TABLE IF NOT EXISTS report_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER NOT NULL, changed_at TEXT NOT NULL,
    field TEXT NOT NULL, old TEXT, new TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS match_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, match_id TEXT NOT NULL, changed_at TEXT NOT NULL,
    field TEXT NOT NULL, old TEXT, new TEXT
);

-- Manual corrections. An override always needs a source URL and a note.
CREATE TABLE IF NOT EXISTS overrides (
    match_id TEXT PRIMARY KEY REFERENCES matches(id),
    player TEXT NOT NULL, team TEXT, award_name TEXT, source_url TEXT NOT NULL,
    note TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT
);

CREATE TABLE IF NOT EXISTS resolutions (
    match_id TEXT PRIMARY KEY REFERENCES matches(id),
    status TEXT NOT NULL,            -- verified|unverified|disputed|none|not_applicable
    player TEXT, player_slug TEXT, team TEXT, award_name TEXT,
    verified_by TEXT NOT NULL DEFAULT '[]',
    conflicts TEXT NOT NULL DEFAULT '[]',
    note TEXT, resolved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_resolutions_slug ON resolutions(player_slug);

CREATE TABLE IF NOT EXISTS source_state (
    source_id TEXT PRIMARY KEY, consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_success TEXT, last_error TEXT, last_attempt TEXT, next_allowed_after TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT,
    trigger TEXT, status TEXT NOT NULL, summary TEXT
);

CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, run_id INTEGER, level TEXT NOT NULL,
    source_id TEXT, competition_id TEXT, message TEXT NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_at ON event_log(at);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    if str(path) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    rating_columns = {r["name"] for r in conn.execute("PRAGMA table_info(player_ratings)")}
    if "source_logo_url" not in rating_columns:
        conn.execute("ALTER TABLE player_ratings ADD COLUMN source_logo_url TEXT")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return conn


def sync_competitions(conn: sqlite3.Connection, competitions: list[dict]) -> None:
    """Mirror config/competitions.toml into the DB so exports are self-contained."""
    for c in competitions:
        conn.execute(
            """INSERT INTO competitions (id, name, short, country, kind, gender, season_style, enabled)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, short=excluded.short,
                 country=excluded.country, kind=excluded.kind, gender=excluded.gender,
                 season_style=excluded.season_style, enabled=excluded.enabled""",
            (c["id"], c["name"], c.get("short"), c.get("country"), c["kind"], c["gender"],
             c["season_style"], 1 if c.get("enabled") else 0),
        )
    conn.commit()


def log_event(conn, level: str, message: str, *, run_id=None, source_id=None,
              competition_id=None, detail=None, at: str | None = None) -> None:
    from .util import iso, utcnow
    conn.execute(
        "INSERT INTO event_log (at, run_id, level, source_id, competition_id, message, detail) VALUES (?,?,?,?,?,?,?)",
        (at or iso(utcnow()), run_id, level, source_id, competition_id, message,
         json.dumps(detail) if detail is not None else None),
    )
    conn.commit()


def set_meta(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
    conn.commit()


def get_meta(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default
