import re

from steerly.cockpit import DOWN, UP, Line

ON, OFF = "\x1b[?1000h\x1b[?1006h", "\x1b[?1006l\x1b[?1000l"
EVENT = re.compile(r"\x1b\[<(\d{1,4});(\d{1,5});(\d{1,5})([Mm])")
PART = re.compile(rb"\x1b\[<[0-9;]*\Z")
TWICE_WITHIN = 0.4
KEY = "t"
LEFT, WHEEL_UP, WHEEL_DOWN = 0, 64, 65

Act = tuple[str, int | str]


class Mouse:
    def __init__(self) -> None:
        self.on = True
        self.last = (float("-inf"), 0, 0)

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
        at, before, number = self.last
        if number and before == place and 0 <= now - at <= TWICE_WITHIN:
            self.last = (float("-inf"), 0, 0)
            return ("open", number)
        line = lines[place]
        self.last = (now, place, line.row)
        if line.row:
            return ("row", line.row)
        return next((("key", key) for start, end, key in line.keys if start <= column < end), None)


def is_event(token: str) -> bool:
    return token.startswith("\x1b[<")


def arrow(step: int) -> str:
    return DOWN[0] if step > 0 else UP[0]
