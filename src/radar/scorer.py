"""Score one repository. Pure functions: no I/O, no clock."""

from __future__ import annotations

import math
from datetime import date

from .config import Config, Report
from .models import ReadmeInfo, RepoCandidate, ScoredRepo, StarSnapshot, Tier

PERMISSIVE = {"MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "ISC", "UNLICENSE"}
FULL_VELOCITY = 50  # stars a day that earn the whole weight
MAX_RISK = 40


def tech_stack_ratio(repo: RepoCandidate, config: Config) -> tuple[float, list[str]]:
    stack = config.tech_stack
    ratio, reasons = 0.0, []
    if repo.language and repo.language.lower() in {x.lower() for x in stack.languages}:
        ratio += 0.40
        reasons.append(f"語言 {repo.language} 命中")
    topics = sorted({x.lower() for x in stack.topics} & {x.lower() for x in repo.topics})
    if topics:
        ratio += 0.40 * min(len(topics), 3) / 3
        reasons.append(f"topics 命中：{', '.join(topics)}")
    text = f"{repo.full_name.split('/')[-1]} {repo.description or ''}".lower()
    words = sorted({x.lower() for x in stack.keywords if x.lower() in text})
    if words:
        ratio += 0.20 * min(len(words), 2) / 2
        reasons.append(f"關鍵字命中：{', '.join(words)}")
    return ratio, reasons


def activity_ratio(repo: RepoCandidate, today: date) -> tuple[float, list[str]]:
    if repo.is_archived:
        return 0.0, []
    days = max(0, (today - repo.pushed_at.date()).days)
    ratio = next((r for limit, r in ((2, 0.70), (7, 0.55), (30, 0.35), (90, 0.15)) if days <= limit), 0.0)
    reasons = ["今天有 push" if days == 0 else f"{days} 天前有 push"]
    if 1 <= repo.open_issues_count <= 200:
        ratio += 0.15
        reasons.append(f"有 {repo.open_issues_count} 個開著的 issue／PR，有人在用")
    if repo.has_wiki or repo.homepage:
        ratio += 0.15
    return min(1.0, ratio), reasons


def star_velocity(repo: RepoCandidate, today: date, snapshot: StarSnapshot | None) -> tuple[float, str]:
    """Stars a day and how that was worked out."""
    if snapshot and snapshot.days_ago >= 1:
        per_day = max(0, repo.stargazers_count - snapshot.stars) / snapshot.days_ago
        return per_day, f"近 {snapshot.days_ago} 天每天 +{per_day:.1f} star（和上次掃描比）"
    age = max(1, (today - repo.created_at.date()).days)
    per_day = repo.stargazers_count / age
    return per_day, f"建立以來平均每天 +{per_day:.1f} star"


def velocity_ratio(per_day: float) -> float:
    return min(1.0, math.log10(1 + per_day) / math.log10(1 + FULL_VELOCITY))


def license_ratio(spdx: str | None) -> tuple[float, str]:
    if not spdx:
        return 0.0, "沒有授權條款"
    name = spdx.upper()
    if name == "NOASSERTION":
        return 0.2, "授權條款無法辨識"
    if name in PERMISSIVE:
        return 1.0, f"{spdx} 授權"
    if name == "MPL-2.0" or name.startswith(("LGPL-", "EPL-")):
        return 0.6, f"{spdx} 授權"
    if name.startswith(("GPL-", "AGPL-")):
        return 0.4, f"{spdx} 授權（使用時要留意開源義務）"
    return 0.3, f"{spdx} 授權"


def docs_ratio(repo: RepoCandidate, readme: ReadmeInfo | None) -> tuple[float, list[str]]:
    """readme is None when it was not looked up: it then earns nothing."""
    ratio, reasons = 0.0, []
    if repo.description and len(repo.description.strip()) >= 20:
        ratio += 0.30
    if len(repo.topics) >= 3:
        ratio += 0.20
    if repo.homepage:
        ratio += 0.15
    if readme and readme.exists:
        ratio += 0.20
        if readme.size >= 2048:
            ratio += 0.15
            reasons.append(f"README 有 {readme.size / 1024:.0f} KB")
    elif readme:
        reasons.append("沒有 README")
    return ratio, reasons


def risk_deduction(repo: RepoCandidate, today: date) -> tuple[int, list[str]]:
    age = (today - repo.created_at.date()).days
    idle = (today - repo.pushed_at.date()).days
    stars = repo.stargazers_count
    rules = (
        (repo.is_archived, 30, "已封存"),
        (repo.is_fork, 10, "是 fork"),
        (not repo.license_spdx and stars >= 500, 5, "star 很多卻沒有授權條款"),
        (age <= 3 and stars >= 1000, 5, "建立 3 天內就超過 1000 star，待觀察"),
        (not repo.description and not repo.topics, 5, "沒有描述也沒有 topics"),
        (repo.open_issues_count > 1000 and idle > 90, 5, "issue 超過 1000 且 90 天沒有 push"),
    )
    hit = [(points, f"扣 {points} 分：{why}") for applies, points, why in rules if applies]
    return min(MAX_RISK, sum(p for p, _ in hit)), [r for _, r in hit]


def tier_of(score: int, report: Report) -> Tier:
    if score >= report.recommend_threshold:
        return "recommend"
    return "watch" if score >= report.watch_threshold else "skip"


def score_repo(
    repo: RepoCandidate,
    config: Config,
    today: date,
    snapshot: StarSnapshot | None = None,
    readme: ReadmeInfo | None = None,
) -> ScoredRepo:
    weights = config.scoring
    tech, tech_why = tech_stack_ratio(repo, config)
    active, active_why = activity_ratio(repo, today)
    per_day, velocity_why = star_velocity(repo, today, snapshot)
    lic, license_why = license_ratio(repo.license_spdx)
    docs, docs_why = docs_ratio(repo, readme)
    risk, risk_why = risk_deduction(repo, today)
    breakdown = {
        "tech_stack": round(tech * weights.tech_stack, 2),
        "activity": round(active * weights.activity, 2),
        "star_velocity": round(velocity_ratio(per_day) * weights.star_velocity, 2),
        "license": round(lic * weights.license, 2),
        "docs": round(docs * weights.docs, 2),
        "risk": float(-risk),
    }
    score = max(0, min(100, math.floor(sum(breakdown.values()) + 0.5)))
    return ScoredRepo(
        repo=repo,
        score=score,
        breakdown=breakdown,
        reasons=[*tech_why, *active_why, velocity_why, license_why, *docs_why, *risk_why],
        tier=tier_of(score, config.report),
        stars_per_day=round(per_day, 2),
        docs_partial=readme is None,
    )
