from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Iterator

from flask import current_app

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    metric TEXT NOT NULL,
    kwh REAL NOT NULL,
    PRIMARY KEY (day, source, metric)
);
CREATE TABLE IF NOT EXISTS sync_state (
    source TEXT PRIMARY KEY,
    last_attempt TEXT,
    last_success TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS meters (
    metric TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    reading REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (
    ip TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
    token_hash TEXT PRIMARY KEY,
    expires TEXT NOT NULL
);
"""

Row = tuple[str, str, float]  # (day, metric, kwh); non-energy metrics (temp_*) use the kwh column as plain value
NON_ENERGY = "temp_%"  # LIKE pattern for metrics that must not be summed as energy


def utcnow(seconds_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def upsert(self, source: str, rows: Iterable[Row]) -> int:
        params = [(day, source, metric, kwh) for day, metric, kwh in rows]
        with self._conn() as conn:
            conn.executemany(
                """
                INSERT INTO daily (day, source, metric, kwh) VALUES (?, ?, ?, ?)
                ON CONFLICT (day, source, metric) DO UPDATE SET kwh = excluded.kwh
                """,
                params,
            )
        return len(params)

    def add_readings(self, source: str, day: str, readings: dict[str, float]) -> dict[str, float]:
        """Meter readings (only ever rising) -> what each added to its metric on that day, returned per metric.

        A first reading only sets the start. A reading below the last one means the meter began again at zero.
        """
        added = {}
        with self._conn() as conn:
            last = {r["metric"]: r for r in conn.execute("SELECT * FROM meters")}
            for metric, reading in readings.items():
                before = last.get(metric)
                if before and day < before["day"]:
                    continue
                added[metric] = 0.0 if not before else reading - before["reading"] if reading >= before["reading"] else reading
                conn.execute(
                    """
                    INSERT INTO meters (metric, day, reading) VALUES (?, ?, ?)
                    ON CONFLICT (metric) DO UPDATE SET day = excluded.day, reading = excluded.reading
                    """,
                    (metric, day, reading),
                )
                conn.execute(
                    """
                    INSERT INTO daily (day, source, metric, kwh) VALUES (?, ?, ?, ?)
                    ON CONFLICT (day, source, metric) DO UPDATE SET kwh = kwh + excluded.kwh
                    """,
                    (day, source, metric, added[metric]),
                )
        return added

    def first_day(self, source: str) -> str | None:
        with self._conn() as conn:
            return conn.execute("SELECT MIN(day) FROM daily WHERE source = ?", (source,)).fetchone()[0]

    def monthly(
        self, start: str = "0000", end: str = "9999"
    ) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, int]]]:
        """Returns ({month: {metric: kwh}}, {month: {source: day_count}}) from the days in start..end (YYYY-MM-DD)."""
        totals: dict[str, dict[str, float]] = defaultdict(dict)
        coverage: dict[str, dict[str, int]] = defaultdict(dict)
        with self._conn() as conn:
            for r in conn.execute(
                "SELECT substr(day, 1, 7) AS month, metric, SUM(kwh) AS kwh "
                "FROM daily WHERE metric NOT LIKE ? AND day BETWEEN ? AND ? GROUP BY month, metric",
                (NON_ENERGY, start, end),
            ):
                totals[r["month"]][r["metric"]] = r["kwh"]
            for r in conn.execute(
                "SELECT substr(day, 1, 7) AS month, source, COUNT(DISTINCT day) AS days "
                "FROM daily WHERE day BETWEEN ? AND ? GROUP BY month, source",
                (start, end),
            ):
                coverage[r["month"]][r["source"]] = r["days"]
        return totals, coverage

    def daily(self, start: str, end: str) -> dict[str, dict[str, float]]:
        """Returns {day: {metric: value}} for start <= day <= end (YYYY-MM-DD)."""
        days: dict[str, dict[str, float]] = defaultdict(dict)
        with self._conn() as conn:
            for r in conn.execute(
                "SELECT day, metric, kwh FROM daily WHERE day BETWEEN ? AND ?", (start, end)
            ):
                days[r["day"]][r["metric"]] = r["kwh"]
        return days

    def states(self) -> dict[str, sqlite3.Row]:
        with self._conn() as conn:
            return {r["source"]: r for r in conn.execute("SELECT * FROM sync_state")}

    def begin_sync(self, source: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO sync_state (source, last_attempt) VALUES (?, ?)
                ON CONFLICT (source) DO UPDATE SET last_attempt = excluded.last_attempt
                """,
                (source, utcnow()),
            )

    def finish_sync(self, source: str, error: str | None = None) -> None:
        with self._conn() as conn:
            if error is None:
                conn.execute(
                    "UPDATE sync_state SET last_success = ?, last_error = NULL WHERE source = ?",
                    (utcnow(), source),
                )
            else:
                conn.execute(
                    "UPDATE sync_state SET last_error = ? WHERE source = ?",
                    (error, source),
                )

    def login_failures(self, ip: str, window_seconds: int) -> int:
        with self._conn() as conn:
            conn.execute("DELETE FROM login_failures WHERE ts < ?", (time.time() - window_seconds,))
            return conn.execute(
                "SELECT COUNT(*) FROM login_failures WHERE ip = ?", (ip,)
            ).fetchone()[0]

    def add_login_failure(self, ip: str) -> None:
        with self._conn() as conn:
            conn.execute("INSERT INTO login_failures (ip, ts) VALUES (?, ?)", (ip, time.time()))

    def add_share(self, token_hash: str, expires: str) -> None:
        """expires: UTC timestamp as from utcnow"""
        with self._conn() as conn:
            conn.execute("DELETE FROM shares WHERE expires <= ?", (utcnow(),))
            conn.execute("INSERT INTO shares (token_hash, expires) VALUES (?, ?)", (token_hash, expires))

    def shares(self) -> dict[str, str]:
        """{token_hash: expires} of the links that are still valid"""
        with self._conn() as conn:
            return dict(conn.execute("SELECT token_hash, expires FROM shares WHERE expires > ?", (utcnow(),)).fetchall())

    def delete_shares(self) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM shares")


def current_store() -> Store:
    return current_app.extensions["store"]
