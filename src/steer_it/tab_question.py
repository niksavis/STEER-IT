import re

from steer_it import dialog, tab_screen
from steer_it.cells import PIECE
from steer_it.session import Prompt

BORDER = " \t│┃╭╮╰╯─━╌"
NUMBERED = re.compile(r"([›❯]?) *([0-9]{1,2})\. +(\S.*)")
TOP = re.compile(r"╭─+╮?")
RULE = re.compile(r"─{20,}")
OF_CODEX = re.compile(r" {2}(?:Hooks need review|Would you like to .+|Do you want to approve .+)")
DRAWN = re.compile("[│┃╭╮╰╯]")
LAST_LINES = 12
BELOW = 3


def read(title: str, lines: list[str], tool: str, waits: bool = False) -> Prompt | None:
    if not waits and not dialog.waits(title, lines):
        return None
    shown = [_plain(line).rstrip() for line in tab_screen.safe("\n".join(lines))]
    found = _options(shown)
    words = _words(shown[: found[0]], tool) if found else ()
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


def _words(above: list[str], tool: str) -> tuple[str, ...]:
    if tool == "codex":
        start, within = _start_of_codex(above), " "
    elif tool == "copilot":
        start, within = _last(TOP, above), "│"
    else:
        start, within = _last(RULE, above), " ╌"
    if start is None or any(line and line[0] not in within for line in above[start:]):
        return ()
    bodies = [line.strip(BORDER) if tool == "copilot" else line.strip(" ╌" if line.startswith("╌") else " ") for line in above[start:]]
    return tuple(body for body in bodies if body)


def _start_of_codex(above: list[str]) -> int | None:
    starts = [place for place, line in enumerate(above) if OF_CODEX.fullmatch(line)]
    if len(starts) != 1 or not any(line and line[0] != " " for line in above[: starts[0]]):
        return None
    return starts[0]


def _last(mark: re.Pattern[str], above: list[str]) -> int | None:
    return next((place + 1 for place in reversed(range(len(above))) if mark.fullmatch(above[place])), None)
