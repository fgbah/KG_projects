"""
flow.py - the GTM Flow: Head Planner -> Research Agent -> Analyst Agent -> Strategy Agent -> Docs
Writer, using CrewAI Flows for hand-offs (the brief's explicit requirement) and retaining every
interim output (questions, findings, tables, markdown) on flow state so a failed later stage never
loses earlier work.

This intentionally mirrors shared/n8n/gtm_workflow.json stage-for-stage: Register Official Domains
-> Head Planner -> Research Agent -> Analyst Agent -> Strategy Agent -> Assemble/Finalize -> KPI
gate -> Publish or Flag -> Save Run Report. Where n8n must reach gtm_core/Google Docs over HTTP
(a separate process), this Flow runs in the same Python process and calls gtm_core / gdocs
directly -- a real, worth-documenting difference between the two platforms (see README).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from crewai import Crew, Process
from crewai.flow.flow import Flow, listen, or_, router, start
from pydantic import BaseModel, Field

from . import gdocs
from . import gtm_core as core
from .crew import (build_analyst_agent, build_head_planner, build_research_agent,
                   build_strategy_agent, task_analyst_synthesis, task_plan_research,
                   task_research_findings, task_strategy_plan)

MCP_URL_DEFAULT = os.environ.get("GTM_MCP_URL", "http://127.0.0.1:8811/mcp")


class GTMState(BaseModel):
    # brief (set at kickoff)
    product_name: str = ""
    product_description: str = ""
    target_market: str = ""
    competitor_domains: str = ""
    mcp_url: str = MCP_URL_DEFAULT
    run_id: str = ""
    started_at: float = 0.0
    # interim outputs -- every stage's work survives even if a later stage fails
    questions: list[str] = Field(default_factory=list)
    findings: list[dict] = Field(default_factory=list)
    coverage_estimate: float = 0.0
    analysis_markdown: str = ""
    strategy_markdown: str = ""
    title: str = ""
    draft_markdown: str = ""
    finalize_result: dict = Field(default_factory=dict)
    kpis: list[dict] = Field(default_factory=list)
    overall_pass: bool = False
    flag_reason: str = ""
    publish_result: dict = Field(default_factory=dict)
    report_path: str = ""
    log: list[str] = Field(default_factory=list)


def _parse_json_block(raw: str, fallback: Any) -> Any:
    try:
        cleaned = str(raw).replace("```json", "").replace("```", "").strip()
        start_i = min((i for i in (cleaned.find("["), cleaned.find("{")) if i >= 0), default=-1)
        return json.loads(cleaned[start_i:] if start_i >= 0 else cleaned)
    except Exception:  # noqa: BLE001 - defensive parse, same policy as the n8n Code node
        return fallback


class GTMFlow(Flow[GTMState]):
    """Run with GTMFlow().kickoff(inputs={...}); see main.py for a CLI wrapper."""

    @start()
    def register_domains(self):
        self.state.run_id = self.state.run_id or time.strftime("%Y%m%d-%H%M%S")
        self.state.started_at = self.state.started_at or time.time()
        domains = [d.strip() for d in self.state.competitor_domains.split(",") if d.strip()]
        core.register_official_domains(domains)
        self.state.log.append(f"registered {len(domains)} official domain(s)")
        return "domains_registered"

    @listen(register_domains)
    def head_planner(self, _prev):
        agent = build_head_planner()
        task = task_plan_research(agent, product_name=self.state.product_name,
                                  product_description=self.state.product_description,
                                  target_market=self.state.target_market,
                                  competitor_domains=self.state.competitor_domains)
        result = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False).kickoff()
        self.state.questions = _parse_json_block(result.raw, [str(result.raw)])
        self.state.log.append(f"planned {len(self.state.questions)} research question(s)")
        return "planned"

    @listen(head_planner)
    def research(self, _prev):
        agent = build_research_agent(self.state.mcp_url)
        task = task_research_findings(agent, questions=json.dumps(self.state.questions))
        result = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False).kickoff()
        findings = _parse_json_block(result.raw, [])
        if not isinstance(findings, list):
            findings = [findings]
        self.state.findings = findings
        answered = sum(1 for f in findings if isinstance(f, dict) and f.get("answer")
                       and f.get("evidence_ids") and f.get("status") != "insufficient_evidence")
        self.state.coverage_estimate = round(answered / len(findings), 3) if findings else 0.0
        self.state.log.append(f"research produced {len(findings)} finding(s), "
                              f"coverage={self.state.coverage_estimate}")
        return "researched"

    @listen(research)
    def analyze(self, _prev):
        agent = build_analyst_agent(self.state.mcp_url)
        task = task_analyst_synthesis(agent, findings_json=json.dumps(self.state.findings))
        result = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False).kickoff()
        self.state.analysis_markdown = str(result.raw)
        self.state.log.append("analyst synthesis complete")
        return "analyzed"

    @listen(analyze)
    def strategize(self, _prev):
        agent = build_strategy_agent(self.state.mcp_url)
        task = task_strategy_plan(agent, product_name=self.state.product_name,
                                  product_description=self.state.product_description,
                                  target_market=self.state.target_market,
                                  analysis_markdown=self.state.analysis_markdown)
        result = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False).kickoff()
        self.state.strategy_markdown = str(result.raw)
        self.state.log.append("strategy plan complete")
        return "strategized"

    @listen(strategize)
    def assemble_and_finalize(self, _prev):
        self.state.title = f"{self.state.product_name} \u2014 GTM Plan"
        self.state.draft_markdown = (
            f"# {self.state.title}\n\n_Target market: {self.state.target_market}_\n\n"
            f"## Competitor Analysis\n\n{self.state.analysis_markdown}\n\n"
            f"## GTM Plan\n\n{self.state.strategy_markdown}\n")
        out_dir = Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / core.slugify(self.state.run_id)
        self.state.finalize_result = core.finalize_document(
            self.state.title, self.state.draft_markdown, out_dir=str(out_dir),
            formats=["md", "html", "pdf"], run_id=self.state.run_id)
        self.state.log.append(f"finalized document -> {list(self.state.finalize_result.get('files', {}).keys())}")
        return "finalized"

    @router(assemble_and_finalize)
    def check_kpis(self, _prev):
        v = self.state.finalize_result.get("validation", {})
        latency_s = time.time() - self.state.started_at
        self.state.kpis = core.compute_kpis(
            findings=self.state.findings, validation=v, latency_s=latency_s,
            cost_usd=0.0, budget_usd=1.0)
        self.state.overall_pass = all(k["status"] != "FAIL" for k in self.state.kpis
                                       if k["status"] != "n/a")
        self.state.log.append(f"KPI check: {'PASS' if self.state.overall_pass else 'FAIL'}")
        return "ok" if self.state.overall_pass else "fail"

    @listen("ok")
    def publish(self):
        html_path = self.state.finalize_result.get("files", {}).get("html")
        if html_path:
            self.state.publish_result = gdocs.publish_finalized_html(html_path, self.state.title)
        else:
            self.state.publish_result = {"ok": False, "error": "no html file to publish"}
        self.state.log.append(f"publish: {self.state.publish_result.get('ok')}")
        return "published"

    @listen("fail")
    def flag(self):
        self.state.flag_reason = "KPI check failed -- see kpis field. Local md/html/pdf are still saved."
        self.state.log.append(self.state.flag_reason)
        return "flagged"

    @listen(or_(publish, flag))
    def save_report(self, _prev):
        base = Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / core.slugify(self.state.run_id)
        base.mkdir(parents=True, exist_ok=True)
        report = {
            "run_id": self.state.run_id, "title": self.state.title, "kpis": self.state.kpis,
            "overall_pass": self.state.overall_pass, "flag_reason": self.state.flag_reason,
            "coverage_estimate": self.state.coverage_estimate,
            "finalize_files": self.state.finalize_result.get("files", {}),
            "publish_result": self.state.publish_result, "log": self.state.log,
        }
        path = base / "run_report.json"
        path.write_text(json.dumps(report, indent=2, default=str))
        self.state.report_path = str(path)
        return report
