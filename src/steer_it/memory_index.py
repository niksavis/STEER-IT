import contextlib
import fcntl
import functools
import hashlib
import os
import sqlite3
import stat
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from steer_it import bundle, facts, memory_code, memory_door, memory_names, repository
from steer_it.memory_code import Checked
from steer_it.memory_door import Known
from steer_it.memory_place import NotThere, Project
from steer_it.session import SourceError, state_folder

CODE = "code"
NAME, LOCK = "code.sqlite", "code.lock"
LAYOUT = 2
MOST_FILES, MOST_HITS, MORE_HITS, BATCH = 5000, 60, 5, 100
WAIT_SECONDS, BUSY_SECONDS, STILL_WARM = 60, 5, 50_000_000
OUT_OF_ORDER = frozenset((sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PERM))
BEGIN, END = "\x02", "\x03"
TITLE_WEIGHT, TESTS, IN_A_DOT_FOLDER, PROSE = 4.0, 0.5, 0.6, 0.8
IRREGULAR = {
    "began": "begin", "begun": "begin", "broken": "break", "brought": "bring", "built": "build", "chosen": "choose", "chose": "choose", "drawn": "draw", "drew": "draw", "fell": "fall", "found": "find", "given": "give", "gave": "give",
    "gone": "go", "held": "hold", "hidden": "hide", "kept": "keep", "known": "know", "left": "leave", "lost": "lose", "made": "make", "ran": "run", "sent": "send", "shown": "show", "spent": "spend", "spoken": "speak",
    "stood": "stand", "taken": "take", "took": "take", "thrown": "throw", "told": "tell", "typed": "type", "went": "go", "woken": "wake", "written": "write", "wrote": "write",
}
TOO_MANY = "{count} files, because the index takes at most {most} files of one project"
IN_USE = "another session reads the files of this project for the code index now, so files that changed can be missing. Ask again in a minute"
NO_INDEX = "the code of this project is not in the index yet. Codex and Copilot only read the index: ask once from Claude Code or from a terminal"
OLD_INDEX = "the code index was made by another version of STEER-IT. Codex and Copilot only read it: ask once from Claude Code or from a terminal"
TABLES = (
    "CREATE TABLE made (rules TEXT NOT NULL, own TEXT NOT NULL)",
    "CREATE TABLE content (id INTEGER PRIMARY KEY, name BLOB NOT NULL, is_shown INTEGER NOT NULL, left_out INTEGER NOT NULL, needs TEXT NOT NULL, tree TEXT NOT NULL, again TEXT NOT NULL)",
    "CREATE INDEX content_name ON content (name)",
    "CREATE TABLE seen (checkout TEXT PRIMARY KEY, tree TEXT NOT NULL)",
    "CREATE TABLE place (checkout TEXT NOT NULL, path TEXT, content INTEGER NOT NULL, mark TEXT NOT NULL)",
    "CREATE INDEX place_checkout ON place (checkout)",
    "CREATE INDEX place_content ON place (content)",
    "CREATE TABLE piece (id INTEGER PRIMARY KEY, content INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, first INTEGER NOT NULL, last INTEGER NOT NULL, is_whole INTEGER NOT NULL)",
    "CREATE INDEX piece_content ON piece (content)",
    "CREATE TABLE call (piece INTEGER NOT NULL, line INTEGER NOT NULL, how TEXT NOT NULL, name INTEGER NOT NULL, target INTEGER NOT NULL, root INTEGER NOT NULL, is_call INTEGER NOT NULL)",
    "CREATE INDEX call_piece ON call (piece)",
    "CREATE INDEX call_name ON call (name)",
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
    content: int
    is_whole: bool

    @property
    def plain(self) -> str:
        return self.text.replace(BEGIN, "").replace(END, "")


@dataclass(frozen=True)
class Seen:
    files: int
    left_out: int
    not_read: int
    unsure: str


@dataclass(frozen=True)
class Answer:
    hits: list[Found]
    files: int
    left_out: int
    not_read: int
    unsure: str


@dataclass(frozen=True)
class Opened:
    base: sqlite3.Connection
    held: dict[str, int]
    old: Callable[[set[int]], set[int]]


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


@dataclass(frozen=True)
class _Verdict:
    content: int
    tree: str
    again: str
    is_partly: bool
    needs: str


@dataclass(frozen=True)
class _Now:
    top: Path
    here: str
    tree: str

    @functools.cached_property
    def known(self) -> Known:
        return memory_door.known(self.top)

    def lacks(self, needs: str) -> bool:
        return self.known.lacks(needs.splitlines())

    def takes(self, held: _Verdict) -> bool:
        return held.again in ("", self.tree) and (held.tree == self.tree or not held.is_partly and not self.lacks(held.needs))


def _now(top: Path) -> _Now:
    seen, [tree] = os.stat(top), memory_door.git(top, "rev-parse", "HEAD^{tree}")
    return _Now(top, _checkout(seen), tree)


def ask(project: Project, wanted: list[str], closed: bool) -> Answer:
    (hits, lost), seen = read(project, closed, lambda opened: _found(opened, wanted))
    shown = _without_names(project, hits) if closed else _without_denied(project, hits)
    return Answer(shown, seen.files, seen.left_out + lost + len(hits) - len(shown), seen.not_read, seen.unsure)


def _without_denied(project: Project, hits: list[Found]) -> list[Found]:
    known = Known(denied=memory_door.denied(project.top))
    return [hit for hit in hits if not memory_code.denied_in(f"{hit.path}\n{hit.name}\n{hit.plain}", known)]


def _without_names(project: Project, hits: list[Found]) -> list[Found]:
    names = memory_names.of([project.top]) if hits else None
    return [hit for hit in hits if names and not names.is_named(f"{hit.path}\n{hit.name}") and not names.holds(hit.plain)]


def _found(opened: Opened, wanted: list[str]) -> tuple[list[Found], int]:
    hits = _hits(opened.base, opened.held, wanted)
    old = opened.old({hit.content for hit in hits})
    shown = [hit for hit in hits if hit.content not in old]
    return shown, len(hits) - len(shown)


def read[T](project: Project, closed: bool, question: Callable[[Opened], T]) -> tuple[T, Seen]:
    folder = facts.path(project.entries).parent
    files, not_read, unnamed = _tracked(project.top)
    unsure = "" if closed else _renewed(folder, project, files)
    try:
        try:
            found, looked = _searched(folder, project, files, closed, question)
        except sqlite3.Error as error:
            if closed or unsure or _is_only_now(error):
                raise
            unsure = _renewed(folder, project, files, damaged=True)
            found, looked = _searched(folder, project, files, closed, question)
    except sqlite3.Error as error:
        raise SourceError(unsure or _why(error)) from None
    except NotThere:
        if unsure:
            raise SourceError(unsure) from None
        raise
    if closed and looked.new:
        unsure = f"{len(looked.new)} files changed after the index was made, and Codex and Copilot only read it. Search these files another way"
    elif looked.new and not unsure:
        unsure = f"{len(looked.new)} files changed during this question. Ask again"
    return found, Seen(len(looked.held) + len(looked.moved), looked.left_out + unnamed, not_read, unsure)


def _without_copies(hits: list[Found]) -> list[Found]:
    first = {}
    for hit in hits:
        first.setdefault((hit.name, hit.plain) if hit.is_whole else (hit.path, hit.first, hit.name), hit)
    return list(first.values())


def _searched[T](folder: Path, project: Project, files: list[_File], closed: bool, question: Callable[[Opened], T]) -> tuple[T, _Looked]:
    with closing(_opened(folder, reads=True)) as base:
        base.execute("BEGIN")
        if closed and base.execute("SELECT rules FROM made").fetchone() != (_rules(),):
            raise NotThere(OLD_INDEX)
        now = _now(project.top)
        looked = _looked(base, now, _as_now(files), lambda held, is_here: held.again in ("", now.tree))
        if closed and looked.new and not looked.held and not looked.moved:
            raise NotThere(NO_INDEX)
        held = looked.held | {file.path: content for file, content in looked.moved}
        looked.left_out = _left_out(base, {*held.values(), *looked.hidden})
        is_seen = base.execute("SELECT tree FROM seen WHERE checkout = ?", (now.here,)).fetchone() == (now.tree,)
        own = {content for (content,) in base.execute("SELECT content FROM place WHERE checkout = ?", (now.here,))} if is_seen else set()
        needs = dict(base.execute("SELECT id, needs FROM content")) if {*held.values()} - own else {}
        return question(Opened(base, held, lambda contents: {content for content in contents - own if now.lacks(needs[content])})), looked


def phrase(words: Iterable[str], joint: str = " OR ") -> str:
    return joint.join("(" + " OR ".join(f'"{form}"' for form in _forms(storable(word).replace('"', '""'))) + ")" for word in words)


def _forms(word: str) -> list[str]:
    return [word, *IRREGULAR.get(word.lower().strip("?!.,;:"), "").split()]


def storable(text: str) -> str:
    return text.encode(errors="replace").decode()


def _why(error: sqlite3.Error) -> str:
    code = getattr(error, "sqlite_errorcode", 0) & 0xFF
    return "the disk is full, so the code index cannot be written" if code == sqlite3.SQLITE_FULL else "the code index cannot be read now. Ask again"


def _tracked(top: Path) -> tuple[list[_File], int, int]:
    paths, unnamed = [], set()
    for line in memory_door.git(top, "ls-files", "-s"):
        mode, _, path = line.partition("\t")
        if mode.startswith("100") and path and not _is_private(path):
            if path.startswith('"') or "\ufffd" in path:
                unnamed.add(path)
            else:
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
    return found[:MOST_FILES], max(0, len(found) - MOST_FILES), len(unnamed)


def _is_private(path: str) -> bool:
    parts = path.strip('"').split("/")
    return bool({*parts} & {*repository.PRIVATE}) or parts[-1].lower().startswith(".env") or parts[-1] == memory_door.LOCAL or f"/{bundle.LEDGER}/" in "/" + "/".join(parts)


def _mark(seen: os.stat_result) -> str:
    return f"{seen.st_dev} {seen.st_ino} {seen.st_size} {seen.st_mtime_ns} {seen.st_ctime_ns}"


def _checkout(seen: os.stat_result) -> str:
    return f"{seen.st_dev} {seen.st_ino}"


def _is_only_now(error: sqlite3.Error) -> bool:
    return getattr(error, "sqlite_errorcode", 0) & 0xFF in OUT_OF_ORDER


def _renewed(folder: Path, project: Project, files: list[_File], damaged: bool = False) -> str:
    try:
        for place in (state_folder() / folder.parent.name, folder):
            place.mkdir(mode=0o700, parents=True, exist_ok=True)
            place.chmod(0o700)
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
        os.fchmod(file.fileno(), 0o600)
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
        opened = facts._regular(str(place), os.O_RDWR | os.O_CREAT)
        os.fchmod(opened, 0o600)
        os.close(opened)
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


def dropped_when_old(project: Project, known: Known) -> str:
    folder = facts.path(project.entries).parent
    if not (folder / NAME).is_file():
        return ""
    try:
        with _alone(folder) as mine:
            if not mine:
                return f"{CODE}: not checked, {IN_USE}"
            try:
                with closing(_opened(folder, reads=True)) as base:
                    is_right = base.execute("SELECT rules, own FROM made").fetchone() == _made(project)
                if is_right:
                    with closing(_opened(folder)) as base:
                        return _dropped(base, _now(project.top), known)
            except (NotThere, sqlite3.Error) as error:
                if isinstance(error, sqlite3.Error) and _is_only_now(error):
                    return f"{CODE}: not checked, {_why(error)}"
            _remove(folder)
    except OSError as error:
        return f"{CODE}: not checked, {error.strerror or type(error).__name__}"
    return f"{CODE}: the index was made before the last change of the rules or the denied words, so it is deleted. The next steer memory ask makes it again"


def _dropped(base: sqlite3.Connection, now: _Now, known: Known) -> str:
    rows = base.execute("SELECT place.rowid, content.needs FROM place JOIN content ON content.id = place.content WHERE place.checkout = ?", (now.here,)).fetchall()
    old = [(row,) for row, needs in rows if known.lacks(needs.splitlines())]
    if not old:
        return ""
    with _written(base):
        base.executemany("DELETE FROM place WHERE rowid = ?", old)
    _swept(base)
    return f"{CODE}: {len(old)} files hold a word that the project no longer knows, so they are taken out of the index. The next steer memory ask checks them again"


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
    now = _now(project.top)
    is_moved = base.execute("SELECT tree FROM seen WHERE checkout = ?", (now.here,)).fetchone() != (now.tree,)
    looked = _looked(base, now, files, lambda held, is_here: now.takes(held) if not is_here else held.again in ("", now.tree) and not (is_moved and now.lacks(held.needs)))
    gone = _gone(base, now, files)
    if looked.moved or gone or is_moved:
        with _written(base):
            if is_moved:
                base.execute("DELETE FROM seen WHERE checkout = ?", (now.here,))
            base.executemany("DELETE FROM place WHERE rowid = ?", gone)
            for file, content in looked.moved:
                _put(base, now.here, file, content)
    changed = {*memory_door.git(project.top, "diff-index", "--name-only", "HEAD")} if looked.new else set()
    checked = _checked(project, now, looked.new)
    while batch := [next(checked, None) for _ in range(BATCH)]:
        if not (batch := [one for one in batch if one]):
            break
        with _written(base):
            for file, data, one in batch:
                _put(base, now.here, file, _content(base, _named(file.path, data), one, now.tree, now.tree if one.left_out and file.path in changed else ""))
    if is_moved:
        with _written(base):
            base.execute("INSERT OR REPLACE INTO seen VALUES (?, ?)", (now.here, now.tree))
    _swept(base)


def _swept(base: sqlite3.Connection) -> None:
    unused = base.execute("SELECT id FROM content WHERE id NOT IN (SELECT content FROM place)").fetchall()
    if unused:
        with _written(base):
            for (content,) in unused:
                base.execute("DELETE FROM call WHERE piece IN (SELECT id FROM piece WHERE content = ?)", (content,))
                base.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM piece WHERE content = ?)", (content,))
                base.execute("DELETE FROM piece WHERE content = ?", (content,))
                base.execute("DELETE FROM content WHERE id = ?", (content,))
            base.execute("DELETE FROM seen WHERE checkout NOT IN (SELECT checkout FROM place)")


def _checked(project: Project, now: _Now, new: list[tuple[_File, bytes]]) -> Iterator[tuple[_File, bytes, Checked]]:
    if not new:
        return
    if len(new) >= memory_code.WORTH_A_POOL:
        print(f"steer: the code index reads {len(new)} files of {project.name} now. The first time can take half a minute, later questions read only what changed", file=sys.stderr, flush=True)
    for (file, data), one in zip(new, memory_code.check_all([(file.path, data) for file, data in new], now.known)):
        yield file, data, one


def _as_now(files: list[_File]) -> Iterator[_File]:
    for file in files:
        with contextlib.suppress(OSError):
            yield _File(file.path, file.place, _mark(os.lstat(file.place)))


def _looked(base: sqlite3.Connection, now: _Now, files: Iterable[_File], takes: Callable[[_Verdict, bool], bool]) -> _Looked:
    columns = "content.id, content.tree, content.again, content.left_out > 0, content.needs"
    rows = [(path, mark, _Verdict(*held)) for path, mark, *held in base.execute(f"SELECT place.path, place.mark, {columns} FROM place JOIN content ON content.id = place.content WHERE place.checkout = ?", (now.here,)).fetchall()]
    fresh = [(path, mark, held.content) for path, mark, held in rows if takes(held, True)]
    named = {path: (mark, content) for path, mark, content in fresh if path is not None}
    hidden = {mark: content for path, mark, content in fresh if path is None}
    own = {held.content for _, _, held in rows}
    looked = _Looked({}, [], [], [])
    for file in files:
        if named.get(file.path, ("",))[0] == file.mark:
            looked.held[file.path] = named[file.path][1]
        elif file.mark in hidden:
            looked.hidden.append(hidden[file.mark])
        elif (read := _read(file)) is not None:
            data, mark = read
            file = _File(file.path, file.place, mark)
            same = [_Verdict(*row) for row in base.execute(f"SELECT {columns} FROM content WHERE name = ?", (_named(file.path, data),))]
            same = sorted((held for held in same if takes(held, held.content in own)), key=lambda held: (held.content not in own, held.tree != now.tree, held.is_partly))
            if same:
                looked.moved.append((file, same[0].content))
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


def _content(base: sqlite3.Connection, name: bytes, one: Checked, tree: str, again: str) -> int:
    pieces = [(piece.kind, piece.name, piece.first, piece.last, piece.is_whole, piece.title, piece.text) for piece in one.pieces]
    verdict = (bool(one.path), one.left_out, "\n".join(one.needs))
    for content, *held in base.execute("SELECT id, is_shown, left_out, needs FROM content WHERE name = ? AND again = ?", (name, again)).fetchall():
        if tuple(held) == verdict and pieces == base.execute("SELECT piece.kind, piece.name, first, last, is_whole, title, text FROM piece JOIN words ON words.rowid = piece.id WHERE content = ? ORDER BY piece.id", (content,)).fetchall():
            base.execute("UPDATE content SET tree = ? WHERE id = ?", (tree, content))
            return content
    content = base.execute("INSERT INTO content (name, is_shown, left_out, needs, tree, again) VALUES (?, ?, ?, ?, ?, ?)", (name, *verdict, tree, again)).lastrowid
    numbers = []
    for *piece, title, text in pieces:
        number = base.execute("INSERT INTO piece (content, kind, name, first, last, is_whole) VALUES (?, ?, ?, ?, ?, ?)", (content, *piece)).lastrowid
        base.execute("INSERT INTO words (rowid, title, text) VALUES (?, ?, ?)", (number, title, text))
        numbers.append(number)
    base.executemany("INSERT INTO call VALUES (?, ?, ?, ?, ?, ?, ?)", ((numbers[piece], use.line, use.how, sign(use.name), sign(use.target), sign(use.target.partition(".")[0]), use.is_call) for piece, use in one.calls))
    return content


def sign(name: str) -> int:
    return int.from_bytes(hashlib.blake2b(name.encode(errors="replace"), digest_size=8).digest(), signed=True)


def _put(base: sqlite3.Connection, here: str, file: _File, content: int) -> None:
    [is_shown] = base.execute("SELECT is_shown FROM content WHERE id = ?", (content,)).fetchone()
    base.execute("DELETE FROM place WHERE checkout = ? AND (path = ? OR path IS NULL AND mark = ? AND mark != '')", (here, file.path, file.mark))
    base.execute("INSERT INTO place VALUES (?, ?, ?, ?)", (here, file.path if is_shown else None, content, file.mark))


def _gone(base: sqlite3.Connection, now: _Now, files: Iterable[_File]) -> list[tuple[int]]:
    paths, marks, checkouts = {file.path for file in files}, {file.mark for file in files}, {now.here}
    for line in memory_door.git(now.top, "worktree", "list", "--porcelain"):
        if line.startswith("worktree "):
            with contextlib.suppress(OSError):
                checkouts.add(_checkout(os.stat(line.removeprefix("worktree "))))
    rows = base.execute("SELECT rowid, checkout, path, mark FROM place").fetchall()
    return [(row,) for row, checkout, path, mark in rows if checkout not in checkouts or checkout == now.here and (mark not in marks if path is None else path not in paths)]


def _left_out(base: sqlite3.Connection, contents: Iterable[int]) -> int:
    held = dict(base.execute("SELECT id, left_out FROM content WHERE left_out > 0"))
    return sum(held.get(content, 0) for content in contents)


def _hits(base: sqlite3.Connection, held: dict[str, int], wanted: list[str]) -> list[Found]:
    base.execute("CREATE TEMP TABLE here (content INTEGER PRIMARY KEY, path TEXT NOT NULL, weight REAL NOT NULL)")
    base.executemany("INSERT INTO here VALUES (?, ?, ?)", ((content, path, _weight(path)) for path, content in held.items()))
    holding = {word: {number for (number,) in base.execute("SELECT rowid FROM words WHERE words MATCH ?", (phrase([word]),))} for word in wanted}
    most = MOST_HITS
    while True:
        rows = _best(base, wanted, most)
        hits = _without_copies([Found(path, kind, name, first, last, text, tuple(word for word in wanted if number not in holding[word]), rank, content, bool(is_whole)) for number, content, path, kind, name, first, last, is_whole, text, rank in rows])
        if len(rows) < most or len(hits) >= MOST_HITS:
            return hits[:MOST_HITS]
        most *= MORE_HITS


def _best(base: sqlite3.Connection, wanted: list[str], most: int) -> list[tuple]:
    return base.execute(
        "SELECT piece.id, piece.content, here.path, piece.kind, piece.name, piece.first, piece.last, piece.is_whole, highlight(words, 1, ?, ?), bm25(words, ?, 1.0) * here.weight AS rank_here"
        " FROM words JOIN piece ON piece.id = words.rowid JOIN here ON here.content = piece.content"
        " WHERE words MATCH ? ORDER BY rank_here, piece.id LIMIT ?",
        (BEGIN, END, TITLE_WEIGHT, phrase(wanted), most),
    ).fetchall()


def is_test(path: str) -> bool:
    folders, _, name = path.lower().rpartition("/")
    return bool({*folders.split("/")} & {"test", "tests"}) or name.startswith("test_") or "_test." in name or ".test." in name


def _weight(path: str) -> float:
    return (TESTS if is_test(path) else 1.0) * (IN_A_DOT_FOLDER if path.startswith(".") else 1.0) * (PROSE if os.path.splitext(path.lower())[1] in memory_code.PROSE else 1.0)
