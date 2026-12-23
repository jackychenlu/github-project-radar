"""One run: search, score, leave out what was reported lately, build the report."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from .config import Config
from .github_client import (
    AuthFailed,
    BudgetExhausted,
    GitHubClient,
    RateLimitStop,
    RequestFailed,
)
from .models import Coverage, RepoCandidate, RunReport, ScoredRepo, SkippedQuery
from .queries import Query, build_queries
from .scorer import score_repo
from .seen import SeenStore, cooldown


class NothingScanned(Exception):
    """Not one search worked, so there is nothing to report."""


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def parse_repo(item: dict[str, Any], query: str) -> RepoCandidate:
    created = _when(item["created_at"])
    return RepoCandidate(
        full_name=item["full_name"],
        html_url=item["html_url"],
        description=item.get("description"),
        language=item.get("language"),
        topics=list(item.get("topics") or []),
        stargazers_count=int(item["stargazers_count"]),
        forks_count=int(item.get("forks_count") or 0),
        open_issues_count=int(item.get("open_issues_count") or 0),
        license_spdx=(item.get("license") or {}).get("spdx_id"),
        created_at=created,
        pushed_at=_when(item["pushed_at"]) if item.get("pushed_at") else created,
        homepage=item.get("homepage") or None,
        has_wiki=bool(item.get("has_wiki")),
        is_fork=bool(item.get("fork")),
        is_archived=bool(item.get("archived")),
        source_queries=[query],
    )


def _stop_reason(stop: RateLimitStop) -> str:
    reset = f"{stop.reset:%Y-%m-%d %H:%M:%S} UTC" if stop.reset else "unknown"
    return f"stopped due to rate limit at {stop.at:%Y-%m-%d %H:%M:%S} UTC, reset at {reset}"


def _search_all(
    queries: list[Query], client: GitHubClient, config: Config, coverage: Coverage
) -> tuple[dict[str, RepoCandidate], RateLimitStop | None]:
    repos: dict[str, RepoCandidate] = {}
    stop: RateLimitStop | None = None
    for query in queries:
        if stop:
            coverage.queries_skipped.append(SkippedQuery(query.q, "碰到限流，已停止"))
            continue
        try:
            data = client.search(query.path)
            found = [parse_repo(item, query.q) for item in data["items"]]
        except RateLimitStop as e:
            stop = e
            coverage.queries_skipped.append(SkippedQuery(query.q, "碰到限流，已停止"))
            continue
        except (BudgetExhausted, RequestFailed) as e:
            coverage.queries_skipped.append(SkippedQuery(query.q, str(e)))
            continue
        except (KeyError, TypeError, ValueError):
            coverage.queries_skipped.append(SkippedQuery(query.q, "回應格式不對"))
            continue
        coverage.queries_executed += 1
        coverage.query_totals[query.q] = int(data.get("total_count") or 0)
        if data.get("incomplete_results"):
            coverage.queries_incomplete.append(query.q)
        coverage.candidates_found += len(found)
        for repo in found:
            if (repo.is_fork and config.scan.exclude_forks) or (
                repo.is_archived and config.scan.exclude_archived
            ):
                continue
            if repo.key in repos:
                repos[repo.key].source_queries.append(query.q)
            else:
                repos[repo.key] = repo
    coverage.candidates_after_dedupe = len(repos)
    return repos, stop


def _by_score(item: ScoredRepo) -> tuple[int, int, str]:
    return -item.score, -item.repo.stargazers_count, item.repo.key


def run_scan(
    config: Config, client: GitHubClient, seen: SeenStore, now: datetime, offline: bool = False
) -> tuple[RunReport, list[ScoredRepo]]:
    """The report and every repository scored, for SeenStore.record."""
    today: date = now.date()
    queries = build_queries(config, today)
    coverage = Coverage(queries_planned=len(queries), authenticated=client.authenticated, offline=offline)
    repos, stop = _search_all(queries, client, config, coverage)
    if not coverage.queries_executed and not stop and not offline:
        why = "；".join(sorted({s.reason for s in coverage.queries_skipped}))
        raise NothingScanned(f"沒有一條查詢成功：{why}")

    past = {key: seen.history(key, today) for key in repos}
    scored: list[ScoredRepo] = []
    listed: list[ScoredRepo] = []
    first = [score_repo(repo, config, today, past[key].snapshot) for key, repo in repos.items()]
    checking = True
    for item in sorted(first, key=_by_score):
        history = past[item.repo.key]
        suppressed, _ = cooldown(item, history, config.dedupe, today)
        if item.tier != "skip" and not suppressed:
            readme = None
            if checking:
                try:
                    readme = client.readme(item.repo.full_name)
                except RateLimitStop as e:
                    stop, checking = e, False
                except BudgetExhausted:
                    checking = False
                except (RequestFailed, AuthFailed):
                    pass
            if readme is None:
                coverage.readme_unchecked += 1
            else:
                item = score_repo(item.repo, config, today, history.snapshot, readme)
        item.is_new = history.is_new
        scored.append(item)
        if item.tier == "skip":
            continue
        suppressed, item.re_report_reason = cooldown(item, history, config.dedupe, today)
        if suppressed:
            coverage.suppressed_by_cooldown += 1
        else:
            listed.append(item)

    listed.sort(key=_by_score)
    top = [i for i in listed if i.tier == "recommend"]
    recommended, overflow = top[: config.report.max_recommended], top[config.report.max_recommended :]
    for item in overflow:
        item.tier = "watch"
        item.reasons.append(f"分數達到推薦，但推薦清單已滿 {config.report.max_recommended} 個")
    watch = [i for i in listed if i.tier == "watch"]
    for item in watch[config.report.max_watch :]:
        item.tier = "skip"
    watch = watch[: config.report.max_watch]

    usage = client.usage
    coverage.search_requests_used = usage.used["search"]
    coverage.core_requests_used = usage.used["core"]
    coverage.cache_hits = usage.cache_hits
    coverage.cache_revalidated = usage.revalidated
    coverage.stale_used = usage.stale_used
    coverage.rate_limit_remaining = dict(usage.remaining)
    report = RunReport(
        date=today.isoformat(),
        generated_at=now,
        partial=stop is not None,
        partial_reason=_stop_reason(stop) if stop else None,
        coverage=coverage,
        recommended=recommended,
        watch=watch,
        skipped_count=len(scored) - len(recommended) - len(watch) - coverage.suppressed_by_cooldown,
        weights_used=vars(config.scoring).copy(),
    )
    return report, scored
