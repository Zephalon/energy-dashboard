from __future__ import annotations

MAX_LENGTH = 300


class SourceError(Exception):
    """Failure of a data source with a message meant for the user."""


def describe(exc: Exception) -> str:
    message = str(exc) if isinstance(exc, SourceError) else f"{type(exc).__name__}: {exc}"
    return message[:MAX_LENGTH]
