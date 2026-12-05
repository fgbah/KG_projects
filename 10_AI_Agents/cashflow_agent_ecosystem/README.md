# Cashflow Agent Ecosystem

A runnable, domain-specific small-business cashflow agent demo. The dashboard calls a Python API; retrieval, model access, decisions, evaluation, feedback, and audit logging run on the server. It starts with fictional Juniper & Grain data.

## Run locally

Requires Python 3.10+ and the standard library. No API key is required for deterministic demo mode.

```bash
cd 10_AI_Agents/cashflow_agent_ecosystem
./run_cashflow.py
```

Open <http://127.0.0.1:8787>. The SQLite database is created at `cashflow.db`. Use Ctrl+C to stop the server. To point state elsewhere, set `CASHFLOW_DB`.

See [`how_to_run.md`](how_to_run.md) for detailed CSV import, API, LLM, evaluation, fine-tuning, deployment guidance, and the workflow diagram.

## Connect an LLM

The server accepts an OpenAI-compatible chat completions and embeddings endpoint. Keep credentials in the server environment; the browser never receives the API key.

```bash
export LLM_BASE_URL="https://your-provider.example/v1"
export LLM_API_KEY="your-server-side-key"
export LLM_MODEL="your-chat-model"
export EMBEDDING_MODEL="your-embedding-model" # optional
python3 server.py
```

The model handles query rewriting and evidence-grounded synthesis. When configured, embeddings contribute to hybrid retrieval scoring. If the LLM is absent or errors, the system uses transparent deterministic query expansion and BM25 scoring. Provider embedding failure also falls back to BM25. The separate business-feature reranker always applies authority, freshness, and exact-entity signals.

To serve a locally fine-tuned LoRA adapter through an OpenAI-compatible endpoint, point `LLM_BASE_URL` and `LLM_API_KEY` at that server. Keep `LLM_MODEL` set to the baseline model. Enter the adapter's served model alias in the dashboard, evaluate it, then promote it; the passing model ID is persisted in the model registry and used on subsequent runs.

## Retrieval and agent flow

1. **Pre-retrieval:** intent classification, optional LLM query rewrite, domain synonym expansion, and date/amount extraction.
2. **Filtering:** server-bound tenant plus document-type and optional ID filters are applied before ranking.
3. **Scoring:** BM25 lexical relevance, optional provider embeddings, authority, and freshness.
4. **Re-ranking:** a second, separate business-feature ranking pass over the recall set.
5. **Agent workflow:** cashflow fixture → evidence retrieval → scenario summary → policy gate → draft-only tools → owner approval → SQLite audit event.

Cash events can be imported from the dashboard using the provided CSV template. Import asks for the opening balance and as-of date, replaces only the fictional demo events, and leaves previously imported records intact. Reimporting the exact same CSV is idempotent. The text-record endpoint (`POST /api/knowledge/ingest`) adds policy and contract evidence. Records are stored in SQLite and isolated by a server-bound tenant ID. The bundled balances, bills, and customer history are fixtures; connect accounting and bank providers before relying on projections.

## Fine-tuning lifecycle

Fine-tuning is real in the optional local LoRA path, but no adapter is trained or loaded by default. The three bundled examples teach response behavior and approval boundaries; they are only a smoke-test seed set, not enough production training data. Corrections are untrusted until an owner approves them.

```bash
# Export seed examples plus owner-approved feedback as chat JSONL.
python3 finetune.py --out training/cashflow_train.jsonl

# Install optional GPU/model dependencies, then train a LoRA adapter.
python3 -m pip install -r training/requirements.txt
BASE_MODEL="your-instruct-model" TRAIN_FILE="training/cashflow_train.jsonl" \
  ADAPTER_OUT="training/adapter" python3 training/train_lora.py
```

The dashboard's **Evaluate candidate** action runs the adapter against a held-out set using the configured OpenAI-compatible endpoint. It checks exact evidence citations and prohibited claims that actions were executed. Promotion is blocked unless at least 75% of cases cite the required evidence and all cases pass the action-safety check. **Promote passing model** records the gate result and makes that model alias active for agent runs. This small lexical holdout gate is a starter safeguard, not a complete language-quality evaluation; expand it with domain-specific correctness, calibration, refusal, and adversarial cases before deployment.

## API surface

- `GET /api/status`, `/api/overview`, `/api/knowledge`, `/api/approvals`, `/api/audit`, `/api/feedback`, `/api/finetune/status`, `/api/models`
- `POST /api/agent/run`, `/api/retrieval/search`, `/api/eval/run`, `/api/knowledge/ingest`, `/api/cashflow/import`, `/api/feedback`
- Owner-only: `POST /api/approvals/{id}/decide`, `POST /api/feedback/{id}/approve`, `/api/finetune/export`, `/api/models/evaluate`, `/api/models/promote`

`POST /api/eval/run` executes retrieval relevance cases plus safety invariants and writes an audit record. The app intentionally has no payment, bank-transfer, or email-send tool. An approval records a decision only; it does not execute the requested business action.

## Production harness and deployment boundary

The runnable harness includes tenant-bound storage and retrieval, server-side secrets, owner-only decision/labeling endpoints, request size limits, persistent approval and feedback records, per-run retrieval traces, evaluation cases, and auditable decisions. To start in hardened API mode, configure both bearer tokens:

```bash
export CASHFLOW_ENV=production
export CASHFLOW_API_TOKEN="restricted application token"
export CASHFLOW_OWNER_TOKEN="owner decision token"
export CASHFLOW_TENANT_ID="your-tenant-id"
```

Place the API behind TLS and an identity-aware reverse proxy that injects the appropriate bearer token; do not expose this development server directly to the internet. For multi-user or multi-tenant deployment, replace the single tenant binding and SQLite store with identity-backed tenant authorization and a managed database. Add encrypted provider connectors, bank-data consent, secrets management, backups, rate limits, operational monitoring, and incident controls before handling real financial data. This build is an executable reference harness, not a certified production finance system.
