"""Parse Terraria `playing` output.

Format from a real Terraria 1.4.5.6 server (names FIRST, then trailer):

    No players connected.

    Dorkling (217.155.247.60:65138)
    1 player connected.

    Alice (1.2.3.4:5678)
    Bob (5.6.7.8:9012)
    2 players connected.

The names-first ordering surprised me — early documentation suggested
the opposite. Reverse-engineered from the actual server's output.

TShock uses `who` and a different format; not parsed here.
"""

from __future__ import annotations

import re

_TRAILER_RE = re.compile(
    r"^\s*(\d+)\s+players?\s+connected\.?\s*$",
    re.IGNORECASE,
)
_NONE_RE = re.compile(r"no\s+players?\s+connected", re.IGNORECASE)
_NAME_SUFFIX_RE = re.compile(r"\s*\([^)]+\)\s*$")


def parse_terraria_playing(raw: str) -> tuple[int | None, list[str] | None]:
    if _NONE_RE.search(raw):
        return 0, []

    lines = [line.strip() for line in raw.splitlines() if line.strip()]

    trailer_idx: int | None = None
    count: int | None = None
    for idx, line in enumerate(lines):
        match = _TRAILER_RE.match(line)
        if match:
            count = int(match.group(1))
            trailer_idx = idx
            break

    if count is None or trailer_idx is None:
        return None, None

    names: list[str] = []
    for line in lines[:trailer_idx]:
        if line.lower().endswith("playing") or line.startswith(":"):
            continue
        cleaned = _NAME_SUFFIX_RE.sub("", line).strip()
        if cleaned:
            names.append(cleaned)

    if names:
        return count, names
    return count, None
