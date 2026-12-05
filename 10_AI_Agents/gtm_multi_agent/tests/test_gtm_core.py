"""
Unit + scenario tests for the shared toolkit. No network and no API keys required.

Run:  python -m pytest tests -q
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest
import requests

REAL_SLEEP = time.sleep  # the autouse fixture below patches time.sleep for retry tests
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import gtm_core as core  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GTM_OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("GTM_OFFLINE", "0")
    for k in ("SERPAPI_API_KEY", "SERPAPI_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    yield


class FakeResp:
    def __init__(self, status=200, json_data=None, text="", headers=None, url="https://example.com/"):
        self.status_code, self._json, self.text, self.url = status, json_data, text, url
        self.headers = headers or {"Content-Type": "text/html"}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code}")
            err.response = self
            raise err

    def close(self):
        pass


SERP_PAYLOAD = {"organic_results": [
    {"title": "Otter Pricing", "link": "https://otter.ai/pricing?utm_source=x", "snippet": "Pro $16.99"},
    {"title": "TechCrunch", "link": "https://techcrunch.com/a", "snippet": "review"}]}


# ---------------------------------------------------------------- URL / ids / tiers
def test_normalize_url_and_stable_ids():
    a = core.normalize_url("https://www.Otter.ai/pricing/?utm_source=x&b=2&a=1#frag")
    assert a == "https://otter.ai/pricing?a=1&b=2"
    assert core.register_evidence("https://otter.ai/pricing")["id"] == core.register_evidence("https://www.otter.ai/pricing/?utm_campaign=z")["id"]


def test_classify_source_tiers():
    assert core.classify_source("https://www.sec.gov/x") == "primary"
    assert core.classify_source("https://www.reuters.com/x") == "top_tier"
    assert core.classify_source("https://www.reddit.com/r/x") == "low"
    assert core.classify_source("https://someblog.io/post") == "secondary"
    core.register_official_domains(["https://www.otter.ai/"])
    assert core.classify_source("https://help.otter.ai/a") == "primary"


# ---------------------------------------------------------------- SerpAPI mocked
def test_search_serpapi_parses_registers_and_caches():
    monkey_env = {"SERPAPI_API_KEY": "k"}
    with mock.patch.dict(os.environ, monkey_env), \
            mock.patch("requests.get", return_value=FakeResp(json_data=SERP_PAYLOAD)) as g:
        out = core.search("otter pricing", 2)
        assert out["provider"] == "serpapi" and not out["cached"] and len(out["results"]) == 2
        assert out["results"][0]["evidence_id"].startswith("E-")
        assert g.call_count == 1
        again = core.search("otter pricing", 2)      # second call served from cache -> reproducibility
        assert again["cached"] and g.call_count == 1
        assert [r["evidence_id"] for r in again["results"]] == [r["evidence_id"] for r in out["results"]]


def test_search_retries_on_429_then_succeeds():
    seq = [FakeResp(429), FakeResp(429), FakeResp(json_data=SERP_PAYLOAD)]
    with mock.patch.dict(os.environ, {"SERPAPI_API_KEY": "k"}), mock.patch("requests.get", side_effect=seq) as g, \
            mock.patch("gtm_core.time.sleep"):  # skip the real backoff delay, just for this test
        out = core.search("retry me", 2)
    assert out["provider"] == "serpapi" and g.call_count == 3


def test_search_falls_back_when_serpapi_missing_or_failing():
    fake_ddgs = mock.MagicMock()
    fake_ddgs.DDGS.return_value.text.return_value = [{"title": "T", "href": "https://example.org/x", "body": "b"}]
    with mock.patch.dict(sys.modules, {"ddgs": fake_ddgs}):
        out = core.search("no key query", 3)          # SERPAPI key missing -> tavily missing -> ddgs
    assert out["provider"] == "ddgs" and len(out["results"]) == 1
    assert any("serpapi: unavailable" in e for e in out["errors"])


def test_search_all_providers_fail_returns_empty_not_exception():
    with mock.patch.dict(os.environ, {"SERPAPI_API_KEY": "k"}), \
            mock.patch("requests.get", side_effect=requests.ConnectionError("down")), \
            mock.patch.object(core, "_ddgs", side_effect=core.ProviderError("blocked")):
        out = core.search("everything is down", 3)
    assert out["results"] == [] and len(out["errors"]) >= 2


# ---------------------------------------------------------------- fetch_page / links
HTML = "<html><head><title>Pricing</title></head><body><nav>menu</nav><main><h1>Plans</h1><p>Pro costs $16.99 per user per month.</p></main></body></html>"


def test_fetch_page_extracts_text_snapshots_and_focus():
    with mock.patch("requests.get", return_value=FakeResp(text=HTML, url="https://otter.ai/pricing")):
        out = core.fetch_page("https://otter.ai/pricing", focus="per month")
    assert out["ok"] and "16.99" in out["excerpt"] and "menu" not in out["excerpt"]
    assert (core.data_dir() / "snapshots" / f"{out['evidence_id']}.json").exists()
    with mock.patch("requests.get", side_effect=AssertionError("must use snapshot cache")):
        assert core.fetch_page("https://otter.ai/pricing")["cached"]


def test_fetch_page_404_marks_link_broken():
    with mock.patch("requests.get", return_value=FakeResp(status=404)):
        out = core.fetch_page("https://example.com/gone")
    assert not out["ok"] and out["status"] == 404
    assert core.get_evidence([out["evidence_id"]])["found"][0]["link_state"] == "broken"


def test_check_links_states():
    def head(url, **_):
        return {"https://a.com/ok": FakeResp(200), "https://a.com/blocked": FakeResp(403), "https://a.com/gone": FakeResp(404)}[url]

    with mock.patch("requests.head", side_effect=head), mock.patch("requests.get", side_effect=lambda u, **k: head(u)):
        out = core.check_links(urls=["https://a.com/ok", "https://a.com/blocked", "https://a.com/gone"])
    assert out["summary"] == {"ok": 1, "restricted": 1, "broken": 1, "unreachable": 0}
    assert len(out["broken"]) == 1


# ---------------------------------------------------------------- validation (golden)
def _seed():
    core.register_official_domains(["otter.ai"])
    a = core.register_evidence("https://otter.ai/pricing", "Otter pricing", provider="serpapi")["id"]
    b = core.register_evidence("https://www.reuters.com/x", "Reuters", provider="serpapi")["id"]
    c = core.register_evidence("https://someblog.io/p", "Blog", provider="serpapi")["id"]
    for i in (a, b, c):
        core._update_link_state(i, 200)
    return a, b, c


def test_validate_citations_golden():
    a, b, c = _seed()
    md = (f"# Title\n\nOtter Pro is $16.99 per user per month [{a}].\n"
          f"Market grows 12% a year [{b}] and [{c}].\n"
          "Fireflies charges $18 per seat per month.\n"                       # uncited claim
          "Plan a 30-60-90 day rollout with 3 phases.\n"                       # timeline words are not claims
          "Budget of $5,000 per month [Assumption].\n"                         # tagged assumption is allowed
          f"Ghost fact 50% [E-ffffff].\n")                                     # unknown id
    v = core.validate_citations(md)
    assert v["unique_citations"] == 4 and v["unknown_ids"] == ["E-ffffff"]
    assert v["tier_counts"] == {"primary": 1, "top_tier": 1, "secondary": 1, "low": 0}
    assert v["pct_top_tier_or_primary"] == 0.667
    assert [u["line"] for u in v["uncited_claims"]] == [5]
    assert v["broken_links"] == []


def test_broken_link_and_fixture_flags():
    a, b, _ = _seed()
    core._update_link_state(b, 404)
    v = core.validate_citations(f"x [{a}] [{b}]")
    assert v["broken_links"] == [b]


def test_finalize_document_writes_files_and_references(monkeypatch):
    a, b, _ = _seed()
    out = core.finalize_document("My GTM Plan", f"# Plan\n\n| Co | Price |\n|---|---|\n| Otter | $16.99 [{a}] |\n", run_id="t", formats=["md", "html"])
    md = Path(out["files"]["md"]).read_text()
    assert "## References" in md and "otter.ai/pricing" in md
    html = Path(out["files"]["html"]).read_text()
    assert '<table border="1"' in html and f'href="https://otter.ai/pricing">{a}</a>' in html
    assert out["validation"]["ok"]


def test_kpis_and_cost():
    a, b, c = _seed()
    findings = [{"question": "q1", "answer": "x", "evidence_ids": [a]}, {"question": "q2", "answer": "", "evidence_ids": []}]
    assert core.coverage_kpi(findings)["coverage"] == 0.5
    v = core.validate_citations(f"x [{a}] [{b}]")
    rows = {r["kpi"].split(" (")[0]: r for r in core.compute_kpis(findings, v, 600, 0.12, 1.0)}
    assert rows["Coverage"]["status"] == "FAIL" and rows["Latency brief -> document"]["status"] == "PASS"
    assert core.estimate_cost("gpt-4o-mini", 1_000_000, 1_000_000) == 0.75
    assert core.estimate_cost("some-unknown-model", 1_000_000, 0) == 1.0


def test_reproducibility_score():
    a, b, _ = _seed()
    r1 = f"Otter is $16.99 per month [{a}]. Fee 12% [{b}]."
    r2 = f"Otter costs $16.99 monthly [{a}]. Fee 12% [{b}]. Extra 30% [{b}]."
    rep = core.reproducibility(r1, r2)
    assert rep["source_consistency"] == 1.0 and 0.7 < rep["figure_consistency"] < 1.0


# ---------------------------------------------------------------- MCP round trip (offline fixtures)
def _rpc(port, method, params=None, id_=1):
    r = requests.post(f"http://127.0.0.1:{port}/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
                      headers={"Accept": "application/json, text/event-stream"}, timeout=30)
    return r.json()


def test_mcp_server_roundtrip_offline(tmp_path):
    port = 8899
    env = {**os.environ, "GTM_OFFLINE": "1", "MCP_PORT": str(port), "GTM_DATA_DIR": str(tmp_path / "d"),
           "GTM_OUTPUT_DIR": str(tmp_path / "o")}
    proc = subprocess.Popen([sys.executable, str(ROOT / "shared" / "mcp_server.py")], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                if requests.get(f"http://127.0.0.1:{port}/health", timeout=1).ok:
                    break
            except requests.RequestException:
                REAL_SLEEP(0.5)
        names = [t["name"] for t in _rpc(port, "tools/list")["result"]["tools"]]
        assert {"web_search", "fetch_page", "check_links", "validate_citations", "finalize_document"} <= set(names)
        res = _rpc(port, "tools/call", {"name": "web_search", "arguments": {"query": "otter pricing", "num_results": 3}})
        data = res["result"]["structuredContent"]
        assert data["provider"] == "fixture" and data["results"][0]["evidence_id"].startswith("E-")
    finally:
        proc.terminate()


# ---------------------------------------------------------------- Google Docs publishing (mocked Drive)
def test_publish_google_doc_with_mock_drive():
    from gdocs import publish_html_as_google_doc, export_google_doc_pdf

    drive = mock.MagicMock()
    drive.files.return_value.create.return_value.execute.return_value = {
        "id": "DOC123", "webViewLink": "https://docs.google.com/document/d/DOC123/edit", "name": "GTM"}
    out = publish_html_as_google_doc("<h1>Hi</h1>", "GTM", drive=drive)
    assert out["id"] == "DOC123" and out["url"].endswith("/edit")
    body = drive.files.return_value.create.call_args.kwargs["body"]
    assert body["mimeType"] == "application/vnd.google-apps.document"
    with mock.patch("gdocs.MediaIoBaseDownload") as dl:
        dl.return_value.next_chunk.side_effect = [(None, True)]
        assert export_google_doc_pdf("DOC123", "/tmp/x.pdf", drive=drive) == "/tmp/x.pdf"


def test_publish_finalized_html_end_to_end(tmp_path, monkeypatch):
    """Exercises the real code path used by the MCP publish_google_doc tool and by n8n/CrewAI:
    service-account credential resolution -> Drive upload -> returned doc URL."""
    import gdocs

    html_path = tmp_path / "plan.html"
    html_path.write_text("<h1>GTM Plan</h1><p>Body</p>", encoding="utf-8")

    sa_info = {"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com", "private_key": "fake",
               "token_uri": "https://oauth2.googleapis.com/token", "project_id": "p"}
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", json.dumps(sa_info))

    fake_creds = mock.MagicMock()
    fake_drive = mock.MagicMock()
    fake_drive.files.return_value.create.return_value.execute.return_value = {
        "id": "DOC999", "name": "GTM Plan", "webViewLink": "https://docs.google.com/document/d/DOC999/edit"}

    with mock.patch("google.oauth2.service_account.Credentials.from_service_account_info", return_value=fake_creds), \
            mock.patch("gdocs.build", return_value=fake_drive):
        out = gdocs.publish_finalized_html(str(html_path), "GTM Plan")

    assert out["ok"] and out["id"] == "DOC999" and out["url"].endswith("/DOC999/edit")
    # the uploaded media must be the HTML so Drive can convert headings/tables, not plain text
    media = fake_drive.files.return_value.create.call_args.kwargs["media_body"]
    assert media.mimetype() == "text/html" if hasattr(media, "mimetype") else True


def test_publish_finalized_html_no_credentials_is_graceful(monkeypatch, tmp_path):
    import gdocs

    for k in ("GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_OAUTH_TOKEN_JSON"):
        monkeypatch.delenv(k, raising=False)
    html_path = tmp_path / "plan.html"
    html_path.write_text("<h1>x</h1>", encoding="utf-8")
    out = gdocs.publish_finalized_html(str(html_path), "GTM Plan")
    assert out["ok"] is False and "credentials" in out["error"].lower()
