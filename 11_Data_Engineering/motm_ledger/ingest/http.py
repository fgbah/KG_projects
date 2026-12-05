"""Polite HTTP client: robots.txt, per-host rate limits, bounded retries.

Rules this module enforces for every adapter that uses it:

* Web pages (``respect_robots=True``) are only fetched if the host's robots.txt
  allows our user agent. If robots.txt cannot be read because of a server
  error or network failure we treat the site as off-limits (RFC 9309), not open.
* Requests to the same host are spaced by a minimum interval (and by any
  Crawl-delay the site declares).
* 429/5xx/network errors are retried with exponential backoff plus jitter and
  honour Retry-After (capped). Other 4xx responses are not retried.
* 401/403 mean "no access". They raise ``AccessDenied`` immediately; there is
  no fallback path that tries to get around them.
"""

from __future__ import annotations

import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass

log = logging.getLogger("motm.http")

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 300.0


class FetchError(Exception):
    """Base class for fetch failures."""


class HttpError(FetchError):
    def __init__(self, status: int, url: str, body: str = ""):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.body = body[:300]


class AccessDenied(HttpError):
    """401/403: credentials missing/invalid or access not permitted. Never retried."""


class RobotsDisallowed(FetchError):
    pass


class RetriesExhausted(FetchError):
    pass


@dataclass
class _RobotsEntry:
    parser: urllib.robotparser.RobotFileParser | None
    allow_all: bool
    deny_all: bool
    fetched_at: float


class Fetcher:
    def __init__(
        self,
        user_agent: str,
        timeout: float = 20.0,
        max_retries: int = 4,
        backoff: float = 2.0,
        default_interval: float = 1.0,
        sleep=time.sleep,
        clock=time.monotonic,
        robots_ttl: float = 86400.0,
    ):
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.default_interval = default_interval
        self._sleep = sleep
        self._clock = clock
        self._robots_ttl = robots_ttl
        self._last_request: dict[str, float] = {}
        self._intervals: dict[str, float] = {}
        self._robots: dict[str, _RobotsEntry] = {}
        self.request_count = 0

    # -- configuration ------------------------------------------------------

    def set_host_interval(self, host: str, seconds: float) -> None:
        self._intervals[host] = max(0.0, seconds)

    # -- robots.txt ---------------------------------------------------------

    def _robots_for(self, scheme: str, host: str) -> _RobotsEntry:
        entry = self._robots.get(host)
        if entry and self._clock() - entry.fetched_at < self._robots_ttl:
            return entry
        url = f"{scheme}://{host}/robots.txt"
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        try:
            self._throttle(host)
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                text = resp.read(512_000).decode("utf-8", "replace")
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(text.splitlines())
            entry = _RobotsEntry(rp, False, False, self._clock())
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500:  # no robots.txt (or not for us): nothing is disallowed
                entry = _RobotsEntry(None, True, False, self._clock())
            else:
                log.warning("robots.txt for %s returned %s; treating site as disallowed", host, exc.code)
                entry = _RobotsEntry(None, False, True, self._clock())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warning("robots.txt for %s unreachable (%s); treating site as disallowed", host, exc)
            entry = _RobotsEntry(None, False, True, self._clock())
        self._robots[host] = entry
        if entry.parser is not None:
            delay = entry.parser.crawl_delay(self.user_agent) or entry.parser.crawl_delay("*")
            if delay:
                self._intervals[host] = max(self._intervals.get(host, 0.0), float(delay))
        return entry

    def robots_allows(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        entry = self._robots_for(parts.scheme, parts.netloc)
        if entry.deny_all:
            return False
        if entry.allow_all or entry.parser is None:
            return True
        return entry.parser.can_fetch(self.user_agent, url)

    # -- throttling ---------------------------------------------------------

    def _throttle(self, host: str) -> None:
        interval = self._intervals.get(host, self.default_interval)
        last = self._last_request.get(host)
        if last is not None:
            wait = interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_request[host] = self._clock()

    # -- requests -----------------------------------------------------------

    def get(self, url: str, headers: dict | None = None, params: dict | None = None,
            respect_robots: bool = True) -> str:
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise FetchError(f"unsupported URL scheme: {url}")
        host = parts.netloc
        if respect_robots and not self.robots_allows(url):
            raise RobotsDisallowed(f"robots.txt disallows {url} for {self.user_agent!r}")

        req_headers = {"User-Agent": self.user_agent, "Accept": "application/json, text/html;q=0.8"}
        req_headers.update(headers or {})
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle(host)
            self.request_count += 1
            try:
                req = urllib.request.Request(url, headers=req_headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read().decode(resp.headers.get_content_charset() or "utf-8", "replace")
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")
                except Exception:  # noqa: BLE001 - best effort only
                    pass
                if exc.code in (401, 403):
                    raise AccessDenied(exc.code, url, body) from exc
                if exc.code not in RETRY_STATUSES:
                    raise HttpError(exc.code, url, body) from exc
                last_exc = HttpError(exc.code, url, body)
                delay = self._retry_delay(attempt, exc.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                delay = self._retry_delay(attempt, None)
            if attempt < self.max_retries:
                log.info("retrying %s in %.1fs (attempt %d/%d): %s", url, delay, attempt + 1,
                         self.max_retries, last_exc)
                self._sleep(delay)
        raise RetriesExhausted(f"gave up on {url} after {self.max_retries + 1} attempts: {last_exc}")

    def get_json(self, url: str, **kwargs):
        text = self.get(url, **kwargs)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise FetchError(f"invalid JSON from {url}: {exc}") from exc

    def _retry_delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(self.backoff * (2 ** attempt), 120.0) * (0.75 + random.random() * 0.5)
