import re

from steer_it import dialog, tab_screen
from steer_it.cells import PIECE
from steer_it.session import Prompt

BORDER = " \t│┃╭╮╰╯─━╌"
NUMBERED = re.compile(r"([›❯]?) *([0-9]{1,2})\. +(\S.*)")
TOP = re.compile(r"╭─+╮?")
RULE = re.compile(r"─{20,}")
OF_CODEX = re.compile(r" {2}(?:Hooks need review|Would you like to .+|Do you want to approve .+)")
FORM = re.compile(r" {2}(?:(?:Field|Question) \d+/\d+.*|No fields|Action required|Codex cannot display this form from .+)")
FOLDER = "Folder access"
WHOLE_SCREENS = {
    re.compile(" {2}" + FOLDER): re.compile(r"Trust and continue|Open existing task|Open restricted"),
    re.compile(r" {2}Hooks need review"): re.compile(r"Review hooks"),
    re.compile(r" {2}Working directory · .+"): re.compile(r"Use session directory.*"),
    re.compile(r" {2}Update available · .+"): re.compile(r"Update now .+"),
    re.compile(r" {2}Codex just got an upgrade\. .+"): re.compile(r"Try new model"),
}
DRAWN = re.compile("[│┃╭╮╰╯]")
LAST_LINES = 12
BELOW = 3


def read(title: str, lines: list[str], tool: str, waits: bool = False) -> Prompt | None:
    if not waits and not dialog.waits(title, lines):
        return None
    shown = [_plain(line).rstrip() for line in tab_screen.safe("\n".join(lines))]
    found = _options(shown)
    words = _words(shown[: found[0]], tool, found[1][0][0]) if found else ()
    if found and words and not (words[0] == FOLDER and _more_below(shown[found[0] :], found[1])):
        return Prompt(words, found[1], True)
    last = [line for line in shown if line.strip(BORDER)][-LAST_LINES:]
    return Prompt(tuple(last), (), False)


def _more_below(shown: list[str], options: tuple[tuple[str, ...], ...]) -> bool:
    below = [body for line in shown if (body := line.strip(BORDER))][len(options) :]
    return any(len(option) > 1 for option in options) or bool(below) and not dialog.FOOTER.search(below[0])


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


def _words(above: list[str], tool: str, choice: str) -> tuple[str, ...]:
    if tool == "codex":
        start, within = _start_of_codex(above, choice), " "
    elif tool == "copilot":
        start, within = _last(TOP, above), "│"
    else:
        start, within = _last(RULE, above), " ╌"
    if start is None or any(line and line[0] not in within for line in above[start:]):
        return ()
    bodies = [line.strip(BORDER) if tool == "copilot" else line.strip(" ╌" if line.startswith("╌") else " ") for line in above[start:]]
    return tuple(body for body in bodies if body)


def _start_of_codex(above: list[str], choice: str) -> int | None:
    wholes = {place: first for place, line in enumerate(above) for start, first in WHOLE_SCREENS.items() if start.fullmatch(line)}
    starts = [place for place, line in enumerate(above) if place in wholes or OF_CODEX.fullmatch(line)]
    if len(starts) != 1 or any(FORM.fullmatch(line) for line in above):
        return None
    start = starts[0]
    fits = start in wholes and wholes[start].fullmatch(choice) is not None
    if not any(above[:start]):
        return start if fits else None
    known = fits or OF_CODEX.fullmatch(above[start]) is not None
    return start if known and any(line and line[0] != " " for line in above[:start]) else None


def _last(mark: re.Pattern[str], above: list[str]) -> int | None:
    return next((place + 1 for place in reversed(range(len(above))) if mark.fullmatch(above[place])), None)
