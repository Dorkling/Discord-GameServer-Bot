"""Parsers — extract player count and names from console output."""

from __future__ import annotations

from typing import Callable

from .minecraft import parse_minecraft_list
from .terraria import parse_terraria_playing

ParserFn = Callable[[str], tuple[int | None, list[str] | None]]


PARSERS: dict[str, ParserFn] = {
    "minecraft_list": parse_minecraft_list,
    "terraria_playing": parse_terraria_playing,
}


def get_parser(name: str) -> ParserFn:
    if name not in PARSERS:
        raise KeyError(
            f"unknown parser '{name}'. Known: {sorted(PARSERS.keys())}"
        )
    return PARSERS[name]
