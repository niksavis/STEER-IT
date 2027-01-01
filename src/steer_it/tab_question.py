import re

from steer_it import dialog, tab_screen
from steer_it.cells import PIECE
from steer_it.session import Prompt

BORDER = " \t│┃╭╮╰╯─━╌"
NUMBERED = re.compile(r"([›❯]?) *([0-9]{1,2})\. +(\S.*)")
FRAME = re.compile(r"\s*[╭╰]─+")
RULE = re.compile(r"\s*[─━]{20,}\s*")
OF_THE_ANSWER = re.compile(r"\s*[•›❯■⏺✻▸●] ?\S")
DRAWN = re.compile("[│┃╭╮╰╯]")
GAP = 3
LAST_LINES = 12
BELOW = 3


def read(title: str, lines: list[str], waits: bool = False) -> Prompt | None:
    if not waits and not dialog.waits(title, lines):
        return None
    shown = [_plain(line).rstrip() for line in tab_screen.safe("\n".join(lines))]
    found = _options(shown)
    words = _words(shown[: found[0]]) if found else ()
    if found and words:
        return Prompt(words, found[1], True)
    last = [line for line in shown if line.strip(BORDER)][-LAST_LINES:]
    return Prompt(tuple(last), (), False)


def _plain(line: str) -> str:
    return "".join(found[2] or "" for found in PIECE.finditer(line))


def _options(shown: list[str]) -> tuple[int, tuple[tuple[str, ...], ...]] | None:
    bodies = [line.strip(BORDER) for line in shown]
    marks = [NUMBERED.fullmatch(body) for body in bodies]
    first = next((place for place in reversed(range(len(marks))) if (mark := marks[place]) and mark[2] == "1"), None)
    if first is None:
        return None
    options: list[list[str]] = []
    chosen, place, end = 0, first, first
    while place < len(bodies):
        mark, body = marks[place], bodies[place]
        if mark and int(mark[2]) == len(options) + 1:
            options.append([mark[3]])
            chosen += bool(mark[1])
            end = place
        elif body and (place - end > 1 and not bodies[place - 1] or dialog.FOOTER.search(body)):
            if not any(later and int(later[2]) == len(options) + 1 for later in marks[place:]):
                break
            return None
        elif body:
            options[-1].append(body)
            end = place
        place += 1
    below = [body for body in bodies[end + 1 :] if body]
    drawn = any(DRAWN.search(line) for option in options for line in option)
    if len(options) < 2 or chosen != 1 or drawn or len(below) > BELOW:
        return None
    return first, tuple(map(tuple, options))


def _words(above: list[str]) -> tuple[str, ...]:
    words: list[str] = []
    empty = 0
    for line in reversed(above):
        body = line.strip(BORDER)
        if OF_THE_ANSWER.match(line):
            while words and not empty:
                empty = not words.pop()
            break
        if FRAME.match(line) or RULE.fullmatch(line) or (empty >= GAP and any(words)):
            break
        empty = 0 if body else empty + 1
        words.append(body)
    return tuple(body for body in reversed(words) if body)
