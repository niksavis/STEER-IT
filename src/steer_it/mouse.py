import re

from steer_it.cockpit import DOWN, UP, Line, width_of

ON, OFF = "\x1b[?1000h\x1b[?1006h", "\x1b[?1006l\x1b[?1000l"
EVENT = re.compile(r"\x1b\[<(\d{1,4});(\d{1,5});(\d{1,5})([Mm])")
PART = re.compile(rb"\x1b(\[(<[0-9;]*)?)?\Z")
REST = re.compile(rb"\A<?[0-9;]*[Mm]")
LEFTOVER = re.compile(rb"\A\[?<[0-9]+;[0-9]+;[0-9]+[Mm]")
WAIT = re.compile(rb"\x1b\[<[0-9;]*\Z")
OLD = re.compile(rb"\x1b\[M[\s\S]{3}")
TWICE_WITHIN = 0.4
KEY = "m"
LEFT, WHEEL_UP, WHEEL_DOWN = 0, 64, 65

Act = tuple[str, int | str]


class Mouse:
    def __init__(self) -> None:
        self.on = True
        self.last = (float("-inf"), 0, 0, -1)
        self.reads = 0
        self.cut = False

    def clean(self, read: bytes, whole: bool) -> bytes:
        self.reads += 1
        if self.cut and (rest := REST.match(read)):
            read = read[rest.end() :]
        self.cut = False
        if leftover := LEFTOVER.match(read):
            read = read[leftover.end() :]
        read = OLD.sub(b"", read)
        if whole and (part := PART.search(read)) and part.group().startswith(b"\x1b[<"):
            read, self.cut = read[: part.start()], True
        return read

    def mode(self) -> str:
        return ON if self.on else OFF

    def switch(self) -> str:
        self.on = not self.on
        return "the mouse works here again" if self.on else "the mouse marks text now"

    def bar(self) -> list[tuple[str, str]]:
        return [(KEY, "mark text" if self.on else "use the mouse")]

    def act(self, token: str, lines: list[Line], now: float) -> Act | None:
        found = EVENT.fullmatch(token)
        if not found or found[4] == "m":
            return None
        button, column, place = int(found[1]), int(found[2]) - 1, int(found[3]) - 1
        if button in (WHEEL_UP, WHEEL_DOWN):
            return ("wheel", -1 if button == WHEEL_UP else 1)
        if button != LEFT or not 0 <= place < len(lines):
            return None
        at, before, number, read = self.last
        if before == place and read != self.reads and 0 <= now - at <= TWICE_WITHIN:
            self.last = (float("-inf"), 0, 0, -1)
            return ("open", number) if number else None
        line = lines[place]
        column = letter_at(line.text, column)
        if key := next((key for start, end, key in line.keys if start <= column < end), None):
            self.last = (now, place, 0, self.reads)
            return ("key", key)
        row = next((row for start, end, row in line.places if start <= column < end), 0 if line.places else line.row)
        self.last = (now, place, row, self.reads)
        return ("row", row) if row else None


def letter_at(text: str, column: int) -> int:
    across = 0
    for at, letter in enumerate(text):
        across += width_of(letter)
        if across > column:
            return at
    return len(text) + column - across


def is_event(token: str) -> bool:
    return token.startswith("\x1b[<")


def arrow(step: int) -> str:
    return DOWN[0] if step > 0 else UP[0]
