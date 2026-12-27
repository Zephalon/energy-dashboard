from __future__ import annotations

import fcntl
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

from .db import Row, Store
from .errors import describe
from .settings import Settings
from .sources import dwd, sax, vaillant

log = logging.getLogger(__name__)

Fetcher = Callable[[Settings, date, date], list[Row]]

MANUAL_MAX_AGE = timedelta(hours=1)  # keeps repeated clicks from hitting the rate limits of the APIs



@dataclass(frozen=True)
class Source:
    label: str
    fetch: Fetcher
    max_age_hours: Callable[[Settings], float]
    days_back: Callable[[Settings], int]  # default look-back of a regular sync
    measured: bool = True  # False for context data (weather) that does not count as recorded data of the house


SOURCES: dict[str, Source] = {
    # SAX liefert ganze Monate: drei Tage Rückblick ziehen am Monatsanfang den Vormonat mit.
    "sax": Source("Solar (SAX)", sax.fetch, lambda s: s.sax_max_age_hours, lambda s: 3),
    "vaillant": Source(
        "Wärmepumpe (Vaillant)", vaillant.fetch, lambda s: s.vaillant_max_age_hours, lambda s: s.vaillant_days_back
    ),
    "dwd": Source("Wetter (DWD)", dwd.fetch, lambda s: s.dwd_max_age_hours, lambda s: s.dwd_days_back, measured=False),
}
LABELS = {key: source.label for key, source in SOURCES.items()}
MEASURED = frozenset(key for key, source in SOURCES.items() if source.measured)


def local_today(settings: Settings) -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def complete_before(settings: Settings, store: Store) -> str:
    """First day (YYYY-MM-DD) not yet complete in every source: today, or the day of an older last successful sync,
    which only holds data up to the sync time."""
    tz = ZoneInfo(settings.timezone)
    states = store.states()
    synced = [
        datetime.fromisoformat(states[s]["last_success"]).astimezone(tz).date()
        for s in settings.sources
        if s in states and states[s]["last_success"]
    ]
    return min([local_today(settings), *synced]).isoformat()


def _is_due(state, max_age: timedelta) -> bool:
    if state is None or not state["last_attempt"]:
        return True
    return datetime.now(timezone.utc) - datetime.fromisoformat(state["last_attempt"]) >= max_age


@contextmanager
def _lock(path) -> Iterator[bool]:
    with open(path, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def run(
    settings: Settings,
    store: Store,
    *,
    sources: list[str] | None = None,
    start: date | None = None,
    end: date | None = None,
    force: bool = False,
    max_age: timedelta | None = None,
) -> dict[str, str]:
    """Syncs due sources. An explicit start (backfill) always counts as forced.
    max_age shortens a longer configured maximum age."""
    results: dict[str, str] = {}
    with _lock(settings.data_dir / "sync.lock") as acquired:
        if not acquired:
            return {"status": "busy"}
        states = store.states()
        end = end or local_today(settings)
        for source in sources or settings.sources:
            if source not in settings.sources:
                results[source] = "not configured"
                continue
            config = SOURCES[source]
            configured = timedelta(hours=config.max_age_hours(settings))
            due = _is_due(states.get(source), min(configured, max_age or configured))
            if not (force or start or due):
                results[source] = "fresh"
                continue
            store.begin_sync(source)
            try:
                rows = config.fetch(settings, start or end - timedelta(days=config.days_back(settings)), end)
                count = store.upsert(source, rows)
            except Exception as exc:  # APIs sind inoffiziell, alles kann brechen
                message = describe(exc)
                log.warning("Sync %s fehlgeschlagen: %s", source, message)
                store.finish_sync(source, error=message)
                results[source] = f"error: {message}"
            else:
                store.finish_sync(source)
                results[source] = f"ok ({count} Werte)"
    return results
