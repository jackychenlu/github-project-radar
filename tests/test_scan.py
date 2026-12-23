import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from radar.report import to_json, to_markdown
from radar.scan import NothingScanned, run_scan
from radar.seen import SeenStore

from .conftest import NOW, api_repo, search_answer


@pytest.fixture
def seen():
    s = SeenStore(":memory:")
    yield s
    s.close()


def github(*items):
    def answer(request, count):
        if request.method == "HEAD":
            return httpx.Response(200, headers={"content-length": "5000"})
        return search_answer(*items)

    return answer


def listed(report):
    return [i.repo.full_name for i in (*report.recommended, *report.watch)]


def finish(seen, report, scored, now):
    seen.record(scored, {name.lower() for name in listed(report)}, now.date())


def test_one_repo_found_by_every_search_is_listed_once(config, make_client, seen):
    client, fake, _ = make_client(github(api_repo("Acme/Widget")))
    report, _ = run_scan(config, client, seen, NOW)
    (item,) = report.recommended
    assert item.is_new and not item.docs_partial and len(item.repo.source_queries) == 3
    c = report.coverage
    assert (c.queries_executed, c.candidates_found, c.candidates_after_dedupe) == (3, 3, 1)
    assert (c.search_requests_used, c.core_requests_used) == (3, 1) and len(fake.requests) == 4


def test_forks_and_archived_are_left_out_even_if_github_sends_them(config, make_client, seen):
    client, _, _ = make_client(github(api_repo("a/fork", fork=True), api_repo("a/old", archived=True)))
    assert run_scan(config, client, seen, NOW)[1] == []


def test_cooldown_over_two_days(config, make_client, seen):
    client, _, _ = make_client(github(api_repo()))
    finish(seen, *run_scan(config, client, seen, NOW), NOW)
    tomorrow = NOW + timedelta(days=1)
    client, fake, _ = make_client(github(api_repo(stargazers_count=560)), now=tomorrow)
    report, scored = run_scan(config, client, seen, tomorrow)
    assert listed(report) == [] and report.coverage.suppressed_by_cooldown == 1 and report.skipped_count == 0
    assert all(r.method == "GET" for r in fake.requests), "no README request for a suppressed one"
    finish(seen, report, scored, tomorrow)

    later = NOW + timedelta(days=2)
    client, _, _ = make_client(github(api_repo(stargazers_count=1000)), now=later)
    (item,) = run_scan(config, client, seen, later)[0].recommended
    assert item.re_report_reason == "star 從 500 成長到 1000（2.0 倍）" and not item.is_new


def test_running_again_the_same_day_gives_the_same_list_without_searching(config, make_client, seen):
    client, _, _ = make_client(github(api_repo(), api_repo("b/two", stargazers_count=90)))
    first, scored = run_scan(config, client, seen, NOW)
    finish(seen, first, scored, NOW)
    client, fake, _ = make_client(github())
    again, _ = run_scan(config, client, seen, NOW)
    assert fake.requests == [] and again.coverage.cache_hits == 5
    assert (again.recommended, again.watch) == (first.recommended, first.watch)
    client, fake, _ = make_client(github(), offline=True)
    offline, _ = run_scan(config, client, seen, NOW, offline=True)
    assert (offline.recommended, offline.watch) == (first.recommended, first.watch)


def test_searches_over_budget_are_listed(config, make_client, seen):
    client, _, _ = make_client(github(api_repo()), max_search_requests_per_run=2)
    coverage = run_scan(config, client, seen, NOW)[0].coverage
    assert (coverage.queries_executed, coverage.queries_planned) == (2, 3)
    (skipped,) = coverage.queries_skipped
    assert skipped.query.startswith("pushed:") and "預算" in skipped.reason


def test_rate_limit_during_searches_gives_a_partial_report(config, make_client, seen):
    limited = httpx.Response(429, headers={"x-ratelimit-reset": "1798000000"})
    client, fake, _ = make_client(lambda r, n: search_answer(api_repo()) if n == 1 else limited)
    report, _ = run_scan(config, client, seen, NOW)
    assert report.partial and listed(report) == ["acme/widget"] and report.recommended[0].docs_partial
    assert len(fake.requests) == 2 and len(report.coverage.queries_skipped) == 2
    reset = datetime.fromtimestamp(1798000000, UTC)
    first_line = to_markdown(report).splitlines()[0]
    assert first_line == (
        "⚠️ Partial report: stopped due to rate limit at 2026-12-23 04:00:00 UTC, "
        f"reset at {reset:%Y-%m-%d %H:%M:%S} UTC"
    )


def test_rate_limit_during_readmes_keeps_the_searches(config, make_client, seen):
    def answer(request, count):
        return (
            httpx.Response(429) if request.method == "HEAD" else search_answer(api_repo(), api_repo("b/two"))
        )

    client, fake, _ = make_client(answer)
    report, _ = run_scan(config, client, seen, NOW)
    assert report.partial and len(listed(report)) == 2 and report.coverage.readme_unchecked == 2
    assert len(fake.requests) == 4


def test_core_budget_checks_the_best_first(config, make_client, seen):
    client, _, _ = make_client(
        github(api_repo("low/one", stargazers_count=100), api_repo("top/one")), max_core_requests_per_run=1
    )
    report, _ = run_scan(config, client, seen, NOW)
    checked = {i.repo.full_name: not i.docs_partial for i in (*report.recommended, *report.watch)}
    assert checked == {"top/one": True, "low/one": False} and not report.partial


def test_one_failed_search_does_not_stop_the_rest(config, make_client, seen):
    client, _, _ = make_client(lambda r, n: httpx.Response(422) if n == 1 else github(api_repo())(r, n))
    report, _ = run_scan(config, client, seen, NOW)
    assert report.coverage.queries_skipped[0].reason == "HTTP 422" and listed(report)


def test_a_malformed_answer_counts_as_not_scanned(config, make_client, seen):
    client, _, _ = make_client(
        lambda r, n: search_answer({"full_name": "x/y"}) if n == 1 else search_answer()
    )
    assert run_scan(config, client, seen, NOW)[0].coverage.queries_executed == 2


def test_nothing_worked(config, make_client, seen):
    client, _, _ = make_client(lambda r, n: httpx.ConnectError("down"))
    with pytest.raises(NothingScanned):
        run_scan(config, client, seen, NOW)


def test_long_lists_are_cut(config, make_client, seen):
    config.report.max_recommended, config.report.max_watch = 1, 1
    items = [api_repo(f"a/r{n}", stargazers_count=900 - n) for n in range(3)]
    client, _, _ = make_client(github(*items))
    report, _ = run_scan(config, client, seen, NOW)
    assert listed(report) == ["a/r0", "a/r1"] and report.skipped_count == 1
    assert report.watch[0].tier == "watch" and "推薦清單已滿" in report.watch[0].reasons[-1]


def test_partial_results_from_github_are_shown(config, make_client, seen):
    client, _, _ = make_client(lambda r, n: search_answer(incomplete_results=n == 1))
    report, _ = run_scan(config, client, seen, NOW)
    assert len(report.coverage.queries_incomplete) == 1 and "只回了部分結果" in to_markdown(report)


def test_json_has_the_promised_fields(config, make_client, seen):
    client, _, _ = make_client(github(api_repo()))
    data = json.loads(to_json(run_scan(config, client, seen, NOW)[0]))
    assert set(data) == {
        "schema_version", "date", "generated_at", "partial", "partial_reason", "coverage",
        "recommended", "watch", "skipped_count", "weights_used",
    }  # fmt: skip
    assert data["schema_version"] == 1 and data["generated_at"] == "2026-12-23T04:00:00Z"
    assert set(data["coverage"]) >= {
        "queries_planned", "queries_executed", "queries_skipped", "search_requests_used",
        "core_requests_used", "cache_hits", "cache_revalidated", "rate_limit_remaining", "candidates_found",
        "candidates_after_dedupe", "suppressed_by_cooldown", "authenticated",
    }  # fmt: skip
    (item,) = data["recommended"]
    assert set(item) == {
        "repo", "score", "breakdown", "reasons", "tier", "stars_per_day", "docs_partial", "is_new",
        "re_report_reason",
    }  # fmt: skip
