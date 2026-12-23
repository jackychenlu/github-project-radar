from datetime import UTC, date, datetime

import httpx
import pytest

from radar.cache import Cache
from radar.config import Budget, parse_config
from radar.github_client import GitHubClient
from radar.models import RepoCandidate

NOW = datetime(2026, 12, 23, 4, 0, tzinfo=UTC)
TODAY = NOW.date()


def candidate(**changes) -> RepoCandidate:
    values = {
        "full_name": "Acme/Widget",
        "html_url": "https://github.com/Acme/Widget",
        "description": None,
        "language": None,
        "topics": ["other"],
        "stargazers_count": 0,
        "forks_count": 0,
        "open_issues_count": 0,
        "license_spdx": None,
        "created_at": datetime(2026, 12, 13, tzinfo=UTC),
        "pushed_at": datetime(2026, 12, 23, tzinfo=UTC),
        "homepage": None,
        "has_wiki": False,
        "is_fork": False,
        "is_archived": False,
    }
    return RepoCandidate(**{**values, **changes})


def api_repo(name="acme/widget", **changes) -> dict:
    """The fields of a Search API item the radar reads."""
    values = {
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": "An agent toolkit for developers",
        "language": "Python",
        "topics": ["llm", "developer-tools", "mcp"],
        "stargazers_count": 500,
        "forks_count": 3,
        "open_issues_count": 5,
        "license": {"spdx_id": "MIT"},
        "created_at": "2026-12-13T00:00:00Z",
        "pushed_at": "2026-12-22T00:00:00Z",
        "homepage": "https://example.com",
        "has_wiki": True,
        "fork": False,
        "archived": False,
    }
    return {**values, **changes}


def search_answer(*items, status=200, headers=None, **extra) -> httpx.Response:
    body = {"total_count": len(items), "incomplete_results": False, "items": list(items), **extra}
    return httpx.Response(status, json=body, headers=headers)


class FakeGitHub:
    """Answers requests from a function and remembers them."""

    def __init__(self, answer) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        result = self.answer(request, len(self.requests))
        if isinstance(result, Exception):
            raise result
        return result


class FakeTime:
    def __init__(self) -> None:
        self.seconds = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.seconds += seconds


@pytest.fixture
def config():
    raw = {
        "tech_stack": {"languages": ["Python"], "topics": ["llm"], "keywords": ["mcp", "agent"]},
    }
    return parse_config(raw)[0]


@pytest.fixture
def cache():
    store = Cache(":memory:")
    yield store
    store.close()


@pytest.fixture
def make_client(cache):
    clients = []

    def make(answer, now=NOW, token="token-for-tests", offline=False, **budget):
        fake, time = FakeGitHub(answer), FakeTime()
        client = GitHubClient(
            Budget(**budget),
            cache,
            token,
            offline=offline,
            transport=httpx.MockTransport(fake),
            now=lambda: now,
            clock=time.clock,
            sleep=time.sleep,
        )
        clients.append(client)
        return client, fake, time

    yield make
    for client in clients:
        client.close()


def day(text: str) -> date:
    return date.fromisoformat(text)
