"""Turn a run into text. Pure functions: data in, string out."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import UTC, date, datetime
from typing import Any

from .models import Coverage, RunReport, ScoredRepo

SCHEMA_VERSION = 1
GITHUB_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+")
LABELS = {
    "tech_stack": "技術棧",
    "activity": "活躍",
    "star_velocity": "增速",
    "license": "授權",
    "docs": "文件",
}


def _text(value: str) -> str:
    """Text from GitHub on one line, without letting it act as Markdown or HTML."""
    out = " ".join(value.split())
    for char in "\\`*_[]<>|#":
        out = out.replace(char, "\\" + char)
    return out.replace("@", "@\u200b")


def _num(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def _facts(item: ScoredRepo) -> str:
    repo = item.repo
    return " · ".join(
        [
            _text(repo.language or "語言不明"),
            f"{repo.stargazers_count:,} stars（{_num(item.stars_per_day)}/天）",
            _text(repo.license_spdx or "沒有授權"),
            f"最近 push {repo.pushed_at:%Y-%m-%d}",
        ]
    )


def _breakdown(item: ScoredRepo, weights: dict[str, float]) -> str:
    parts = [f"{label} {_num(item.breakdown[k])}/{_num(weights[k])}" for k, label in LABELS.items()]
    parts.append(f"風險 −{_num(abs(item.breakdown['risk']))}")
    if item.docs_partial:
        parts.append("docs: not checked（沒查 README）")
    return " · ".join(parts)


def _title(number: int, item: ScoredRepo) -> str:
    badge = " 🆕" if item.is_new else ""
    name = _text(item.repo.full_name)
    if GITHUB_URL.fullmatch(item.repo.html_url):
        name = f"[{name}]({item.repo.html_url})"
    return f"### {number}. {name} — {item.score} 分{badge}"


def _recommended(number: int, item: ScoredRepo, weights: dict[str, float]) -> list[str]:
    lines = [_title(number, item), ""]
    if item.repo.description:
        lines += [_text(item.repo.description), ""]
    lines.append(f"- {_facts(item)}")
    if item.re_report_reason:
        lines.append(f"- 再次報告：{item.re_report_reason}")
    lines.append("- 理由：")
    lines += [f"  - {_text(reason)}" for reason in item.reasons]
    lines += [f"- 評分明細：{_breakdown(item, weights)}", ""]
    return lines


def _watch(number: int, item: ScoredRepo, weights: dict[str, float]) -> list[str]:
    again = f" · 再次報告：{item.re_report_reason}" if item.re_report_reason else ""
    return [_title(number, item), "", f"- {_facts(item)}{again}", f"- {_breakdown(item, weights)}", ""]


def _coverage(c: Coverage, report: RunReport) -> list[str]:
    left = {k: "未知" if v is None else str(v) for k, v in c.rate_limit_remaining.items()}
    lines = [f"- 查詢：執行 {c.queries_executed}/{c.queries_planned}，未掃 {len(c.queries_skipped)} 條"]
    lines += [f"  - `{s.query}`：{s.reason}" for s in c.queries_skipped]
    if c.queries_incomplete:
        lines.append(f"- GitHub 只回了部分結果的查詢：{len(c.queries_incomplete)} 條")
        lines += [f"  - `{q}`" for q in c.queries_incomplete]
    if c.query_totals:
        lines.append("- 每條查詢只看前 50 筆，符合條件的總數：")
        lines += [f"  - `{q}`：{total:,}" for q, total in c.query_totals.items()]
    lines += [
        f"- API 用量：search {c.search_requests_used}、core {c.core_requests_used}、"
        f"快取命中 {c.cache_hits}、304 驗證 {c.cache_revalidated}；"
        f"剩餘配額 search {left['search']} / core {left['core']}",
        f"- 候選：掃到 {c.candidates_found}、去重後 {c.candidates_after_dedupe}、"
        f"冷卻抑制 {c.suppressed_by_cooldown}、不推薦 {report.skipped_count}",
    ]
    if c.readme_unchecked:
        lines.append(f"- 沒查到 README 的入圍者：{c.readme_unchecked} 個，文件分數可能偏低")
    lines.append("- 使用權重：" + " / ".join(f"{k} {_num(v)}" for k, v in report.weights_used.items()))
    if not c.authenticated and not c.offline:
        lines.append("- 未認證模式，配額極低（core 60/hr、search 10/min），設定 GITHUB_TOKEN 可以掃得更完整")
    if c.offline:
        lines.append(f"- 離線模式：只用快取，其中 {c.stale_used} 筆已過期（stale）")
    return lines


def to_markdown(report: RunReport) -> str:
    lines = [f"⚠️ Partial report: {report.partial_reason}", ""] if report.partial else []
    lines += [f"# GitHub 專案雷達 — {report.date}", ""]
    for heading, items, render in (
        ("推薦", report.recommended, _recommended),
        ("觀察", report.watch, _watch),
    ):
        lines += [f"## {heading}（{len(items)}）", ""]
        if not items:
            lines += ["這次沒有。", ""]
        for number, item in enumerate(items, 1):
            lines += render(number, item, report.weights_used)
    lines += ["## 本次覆蓋範圍", "", *_coverage(report.coverage, report)]
    return "\n".join(lines) + "\n"


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(type(value))


def to_json(report: RunReport) -> str:
    data = {"schema_version": SCHEMA_VERSION, **dataclasses.asdict(report)}
    return json.dumps(data, ensure_ascii=False, indent=2, default=_plain) + "\n"
