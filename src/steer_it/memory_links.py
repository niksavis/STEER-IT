import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it.memory_calls import BY_NAME, DEFINED, HERE, OF_THE_FILE
from steer_it.memory_code import FILE
from steer_it.memory_index import Opened, sign

ROOT, INSIDE_A_PACKAGE = "src", "__init__"
INIT = f"{INSIDE_A_PACKAGE}.py"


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
    def __init__(self, opened: Opened, top: Path) -> None:
        self.base, self.top = opened.base, top
        self.given: dict[str, tuple[set[str], set[str]] | None] = {}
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
        self.held = opened.held
        self.modules: dict[int, list[tuple[Place, str, str]]] = {}
        for path in opened.held:
            for before, module in _modules(path):
                self.modules.setdefault(sign(module), []).append((self.file(path), before, module))
        self.roots = {sign(part) for path in opened.held for part in path.removesuffix(".py").split("/")}

    def file(self, path: str) -> Place:
        return Place(0, self.held[path], path, FILE, "", 1, 1)

    def callers(self, wanted: Iterable[Place]) -> list[Link]:
        return list(self._callers({(place.path, place.name) for place in wanted}, {sign(place.last_name or next((module.rpartition(".")[2] for _, module in _modules(place.path)), "")) for place in wanted}))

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
        if row.how == OF_THE_FILE:
            return self._only_one([one for one in self.modules.get(row.target, []) if one[0].path != row.path], row.path)
        named = self.named.get(row.name, [])
        if row.how == HERE:
            exact = [place for place in named if place.path == row.path and sign(place.name) == row.target]
            return exact, bool(exact)
        if row.how == BY_NAME:
            return named, False
        named = [place for place in named if place.path != row.path]
        exact = [(place, before, module) for place in named for before, module in _modules(place.path) if sign(f"{module}.{place.name}") == row.target]
        if exact:
            return self._only_one(exact, row.path)
        return (named, False) if row.is_call and row.root in self.roots else ([], False)

    def _only_one(self, exact: list[tuple[Place, str, str]], caller: str) -> tuple[list[Place], bool]:
        places = [place for place, _, _ in exact]
        return places, _different(places) == 1 and any(self._is_the_one(*one, caller) for one in exact)

    def _is_the_one(self, place: Place, before: str, module: str, caller: str) -> bool:
        if len({other.path for other, _, _ in self.modules.get(sign(module), [])}) != 1 or not self._is_a_root(before, caller):
            return False
        is_alone = "." not in module and place.path.rpartition("/")[2] != INIT
        if is_alone and (caller.rpartition("/")[0] != before or _under(before, INIT) in self.held):
            return False
        parts = module.split(".")
        packages = ((_under(before, *parts[:cut], INIT), parts[cut]) for cut in range(1, len(parts)))
        return not any(path in self.held and self._can_differ(path, name, False) for path, name in packages) and not (place.name and self._can_differ(place.path, place.name.partition(".")[0], True))

    def _is_a_root(self, folder: str, caller: str) -> bool:
        parts = folder.split("/")
        return not folder or parts[-1] == ROOT and ROOT not in parts[:-1] and caller.startswith("".join(f"{part}/" for part in parts[:-1])) and not any(_under(*parts[:cut], INIT) in self.held for cut in range(len(parts) + 1))

    def _can_differ(self, path: str, name: str, is_defined: bool) -> bool:
        if path not in self.given:
            self.given[path] = _given(self.top / path)
        given = self.given[path]
        return given is None or name in given[0] or not is_defined and name in given[1]


def _under(*parts: str) -> str:
    return "/".join(filter(None, parts))


def _given(file: Path) -> tuple[set[str], set[str]] | None:
    try:
        waiting: list[ast.AST] = [ast.parse(file.read_bytes())]
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    given, defined = set(), set()
    while waiting:
        node = waiting.pop()
        if isinstance(node, DEFINED):
            defined.add(node.name)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            given.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            is_own = isinstance(node, ast.ImportFrom) and node.level == 1 and not node.module
            given.update((one.asname or one.name).partition(".")[0] for one in node.names if not is_own or one.asname not in (None, one.name))
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            given.add(node.name)
        waiting += ast.iter_child_nodes(node)
    return None if "*" in given or "__getattr__" in defined else (given, defined)


def _different(places: Iterable[Place]) -> int:
    return len({(place.path, place.name) for place in places})


def _modules(path: str) -> Iterator[tuple[str, str]]:
    if not path.endswith(".py"):
        return
    parts = path.removesuffix(".py").split("/")
    ends = parts[:-1] if parts[-1] == INSIDE_A_PACKAGE else parts
    yield from (("/".join(ends[:cut]), ".".join(ends[cut:])) for cut in range(len(ends)))
