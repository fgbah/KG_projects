"""
main.py - CLI entrypoint for the gtm-crewai project.

  uv run python -m gtm_crewai.main run      -- run the flow once with the brief below (or --brief-json FILE)
  uv run python -m gtm_crewai.main chat      -- interactive chatbot that collects a brief, then runs the flow

Equivalent to the "crewai run" entrypoint a `crewai create crew` scaffold would generate, plus the
chatbot mode the capstone's deliverables ask for (see also app.py for a Streamlit version to
screenshot).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .flow import GTMFlow

DEFAULT_BRIEF = {
    "product_name": "Otter.ai Competitor",
    "product_description": ("An AI meeting assistant that joins sales calls, transcribes them, and "
                            "auto-generates CRM-ready summaries and action items."),
    "target_market": "B2B SaaS sales teams, 50-500 employees",
    "competitor_domains": "otter.ai,fireflies.ai,fathom.video",
}


def run_once(brief: dict, mcp_url: str) -> dict:
    flow = GTMFlow()
    flow.state.product_name = brief["product_name"]
    flow.state.product_description = brief["product_description"]
    flow.state.target_market = brief["target_market"]
    flow.state.competitor_domains = brief["competitor_domains"]
    flow.state.mcp_url = mcp_url
    flow.kickoff()
    return json.loads(Path(flow.state.report_path).read_text()) if flow.state.report_path else {}


def cmd_run(args: argparse.Namespace) -> None:
    brief = json.loads(Path(args.brief_json).read_text()) if args.brief_json else DEFAULT_BRIEF
    report = run_once(brief, args.mcp_url)
    print(json.dumps(report, indent=2, default=str))


def cmd_chat(args: argparse.Namespace) -> None:
    """A minimal terminal chatbot: ask a few questions, confirm, then run the flow -- this is the
    'CrewAI chatbot' the capstone asks for screenshots of (see app.py for the Streamlit version)."""
    print("GTM Planner chatbot. Answer a few questions and I'll research + draft your GTM plan.\n")
    brief = {
        "product_name": input("Product name: ").strip() or DEFAULT_BRIEF["product_name"],
        "product_description": input("One-line product description: ").strip() or DEFAULT_BRIEF["product_description"],
        "target_market": input("Target market: ").strip() or DEFAULT_BRIEF["target_market"],
        "competitor_domains": input("Competitor domains (comma-separated): ").strip() or DEFAULT_BRIEF["competitor_domains"],
    }
    print("\nResearching and drafting -- this calls the MCP server and an LLM, so it can take a few minutes...\n")
    report = run_once(brief, args.mcp_url)
    print(json.dumps(report, indent=2, default=str))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="gtm-crewai: Multi-Agent Market Research & GTM Planning")
    parser.add_argument("--mcp-url", default="http://127.0.0.1:8811/mcp")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run the flow once")
    p_run.add_argument("--brief-json", help="path to a JSON file with product_name/product_description/"
                       "target_market/competitor_domains")
    p_run.set_defaults(func=cmd_run)

    p_chat = sub.add_parser("chat", help="interactive terminal chatbot")
    p_chat.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
