import ast
import itertools
import os
import re
import unicodedata
import warnings
from collections.abc import Iterable, Iterator
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from multiprocessing import get_context
from pathlib import Path

from steer_it import memory_calls, memory_door
from steer_it.memory_calls import Use
from steer_it.memory_door import Known, Noted

PYTHON = ".py"
PROSE = frozenset((".md", ".rst", ".txt"))
ENDINGS = frozenset((".bash", ".c", ".cfg", ".cjs", ".cpp", ".cs", ".css", ".fish", ".go", ".h", ".html", ".ini", ".java", ".js", ".json", ".jsx", ".kt", ".lua", ".mjs", ".php", ".ps1", ".pyi", ".rb", ".rs", ".scss", ".sh", ".sql", ".svelte", ".swift", ".toml", ".ts", ".tsx", ".vue", ".yaml", ".yml", ".zsh", PYTHON)) | PROSE
WHOLE_NAMES = frozenset(("dockerfile", "justfile", "makefile"))
DATA_NAMES = frozenset(("npm-shrinkwrap.json", "package-lock.json", "packages.lock.json", "pnpm-lock.yaml"))
LARGEST, LONGEST_LINE, PASSAGE, MOST_OF_A_TEXT = 400_000, 5000, 600, 2400
FILE, FUNCTION, CLASS, TEXT = "file", "function", "class", "text"
DEFINED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
LINE_END = re.compile(r"\r\n|\r|\n")
HEADING = re.compile(r"#{1,6}\s")
VALUE_FOLLOWS = (":", "=", "\\")
GOES_ON = (*VALUE_FOLLOWS, ",", "(")
INSIDE_A_NAME = re.compile(r"[_.]+|(?<=[a-z\d])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
NO_UTF8 = re.compile(r"[\udc80-\udcff]")
ACROSS, WORDS_ACROSS = 3, 8
MOST_PROCESSES, WORTH_A_POOL, LOW_PRIORITY = 8, 40, 10


@dataclass(frozen=True)
class Piece:
    kind: str
    name: str
    first: int
    lines: tuple[str, ...]
    is_whole: bool = True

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
    is_whole: bool


@dataclass(frozen=True)
class Checked:
    path: str
    pieces: tuple[Kept, ...]
    left_out: int
    needs: tuple[str, ...] = ()
    calls: tuple[tuple[int, Use], ...] = ()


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


def denied_in(text: str, known: Known) -> bool:
    return bool(known.denied) and memory_door.denied_in(f"{text}\n{_apart(text)}", known)


def passes(text: str, known: Known) -> bool:
    return _Judge(memory_door.noted(known), False).passes(text)


def check(path: str, data: bytes, known: Known) -> Checked:
    judge = _Judge(memory_door.noted(known), os.path.splitext(path)[1].lower() not in PROSE)
    if not judge.passes(path):
        return Checked("", (), 1)
    text = data.decode("utf-8-sig", errors="surrogateescape")
    found, uses = _parsed(path, text)
    titles = [judge.title(path, piece.name) for piece in found]
    lines = judge.apart([judge.fitting(title, piece.lines if title != path or not piece.name else _without(piece)) for title, piece in zip(titles, found)], titles, [piece.first for piece in found])
    empty = {number for piece in found for number, line in enumerate(piece.lines, piece.first) if not line.strip()}
    kept, places, left_out = [], {}, sum(1 for line in LINE_END.split(text) if NO_UTF8.search(line))
    for piece, title, held in zip(found, titles, lines):
        name = piece.name if title != path else ""
        less = sum(1 for line, still in zip(piece.lines, held) if line != still)
        left_out += less + (name != piece.name)
        if name or any(held):
            places |= {line: len(kept) for line, still in enumerate(held, piece.first) if still}
            kept.append(Kept(piece.kind, name, piece.first, piece.last, title, "\n".join(held), piece.is_whole and not less))
    return Checked(path, tuple(kept), left_out, tuple(sorted(_used_in(path, kept, judge.needs) if left_out else judge.needs)), tuple(_calls([use for use in uses if not denied_in(use.target, known)], places, empty, {piece.name for piece in kept})))


def _calls(uses: list[Use], places: dict[int, int], empty: set[int], names: set[str]) -> Iterator[tuple[int, Use]]:
    first = {}
    for use in sorted(uses, key=lambda use: (not use.is_call, use.line)):
        is_told = use.how != memory_calls.HERE or use.target in names
        if not is_told:
            use = replace(use, how=memory_calls.BY_NAME, target=use.name)
        if (is_told or use.is_call) and use.line in places and all(line in places or line in empty for line in use.lines):
            first.setdefault((places[use.line], use.how, use.target), use)
    yield from ((piece, use) for (piece, _, _), use in first.items())


def _used_in(path: str, kept: list[Kept], needs: set[str]) -> set[str]:
    text = unicodedata.normalize("NFKC", "\n".join((path, *(f"{one.title}\n{one.text}" for one in kept)))).lower()
    return {need for need in needs if (word := need.partition(" ")[2].lower()) in text or need.startswith(memory_door.A_WORD) and word[:-1] in text}


def _without(piece: Piece) -> tuple[str, ...]:
    own = piece.name.rpartition(".")[2]
    return tuple("" if own in line else line for line in piece.lines)


@dataclass(frozen=True)
class _Judge:
    known: Noted
    by_line: bool
    needs: set[str] = field(default_factory=set)
    judged: dict[str, bool] = field(default_factory=dict)

    def passes(self, text: str) -> bool:
        if text not in self.judged:
            self.judged[text] = self._passes(text)
        return self.judged[text]

    def _passes(self, text: str) -> bool:
        self.known.used.clear()
        verdict = memory_door.judge(text, self.known)
        if verdict.refused or verdict.doubts or memory_door.own_in(_apart(text), self.known):
            return False
        self.needs.update(self.known.used)
        return True

    def title(self, path: str, name: str) -> str:
        title = " ".join(dict.fromkeys((path, name, _apart(name)))) if name else path
        return title if title == path or self.passes(title) else path

    def fitting(self, before: str, lines: tuple[str, ...]) -> tuple[str, ...]:
        if not any(lines) or self.passes("\n".join((before, *lines))):
            return lines
        nothing = ("",) * len(lines)
        if not self.by_line:
            return nothing
        kept = self._halved(before, tuple(line if not line or self.passes(line) else "" for line in lines))
        return kept if any(kept) and self.passes("\n".join((before, *kept))) else nothing

    def _halved(self, before: str, lines: tuple[str, ...]) -> tuple[str, ...]:
        if not any(lines) or self.passes("\n".join((before, *lines))):
            return lines
        if len(lines) == 1:
            return ("",)
        half = len(lines) // 2
        begin = self._halved(before, lines[:half])
        return begin + self._halved("\n".join((before, *begin)), lines[half:])

    def apart(self, texts: list[tuple[str, ...]], titles: list[str], firsts: list[int]) -> list[tuple[str, ...]]:
        while True:
            held = [list(lines) for lines in texts]
            order = sorted((first + number, piece, number) for piece, (first, lines) in enumerate(zip(firsts, texts)) for number, line in enumerate(lines) if line)
            for at in range(1, len(order)):
                if order[at - 1][1] != order[at][1]:
                    self._across(held, _near(texts, order[max(0, at - ACROSS) : at][::-1])[::-1] + _near(texts, order[at : at + ACROSS]))
            changed = [piece for piece, lines in enumerate(texts) if tuple(held[piece]) != lines]
            if not changed:
                return texts
            for piece in changed:
                texts[piece] = self.fitting(titles[piece], tuple(held[piece]))

    def _across(self, held: list[list[str]], near: list[tuple[int, int, int]]) -> None:
        lines = tuple(held[piece][number] for _, piece, number in near)
        if (kept := self.fitting("", lines)) == lines:
            return
        for (_, piece, number), line in zip(near, kept):
            if self.by_line:
                held[piece][number] = line
            else:
                held[piece][:] = [""] * len(held[piece])


def _near(texts: list[tuple[str, ...]], places: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    words = 0
    for count, (_, piece, number) in enumerate(places, 1):
        words += len(texts[piece][number].split())
        if words >= WORDS_ACROSS:
            return places[:count]
    return places


def _apart(text: str) -> str:
    return INSIDE_A_NAME.sub(" ", text)


def pieces(path: str, text: str) -> list[Piece]:
    return _parsed(path, text)[0]


def _parsed(path: str, text: str) -> tuple[list[Piece], list[Use]]:
    lines = ["" if len(line) > LONGEST_LINE or NO_UTF8.search(line) else line.rstrip() for line in LINE_END.split(text)]
    if text.endswith(("\r", "\n")) or not text:
        lines.pop()
    if path.lower().endswith(PYTHON):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(NO_UTF8.sub("?", text))
            return list(_of_python(tree, lines)), memory_calls.uses(tree, path)
        except SyntaxError, ValueError, RecursionError, MemoryError:
            pass
    return list(_of_text(lines)), []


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
        mine = range(first, last + 1)
        yield Piece(kind, name, first, tuple(lines[line - 1] if owner[line] == number else "" for line in mine), all(owner[line] == number for line in mine))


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
    return (Path(__file__), Path(memory_calls.__file__), *memory_door.sources())
