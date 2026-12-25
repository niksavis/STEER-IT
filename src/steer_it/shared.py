import fcntl
import getpass
import itertools
import json
import os
import platform
import re
import shlex
import subprocess
import tempfile
import tomllib
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from urllib.parse import unquote

from steer_it import bundle, goal
from steer_it.session import PROCESSES, SourceError, visible

HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
PATH = r"[A-Za-z0-9._~/-]+"
HTTPS = re.compile(rf"https://(?P<host>{HOST}(?::[0-9]{{1,5}})?)/(?P<path>{PATH})")
SSH = re.compile(rf"ssh://(?:[A-Za-z0-9._-]+@)?(?P<host>{HOST})(?::[0-9]{{1,5}})?/(?P<path>{PATH})")
SHORT = re.compile(rf"[A-Za-z0-9._-]+@(?P<host>{HOST}):(?![-/])(?P<path>{PATH})")
WAYS = ("PATH", "LANG", "LC_ALL", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO")
BRANCH = "refs/heads/main"
LOOK = "look"
PREFIX = "ws"
SECONDS = 60
IMPORT_SECONDS = 600
FREEZE = bundle.LEDGER.with_name("ledger-freeze.lock")
SHORTEST = 4
NO_LOGIN = "steer-it-no-login"
NAMED = 20
ROUTE = ("http.proxy", "http.proxyauthmethod", "http.sslcainfo", "http.sslcapath", "http.sslbackend", "http.sslverify", "http.sslversion")
DENIED = re.compile(r"could not read Username|Authentication failed|returned error: 401\b")
ABSENT = re.compile(r"returned error: 404\b|repository '[^']*' not found")
WRITTEN_SINCE = ("the vault already carries", "do not match the vault import", "source history changed", "source ledger changed")
WRONG = (
    "steer setup refuses this address and does not repeat it, because it could hold a password. Name a repository as https://HOST/OWNER/NAME, "
    "as ssh://git@HOST/OWNER/NAME, as git@HOST:OWNER/NAME or as a folder on this computer. Leave out each password and token: Git signs in by itself"
)
UNCLEAR = (
    "steer setup cannot tell whether everyone can read {address}: its test without a login got no clear answer. Nothing was sent now. "
    "To see the reason, run: GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote {address}"
)
LATER = (
    "Each later task and comment goes to {address} as it is written, with your Git name and your email address. Everyone who can read that repository can read them. "
    "In this version you cannot turn the sharing off again. To keep later tasks on this computer, take away its access to write to that repository, on the web page of the repository: they then wait here, and go out as soon as it can write there again."
)
UNTESTED = "STEER-IT could not test whether everyone can read this repository. Look at its web page before you answer."
PUBLIC = "steer setup refuses this repository: everyone can read it without a login, and your {what} would be there. Make it private on its web page, or name a private one. Nothing was sent"
OTHER = "steer setup refuses this repository: it holds files that are no tasks of STEER-IT. Name an empty repository, or the one that holds your tasks. Nothing was sent"
ONLY_HERE = "Your tasks are only on this computer. To read and write them on your other computers too, make an empty private Git repository and run:\n  steer setup {folder} --share ADDRESS"


class AsideError(SourceError):
    pass


@dataclass(frozen=True)
class Found:
    rows: list[dict] = field(default_factory=list)
    entries: Counter = field(default_factory=Counter)
    empty: bool = False


@dataclass(frozen=True)
class Plan:
    address: str
    prefix: str
    there: int
    empty: bool
    joins: bool
    done: bool
    tested: bool = True


def plan(root: Path, given: str, choose) -> Plan:
    address = _address(given)
    if config := _config(root):
        if _same(str(config.get("vault")), address):
            return Plan(address, str(config.get("prefix")), 0, False, False, True)
        raise SourceError(f"steer setup refuses {root}: {bundle.CONFIG} in it names another repository for the tasks. To use that one, leave out --share")
    mark = root / bundle.SHARING
    held, stage = bundle.noted(mark.read_text(encoding="utf-8")) if mark.is_file() else ("", "")
    if stage and held != address:
        raise SourceError(
            f"steer setup has not finished sending the tasks of {root} to another repository. To finish, run: {bundle.sharing(root)}\n"
            f"To use {address} instead, delete {mark} first. What was sent stays in the other repository"
        )
    own = _own(root)
    prefixes = sorted({_prefix(row) for row in own})
    if len(prefixes) > 1:
        raise SourceError(
            f"steer setup cannot share the tasks of {root}: their ids start with different words ({', '.join(prefixes)}), and one workspace shares only one. "
            "Nothing was sent. The tasks stay on this computer and work as before"
        )
    if own and len(name := _computer()) >= SHORTEST and name.casefold() == prefixes[0].casefold():
        raise SourceError(
            f"steer setup cannot share the tasks of {root} from here: the name of this computer is also the beginning of each task id, so STEER-IT cannot replace it in the tasks. "
            "Nothing was sent. The tasks stay on this computer and work as before"
        )
    tested = refuse_public(address)
    found = _look(address)
    rows = found.rows
    heads = _heads(rows)
    if own:
        ids, there = _ids(own), _ids(row for row in rows if _prefix(row) == prefixes[0])
        if (there - ids and not ids <= there) or _strangers(rows, own, prefixes[0]):
            raise _aside(root, address, found, f"steer setup refuses to join two lists of tasks: this workspace has {_tasks(len(own))} of its own, and the repository holds the tasks of another workspace")
        here = Counter(_events(root / bundle.LEDGER).values())
        if here & found.entries and here - found.entries:
            raise _aside(root, address, found, "The repository holds an older or a different copy of the tasks of this workspace, and it cannot take the rest in one piece any more")
        return Plan(address, prefixes[0], len(rows), found.empty, False, False, tested)
    if not found.empty and not heads:
        raise SourceError(
            "steer setup cannot join this repository: no computer has finished sending its tasks there. Run steer setup with --share on the computer that has the tasks first, then run this again. "
            "To start a new list, name an empty repository"
        )
    names = {_prefix(row): str(row.get("title")).removeprefix(goal.RECORD_PREFIX).strip() for row in heads}
    prefix = PREFIX if not names else next(iter(names)) if len(names) == 1 else choose(names)
    return Plan(address, prefix, len(rows), found.empty, not found.empty, False, tested)


class Sending:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mark = root / bundle.SHARING
        self.handle: int | None = None
        self.ids: frozenset[str] = frozenset()
        self.open = False

    def __enter__(self) -> Self:
        if self.mark.is_file():
            self._hold()
        try:
            if self.handle is not None and not self._noted()[1]:
                self.mark.unlink()
                self._close()
            if os.path.lexists(self.root / FREEZE):
                self._clear()
            self._put_back()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        try:
            if self.handle is not None and self.mark.exists():
                self._let_go()
        finally:
            self._close()

    def begin(self, address: str) -> None:
        if self.handle is None:
            self._hold()
        if self._noted()[0] != address:
            self._note(bundle.TO + address)
        with bundle.writing(self.root, alone=True):
            pass

    def send(self, chosen: Plan) -> None:
        self.begin(chosen.address)
        own = _own(self.root)
        self.ids = _ids(own)
        to = ("--vault", chosen.address)
        names = [f"--redact-name={name}" for name in _names() if len(name) < SHORTEST and name.casefold() != chosen.prefix.casefold()]
        if chosen.empty:
            self._ask(chosen, "vault-init", *to, "--yes")
        if not self._noted()[1]:
            self._note(bundle.SENDS)
        self._ask(chosen, "migrate", "--to-vault", *to, "--no-map-kept", *names)
        if _strangers((found := _look(chosen.address)).rows, own, chosen.prefix):
            raise _aside(self.root, chosen.address, found, "another computer sent the tasks of its own workspace to this repository at the same time")
        if self._noted()[1] != bundle.MOVES:
            self._note(bundle.MOVES)
        self._ask(chosen, "migrate", "--to-vault", "--freeze", "--prefix", chosen.prefix, *to, *names)
        self.finish()

    def finish(self) -> None:
        if self.handle is None:
            return
        there = _ids(_rows(self.root))
        if not (_config(self.root) and there and self.ids <= there):
            raise SourceError(f"the tasks of {self.root} are not all in the shared repository yet")
        self.mark.unlink()

    def settled(self) -> bool:
        if self.open or self.handle is None or not self.mark.exists():
            return not self.open
        address, stage = self._noted()
        try:
            if stage and _config(self.root):
                self.finish()
                return True
            sent = bool(stage) and (not (self.root / bundle.LEDGER).is_dir() or not _ids(_own(self.root)).isdisjoint(_ids(_look(address).rows)))
        except SourceError:
            sent = True
        if not sent:
            self.mark.unlink()
        self.open = sent
        return not sent

    def _ask(self, chosen: Plan, *words: str) -> None:
        try:
            bundle.answer(self.root, *words, seconds=IMPORT_SECONDS, extra=_login_of(chosen.prefix), keep=(self.handle,) if self.handle is not None else ())
        except SourceError as error:
            if any(said in str(error) for said in WRITTEN_SINCE):
                raise _aside(self.root, chosen.address, _look(chosen.address), "another program wrote a task or a comment while the tasks were sent") from None
            raise

    def _hold(self) -> None:
        try:
            self.handle = os.open(self.mark, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not os.path.samestat(os.fstat(self.handle), os.lstat(self.mark)):
                raise BlockingIOError
        except (BlockingIOError, FileNotFoundError):
            self._close()
            raise SourceError(f"another steer setup sends the tasks of {self.root} now. Wait until it has ended, then run this again") from None

    def _close(self) -> None:
        if self.handle is not None:
            os.close(self.handle)
            self.handle = None

    def _note(self, line: str) -> None:
        if self.handle is not None:
            held = self.mark.read_bytes()
            text = ("\n" if held and not held.endswith(b"\n") else "") + f"{line}\n"
            if os.write(self.handle, text.encode()) != len(text.encode()):
                raise SourceError(f"steer setup cannot write {self.mark}: the disk is full")

    def _noted(self) -> tuple[str, str]:
        return bundle.noted(self.mark.read_text(encoding="utf-8")) if self.handle is not None else ("", "")

    def _clear(self) -> None:
        lock = self.root / FREEZE
        if self._noted()[1] != bundle.MOVES or _in_use(lock):
            raise SourceError(
                f"steer setup found {lock} and cannot prove that the program that made it has ended. That program moves the tasks of this workspace. "
                "Nothing was changed. When you know that it has ended, delete that file, then run this again"
            )
        lock.unlink()

    def _put_back(self) -> None:
        ledger, config = self.root / bundle.LEDGER, self.root / bundle.CONFIG
        if not (self.root / bundle.ARCHIVE).is_dir() or ledger.is_dir() or _config(self.root) or (ledger.exists() and self._noted()[1] != bundle.MOVES):
            return
        for half in (config, ledger):
            half.unlink(missing_ok=True)
        (self.root / bundle.ARCHIVE).rename(ledger)
        print(f"An earlier run stopped while it moved the tasks. They are back in {ledger}.")

    def _let_go(self) -> None:
        self._put_back()
        if self.settled():
            return
        if address := _config(self.root).get("vault"):
            print(
                f"The tasks moved to {address} already, so the sharing cannot be stopped any more. STEER-IT writes nothing to them until it reads them there. "
                f"When this computer reaches that repository, run this in a terminal: steer setup {shlex.quote(str(self.root))}"
            )
            return
        print(
            f"The tasks here are not shared yet. Until they are, STEER-IT reads them and writes nothing to them. "
            f"To stop sharing them instead, delete {self.mark}. What was sent already stays in the repository"
        )


def told(root: Path, chosen: Plan) -> str:
    bundle.answer(root, "migrate", "--to-vault", "--preview", "--vault", chosen.address, extra=_login_of(chosen.prefix))
    held = bundle.answer(root, *bundle.EARLIER)
    replaced, deleted = len(held["replaced"]), held["deleted"]
    return "\n".join(
        (
            f"STEER-IT sends the tasks of this workspace to {chosen.address}:",
            f"  {_tasks(held['tasks'])} with {_many(held['comments'], 'comment')}. Everyone who can read that repository can read them.",
            f"  Their whole history goes too: {_many(replaced, 'replaced value')}, such as titles and texts, and {_many(len(deleted), 'deleted task')} with {_many(sum(len(row['comments']) for row in deleted), 'comment')}.",
            "  A name or a secret that you removed from a task is still in this history, and everyone who can read that repository can read it.",
            f"  To see these earlier versions and deleted tasks before you answer, run this in another terminal: steer setup {shlex.quote(str(root))} --earlier",
            "  Your Git name, your email address, your login and the name of this computer are replaced in these tasks.",
            *(f"  Not replaced: {name}. It is also the beginning of each task id." for name in _names() if name.casefold() == chosen.prefix.casefold()),
            "  What was sent stays in the history of that repository, also when you change or delete a task later.",
            "It changes in this folder:",
            f"  {bundle.CONFIG}  new, with the address",
            f"  {bundle.ARCHIVE}  the tasks as they are now, as a copy that nothing changes",
            f"  {bundle.LEDGER}  a small file that says that the tasks moved",
            LATER.format(address=chosen.address),
            "STEER-IT makes no repository and never changes who can read one. Check on its web page that it is private.",
            *([] if chosen.tested else [UNTESTED]),
        )
    )


def earlier(root: Path) -> str:
    if address := _config(root).get("vault"):
        raise SourceError(f"the tasks of {root} are in {address} already, with their earlier versions")
    if not (root / bundle.LEDGER).is_dir():
        raise SourceError(f"steer setup finds no tasks in {root}")
    held = bundle.answer(root, *bundle.EARLIER)
    lines = [f"Replaced titles, texts and other values of the tasks in {root}: {len(held['replaced'])}"]
    for row in held["replaced"]:
        lines += [f"  {row['id']} \"{row['title']}\"", *_shown(row["name"], row["value"])]
    lines.append(f"Deleted tasks: {len(held['deleted'])}")
    for row in held["deleted"]:
        lines += [f"  {row['id']} \"{row['title']}\""]
        for name, value in (*row["values"].items(), *(("comment", text) for text in row["comments"])):
            lines += _shown(name, value)
    lines.append("steer setup with --share sends all of this too. Nothing was sent or changed now.")
    return "\n".join(map(visible, lines))


def _shown(name: str, value: object) -> list[str]:
    first, *rest = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).split("\n")
    return [f"    {name}: {first}", *(f"      {line}" for line in rest)]


def join(root: Path, chosen: Plan) -> None:
    try:
        with tempfile.NamedTemporaryFile("w", dir=root, prefix=bundle.CONFIG, encoding="utf-8") as target:
            target.write(_text(chosen.address, chosen.prefix))
            target.flush()
            os.fchmod(target.fileno(), 0o644)
            os.link(target.name, root / bundle.CONFIG)
    except OSError as error:
        raise SourceError(f"steer setup cannot write {root / bundle.CONFIG}: {error.strerror or type(error).__name__}") from None


def read(root: Path) -> None:
    try:
        bundle.answer(root, "list", "--summary", seconds=SECONDS)
    except bundle.ArchiveError:
        held = str(_config(root).get("vault"))
        address = unquote(held.removeprefix("file://")) if held.startswith("file://") else held
        raise _aside(root, address, _look(address), "the tasks on this computer changed after they moved to the shared repository, for example with a git pull") from None


def _aside(root: Path, address: str, found: Found, why: str) -> AsideError:
    held = [place for place in (root / bundle.LEDGER, root / bundle.ARCHIVE) if place.exists()]
    kept = next(place for number in itertools.count(1) if not os.path.lexists(place := root / bundle.LEDGER.with_name("ledger-kept" + (f"-{number}" if number > 1 else ""))))
    here = {key: value for place in held for key, value in _events(place).items()}
    records = sorted({record for record, _, _ in Counter(here.values()) - found.entries})
    titles = {record: title for place in held for record, title in _titles(place).items()}
    named = ", ".join(f'"{visible(titles.get(record, record))}"' for record in records[:NAMED]) + (f" and {len(records) - NAMED} more" if len(records) > NAMED else "")
    only = f"These tasks, or comments on them, are only in this folder: {named}. They are then no longer in the list: add them again with steer ledger" if records else "The repository holds each task and comment of this folder"
    words = [["mkdir", str(kept)], ["mv", *map(str, held), str(kept)], ["steer", "setup", str(root), "--share", address]]
    return AsideError(f"{why}. No task is lost. This computer can use the tasks of the repository when the folder here moves to {kept}. {only}. To do that, run this in a terminal: {' && '.join(map(shlex.join, words))}")


def _lines(folder: Path) -> Iterator[dict]:
    for place in sorted((*folder.glob("events-*.jsonl"), *folder.glob("pending-*.jsonl"))):
        yield from _parsed(place.read_text(encoding="utf-8", errors="replace"))


def _parsed(text: str) -> Iterator[dict]:
    for line in text.split("\n"):
        try:
            held = json.loads(line)
        except ValueError:
            continue
        if isinstance(held, dict):
            yield held


def _entry(event: dict) -> tuple[str, str, str]:
    return str(event.get("record")), str(event.get("kind")), str(event.get("ts"))


def _events(folder: Path) -> dict[str, tuple[str, str, str]]:
    return {str(event.get("id")): _entry(event) for event in _lines(folder)}


def _titles(folder: Path) -> dict[str, str]:
    found = {}
    for event in _lines(folder):
        held = event.get("payload")
        if isinstance(held, dict) and (title := held.get("title") or (held.get("value") if held.get("name") == "title" else None)):
            found[str(event.get("record"))] = str(title)
    return found


def _text(address: str, prefix: str) -> str:
    quoted = address.replace("\\", "\\\\").replace('"', '\\"')
    return f'vault = "{quoted}"\nprefix = "{prefix}"\n'


def _address(given: str) -> str:
    if any(form.fullmatch(given) for form in (HTTPS, SSH, SHORT)) and bundle.secret_scan()(given) is None:
        return given
    folder = Path(given).expanduser()
    if given.isprintable() and folder.is_dir():
        return str(folder.resolve())
    raise SourceError(WRONG)


def address_of(root: Path) -> str:
    held = str(_config(root).get("vault", ""))
    return _address(unquote(held.removeprefix("file://")) if held.startswith("file://") else held) if held else ""


def _same(held: str, address: str) -> bool:
    return held in ((address, Path(address).as_uri()) if address.startswith("/") else (address,))


def _config(root: Path) -> dict[str, object]:
    try:
        return tomllib.loads((root / bundle.CONFIG).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise SourceError(f"steer setup cannot read {root / bundle.CONFIG}. Repair or move the file, then run steer setup again") from None


def _own(root: Path) -> list[dict]:
    folder = root / bundle.LEDGER
    if not (folder.is_dir() and any(folder.glob("*.jsonl"))):
        return []
    return _rows(root)


def _rows(root: Path) -> list[dict]:
    rows = bundle.answer(root, *bundle.HELD, seconds=SECONDS).get("records")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _prefix(row: dict) -> str:
    return str(row.get("id")).partition("-")[0]


def _many(number: int, name: str) -> str:
    return f"{number} {name}{'' if number == 1 else 's'}"


def _tasks(number: int) -> str:
    return _many(number, "task")


def _ids(rows: Iterable[dict]) -> frozenset[str]:
    return frozenset(str(row.get("id")) for row in rows)


def _strangers(rows: list[dict], own: list[dict], prefix: str) -> bool:
    return not _ids(row for row in _heads(rows) if _prefix(row) == prefix) <= _ids(own)


def _heads(rows: list[dict]) -> list[dict]:
    return [row for row in rows if str(row.get("title")).startswith(goal.RECORD_PREFIX) and row.get("status") != "closed"]


def _login() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return ""


def _computer() -> str:
    return platform.node().partition(".")[0]


def _names() -> list[str]:
    return [name for name in sorted({_login(), _computer()}) if name.strip()]


def _login_of(prefix: str) -> dict[str, str]:
    login = _login()
    return {"LOGNAME": NO_LOGIN} if len(login) >= SHORTEST and login.casefold() == prefix.casefold() else {}


def _in_use(path: Path) -> bool:
    real = os.path.realpath(path)
    if not (PROCESSES / "self" / "fd").is_dir():
        return True
    for opened in PROCESSES.glob("[0-9]*/fd/*"):
        try:
            if os.readlink(opened) == real:
                return True
        except OSError:
            continue
    return False


def refuse_public(address: str, what: str = "tasks") -> bool:
    named = next((found for form in (HTTPS, SSH, SHORT) if (found := form.fullmatch(address))), None)
    if named is None:
        return True
    web = f"https://{named['host']}/{named['path']}"
    with tempfile.TemporaryDirectory(prefix="steer-it-") as folder:
        env = {name: value for name in WAYS if (value := os.environ.get(name))}
        env.update(_route(Path(folder), web), HOME=folder, XDG_CONFIG_HOME=folder, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        done = _ran(Path(folder), "ls-remote", "--", web, env=env)
    if done is not None and done.returncode == 0:
        raise SourceError(PUBLIC.format(what=what))
    said = done.stderr if done is not None else ""
    if DENIED.search(said):
        return True
    if not HTTPS.fullmatch(address):
        return False
    if ABSENT.search(said):
        return True
    raise SourceError(UNCLEAR.format(address=address))


def _route(folder: Path, web: str) -> dict[str, str]:
    lines = (_git(folder, "config", "--null", "--get-urlmatch", "http", web) or "").split("\0")
    kept = [(name, value) for name, _, value in (line.partition("\n") for line in lines) if name.lower() in ROUTE]
    env = {"GIT_CONFIG_COUNT": str(len(kept))}
    for number, (name, value) in enumerate(kept):
        env.update({f"GIT_CONFIG_KEY_{number}": name, f"GIT_CONFIG_VALUE_{number}": value})
    return env


def _look(address: str) -> Found:
    with tempfile.TemporaryDirectory(prefix="steer-it-") as name:
        folder = Path(name)
        listed = _git(folder, "ls-remote", "--", address)
        if listed is None:
            raise SourceError(f"steer setup cannot read {address}. Check the address, and that git ls-remote {address} works in this terminal without a question. Nothing was sent")
        if not listed.strip():
            return Found(empty=True)
        _git(folder, "init", "-q")
        if BRANCH not in listed.split() or _git(folder, "fetch", "-q", "--depth", "1", "--no-tags", "--", address, BRANCH) is None:
            raise SourceError(OTHER)
        try:
            kind = tomllib.loads(_git(folder, "show", "FETCH_HEAD:vault.toml") or "").get("kind")
        except ValueError:
            kind = None
        if kind != "vault":
            raise SourceError(OTHER)
        names = [name for name in (_git(folder, "ls-tree", "-r", "-z", "--name-only", "FETCH_HEAD") or "").split("\0") if name.endswith(".jsonl")]
        lines = _git(folder, "show", *(f"FETCH_HEAD:{name}" for name in names)) if names else ""
        (folder / bundle.CONFIG).write_text(_text(address, LOOK), encoding="utf-8")
        bundle.answer(folder, "sync", seconds=SECONDS)
        return Found(_rows(folder), Counter(_entry(held) for line in _parsed(lines or "") if isinstance(held := line.get("ledger"), dict)))


def _git(folder: Path, *words: str) -> str | None:
    done = _ran(folder, *words)
    return done.stdout if done is not None and done.returncode == 0 else None


def _ran(folder: Path, *words: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str] | None:
    kept = env if env is not None else {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        return subprocess.run(["git", *words], cwd=folder, env={**kept, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
