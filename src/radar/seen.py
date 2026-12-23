"""Which repositories earlier runs saw and reported (SQLite).

`last_*` is what the newest run saw. `base_*` is what the row said before
today's first run, so running again the same day decides the same way.
`reported_*` is what the last report showed: the cooldown compares with that,
or a slow climb would never add up.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .config import Dedupe
from .models import ScoredRepo, StarSnapshot

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
  repo_key TEXT PRIMARY KEY,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  last_score INTEGER NOT NULL,
  last_stars INTEGER NOT NULL,
  last_reported TEXT,
  reported_score INTEGER,
  reported_stars INTEGER,
  times_reported INTEGER NOT NULL DEFAULT 0,
  base_seen TEXT,
  base_stars INTEGER,
  base_reported TEXT,
  base_reported_score INTEGER,
  base_reported_stars INTEGER,
  base_times_reported INTEGER NOT NULL DEFAULT 0
)
"""


@dataclass(frozen=True)
class History:
    """A repository as it stood before today."""

    is_new: bool = True
    snapshot: StarSnapshot | None = None
    reported: date | None = None
    reported_score: int = 0
    reported_stars: int = 0


@dataclass(frozen=True)
class SeenRow:
    repo_key: str
    first_seen: str
    last_seen: str
    last_reported: str | None
    last_score: int
    last_stars: int
    times_reported: int


class SeenStore:
    def __init__(self, path: Path | str) -> None:
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute(SCHEMA)
        self._db.commit()

    def history(self, key: str, today: date) -> History:
        row = self._db.execute("SELECT * FROM seen WHERE repo_key = ?", (key,)).fetchone()
        if row is None:
            return History()
        again = row["last_seen"] == today.isoformat()
        seen, stars = (
            (row["base_seen"], row["base_stars"]) if again else (row["last_seen"], row["last_stars"])
        )
        prefix = "base_" if again else ""
        reported = row["base_reported"] if again else row["last_reported"]
        return History(
            is_new=row["first_seen"] == today.isoformat(),
            snapshot=StarSnapshot(stars, (today - date.fromisoformat(seen)).days) if seen else None,
            reported=date.fromisoformat(reported) if reported else None,
            reported_score=row[f"{prefix}reported_score"] or 0,
            reported_stars=row[f"{prefix}reported_stars"] or 0,
        )

    def record(self, scored: list[ScoredRepo], reported: set[str], today: date) -> None:
        """Save one run in a single transaction; `reported` holds the keys the report listed."""
        day = today.isoformat()
        with self._db:
            for item in scored:
                key, stars = item.repo.key, item.repo.stargazers_count
                self._db.execute(
                    """
                    INSERT INTO seen (repo_key, first_seen, last_seen, last_score, last_stars)
                    VALUES (:key, :day, :day, :score, :stars)
                    ON CONFLICT (repo_key) DO UPDATE SET
                      base_seen = iif(last_seen = :day, base_seen, last_seen),
                      base_stars = iif(last_seen = :day, base_stars, last_stars),
                      base_reported = iif(last_seen = :day, base_reported, last_reported),
                      base_reported_score = iif(last_seen = :day, base_reported_score, reported_score),
                      base_reported_stars = iif(last_seen = :day, base_reported_stars, reported_stars),
                      base_times_reported = iif(last_seen = :day, base_times_reported, times_reported),
                      last_seen = :day, last_score = :score, last_stars = :stars
                    """,
                    {"key": key, "day": day, "score": item.score, "stars": stars},
                )
                if key in reported:
                    change = """last_reported = :day, reported_score = :score, reported_stars = :stars,
                                times_reported = base_times_reported + 1"""
                else:
                    change = """last_reported = base_reported, reported_score = base_reported_score,
                                reported_stars = base_reported_stars, times_reported = base_times_reported"""
                self._db.execute(
                    f"UPDATE seen SET {change} WHERE repo_key = :key",
                    {"key": key, "day": day, "score": item.score, "stars": stars},
                )

    def rows(self) -> list[SeenRow]:
        names = ", ".join(SeenRow.__dataclass_fields__)
        order = "ORDER BY last_seen DESC, last_score DESC, repo_key"
        return [SeenRow(*r) for r in self._db.execute(f"SELECT {names} FROM seen {order}")]

    def prune(self, today: date, days: int) -> int:
        cutoff = (today - timedelta(days=days)).isoformat()
        with self._db:
            return self._db.execute("DELETE FROM seen WHERE last_seen < ?", (cutoff,)).rowcount

    def close(self) -> None:
        self._db.close()


def cooldown(item: ScoredRepo, history: History, rules: Dedupe, today: date) -> tuple[bool, str | None]:
    """(suppressed, why it is reported again although the cooldown is not over)."""
    if history.reported is None or (today - history.reported).days >= rules.cooldown_days:
        return False, None
    gained = item.score - history.reported_score
    if gained >= rules.re_report_score_delta:
        return False, f"分數從 {history.reported_score} 升到 {item.score}（+{gained}）"
    stars, before = item.repo.stargazers_count, history.reported_stars
    if before > 0 and stars >= before * rules.re_report_star_growth_ratio:
        return False, f"star 從 {before} 成長到 {stars}（{stars / before:.1f} 倍）"
    return True, None
