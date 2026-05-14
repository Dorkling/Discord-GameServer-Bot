"""Parse Minecraft `list` output.

Format examples seen in the wild:

    There are 0 of a max of 20 players online:
    There are 3 of a max of 20 players online: Notch, jeb_, Dinnerbone
    [Server thread/INFO]: There are 0 of a max of 20 players online:
    There are 0/20 players online:        # some Paper / modded variants
"""

from __future__ import annotations

import re

_LIST_RE = re.compile(
    r"There are (\d+)(?: of a max of |/)\d+ players online:?\s*(.*)",
    re.IGNORECASE | re.DOTALL,
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def parse_minecraft_list(raw: str) -> tuple[int | None, list[str] | None]:
    cleaned = _ANSI_RE.sub("", raw)
    for line in cleaned.splitlines():
        match = _LIST_RE.search(line)
        if not match:
            continue
        count = int(match.group(1))
        names_part = match.group(2).strip()
        if count == 0 or not names_part:
            return count, []
        names = [
            n.strip()
            for n in re.split(r",\s*|\s+and\s+", names_part)
            if n.strip()
        ]
        return count, names
    return None, None
