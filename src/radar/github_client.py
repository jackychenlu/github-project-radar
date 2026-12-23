"""The only module that talks to the network.

One request at a time, spaced out, inside a budget. The first sign of a rate
limit ends every further request of the run: nothing is ever sent again.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from . import __version__
from .cache import Cache
from .config import Budget
from .models import ReadmeInfo

API = "https://api.github.com"
TIMEOUT = 15.0
SEARCH_RESERVE = 2  # stop searching when this few are left
UNAUTHENTICATED = {"search": 5, "core": 20}


class RateLimitStop(Exception):
    """GitHub said to slow down: the run ends with what it has."""

    def __init__(self, at: datetime, reset: datetime | None) -> None:
        super().__init__("rate limited")
        self.at = at
        self.reset = reset


class BudgetExhausted(Exception):
    """This kind of request is used up for the run."""


class RequestFailed(Exception):
    """One request did not work; others may."""


class NotCached(RequestFailed):
    """Offline and never fetched."""


class AuthFailed(Exception):
    """GitHub refused the token: no request can work."""


@dataclass
class Usage:
    limits: dict[str, int]
    used: dict[str, int] = field(default_factory=lambda: {"search": 0, "core": 0})
    remaining: dict[str, int | None] = field(default_factory=lambda: {"search": None, "core": None})
    cache_hits: int = 0
    revalidated: int = 0
    stale_used: int = 0


class GitHubClient:
    def __init__(
        self,
        budget: Budget,
        cache: Cache,
        token: str | None = None,
        offline: bool = False,
        transport: httpx.BaseTransport | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        limits = {"search": budget.max_search_requests_per_run, "core": budget.max_core_requests_per_run}
        if not token:
            limits = {kind: min(limit, UNAUTHENTICATED[kind]) for kind, limit in limits.items()}
        self.usage = Usage(limits)
        self.authenticated = bool(token)
        self._interval = budget.min_request_interval_seconds
        self._ttl = timedelta(hours=budget.cache_ttl_hours)
        self._cache = cache
        self._offline = offline
        self._now, self._clock, self._sleep = now, clock, sleep
        self._last_sent: float | None = None
        self._stopped: RateLimitStop | None = None
        headers = {
            "User-Agent": f"github-project-radar/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
            # sizes are read from Content-Length, which a compressed answer does not have
            "Accept-Encoding": "identity",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(headers=headers, timeout=TIMEOUT, transport=transport)

    def close(self) -> None:
        self._http.close()

    def search(self, path: str) -> dict[str, Any]:
        body = self._cached("search", "GET", path, "application/vnd.github+json", lambda r: r.text)
        try:
            data = json.loads(body)
        except ValueError:
            raise RequestFailed("回應不是 JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise RequestFailed("回應格式不對")
        return data

    def readme(self, full_name: str) -> ReadmeInfo:
        """Whether there is a README and how big, from the headers alone."""

        def size(response: httpx.Response) -> str:
            return json.dumps({"size": int(response.headers.get("content-length") or 0)})

        try:
            path = f"/repos/{full_name}/readme"
            body = self._cached("core", "HEAD", path, "application/vnd.github.raw+json", size)
        except _NotFound:
            return ReadmeInfo(exists=False)
        return ReadmeInfo(exists=True, size=json.loads(body)["size"])

    def _cached(
        self, kind: str, method: str, path: str, accept: str, keep: Callable[[httpx.Response], str]
    ) -> str:
        url = API + path
        entry = self._cache.get(url)
        fresh = entry is not None and self._now() - entry.fetched_at < self._ttl
        if entry and (fresh or self._offline):
            self.usage.cache_hits += 1
            self.usage.stale_used += not fresh
            return entry.body
        if self._offline:
            raise NotCached("離線模式，快取裡沒有")
        headers = {"Accept": accept}
        if entry and entry.etag:
            headers["If-None-Match"] = entry.etag
        response = self._send(kind, method, url, headers)
        if response.status_code == 304 and entry:
            self.usage.revalidated += 1
            self._cache.touch(url, self._now())
            return entry.body
        if response.status_code == 404:
            raise _NotFound("HTTP 404")
        if response.status_code == 401:
            raise AuthFailed("GitHub 不接受這個 GITHUB_TOKEN，請確認沒有過期或打錯")
        if response.status_code != 200:
            raise RequestFailed(f"HTTP {response.status_code}")
        body = keep(response)
        self._cache.put(url, body, response.headers.get("etag"), self._now())
        return body

    def _send(self, kind: str, method: str, url: str, headers: dict[str, str]) -> httpx.Response:
        if self._stopped:
            raise self._stopped
        usage = self.usage
        if usage.used[kind] >= usage.limits[kind]:
            raise BudgetExhausted(f"{kind} 請求預算用完（{usage.limits[kind]}）")
        left = usage.remaining[kind]
        if kind == "search" and left is not None and left <= SEARCH_RESERVE:
            raise BudgetExhausted(f"GitHub 搜尋配額只剩 {left}，先停下來")
        if self._last_sent is not None:
            wait = self._last_sent + self._interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        usage.used[kind] += 1
        try:
            response = self._http.request(method, url, headers=headers)
        except httpx.TimeoutException:
            raise RequestFailed("逾時") from None
        except httpx.HTTPError as e:
            raise RequestFailed(f"連線失敗（{type(e).__name__}）") from None
        finally:
            self._last_sent = self._clock()
        remaining = response.headers.get("x-ratelimit-remaining", "")
        if remaining.isdigit():
            usage.remaining[kind] = int(remaining)
        if _is_rate_limit(response):
            self._stopped = RateLimitStop(self._now(), _reset_time(response))
            raise self._stopped
        return response


class _NotFound(RequestFailed):
    pass


def _is_rate_limit(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    headers = response.headers
    # a HEAD answer has no message to read, but a secondary limit sends Retry-After
    return (
        headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in headers
        or "rate limit" in response.text.lower()
    )


def _reset_time(response: httpx.Response) -> datetime | None:
    reset = response.headers.get("x-ratelimit-reset", "")
    return datetime.fromtimestamp(int(reset), UTC) if reset.isdigit() else None
