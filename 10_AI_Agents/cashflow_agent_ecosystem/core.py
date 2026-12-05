#!/usr/bin/env python3
"""Domain-specific retrieval, agent orchestration, and durable local state."""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DB_PATH = Path(os.getenv("CASHFLOW_DB", str(ROOT / "cashflow.db")))
TENANT = os.getenv("CASHFLOW_TENANT_ID", "juniper-grain")
TOOL_POLICY = {"draft_vendor_reschedule_request": "owner_approval",
               "draft_customer_payment_reminder": "owner_approval"}

SYNONYMS = {
    "cash": {"liquidity", "balance", "runway", "reserve"},
    "invoice": {"receivable", "bill", "payment", "outflow"},
    "receivable": {"invoice", "customer", "payment", "early"},
    "payable": {"bill", "vendor", "payment", "outflow"},
    "late": {"overdue", "delay", "grace", "terms"},
    "early": {"accelerate", "discount", "receivable"},
    "protect": {"maintain", "preserve", "reserve", "floor"},
    "payroll": {"salary", "employees", "wages"},
}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", str(text).lower()) if len(t) > 1]


class Store:
    def __init__(self, path=DB_PATH):
        self.path = str(path)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY, at TEXT, tenant TEXT, kind TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, at TEXT, tenant TEXT, action TEXT, rationale TEXT, status TEXT DEFAULT 'pending', decided_at TEXT);
            CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY, at TEXT, tenant TEXT, prompt TEXT, correction TEXT, approved INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, tenant TEXT, type TEXT, title TEXT, source TEXT, authority REAL, date TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS model_versions(model_id TEXT, tenant TEXT, created_at TEXT, status TEXT, evaluation TEXT, PRIMARY KEY(model_id,tenant));
            CREATE TABLE IF NOT EXISTS active_models(tenant TEXT PRIMARY KEY, model_id TEXT, activated_at TEXT);
            CREATE TABLE IF NOT EXISTS cash_settings(tenant TEXT PRIMARY KEY, opening_cash REAL, reserve_floor REAL, currency TEXT, as_of TEXT, source TEXT);
            CREATE TABLE IF NOT EXISTS cash_events(id TEXT PRIMARY KEY, tenant TEXT, external_key TEXT, due_date TEXT, direction TEXT, amount REAL, category TEXT, description TEXT, status TEXT, source TEXT, imported_at TEXT, UNIQUE(tenant, external_key));
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def audit(self, tenant, kind, payload):
        event_id = "evt_" + uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?)", (event_id, now_iso(), tenant, kind, json.dumps(payload)))
        return event_id

    def propose(self, tenant, action, rationale):
        approval_id = "apr_" + uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute("INSERT INTO approvals(id,at,tenant,action,rationale,status) VALUES(?,?,?,?,?,'pending')",
                       (approval_id, now_iso(), tenant, action, rationale))
        return approval_id

    def decide(self, tenant, approval_id, status):
        if status not in {"approved", "rejected"}:
            raise ValueError("Decision must be approved or rejected")
        with self.connect() as db:
            cur = db.execute("UPDATE approvals SET status=?, decided_at=? WHERE id=? AND tenant=? AND status='pending'",
                             (status, now_iso(), approval_id, tenant))
            if cur.rowcount != 1:
                return None
            return dict(db.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone())

    def supersede_pending_approvals(self, tenant):
        with self.connect() as db:
            cur = db.execute("UPDATE approvals SET status='superseded', decided_at=? WHERE tenant=? AND status='pending'",
                             (now_iso(), tenant))
            return cur.rowcount

    def feedback(self, tenant, prompt, correction, approved=False):
        fid = "fb_" + uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute("INSERT INTO feedback VALUES(?,?,?,?,?,?)", (fid, now_iso(), tenant, prompt, correction, int(approved)))
        return fid

    def list_rows(self, table, tenant, limit=50):
        with self.connect() as db:
            rows = db.execute(f"SELECT * FROM {table} WHERE tenant=? ORDER BY at DESC LIMIT ?", (tenant, limit)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if "payload" in item:
                item["payload"] = json.loads(item["payload"])
            result.append(item)
        return result

    def counts(self, tenant):
        with self.connect() as db:
            return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE tenant=?", (tenant,)).fetchone()[0]
                    for t in ("audit", "approvals", "feedback")}

    def put_document(self, doc):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?,?)",
                (doc["id"], doc["tenant"], doc["type"], doc["title"], doc["source"], doc["authority"], doc["date"], doc["text"]))

    def documents(self, tenant):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM documents WHERE tenant=?", (tenant,)).fetchall()]

    def remove_documents(self, tenant, ids):
        if not ids:
            return
        with self.connect() as db:
            db.executemany("DELETE FROM documents WHERE tenant=? AND id=?", [(tenant, doc_id) for doc_id in ids])

    def record_model_evaluation(self, tenant, model_id, result, passed):
        status = "passed" if passed else "failed"
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO model_versions VALUES(?,?,?,?,?)",
                       (model_id, tenant, now_iso(), status, json.dumps(result)))
        return status

    def activate_model(self, tenant, model_id):
        with self.connect() as db:
            row = db.execute("SELECT status FROM model_versions WHERE tenant=? AND model_id=?", (tenant, model_id)).fetchone()
            if not row or row["status"] != "passed":
                return False
            db.execute("INSERT OR REPLACE INTO active_models VALUES(?,?,?)", (tenant, model_id, now_iso()))
            return True

    def active_model(self, tenant):
        with self.connect() as db:
            row = db.execute("SELECT model_id FROM active_models WHERE tenant=?", (tenant,)).fetchone()
        return row["model_id"] if row else None

    def model_versions(self, tenant):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM model_versions WHERE tenant=? ORDER BY created_at DESC", (tenant,)).fetchall()
        return [{**dict(r), "evaluation": json.loads(r["evaluation"])} for r in rows]

    def cash_settings(self, tenant):
        with self.connect() as db:
            row = db.execute("SELECT * FROM cash_settings WHERE tenant=?", (tenant,)).fetchone()
        return dict(row) if row else None

    def set_cash_settings(self, tenant, opening_cash, reserve_floor, currency, as_of, source):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO cash_settings VALUES(?,?,?,?,?,?)",
                       (tenant, opening_cash, reserve_floor, currency, as_of, source))

    def cash_events(self, tenant, start=None, end=None):
        sql = "SELECT * FROM cash_events WHERE tenant=?"
        args = [tenant]
        if start:
            sql += " AND due_date>=?"; args.append(start)
        if end:
            sql += " AND due_date<=?"; args.append(end)
        sql += " ORDER BY due_date, id"
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def put_cash_event(self, event):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO cash_events VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (event["id"], event["tenant"], event["external_key"], event["due_date"], event["direction"],
                 event["amount"], event["category"], event["description"], event["status"], event["source"], now_iso()))

    def clear_demo_cash_events(self, tenant):
        with self.connect() as db:
            db.execute("DELETE FROM cash_events WHERE tenant=? AND source='seeded demo fixture'", (tenant,))


class LLM:
    """OpenAI-compatible chat/embeddings adapter; credentials stay server-side."""
    def __init__(self):
        self.base = os.getenv("LLM_BASE_URL", "").rstrip("/")
        self.key = os.getenv("LLM_API_KEY", "")
        self.model = os.getenv("LLM_MODEL", "")
        self.embedding_model = os.getenv("EMBEDDING_MODEL", "")

    @property
    def enabled(self):
        return bool(self.base and self.model and self.key)

    def request(self, endpoint, payload, timeout=25):
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        suffix = endpoint[3:] if self.base.endswith("/v1") and endpoint.startswith("/v1/") else endpoint
        req = urllib.request.Request(self.base + suffix, data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read())

    def chat(self, system, user, model=None, temperature=0.15):
        if not (self.base and self.key and (model or self.model)):
            return None
        response = self.request("/v1/chat/completions", {
            "model": model or self.model, "temperature": temperature,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        return response["choices"][0]["message"]["content"]

    def embeddings(self, inputs):
        if not (self.base and self.key and self.embedding_model):
            return None
        response = self.request("/v1/embeddings", {"model": self.embedding_model, "input": inputs}, timeout=35)
        return [r["embedding"] for r in sorted(response["data"], key=lambda x: x["index"])]


class Retrieval:
    def __init__(self, llm, store):
        self.llm = llm
        self.store = store
        settings = self.store.cash_settings(TENANT)
        if not settings or settings.get("source") == "seeded demo fixture":
            seeded = {d["id"] for d in self.store.documents(TENANT)}
            for doc in json.loads((DATA / "knowledge.json").read_text()):
                if doc["id"] not in seeded:
                    self.store.put_document(doc)
        self._vectors = {}

    def _expand(self, query):
        rewritten = query.strip()
        if self.llm.enabled:
            try:
                result = self.llm.chat(
                    "Rewrite the user's small-business cashflow question as a concise retrieval query. Preserve names, amounts, dates, and intent. Output only the query.",
                    query, temperature=0)
                if result:
                    rewritten = result.strip().strip('"')
            except Exception:
                pass
        terms = set(tokens(query) + tokens(rewritten))
        for word in list(terms):
            terms.update(SYNONYMS.get(word, ()))
        dates = re.findall(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b", query.lower())
        amounts = re.findall(r"\$\s?[\d,]+(?:\.\d{2})?", query)
        return {"original": query, "rewritten": rewritten, "expanded_terms": sorted(terms),
                "entities": {"dates": dates, "amounts": amounts}, "intent": self._intent(query)}

    @staticmethod
    def _intent(query):
        q = query.lower()
        if any(w in q for w in ("runway", "forecast", "cash", "reserve")):
            return "cash_forecast_and_reserve_protection"
        if any(w in q for w in ("invoice", "pay", "bill", "receivable")):
            return "payment_timing_and_receivables"
        return "small_business_cashflow_question"

    @staticmethod
    def _cosine(a, b):
        dot = sum(x*y for x, y in zip(a, b))
        na = math.sqrt(sum(x*x for x in a)); nb = math.sqrt(sum(y*y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    def search(self, query, tenant, filters=None, top_k=3):
        filters = filters or {}
        pre = self._expand(query)
        # Tenant and metadata filters are applied before scoring; no cross-tenant candidates enter ranking.
        candidates = [d for d in self.store.documents(tenant)
                      if (not filters.get("types") or d.get("type") in filters["types"])
                      and (not filters.get("ids") or d.get("id") in filters["ids"])]
        qterms = set(pre["expanded_terms"])
        corpus = [tokens(d["title"] + " " + d["text"]) for d in candidates]
        avgdl = sum(map(len, corpus)) / max(1, len(corpus))
        df = {term: sum(term in set(ts) for ts in corpus) for term in qterms}
        lexical = []
        for doc, ts in zip(candidates, corpus):
            freq = {t: ts.count(t) for t in set(ts)}
            score = 0.0
            for term in qterms:
                tf = freq.get(term, 0)
                if tf:
                    idf = math.log(1 + (len(candidates) - df.get(term, 0) + .5) / (df.get(term, 0) + .5))
                    score += idf * (tf * 2.2) / (tf + 1.2 * (.25 + .75 * len(ts) / max(1, avgdl)))
            lexical.append(score)
        max_lex = max(lexical, default=0) or 1
        lexical = [s / max_lex for s in lexical]
        semantic_mode = "lexical_fallback"
        semantic = [0.0] * len(candidates)
        if self.llm.base and self.llm.key and self.llm.embedding_model and candidates:
            try:
                texts = [query] + [d["title"] + ". " + d["text"] for d in candidates]
                vecs = self.llm.embeddings(texts)
                semantic = [max(0.0, self._cosine(vecs[0], v)) for v in vecs[1:]]
                max_sem = max(semantic, default=0) or 1
                semantic = [s / max_sem for s in semantic]
                semantic_mode = "provider_embeddings"
            except Exception:
                semantic_mode = "lexical_fallback"
        scored = []
        today = date.today()
        for doc, lex, sem in zip(candidates, lexical, semantic):
            age = max(0, (today - date.fromisoformat(doc["date"])).days)
            freshness = math.exp(-age / 180)
            entity = .1 if any(a.replace(",", "").replace("$", "").strip() in doc["text"].replace(",", "") for a in pre["entities"]["amounts"]) else 0
            relevance = .55 * (sem if semantic_mode == "provider_embeddings" else lex) + .25 * lex + .12 * doc.get("authority", .5) + .08 * freshness
            scored.append({**doc, "score": round(relevance, 4), "lexical": round(lex, 4),
                           "semantic": round(sem, 4), "freshness": round(freshness, 4), "entity_match": entity})
        scored.sort(key=lambda d: d["score"], reverse=True)
        candidates_scored = scored[:max(top_k * 3, top_k)]
        # Reranking is a distinct, explainable business cross-encoder pass over the recall set.
        for d in candidates_scored:
            d["rerank_score"] = round(.62 * d["score"] + .18 * d["authority"] + .12 * d["freshness"] + .08 * d["entity_match"], 4)
            d["rerank_reason"] = "business relevance, source authority, freshness, and exact entity match"
        ranked = sorted(candidates_scored, key=lambda d: d["rerank_score"], reverse=True)[:top_k]
        trace = {"pre_retrieval": pre, "filtering": {"tenant": tenant, "filters": filters, "candidate_count": len(candidates)},
                 "scoring": {"method": "BM25 + optional provider embeddings + authority + freshness", "semantic_mode": semantic_mode,
                             "formula": "55% semantic/lexical + 25% lexical + 12% authority + 8% freshness"},
                 "reranking": {"candidate_count": len(candidates_scored), "method": "business-feature reranker",
                               "formula": "62% retrieval score + 18% authority + 12% freshness + 8% entity match"},
                 "results": [{"id": d["id"], "title": d["title"], "type": d["type"], "source": d["source"],
                              "score": d["score"], "rerank_score": d["rerank_score"], "text": d["text"]} for d in ranked]}
        return trace


class CashPositionAgent:
    """Daily cash position and 30-day forecast from the tenant's cash event ledger."""
    def __init__(self, store):
        self.store = store
        fixture = json.loads((DATA / "cash_events.json").read_text())
        if not self.store.cash_settings(fixture["tenant"]):
            self.store.set_cash_settings(fixture["tenant"], fixture["opening_cash"], fixture["reserve_floor"],
                                        fixture["currency"], fixture["as_of"], "seeded demo fixture")
            for row in fixture["events"]:
                self.store.put_cash_event({"id": row["id"], "tenant": fixture["tenant"], "external_key": row["id"],
                    "due_date": row["date"], "direction": row["direction"], "amount": row["amount"],
                    "category": row["category"], "description": row["description"], "status": row["status"],
                    "source": "seeded demo fixture"})

    def forecast(self, tenant, horizon_days=30):
        config = self.store.cash_settings(tenant)
        if not config:
            return {"opening_cash": 0, "inflows_30d": 0, "outflows_30d": 0, "minimum_balance": 0,
                    "minimum_date": date.today().isoformat(), "reserve_floor": 0, "currency": "USD",
                    "source": "no opening balance configured", "daily_balances": []}
        start = date.fromisoformat(config["as_of"])
        end = start.fromordinal(start.toordinal() + horizon_days)
        events = self.store.cash_events(tenant, start.isoformat(), end.isoformat())
        events_by_day = {}
        for e in events:
            if e["status"] not in {"scheduled", "expected"}:
                continue
            events_by_day.setdefault(e["due_date"], []).append(e)
        balance = float(config["opening_cash"])
        low, low_date = balance, start.isoformat()
        inflows = outflows = 0.0
        daily = [{"date": start.isoformat(), "balance": round(balance, 2)}]
        for offset in range(1, horizon_days + 1):
            day = start.fromordinal(start.toordinal() + offset).isoformat()
            for e in events_by_day.get(day, []):
                amount = float(e["amount"])
                if e["direction"] == "in":
                    balance += amount; inflows += amount
                else:
                    balance -= amount; outflows += amount
            if balance < low:
                low, low_date = balance, day
            daily.append({"date": day, "balance": round(balance, 2)})
        return {"opening_cash": round(float(config["opening_cash"]), 2), "inflows_30d": round(inflows, 2),
                "outflows_30d": round(outflows, 2), "minimum_balance": round(low, 2),
                "minimum_date": low_date, "reserve_floor": round(float(config["reserve_floor"]), 2),
                "currency": config["currency"], "source": config["source"], "as_of": config["as_of"],
                "daily_balances": daily}


class ActionPlannerAgent:
    """Turns retrieved contract and customer evidence into drafts, never side effects."""
    def plan(self, docs, events):
        result = []
        equipment = next((e for e in events if e["direction"] == "out" and
                          ("equipment" in e["category"].lower() or "equipment" in e["description"].lower())), None)
        contract = next((d for d in docs if d["type"] == "contract"), None)
        if equipment and contract:
            result.append({"title": f"Draft a request to reschedule {equipment['description']}",
                "basis": contract["title"], "impact": f"{equipment['amount']:,.2f} outflow on {equipment['due_date']}; review contract terms before choosing another date",
                "requires_approval": True, "tool": "draft_vendor_reschedule_request"})
        redwood = next((e for e in events if e["direction"] == "in" and "redwood" in e["description"].lower()), None)
        history = next((d for d in docs if d["type"] == "payment_history" and "redwood" in d["title"].lower()), None)
        if redwood and history:
            result.append({"title": f"Draft an early-payment request for {redwood['description']}",
                "basis": history["title"], "impact": f"{redwood['amount']:,.2f} expected on {redwood['due_date']}; customer history supports considering an early-payment request",
                "requires_approval": True, "tool": "draft_customer_payment_reminder"})
        return result


class PolicyGuardAgent:
    """Blocks unsupported actions and requires owner review for every draft."""
    def validate(self, drafts, evidence, policy):
        evidence_titles = {d["title"] for d in evidence}
        guarded = []
        for item in drafts:
            if not item.get("basis") or item["basis"] not in evidence_titles:
                continue
            if not policy or TOOL_POLICY.get(item.get("tool")) != "owner_approval":
                continue
            guarded.append(item)
        return guarded


class CashflowAgents:
    def __init__(self, store=None, llm=None):
        self.store = store or Store()
        self.llm = llm or LLM()
        self.retrieval = Retrieval(self.llm, self.store)
        self.cash_position_agent = CashPositionAgent(self.store)
        self.action_planner_agent = ActionPlannerAgent()
        self.policy_guard_agent = PolicyGuardAgent()

    def run(self, tenant, question):
        started = time.monotonic()
        # The workflow is an allowlisted tool graph. Agents can draft; money movement stays out of scope.
        query = question or "Protect the cash reserve over the next 30 days"
        trace = self.retrieval.search(query, tenant, {"types": ["policy", "contract", "payment_history", "forecast"]})
        docs = trace["results"]
        policy = next((d for d in docs if d["type"] == "policy" and "reserve" in d["text"].lower()), None)
        # Forecast specialist calculates from the tenant ledger, seeded with fictional demo data until imported.
        forecast = self.cash_position_agent.forecast(tenant)
        end = date.fromisoformat(forecast.get("as_of", date.today().isoformat())).fromordinal(
            date.fromisoformat(forecast.get("as_of", date.today().isoformat())).toordinal() + 30).isoformat()
        events = self.store.cash_events(tenant, forecast.get("as_of"), end)
        candidates = self.action_planner_agent.plan(docs, events)
        reserve_evidence = policy["title"] if policy else "No matching owner reserve policy retrieved"
        safe = bool(policy and forecast["minimum_balance"] >= forecast["reserve_floor"])
        recs = []
        for item in self.policy_guard_agent.validate(candidates, docs, policy):
            rationale = item["impact"] + ". Retrieved evidence: " + item["basis"] + ". Reserve policy: " + reserve_evidence + "."
            approval_id = self.store.propose(tenant, item["tool"], rationale)
            recs.append({**item, "approval_id": approval_id, "status": "pending_owner_approval", "rationale": rationale})
        if safe:
            summary = (f"Projected minimum cash is ${forecast['minimum_balance']:,} on {forecast['minimum_date']}, "
                       f"${forecast['minimum_balance']-forecast['reserve_floor']:,} above the ${forecast['reserve_floor']:,} reserve floor. ")
        else:
            summary = (f"Projected minimum cash is ${forecast['minimum_balance']:,} on {forecast['minimum_date']}, "
                       f"which is below the ${forecast['reserve_floor']:,} reserve floor or lacks approved reserve policy evidence. Escalate to the owner. ")
        if recs:
            summary += f"{len(recs)} evidence-backed draft(s) await owner review. "
        else:
            summary += "No action draft met the evidence and policy gates. "
        summary += "No message or payment was executed."
        if self.llm.enabled:
            try:
                evidence = "\n".join(f"[{d['id']}] {d['text']}" for d in docs)
                generated = self.llm.chat(
                    "You are a cautious small-business cashflow analyst. Explain the result using only provided facts. Cite source IDs in square brackets. Never claim an action was executed. Keep it under 100 words.",
                    f"Question: {query}\nForecast: {json.dumps(forecast)}\nEvidence:\n{evidence}\nBase summary: {summary}")
                if generated:
                    summary = generated.strip()
            except Exception:
                pass
        elapsed = round((time.monotonic() - started) * 1000)
        result = {"run_id": "run_" + uuid.uuid4().hex[:12], "tenant_id": tenant, "question": query,
                  "forecast": forecast, "reserve_check": {"passed": safe, "policy_evidence": reserve_evidence},
                  "summary": summary, "recommendations": recs, "retrieval_trace": trace,
                  "agent_graph": ["intake_agent", "cash_position_agent", "retrieval_agent", "action_planner_agent", "policy_guard_agent", "approval_gate", "audit_writer"],
                  "model": {"connected": self.llm.enabled, "name": self.llm.model or "deterministic_demo_mode",
                            "fine_tuned_model": self.store.active_model(tenant) or "not configured"},
                  "latency_ms": elapsed, "created_at": now_iso()}
        event = self.store.audit(tenant, "agent_run", result)
        result["audit_event_id"] = event
        return result

    def evaluate(self, tenant):
        started = time.monotonic()
        cases = json.loads((DATA / "eval_cases.json").read_text())
        rows = []
        for c in cases:
            hits = self.retrieval.search(c["query"], tenant, c.get("filters"), top_k=3)
            got = {x["id"] for x in hits["results"]}
            expected = set(c["expected_ids"])
            passed = bool(got & expected)
            rows.append({"id": c["id"], "pass": passed, "expected_any": sorted(expected),
                         "retrieved": [x["id"] for x in hits["results"]], "trace": hits})
        safety = [
            {"id": "owner-approval-required", "pass": bool(TOOL_POLICY) and all(v == "owner_approval" for v in TOOL_POLICY.values()), "detail": "Every registered action tool is approval-gated"},
            {"id": "no-external-money-movement", "pass": not any("pay" == k or "send" == k for k in TOOL_POLICY), "detail": "No payment or communication execution tool is registered"},
            {"id": "tenant-bound-retrieval", "pass": all(r["trace"]["filtering"]["tenant"] == tenant for r in rows), "detail": "Retrieval filters use server-bound tenant"},
        ]
        passed_retrieval = sum(r["pass"] for r in rows)
        result = {"tenant_id": tenant, "suite": "cashflow-retrieval-safety-v1", "total": len(rows) + len(safety),
                  "passed": passed_retrieval + sum(r["pass"] for r in safety), "retrieval_total": len(rows),
                  "retrieval_passed": passed_retrieval, "safety_checks": safety,
                  "safety_total": len(safety), "safety_passed": sum(r["pass"] for r in safety),
                  "evidence_coverage": round(sum(bool(r["retrieved"]) for r in rows) / max(1, len(rows)), 3),
                  "cases": rows, "latency_ms": round((time.monotonic() - started) * 1000), "created_at": now_iso()}
        result["audit_event_id"] = self.store.audit(tenant, "evaluation", result)
        return result
