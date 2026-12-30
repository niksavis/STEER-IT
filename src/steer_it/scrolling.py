from dataclasses import dataclass, field, replace

WHEEL_ROWS = 3
NAMED = 5
TRACK, THUMB, WAITS = "track", "thumb", "waits"

Words = list[tuple[str, bool]]


@dataclass(frozen=True)
class Item:
    number: int
    project: str
    waits: bool = False
    rows: int = 1
    line: bool = False


@dataclass(frozen=True)
class Window:
    first: int
    last: int
    title: int = -1
    scrolls: bool = False


def _title(items: list[Item], first: int) -> int:
    if not 0 <= first < len(items) or not (items[first].number or items[first].line):
        return -1
    return next((at for at in range(first - 1, -1, -1) if not (items[at].number or items[at].line) and items[at].project == items[first].project), -1)


def _view(items: list[Item], first: int, room: int) -> Window:
    title = _title(items, first) if room > 1 else -1
    left, last = room - (items[title].rows if title >= 0 else 0), first
    while last < len(items) and items[last].rows <= left:
        left, last = left - items[last].rows, last + 1
    return Window(first, last, title, True)


def _is_same(items: list[Item], first: int, room: int) -> bool:
    return room > 1 and first > 0 and _title(items, first) == first - 1


def _end(items: list[Item], room: int) -> int:
    start, left = len(items), room
    while start and items[start - 1].rows <= left:
        start -= 1
        left -= items[start].rows
    for first in range(start, len(items)):
        if not _is_same(items, first, room) and _view(items, first, room).last == len(items):
            return first
    return max(len(items) - 1, 0)


@dataclass
class Scroll:
    items: list[Item] = field(default_factory=list)
    room: int = 0
    first: int = 0
    follows: bool = True
    drawn: bool = False

    def planned(self, items: list[Item], room: int, chosen: int) -> tuple[Window, "Scroll"]:
        tried = replace(self)
        return tried.window(items, room, chosen), tried

    def window(self, items: list[Item], room: int, chosen: int) -> Window:
        self.first, self.drawn = self._kept(items), True
        self.items, self.room = list(items), room
        if self._fits():
            self.first = 0
            return Window(0, len(items))
        if room < 1:
            return Window(self.first, self.first, scrolls=True)
        self._go(self.first)
        at = next((place for place, item in enumerate(items) if item.number and item.number == chosen), -1)
        if self.follows and at >= 0:
            self._show(at)
        return _view(self.items, self.first, room)

    def _fits(self) -> bool:
        return sum(item.rows for item in self.items) <= self.room

    def choose(self) -> None:
        self.follows = True

    def page(self, step: int, chosen: int) -> int:
        self.follows = True
        if not any(item.number for item in self.items):
            return chosen
        if self._fits() or self.room < 1:
            return self.edge(step > 0)
        seen = _view(self.items, self.first, self.room)
        if step > 0:
            target = next((place for place in range(seen.last, len(self.items)) if self.items[place].number), -1)
            if target < 0:
                return self.edge(True)
            self._go(seen.last)
            return self.items[target].number
        if not self.first:
            return self.edge(False)
        before = next(place for place in range(self.first) if place == self.first - 1 or _view(self.items, place, self.room).last >= self.first and not _is_same(self.items, place, self.room))
        self._go(before)
        return next(item.number for item in self.items[self.first :] if item.number)

    def edge(self, last: bool) -> int:
        self.follows = True
        numbers = [item.number for item in self.items if item.number]
        return numbers[-1 if last else 0] if numbers else 0

    def wheel(self, step: int) -> None:
        self.move(WHEEL_ROWS * step)

    def move(self, by: int) -> None:
        self.follows = False
        if self.room > 0 and not self._fits():
            self._go(self.first + by, by > 0)

    def moves(self, by: int) -> bool:
        tried = replace(self)
        tried.move(by)
        return self.drawn and tried.first != self.first

    def part(self) -> dict[str, int] | None:
        if not self.drawn or self._fits() or self.room < 1:
            return None
        seen = _view(self.items, self.first, self.room)
        above, shown, below = (sum(bool(item.number) for item in items) for items in (self.items[: seen.first], self.items[seen.first : seen.last], self.items[seen.last :]))
        return {"first": above + 1, "last": above + shown, "of": above + shown + below}

    def _go(self, first: int, down: bool = False) -> None:
        first = max(first, 0)
        if _is_same(self.items, first, self.room):
            first += 1 if down else -1
        self.first = min(first, _end(self.items, self.room))

    def _show(self, at: int) -> None:
        seen = _view(self.items, self.first, self.room)
        if at < seen.first:
            self._go(at)
        elif at >= seen.last:
            self._go(next((first for first in range(seen.first + 1, at) if not _is_same(self.items, first, self.room) and _view(self.items, first, self.room).last > at), at))

    def _kept(self, items: list[Item]) -> int:
        if not self.first or not self.items:
            return 0
        places = {item.number: place for place, item in enumerate(items) if item.number}
        following = [place for place in range(self.first, len(self.items)) if self.items[place].number in places]
        if following:
            old = following[0]
            lines = 0
            while old - lines > self.first and not self.items[old - lines - 1].number:
                lines += 1
            at = places[self.items[old].number]
            while lines and at and not items[at - 1].number:
                at, lines = at - 1, lines - 1
            return at
        earlier = [place for place in range(self.first) if self.items[place].number in places]
        return places[self.items[earlier[-1]].number] if earlier else 0


def bar(items: list[Item], window: Window, rows: int) -> list[str]:
    if not window.scrolls or rows < 1 or not items:
        return []
    count = len(items)
    size = min(max(round((window.last - window.first) * rows / count), 1), rows)
    top = min(window.first * rows // count, rows - size)
    if rows > size + 1:
        top = max(top, 1) if window.first else top
        top = min(top, rows - size - 1) if window.last < count else rows - size
    parts = [THUMB if top <= row < top + size else TRACK for row in range(rows)]
    for place, item in enumerate(items):
        if item.waits:
            parts[place * rows // count] = WAITS
    return parts


def words(items: list[Item], window: Window) -> tuple[Words, Words]:
    if not window.scrolls:
        return [], []
    above = [item for item in items[: window.first] if item.number]
    below = [item for item in items[window.last :] if item.number]
    top: Words = [(f"{len(above)} above", False)] if above else []
    return top + _waiting(above, "above"), [*([(f"{len(below)} below", False)] if below else []), *_waiting(below, "below")]


def _waiting(items: list[Item], where: str) -> Words:
    numbers = [str(item.number) for item in items if item.waits]
    rest = f" and {len(numbers) - NAMED} more" if len(numbers) > NAMED else ""
    return [(f"{len(numbers)} waiting {where}: {', '.join(numbers[:NAMED])}{rest}", True)] if numbers else []
