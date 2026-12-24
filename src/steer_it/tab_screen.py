import contextlib
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from itertools import chain, groupby

from steer_it import consent, herdr, masking
from steer_it.cells import PIECE, RESET
from steer_it.session import SourceError, state_folder

READ_EVERY = 1.0
ANSWERS_WITHIN = 2.0
STALE_AFTER = 5.0
EDGES = " |⎿" + "".join(map(chr, range(0x2500, 0x25A0)))
LINE_NUMBER = r"(?:\d+(?:[:→]\s*|\s+|$))?"
GUTTERS = re.compile(LINE_NUMBER), re.compile(LINE_NUMBER + r"(?:[-+]|#+|(?:>\s*)+)?\s*")
NAMES_ABOVE, ROWS_OF_A_SECRET = 2, 20
RULE = "─"
PROMPT = "❯"
HIDDEN = "*"
WIDE_SPACE = chr(0x3000)
LINES = ("─", "╿")
DIM, INVERSE = "2", "7"
COLOURS = {38: "text", 48: "back", 58: "line"}
NOTE_FILE = "tab-screen-note"
TITLE = "The screen of a Herdr tab"
NOTE = (
    "The cockpit can show the screen of the Claude Code tab that you select, also when it runs in a Herdr tab. "
    "It reads only the selected tab, sends no key to it, hides text that looks like a secret and saves none of it. "
    "Press a to turn it off together with the other activity. Any other key goes on."
)
READING = "reading the screen of this tab"
NO_ANSWER = "Herdr gave no screen of this tab. Press Enter to go to it."

Style = tuple[tuple[str, str], ...]
Cell = tuple[Style, str]
Row = tuple[int, int, str]
Read = Callable[[str, str], str]


class TabScreen:
    def __init__(self, read: Read | None = None) -> None:
        self.read = read or (lambda pane, session: read_claude(pane, session, lambda: self.wanted == (pane, session) and consent.read_sessions()))
        self.lock = threading.Lock()
        self.wanted = ("", "")
        self.lines: list[str] | None = None
        self.read_at: float | None = None
        self.answered_at: float | None = None
        self.looked_at = float("-inf")
        self.paused = False
        self.busy = False
        self.noted = False

    def note(self) -> str:
        return "" if self.noted or told() else NOTE

    def closed(self) -> None:
        self.noted = True
        with contextlib.suppress(OSError):
            remember()

    def look(self, pane: str, session: str) -> list[str]:
        now = time.monotonic()
        with self.lock:
            if (pane, session) != self.wanted:
                self.wanted, self.lines, self.read_at, self.answered_at = (pane, session), None, None, now
            if self.paused or now - self.looked_at >= STALE_AFTER:
                self.answered_at = now
            self.looked_at = now
            if self.paused:
                return [READING]
            if not self.busy and (self.read_at is None or now - self.read_at >= READ_EVERY):
                self.busy, self.read_at = True, now
                threading.Thread(target=self._read, args=self.wanted, daemon=True).start()
            if self.answered_at is not None and now - self.answered_at >= STALE_AFTER:
                return [NO_ANSWER]
            return self.lines if self.lines is not None else [READING]

    def forget(self) -> None:
        with self.lock:
            self.wanted, self.lines = ("", ""), None

    def _read(self, pane: str, session: str) -> None:
        try:
            lines = safe(self.read(pane, session))
        except (SourceError, OSError, ValueError, KeyError, TypeError):
            lines = [NO_ANSWER]
        with self.lock:
            self.busy = False
            if (pane, session) == self.wanted:
                self.lines, self.answered_at = lines, time.monotonic()


def read_claude(pane: str, session: str, wanted: Callable[[], bool] = lambda: True) -> str:
    _held(pane, session)
    if not wanted():
        raise SourceError("the person looks at something else now")
    text = herdr.screen(pane, "ansi", ANSWERS_WITHIN)
    _held(pane, session)
    return text


def _held(pane: str, session: str) -> None:
    if not any(agent.get("pane_id") == pane and agent.get("agent") == "claude" and herdr.session_id(agent) == session for agent in herdr.agents(ANSWERS_WITHIN)):
        raise SourceError("this pane no longer holds the session")


def safe(screen: str) -> list[str]:
    rows = _without_suggestion(cells_of(screen))
    hidden = _secret([_text(row) for row in rows])
    return [_drawn(row, {column for line, column in hidden if line == number}) for number, row in enumerate(rows)]


def _text(row: list[Cell]) -> str:
    return "".join(character for _, character in row)


def cells_of(screen: str) -> list[list[Cell]]:
    rows: list[list[Cell]] = []
    style: Style = ()
    for line in screen.split("\n"):
        row = []
        for found in PIECE.finditer(line):
            if found[1]:
                style = _styled(style, found[1][2:-1])
            elif found[2] and found[2].isspace() and found[2] != "\r":
                row += [(style, " ")] * (2 if found[2] == WIDE_SPACE else 1)
            elif found[2] and found[2].isprintable():
                row.append((style, found[2]))
        rows.append(row)
    return rows


def _styled(style: Style, codes: str) -> Style:
    slots, parts = dict(style), codes.split(";")
    while parts:
        part = parts.pop(0)
        number = int(part.split(":")[0] or 0)
        if number in COLOURS and ":" not in part:
            size = {"5": 2, "2": 4}.get(parts[0] if parts else "", 0)
            part, parts = ";".join([part, *parts[:size]]), parts[size:]
        if number == 0:
            slots = {}
        elif number in COLOURS or number in range(30, 38) or number in range(90, 98) or number in range(40, 48) or number in range(100, 108):
            slots[COLOURS.get(number) or ("text" if number in range(30, 38) or number in range(90, 98) else "back")] = part
        elif number in (39, 49, 59):
            slots.pop(COLOURS[number - 1], None)
        elif number in range(21, 30):
            for ended in ("1", "2") if number == 22 else (str(number - 20),) if number != 21 else ():
                slots.pop(ended, None)
        elif number < 10:
            slots[str(number)] = part
    return tuple(slots.items())


def _drawn(row: list[Cell], hidden: set[int]) -> str:
    text, last = "", ()
    for column, (style, character) in enumerate(row):
        if style != last:
            text, last = f"{text}{RESET}" + (f"\x1b[{';'.join(part for _, part in style)}m" if style else ""), style
        text += HIDDEN if column in hidden and character != " " and not LINES[0] <= character <= LINES[1] else character
    return text + (RESET if last else "")


def _secret(lines: list[str]) -> set[tuple[int, int]]:
    apart = [(number, column) for number, line in enumerate(lines) for column in range(len(line) + 1)]
    joined = "\n".join(lines)
    found = {apart[place] for start, end in chain(masking.spans(joined), masking.named(joined)) for place in range(start, min(end, len(apart)))}
    rows = [(number, len(line) - len(line.lstrip(EDGES)), line.strip(EDGES)) for number, line in enumerate(lines)]
    ways = [rows]
    for gutter in GUTTERS:
        bare = [_without(gutter, row) for row in rows]
        if bare not in ways:
            ways.append(bare)
    return found.union(*map(_in_blocks, ways))


def _without(pattern: re.Pattern[str], row: Row) -> Row:
    number, start, inner = row
    gutter = pattern.match(inner)
    taken = gutter.end() if gutter else 0
    return number, start + taken, inner[taken:]


def _in_blocks(rows: list[Row]) -> set[tuple[int, int]]:
    found = set()
    for filled, block in groupby(rows, lambda row: bool(row[2])):
        if filled:
            together = list(block)
            found |= _in_joined([], together) | _in_joined([], together, masking.named) | _in_joined(together, [], masking.named)
            for first in range(1, len(together)):
                found |= _in_joined(together[max(first - NAMES_ABOVE, 0) : first], together[first : first + ROWS_OF_A_SECRET])
    return found


def _in_joined(above: list[Row], rows: list[Row], find: Callable[[str], Iterator[tuple[int, int]]] = masking.spans) -> set[tuple[int, int]]:
    text, places = "", []
    for (number, start, inner), end in [*((row, " ") for row in above), *((row, "") for row in rows)]:
        text += inner + end
        places += [(number, start + column) for column in range(len(inner + end))]
    return {places[place] for start, end in find(text) for place in range(start, end)}


def _without_suggestion(rows: list[list[Cell]]) -> list[list[Cell]]:
    texts = [_text(row) for row in rows]
    start = next((number for number in reversed(range(1, len(rows))) if texts[number].startswith(PROMPT) and texts[number - 1].startswith(RULE)), None)
    if start is None:
        return rows
    end = next((number for number in range(start + 1, len(rows)) if texts[number].startswith(RULE)), len(rows))
    inside = [dict(style) for row in rows[start:end] for style, character in row if character not in (PROMPT, " ")]
    suggested = any(DIM in style for style in inside)
    typed = any(DIM not in style and not (suggested and INVERSE in style) for style in inside)
    box = [[(style, character) if character == PROMPT or (typed and DIM not in dict(style)) else ((), " ") for style, character in row] for row in rows[start:end]]
    return rows[:start] + box + rows[end:]


def told() -> bool:
    return (state_folder() / NOTE_FILE).exists()


def remember() -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(folder / NOTE_FILE, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
