import fcntl
import getpass
import os
import platform
import re
import subprocess
import tempfile
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from steer_it import bundle, goal
from steer_it.session import PROCESSES, SourceError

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
ARCHIVE = bundle.LEDGER.with_name("ledger-archive")
FREEZE = bundle.LEDGER.with_name("ledger-freeze.lock")
SENDS, MOVES = "sends", "moves"
SHORTEST = 4
ROUTE = ("http.proxy", "http.proxyauthmethod", "http.sslcainfo", "http.sslcapath", "http.sslbackend", "http.sslverify", "http.sslversion")
PRIVATE = re.compile(r"could not read Username|Authentication failed|returned error: 40[14]\b|repository '[^']*' not found")
WRITTEN_SINCE = ("the vault already carries", "do not match the vault import", "source history changed", "source ledger changed")
WRONG = (
    "steer setup refuses this address and does not repeat it, because it could hold a password. Name a repository as https://HOST/OWNER/NAME, "
    "as ssh://git@HOST/OWNER/NAME, as git@HOST:OWNER/NAME or as a folder on this computer. Leave out each password and token: Git signs in by itself"
)
UNCLEAR = (
    "steer setup cannot tell whether everyone can read {address}: its test without a login got no clear answer. Nothing was sent now. "
    "To see the reason, run: GIT_TERMINAL_PROMPT=0 git -c credential.helper= ls-remote {address}"
)
LATER = "Each later task and comment goes to {address} as it is written, with your Git name and your email address. Everyone who can read that repository can read them."
UNTESTED = "STEER-IT could not test whether everyone can read this repository. Look at its web page before you answer."
PUBLIC = "steer setup refuses this repository: everyone can read it without a login, and your tasks would be there. Make it private on its web page, or name a private one. Nothing was sent"
OTHER = "steer setup refuses this repository: it holds files that are no tasks of STEER-IT. Name an empty repository, or the one that holds your tasks. Nothing was sent"
ONLY_HERE = "Your tasks are only on this computer. To read and write them on your other computers too, make an empty private Git repository and run:\n  steer setup {folder} --share ADDRESS"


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
    own = _own(root)
    prefixes = sorted({_prefix(row) for row in own})
    if len(prefixes) > 1:
        raise SourceError(
            f"steer setup cannot share the tasks of {root}: their ids start with different words ({', '.join(prefixes)}), and one workspace shares only one. "
            "Nothing was sent. The tasks stay on this computer and work as before"
        )
    tested = _refuse_public(address)
    found = _look(address)
    rows = found or []
    heads = _heads(rows)
    if own:
        ids, there = _ids(own), _ids(row for row in rows if _prefix(row) == prefixes[0])
        if (there - ids and not ids <= there) or _strangers(rows, own, prefixes[0]):
            raise SourceError(
                f"steer setup refuses to join two lists of tasks: this workspace has {_tasks(len(own))} of its own, and the repository holds the tasks of another workspace. "
                f"To use the tasks of the repository here, move {root / bundle.LEDGER} to another place first, then run this again. The tasks in it are then no longer in the list"
            )
        return Plan(address, prefixes[0], len(rows), found is None, False, False, tested)
    if found is not None and not heads:
        raise SourceError(
            "steer setup cannot join this repository: no computer has finished sending its tasks there. Run steer setup with --share on the computer that has the tasks first, then run this again. "
            "To start a new list, name an empty repository"
        )
    names = {_prefix(row): str(row.get("title")).removeprefix(goal.RECORD_PREFIX).strip() for row in heads}
    prefix = PREFIX if not names else next(iter(names)) if len(names) == 1 else choose(names)
    return Plan(address, prefix, len(rows), found is None, found is not None, False, tested)


class Sending:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mark = root / bundle.SHARING
        self.handle: int | None = None
        self.ids: frozenset[str] = frozenset()

    def __enter__(self) -> Self:
        if self.mark.is_file():
            self._hold()
        try:
            if self.handle is not None and not self._noted()[1:]:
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
        self._note(address)
        with bundle.writing(self.root, alone=True):
            pass

    def send(self, chosen: Plan) -> None:
        self.begin(chosen.address)
        own = _own(self.root)
        self.ids = _ids(own)
        to = ("--vault", chosen.address)
        names = [f"--redact-name={name}" for name in _short_names() if name.casefold() != chosen.prefix.casefold()]
        if chosen.empty:
            self._ask("vault-init", *to, "--yes")
        self._note(chosen.address, SENDS)
        self._ask("migrate", "--to-vault", *to, "--no-map-kept", *names)
        if _strangers(_look(chosen.address) or [], own, chosen.prefix):
            raise SourceError("another computer sent the tasks of its own workspace to this repository at the same time, so each computer keeps its own. Make a new empty private repository and name that one")
        self._note(chosen.address, MOVES)
        self._ask("migrate", "--to-vault", "--freeze", "--prefix", chosen.prefix, *to, *names)
        self.finish()

    def finish(self) -> None:
        if self.handle is None:
            return
        there = _ids(_rows(self.root))
        if not (_config(self.root) and there and self.ids <= there):
            raise SourceError(f"the tasks of {self.root} are not all in the shared repository yet")
        self.mark.unlink()

    def _ask(self, *words: str) -> None:
        try:
            bundle.answer(self.root, *words, seconds=IMPORT_SECONDS, keep=(self.handle,) if self.handle is not None else ())
        except SourceError as error:
            if any(said in str(error) for said in WRITTEN_SINCE):
                raise SourceError(
                    "another program wrote a task or a comment while the tasks were sent. It is kept on this computer, but this repository cannot take it any more. "
                    "Make a new empty private repository, run this again with its address, and delete the old one"
                ) from None
            raise

    def _hold(self) -> None:
        try:
            self.handle = os.open(self.mark, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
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

    def _note(self, *lines: str) -> None:
        if self.handle is not None:
            os.ftruncate(self.handle, 0)
            os.pwrite(self.handle, "".join(f"{line}\n" for line in lines).encode(), 0)

    def _noted(self) -> list[str]:
        return self.mark.read_text(encoding="utf-8").splitlines() if self.handle is not None else []

    def _clear(self) -> None:
        lock = self.root / FREEZE
        if MOVES not in self._noted()[1:] or _in_use(lock):
            raise SourceError(
                f"steer setup found {lock} and cannot prove that the program that made it has ended. That program moves the tasks of this workspace. "
                "Nothing was changed. When you know that it has ended, delete that file, then run this again"
            )
        lock.unlink()

    def _put_back(self) -> None:
        ledger, config = self.root / bundle.LEDGER, self.root / bundle.CONFIG
        if not (self.root / ARCHIVE).is_dir() or ledger.is_dir() or _config(self.root) or (ledger.exists() and MOVES not in self._noted()[1:]):
            return
        for half in (config, ledger):
            half.unlink(missing_ok=True)
        (self.root / ARCHIVE).rename(ledger)
        print(f"An earlier run stopped while it moved the tasks. They are back in {ledger}.")

    def _let_go(self) -> None:
        self._put_back()
        try:
            if not self._noted()[1:]:
                self.mark.unlink()
                return
            if _config(self.root):
                self.finish()
                return
            rows = _look(address) if (address := next(iter(self._noted()), "")) else None
            sent = not _ids(_own(self.root)).isdisjoint(_ids(rows or []))
        except SourceError:
            sent = True
        if not sent:
            self.mark.unlink()
            return
        print(
            f"The tasks here are not shared yet. Until they are, STEER-IT reads them and writes nothing to them. "
            f"To stop sharing them instead, delete {self.mark}"
        )


def told(root: Path, chosen: Plan) -> str:
    counted = bundle.answer(root, "migrate", "--to-vault", "--preview", "--vault", chosen.address)
    records = counted.get("records")
    return "\n".join(
        (
            f"STEER-IT sends the tasks of this workspace to {chosen.address}:",
            f"  {_tasks(records if isinstance(records, int) else 0)} with all comments. Everyone who can read that repository can read them.",
            "  Your Git name, your email address, your login and the name of this computer are replaced in these tasks.",
            *(f"  Not replaced: {name}. It is also the beginning of each task id." for name in _short_names() if name.casefold() == chosen.prefix.casefold()),
            "  What was sent stays in the history of that repository, also when you delete a task later.",
            "It changes in this folder:",
            f"  {bundle.CONFIG}  new, with the address",
            f"  {ARCHIVE}  the tasks as they are now, as a copy that nothing changes",
            f"  {bundle.LEDGER}  a small file that says that the tasks moved",
            LATER.format(address=chosen.address),
            "STEER-IT makes no repository and never changes who can read one. Check on its web page that it is private.",
            *([] if chosen.tested else [UNTESTED]),
        )
    )


def join(root: Path, chosen: Plan) -> None:
    try:
        with tempfile.NamedTemporaryFile("w", dir=root, prefix=bundle.CONFIG, encoding="utf-8") as target:
            target.write(_text(chosen.address, chosen.prefix))
            target.flush()
            os.fchmod(target.fileno(), 0o644)
            os.link(target.name, root / bundle.CONFIG)
    except OSError as error:
        raise SourceError(f"steer setup cannot write {root / bundle.CONFIG}: {error.strerror or type(error).__name__}") from None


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


def _tasks(number: int) -> str:
    return f"{number} task{'' if number == 1 else 's'}"


def _ids(rows: Iterable[dict]) -> frozenset[str]:
    return frozenset(str(row.get("id")) for row in rows)


def _strangers(rows: list[dict], own: list[dict], prefix: str) -> bool:
    return not _ids(row for row in _heads(rows) if _prefix(row) == prefix) <= _ids(own)


def _heads(rows: list[dict]) -> list[dict]:
    return [row for row in rows if str(row.get("title")).startswith(goal.RECORD_PREFIX) and row.get("status") != "closed"]


def _short_names() -> list[str]:
    try:
        login = getpass.getuser()
    except (KeyError, OSError):
        login = ""
    return [name for name in sorted({login, platform.node().partition(".")[0]}) if name.strip() and len(name) < SHORTEST]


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


def _refuse_public(address: str) -> bool:
    named = next((found for form in (HTTPS, SSH, SHORT) if (found := form.fullmatch(address))), None)
    if named is None:
        return True
    web = f"https://{named['host']}/{named['path']}"
    with tempfile.TemporaryDirectory(prefix="steer-it-") as folder:
        env = {name: value for name in WAYS if (value := os.environ.get(name))}
        env.update(_route(Path(folder), web), HOME=folder, XDG_CONFIG_HOME=folder, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        done = _ran(Path(folder), "ls-remote", "--", web, env=env)
    if done is not None and done.returncode == 0:
        raise SourceError(PUBLIC)
    if done is not None and PRIVATE.search(done.stderr):
        return True
    if HTTPS.fullmatch(address):
        raise SourceError(UNCLEAR.format(address=address))
    return False


def _route(folder: Path, web: str) -> dict[str, str]:
    lines = (_git(folder, "config", "--null", "--get-urlmatch", "http", web) or "").split("\0")
    kept = [(name, value) for name, _, value in (line.partition("\n") for line in lines) if name.lower() in ROUTE]
    env = {"GIT_CONFIG_COUNT": str(len(kept))}
    for number, (name, value) in enumerate(kept):
        env.update({f"GIT_CONFIG_KEY_{number}": name, f"GIT_CONFIG_VALUE_{number}": value})
    return env


def _look(address: str) -> list[dict] | None:
    with tempfile.TemporaryDirectory(prefix="steer-it-") as name:
        folder = Path(name)
        listed = _git(folder, "ls-remote", "--", address)
        if listed is None:
            raise SourceError(f"steer setup cannot read {address}. Check the address, and that git ls-remote {address} works in this terminal without a question. Nothing was sent")
        if not listed.strip():
            return None
        _git(folder, "init", "-q")
        if BRANCH not in listed.split() or _git(folder, "fetch", "-q", "--depth", "1", "--no-tags", "--", address, BRANCH) is None:
            raise SourceError(OTHER)
        try:
            kind = tomllib.loads(_git(folder, "show", "FETCH_HEAD:vault.toml") or "").get("kind")
        except ValueError:
            kind = None
        if kind != "vault":
            raise SourceError(OTHER)
        (folder / bundle.CONFIG).write_text(_text(address, LOOK), encoding="utf-8")
        bundle.answer(folder, "sync", seconds=SECONDS)
        return _rows(folder)


def _git(folder: Path, *words: str) -> str | None:
    done = _ran(folder, *words)
    return done.stdout if done is not None and done.returncode == 0 else None


def _ran(folder: Path, *words: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str] | None:
    kept = env if env is not None else {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        return subprocess.run(["git", *words], cwd=folder, env={**kept, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
