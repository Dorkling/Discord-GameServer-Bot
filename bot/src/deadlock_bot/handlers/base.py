"""Shared types for handlers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class StatusResult:
    responsive: bool
    player_count: int | None = None
    player_names: list[str] | None = None
    reason: str = ""
    raw: str = field(default="", repr=False)


class HandlerError(Exception):
    """Raised by handlers for clean failures (auth, parse error, etc).
    The bot catches this and reports it as a user-facing error."""


class Handler:
    """Marker base. Concrete handlers don't strictly need to subclass."""
