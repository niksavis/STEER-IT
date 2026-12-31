import contextlib
import fcntl
import hashlib
import os
import sqlite3
import stat
import sys
import time
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from steer_it import bundle, facts, memory_code, memory_door, repository
from steer_it.memory_code import Checked
from steer_it.memory_door import Known
from steer_it.memory_place import NotThere, Project
from steer_it.session import SourceError, state_folder

CODE = "code"
NAME, LOCK = "code.sqlite", "code.lock"
LAYOUT = 1
MOST_FILES, MOST_HITS, BATCH = 5000, 60, 100
WAIT_SECONDS, BUSY_SECONDS, STILL_WARM = 60, 5, 50_000_000
OUT_OF_ORDER = frozenset((sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PERM))
BEGIN, END = "\x02", "\x03"
TITLE_WEIGHT, TESTS, IN_A_DOT_FOLDER, PROSE = 4.0, 0.5, 0.6, 0.8
IRREGULAR = {
    "began": "begin", "begun": "begin", "broken": "break", "brought": "bring", "built": "build", "chosen": "choose", "chose": "choose", "drawn": "draw", "drew": "draw", "fell": "fall", "found": "find", "given": "give", "gave": "give",
    "gone": "go", "held": "hold", "hidden": "hide", "kept": "keep", "known": "know", "left": "leave", "lost": "lose", "made": "make", "ran": "run", "sent": "send", "shown": "show", "spent": "spend", "spoken": "speak",
    "stood": "stand", "taken": "take", "took": "take", "thrown": "throw", "told": "tell", "typed": "type", "went": "go", "woken": "wake", "written": "write", "wrote": "write",
}
IN_USE = "another session reads the files of this project for the code index now, so files that changed can be missing. Ask again in a minute"
NO_INDEX = "the code of this project is not in the index yet. Codex and Copilot only read the index: ask once from Claude Code or from a terminal"
OLD_INDEX = "the code index was made by another version of STEER-IT. Codex and Copilot only read it: ask once from Claude Code or from a terminal"
TABLES = (
    "CREATE TABLE made (rules TEXT NOT NULL, own TEXT NOT NULL)",
    "CREATE TABLE content (id INTEGER PRIMARY KEY, name BLOB NOT NULL UNIQUE, is_shown INTEGER NOT NULL, left_out INTEGER NOT NULL, again TEXT NOT NULL)",
    "CREATE TABLE place (checkout TEXT NOT NULL, path TEXT, content INTEGER NOT NULL, mark TEXT NOT NULL)",
    "CREATE INDEX place_checkout ON place (checkout)",
    "CREATE INDEX place_content ON place (content)",
    "CREATE TABLE piece (id INTEGER PRIMARY KEY, content INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, first INTEGER NOT NULL, last INTEGER NOT NULL)",
    "CREATE INDEX piece_content ON piece (content)",
    "CREATE VIRTUAL TABLE words USING fts5(title, text, tokenize = 'porter unicode61')",
    "INSERT INTO words (words, rank) VALUES ('secure-delete', 1)",
)


@dataclass(frozen=True)
class Found:
    path: str
    kind: str
    name: str
    first: int
    last: int
    text: str
    missing: tuple[str, ...]
    rank: float

    @property
    def plain(self) -> str:
        return self.text.replace(BEGIN, "").replace(END, "")


@dataclass(frozen=True)
class Answer:
    hits: list[Found]
    files: int
    left_out: int
    not_read: int
    unsure: str


@dataclass(frozen=True)
class _File:
    path: str
    place: Path
    mark: str


@dataclass
class _Looked:
    held: dict[str, int]
    hidden: list[int]
    moved: list[tuple[_File, int]]
    new: list[tuple[_File, bytes]]
    left_out: int = 0


def ask(project: Project, wanted: list[str], closed: bool) -> Answer:
    folder = facts.path(project.entries).parent
    files, not_read = _tracked(project.top)
    unsure = "" if closed else _renewed(folder, project, files)
    try:
        try:
            hits, looked = _searched(folder, project, files, wanted, closed)
        except sqlite3.Error as error:
            if closed or unsure or _is_only_now(error):
                raise
            unsure = _renewed(folder, project, files, damaged=True)
            hits, looked = _searched(folder, project, files, wanted, closed)
    except sqlite3.Error as error:
        raise SourceError(unsure or _why(error)) from None
    except NotThere:
        if unsure:
            raise SourceError(unsure) from None
        raise
    if closed and looked.new:
        unsure = f"{len(looked.new)} files changed after the index was made, and Codex and Copilot only read it. Search these files another way"
    known = Known(denied=memory_door.denied(project.top))
    shown = [hit for hit in hits if not memory_door.denied_in(f"{hit.path}\n{hit.name}\n{hit.plain}", known)]
    left_out = looked.left_out + len(hits) - len(shown)
    return Answer(_without_copies(shown), len(looked.held) + len(looked.moved), left_out, not_read, unsure)


def _without_copies(hits: list[Found]) -> list[Found]:
    first = {}
    for hit in hits:
        first.setdefault((hit.name, hit.plain), hit)
    return list(first.values())


def _searched(folder: Path, project: Project, files: list[_File], wanted: list[str], closed: bool) -> tuple[list[Found], _Looked]:
    with closing(_opened(folder, reads=True)) as base:
        if closed and base.execute("SELECT rules FROM made").fetchone() != (_rules(),):
            raise NotThere(OLD_INDEX)
        looked = _looked(base, project.top, files, "")
        if closed and looked.new and not looked.held and not looked.moved:
            raise NotThere(NO_INDEX)
        held = looked.held | {file.path: content for file, content in looked.moved}
        looked.left_out = _left_out(base, {*held.values(), *looked.hidden})
        return _hits(base, held, wanted), looked


def phrase(words: Iterable[str], joint: str = " OR ") -> str:
    return joint.join("(" + " OR ".join(f'"{form}"' for form in _forms(storable(word).replace('"', '""'))) + ")" for word in words)


def _forms(word: str) -> list[str]:
    return [word, *IRREGULAR.get(word.lower().strip("?!.,;:"), "").split()]


def storable(text: str) -> str:
    return text.encode(errors="replace").decode()


def _why(error: sqlite3.Error) -> str:
    code = getattr(error, "sqlite_errorcode", 0) & 0xFF
    return "the disk is full, so the code index cannot be written" if code == sqlite3.SQLITE_FULL else "the code index cannot be read now. Ask again"


def _tracked(top: Path) -> tuple[list[_File], int]:
    paths = []
    for line in memory_door.git(top, "ls-files", "-s"):
        mode, _, path = line.partition("\t")
        if mode.startswith("100") and path and not path.startswith('"') and not _is_private(path):
            paths.append(path)
    real, straight, found = os.path.realpath(top), {}, []
    for path in dict.fromkeys(paths):
        parent = os.path.dirname(path)
        if parent not in straight:
            straight[parent] = os.path.realpath(os.path.join(real, parent)) == os.path.normpath(os.path.join(real, parent))
        with contextlib.suppress(OSError):
            seen = os.lstat(os.path.join(real, path))
            if straight[parent] and stat.S_ISREG(seen.st_mode) and memory_code.is_read(path, seen.st_size):
                found.append(_File(path, Path(real, path), _mark(seen)))
    return found[:MOST_FILES], max(0, len(found) - MOST_FILES)


def _is_private(path: str) -> bool:
    parts = path.split("/")
    return bool({*parts} & {*repository.PRIVATE}) or parts[-1].startswith(".env") or parts[-1] == memory_door.LOCAL or path.startswith(f"{bundle.LEDGER}/")


def _mark(seen: os.stat_result) -> str:
    return f"{seen.st_dev} {seen.st_ino} {seen.st_size} {seen.st_mtime_ns} {seen.st_ctime_ns}"


def _checkout(top: Path) -> str:
    seen = os.stat(top)
    return f"{seen.st_dev} {seen.st_ino}"


def _is_only_now(error: sqlite3.Error) -> bool:
    return getattr(error, "sqlite_errorcode", 0) & 0xFF in OUT_OF_ORDER


def _renewed(folder: Path, project: Project, files: list[_File], damaged: bool = False) -> str:
    try:
        for place in (state_folder() / folder.parent.name, folder):
            place.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _alone(folder) as mine:
            if not mine:
                return IN_USE
            if damaged:
                _remove(folder)
            try:
                _renew(folder, project, files)
            except sqlite3.Error as error:
                if _is_only_now(error):
                    raise
                _remove(folder)
                _renew(folder, project, files)
    except sqlite3.Error as error:
        raise SourceError(_why(error)) from None
    except OSError as error:
        raise SourceError(f"the code index cannot be written: {error.strerror or type(error).__name__}") from None
    return ""


@contextlib.contextmanager
def _alone(folder: Path) -> Iterator[bool]:
    with open(folder / LOCK, "a", opener=facts._regular) as file:
        end = time.monotonic() + WAIT_SECONDS
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() > end:
                    yield False
                    return
                time.sleep(0.05)
            else:
                yield True
                return


def _remove(folder: Path) -> None:
    for name in (NAME, f"{NAME}-journal"):
        (folder / name).unlink(missing_ok=True)


def _opened(folder: Path, reads: bool = False) -> sqlite3.Connection:
    place = folder / NAME
    if reads:
        if not place.is_file():
            raise NotThere(NO_INDEX)
        base = sqlite3.connect(f"{place.absolute().as_uri()}?mode=ro", uri=True, timeout=BUSY_SECONDS, isolation_level=None)
    else:
        os.close(facts._regular(str(place), os.O_RDWR | os.O_CREAT))
        base = sqlite3.connect(place, timeout=BUSY_SECONDS, isolation_level=None)
    try:
        base.execute("PRAGMA temp_store = MEMORY")
        if reads and base.execute("PRAGMA user_version").fetchone() != (LAYOUT,):
            raise NotThere(OLD_INDEX)
        if not reads:
            for setting in ("secure_delete = ON", "journal_mode = DELETE", "synchronous = NORMAL"):
                base.execute(f"PRAGMA {setting}")
    except BaseException:
        base.close()
        raise
    return base


def _rules() -> str:
    found = hashlib.blake2b(digest_size=16)
    for place in memory_code.sources():
        found.update(place.read_bytes())
    return found.hexdigest()


def _made(project: Project) -> tuple[str, str]:
    return _rules(), hashlib.blake2b(memory_door.private_words(project.top), digest_size=16).hexdigest()


def dropped_when_old(project: Project) -> str:
    folder = facts.path(project.entries).parent
    if not (folder / NAME).is_file():
        return ""
    try:
        with _alone(folder) as mine:
            if not mine:
                return f"{CODE}: not checked, {IN_USE}"
            try:
                with closing(_opened(folder, reads=True)) as base:
                    if base.execute("SELECT rules, own FROM made").fetchone() == _made(project):
                        return ""
            except (NotThere, sqlite3.Error) as error:
                if isinstance(error, sqlite3.Error) and _is_only_now(error):
                    return f"{CODE}: not checked, {_why(error)}"
            _remove(folder)
    except OSError as error:
        return f"{CODE}: not checked, {error.strerror or type(error).__name__}"
    return f"{CODE}: the index was made before the last change of the rules or the denied words, so it is deleted. The next steer memory ask makes it again"


def _renew(folder: Path, project: Project, files: list[_File]) -> None:
    made = _made(project)
    base = _opened(folder)
    try:
        if base.execute("PRAGMA user_version").fetchone() != (LAYOUT,) or base.execute("SELECT rules, own FROM made").fetchone() != made:
            base.close()
            _remove(folder)
            base = _opened(folder)
            with _written(base):
                for table in TABLES:
                    base.execute(table)
                base.execute("INSERT INTO made VALUES (?, ?)", made)
                base.execute(f"PRAGMA user_version = {LAYOUT}")
        _fill(base, project, files)
    finally:
        base.close()


@contextlib.contextmanager
def _written(base: sqlite3.Connection) -> Iterator[None]:
    base.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if base.in_transaction:
            base.execute("ROLLBACK")
        raise
    base.execute("COMMIT")


def _fill(base: sqlite3.Connection, project: Project, files: list[_File]) -> None:
    here, [head] = _checkout(project.top), memory_door.git(project.top, "rev-parse", "HEAD")
    looked = _looked(base, project.top, files, head)
    gone = _gone(base, project.top, here, files)
    if looked.moved or gone:
        with _written(base):
            base.executemany("DELETE FROM place WHERE rowid = ?", gone)
            for file, content in looked.moved:
                _put(base, here, file, content)
    checked = _checked(project, looked.new)
    changed = {*memory_door.git(project.top, "diff-index", "--name-only", "HEAD")} if looked.new else set()
    while batch := [next(checked, None) for _ in range(BATCH)]:
        if not (batch := [one for one in batch if one]):
            break
        with _written(base):
            for file, data, one in batch:
                _put(base, here, file, _content(base, _named(file.path, data), one, head if one.left_out and file.path in changed else ""))
    unused = base.execute("SELECT id FROM content WHERE id NOT IN (SELECT content FROM place)").fetchall()
    if unused:
        with _written(base):
            for (content,) in unused:
                _forget(base, content)
                base.execute("DELETE FROM content WHERE id = ?", (content,))


def _checked(project: Project, new: list[tuple[_File, bytes]]) -> Iterator[tuple[_File, bytes, Checked]]:
    if not new:
        return
    if len(new) >= memory_code.WORTH_A_POOL:
        print(f"steer: the code index reads {len(new)} files of {project.name} now. The first time can take half a minute, later questions read only what changed", file=sys.stderr, flush=True)
    known = memory_door.known(project.top)
    for (file, data), one in zip(new, memory_code.check_all([(file.path, data) for file, data in new], known)):
        yield file, data, one


def _looked(base: sqlite3.Connection, top: Path, files: list[_File], head: str) -> _Looked:
    rows = base.execute("SELECT place.path, place.mark, place.content, content.again FROM place JOIN content ON content.id = place.content WHERE place.checkout = ?", (_checkout(top),)).fetchall()
    fresh = [row for row in rows if not head or row[3] in ("", head)]
    named = {path: (mark, content) for path, mark, content, _ in fresh if path is not None}
    hidden = {mark: content for path, mark, content, _ in fresh if path is None}
    again = {content for *_, content, said in rows if head and said not in ("", head)}
    looked = _Looked({}, [], [], [])
    for file in files:
        if named.get(file.path, ("",))[0] == file.mark:
            looked.held[file.path] = named[file.path][1]
        elif file.mark in hidden:
            looked.hidden.append(hidden[file.mark])
        elif (read := _read(file)) is not None:
            data, mark = read
            file = _File(file.path, file.place, mark)
            row = base.execute("SELECT id FROM content WHERE name = ?", (_named(file.path, data),)).fetchone()
            if row and row[0] not in again:
                looked.moved.append((file, row[0]))
            else:
                looked.new.append((file, data))
    return looked


def _read(file: _File) -> tuple[bytes, str] | None:
    try:
        with open(os.open(file.place, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC), "rb") as opened:
            before = os.fstat(opened.fileno())
            if not stat.S_ISREG(before.st_mode):
                return None
            data = opened.read(memory_code.LARGEST + 1)
            after = os.fstat(opened.fileno())
    except OSError:
        return None
    settled = _mark(before) == _mark(after) and time.time_ns() - max(after.st_mtime_ns, after.st_ctime_ns) > STILL_WARM
    return (data, _mark(after) if settled else "") if len(data) <= memory_code.LARGEST else None


def _named(path: str, data: bytes) -> bytes:
    return hashlib.blake2b(path.encode(errors="surrogateescape") + b"\0" + data, digest_size=20).digest()


def _content(base: sqlite3.Connection, name: bytes, one: Checked, again: str) -> int:
    row = base.execute("SELECT id FROM content WHERE name = ?", (name,)).fetchone()
    if row:
        content = row[0]
        _forget(base, content)
        base.execute("UPDATE content SET is_shown = ?, left_out = ?, again = ? WHERE id = ?", (bool(one.path), one.left_out, again, content))
    else:
        content = base.execute("INSERT INTO content (name, is_shown, left_out, again) VALUES (?, ?, ?, ?)", (name, bool(one.path), one.left_out, again)).lastrowid
    for piece in one.pieces:
        number = base.execute("INSERT INTO piece (content, kind, name, first, last) VALUES (?, ?, ?, ?, ?)", (content, piece.kind, piece.name, piece.first, piece.last)).lastrowid
        base.execute("INSERT INTO words (rowid, title, text) VALUES (?, ?, ?)", (number, piece.title, piece.text))
    return content


def _forget(base: sqlite3.Connection, content: int) -> None:
    base.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM piece WHERE content = ?)", (content,))
    base.execute("DELETE FROM piece WHERE content = ?", (content,))


def _put(base: sqlite3.Connection, here: str, file: _File, content: int) -> None:
    [is_shown] = base.execute("SELECT is_shown FROM content WHERE id = ?", (content,)).fetchone()
    base.execute("DELETE FROM place WHERE checkout = ? AND path = ?", (here, file.path))
    if not is_shown:
        base.execute("UPDATE place SET path = NULL WHERE content = ?", (content,))
    base.execute("INSERT INTO place VALUES (?, ?, ?, ?)", (here, file.path if is_shown else None, content, file.mark))


def _gone(base: sqlite3.Connection, top: Path, here: str, files: Iterable[_File]) -> list[tuple[int]]:
    paths, marks, checkouts = {file.path for file in files}, {file.mark for file in files}, {here}
    for line in memory_door.git(top, "worktree", "list", "--porcelain"):
        if line.startswith("worktree "):
            with contextlib.suppress(OSError):
                checkouts.add(_checkout(Path(line.removeprefix("worktree "))))
    rows = base.execute("SELECT rowid, checkout, path, mark FROM place").fetchall()
    return [(row,) for row, checkout, path, mark in rows if checkout not in checkouts or checkout == here and (mark not in marks if path is None else path not in paths)]


def _left_out(base: sqlite3.Connection, contents: Iterable[int]) -> int:
    held = dict(base.execute("SELECT id, left_out FROM content WHERE left_out > 0"))
    return sum(held.get(content, 0) for content in contents)


def _hits(base: sqlite3.Connection, held: dict[str, int], wanted: list[str]) -> list[Found]:
    base.execute("CREATE TEMP TABLE here (content INTEGER PRIMARY KEY, path TEXT NOT NULL, weight REAL NOT NULL)")
    base.executemany("INSERT INTO here VALUES (?, ?, ?)", ((content, path, _weight(path)) for path, content in held.items()))
    holding = {word: {number for (number,) in base.execute("SELECT rowid FROM words WHERE words MATCH ?", (phrase([word]),))} for word in wanted}
    rows = base.execute(
        "SELECT piece.id, here.path, piece.kind, piece.name, piece.first, piece.last, highlight(words, 1, ?, ?), bm25(words, ?, 1.0) * here.weight AS rank_here"
        " FROM words JOIN piece ON piece.id = words.rowid JOIN here ON here.content = piece.content"
        " WHERE words MATCH ? ORDER BY rank_here, piece.id LIMIT ?",
        (BEGIN, END, TITLE_WEIGHT, phrase(wanted), MOST_HITS),
    )
    return [Found(path, kind, name, first, last, text, tuple(word for word in wanted if number not in holding[word]), rank) for number, path, kind, name, first, last, text, rank in rows]


def _weight(path: str) -> float:
    folders, _, name = path.lower().rpartition("/")
    is_test = bool({*folders.split("/")} & {"test", "tests"}) or name.startswith("test_") or "_test." in name or ".test." in name
    return (TESTS if is_test else 1.0) * (IN_A_DOT_FOLDER if path.startswith(".") else 1.0) * (PROSE if os.path.splitext(name)[1] in memory_code.PROSE else 1.0)
