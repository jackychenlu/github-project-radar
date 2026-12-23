from dataclasses import replace
from pathlib import Path

import pytest

from radar.models import Coverage, ReadmeInfo, RunReport, SkippedQuery
from radar.report import to_markdown
from radar.scorer import score_repo

from .conftest import NOW, TODAY, candidate

GOLDEN = Path(__file__).parent / "golden"


def sample(config, partial: bool) -> RunReport:
    top = candidate(
        full_name="acme/agent-kit",
        html_url="https://github.com/acme/agent-kit",
        description="An agent toolkit\nwith <b>tags</b>, *stars* and @someone",
        language="Python",
        topics=["llm", "mcp", "cli"],
        stargazers_count=500,
        open_issues_count=4,
        license_spdx="MIT",
        homepage="https://example.com",
    )
    first = score_repo(top, config, TODAY, readme=ReadmeInfo(True, 8192))
    first.is_new = True
    second = score_repo(candidate(full_name="acme/quiet", stargazers_count=1200), config, TODAY)
    second.re_report_reason = "star 從 500 成長到 1200（2.4 倍）"
    coverage = Coverage(
        queries_planned=3,
        queries_executed=2,
        queries_skipped=[SkippedQuery("pushed:>=2026-12-16 language:Python", "search 請求預算用完（2）")],
        query_totals={"created:>=2026-12-09 language:Python": 1234, "created:>=2026-12-09 topic:llm": 56},
        search_requests_used=2,
        core_requests_used=1,
        rate_limit_remaining={"search": 28, "core": 4999},
        candidates_found=100,
        candidates_after_dedupe=90,
        suppressed_by_cooldown=8,
        readme_unchecked=1,
        authenticated=not partial,
    )
    return RunReport(
        date="2026-12-23",
        generated_at=NOW,
        partial=partial,
        partial_reason="stopped due to rate limit at 2026-12-23 04:00:00 UTC, reset at unknown"
        if partial
        else None,
        coverage=coverage,
        recommended=[] if partial else [first],
        watch=[second],
        skipped_count=80,
        weights_used=vars(config.scoring).copy(),
    )


def test_full_report(config):
    assert to_markdown(sample(config, False)) == (GOLDEN / "full.md").read_text(encoding="utf-8")


def test_partial_report(config):
    assert to_markdown(sample(config, True)) == (GOLDEN / "partial.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://evil.example/acme/agent-kit",
        "https://github.com.evil.example/acme/agent-kit",
        "https://github.com@evil.example/acme/agent-kit",
        "http://github.com/acme/agent-kit",
        "https://github.com/acme/agent-kit) [more](https://evil.example",
        "https://github.com/acme/agent-kit\n",
        "",
    ],
)
def test_only_github_addresses_become_links(config, url):
    report = sample(config, False)
    report.recommended[0].repo = replace(report.recommended[0].repo, html_url=url)
    text = to_markdown(report)
    assert "### 1. acme/agent-kit — " in text
    assert "evil.example" not in text and "javascript:" not in text
