# Man of the Match Ledger

A website that records **Man of the Match / Player of the Match** awards and source-specific player ratings for matches in configured competitions. It shows award totals, provider rating averages and links each record to its source.

It has two independent halves:

```
 sources ──► ingest/ (Python agent) ──► var/motm.sqlite ──► export ──► web/data/*.json ──► web/ (static site)
 fixtures · award reports · ratings         fixtures, awards, ratings       meta.json
 football-data.org · curated CSV            resolutions, audit log           competitions.json
 API-Football (optional) · curated ratings                                   matches.json
```

- **Ingestion** (`ingest/`, standard-library Python 3.11+, no dependencies) discovers matches, finds award reports and player ratings, verifies awards and writes a SQLite database, then exports three JSON files.
- **Website** (`web/`, plain HTML/CSS/JS, no build step) only reads those JSON files. It can be hosted anywhere static files can be served. Sources can be changed or added without touching it.

## Assumptions

| Question | Decision |
|---|---|
| Men's or women's? | **Men's competitions are on.** Women's (UEFA Women's Champions League, Women's World Cup, Women's Euro) are defined in the config with `enabled = false`, ready to switch on once a source covers them. |
| UEFA | Champions League, Europa League, Conference League, European Championship, Nations League. |
| FIFA | World Cup, Club World Cup. |
| What counts as an award? | The award exactly as the source names it ("Man of the Match", "Player of the Match", …), stored in `award_name`. Nothing is derived from ratings or statistics. |
| Dates | Kickoff date in UTC. Reports are matched to fixtures within ±1 day to absorb time-zone differences. |
| Year vs season | Both are first-class and always labelled. See [Calendar year or season](#calendar-year-or-season). |

The list lives in `config/competitions.toml`. Add, remove or disable a competition there; no code changes.

## Quick start (demo data)

Requires Python 3.11+.

```sh
make demo      # builds var/demo.sqlite and exports web/data (fictional clubs and players)
make serve     # http://localhost:8000
```

Demo data is **entirely fictional**: made-up clubs, players, scores, and source links on the reserved `.invalid` domain. The site shows a purple "Demo data" banner and tags every demo match. The repository ships with this demo export in `web/data/` so the site opens straight away. Do not open `index.html` from disk (`file://`); browsers block the data requests, so use `make serve`.

## Live data

1. **Set a real contact** in `config/sources.toml` (`user_agent`). Many sites require one; the run warns while it still has the placeholder.
2. **Get a free football-data.org key** (https://www.football-data.org/client/register) and export it:
   ```sh
   export FOOTBALL_DATA_API_KEY=your_key
   ```
   If you enable `api-football-ratings`, also set `API_FOOTBALL_KEY` from the API-Football dashboard.
3. Run an update:
   ```sh
   make update            # = python3 -m ingest run
   python3 -m ingest run --competition premier-league --seasons-back 0
   python3 -m ingest run --dry-run      # fetch and report, write nothing
   ```
   Live data goes to `var/motm.sqlite`. The command refuses to write live rows into a database that contains demo data, and the reverse, so the two cannot mix.
4. Check health at any time: `make status` or the site's **About** page.

### Scheduling

- **GitHub Actions** (included): `.github/workflows/update.yml` runs every 6 hours, runs the tests, collects, commits `var/motm.sqlite` and `web/data`, and deploys `web/` to GitHub Pages. Enable Pages (Source: GitHub Actions), add `FOOTBALL_DATA_API_KEY`, and add `API_FOOTBALL_KEY` only if you enable that ratings source.
- **Cron / VPS**: `scripts/update.sh` (crontab example inside). A lock file prevents overlapping runs.

Once live data is exported the demo banner disappears. Until a key is set, a scheduled run reports a failed source and the site shows a visible "problems" banner rather than stale or invented data.

## Data sources and what they can and cannot do

| Source id | Role | Trust tier | Notes |
|---|---|---|---|
| `football-data` | Fixtures, scores, match status | 2 | football-data.org v4 API with a free key. **It does not provide player-of-the-match awards.** Configured here for PL, PD, BL1, SA, FL1, CL, EC and WC. Which competitions it returns depends on your plan; unsupported ones are skipped and logged. Rate limit (10 requests/minute on the free tier) is respected. |
| `curated-csv` | Awards | 3 (per-row override 1–3) | `data/curated/awards.csv`. Each row must carry the URL of the page that shows the award. This is the compliant route for official pages whose terms do not allow automated scraping: a person reads the official match report and records it. |
| `provider-json` | Awards | 2 | A generic adapter for any licensed JSON API that has a player-of-the-match field. Disabled; the mapping in `config/sources.toml` is an example shape, not a real endpoint. |
| `curated-ratings` | Player ratings | 3 | `data/curated/ratings.csv`. Import publicly viewable ratings with a source link when you are allowed to reuse them. Can preserve BBC, L'Équipe, SofaScore, FotMob and WhoScored as separate sources. |
| `api-football-ratings` | Player ratings | 2 | Optional API-Football v3 adapter. The provider documents a per-match player `rating` field. Disabled by default; needs an `API_FOOTBALL_KEY`, runs only on a manual update, has an 80-request-per-run budget, and its free plan has a 100-request daily quota with limited season availability. |

Tiers: **1** official (competition, governing body, club); **2** trusted data provider whose licence allows this use; **3** curated or community entry.

### Source coverage limits (please read)

- **No free API in the default setup provides awards.** Out of the box the agent discovers matches automatically but awards arrive through the curated CSV or a licensed provider you configure. Until then most matches show "No award found". That is the honest result, not an error.
- **Official award practice varies by competition, and I have not verified it per competition.** Some competitions (for example the Premier League, Bundesliga, Champions League and World Cup) are generally understood to name an official player of the match; others may not, or only through a licensed provider. Confirm each competition's current practice and your provider's terms before relying on coverage. The site never fills a gap by inference.
- **Scraping is off by default.** The HTTP client checks `robots.txt` before fetching any web page, treats an unreadable `robots.txt` as "disallowed", never retries a 401/403 and never tries to get around one. Documented APIs (`kind = "api"`) are used within their published rate limits. Read each site's terms before pointing an adapter at it.
- **The football-data adapter was written to the public v4 documentation and is unit-tested against a sample payload shaped like the documented response, but has not been run against the live service** (no key was available while building). Do a `--dry-run` first.
- **Players are matched by name.** Two sources spelling one player differently (`Vini Jr` vs `Vinicius Junior`) are merged through `config/aliases.toml`; two different players with an identical name would be merged. Add aliases when the run log shows an `unmatched report` or a suspicious dispute.
- Awards can appear hours or days after a match; every run re-checks recent matches.

### Player ratings

- The **Ratings** page calculates each provider's average from its match-level ratings. It keeps provider scales separate: a 7.4 from one provider is not combined with a 7.4 from another.
- API-Football is an automated option. Register for a key, set `API_FOOTBALL_KEY`, then enable `api-football-ratings` in `config/sources.toml`. Its configured date window is the 2026 Ballon d'Or evaluation period (2025-08-03 through 2026-07-19); change `date_from` and `date_to` for another report. The adapter batches up to 20 fixture IDs per request, remembers completed fixtures and caps a manual run at 80 API requests. Run it no more than once a day while backfilling on the free plan. Scheduled six-hour updates skip this manual-only source.
- API-Football's free plan currently advertises 100 requests/day, but limits historical seasons and data coverage by competition. Check the API's live coverage before relying on a competition. Its terms state that API access does not grant publication rights for the underlying data; confirm rights before putting fetched ratings on a public site.
- I could not verify documented public APIs for BBC Sport, L'Équipe, SofaScore, FotMob or WhoScored. The tracker does not call undocumented endpoints or scrape those sites. Where reuse is allowed, enter their ratings in `data/curated/ratings.csv`; include one row per player per match, source name and a link to the public page.
- CSV columns: `competition_id,date,home,away,player,rating,source_name,source_url`; optional columns are `scale_min,scale_max,team,minutes,season_start,provider_player_id,source_logo_url`. Use each provider's native scale. A value outside its declared scale is skipped and logged. For SofaScore, provide its logo URL and a link back to the SofaScore match page when your reuse rights allow it.
- Ratings are descriptive data and do not affect the Man of the Match winner or award verification.

## Verification

Every award is resolved from all active reports for that match:

| Status | Meaning | Counted in totals |
|---|---|---|
| **verified** | All reports name the same player **and** either one tier 1–2 source with a URL reports it, or two distinct sources agree. | Yes |
| **unverified** | One tier-3 source only. | Only if "Include unverified" is ticked |
| **disputed** | Reports name different players. No winner is chosen; all claims with links are shown. | Never |
| **none** | Match finished, no report yet. | – |
| not applicable | Postponed, abandoned, suspended, cancelled or awarded matches. | – |

Reports without a source URL are rejected. A report's retrieval time is stored with it. Nothing is guessed.

### Corrections

Records change when new information appears:

- A source changing its report, a score fix, a postponed game later being played (same match identity, new date), or a report disappearing from an authoritative source all update the record and write to the match's **change history**.
- To settle a dispute or fix a wrong award by hand (a source URL and a note are mandatory):
  ```sh
  python3 -m ingest list --filter disputed
  python3 -m ingest correct <match-id> --player "Full Name" --source-url https://… --note "why"
  python3 -m ingest correct <match-id> --clear        # remove the correction
  python3 -m ingest export
  ```
  Conflicting reports stay visible on the match page.

## Reliability behaviour

- **No duplicates**: matches are identified by provider reference first, then by competition + season + normalised teams + date (±1 day), so spelling variants (`Man City` / `Manchester City FC`) and rescheduled games do not create copies. Rematches within a tournament remain separate matches.
- **Retries**: 429/5xx/network errors retry with exponential backoff and jitter, honour `Retry-After`, and give up after a bounded number of attempts.
- **Isolation**: one failing source or competition never stops the rest. A **circuit breaker** pauses a source after repeated failures (10 minutes doubling to 12 hours).
- **Logging**: warnings and errors go to an `event_log` table, shown on the About page, plus per-source health.
- **Single writer**: a lock prevents two updates running at once.

## Website

Hash-routed single page app: **Totals**, **Matches**, **Competitions** (and detail pages), **Player** pages, **About the data**.

- Filters: calendar year or season, competition, team, player, verification, match status. Filter state is in the URL, so views are shareable.
- Each player total expands to the matches behind it; every match row shows the award name as reported, the verification badge and source links; the match page lists each source with its retrieval time and any conflicting reports.
- The header shows a **freshness indicator** from the last *fully successful* run (green; amber then red when older than `stale_after_hours`, default 36).
- Responsive layout, keyboard accessible, no third-party scripts or fonts (the font is bundled). All data text is HTML-escaped and only `http(s)` links are rendered.

### Calendar year or season

- **Calendar year** (the default, labelled "2026 year to date" for the current year): every match played 1 January to 31 December, whichever season it belongs to. January–May 2026 is in the 2025-26 season but the 2026 year.
- **Season** (switch with the "Totals by" control): all matches in a competition's season, which spans two calendar years for leagues.

Each view carries a coloured banner stating which one you are looking at, its date range, and which seasons it spans.

## Configuration

| File | Purpose |
|---|---|
| `config/competitions.toml` | Competition registry: name, kind, gender, season style, provider codes, `enabled`. |
| `config/sources.toml` | Sources, trust tiers, rate limits, retry/backoff, circuit breaker, `stale_after_hours`, verification threshold. |
| `config/aliases.toml` | Team and player spelling aliases. |
| `data/curated/awards.csv` | Hand-curated awards: `competition_id,date,home,away,player,award_name,source_name,source_url` plus optional `tier,season_start,team,home_score,away_score`. |
| `data/curated/ratings.csv` | Source-specific match ratings, with a citation URL and optional scale, team, minutes and provider IDs. |

### Adding a source

1. Write an adapter in `ingest/adapters/` implementing `fetch_matches` (fixtures), `fetch_reports` (awards), or `fetch_ratings` (player ratings); see `base.py` and the CSV adapters for the shapes.
2. Register it in `ingest/adapters/__init__.py`.
3. Add a `[[source]]` block in `config/sources.toml` with its trust tier and rate limit, and add provider codes to competitions where needed.

New award sources use the existing verification rules. Ratings are stored and displayed separately and never affect award verification.

## Tests

```sh
make test      # 29 Python tests + 14 JavaScript tests
npm install --no-save jsdom   # once, to enable the in-browser render tests
```

They cover verification rules, de-duplication, postponement and correction flows, retry/robots/rate-limit behaviour, CSV validation, source isolation, export and freshness, and render every page of the site.

## Layout

```
ingest/        collection agent, adapters, verification, store, export, CLI
config/        competitions, sources, aliases
data/curated/  hand-curated awards CSV
web/           static site (index.html, css/, js/, fonts/, data/)
var/           SQLite databases (live and demo, kept separate)
scripts/       cron helper
tests/         Python tests (JS tests live in web/tests)
```
