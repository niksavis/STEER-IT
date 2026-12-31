from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from steer_it.memory_calls import BY_NAME, HERE
from steer_it.memory_index import Opened, sign

ROOTS = frozenset(("lib", "python", "src"))
INSIDE_A_PACKAGE = "__init__"


@dataclass(frozen=True)
class Place:
    id: int
    content: int
    path: str
    kind: str
    name: str
    first: int
    last: int

    @property
    def last_name(self) -> str:
        return self.name.rpartition(".")[2]


@dataclass(frozen=True)
class Link:
    place: Place
    path: str
    line: int
    is_sure: bool
    how: str
    is_call: bool
    of: int = 1


@dataclass(frozen=True)
class _Row:
    piece: int
    path: str
    line: int
    how: str
    name: int
    target: int
    root: int
    is_call: bool


class Links:
    def __init__(self, opened: Opened) -> None:
        self.base = opened.base
        self.paths: dict[int, list[str]] = {}
        for path, content in sorted(opened.held.items()):
            self.paths.setdefault(content, []).append(path)
        self.places: dict[int, list[Place]] = {}
        self.named: dict[int, list[Place]] = {}
        for piece, content, *rest in self.base.execute("SELECT id, content, kind, name, first, last FROM piece ORDER BY content, first, last DESC"):
            for path in self.paths.get(content, ()):
                place = Place(piece, content, path, *rest)
                self.places.setdefault(place.id, []).append(place)
                if place.name:
                    self.named.setdefault(sign(place.last_name), []).append(place)
        self.roots = {sign(part) for path in opened.held for part in path.removesuffix(".py").split("/")}

    def callers(self, wanted: Iterable[Place]) -> list[Link]:
        return list(self._callers({(place.path, place.name) for place in wanted}, {sign(place.last_name) for place in wanted}))

    def _callers(self, wanted: set[tuple[str, str]], names: set[int]) -> Iterator[Link]:
        for name in names:
            for row in self._rows("name = ?", name):
                found, is_sure = self._resolved(row)
                if any((place.path, place.name) in wanted for place in found):
                    yield from (Link(place, row.path, row.line, is_sure, row.how, row.is_call, _different(found)) for place in self.places[row.piece] if place.path == row.path)

    def called(self, wanted: Iterable[Place]) -> list[Link]:
        return [Link(place, row.path, row.line, is_sure, row.how, row.is_call, _different(found)) for one in wanted for row in self._rows("piece = ?", one.id) if row.path == one.path for found, is_sure in [self._resolved(row)] for place in found]

    def _rows(self, where: str, value: int) -> list[_Row]:
        rows = self.base.execute(f"SELECT piece, line, how, name, target, root, is_call FROM call WHERE {where} ORDER BY piece, line", (value,))
        return [_Row(piece, place.path, line, how, name, target, root, bool(is_call)) for piece, line, how, name, target, root, is_call in rows for place in self.places.get(piece, ())]

    def _resolved(self, row: _Row) -> tuple[list[Place], bool]:
        named = self.named.get(row.name, [])
        if row.how == HERE:
            exact = [place for place in named if place.path == row.path and sign(place.name) == row.target]
            return exact, bool(exact)
        if row.how == BY_NAME:
            return named, False
        exact = [(place, before) for place in named for before, module in _modules(place.path) if sign(f"{module}.{place.name}") == row.target]
        if exact:
            return [place for place, _ in exact], _different(place for place, _ in exact) == 1 and _is_a_root(exact[0][1], row.path)
        return (named, False) if row.is_call and row.root in self.roots else ([], False)


def _different(places: Iterable[Place]) -> int:
    return len({(place.path, place.name) for place in places})


def _is_a_root(folder: str, path: str) -> bool:
    return not folder or path.startswith(f"{folder}/") or folder.rpartition("/")[2] in ROOTS


def _modules(path: str) -> Iterator[tuple[str, str]]:
    parts = path.removesuffix(".py").split("/")
    ends = parts[:-1] if parts[-1] == INSIDE_A_PACKAGE else parts
    yield from (("/".join(ends[:cut]), ".".join(ends[cut:])) for cut in range(len(ends)))
