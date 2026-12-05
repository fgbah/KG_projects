"""
mcp_server.py - "gtm-research" MCP server (streamable HTTP, stateless JSON responses).

Start:   python mcp_server.py            (env: MCP_HOST, MCP_PORT, GTM_DATA_DIR, GTM_OUTPUT_DIR, SERPAPI_API_KEY ...)
Endpoint: http://127.0.0.1:8811/mcp       (health: /health)

Tools (all return JSON objects, never raise):
  web_search, fetch_page, check_links, register_official_domains, get_evidence,
  validate_citations, finalize_document, save_run_report, server_status
"""
from __future__ import annotations

import functools
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

import anyio
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gtm_core as core  # noqa: E402

HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8811"))

mcp = FastMCP(
    "gtm-research",
    instructions=(
        "Research toolkit for market research and GTM planning. Every source you touch gets an evidence ID "
        "(E-xxxxxx). Cite ONLY those IDs; never invent URLs or IDs."
    ),
    host=HOST,
    port=PORT,
    stateless_http=True,   # no session handshake needed -> plain curl / n8n HTTP Request work
    json_response=True,    # plain application/json responses instead of an SSE stream
)


def _run(fn, kwargs: dict) -> dict:
    t0 = time.time()
    ok, note = True, ""
    try:
        result = fn(**kwargs)
        if isinstance(result, dict):
            if result.get("ok") is False:
                ok, note = False, str(result.get("error", ""))[:200]
            elif result.get("errors"):
                note = "; ".join(map(str, result["errors"]))[:200]
            if "provider" in result:
                note = f"{note} provider={result.get('provider')} cached={result.get('cached')}".strip()
        return result
    except Exception as exc:  # noqa: BLE001 - tools must never crash the server
        ok, note = False, f"{type(exc).__name__}: {exc}"[:300]
        return {"ok": False, "error": note}
    finally:
        core.log_tool_call(fn.__name__, kwargs, int((time.time() - t0) * 1000), ok, note, str(kwargs.get("run_id", "")))


def logged(fn):
    """Run the (blocking) tool in a worker thread, log latency/outcome, and convert exceptions to error objects."""

    @functools.wraps(fn)
    async def wrapper(**kwargs):
        return await anyio.to_thread.run_sync(lambda: _run(fn, kwargs))

    return wrapper


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "gtm-research", "offline": core.offline(), "version": core.__version__})


@mcp.tool()
@logged
def web_search(query: str, num_results: int = 5, run_id: str = "") -> dict[str, Any]:
    """Search the web (SerpAPI -> Tavily -> DuckDuckGo fallback, cached). Returns results with evidence IDs (E-xxxxxx),
    source tier (primary/top_tier/secondary/low) and retrieval timestamp. Use short, specific queries."""
    return core.search(query, num_results)


@mcp.tool()
@logged
def fetch_page(url: str, max_chars: int = 3500, focus: str = "", run_id: str = "") -> dict[str, Any]:
    """Download a web page, snapshot it, and return a text excerpt plus its evidence ID. Pass focus keywords
    (e.g. 'price per month plan') to get the relevant passages instead of the top of the page."""
    return core.fetch_page(url, max_chars=max_chars, focus=focus)


@mcp.tool()
@logged
def check_links(urls: Optional[list[str]] = None, evidence_ids: Optional[list[str]] = None, run_id: str = "") -> dict[str, Any]:
    """Verify that links resolve. States: ok, restricted (bot-blocked, still exists), broken (404/410/5xx), unreachable."""
    return core.check_links(urls=urls, evidence_ids=evidence_ids)


@mcp.tool()
@logged
def register_official_domains(domains: list[str], run_id: str = "") -> dict[str, Any]:
    """Register competitor/company domains (e.g. 'otter.ai') so pages on them are classified as primary sources."""
    return core.register_official_domains(domains)


@mcp.tool()
@logged
def get_evidence(evidence_ids: list[str], run_id: str = "") -> dict[str, Any]:
    """Look up evidence records (url, title, tier, retrieved_at, link state) by ID."""
    return core.get_evidence(evidence_ids)


@mcp.tool()
@logged
def validate_citations(markdown: str, run_id: str = "") -> dict[str, Any]:
    """Check a draft: unknown evidence IDs, source-tier mix, broken links, and uncited numeric claims."""
    return core.validate_citations(markdown)


@mcp.tool()
@logged
def finalize_document(title: str, markdown: str, run_id: str = "", formats: Optional[list[str]] = None) -> dict[str, Any]:
    """Docs Writer: validate citations, append a References table, and write Markdown/HTML/PDF files."""
    base = Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / (core.slugify(run_id) if run_id else "adhoc")
    return core.finalize_document(title, markdown, out_dir=str(base), formats=formats, run_id=run_id)


@mcp.tool()
@logged
def publish_google_doc(title: str, run_id: str = "", html_path: str = "", markdown: str = "",
                       folder_id: str = "") -> dict[str, Any]:
    """Publish a finished document to Google Docs via the Drive API. Pass either html_path (from
    finalize_document's output) or raw markdown to render. Needs GOOGLE_SERVICE_ACCOUNT_JSON (or
    GOOGLE_OAUTH_TOKEN_JSON) set on the MCP server's environment. Never raises: returns
    {"ok": false, "error": "..."} if Google isn't configured, so callers can fall back to the
    local PDF/HTML/Markdown files instead -- exactly the 'with PDF option' fallback the brief allows."""
    import gdocs

    if not html_path and markdown:
        html_path = str(Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / core.slugify(run_id or "adhoc") /
                        f"{core.slugify(title)}._tmp.html")
        Path(html_path).parent.mkdir(parents=True, exist_ok=True)
        Path(html_path).write_text(core.render_html(title, markdown), encoding="utf-8")
    if not html_path:
        return {"ok": False, "error": "pass either html_path or markdown"}
    return gdocs.publish_finalized_html(html_path, title, folder_id=folder_id or None)


@mcp.tool()
@logged
def save_run_report(run_id: str, report: dict[str, Any]) -> dict[str, Any]:
    """Persist a run report (metrics, timings, cost) as JSON next to the generated documents."""
    base = Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / core.slugify(run_id)
    base.mkdir(parents=True, exist_ok=True)
    path = base / "run_report.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    return {"ok": True, "path": str(path), "tool_stats": core.tool_call_stats(run_id)}


@mcp.tool()
@logged
def server_status(run_id: str = "") -> dict[str, Any]:
    """Server health: version, offline flag, which search providers are configured (booleans only), cache size."""
    with core.db() as conn:
        cache_rows = conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0]
        evidence_rows = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    return {
        "ok": True, "version": core.__version__, "offline": core.offline(),
        "providers": {"serpapi": bool(os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERPAPI_KEY")),
                       "tavily": bool(os.environ.get("TAVILY_API_KEY")), "ddgs": True},
        "cache_rows": cache_rows, "evidence_rows": evidence_rows, "tool_stats": core.tool_call_stats(),
    }


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
