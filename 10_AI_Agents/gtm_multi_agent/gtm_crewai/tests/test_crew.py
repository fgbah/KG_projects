"""
Unit + integration tests for gtm_crewai. No real OpenAI/SerpAPI calls are made: agent/task
*construction* is tested directly (catches wiring bugs), and the deterministic tail of the Flow
(assemble -> finalize -> KPIs -> route -> report) is exercised against a real, locally running
MCP server in offline/fixture mode -- the same server n8n and the notebook use.

Run:  uv run pytest tests -q
(Needs the MCP server running: GTM_OFFLINE=1 python shared/mcp_server.py)
"""
import json
import os
import sys
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gtm_crewai import crew  # noqa: E402
from gtm_crewai.flow import GTMFlow, _parse_json_block  # noqa: E402

MCP_URL = os.environ.get("GTM_MCP_URL", "http://127.0.0.1:8811/mcp")


def _mcp_up() -> bool:
    try:
        return requests.get(MCP_URL.replace("/mcp", "/health"), timeout=2).ok
    except requests.RequestException:
        return False


requires_mcp = pytest.mark.skipif(not _mcp_up(), reason="MCP server not running at " + MCP_URL)


# ---------------------------------------------------------------- config / construction
def test_agent_configs_load_and_strip_whitespace():
    for name in ("head_planner", "research_agent", "analyst_agent", "strategy_agent"):
        cfg = crew.AGENTS_CFG[name]
        assert cfg["role"].strip() and cfg["goal"].strip() and cfg["backstory"].strip()


def test_build_head_planner_has_no_tools():
    agent = crew.build_head_planner()
    assert agent.role == "Head Planner"
    assert not agent.mcps and not agent.tools


@requires_mcp
def test_build_research_agent_has_mcp_and_optional_serpapi():
    agent = crew.build_research_agent(MCP_URL)
    assert agent.mcps and agent.mcps[0].url == MCP_URL
    has_key = bool(os.environ.get("SERPAPI_API_KEY", "").strip())
    assert bool(agent.tools) == has_key  # SerpAPI tool only attached when a key is configured


@requires_mcp
def test_analyst_and_strategy_agents_have_narrower_tool_filters():
    analyst = crew.build_analyst_agent(MCP_URL)
    strategy = crew.build_strategy_agent(MCP_URL)
    # the filters are closures baked at construction time -- check they accept only their allowed tools
    analyst_filter = analyst.mcps[0].tool_filter
    strategy_filter = strategy.mcps[0].tool_filter
    assert analyst_filter(None, {"name": "fetch_page"}) and not analyst_filter(None, {"name": "web_search"})
    assert strategy_filter(None, {"name": "get_evidence"}) and not strategy_filter(None, {"name": "fetch_page"})


def test_task_factories_format_the_yaml_templates():
    agent = crew.build_head_planner()
    task = crew.task_plan_research(agent, product_name="X", product_description="Y",
                                    target_market="Z", competitor_domains="a.com,b.com")
    assert "Product: X" in task.description and "Known competitors: a.com,b.com" in task.description


# ---------------------------------------------------------------- JSON parsing (hallucination/format drift guard)
@pytest.mark.parametrize("raw,expected", [
    ('["q1", "q2"]', ["q1", "q2"]),
    ('```json\n["q1", "q2"]\n```', ["q1", "q2"]),
    ('Sure, here you go:\n["q1"]', ["q1"]),
    ('not json at all', "FALLBACK"),
])
def test_parse_json_block_handles_fences_and_garbage(raw, expected):
    out = _parse_json_block(raw, "FALLBACK")
    assert out == expected


# ---------------------------------------------------------------- Flow tail (real gtm_core, real MCP, no LLM)
@requires_mcp
def test_flow_tail_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("GTM_DATA_DIR", str(tmp_path / "data"))

    flow = GTMFlow()
    flow.state.product_name = "Test Product"
    flow.state.product_description = "desc"
    flow.state.target_market = "market"
    flow.state.competitor_domains = "otter.ai"
    flow.state.mcp_url = MCP_URL
    flow.register_domains()

    # Stub the three LLM stages -- everything downstream is real gtm_core / real file I/O.
    flow.state.questions = ["q1"]
    flow.state.findings = [{"question": "q1", "answer": "a1", "evidence_ids": [], "status": "insufficient_evidence"}]
    flow.state.coverage_estimate = 0.0
    flow.state.analysis_markdown = "no citable facts yet"
    flow.state.strategy_markdown = "## ICPs\nTBD [Assumption]"

    flow.assemble_and_finalize(None)
    assert Path(flow.state.finalize_result["files"]["md"]).exists()
    assert "## References" in Path(flow.state.finalize_result["files"]["md"]).read_text()

    route = flow.check_kpis(None)
    assert route == "fail"  # coverage 0.0 on purpose -- proves the KPI gate actually gates
    flow.flag()
    report = flow.save_report(None)
    assert report["overall_pass"] is False and Path(flow.state.report_path).exists()
    assert json.loads(Path(flow.state.report_path).read_text())["run_id"] == flow.state.run_id
