# Data Engineering

| Project | What it does | Stack |
|---|---|---|
| [`motm_ledger/`](motm_ledger/) | **Man of the Match Ledger.** An ingestion agent discovers fixtures, collects Man of the Match awards and player ratings from several sources, verifies them, writes everything to SQLite with an audit log, and exports JSON for a static website showing award totals and rating averages. | Python 3.11 (standard library only), SQLite, plain HTML/CSS/JS, GitHub Actions |

The data shipped in `motm_ledger/web/data/` is generated demo data (`"mode": "demo"`). To build a real dataset, run the ingestion pipeline as described in the project README. The `update.yml` workflow is included for reference; it only runs when the project sits at the root of its own repository.
