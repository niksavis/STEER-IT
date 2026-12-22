from itertools import groupby

from steer_it.cockpit import BOLD, Line, clip, width_of

UP, DOWN, LEFT, RIGHT = 1, 2, 4, 8
JOINTS = {
    UP: "│", DOWN: "│", UP | DOWN: "│", LEFT: "─", RIGHT: "─", LEFT | RIGHT: "─",
    DOWN | RIGHT: "┌", DOWN | LEFT: "┐", UP | RIGHT: "└", UP | LEFT: "┘",
    UP | DOWN | RIGHT: "├", UP | DOWN | LEFT: "┤", LEFT | RIGHT | DOWN: "┬", LEFT | RIGHT | UP: "┴", UP | DOWN | LEFT | RIGHT: "┼",
}
EDGE = "38;5;246"


class Canvas:
    def __init__(self, columns: int, rows: int, edge: str = EDGE) -> None:
        self.columns, self.rows, self.edge = columns, rows, edge
        self.glyphs: list[list[str | None]] = [[None] * columns for _ in range(rows)]
        self.styles = [[""] * columns for _ in range(rows)]
        self.grounds = [[""] * columns for _ in range(rows)]
        self.links = [[0] * columns for _ in range(rows)]
        self.numbers = [0] * rows
        self.keys: list[list[tuple[int, int, str]]] = [[] for _ in range(rows)]
        self.places: list[list[tuple[int, int, int]]] = [[] for _ in range(rows)]

    def across(self, row: int, left: int, right: int) -> None:
        if 0 <= row < self.rows:
            for at in range(max(left, 0), min(right, self.columns - 1) + 1):
                self.links[row][at] |= (LEFT if at > left else 0) | (RIGHT if at < right else 0)

    def down(self, at: int, top: int, bottom: int) -> None:
        if 0 <= at < self.columns:
            for row in range(max(top, 0), min(bottom, self.rows - 1) + 1):
                self.links[row][at] |= (UP if row > top else 0) | (DOWN if row < bottom else 0)

    def box(self, left: int, top: int, right: int, bottom: int) -> None:
        self.across(top, left, right)
        self.across(bottom, left, right)
        self.down(left, top, bottom)
        self.down(right, top, bottom)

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
        for glyph, style, ground, link in zip(self.glyphs[row], self.styles[row], self.grounds[row], self.links[row], strict=True):
            starts.append(len(text))
            if glyph == "":
                continue
            shown = glyph if glyph is not None else JOINTS.get(link, " ")
            look = style if glyph is not None else self.edge if link else ""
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
