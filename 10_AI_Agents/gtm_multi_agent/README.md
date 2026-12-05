# Multi-Agent Market Research & GTM Planning -- n8n + CrewAI

Two implementations of the same four-agent system (**Head Planner**, **Research Agent**,
**Analyst Agent**, **Strategy Agent**), built on **one shared research toolkit** so a difference in
output reflects the orchestration platform, not divergent business logic.

```
Trigger/Brief -> Head Planner -> Research Agent -> Analyst Agent -> Strategy Agent -> Docs Writer
                 (plans         (web_search +      (tables,          (ICPs, value      (validate,
                  questions)     fetch_page,         pricing           prop, channels,   references,
                                 SerpAPI)             matrix, SWOT)     30-60-90 plan)    md/html/pdf,
                                                                                          Google Doc)
```

## In this repository

This project was built and run as a Google Colab notebook, [`GTM_MultiAgent_Capstone.ipynb`](GTM_MultiAgent_Capstone.ipynb), which writes out every file below. They are extracted here so the code can be browsed directly:

| Path | What it is |
|---|---|
| `shared/` | the shared research toolkit (`gtm_core.py`), Google Docs export (`gdocs.py`), the MCP server (`mcp_server.py`) and test fixtures |
| `tests/` | 18 unit and scenario tests for the shared toolkit and MCP server |
| `n8n/` | `build_workflow.py` and the 26-node workflow it generates, `gtm_workflow.json` |
| `gtm_crewai/` | the CrewAI project (`uv`, `src/` layout): agents, tasks, Flow, CLI, Streamlit chatbot, 10 tests |

**Re-verified in this repository (December 2026):** with no API keys and the MCP server in offline mode, all 18 toolkit tests and all 10 CrewAI tests pass. The n8n workflow JSON regenerates with 26 nodes.

## 1. Architecture

### 1.1 The shared toolkit (`shared/gtm_core.py`)

Everything that isn't "which platform orchestrates the agents" lives in one Python module, used by
**both** pipelines:

- **Search**: SerpAPI -> Tavily -> DuckDuckGo (`ddgs`) fallback chain, with a SQLite cache
  (reproducibility: a cached query returns byte-identical results on a re-run) and exponential
  backoff with jitter on 429/5xx (API rate-limit mitigation).
- **Evidence registry**: every URL touched gets a stable ID (`E-xxxxxx`, a hash of its normalised
  URL) and a **source tier** (`primary` for registered vendor/competitor domains and
  `.gov`/`.edu`, `top_tier` for a curated press/analyst list, `secondary`/`low` otherwise).
- **Page snapshots**: `fetch_page` stores the extracted text plus a timestamp and content hash to
  disk, so a source going offline later doesn't break a document that already cited it
  (source-volatility mitigation).
- **Link checking**: HEAD (falling back to GET) on every cited URL, classified as
  `ok` / `restricted` (bot-blocked, not broken) / `broken` / `unreachable`.
- **Citation validation**: flags any `E-xxxxxx` ID that isn't a real, registered evidence ID
  (hallucination guard), and flags lines with numbers/`$`/`%` that have **no** citation and no
  `[Assumption]` tag.
- **Document finalisation**: appends a References table and renders Markdown -> HTML -> PDF with
  one shared CSS, so both pipelines' documents look identical.
- **Google Docs publishing** (`shared/gdocs.py`): uploads the finalised HTML to Drive with
  `mimeType=application/vnd.google-apps.document`, which makes Drive **convert** it into a real Doc
  (headings, tables and links intact) rather than inserting literal text. Three credential paths,
  tried in order: a service account (`GOOGLE_SERVICE_ACCOUNT_JSON`, headless -- what the MCP server
  / n8n use), a stored OAuth token (`GOOGLE_OAUTH_TOKEN_JSON`), or Colab's interactive
  `auth.authenticate_user()`. If none are configured, publishing fails gracefully and the run still
  has its local PDF -- the brief explicitly allows PDF as the export option.
- **KPIs & cost**: `compute_kpis()` turns findings + the validation report into the six KPI rows
  from the brief; `estimate_cost()` is a per-model USD/token table for the cost-cap KPI.

### 1.2 The MCP server (`shared/mcp_server.py`)

A `FastMCP` server (`gtm-research`) exposing the toolkit as 10 tools over **streamable HTTP** with
stateless JSON responses, so a tool can be tested with a single `curl` and no session handshake:

```bash
curl -s -X POST http://127.0.0.1:8811/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"web_search","arguments":{"query":"otter.ai pricing","num_results":3}}}'
```

Tools: `web_search`, `fetch_page`, `check_links`, `register_official_domains`, `get_evidence`,
`validate_citations`, `finalize_document`, `publish_google_doc`, `save_run_report`, `server_status`.
Every call is logged (tool name, args, latency, ok/error) to SQLite and `logs/mcp_calls.jsonl` --
that's the "observability" the brief asks for, queryable via `server_status` or
`gtm_core.tool_call_stats()`.

### 1.3 n8n implementation (`n8n/gtm_workflow.json`)

26 nodes: a Manual Trigger and a Set node holding the brief, then **four `AI Agent` nodes**
(Head Planner, Research, Analyst, Strategy -- each with its own `OpenAI Chat Model` sub-node), an
`MCP Client Tool` sub-node per agent scoped to just the tools that agent should have (Research gets
`web_search`+`fetch_page`+`get_evidence`; Analyst gets `fetch_page`+`get_evidence`; Strategy gets
only `get_evidence`), and a dedicated `SerpAPI` tool sub-node on the Research agent. The tail is
deterministic (Code + HTTP Request nodes): assemble the draft, call `finalize_document` on the MCP
server, compute KPIs, branch on an `If` node, publish or flag, then always save a run report. A
disconnected `Error Trigger` -> `Log Error` branch demonstrates the logging path (see Setup for how
to wire it as this workflow's own error workflow).

Every HTTP Request node has `retryOnFail: true, maxTries: 4, waitBetweenTries: 2000` set --
that's the "retries" requirement, verifiable by reading the node JSON itself.

### 1.4 CrewAI implementation (`gtm_crewai/`, a `uv` project)

A `uv`-managed Python project (`pyproject.toml` + `uv.lock` + `src/` layout) with the **same**
four agents built from `config/agents.yaml` / `config/tasks.yaml`, chained with a **CrewAI Flow**
(`src/gtm_crewai/flow.py`) using `@start`/`@listen`/`@router`/`or_` -- the brief's explicit "Flows
for hand-offs" requirement. Every interim output (questions, findings, tables, markdown, KPIs)
lives on the Flow's typed `GTMState`, so a failure in a later stage never loses earlier work.

Tool wiring deliberately mirrors n8n: each agent gets an `MCPServerHTTP(url=..., tool_filter=...)`
scoped to the same tool subset, via CrewAI's native `Agent(mcps=[...])` field; the Research agent
additionally gets `SerpApiGoogleSearchTool()` -- but only when `SERPAPI_API_KEY` is set, since that
tool raises at *construction* time otherwise. Research still works without it: the MCP server's own
`web_search` has its own SerpAPI -> Tavily -> DuckDuckGo chain.

The deterministic tail (`assemble_and_finalize` -> `check_kpis` -> `publish`/`flag` ->
`save_report`) calls `gtm_core` / `gdocs` **directly** -- no HTTP hop, since the Flow runs in the
same Python process. That's also why CrewAI can use Colab's interactive Google auth directly,
while n8n (a separate process) needs the service-account path. See Section 5 for more on this.

`app.py` is a small Streamlit chatbot (brief -> live agent-handoff log -> links to the finished
plan) -- the "CrewAI chatbot" the brief asks for screenshots of; `main.py` has an equivalent
terminal `chat` command if you'd rather screenshot a CLI.

## 2. Setup (Ubuntu VM)

```bash
# Node.js + n8n
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs
npm install n8n@2.20.0            # pin a version known to work with this workflow JSON

# Python + uv (for CrewAI)
curl -LsSf https://astral.sh/uv/install.sh | sh
cd gtm_crewai && uv sync           # installs crewai, crewai-tools[mcp], serpapi, streamlit, ...

# Shared MCP server (used by BOTH pipelines)
cd ../shared && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# requirements.txt pins mcp<2: MCP SDK 2.x renamed FastMCP, which mcp_server.py uses
```

### 2.1 API keys / credentials

| Variable | Required by | Notes |
|---|---|---|
| `OPENAI_API_KEY` | both | the four agents' LLM |
| `SERPAPI_API_KEY` | both (optional) | dedicated SerpAPI tool; MCP `web_search` falls back without it |
| `TAVILY_API_KEY` | both (optional) | second fallback in the MCP search chain |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | MCP server / n8n | headless Google Docs publishing (path or inline JSON) |

Set these on the **MCP server's** environment (n8n reaches Google Docs only through the MCP
server, so n8n itself needs no Google credential at all); set `OPENAI_API_KEY`/`SERPAPI_API_KEY` on
whichever process runs the agents (n8n credentials UI, or the CrewAI process's environment).

### 2.2 Start the MCP server

```bash
cd shared && GTM_DATA_DIR=./data GTM_OUTPUT_DIR=./outputs .venv/bin/python mcp_server.py
curl http://127.0.0.1:8811/health   # {"status":"ok","service":"gtm-research",...}
```

### 2.3 Import and configure the n8n workflow

```bash
n8n import:workflow --input=n8n/gtm_workflow.json
n8n start
```

Then, in the n8n editor: open each `OpenAI Chat Model` sub-node and select/create your OpenAI
credential; open the `SerpAPI` tool node and select/create a SerpApi credential. To activate the
error-logging branch, open workflow Settings and set **Error Workflow** to this same workflow (a
workflow can't reference its own not-yet-assigned ID at export time, so this is a one-time,
post-import step).

### 2.4 Run CrewAI

```bash
cd gtm_crewai
uv run python -m gtm_crewai.main run                 # one-shot, default brief
uv run python -m gtm_crewai.main chat                 # terminal chatbot
uv run streamlit run app.py                           # chatbot UI (screenshot this)
```

## 3. Testing

| Layer | Where | What it covers |
|---|---|---|
| Unit tests (mocked SerpAPI/HTTP/Drive) | `tests/test_gtm_core.py` (18 tests) | URL normalisation, source tiering, retry/backoff, fetch+snapshot+cache, link states, citation validation (golden case), document finalisation, KPIs/cost, Google Docs publish (service-account + graceful-failure paths) |
| MCP round-trip | `tests/test_gtm_core.py::test_mcp_server_roundtrip_offline` | spins up the real server as a subprocess, calls `tools/list` and `tools/call` over HTTP |
| CrewAI construction + Flow tail | `gtm_crewai/tests/test_crew.py` (10 tests) | agent/task wiring from the YAML configs, per-agent MCP tool filters, JSON-with-fences parsing, and the deterministic Flow tail against a **live** MCP server |
| n8n structural validation | manual, see below | real `n8n import:workflow` + `export:workflow` round-trip, plus an `n8n execute` attempt |
| Scenario / golden tests | `test_validate_citations_golden`, `test_kpis_and_cost` | fixed inputs with hand-computed expected KPI/validation output |
| Manual MCP tool tests | `curl`, see Section 1.2 | every tool called standalone before wiring it into either pipeline |

Run everything:
```bash
cd shared && GTM_DATA_DIR=/tmp/t .venv/bin/python -m pytest ../tests -q        # 18 passed
cd gtm_crewai && uv run pytest tests -q                                       # 10 passed (needs MCP server running)
```

### 3.1 n8n validation performed

Since CI can't click through the n8n UI, the workflow JSON was validated against a **real, locally
installed n8n 2.20.0**: `import:workflow` succeeded, `export:workflow` round-tripped all 26 nodes
and 24 connection sources with every node type intact, and `n8n execute` was run end-to-end -- it
correctly reached the MCP server over HTTP (confirmed server-side: the three competitor domains
were actually registered in the evidence database) and only stopped at the `Head Planner` node's
missing OpenAI credential, which is the expected, correct failure point before you add your own key.

### 3.2 Error resolutions (real bugs found while building this)

- **n8n expression delimiter collision**: nested JSON-RPC payloads like
  `{jsonrpc:'2.0', ..., params:{arguments:{domains: [...]}}}` end in several consecutive `}`
  characters. n8n's `{{ }}` expression parser matches the *first* `}}` substring it finds, so it was
  silently truncating these expressions mid-object and raising `invalid syntax`. Fixed by inserting
  a space after every `}` in the generated expression body, so `}}` never appears except at the true
  delimiter -- confirmed by a real `n8n execute` run, not just a visual read of the JSON.
- **Missing `Path` import in `gdocs.py`**: `publish_finalized_html` used `Path(...)` without
  importing it, so every call failed with `NameError` regardless of credentials. Only caught because
  `publish_google_doc` was tested live over the MCP server rather than assumed correct from a read;
  a regression test (`test_publish_finalized_html_end_to_end`) now covers the real upload path with
  a mocked service account and Drive client.

## 4. KPI reporting

`finalize_document`'s `validation` object plus `compute_kpis()` produce the brief's six rows
(coverage, source quality, broken links, latency, cost, plus rubric/reproducibility when supplied)
in a single consistent format, written to `outputs/<run_id>/run_report.json` by both pipelines'
"Save Run Report" step. n8n recomputes the two parts that need JS (coverage from its parsed
findings, latency from its own timestamp) but calls the **same** MCP `finalize_document`/
`validate_citations` logic for everything else; CrewAI calls `compute_kpis()` directly. A
reproducibility check across repeated runs is available via `gtm_core.reproducibility(md_a, md_b)`
(Dice coefficient over cited (evidence ID, figure) pairs).

## 5. n8n vs. CrewAI -- comparison

| | n8n | CrewAI |
|---|---|---|
| Orchestration | Visual graph; AI Agent nodes + Code/HTTP nodes | Python `Flow` (`@start`/`@listen`/`@router`) |
| Reaches shared logic via | MCP over HTTP (separate process) | MCP (agent tool calls) **and** direct Python import (deterministic steps) |
| Google Docs auth | Only via MCP server's service account (n8n itself needs no Google credential) | Direct -- can use Colab's interactive auth in addition to the service-account path |
| Per-agent tool scoping | `MCP Client Tool` sub-node's `includeTools` per agent | `MCPServerHTTP(tool_filter=...)` per agent |
| Retries | Per-node `retryOnFail`/`maxTries` (declarative) | `with_backoff()` inside `gtm_core` (imperative, shared code) |
| Editing | Visual canvas, good for non-engineers | Code review / git diffs, good for engineers |
| Validated here | Real `import`/`export`/`execute` round-trip | Real construction + Flow-tail dry run |
| Cost/latency at scale | *(fill in after a real paid run: both pipelines write `run_report.json` with the same KPI shape, so the numbers are directly comparable once you have an OpenAI/SerpAPI key)* | |

Both pipelines reuse the exact same `gtm_core.py`, so any divergence between their two generated
GTM plans for the same brief is attributable to the LLM/orchestration layer, not to different
research or validation logic underneath.

## 6. Risks & mitigations -- where each one lives

| Risk (from the brief) | Mitigation | Where |
|---|---|---|
| Source volatility | search cache (TTL) + page snapshots + timestamps on every evidence row | `gtm_core.search`, `fetch_page` |
| API rate limits | exponential backoff + jitter; SerpAPI -> Tavily -> ddgs fallback chain | `gtm_core.with_backoff`, `search` |
| Hallucinations | every claim needs a real evidence ID; `[Assumption]` tag for non-cited judgment calls; `validate_citations` flags both | `gtm_core.validate_citations`, agent prompts in `tasks.yaml` |
| Formatting drift | one shared `finalize_document()`/CSS used by both pipelines | `gtm_core.render_html`, `finalize_document` |
| Cost overruns | `estimate_cost()`, a KPI row with a budget cap, and narrow tool scoping per agent (fewer unnecessary calls) | `gtm_core.estimate_cost`, `compute_kpis` |

## 7. Submission checklist

- [x] Exported n8n workflow JSON -- `n8n/gtm_workflow.json` (import/export/execute-validated)
- [x] CrewAI project files, `uv` structure -- `gtm_crewai/` (`pyproject.toml`, `uv.lock`, `src/`)
- [ ] Sample Google Docs output -- publish once with real `GOOGLE_SERVICE_ACCOUNT_JSON` configured;
      until then, `outputs/<run_id>/*.pdf` is the "with PDF option" fallback the brief allows
- [ ] CrewAI chatbot screenshots -- run `streamlit run app.py` (or `main.py chat`) and screenshot
- [x] This README -- architecture, setup, testing notes, error resolutions, comparison
