import json
import secrets
import string
import uuid
from pathlib import Path

nodes = []
conns = {}  # name -> {outputType: [[{node,type,index}], ...]}  (index = output slot)


def nid():
    return str(uuid.uuid4())


def add(name, type_, version, params, pos, creds=None, retry=False, notes=None):
    n = {"parameters": params, "id": nid(), "name": name, "type": type_, "typeVersion": version, "position": pos}
    if creds:
        n["credentials"] = creds
    if retry:
        n["retryOnFail"] = True
        n["maxTries"] = 4
        n["waitBetweenTries"] = 2000
    if notes:
        n["notes"] = notes
    nodes.append(n)
    return name


def link(src, dst, out_type="main", out_idx=0, in_type=None, in_idx=0):
    in_type = in_type or out_type
    conns.setdefault(src, {}).setdefault(out_type, [])
    while len(conns[src][out_type]) <= out_idx:
        conns[src][out_type].append([])
    conns[src][out_type][out_idx].append({"node": dst, "type": in_type, "index": in_idx})


MCP_HTTP_HEADERS = {"parameters": [{"name": "Content-Type", "value": "application/json"},
                                   {"name": "Accept", "value": "application/json, text/event-stream"}]}


def mcp_call_node(name, pos, tool, args_expr, rpc_id, extra_notes=None):
    """An HTTP Request node that calls one tool on the gtm-research MCP server via JSON-RPC."""
    payload = ("JSON.stringify({jsonrpc:'2.0', id:" + str(rpc_id) + ", method:'tools/call', "
               "params:{name:'" + tool + "', arguments:" + args_expr + "}})")
    # n8n's {{ }} expression delimiter is matched naively: a raw "}}" substring ANYWHERE inside a
    # nested object literal (e.g. the "}}}" that closes arguments+params+the outer object here) gets
    # mis-read as the expression's own closing delimiter and truncates it. Inserting a space after
    # every "}" guarantees the literal substring "}}" never appears except at the real, final delimiter.
    safe_payload = payload.replace("}", "} ")
    body = "={{ " + safe_payload + " }}"
    return add(name, "n8n-nodes-base.httpRequest", 4.4, {
        "method": "POST",
        "url": "={{ $('Set Brief').item.json.mcp_url }}",
        "sendHeaders": True, "headerParameters": MCP_HTTP_HEADERS,
        "sendBody": True, "specifyBody": "json", "jsonBody": body,
        "options": {"timeout": 60000},
    }, pos, retry=True, notes=extra_notes or f"Calls MCP tool '{tool}'. Test standalone with: curl -X POST $MCP_URL -d '...'")


# ---------------------------------------------------------------- 0. Trigger + brief
add("When clicking \u2018Execute workflow\u2019", "n8n-nodes-base.manualTrigger", 1, {}, [-1000, 280])

add("Set Brief", "n8n-nodes-base.set", 3.4, {
    "assignments": {"assignments": [
        {"id": nid(), "name": "product_name", "type": "string", "value": "Otter.ai Competitor"},
        {"id": nid(), "name": "product_description", "type": "string",
         "value": "An AI meeting assistant that joins sales calls, transcribes them, and auto-generates CRM-ready summaries and action items."},
        {"id": nid(), "name": "target_market", "type": "string", "value": "B2B SaaS sales teams, 50-500 employees"},
        {"id": nid(), "name": "competitor_domains", "type": "string", "value": "otter.ai,fireflies.ai,fathom.video"},
        {"id": nid(), "name": "budget_usd", "type": "number", "value": 1.0},
        {"id": nid(), "name": "mcp_url", "type": "string", "value": "http://127.0.0.1:8811/mcp"},
        {"id": nid(), "name": "run_id", "type": "string", "value": "={{ $now.format('yyyyLLdd-HHmmss') }}"},
        {"id": nid(), "name": "started_at", "type": "string", "value": "={{ $now.toISO() }}"},
    ]}, "options": {},
}, [-820, 280], notes="Edit these fields (or wire a Form Trigger in front of this node) to brief a new run.")

link("When clicking \u2018Execute workflow\u2019", "Set Brief")

mcp_call_node("Register Official Domains", [-620, 280], "register_official_domains",
             "{ domains: $json.competitor_domains.split(',').map(s => s.trim()) }", 1,
             "Seeds competitor domains as 'primary' sources before research starts.")
link("Set Brief", "Register Official Domains")

# ---------------------------------------------------------------- 1. Head Planner
add("Head Planner", "@n8n/n8n-nodes-langchain.agent", 3.1, {
    "promptType": "define",
    "text": ("=Decompose this GTM research brief into 6 to 10 specific, researchable questions covering the "
             "market, each named competitor, and buyer needs. Return ONLY a JSON array of question strings "
             "(no markdown fences, no commentary).\n\n"
             "Product: {{ $('Set Brief').item.json.product_name }}\n"
             "Description: {{ $('Set Brief').item.json.product_description }}\n"
             "Target market: {{ $('Set Brief').item.json.target_market }}\n"
             "Known competitors: {{ $('Set Brief').item.json.competitor_domains }}"),
    "options": {"systemMessage": (
        "You are the Head Planner: you orchestrate a Research, Analyst and Strategy agent and later assemble/"
        "validate their output into the final GTM document. Right now, only decompose the brief into a focused "
        "research question list. Respond with raw JSON only.")},
}, [-420, 280], notes="Needs an OpenAI credential on its 'Head Planner Model' sub-node after import.")
link("Register Official Domains", "Head Planner")

add("Head Planner Model", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, {
    "model": {"__rl": True, "mode": "list", "value": "gpt-4o-mini", "cachedResultName": "gpt-4o-mini"},
    "options": {"temperature": 0.2},
}, [-420, 500])
link("Head Planner Model", "Head Planner", out_type="ai_languageModel")

# ---------------------------------------------------------------- 2. Research Agent
add("Research Agent", "@n8n/n8n-nodes-langchain.agent", 3.1, {
    "promptType": "define",
    "text": ("=Research these questions using your tools. Return ONLY a JSON array: "
             "[{\"question\": str, \"answer\": str, \"evidence_ids\": [\"E-xxxxxx\", ...], "
             "\"status\": \"answered\"|\"insufficient_evidence\"}]. Every evidence_ids entry MUST be a real ID "
             "returned by web_search or fetch_page -- never invent URLs or IDs. If you cannot find a reliable "
             "answer, set status to \"insufficient_evidence\".\n\nQuestions:\n{{ $json.output || $json.text || "
             "JSON.stringify($json) }}"),
    "options": {"systemMessage": (
        "You are the Research Agent (the 'finder'). Use web_search to find sources and fetch_page to pull "
        "specific details (e.g. pricing). Prefer primary (vendor) and top-tier sources. Cite only real evidence "
        "IDs. Output raw JSON only, no commentary.")},
}, [-220, 280], notes="Tool nodes below need SerpAPI credential (SerpAPI sub-node) after import. MCP sub-node needs none (server has no auth).")
link("Head Planner", "Research Agent")

add("Research Agent Model", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, {
    "model": {"__rl": True, "mode": "list", "value": "gpt-4o-mini", "cachedResultName": "gpt-4o-mini"},
    "options": {"temperature": 0.3},
}, [-260, 500])
link("Research Agent Model", "Research Agent", out_type="ai_languageModel")

add("MCP Research Tools", "@n8n/n8n-nodes-langchain.mcpClientTool", 1.2, {
    "authentication": "none", "serverTransport": "httpStreamable",
    "endpointUrl": "={{ $('Set Brief').item.json.mcp_url }}",
    "include": "selected", "includeTools": ["web_search", "fetch_page", "get_evidence"],
    "options": {"timeout": 60000},
}, [-340, 650], notes="Test standalone: curl -X POST http://127.0.0.1:8811/mcp -d '{...tools/call web_search...}'")
link("MCP Research Tools", "Research Agent", out_type="ai_tool")

add("SerpAPI", "@n8n/n8n-nodes-langchain.toolSerpApi", 1, {"options": {}}, [-180, 650],
    notes="Deprecated-but-functional n8n node; needs a SerpApi credential after import.")
link("SerpAPI", "Research Agent", out_type="ai_tool")

# ---------------------------------------------------------------- 3. Parse findings
add("Parse Research Findings", "n8n-nodes-base.code", 2, {
    "jsCode": (
        "const raw = $input.first().json.output || $input.first().json.text || '';\n"
        "let findings = [];\n"
        "try {\n"
        "  const cleaned = raw.replace(/```json|```/g, '').trim();\n"
        "  const start = cleaned.indexOf('[');\n"
        "  const end = cleaned.lastIndexOf(']');\n"
        "  findings = JSON.parse(start >= 0 ? cleaned.slice(start, end + 1) : cleaned);\n"
        "  if (!Array.isArray(findings)) findings = [findings];\n"
        "} catch (e) {\n"
        "  findings = [{question: 'unparsed', answer: raw, evidence_ids: [], status: 'insufficient_evidence'}];\n"
        "}\n"
        "const answered = findings.filter(f => f.answer && (f.evidence_ids || []).length "
        "&& f.status !== 'insufficient_evidence').length;\n"
        "return [{json: {\n"
        "  findings,\n"
        "  findings_count: findings.length,\n"
        "  coverage_estimate: findings.length ? +(answered / findings.length).toFixed(3) : 0,\n"
        "}}];\n"
    ),
}, [-20, 280], notes="Defensive JSON parse -- falls back to a single 'insufficient_evidence' row rather than failing the run.")
link("Research Agent", "Parse Research Findings")

# ---------------------------------------------------------------- 4. Analyst Agent
add("Analyst Agent", "@n8n/n8n-nodes-langchain.agent", 3.1, {
    "promptType": "define",
    "text": ("=Using ONLY the findings below (reuse existing evidence IDs, never invent new ones), produce in "
             "Markdown: (1) a competitor comparison table, (2) a pricing matrix table, (3) a SWOT or 4P/7P "
             "qualitative synthesis. End every factual claim with its evidence ID like [E-abc123]; tag any "
             "necessary assumption as [Assumption] instead of inventing a citation.\n\n"
             "Findings (JSON):\n{{ JSON.stringify($json.findings) }}"),
    "options": {"systemMessage": (
        "You are the Analyst Agent (the 'sense-maker'). Turn raw findings into competitor tables, a pricing "
        "matrix, and a qualitative synthesis. You may use fetch_page or get_evidence to double-check a specific "
        "figure, but never invent facts or sources. Output Markdown only.")},
}, [180, 280])
link("Parse Research Findings", "Analyst Agent")

add("Analyst Agent Model", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, {
    "model": {"__rl": True, "mode": "list", "value": "gpt-4o-mini", "cachedResultName": "gpt-4o-mini"},
    "options": {"temperature": 0.2},
}, [140, 500])
link("Analyst Agent Model", "Analyst Agent", out_type="ai_languageModel")

add("MCP Evidence Tools (Analyst)", "@n8n/n8n-nodes-langchain.mcpClientTool", 1.2, {
    "authentication": "none", "serverTransport": "httpStreamable",
    "endpointUrl": "={{ $('Set Brief').item.json.mcp_url }}",
    "include": "selected", "includeTools": ["fetch_page", "get_evidence"],
    "options": {"timeout": 60000},
}, [260, 500])
link("MCP Evidence Tools (Analyst)", "Analyst Agent", out_type="ai_tool")

# ---------------------------------------------------------------- 5. Strategy Agent
add("Strategy Agent", "@n8n/n8n-nodes-langchain.agent", 3.1, {
    "promptType": "define",
    "text": ("=Using ONLY the competitor analysis below plus this brief, draft a structured GTM plan in Markdown "
             "with these sections: ICPs, Value Proposition, Messaging, Channels, Launch Plan (30-60-90 days). "
             "Reuse the analyst's evidence IDs like [E-abc123] for facts you restate; tag every new strategic "
             "recommendation as [Assumption] rather than inventing a citation.\n\n"
             "Brief: {{ $('Set Brief').item.json.product_name }} \u2014 "
             "{{ $('Set Brief').item.json.product_description }} targeting "
             "{{ $('Set Brief').item.json.target_market }}.\n\n"
             "Competitor analysis (Markdown):\n{{ $json.output || $json.text }}"),
    "options": {"systemMessage": (
        "You are the Strategy Agent (the 'planner'). Turn the analyst's synthesis into a concrete, feasible, "
        "differentiated GTM plan. Reuse cited facts; tag new recommendations [Assumption]. Output Markdown only.")},
}, [380, 280])
link("Analyst Agent", "Strategy Agent")

add("Strategy Agent Model", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, {
    "model": {"__rl": True, "mode": "list", "value": "gpt-4o-mini", "cachedResultName": "gpt-4o-mini"},
    "options": {"temperature": 0.4},
}, [340, 500])
link("Strategy Agent Model", "Strategy Agent", out_type="ai_languageModel")

add("MCP Evidence Tools (Strategy)", "@n8n/n8n-nodes-langchain.mcpClientTool", 1.2, {
    "authentication": "none", "serverTransport": "httpStreamable",
    "endpointUrl": "={{ $('Set Brief').item.json.mcp_url }}",
    "include": "selected", "includeTools": ["get_evidence"],
    "options": {"timeout": 60000},
}, [460, 500])
link("MCP Evidence Tools (Strategy)", "Strategy Agent", out_type="ai_tool")

# ---------------------------------------------------------------- 6. Assemble + Docs Writer
add("Assemble Draft", "n8n-nodes-base.code", 2, {
    "jsCode": (
        "const brief = $('Set Brief').item.json;\n"
        "const analyst = $('Analyst Agent').item.json.output || $('Analyst Agent').item.json.text || '';\n"
        "const strategy = $json.output || $json.text || '';\n"
        "const title = `${brief.product_name} \u2014 GTM Plan`;\n"
        "const markdown = `# ${title}\\n\\n_Target market: ${brief.target_market}_\\n\\n"
        "## Competitor Analysis\\n\\n${analyst}\\n\\n## GTM Plan\\n\\n${strategy}\\n`;\n"
        "return [{json: {title, markdown}}];\n"
    ),
}, [580, 280])
link("Strategy Agent", "Assemble Draft")

mcp_call_node("Docs Writer: Finalize Document", [780, 280], "finalize_document",
             "{ title: $json.title, markdown: $json.markdown, run_id: $('Set Brief').item.json.run_id, "
             "formats: ['md','html','pdf'] }", 2,
             "Validates citations, appends References table, writes md/html/pdf. Test with curl per the README.")
link("Assemble Draft", "Docs Writer: Finalize Document")

# ---------------------------------------------------------------- 7. KPIs + branch
add("Compute KPIs", "n8n-nodes-base.code", 2, {
    "jsCode": (
        "const resp = $json.result.structuredContent;\n"
        "const brief = $('Set Brief').item.json;\n"
        "const parsed = $('Parse Research Findings').item.json;\n"
        "const latencySec = (Date.now() - new Date(brief.started_at).getTime()) / 1000;\n"
        "const v = resp.validation || {};\n"
        "const coverage = parsed.coverage_estimate || 0;\n"
        "const sourceQuality = v.pct_top_tier_or_primary || 0;\n"
        "const brokenLinks = (v.broken_links || []).length;\n"
        "const kpis = [\n"
        "  {kpi: 'Coverage', value: coverage, target: '>= 0.90', pass: coverage >= 0.90},\n"
        "  {kpi: 'Source quality', value: sourceQuality, target: '>= 0.80', pass: sourceQuality >= 0.80},\n"
        "  {kpi: 'Broken links', value: brokenLinks, target: '== 0', pass: brokenLinks === 0},\n"
        "  {kpi: 'Latency (s)', value: +latencySec.toFixed(1), target: '< 900', pass: latencySec < 900},\n"
        "];\n"
        "return [{json: {...resp, title: $('Assemble Draft').item.json.title, kpis, "
        "overall_pass: kpis.every(k => k.pass), latency_s: latencySec}}];\n"
    ),
}, [980, 280], notes="Reuses the SAME validation object the MCP server computed -- n8n doesn't re-implement citation/coverage logic.")
link("Docs Writer: Finalize Document", "Compute KPIs")

add("If KPIs Pass", "n8n-nodes-base.if", 2.3, {
    "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"}, "combinator": "and",
                    "conditions": [{"id": nid(), "leftValue": "={{ $json.overall_pass }}", "rightValue": True,
                                     "operator": {"type": "boolean", "operation": "equals"}}]},
    "options": {},
}, [1180, 280])
link("Compute KPIs", "If KPIs Pass")

mcp_call_node("Publish Google Doc", [1380, 180], "publish_google_doc",
             "{ title: $json.title, run_id: $('Set Brief').item.json.run_id, html_path: $json.files.html }", 3,
             "Needs GOOGLE_SERVICE_ACCOUNT_JSON set on the MCP server. Falls back to {ok:false} if not configured -- "
             "the run still has the local PDF from Finalize Document.")
link("If KPIs Pass", "Publish Google Doc", out_idx=0)

add("Flag For Review", "n8n-nodes-base.set", 3.4, {
    "assignments": {"assignments": [
        {"id": nid(), "name": "flag_reason", "type": "string",
         "value": "=KPI check failed -- see kpis field. Not published to Google Docs; local md/html/pdf still saved."},
    ]}, "options": {},
}, [1380, 400])
link("If KPIs Pass", "Flag For Review", out_idx=1)

mcp_call_node("Save Run Report", [1620, 280], "save_run_report",
             "{ run_id: $('Set Brief').item.json.run_id, report: $json }", 4,
             "Writes run_report.json next to the generated documents and returns tool-call stats for this run.")
link("Publish Google Doc", "Save Run Report")
link("Flag For Review", "Save Run Report")

add("Done", "n8n-nodes-base.noOp", 1, {}, [1820, 280])
link("Save Run Report", "Done")

# ---------------------------------------------------------------- 8. Error-handling demo branch (disconnected from main flow)
add("Error Trigger", "n8n-nodes-base.errorTrigger", 1, {}, [-1000, 680],
    notes=("Fires when THIS workflow is set as another workflow's error workflow -- or its own, via "
           "Settings > Error Workflow, after import (a workflow can't reference its own not-yet-assigned ID "
           "at export time)."))

mcp_call_node("Log Error", [-800, 680], "save_run_report",
             "{ run_id: ('error-' + Date.now()), report: { error: $json.execution?.error?.message || "
             "JSON.stringify($json), workflow: $json.workflow?.name || 'unknown' } }", 99,
             "Persists the failure via the same save_run_report tool used for successful runs.")
link("Error Trigger", "Log Error")

# ---------------------------------------------------------------- assemble workflow
workflow = {
    "id": "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(16)),
    "name": "GTM Multi-Agent Market Research & Planning",
    "nodes": nodes,
    "connections": conns,
    "active": False,
    "settings": {"executionOrder": "v1"},
    "versionId": str(uuid.uuid4()),
    "meta": {"templateCredsSetupCompleted": False},
}

out = str(Path(__file__).resolve().parent / "gtm_workflow.json")
with open(out, "w") as f:
    json.dump(workflow, f, indent=2)
print(f"wrote {out} with {len(nodes)} nodes")
