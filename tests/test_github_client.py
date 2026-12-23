import ast
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

import radar
from radar.github_client import AuthFailed, BudgetExhausted, NotCached, RateLimitStop, RequestFailed

from .conftest import NOW, api_repo, search_answer


def ok(request, count):
    return search_answer(api_repo())


def test_requests_are_spaced_out(make_client):
    client, fake, time = make_client(ok, min_request_interval_seconds=1.5)
    for n in range(3):
        client.search(f"/search/repositories?q={n}")
    assert len(fake.requests) == 3 and time.sleeps == [1.5, 1.5]


def test_headers(make_client):
    client, fake, _ = make_client(ok)
    client.search("/search/repositories?q=x")
    headers = fake.requests[0].headers
    assert headers["user-agent"] == f"github-project-radar/{radar.__version__}"
    assert headers["authorization"] == "Bearer token-for-tests"


def test_budget_stops_before_sending(make_client):
    client, fake, _ = make_client(ok, max_search_requests_per_run=2)
    client.search("/a")
    client.search("/b")
    with pytest.raises(BudgetExhausted):
        client.search("/c")
    assert len(fake.requests) == 2 and client.usage.used == {"search": 2, "core": 0}


def test_without_a_token_the_budget_shrinks(make_client):
    client, _, _ = make_client(ok, token=None)
    assert client.usage.limits == {"search": 5, "core": 20}
    client, _, _ = make_client(ok, token=None, max_search_requests_per_run=3)
    assert client.usage.limits["search"] == 3


def test_stops_while_a_little_search_quota_is_left(make_client):
    client, fake, _ = make_client(lambda r, n: search_answer(headers={"x-ratelimit-remaining": str(4 - n)}))
    client.search("/a")
    client.search("/b")
    with pytest.raises(BudgetExhausted, match="只剩 2"):
        client.search("/c")
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(429),
        httpx.Response(403, headers={"x-ratelimit-remaining": "0"}),
        httpx.Response(403, headers={"retry-after": "60"}),
        httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"}),
        httpx.Response(403, json={"message": "API rate limit exceeded for 1.2.3.4"}),
    ],
)
def test_a_rate_limit_ends_every_request(make_client, answer):
    client, fake, time = make_client(lambda r, n: answer)
    with pytest.raises(RateLimitStop):
        client.search("/a")
    with pytest.raises(RateLimitStop):
        client.search("/b")
    with pytest.raises(RateLimitStop):
        client.readme("acme/widget")
    assert len(fake.requests) == 1 and time.sleeps == []


def test_rate_limit_tells_when_it_resets(make_client):
    client, _, _ = make_client(lambda r, n: httpx.Response(429, headers={"x-ratelimit-reset": "1798000000"}))
    with pytest.raises(RateLimitStop) as e:
        client.search("/a")
    assert e.value.at == NOW and e.value.reset.timestamp() == 1798000000


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(422),
        httpx.Response(403, json={"message": "Forbidden"}),
        httpx.Response(502),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"items": None}),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
    ],
)
def test_other_failures_are_not_retried_and_let_others_go_on(make_client, answer):
    client, fake, _ = make_client(lambda r, n: answer if n == 1 else search_answer())
    with pytest.raises(RequestFailed):
        client.search("/a")
    client.search("/b")
    assert len(fake.requests) == 2


def test_errors_are_not_cached(make_client):
    client, fake, _ = make_client(lambda r, n: httpx.Response(502) if n == 1 else search_answer())
    with pytest.raises(RequestFailed):
        client.search("/a")
    assert client.search("/a")["items"] == [] and len(fake.requests) == 2


def test_refused_token(make_client):
    client, _, _ = make_client(lambda r, n: httpx.Response(401))
    with pytest.raises(AuthFailed):
        client.search("/a")


def test_fresh_answers_come_from_the_cache(make_client):
    make_client(ok)[0].search("/a")
    client, fake, _ = make_client(ok, now=NOW + timedelta(hours=19))
    assert client.search("/a")["items"][0]["full_name"] == "acme/widget"
    assert fake.requests == [] and client.usage.cache_hits == 1


def test_expired_answers_are_replaced(make_client):
    make_client(ok)[0].search("/a")
    later = NOW + timedelta(hours=21)
    client, fake, _ = make_client(lambda r, n: search_answer(api_repo("new/one")), now=later)
    assert client.search("/a")["items"][0]["full_name"] == "new/one"
    client, fake, _ = make_client(ok, now=later)
    assert client.search("/a")["items"][0]["full_name"] == "new/one" and fake.requests == []


def test_readme_reads_only_headers_and_is_revalidated(make_client):
    headers = {"content-length": "4321", "etag": '"v1"'}
    client, fake, _ = make_client(lambda r, n: httpx.Response(200, headers=headers))
    assert client.readme("acme/widget").size == 4321
    assert fake.requests[0].method == "HEAD"
    client, fake, _ = make_client(lambda r, n: httpx.Response(304), now=NOW + timedelta(hours=21))
    assert client.readme("acme/widget").size == 4321
    assert fake.requests[0].headers["if-none-match"] == '"v1"'
    assert client.usage.revalidated == 1 and client.usage.used["core"] == 1
    client, fake, _ = make_client(ok, now=NOW + timedelta(hours=40))
    assert client.readme("acme/widget").exists and fake.requests == [], "304 makes it fresh again"


def test_no_readme(make_client):
    client, _, _ = make_client(lambda r, n: httpx.Response(404))
    assert not client.readme("acme/widget").exists


def test_offline_sends_nothing_and_uses_old_answers(make_client):
    make_client(ok)[0].search("/a")
    client, fake, _ = make_client(ok, now=NOW + timedelta(days=2), offline=True)
    assert client.search("/a")["items"]
    with pytest.raises(NotCached):
        client.search("/b")
    assert fake.requests == [] and client.usage.stale_used == 1


def test_old_entries_are_dropped(make_client, cache):
    make_client(ok)[0].search("/a")
    cache.drop_older_than(NOW + timedelta(days=4), timedelta(days=3))
    assert cache.get("https://api.github.com/a") is None


def test_one_module_uses_the_network_and_nothing_runs_in_parallel():
    for path in Path(radar.__file__).parent.glob("*.py"):
        names = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        assert not names & {"asyncio", "threading", "concurrent", "multiprocessing", "requests", "socket"}
        assert "httpx" not in names or path.name == "github_client.py"
