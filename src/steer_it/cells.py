import os
import re
import unicodedata
from collections.abc import Iterable
from functools import cache

RESET = "\x1b[0m"
PIECE = re.compile(r"(\x1b\[[0-9;:]*m)|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|\Z)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[^\[\]]?|(.)", re.DOTALL)


def coloured() -> bool:
    return not os.environ.get("NO_COLOR")


@cache
def cell_width(character: str) -> int:
    return 0 if unicodedata.combining(character) else 2 if unicodedata.east_asian_width(character) in "WF" else 1


def width_of(text: str) -> int:
    return len(text) if text.isascii() else sum(map(cell_width, text))


def plain(line: str) -> str:
    return "".join(found[2] for found in PIECE.finditer(line) if found[2] and found[2].isprintable())


def crop(line: str, columns: int, colour: bool) -> str:
    kept: list[str] = []
    used = 0
    for found in PIECE.finditer(line):
        if found[1]:
            if colour:
                kept.append(found[1])
        elif (character := found[2]) and character.isprintable():
            used += cell_width(character)
            if used > columns:
                break
            kept.append(character)
    return "".join(kept) + (RESET if colour else "")


def bottom(lines: Iterable[str], columns: int, rows: int, colour: bool) -> list[str]:
    kept = list(lines)
    while kept and not plain(kept[-1]).strip():
        kept.pop()
    return [crop(line, columns, colour) for line in kept[-rows:]] if rows > 0 else []
