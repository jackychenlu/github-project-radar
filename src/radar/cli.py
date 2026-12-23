"""Command line: radar init / run / seen."""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__
from .cache import Cache
from .config import Config, ConfigError, load_config, template
from .github_client import UNAUTHENTICATED, AuthFailed, GitHubClient
from .queries import build_queries
from .report import to_json, to_markdown
from .scan import NothingScanned, run_scan
from .seen import SeenStore

OK, ERROR, RATE_LIMITED = 0, 1, 2
CACHE_KEEP = timedelta(days=3)


class Fail(Exception):
    """Something the user has to fix; shown without a traceback."""


def _now() -> datetime:
    return datetime.now(UTC)


def _writable(folder: Path) -> Path:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as e:
        raise Fail(f"不能寫入 {folder}：{e.strerror or e}") from None
    return folder


def _write(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


def _open_seen(folder: Path) -> SeenStore:
    path = folder / "seen.db"
    try:
        return SeenStore(path)
    except sqlite3.DatabaseError as e:
        raise Fail(f"{path} 打不開（{e}）。請先備份，再刪掉它讓程式重建；重建後冷卻紀錄會重新計算") from None


def _open_cache(folder: Path) -> Cache:
    path = folder / "cache.db"
    try:
        return Cache(path)
    except sqlite3.DatabaseError as e:
        raise Fail(f"{path} 打不開（{e}）。它只是快取，刪掉就會重建") from None


def _settings(args: argparse.Namespace) -> Config:
    config, warnings = load_config(Path(args.config))
    for warning in warnings:
        print(f"警告：{warning}", file=sys.stderr)
    return config


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.config)
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(template())
    except FileExistsError:
        raise Fail(f"{path} 已經存在，沒有覆寫") from None
    except OSError as e:
        raise Fail(f"不能寫入 {path}：{e.strerror or e}") from None
    print(f"已建立 {path}，改成你的技術棧後執行 radar run")
    return OK


def _dry_run(config: Config, token: str | None) -> int:
    queries = build_queries(config, _now().date())
    limits = [config.budget.max_search_requests_per_run, config.budget.max_core_requests_per_run]
    if not token:
        limits = [min(limits[0], UNAUTHENTICATED["search"]), min(limits[1], UNAUTHENTICATED["core"])]
    print(f"會依序執行 {min(len(queries), limits[0])}/{len(queries)} 條查詢：")
    for number, query in enumerate(queries, 1):
        note = "" if number <= limits[0] else "  （超出預算，不會執行）"
        print(f"{number:3}. {query.q} sort={query.sort}{note}")
    print(f"預估請求：search 最多 {min(len(queries), limits[0])}，core 最多 {limits[1]}（入圍者的 README）")
    print("快取裡還新鮮的不會發請求。這次沒有發出任何請求，也沒有寫入檔案。")
    return OK


def cmd_run(args: argparse.Namespace) -> int:
    config = _settings(args)
    token = os.environ.get("GITHUB_TOKEN", "").strip() or None
    if args.dry_run:
        return _dry_run(config, token)
    if not token and not args.offline:
        print("警告：沒有 GITHUB_TOKEN，以未認證模式執行，能掃的範圍很小", file=sys.stderr)
    state, reports = _writable(Path(config.paths.state_dir)), _writable(Path(config.paths.reports_dir))
    seen, cache = _open_seen(state), _open_cache(state)
    client = GitHubClient(config.budget, cache, token, offline=args.offline)
    now = _now()
    try:
        report, scored = run_scan(config, client, seen, now, offline=args.offline)
        _write(reports / f"{report.date}.json", to_json(report))
        _write(reports / f"{report.date}.md", to_markdown(report))
        listed = {item.repo.key for item in (*report.recommended, *report.watch)}
        seen.record(scored, listed, now.date())
        if not args.offline:
            cache.drop_older_than(now, max(CACHE_KEEP, timedelta(hours=config.budget.cache_ttl_hours)))
    except (NothingScanned, AuthFailed) as e:
        raise Fail(str(e)) from None
    except sqlite3.DatabaseError as e:
        raise Fail(f"{state} 裡的資料庫出錯（{e}）。請先備份，再刪掉壞掉的檔案重建") from None
    except OSError as e:
        raise Fail(f"寫入失敗：{e}") from None
    finally:
        client.close()
        cache.close()
        seen.close()
    print(f"推薦 {len(report.recommended)}、觀察 {len(report.watch)}：{reports / report.date}.md")
    if report.partial:
        print(f"⚠️ Partial report: {report.partial_reason}", file=sys.stderr)
        return RATE_LIMITED
    return OK


def _existing_seen(config: Config) -> SeenStore:
    folder = Path(config.paths.state_dir)
    if not (folder / "seen.db").exists():
        raise Fail(f"{folder / 'seen.db'} 還不存在，先執行一次 radar run")
    return _open_seen(folder)


def cmd_seen_list(args: argparse.Namespace) -> int:
    store = _existing_seen(_settings(args))
    try:
        rows = store.rows()
    finally:
        store.close()
    print(f"{'repo':50} {'first seen':10} {'last seen':10} {'reported':10} {'score':>5} {'stars':>7}")
    for r in rows:
        reported = r.last_reported or "-"
        print(f"{r.repo_key:50} {r.first_seen} {r.last_seen} {reported:10} {r.last_score:5} {r.last_stars:7}")
    return OK


def cmd_seen_prune(args: argparse.Namespace) -> int:
    store = _existing_seen(_settings(args))
    try:
        print(f"刪除 {store.prune(_now().date(), args.older_than)} 筆")
    finally:
        store.close()
    return OK


def _days(text: str) -> int:
    match = re.fullmatch(r"(\d{1,5})d", text)
    if not match:
        raise argparse.ArgumentTypeError("寫成天數加 d，例如 180d")
    return int(match[1])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="radar", description="每日 GitHub 專案雷達")
    parser.add_argument("--version", action="version", version=__version__)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--config", default="radar.yaml", help="設定檔（預設 radar.yaml）")
    commands = parser.add_subparsers(required=True, metavar="指令")

    init = commands.add_parser("init", parents=[shared], help="產生設定檔範本")
    init.set_defaults(func=cmd_init)

    run = commands.add_parser("run", parents=[shared], help="掃描並產生今天的報告")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只列出會做的查詢，不發請求、不寫檔")
    mode.add_argument("--offline", action="store_true", help="只用快取重做報告，不發請求")
    run.set_defaults(func=cmd_run)

    seen = commands.add_parser("seen", help="看過的 repo").add_subparsers(required=True, metavar="動作")
    seen.add_parser("list", parents=[shared], help="列出").set_defaults(func=cmd_seen_list)
    prune = seen.add_parser("prune", parents=[shared], help="刪除很久沒出現的紀錄")
    prune.add_argument("--older-than", type=_days, required=True, metavar="180d")
    prune.set_defaults(func=cmd_seen_prune)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (Fail, ConfigError) as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return ERROR


if __name__ == "__main__":
    sys.exit(main())
