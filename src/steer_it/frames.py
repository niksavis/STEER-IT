import unicodedata
from itertools import accumulate, groupby

from steer_it.cockpit import BOLD, THIN, Line, Row, clip, width_of

FRAME, RULE, HOUR, HALF, USED = "38;5;67", "38;5;238", "38;5;67", "38;5;60", "38;5;111"
WHITE, TEXT, SOFT, DIM, IDLE = "38;5;255", "38;5;252", "38;5;248", "38;5;246", "38;5;245"
PAST = "38;5;241"
BEHIND, NEED_BEHIND = "38;5;240", "38;5;131"
PICK, NAME, NEED, NOW, WARM, HOT = "38;5;221", "38;5;117", "38;5;203", "38;5;114", "38;5;221", "38;5;203"
EDGE = FRAME
FADED = {NOW: "38;5;71", FRAME: HALF}
BLOCKS = " ▁▂▃▄▅▆▇█"
ARMS = {"UP": "u", "DOWN": "d", "LEFT": "l", "RIGHT": "r", "VERTICAL": "ud", "HORIZONTAL": "lr"}
SEGMENTS = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg"}
ONE = ("..##..", ".###..", "..##..", "..##..", "..##..", "..##..", "..##..", ".####.")

Piece = tuple[int, str | Line, str]


def strong(style: str) -> str:
    return f"1;{style}"


def _joints() -> dict[tuple[int, ...], str]:
    found: dict[tuple[int, ...], str] = {}
    for code in range(0x2500, 0x2580):
        words = unicodedata.name(chr(code)).removeprefix("BOX DRAWINGS ")
        if any(word in words for word in ("DASH", "DOUBLE", "ARC", "DIAGONAL")):
            continue
        arms, first = {}, words.split()[0]
        for part in words.split(" AND "):
            heavy = (first if first in ("LIGHT", "HEAVY") else part.split()[-1]) == "HEAVY"
            for arm in "".join(ARMS.get(word, "") for word in part.split()):
                arms[arm] = 2 if heavy else 1
        found.setdefault(tuple(arms.get(arm, 0) for arm in "udlr"), chr(code))
    return found


JOINTS = _joints()


def _digit(digit: str) -> tuple[str, ...]:
    if digit == "1":
        return ONE
    lit = SEGMENTS[digit]
    rows = []
    for row in range(8):
        flat = {0: "a", 3: "g", 7: "d"}.get(row, "")
        left, right = ("fe", "bc") if row == 3 else ("f", "b") if row < 3 else ("e", "c")
        rows.append("######" if flat and flat in lit else ("##" if set(left) & set(lit) else "..") + ".." + ("##" if set(right) & set(lit) else ".."))
    return tuple(rows)


def big_width(number: int) -> int:
    return 8 * len(str(number)) - 2


class Canvas:
    def __init__(self, columns: int, rows: int, edge: str = EDGE) -> None:
        self.columns, self.rows, self.edge = columns, rows, edge
        self.glyphs: list[list[str | None]] = [[None] * columns for _ in range(rows)]
        self.styles = [[""] * columns for _ in range(rows)]
        self.grounds = [[""] * columns for _ in range(rows)]
        self.links: dict[tuple[int, int], list[int]] = {}
        self.inks: dict[tuple[int, int], tuple[int, str]] = {}
        self.numbers = [0] * rows
        self.lanes: list[Row] = []
        self.keys: list[list[tuple[int, int, str]]] = [[] for _ in range(rows)]
        self.places: list[list[tuple[int, int, int]]] = [[] for _ in range(rows)]

    def _arm(self, row: int, at: int, side: int, weight: int, style: str) -> None:
        if 0 <= row < self.rows and 0 <= at < self.columns:
            arms = self.links.setdefault((row, at), [0, 0, 0, 0])
            arms[side] = max(arms[side], weight)
            if weight >= self.inks.get((row, at), (0, ""))[0]:
                self.inks[(row, at)] = (weight, style or self.edge)

    def across(self, row: int, left: int, right: int, style: str = "", weight: int = 1) -> None:
        for at in range(left, right):
            self._arm(row, at, 3, weight, style)
            self._arm(row, at + 1, 2, weight, style)

    def down(self, at: int, top: int, bottom: int, style: str = "", weight: int = 1) -> None:
        for row in range(top, bottom):
            self._arm(row, at, 1, weight, style)
            self._arm(row + 1, at, 0, weight, style)

    def tick(self, row: int, at: int, style: str = "", up: bool = True, down: bool = True) -> None:
        for side, wanted in ((0, up), (1, down)):
            if wanted:
                self._arm(row, at, side, 1, style)

    def box(self, left: int, top: int, right: int, bottom: int, style: str = "", weight: int = 1) -> None:
        self.across(top, left, right, style, weight)
        self.across(bottom, left, right, style, weight)
        self.down(left, top, bottom, style, weight)
        self.down(right, top, bottom, style, weight)

    def big(self, row: int, at: int, number: int, style: str, rows: int = 4) -> int:
        for digit in str(number):
            dots = _digit(digit)
            dots = dots if rows == 4 else [dots[place] for place in (0, 1, 3, 4, 5, 7)]
            for place in range(rows):
                for column, (above, below) in enumerate(zip(dots[2 * place], dots[2 * place + 1], strict=True)):
                    if "#" in (above, below):
                        self.put(row + place, at + column, "█" if above == below else "▀" if above == "#" else "▄", style)
            at += 8
        return at - 2

    def cap(self, row: int, at: int, key: str, words: str = "", style: str = TEXT, pressed: str = "") -> int:
        start = at
        at = self.put(row, at, f"[{key}]", strong(PICK))
        if pressed:
            self.key(row, start, at, pressed)
        return self.put(row, at + 1, words, style) if words else at

    def fade(self, top: int, bottom: int) -> None:
        for row in range(max(top, 0), min(bottom, self.rows - 1) + 1):
            for at, glyph in enumerate(self.glyphs[row]):
                bare = self.styles[row][at].removeprefix("1;")
                if glyph is not None and bare not in (NEED, PICK):
                    self.styles[row][at] = FADED.get(bare, bare if glyph in "│┃" else DIM) if glyph in f"{BLOCKS}▌▐│┃" else DIM
        for (row, at), (weight, style) in self.inks.items():
            if top <= row <= bottom:
                self.inks[(row, at)] = (weight, FADED.get(style, style))

    def title(self, row: int, left: int, right: int, pieces: list[tuple[str, str]]) -> int:
        at = left + 2
        for place, (text, style) in enumerate(pieces):
            room = right - 1 - at
            if room < 3 or (place and width_of(text) + 2 > room):
                break
            at = self.put(row, at, f" {clip(text, room - 2)} ", style or BOLD, room)
        return at

    def put(self, row: int, at: int, words: str | Line, style: str = "", room: int | None = None) -> int:
        if not 0 <= row < self.rows or not 0 <= at < self.columns:
            return at
        line = words if isinstance(words, Line) else Line(words, style)
        text = clip(line.text, min(self.columns - at, self.columns if room is None else max(room, 0)))
        styles = [line.style] * len(text)
        for first, last, inner in line.marks:
            joined = f"{line.style};{inner}" if line.style else inner
            styles[first:last] = [joined] * len(styles[first:last])
        for character, look in zip(text, styles, strict=True):
            width = width_of(character)
            if not width:
                if at:
                    self.glyphs[row][at - 1] = (self.glyphs[row][at - 1] or "") + character
                continue
            if self.glyphs[row][at] == "":
                self.glyphs[row][at - 1] = " "
            if self.glyphs[row][at + width : at + width + 1] == [""]:
                self.glyphs[row][at + width] = " "
            self.glyphs[row][at : at + width] = [character, *[""] * (width - 1)]
            self.styles[row][at : at + width] = [look] * width
            at += width
        return at

    def clear(self, top: int, bottom: int, left: int, right: int) -> None:
        for row in range(top, bottom + 1):
            self.put(row, left, " " * (right - left + 1))
            self.glyphs[row][left : right + 1] = [None] * (right - left + 1)

    def key(self, row: int, left: int, right: int, key: str) -> None:
        if 0 <= row < self.rows:
            self.keys[row].append((left, right, key))

    def shade(self, top: int, bottom: int, left: int, right: int, ground: str) -> None:
        for row in range(max(top, 0), min(bottom, self.rows - 1) + 1):
            for at in range(max(left, 0), min(right, self.columns - 1) + 1):
                self.grounds[row][at] = ground

    def own(self, top: int, bottom: int, number: int) -> None:
        for row in range(max(top, 0), min(bottom, self.rows - 1) + 1):
            self.numbers[row] = number

    def lines(self) -> list[Line]:
        return [self._line(row) for row in range(self.rows)]

    def _line(self, row: int) -> Line:
        text, starts, looks = "", [], []
        for at, (glyph, style, ground) in enumerate(zip(self.glyphs[row], self.styles[row], self.grounds[row], strict=True)):
            starts.append(len(text))
            if glyph == "":
                continue
            link = self.links.get((row, at))
            shown = glyph if glyph is not None else JOINTS.get(tuple(link), " ") if link else " "
            look = style if glyph is not None else self.inks[(row, at)][1] if link else ""
            if ground and "48;" not in look:
                look = f"{look};{ground}" if look else ground
            text += shown
            looks += [look] * len(shown)
        starts.append(len(text))
        marks, place = [], 0
        for look, group in groupby(looks):
            end = place + len(list(group))
            marks += [(place, end, look)] if look else []
            place = end
        spots = [tuple((starts[left], starts[min(right, self.columns)], value) for left, right, value in found[row]) for found in (self.keys, self.places)]
        return Line(text, "", tuple(marks), self.numbers[row], spots[0], spots[1])


def laid(columns: int, pieces: list[Piece], row: int = 0, style: str = "") -> Line:
    text, marks = "", []
    ends = list(accumulate((at for at, _, _ in reversed(pieces[1:])), min, initial=columns))[::-1]
    for (at, piece, colour), end in zip(pieces, ends, strict=False):
        room = end - at
        if room <= 0:
            continue
        words = piece if isinstance(piece, str) else piece.text
        words = words[:room] if words[:1] == THIN and not words.strip(THIN) else clip(words, room)
        text += " " * (at - width_of(text))
        start = len(text)
        text += words
        if isinstance(piece, Line):
            marks += [(start + first, min(start + last, len(text)), inner) for first, last, inner in piece.marks if start + first < len(text)]
        elif colour and words:
            marks.append((start, len(text), colour))
    return Line(text, style, tuple(marks), row)
