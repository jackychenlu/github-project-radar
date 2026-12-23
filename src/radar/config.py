"""Load and validate radar.yaml."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

# above this share of the highest possible score, a recommendation is close to out of reach
NEAR_PERFECT = 0.9


class ConfigError(Exception):
    """The settings cannot be used; the message names every bad field."""


def _opt(default: Any, lo: float | None = None, hi: float | None = None) -> Any:
    meta = {"lo": lo, "hi": hi}
    if isinstance(default, list):
        return field(default_factory=lambda: list(default), metadata=meta)
    return field(default=default, metadata=meta)


@dataclass
class TechStack:
    languages: list[str] = _opt([])
    topics: list[str] = _opt([])
    keywords: list[str] = _opt([])


@dataclass
class Scan:
    created_within_days: int = _opt(14, 1, 90)
    pushed_within_days: int = _opt(7, 1, 90)
    min_stars: int = _opt(20, 0)
    exclude_forks: bool = _opt(True)
    exclude_archived: bool = _opt(True)


@dataclass
class Budget:
    max_search_requests_per_run: int = _opt(20, 0)
    max_core_requests_per_run: int = _opt(100, 0)
    min_request_interval_seconds: float = _opt(1.0, 0.5)
    cache_ttl_hours: float = _opt(20.0, 0)


@dataclass
class Dedupe:
    cooldown_days: int = _opt(30, 0)
    re_report_score_delta: int = _opt(15, 1)
    re_report_star_growth_ratio: float = _opt(2.0, 1.01)


@dataclass
class Scoring:
    tech_stack: float = _opt(30.0, 0)
    activity: float = _opt(20.0, 0)
    star_velocity: float = _opt(20.0, 0)
    license: float = _opt(10.0, 0)
    docs: float = _opt(10.0, 0)


@dataclass
class Report:
    recommend_threshold: int = _opt(70, 0, 100)
    watch_threshold: int = _opt(55, 0, 100)
    max_recommended: int = _opt(10, 0)
    max_watch: int = _opt(20, 0)


@dataclass
class Paths:
    state_dir: str = _opt("state")
    reports_dir: str = _opt("reports")


@dataclass
class Config:
    tech_stack: TechStack = field(default_factory=TechStack)
    scan: Scan = field(default_factory=Scan)
    budget: Budget = field(default_factory=Budget)
    dedupe: Dedupe = field(default_factory=Dedupe)
    scoring: Scoring = field(default_factory=Scoring)
    report: Report = field(default_factory=Report)
    paths: Paths = field(default_factory=Paths)


_EXPECTED = {
    "int": "整數",
    "float": "數字",
    "bool": "true 或 false",
    "str": "非空文字",
    "list[str]": "文字清單",
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def _convert(kind: str, value: Any) -> tuple[bool, Any]:
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool), value
    if kind == "float":
        return (True, float(value)) if _is_number(value) else (False, value)
    if kind == "bool":
        return isinstance(value, bool), value
    if kind == "str":
        return isinstance(value, str) and bool(value.strip()), value
    ok = isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)
    return ok, [v.strip() for v in value] if ok else value


def _section(cls: type, name: str, raw: Any, errors: list[str], warnings: list[str]) -> Any:
    if raw is None:
        return cls()
    if not isinstance(raw, dict):
        errors.append(f"{name}: 應該是一組「欄位: 值」")
        return cls()
    fields = {f.name: f for f in dataclasses.fields(cls)}
    warnings.extend(f"{name}.{key}: 不認得的欄位，已忽略" for key in raw if key not in fields)
    values = {}
    for key, f in fields.items():
        if key not in raw:
            continue
        ok, value = _convert(str(f.type), raw[key])
        path = f"{name}.{key}"
        if not ok:
            errors.append(f"{path}: 應該是{_EXPECTED[str(f.type)]}，現在是 {raw[key]!r}")
            continue
        lo, hi = f.metadata["lo"], f.metadata["hi"]
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            allowed = f"{lo}–{hi}" if hi is not None else f"{lo} 以上"
            errors.append(f"{path}: 應該在 {allowed}，現在是 {value!r}")
            continue
        values[key] = value
    return cls(**values)


def _weight_warnings(config: Config) -> list[str]:
    """Weights are free to choose, but some totals make the thresholds meaningless."""
    total = sum(vars(config.scoring).values())
    threshold = config.report.recommend_threshold
    if total > 100:
        return [f"scoring: 各項權重加起來是 {total:g}，超過 100 的分數都算 100，前幾名會分不出高下"]
    if total < threshold:
        return [f"scoring: 各項權重加起來最高只有 {total:g} 分，到不了推薦門檻 {threshold}，不會有任何推薦"]
    if total * NEAR_PERFECT < threshold:
        return [f"scoring: 各項權重加起來最高只有 {total:g} 分，推薦門檻是 {threshold}，幾乎要滿分才會推薦"]
    return []


def parse_config(raw: Any) -> tuple[Config, list[str]]:
    """The settings and the warnings; raises ConfigError listing every problem."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("設定檔最外層應該是一組「欄位: 值」")
    errors: list[str] = []
    warnings: list[str] = []
    sections = {f.name: f.default_factory for f in dataclasses.fields(Config)}
    warnings.extend(f"{key}: 不認得的欄位，已忽略" for key in raw if key not in sections)
    config = Config(**{n: _section(cls, n, raw.get(n), errors, warnings) for n, cls in sections.items()})
    if config.report.watch_threshold > config.report.recommend_threshold:
        errors.append("report.watch_threshold: 不能比 report.recommend_threshold 高")
    warnings += _weight_warnings(config)
    if errors:
        raise ConfigError("設定檔有問題：\n" + "\n".join(f"  - {e}" for e in errors))
    return config, warnings


def load_config(path: Path) -> tuple[Config, list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"找不到設定檔 {path}，先執行 radar init 產生一份") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"讀不到設定檔 {path}：{e}") from None
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"設定檔 {path} 不是正確的 YAML：{e}") from None
    return parse_config(raw)


def template() -> str:
    """The commented settings file `radar init` writes."""
    return resources.files("radar").joinpath("radar.example.yaml").read_text(encoding="utf-8")
