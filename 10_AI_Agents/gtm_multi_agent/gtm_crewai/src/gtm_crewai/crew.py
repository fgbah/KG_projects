"""
crew.py - builds the four GTM agents (and their tasks) from config/agents.yaml and config/tasks.yaml.

Tool wiring mirrors the n8n implementation exactly, so a difference in output between the two
pipelines reflects the orchestration layer, not divergent tool access:
  - Research Agent:  MCP (web_search, fetch_page, get_evidence) + SerpAPI (if SERPAPI_API_KEY is set)
  - Analyst Agent:    MCP (fetch_page, get_evidence) only -- no open web search
  - Strategy Agent:   MCP (get_evidence) only -- can double-check a fact, can't go research new ones
  - Head Planner:     no tools -- pure decomposition from the brief
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import yaml
from crewai import Agent, Task
from crewai.mcp.config import MCPServerHTTP

CONFIG_DIR = Path(__file__).parent / "config"


def _load(name: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / name).read_text())


AGENTS_CFG = _load("agents.yaml")
TASKS_CFG = _load("tasks.yaml")

DEFAULT_MODEL = os.environ.get("GTM_CREWAI_MODEL", "gpt-4o-mini")


def _mcp_tool_filter(allowed: set[str]):
    """crewai calls this with (context, tool) for each tool the MCP server advertises; returning
    False hides it from this agent -- this is how one shared MCP server gives each agent a
    different, narrower toolset without running separate servers."""

    def _filter(context, tool: dict) -> bool:  # noqa: ARG001 - context unused, required by signature
        return tool.get("name") in allowed

    return _filter


def _mcp_server(mcp_url: str, allowed_tools: set[str]) -> MCPServerHTTP:
    return MCPServerHTTP(url=mcp_url, streamable=True, tool_filter=_mcp_tool_filter(allowed_tools))


def _serpapi_tools() -> list:
    """Only attach the SerpAPI tool if a key is configured -- otherwise the tool itself raises at
    construction time. Research still works via the MCP server's own web_search (which has its own
    SerpAPI -> Tavily -> DuckDuckGo fallback chain), so this is a bonus tool, not a hard dependency."""
    if not os.environ.get("SERPAPI_API_KEY", "").strip():
        return []
    try:
        from crewai_tools import SerpApiGoogleSearchTool

        return [SerpApiGoogleSearchTool()]
    except Exception:  # noqa: BLE001 - missing optional dep or bad key must not break the crew
        return []


def _agent_kwargs(cfg: dict) -> dict:
    return {"role": cfg["role"].strip(), "goal": cfg["goal"].strip(), "backstory": cfg["backstory"].strip()}


def build_head_planner(model: str = DEFAULT_MODEL) -> Agent:
    cfg = AGENTS_CFG["head_planner"]
    return Agent(**_agent_kwargs(cfg), llm=model, verbose=False)


def build_research_agent(mcp_url: str, model: str = DEFAULT_MODEL) -> Agent:
    cfg = AGENTS_CFG["research_agent"]
    mcp = _mcp_server(mcp_url, {"web_search", "fetch_page", "get_evidence"})
    return Agent(**_agent_kwargs(cfg), llm=model, mcps=[mcp], tools=_serpapi_tools(), verbose=False)


def build_analyst_agent(mcp_url: str, model: str = DEFAULT_MODEL) -> Agent:
    cfg = AGENTS_CFG["analyst_agent"]
    mcp = _mcp_server(mcp_url, {"fetch_page", "get_evidence"})
    return Agent(**_agent_kwargs(cfg), llm=model, mcps=[mcp], verbose=False)


def build_strategy_agent(mcp_url: str, model: str = DEFAULT_MODEL) -> Agent:
    cfg = AGENTS_CFG["strategy_agent"]
    mcp = _mcp_server(mcp_url, {"get_evidence"})
    return Agent(**_agent_kwargs(cfg), llm=model, mcps=[mcp], verbose=False)


def task_plan_research(agent: Agent, **fmt) -> Task:
    cfg = TASKS_CFG["plan_research"]
    return Task(description=cfg["description"].format(**fmt), expected_output=cfg["expected_output"], agent=agent)


def task_research_findings(agent: Agent, **fmt) -> Task:
    cfg = TASKS_CFG["research_findings"]
    return Task(description=cfg["description"].format(**fmt), expected_output=cfg["expected_output"], agent=agent)


def task_analyst_synthesis(agent: Agent, **fmt) -> Task:
    cfg = TASKS_CFG["analyst_synthesis"]
    return Task(description=cfg["description"].format(**fmt), expected_output=cfg["expected_output"], agent=agent)


def task_strategy_plan(agent: Agent, **fmt) -> Task:
    cfg = TASKS_CFG["strategy_plan"]
    return Task(description=cfg["description"].format(**fmt), expected_output=cfg["expected_output"], agent=agent)
