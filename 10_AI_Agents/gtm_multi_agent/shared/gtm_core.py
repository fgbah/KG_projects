"""
gtm_core.py - shared research toolkit for the GTM capstone.

Used by:
  * the MCP server (mcp_server.py)        -> tools called by n8n and CrewAI
  * the CrewAI project (copied in as gtm_crewai/core.py)
  * the notebook's evaluation / test cells

Design goals (each maps to a risk in the project brief):
  * Source volatility  -> SQLite search cache + page snapshots + timestamps on every evidence row
  * API rate limits    -> exponential backoff with jitter, provider fallback chain
  * Hallucinations     -> deterministic evidence IDs (E-xxxxxx) + citation validator that flags uncited claims
  * Formatting drift   -> one finalize_document() used by both pipelines (same HTML/CSS, same references table)
  * Cost overruns      -> token/cost estimator + KPI checker
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

log = logging.getLogger("gtm_core")

__version__ = "1.0.0"

# --------------------------------------------------------------------------------------
# Configuration helpers
# --------------------------------------------------------------------------------------

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 GTMResearchBot/1.0"
)


def offline() -> bool:
    """Offline mode serves bundled fixtures (used by tests and dry runs). Never mixes with real evidence."""
    return os.environ.get("GTM_OFFLINE", "0").strip().lower() in ("1", "true", "yes")


def data_dir() -> Path:
    base = Path(os.environ.get("GTM_DATA_DIR", "./data")).expanduser().resolve()
    if offline():
        base = base / "offline"  # keep fixture evidence away from real evidence
    (base / "snapshots").mkdir(parents=True, exist_ok=True)
    return base


def cache_ttl_seconds() -> float:
    return float(os.environ.get("GTM_CACHE_TTL_HOURS", "168")) * 3600.0


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------------------
# SQLite store (search cache, evidence registry, official domains, tool-call log)
# --------------------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS search_cache(
    key TEXT PRIMARY KEY, query TEXT, provider TEXT, results_json TEXT, retrieved_at REAL);
CREATE TABLE IF NOT EXISTS evidence(
    id TEXT PRIMARY KEY, url TEXT, url_norm TEXT, title TEXT, snippet TEXT, domain TEXT,
    tier TEXT, provider TEXT, retrieved_at TEXT, http_status INTEGER,
    link_state TEXT DEFAULT 'unchecked', content_hash TEXT, snapshot_path TEXT);
CREATE TABLE IF NOT EXISTS official_domains(domain TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS tool_calls(
    ts TEXT, tool TEXT, run_id TEXT, args TEXT, latency_ms INTEGER, ok INTEGER, note TEXT);
"""


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(data_dir() / "gtm.sqlite"), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.executescript(_SCHEMA)
    return conn


# --------------------------------------------------------------------------------------
# URL normalisation, evidence IDs, source tiers
# --------------------------------------------------------------------------------------

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gclid", "fbclid", "mc_cid", "mc_eid", "ref", "ref_src", "igshid",
}


def normalize_url(url: str) -> str:
    """Canonical form used for dedupe + IDs: lower-case host, no www, no fragment, no tracking params."""
    u = urlparse((url or "").strip())
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = f":{u.port}" if u.port and u.port not in (80, 443) else ""
    path = u.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = urlencode(sorted((k, v) for k, v in parse_qsl(u.query) if k.lower() not in _TRACKING_PARAMS))
    return urlunparse((u.scheme.lower() or "https", host + port, path, "", query, ""))


def domain_of(url: str) -> str:
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


CITE_RE = re.compile(r"\bE-[0-9a-f]{6,10}\b")


def _hash_id(url_norm: str, n: int) -> str:
    return "E-" + hashlib.sha1(url_norm.encode("utf-8")).hexdigest()[:n]


TOP_TIER_DOMAINS = {
    # wire services / business press
    "reuters.com", "bloomberg.com", "wsj.com", "ft.com", "nytimes.com", "economist.com", "apnews.com",
    "bbc.com", "bbc.co.uk", "cnbc.com", "forbes.com", "fortune.com", "businessinsider.com",
    "theguardian.com", "washingtonpost.com", "axios.com",
    # tech press
    "techcrunch.com", "theverge.com", "wired.com", "arstechnica.com", "venturebeat.com", "zdnet.com",
    "technologyreview.com", "theinformation.com", "protocol.com",
    # analysts / consultancies / data
    "gartner.com", "forrester.com", "idc.com", "statista.com", "mckinsey.com", "bcg.com", "bain.com",
    "deloitte.com", "pwc.com", "kpmg.com", "hbr.org", "crunchbase.com", "pitchbook.com", "cbinsights.com",
    "g2.com", "capterra.com", "trustradius.com", "similarweb.com",
    # research / institutions
    "sec.gov", "nature.com", "science.org", "arxiv.org", "ieee.org", "acm.org", "brookings.edu",
    "pewresearch.org", "worldbank.org", "oecd.org", "imf.org", "who.int", "europa.eu",
}
LOW_QUALITY_DOMAINS = {
    "reddit.com", "quora.com", "pinterest.com", "facebook.com", "twitter.com", "x.com",
    "tiktok.com", "medium.com", "youtube.com", "instagram.com", "linkedin.com", "answers.com",
}
_PRIMARY_SUFFIXES = (".gov", ".gov.uk", ".mil", ".int")
_TOP_SUFFIXES = (".edu", ".ac.uk")


def _domain_matches(domain: str, candidates: Iterable[str]) -> bool:
    return any(domain == c or domain.endswith("." + c) for c in candidates)


def official_domain_set() -> set:
    with db() as conn:
        return {r["domain"] for r in conn.execute("SELECT domain FROM official_domains")}


def classify_source(url: str, official: Optional[set] = None) -> str:
    """primary | top_tier | secondary | low.

    primary   = registered official vendor/company domains, government/regulator sites, SEC filings
    top_tier  = reputable press, analyst firms, review platforms, universities
    """
    d = domain_of(url)
    if not d:
        return "low"
    if official is None:
        official = official_domain_set()
    if _domain_matches(d, official) or d.endswith(_PRIMARY_SUFFIXES) or d == "sec.gov":
        return "primary"
    if _domain_matches(d, TOP_TIER_DOMAINS) or d.endswith(_TOP_SUFFIXES):
        return "top_tier"
    if _domain_matches(d, LOW_QUALITY_DOMAINS):
        return "low"
    return "secondary"


def register_official_domains(domains: Iterable[str]) -> dict:
    """Planner tells us which domains are the competitors' own sites (=> 'primary' sources)."""
    clean = []
    for d in domains or []:
        d = (d or "").strip().lower()
        d = re.sub(r"^https?://", "", d).split("/")[0]
        d = d[4:] if d.startswith("www.") else d
        if d and "." in d:
            clean.append(d)
    with db() as conn:
        conn.executemany("INSERT OR IGNORE INTO official_domains(domain) VALUES (?)", [(d,) for d in clean])
        conn.commit()
        # re-tier evidence that already exists
        official = {r["domain"] for r in conn.execute("SELECT domain FROM official_domains")}
        for row in conn.execute("SELECT id, url FROM evidence").fetchall():
            conn.execute("UPDATE evidence SET tier=? WHERE id=?", (classify_source(row["url"], official), row["id"]))
        conn.commit()
    return {"registered": clean, "total_official_domains": len(official)}


def register_evidence(url: str, title: str = "", snippet: str = "", provider: str = "") -> dict:
    """Insert/update an evidence row; returns {id, tier, ...}. ID is a stable hash of the normalised URL."""
    url_norm = normalize_url(url)
    with db() as conn:
        official = {r["domain"] for r in conn.execute("SELECT domain FROM official_domains")}
        for n in (6, 8, 10):
            eid = _hash_id(url_norm, n)
            row = conn.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
            if row is None or row["url_norm"] == url_norm:
                break
        tier = classify_source(url, official)
        if row is None:
            conn.execute(
                "INSERT INTO evidence(id,url,url_norm,title,snippet,domain,tier,provider,retrieved_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (eid, url, url_norm, title or "", (snippet or "")[:500], domain_of(url), tier, provider, now_iso()),
            )
        else:
            conn.execute(
                "UPDATE evidence SET title=COALESCE(NULLIF(?, ''), title), snippet=COALESCE(NULLIF(?, ''), snippet), "
                "tier=?, retrieved_at=? WHERE id=?",
                (title or "", (snippet or "")[:500], tier, now_iso(), eid),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
    return dict(row)


def get_evidence(ids: Iterable[str]) -> dict:
    ids = [i for i in ids or []]
    out, missing = [], []
    with db() as conn:
        for i in ids:
            row = conn.execute("SELECT * FROM evidence WHERE id=?", (i,)).fetchone()
            if row:
                out.append({k: row[k] for k in ("id", "url", "title", "snippet", "domain", "tier", "provider",
                                                 "retrieved_at", "http_status", "link_state")})
            else:
                missing.append(i)
    return {"found": out, "missing": missing}


# --------------------------------------------------------------------------------------
# Retry helper (exponential backoff + jitter)
# --------------------------------------------------------------------------------------

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ProviderUnavailable(Exception):
    """Provider not configured (missing key / package)."""


class ProviderError(Exception):
    """Provider configured but failed after retries."""


def with_backoff(fn: Callable[[], Any], tries: int = 4, base: float = 1.0, cap: float = 20.0, label: str = "call") -> Any:
    last: Optional[Exception] = None
    for attempt in range(1, tries + 1):
        try:
            return fn()
        except requests.RequestException as exc:
            last = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is not None and status not in RETRYABLE_STATUS:
                raise
            if attempt == tries:
                break
            delay = min(cap, base * (2 ** (attempt - 1))) + random.uniform(0, 0.3 * base)
            log.warning("%s failed (%s); retry %d/%d in %.1fs", label, status or type(exc).__name__, attempt, tries - 1, delay)
            time.sleep(delay)
    assert last is not None
    raise last


# --------------------------------------------------------------------------------------
# Search providers
# --------------------------------------------------------------------------------------

def _serpapi(query: str, n: int) -> list:
    key = os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERPAPI_KEY")
    if not key:
        raise ProviderUnavailable("SERPAPI_API_KEY not set")

    def call():
        r = requests.get(
            "https://serpapi.com/search.json",
            params={"engine": "google", "q": query, "num": n, "hl": "en", "gl": "us", "api_key": key},
            timeout=25,
        )
        r.raise_for_status()
        return r.json()

    data = with_backoff(call, label="serpapi")
    err = data.get("error")
    if err:
        if "hasn't returned any results" in str(err):
            return []
        raise ProviderError(f"SerpAPI error: {err}")
    return [
        {"title": o.get("title", ""), "url": o.get("link", ""), "snippet": o.get("snippet", ""), "published": o.get("date")}
        for o in data.get("organic_results", [])[:n]
        if o.get("link")
    ]


def _tavily(query: str, n: int) -> list:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        raise ProviderUnavailable("TAVILY_API_KEY not set")

    def call():
        r = requests.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"query": query, "max_results": n, "search_depth": "basic"},
            timeout=30,
        )
        r.raise_for_status()
        return r.json()

    data = with_backoff(call, label="tavily")
    return [
        {"title": o.get("title", ""), "url": o.get("url", ""), "snippet": (o.get("content") or "")[:400], "published": None}
        for o in data.get("results", [])[:n]
        if o.get("url")
    ]


def _ddgs(query: str, n: int) -> list:
    try:
        from ddgs import DDGS  # package renamed from duckduckgo-search
    except ImportError as exc:
        raise ProviderUnavailable("ddgs package not installed") from exc
    try:
        hits = list(DDGS().text(query, max_results=n))
    except Exception as exc:  # noqa: BLE001 - ddgs raises its own exception types
        raise ProviderError(f"ddgs error: {exc}") from exc
    return [
        {"title": h.get("title", ""), "url": h.get("href", ""), "snippet": (h.get("body") or "")[:400], "published": None}
        for h in hits
        if h.get("href")
    ]


def _fixture_path() -> Path:
    return Path(os.environ.get("GTM_FIXTURES", Path(__file__).parent / "fixtures" / "search_fixtures.json"))


def _load_fixtures() -> dict:
    p = _fixture_path()
    if not p.exists():
        return {"queries": {}, "pages": {}, "default": []}
    return json.loads(p.read_text())


def _fixture_search(query: str, n: int) -> list:
    fx = _load_fixtures()
    q = query.lower()
    for needle, results in fx.get("queries", {}).items():
        if needle.lower() in q:
            return results[:n]
    return fx.get("default", [])[:n]


PROVIDERS: dict = {"serpapi": _serpapi, "tavily": _tavily, "ddgs": _ddgs}


def _provider_order() -> list:
    raw = os.environ.get("GTM_SEARCH_PROVIDERS", "serpapi,tavily,ddgs")
    return [p.strip() for p in raw.split(",") if p.strip() in PROVIDERS]


def search(query: str, num_results: int = 5, use_cache: bool = True, providers: Optional[list] = None) -> dict:
    """Cached, multi-provider web search that registers every hit as evidence."""
    query = (query or "").strip()
    if not query:
        return {"query": query, "provider": None, "cached": False, "retrieved_at": now_iso(), "results": [],
                "errors": ["empty query"]}
    num_results = max(1, min(int(num_results), 10))
    key = hashlib.sha1(f"{query.lower()}|{num_results}".encode()).hexdigest()
    errors: list = []
    provider = None
    cached = False
    raw: list = []

    if use_cache:
        with db() as conn:
            row = conn.execute("SELECT * FROM search_cache WHERE key=?", (key,)).fetchone()
        if row and (time.time() - row["retrieved_at"]) < cache_ttl_seconds():
            raw, provider, cached = json.loads(row["results_json"]), row["provider"], True
            retrieved_at = datetime.fromtimestamp(row["retrieved_at"], timezone.utc).replace(microsecond=0).isoformat()

    if not cached:
        retrieved_at = now_iso()
        if offline():
            raw, provider = _fixture_search(query, num_results), "fixture"
        else:
            for name in providers or _provider_order():
                try:
                    raw = PROVIDERS[name](query, num_results)
                    provider = name
                    if raw:
                        break
                    errors.append(f"{name}: no results")
                except ProviderUnavailable as exc:
                    errors.append(f"{name}: unavailable ({exc})")
                except Exception as exc:  # noqa: BLE001 - keep falling through the chain
                    errors.append(f"{name}: {type(exc).__name__}: {exc}")
        if raw:
            with db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO search_cache(key,query,provider,results_json,retrieved_at) VALUES (?,?,?,?,?)",
                    (key, query, provider, json.dumps(raw), time.time()),
                )
                conn.commit()

    results = []
    for item in raw:
        ev = register_evidence(item["url"], item.get("title", ""), item.get("snippet", ""), provider or "")
        results.append({
            "evidence_id": ev["id"], "title": item.get("title", ""), "url": item["url"],
            "snippet": item.get("snippet", ""), "tier": ev["tier"], "domain": ev["domain"],
            "published": item.get("published"),
        })
    return {"query": query, "provider": provider, "cached": cached, "retrieved_at": retrieved_at,
            "results": results, "errors": errors}


# --------------------------------------------------------------------------------------
# Page fetching, snapshots, link checking
# --------------------------------------------------------------------------------------

def classify_status(status: Optional[int]) -> str:
    if status is None:
        return "unreachable"
    if 200 <= status < 400:
        return "ok"
    if status in (401, 403, 429, 999):
        return "restricted"   # bot-blocked / login wall: page exists but we cannot read it automatically
    return "broken"           # 404/410/5xx ...


def _extract_text(html: str) -> tuple:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe"]):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    text = re.sub(r"\s+", " ", " ".join(root.stripped_strings)).strip()
    return title, text


def _focus_excerpt(text: str, focus: str, max_chars: int) -> str:
    """Return windows of text around focus keywords (e.g. 'price per month') so pricing tables are not lost."""
    words = [w for w in re.split(r"[\s,;]+", (focus or "").lower()) if len(w) > 2]
    if not words:
        return text[:max_chars]
    lowered = text.lower()
    spans = []
    for w in words:
        start = 0
        while len(spans) < 60:
            i = lowered.find(w, start)
            if i < 0:
                break
            spans.append((max(0, i - 160), min(len(text), i + 240)))
            start = i + len(w) + 200
    if not spans:
        return text[:max_chars]
    spans.sort()
    merged = [spans[0]]
    for s, e in spans[1:]:
        if s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    out, total = [], 0
    for s, e in merged:
        chunk = text[s:e]
        if total + len(chunk) > max_chars:
            chunk = chunk[: max_chars - total]
        out.append(chunk)
        total += len(chunk)
        if total >= max_chars:
            break
    return " ... ".join(out)


def fetch_page(url: str, max_chars: int = 3500, focus: str = "", use_cache: bool = True) -> dict:
    """Download a page, store a snapshot (+timestamp/hash), return a focused excerpt with its evidence ID."""
    max_chars = max(500, min(int(max_chars), 12000))
    ev = register_evidence(url)
    eid = ev["id"]
    snap_json = data_dir() / "snapshots" / f"{eid}.json"

    if use_cache and snap_json.exists():
        meta = json.loads(snap_json.read_text())
        age = time.time() - meta.get("fetched_epoch", 0)
        if age < cache_ttl_seconds() and meta.get("status", 0) < 400:
            return {"ok": True, "evidence_id": eid, "url": url, "final_url": meta.get("final_url", url),
                    "status": meta["status"], "title": meta.get("title", ""),
                    "excerpt": _focus_excerpt(meta.get("text", ""), focus, max_chars),
                    "chars": len(meta.get("text", "")), "retrieved_at": meta["fetched_at"], "cached": True,
                    "tier": ev["tier"]}

    if offline():
        page = _load_fixtures().get("pages", {}).get(normalize_url(url))
        if page is None:
            return {"ok": False, "evidence_id": eid, "url": url, "status": 404, "error": "fixture page not found"}
        title, text, status, final_url, html = page.get("title", ""), page.get("text", ""), 200, url, ""
    else:
        try:
            def call():
                r = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.8"},
                                 timeout=20, allow_redirects=True)
                if r.status_code in RETRYABLE_STATUS:
                    r.raise_for_status()
                return r

            resp = with_backoff(call, tries=3, label="fetch_page")
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            _update_link_state(eid, status)
            return {"ok": False, "evidence_id": eid, "url": url, "status": status,
                    "error": f"{type(exc).__name__}: {exc}"[:300]}
        status, final_url, html = resp.status_code, resp.url, resp.text
        _update_link_state(eid, status)
        if status >= 400:
            return {"ok": False, "evidence_id": eid, "url": url, "status": status,
                    "error": f"HTTP {status} ({classify_status(status)})", "link_state": classify_status(status)}
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype and "text" not in ctype and "xml" not in ctype:
            return {"ok": False, "evidence_id": eid, "url": url, "status": status,
                    "error": f"unsupported content-type {ctype}"}
        title, text = _extract_text(html)

    fetched_at = now_iso()
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    snap = {"url": url, "final_url": final_url, "status": status, "title": title, "text": text[:200000],
            "fetched_at": fetched_at, "fetched_epoch": time.time(), "content_hash": content_hash}
    snap_json.write_text(json.dumps(snap))
    if html:
        (data_dir() / "snapshots" / f"{eid}.html").write_text(html[:600000], encoding="utf-8", errors="ignore")
    with db() as conn:
        conn.execute("UPDATE evidence SET title=COALESCE(NULLIF(?, ''), title), http_status=?, link_state=?, "
                     "content_hash=?, snapshot_path=?, retrieved_at=? WHERE id=?",
                     (title, status, classify_status(status), content_hash, str(snap_json), fetched_at, eid))
        conn.commit()
    return {"ok": True, "evidence_id": eid, "url": url, "final_url": final_url, "status": status, "title": title,
            "excerpt": _focus_excerpt(text, focus, max_chars), "chars": len(text), "retrieved_at": fetched_at,
            "cached": False, "tier": ev["tier"]}


def _update_link_state(eid: str, status: Optional[int]) -> None:
    with db() as conn:
        conn.execute("UPDATE evidence SET http_status=?, link_state=? WHERE id=?", (status, classify_status(status), eid))
        conn.commit()


def check_links(urls: Optional[list] = None, evidence_ids: Optional[list] = None, timeout: int = 10) -> dict:
    """HEAD (fallback GET) each link. Broken = 404/410/5xx/unreachable. 401/403/429 are 'restricted', not broken."""
    targets: list = []
    for u in urls or []:
        targets.append((register_evidence(u)["id"], u))
    for i in evidence_ids or []:
        found = get_evidence([i])["found"]
        if found:
            targets.append((i, found[0]["url"]))
    results = []
    for eid, url in targets:
        if offline():
            status = 200  # fixtures: every registered link is considered reachable
        else:
            status = None
            try:
                r = requests.head(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, allow_redirects=True)
                status = r.status_code
                if status in (403, 405, 501) or status >= 500:
                    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, stream=True, allow_redirects=True)
                    status = r.status_code
                    r.close()
            except requests.RequestException:
                status = None
        _update_link_state(eid, status)
        results.append({"evidence_id": eid, "url": url, "status": status, "state": classify_status(status)})
    summary = {s: sum(1 for r in results if r["state"] == s) for s in ("ok", "restricted", "broken", "unreachable")}
    return {"checked": len(results), "summary": summary, "results": results,
            "broken": [r for r in results if r["state"] in ("broken", "unreachable")]}


# --------------------------------------------------------------------------------------
# Citation validation (hallucination guard)
# --------------------------------------------------------------------------------------

_NUMBERISH = re.compile(r"(\$|€|£|%|\d)")
_TIMELINE = re.compile(
    r"(?i)\b(?:day|days|week|weeks|month|months|phase|step|stage|q[1-4]|tier|option|icp|persona|segment|wave|sprint)"
    r"\s*#?\d+(?:\s*[-–to]+\s*\d+)?|\b30\s*[-/]\s*60\s*[-/]\s*90\b"
    r"|\b\d+(?:\s*[-–]\s*\d+)?\s*[-–]?\s*(?:day|days|week|weeks|month|months|quarter|quarters|year|years"
    r"|phase|phases|step|steps|sprint|sprints|wave|waves)\b")
_ASSUMPTION = re.compile(r"(?i)\[assumption\]|\(assumption\)|\bassumption:|\[hypothesis\]|\[estimate\]")
_TABLE_SEP = re.compile(r"^\s*\|?[\s:\-|]+\|?\s*$")


def find_uncited_claims(markdown: str, max_items: int = 40) -> list:
    """Heuristic: a line with figures (numbers, $, %) and no evidence ID and no [Assumption] tag is an uncited claim."""
    flagged, in_refs, in_code = [], False, False
    for n, raw in enumerate((markdown or "").splitlines(), 1):
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        if line.startswith("#"):
            in_refs = bool(re.match(r"#+\s*(references|validation|appendix)", line, re.I))
            continue
        if in_refs or line.startswith(">") or _TABLE_SEP.match(line):
            continue
        body = re.sub(r"^([-*+]|\d+[.)])\s+", "", line)
        body = _TIMELINE.sub(" ", body)
        body = re.sub(r"https?://\S+", " ", body)
        if not _NUMBERISH.search(body):
            continue
        if len(re.findall(r"[A-Za-z]{3,}", body)) < 3:
            continue
        if CITE_RE.search(line) or _ASSUMPTION.search(line):
            continue
        flagged.append({"line": n, "text": line[:200]})
        if len(flagged) >= max_items:
            break
    return flagged


def validate_citations(markdown: str) -> dict:
    ids = list(dict.fromkeys(CITE_RE.findall(markdown or "")))
    rows = {}
    with db() as conn:
        for i in ids:
            r = conn.execute("SELECT * FROM evidence WHERE id=?", (i,)).fetchone()
            if r:
                rows[i] = dict(r)
    unknown = [i for i in ids if i not in rows]
    tiers = {"primary": 0, "top_tier": 0, "secondary": 0, "low": 0}
    for r in rows.values():
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    known = len(rows)
    good = tiers["primary"] + tiers["top_tier"]
    broken = [i for i, r in rows.items() if r["link_state"] in ("broken", "unreachable")]
    unchecked = [i for i, r in rows.items() if r["link_state"] == "unchecked"]
    restricted = [i for i, r in rows.items() if r["link_state"] == "restricted"]
    fixture_ids = [i for i, r in rows.items() if r["provider"] == "fixture"]
    uncited = find_uncited_claims(markdown)
    return {
        "cited_ids": ids, "unique_citations": len(ids), "unknown_ids": unknown,
        "tier_counts": tiers, "pct_top_tier_or_primary": round(good / known, 3) if known else 0.0,
        "broken_links": broken, "unchecked_links": unchecked, "restricted_links": restricted,
        "fixture_ids": fixture_ids, "uncited_claims": uncited, "uncited_claim_count": len(uncited),
        "ok": bool(ids) and not unknown and not broken and not fixture_ids,
    }


def extract_facts(markdown: str) -> dict:
    """Facts used for the reproducibility KPI: (evidence id, figure) pairs and the set of cited sources."""
    pairs, sources = set(), set()
    for line in (markdown or "").splitlines():
        ids = CITE_RE.findall(line)
        if not ids:
            continue
        sources.update(ids)
        text = CITE_RE.sub(" ", _TIMELINE.sub(" ", line))
        for num in re.findall(r"[$€£]?\d[\d,]*(?:\.\d+)?%?", text):
            num = num.replace(",", "")
            if len(num.strip("$€£%.")) >= 2:
                for i in ids:
                    pairs.add(f"{i}|{num}")
    return {"pairs": pairs, "sources": sources}


def dice(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return round(2 * len(a & b) / (len(a) + len(b)), 3) if (a or b) else 0.0


def reproducibility(md_a: str, md_b: str) -> dict:
    fa, fb = extract_facts(md_a), extract_facts(md_b)
    figures = dice(fa["pairs"], fb["pairs"]) if (fa["pairs"] or fb["pairs"]) else None
    sources = dice(fa["sources"], fb["sources"])
    return {"figure_consistency": figures, "source_consistency": sources,
            "score": figures if figures is not None else sources,
            "facts_a": len(fa["pairs"]), "facts_b": len(fb["pairs"])}


# --------------------------------------------------------------------------------------
# Document finalisation (Docs Writer): references table, HTML, PDF
# --------------------------------------------------------------------------------------

_CSS = """
body{font-family:Arial,Helvetica,sans-serif;font-size:11pt;line-height:1.45;max-width:900px;margin:24px auto;color:#1f2937}
h1{font-size:22pt;color:#111827}h2{font-size:16pt;border-bottom:1px solid #d1d5db;padding-bottom:3px;margin-top:26px}
h3{font-size:13pt;margin-top:18px}table{border-collapse:collapse;width:100%;margin:10px 0;font-size:9.5pt}
th,td{border:1px solid #9ca3af;padding:4px 6px;vertical-align:top;text-align:left}th{background:#f3f4f6}
code{background:#f3f4f6;padding:1px 3px;border-radius:3px}.warn{background:#fef3c7;border:1px solid #f59e0b;padding:8px;margin:10px 0}
a{color:#1d4ed8;text-decoration:none}
"""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "document").lower()).strip("-")[:60] or "document"


def references_markdown(ids: Iterable[str]) -> str:
    found = get_evidence(list(ids))["found"]
    lines = ["## References", "", "| ID | Source | Tier | Retrieved (UTC) | Link status |", "|---|---|---|---|---|"]
    for e in found:
        title = (e["title"] or e["domain"] or e["url"]).replace("|", "/")[:90]
        lines.append(f"| {e['id']} | [{title}]({e['url']}) | {e['tier']} | {e['retrieved_at']} | {e['link_state']} |")
    return "\n".join(lines)


def _linkify(markdown: str) -> str:
    ids = set(CITE_RE.findall(markdown))
    if not ids:
        return markdown
    urls = {e["id"]: e["url"] for e in get_evidence(list(ids))["found"]}

    def repl(m):
        i = m.group(0)
        return f'<a href="{urls[i]}">{i}</a>' if i in urls else i

    # do not touch the references table (already linked) - only body text
    head, sep, tail = markdown.partition("\n## References")
    return CITE_RE.sub(repl, head) + sep + tail


def render_html(title: str, markdown: str, banner: str = "") -> str:
    import markdown as md

    linked = _linkify(markdown)
    body = md.markdown(linked, extensions=["tables", "fenced_code", "sane_lists"])
    # _linkify already emits raw <a> tags for citation IDs; nothing further to escape there.
    body = body.replace("<table>", '<table border="1" cellspacing="0" cellpadding="4">')
    warn = f'<div class="warn">{_html.escape(banner)}</div>' if banner else ""
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{_html.escape(title)}</title>'
            f"<style>{_CSS}</style></head><body>{warn}{body}</body></html>")


def html_to_pdf(html_path: Path, pdf_path: Path) -> Optional[str]:
    exe = shutil.which("wkhtmltopdf")
    if exe:
        try:
            subprocess.run([exe, "--quiet", "--enable-local-file-access", str(html_path), str(pdf_path)],
                           check=False, timeout=120, capture_output=True)
            if pdf_path.exists() and pdf_path.stat().st_size > 1000:
                return str(pdf_path)
        except (subprocess.SubprocessError, OSError):
            pass
    try:
        from weasyprint import HTML  # type: ignore

        HTML(filename=str(html_path)).write_pdf(str(pdf_path))
        return str(pdf_path)
    except Exception:  # noqa: BLE001
        return None


def finalize_document(title: str, markdown: str, out_dir: str = "", formats: Optional[list] = None,
                      run_id: str = "") -> dict:
    """Docs Writer: validate citations, append references, write md/html/pdf. Returns paths + validation report."""
    formats = formats or ["md", "html", "pdf"]
    out = Path(out_dir or (Path(os.environ.get("GTM_OUTPUT_DIR", "./outputs")) / (run_id or "adhoc")))
    out.mkdir(parents=True, exist_ok=True)
    base_validation = validate_citations(markdown)
    banner = ""
    if base_validation["fixture_ids"]:
        banner = "OFFLINE FIXTURE DATA - this document was produced from bundled test fixtures, not real research."
    final_md = markdown.rstrip() + "\n\n" + references_markdown(base_validation["cited_ids"]) + "\n"
    if banner:
        final_md = f"> **{banner}**\n\n" + final_md
    slug = slugify(title)
    files: dict = {}
    if "md" in formats:
        p = out / f"{slug}.md"
        p.write_text(final_md, encoding="utf-8")
        files["md"] = str(p)
    html_doc = render_html(title, final_md.replace(f"> **{banner}**\n\n", "") if banner else final_md, banner)
    html_path = out / f"{slug}.html"
    if "html" in formats or "pdf" in formats:
        html_path.write_text(html_doc, encoding="utf-8")
        files["html"] = str(html_path)
    if "pdf" in formats:
        pdf = html_to_pdf(html_path, out / f"{slug}.pdf")
        files["pdf"] = pdf
    validation = validate_citations(final_md)
    (out / "validation.json").write_text(json.dumps(validation, indent=2))
    return {"ok": True, "title": title, "files": files, "validation": validation, "out_dir": str(out),
            "chars": len(final_md), "finalized_at": now_iso()}


# --------------------------------------------------------------------------------------
# Cost / KPI helpers
# --------------------------------------------------------------------------------------

# USD per 1M tokens (input, output). Estimates - verify against the provider's pricing page before relying on them.
PRICES_PER_MTOK = {
    "gpt-4.1-mini": (0.40, 1.60), "gpt-4o-mini": (0.15, 0.60), "gpt-4.1": (2.00, 8.00), "gpt-4o": (2.50, 10.00),
    "gpt-5-mini": (0.25, 2.00), "gpt-5-nano": (0.05, 0.40), "gpt-5.4-mini": (0.75, 4.50),
}
DEFAULT_PRICE = (1.00, 4.00)  # conservative fallback for unknown models


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    name = (model or "").split("/")[-1]
    price = PRICES_PER_MTOK.get(name)
    if price is None:
        price = next((v for k, v in PRICES_PER_MTOK.items() if name.startswith(k)), DEFAULT_PRICE)
    return round((prompt_tokens * price[0] + completion_tokens * price[1]) / 1_000_000, 6)


def coverage_kpi(findings: list) -> dict:
    """Coverage = share of research questions answered with at least one valid, registered evidence ID."""
    total = len(findings)
    answered = 0
    for f in findings:
        ids = [i for i in (f.get("evidence_ids") or []) if CITE_RE.fullmatch(str(i))]
        valid = get_evidence(ids)["found"] if ids else []
        text = (f.get("answer") or "").strip()
        insufficient = str(f.get("status", "")).lower() in ("insufficient_evidence", "unanswered")
        if text and valid and not insufficient:
            answered += 1
    return {"answered": answered, "total": total, "coverage": round(answered / total, 3) if total else 0.0}


KPI_TARGETS = {
    "coverage": (">=", 0.90), "top_tier_or_primary": (">=", 0.80), "broken_links": ("==", 0),
    "latency_s": ("<", 900), "strategy_rubric": (">=", 4.0), "reproducibility": (">=", 0.80),
}


def compute_kpis(findings: list, validation: dict, latency_s: float, cost_usd: float, budget_usd: float,
                 rubric: Optional[float] = None, repro: Optional[float] = None) -> list:
    cov = coverage_kpi(findings)
    rows = [
        ("Coverage (questions answered with linked sources)", cov["coverage"], ">= 0.90", cov["coverage"] >= 0.90),
        ("Source quality (top-tier or primary citations)", validation.get("pct_top_tier_or_primary", 0.0), ">= 0.80",
         validation.get("pct_top_tier_or_primary", 0.0) >= 0.80),
        ("Broken links (count)", len(validation.get("broken_links", [])), "== 0", len(validation.get("broken_links", [])) == 0),
        ("Latency brief -> document (s)", round(latency_s, 1), "< 900", latency_s < 900),
        ("Uncited claim lines flagged", validation.get("uncited_claim_count", 0), "report only", None),
        ("Cost per run (USD)", round(cost_usd, 4), f"<= {budget_usd}", cost_usd <= budget_usd),
    ]
    rows.append(("Strategy rubric (1-5, LLM pre-check)", rubric, ">= 4.0", (rubric >= 4.0) if rubric is not None else None))
    rows.append(("Reproducibility (fact consistency)", repro, ">= 0.80", (repro >= 0.80) if repro is not None else None))
    return [{"kpi": k, "value": v, "target": t, "status": ("PASS" if ok else "FAIL") if ok is not None else "n/a"}
            for k, v, t, ok in rows]


# --------------------------------------------------------------------------------------
# Tool-call log (observability)
# --------------------------------------------------------------------------------------

def log_tool_call(tool: str, args: dict, latency_ms: int, ok: bool, note: str = "", run_id: str = "") -> None:
    try:
        with db() as conn:
            conn.execute("INSERT INTO tool_calls(ts,tool,run_id,args,latency_ms,ok,note) VALUES (?,?,?,?,?,?,?)",
                         (now_iso(), tool, run_id or "", json.dumps(args, default=str)[:500], latency_ms, int(ok), note[:300]))
            conn.commit()
        logs = data_dir().parent / "logs" if not offline() else data_dir() / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "mcp_calls.jsonl").open("a") as fh:
            fh.write(json.dumps({"ts": now_iso(), "tool": tool, "run_id": run_id, "latency_ms": latency_ms, "ok": ok,
                                 "note": note[:200]}) + "\n")
    except Exception:  # noqa: BLE001 - logging must never break a tool call
        log.exception("could not log tool call")


def tool_call_stats(run_id: str = "") -> dict:
    with db() as conn:
        q = "SELECT tool, COUNT(*) n, SUM(1-ok) failures, AVG(latency_ms) avg_ms FROM tool_calls"
        args: tuple = ()
        if run_id:
            q += " WHERE run_id=?"
            args = (run_id,)
        q += " GROUP BY tool ORDER BY tool"
        return {r["tool"]: {"calls": r["n"], "failures": r["failures"] or 0, "avg_ms": round(r["avg_ms"] or 0)}
                for r in conn.execute(q, args)}
