"""Successful responses kept between runs (SQLite)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS http_cache (
  url TEXT PRIMARY KEY,
  etag TEXT,
  body TEXT NOT NULL,
  fetched_at TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Entry:
    body: str
    etag: str | None
    fetched_at: datetime


class Cache:
    def __init__(self, path: Path | str) -> None:
        self._db = sqlite3.connect(path)
        self._db.execute(SCHEMA)
        self._db.commit()

    def get(self, url: str) -> Entry | None:
        row = self._db.execute(
            "SELECT body, etag, fetched_at FROM http_cache WHERE url = ?", (url,)
        ).fetchone()
        return Entry(row[0], row[1], datetime.fromisoformat(row[2])) if row else None

    def put(self, url: str, body: str, etag: str | None, now: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO http_cache (url, etag, body, fetched_at) VALUES (?, ?, ?, ?)",
                (url, etag, body, now.isoformat()),
            )

    def touch(self, url: str, now: datetime) -> None:
        with self._db:
            self._db.execute("UPDATE http_cache SET fetched_at = ? WHERE url = ?", (now.isoformat(), url))

    def drop_older_than(self, now: datetime, age: timedelta) -> None:
        """Searches carry the day's date, so yesterday's entries are never asked for again."""
        with self._db:
            self._db.execute("DELETE FROM http_cache WHERE fetched_at < ?", ((now - age).isoformat(),))

    def close(self) -> None:
        self._db.close()
