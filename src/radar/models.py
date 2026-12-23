"""Plain data passed between the modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Tier = Literal["recommend", "watch", "skip"]


@dataclass
class RepoCandidate:
    """One repository as the Search API described it."""

    full_name: str
    html_url: str
    description: str | None
    language: str | None
    topics: list[str]
    stargazers_count: int
    forks_count: int
    open_issues_count: int
    license_spdx: str | None
    created_at: datetime
    pushed_at: datetime
    homepage: str | None
    has_wiki: bool
    is_fork: bool
    is_archived: bool
    source_queries: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.full_name.lower()


@dataclass(frozen=True)
class ReadmeInfo:
    exists: bool
    size: int = 0


@dataclass(frozen=True)
class StarSnapshot:
    """Stars as an earlier day's run saw them."""

    stars: int
    days_ago: int


@dataclass
class ScoredRepo:
    repo: RepoCandidate
    score: int
    breakdown: dict[str, float]
    reasons: list[str]
    tier: Tier
    stars_per_day: float
    docs_partial: bool
    is_new: bool = False
    re_report_reason: str | None = None


@dataclass
class SkippedQuery:
    query: str
    reason: str


@dataclass
class Coverage:
    queries_planned: int = 0
    queries_executed: int = 0
    queries_skipped: list[SkippedQuery] = field(default_factory=list)
    query_totals: dict[str, int] = field(default_factory=dict)
    queries_incomplete: list[str] = field(default_factory=list)
    search_requests_used: int = 0
    core_requests_used: int = 0
    cache_hits: int = 0
    cache_revalidated: int = 0
    stale_used: int = 0
    rate_limit_remaining: dict[str, int | None] = field(
        default_factory=lambda: {"search": None, "core": None}
    )
    candidates_found: int = 0
    candidates_after_dedupe: int = 0
    suppressed_by_cooldown: int = 0
    readme_unchecked: int = 0
    authenticated: bool = False
    offline: bool = False


@dataclass
class RunReport:
    date: str
    generated_at: datetime
    partial: bool
    partial_reason: str | None
    coverage: Coverage
    recommended: list[ScoredRepo]
    watch: list[ScoredRepo]
    skipped_count: int
    weights_used: dict[str, float]
