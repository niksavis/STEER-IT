import ast
import itertools
import os
import re
import warnings
from collections.abc import Iterable, Iterator
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

from steer_it import memory_door
from steer_it.memory_door import Known

PYTHON = ".py"
PROSE = frozenset((".md", ".rst", ".txt"))
ENDINGS = frozenset((".bash", ".c", ".cfg", ".cjs", ".cpp", ".cs", ".css", ".fish", ".go", ".h", ".html", ".ini", ".java", ".js", ".json", ".jsx", ".kt", ".lua", ".mjs", ".php", ".ps1", ".pyi", ".rb", ".rs", ".scss", ".sh", ".sql", ".svelte", ".swift", ".toml", ".ts", ".tsx", ".vue", ".yaml", ".yml", ".zsh", PYTHON)) | PROSE
WHOLE_NAMES = frozenset(("dockerfile", "justfile", "makefile"))
DATA_NAMES = frozenset(("npm-shrinkwrap.json", "package-lock.json"))
LARGEST, LONGEST_LINE, PASSAGE, MOST_OF_A_TEXT = 400_000, 5000, 600, 2400
FILE, FUNCTION, CLASS, TEXT = "file", "function", "class", "text"
DEFINED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
LINE_END = re.compile(r"\r\n|\r|\n")
HEADING = re.compile(r"#{1,6}\s")
VALUE_FOLLOWS = (":", "=", "\\")
GOES_ON = (*VALUE_FOLLOWS, ",", "(")
INSIDE_A_NAME = re.compile(r"[_.]+|(?<=[a-z\d])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
MOST_PROCESSES, WORTH_A_POOL, LOW_PRIORITY = 8, 40, 10


@dataclass(frozen=True)
class Piece:
    kind: str
    name: str
    first: int
    lines: tuple[str, ...]

    @property
    def last(self) -> int:
        return self.first + len(self.lines) - 1


@dataclass(frozen=True)
class Kept:
    kind: str
    name: str
    first: int
    last: int
    title: str
    text: str


@dataclass(frozen=True)
class Checked:
    path: str
    pieces: tuple[Kept, ...]
    left_out: int


def is_read(path: str, size: int) -> bool:
    name = path.rpartition("/")[2].lower()
    return size <= LARGEST and name not in DATA_NAMES and (os.path.splitext(name)[1] in ENDINGS or name in WHOLE_NAMES)


def check_all(files: list[tuple[str, bytes]], known: Known) -> Iterator[Checked]:
    processes, done = min(MOST_PROCESSES, (os.process_cpu_count() or 1) // 2), 0
    if len(files) >= WORTH_A_POOL and processes > 1:
        try:
            for one in _in_a_pool(files, known, processes):
                yield one
                done += 1
        except BrokenExecutor, OSError:
            pass
    yield from (check(path, data, known) for path, data in files[done:])


def _in_a_pool(files: list[tuple[str, bytes]], known: Known, processes: int) -> Iterator[Checked]:
    pool = ProcessPoolExecutor(processes, mp_context=get_context("forkserver"), initializer=_begin, initargs=(known,))
    try:
        yield from pool.map(_check_here, files, chunksize=4)
    finally:
        pool.shutdown(cancel_futures=True)


_shared: list[Known] = []


def _begin(known: Known) -> None:
    os.nice(LOW_PRIORITY)
    _shared[:] = [known]


def _check_here(file: tuple[str, bytes]) -> Checked:
    return check(*file, _shared[0])


def check(path: str, data: bytes, known: Known) -> Checked:
    if not passes(path, known):
        return Checked("", (), 1)
    kept, left_out, by_line = [], 0, os.path.splitext(path)[1].lower() not in PROSE
    for piece in pieces(path, data):
        title = " ".join(dict.fromkeys((path, piece.name, _apart(piece.name)))) if piece.name else path
        name = piece.name if title == path or passes(title, known) else ""
        title = title if name else path
        lines = _fitting(title, piece.lines, known, by_line)
        left_out += sum(1 for line, held in zip(piece.lines, lines) if line != held) + (name != piece.name)
        if name or any(lines):
            kept.append(Kept(piece.kind, name, piece.first, piece.last, title, "\n".join(lines)))
    return Checked(path, tuple(kept), left_out)


def passes(text: str, known: Known) -> bool:
    verdict = memory_door.judge(text, known)
    return not verdict.refused and not verdict.doubts and not memory_door.own_in(_apart(text), known)


def _apart(text: str) -> str:
    return INSIDE_A_NAME.sub(" ", text)


def _fitting(before: str, lines: tuple[str, ...], known: Known, by_line: bool) -> tuple[str, ...]:
    if not any(lines) or passes("\n".join((before, *lines)), known):
        return lines
    if not by_line:
        return ("",) * len(lines)
    alone = tuple(line if not line or passes(line, known) else "" for line in lines)
    return _halved(before, alone, known)


def _halved(before: str, lines: tuple[str, ...], known: Known) -> tuple[str, ...]:
    if not any(lines) or passes("\n".join((before, *lines)), known):
        return lines
    if len(lines) == 1:
        return ("",)
    half = len(lines) // 2
    begin = _halved(before, lines[:half], known)
    return begin + _halved("\n".join((before, *begin)), lines[half:], known)


def pieces(path: str, data: bytes) -> list[Piece]:
    text = data.decode("utf-8-sig", errors="replace")
    lines = ["" if len(line) > LONGEST_LINE else line.rstrip() for line in LINE_END.split(text)]
    if path.lower().endswith(PYTHON):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(text)
            return list(_of_python(tree, lines))
        except SyntaxError, ValueError, RecursionError, MemoryError:
            pass
    return list(_of_text(lines))


def _of_python(tree: ast.Module, lines: list[str]) -> Iterator[Piece]:
    found = [(FILE, "", 1, len(lines))]
    owner = [0] * (len(lines) + 1)
    waiting = [(tree, "")]
    for node, inside in waiting:
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, DEFINED):
                waiting.append((child, inside))
                continue
            first = min([child.lineno, *(mark.lineno for mark in child.decorator_list)])
            last = child.end_lineno or first
            owner[first : last + 1] = [len(found)] * (last + 1 - first)
            found.append((CLASS if isinstance(child, ast.ClassDef) else FUNCTION, f"{inside}{child.name}", first, last))
            waiting.append((child, f"{inside}{child.name}."))
    for number, (kind, name, first, last) in enumerate(found):
        yield Piece(kind, name, first, tuple(lines[line - 1] if owner[line] == number else "" for line in range(first, last + 1)))


def _of_text(lines: list[str]) -> Iterator[Piece]:
    first, held, size, before = 1, [], 0, ""
    for number, line in enumerate(lines, 1):
        if held and (size + len(line) >= PASSAGE or HEADING.match(line)) and not before.endswith(GOES_ON if size < MOST_OF_A_TEXT else VALUE_FOLLOWS):
            yield from _passage(first, held)
            first, held, size = number, [], 0
        held.append(line)
        size += len(line)
        before = line or before
    yield from _passage(first, held)


def _passage(first: int, lines: list[str]) -> Iterable[Piece]:
    begin = sum(1 for _ in itertools.takewhile(lambda line: not line, lines))
    end = len(lines) - sum(1 for _ in itertools.takewhile(lambda line: not line, reversed(lines)))
    return [Piece(TEXT, "", first + begin, tuple(lines[begin:end]))] if begin < end else []


def sources() -> tuple[Path, ...]:
    return (Path(__file__), *memory_door.sources())
