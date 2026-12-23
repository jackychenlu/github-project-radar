"""Turn the settings into the list of searches, most important first."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import urlencode

from .config import Config

PER_PAGE = 50


@dataclass(frozen=True)
class Query:
    kind: str  # "new" or "active"
    q: str
    sort: str

    @property
    def path(self) -> str:
        """Path and parameters in a fixed order: also the cache key."""
        params = {"q": self.q, "sort": self.sort, "order": "desc", "per_page": PER_PAGE}
        return "/search/repositories?" + urlencode(params)

    @property
    def identity(self) -> tuple[str, tuple[str, ...]]:
        return self.sort, tuple(sorted(self.q.lower().split()))


def _qualifier(name: str, value: str) -> str:
    value = " ".join(value.replace('"', "").split())
    return f'{name}:"{value}"' if " " in value else f"{name}:{value}"


def build_queries(config: Config, today: date) -> list[Query]:
    """New projects by language, then by topic, then active projects by language.

    GitHub's OR does not work on qualifiers, so every topic is its own search.
    """
    scan = config.scan
    common = [f"stars:>={scan.min_stars}"]
    if scan.exclude_forks:
        common.append("fork:false")
    if scan.exclude_archived:
        common.append("archived:false")
    created = f"created:>={today - timedelta(days=scan.created_within_days)}"
    pushed = f"pushed:>={today - timedelta(days=scan.pushed_within_days)}"
    # with no language set, one search over all of them
    languages = [[_qualifier("language", x)] for x in config.tech_stack.languages] or [[]]
    topics = [[_qualifier("topic", x.lower())] for x in config.tech_stack.topics]

    planned = [Query("new", " ".join([created, *common, *extra]), "stars") for extra in languages + topics]
    planned += [Query("active", " ".join([pushed, *common, *extra]), "updated") for extra in languages]

    unique: dict[tuple[str, tuple[str, ...]], Query] = {}
    for query in planned:
        unique.setdefault(query.identity, query)
    return list(unique.values())
