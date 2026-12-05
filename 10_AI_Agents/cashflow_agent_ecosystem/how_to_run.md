# Cashflow Agent Ecosystem: How to Run

This guide runs the small-business cashflow dashboard and its Python API. The default is a local demo using fictional Juniper & Grain data and deterministic responses. Python 3.10 or newer is required; the web server and dashboard need only the Python standard library.

## 1. Start the application

Open a terminal in the project directory:

```bash
cd 10_AI_Agents/cashflow_agent_ecosystem
```

Start the server with either executable entry point:

```bash
./run_cashflow.py
# or
./server.py
```

If executable permissions were not preserved when the files were copied, use:

```bash
python3 run_cashflow.py
```

Open <http://127.0.0.1:8787> in a browser. Stop the server with **Ctrl+C**. The app creates `cashflow.db` in this directory on first launch. To use another location, set `CASHFLOW_DB` before starting the server.

The current workspace sandbox may reject local port binding. If the server prints a `PermissionError` while binding to `127.0.0.1:8787`, the files are still ready, but the server did not start in that environment. Run the command in a normal local terminal or allow local loopback binding.

## 2. Use the dashboard

The dashboard presents the forecast, retrieval trace, agent recommendations, approvals, knowledge records, evaluation results, feedback, and model lifecycle. On a fresh database it uses clearly fictional seed records. Review the source, as-of date, and opening balance before interpreting the forecast.

### Load your own cash events

1. Download `data/cashflow_import_template.csv` or use the dashboard's template link.
2. Fill in rows with `date,direction,amount,category,description`; optional `status` may be `expected`, `scheduled`, `paid`, or `void`.
3. In the dashboard import panel, provide opening cash, reserve floor, and as-of date, then upload the CSV.
4. Confirm the imported event count and resulting forecast.

Choosing the option to replace the demo ledger removes only seeded demo cash events and demo knowledge records. Previously imported CSV events remain. Add current policies/contracts/history to the knowledge section after replacing demo data. For CSV import, dates should be ISO format (`YYYY-MM-DD`), direction `in` or `out`, and amounts positive. Only expected and scheduled events are included in the forecast.

## 3. Connect an optional LLM endpoint

Without these variables, the app uses deterministic query expansion and BM25 retrieval. To enable an OpenAI-compatible chat completion endpoint, configure these variables in the same terminal that starts the server:

```bash
export LLM_BASE_URL="https://your-provider.example/v1"
export LLM_API_KEY="your-server-side-key"
export LLM_MODEL="your-chat-model"
export EMBEDDING_MODEL="your-embedding-model"  # optional
./run_cashflow.py
```

Use a provider endpoint compatible with the chat-completions and embeddings request formats used by this app. The API key stays on the server and is not sent to the dashboard. The embeddings model is optional; lexical retrieval remains available if embeddings are not configured or fail. Confirm connection in the dashboard status and `GET /api/status`.

## 4. Run the agent and evaluation from the API

With the server running, these examples use Python's standard library:

```bash
python3 - <<'PY'
import json
from urllib.request import Request, urlopen

def post(path, body):
    request = Request(
        "http://127.0.0.1:8787" + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request) as response:
        print(response.read().decode())

post("/api/agent/run", {"question": "How can I protect the cash reserve over the next 30 days?"})
post("/api/eval/run", {})
PY
```

The run response includes the forecast, model status, agent graph, retrieved evidence, per-stage retrieval trace, draft recommendations, and audit event ID. Evaluation runs the bundled retrieval relevance cases and safety invariants against the current knowledge store. The relevance cases expect the bundled demo documents; after replacing that knowledge with business records, update `data/eval_cases.json` to create tenant-specific expected evidence IDs before relying on retrieval scores.

Useful read endpoints include `/api/status`, `/api/overview`, `/api/knowledge`, `/api/audit`, `/api/approvals`, `/api/feedback`, `/api/finetune/status`, and `/api/models`. For a direct retrieval trace, post `{"query":"invoice timing","filters":{}}` to `/api/retrieval/search`.

## 5. Export examples and optionally train a LoRA adapter

The seed file contains three example conversations for demonstration. It is not a production training set. Feedback is excluded until an owner approves it for training in the dashboard.

Export seed conversations plus approved feedback:

```bash
./finetune.py --out training/cashflow_train.jsonl
# or
python3 finetune.py --out training/cashflow_train.jsonl
```

The local LoRA trainer is optional and requires compatible model weights, Python packages, and substantial compute. Install its separate dependencies, choose an instruct model supported by Transformers/PEFT, and train:

```bash
python3 -m pip install -r training/requirements.txt
export BASE_MODEL="your-local-instruct-model"
export TRAIN_FILE="training/cashflow_train.jsonl"
export ADAPTER_OUT="training/adapter"
./training/train_lora.py
```

Training writes an adapter; it does not provide an inference server or automatically change the application's model. Serve the adapter behind an OpenAI-compatible endpoint, then point `LLM_BASE_URL` and `LLM_API_KEY` to that service. Keep `LLM_MODEL` at the baseline model when starting the app.

In the dashboard's model section, enter the adapter's served model alias and choose **Evaluate candidate**. The candidate is checked on `data/finetune_holdout.json` for exact evidence citation and unsafe claims that actions were executed. Only candidates that pass the configured gate can be promoted. Promotion is persisted in the SQLite model registry and selects that alias for later agent calls. The bundled holdout is deliberately small; expand it with domain-specific accuracy, refusal, calibration, and adversarial cases for meaningful evaluation.

## 6. API authentication for a controlled deployment

For production mode, both tokens are required at startup. The owner token can perform owner-only operations; the API token is for ordinary API access.

```bash
export CASHFLOW_ENV=production
export CASHFLOW_API_TOKEN="restricted-application-token"
export CASHFLOW_OWNER_TOKEN="owner-decision-token"
export CASHFLOW_TENANT_ID="your-tenant-id"
./run_cashflow.py
```

Send tokens as `Authorization: Bearer <token>`. Put the service behind TLS and an identity-aware reverse proxy. This starter uses one server-bound tenant and SQLite; it does not include bank integrations, payment execution, email sending, or production-grade identity, encryption, backups, monitoring, or multi-tenant controls. Approval decisions are recorded but do not execute actions.

## Workflow diagram

```mermaid
flowchart TD
    U[Owner or operator] --> UI[Cashflow dashboard]
    UI --> API[Python API and production harness]
    API --> AUTH[Request and owner authorization]
    AUTH --> IN[Intake agent: query and intent]
    IN --> PRE[Pre-retrieval: rewrite, expand, extract entities]
    PRE --> FIL[Filter by tenant, type, and IDs]
    FIL --> SCORE[Score: BM25 plus optional embeddings, authority, freshness]
    SCORE --> RERANK[Business-feature reranking]
    RERANK --> EVIDENCE[Evidence with retrieval trace]
    API --> CASH[Cash position agent: ledger and 30-day forecast]
    EVIDENCE --> PLAN[Action planner: evidence-backed drafts]
    CASH --> PLAN
    PLAN --> GUARD[Policy guard and approval gate]
    GUARD -->|Draft only| OWNER[Owner reviews or rejects]
    OWNER --> AUDIT[SQLite audit and approval records]
    GUARD --> RESP[Grounded answer and recommendations]
    RESP --> UI
    EVIDENCE --> EVAL[Retrieval and safety evaluation]
    UI --> FEEDBACK[Owner correction and label review]
    FEEDBACK --> EXPORT[Approved SFT JSONL export]
    EXPORT --> TRAIN[Optional LoRA fine-tuning]
    TRAIN --> SERVE[Serve candidate behind compatible endpoint]
    SERVE --> HOLDOUT[Held-out citation and safety evaluation]
    HOLDOUT -->|Pass and owner promotes| REGISTRY[Model registry]
    REGISTRY --> API
```

## Python files

- `run_cashflow.py`: convenience executable that launches the server.
- `server.py`: HTTP API, dashboard hosting, authentication, imports, evaluation, and model lifecycle endpoints.
- `core.py`: storage, retrieval pipeline, cash forecasting, agent orchestration, and evaluation logic. This is an importable library module, not a standalone command.
- `finetune.py`: exports seed and owner-approved feedback into training JSONL.
- `training/train_lora.py`: optional local supervised LoRA trainer.
