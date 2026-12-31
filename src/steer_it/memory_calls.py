import ast
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

HERE, IMPORTED, BY_NAME = "defined in this file", "import", "same name"
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINED = (*FUNCTIONS, ast.ClassDef)
SCOPES = (*DEFINED, ast.Lambda)
OWN_OBJECT = frozenset(("cls", "self"))
BUILT_IN = frozenset(name for kind in (str, bytes, bytearray, list, tuple, dict, set, frozenset, int, float, complex, range, memoryview, type, BaseException, Path) for name in dir(kind))


@dataclass(frozen=True)
class Use:
    how: str
    target: str
    lines: tuple[int, ...]
    is_call: bool

    @property
    def line(self) -> int:
        return self.lines[0]

    @property
    def name(self) -> str:
        return self.target.rpartition(".")[2]


@dataclass(frozen=True)
class _Bound:
    how: str
    target: str
    lines: tuple[int, ...] = ()


@dataclass
class _Scope:
    above: _Scope | None
    is_class: bool = False
    inside: str = ""
    names: dict[str, _Bound | None] = field(default_factory=dict)
    moved: set[str] = field(default_factory=set)

    def bind(self, name: str, bound: _Bound | None) -> None:
        self.names[name] = bound if self.names.get(name, bound) == bound else None

    def find(self, name: str) -> tuple[bool, _Bound | None]:
        scope: _Scope | None = self
        while scope:
            if name in scope.names and name not in scope.moved and (scope is self or not scope.is_class):
                return True, scope.names[name]
            scope = scope.above
        return False, None


def uses(tree: ast.Module, path: str) -> list[Use]:
    found: list[tuple[ast.Name | ast.Attribute, bool, _Scope]] = []
    called: set[int] = set()
    moved: set[str] = set()
    has_star = False
    waiting: list[tuple[ast.AST, _Scope]] = [(tree, _Scope(None))]
    while waiting:
        node, scope = waiting.pop()
        if isinstance(node, (ast.Name, ast.Attribute)):
            if isinstance(node.ctx, ast.Load):
                found.append((node, id(node) in called, scope))
            elif isinstance(node, ast.Name):
                scope.bind(node.id, None)
            while isinstance(node, ast.Attribute):
                node = node.value
            if not isinstance(node, ast.Name):
                waiting.append((node, scope))
            continue
        if isinstance(node, ast.Call):
            called.add(id(node.func))
        elif isinstance(node, SCOPES):
            waiting += _opened(node, scope)
            continue
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            has_star = has_star or node.names[0].name == "*"
            for name, bound in _imported(node, path):
                scope.bind(name, bound)
            continue
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            moved.update(node.names)
            scope.moved.update(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            scope.bind(node.name, None)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            scope.bind(node.rest, None)
        waiting += ((child, scope) for child in _children(node))
    return list(dict.fromkeys(use for one in found for use in _use(*one, moved, has_star)))


def _opened(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda, scope: _Scope) -> Iterator[tuple[ast.AST, _Scope]]:
    within = _Scope(scope, isinstance(node, ast.ClassDef), scope.inside)
    if isinstance(node, DEFINED):
        within.inside = f"{scope.inside}{node.name}."
        scope.bind(node.name, _Bound(HERE, f"{scope.inside}{node.name}"))
        for one in node.type_params:
            within.bind(one.name, None)
    if not isinstance(node, ast.ClassDef):
        given = node.args
        for one in (*given.posonlyargs, *given.args, *given.kwonlyargs, given.vararg, given.kwarg):
            if one:
                within.bind(one.arg, None)
    body = node.body if isinstance(node.body, list) else [node.body]
    yield from ((child, within) for child in body)
    of_body = {id(child) for child in body}
    yield from ((child, scope) for child in _children(node) if id(child) not in of_body)


def _children(node: ast.AST) -> Iterator[ast.AST]:
    for name in node._fields:
        held = getattr(node, name, None)
        if isinstance(held, list):
            yield from (one for one in held if isinstance(one, ast.AST))
        elif isinstance(held, ast.AST) and held._fields:
            yield held


def _use(node: ast.Name | ast.Attribute, is_call: bool, scope: _Scope, moved: set[str], has_star: bool) -> Iterator[Use]:
    root, rest = _chain(node)
    if root in OWN_OBJECT:
        return
    lines = tuple(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    is_bound, bound = scope.find(root)
    if bound and root not in moved:
        if bound.how == HERE or bound.target.partition(".")[0] not in sys.stdlib_module_names:
            yield Use(bound.how, ".".join((bound.target, *rest)), tuple(dict.fromkeys((*lines, *bound.lines))), is_call)
    elif is_call and rest and rest[-1] not in BUILT_IN:
        yield Use(BY_NAME, rest[-1], lines, True)
    elif is_call and not rest and root and (is_bound or has_star) and root not in BUILT_IN:
        yield Use(BY_NAME, root, lines, True)


def _chain(node: ast.expr) -> tuple[str, list[str]]:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return node.id if isinstance(node, ast.Name) else "", parts[::-1]


def _imported(node: ast.Import | ast.ImportFrom, path: str) -> Iterator[tuple[str, _Bound]]:
    base = "" if isinstance(node, ast.Import) else ".".join(filter(None, (_package(path, node.level), node.module)))
    for one in node.names:
        lines = tuple(dict.fromkeys((node.lineno, one.lineno, one.end_lineno or one.lineno)))
        if isinstance(node, ast.ImportFrom):
            yield one.asname or one.name, _Bound(IMPORTED, f"{base}.{one.name}" if base else one.name, lines)
        elif one.asname:
            yield one.asname, _Bound(IMPORTED, one.name, lines)
        else:
            first = one.name.partition(".")[0]
            yield first, _Bound(IMPORTED, first, lines)


def _package(path: str, level: int) -> str:
    return ".".join(path.split("/")[:-level]) if level else ""
