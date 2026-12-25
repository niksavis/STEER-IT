import os
import re
import shlex
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

from steer_it import bundle, goal
from steer_it.session import SourceError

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
WRONG = (
    "steer setup refuses this address and does not repeat it, because it could hold a password. Name a repository as https://HOST/OWNER/NAME, "
    "as ssh://git@HOST/OWNER/NAME, as git@HOST:OWNER/NAME or as a folder on this computer. Leave out each password and token: Git signs in by itself"
)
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
    _refuse_public(address)
    found = _look(address)
    rows = found or []
    heads = [row for row in rows if str(row.get("title")).startswith(goal.RECORD_PREFIX) and row.get("status") != "closed"]
    if own:
        ids = {row.get("id") for row in own}
        if any(_prefix(row) == prefixes[0] and row.get("id") not in ids for row in rows):
            raise SourceError(
                f"steer setup refuses to join two lists of tasks: this workspace has {_tasks(len(own))} of its own, and the repository holds the tasks of another workspace. "
                f"Nothing was sent. To use the tasks of the repository here, move {root / bundle.LEDGER} to another place first, then run this again. The tasks in it are then no longer in the list"
            )
        return Plan(address, prefixes[0], len(rows), found is None, False, False)
    names = {_prefix(row): str(row.get("title")).removeprefix(goal.RECORD_PREFIX).strip() for row in heads}
    prefix = PREFIX if not names else next(iter(names)) if len(names) == 1 else choose(names)
    return Plan(address, prefix, len(rows), found is None, found is not None, False)


def half_sent(root: Path) -> bool:
    return (root / ARCHIVE).is_dir() and not (root / bundle.LEDGER).is_dir() and not os.path.lexists(root / bundle.CONFIG)


def put_back(root: Path) -> None:
    if half_sent(root) and not os.path.lexists(root / bundle.LEDGER):
        (root / ARCHIVE).rename(root / bundle.LEDGER)
        print(f"An earlier run stopped while it moved the tasks. They are back in {root / bundle.LEDGER}.")


def refuse_half_sent(root: Path) -> None:
    if half_sent(root):
        raise SourceError(
            f"steer setup stopped earlier while it moved the tasks of {root} to a shared repository. They are in that repository, and as a copy in {ARCHIVE}. "
            f"To finish, run it again with the same address: steer setup {shlex.quote(str(root))} --share ADDRESS"
        )


def told(root: Path, chosen: Plan) -> str:
    counted = bundle.answer(root, "migrate", "--to-vault", "--preview", "--vault", chosen.address)
    records = counted.get("records")
    return "\n".join(
        (
            f"STEER-IT sends the tasks of this workspace to {chosen.address}:",
            f"  {_tasks(records if isinstance(records, int) else 0)} with all comments. Everyone who can read that repository can read them.",
            "  Your Git name, your email address, your login and the name of this computer are replaced in them.",
            "  What was sent stays in the history of that repository, also when you delete a task later.",
            "It changes in this folder:",
            f"  {bundle.CONFIG}  new, with the address",
            f"  {ARCHIVE}  the tasks as they are now, as a copy that nothing changes",
            f"  {bundle.LEDGER}  a small file that says that the tasks moved",
            "After that, each new task and comment goes to the repository too.",
            "STEER-IT makes no repository and never changes who can read one. Check on its web page that it is private.",
        )
    )


def send(root: Path, chosen: Plan) -> None:
    if chosen.empty:
        bundle.answer(root, "vault-init", "--vault", chosen.address, "--yes", seconds=IMPORT_SECONDS)
    bundle.answer(root, "migrate", "--to-vault", "--vault", chosen.address, "--no-map-kept", seconds=IMPORT_SECONDS)
    bundle.answer(root, "migrate", "--to-vault", "--freeze", "--prefix", chosen.prefix, "--vault", chosen.address, seconds=IMPORT_SECONDS)


def join(root: Path, chosen: Plan) -> None:
    try:
        with (root / bundle.CONFIG).open("x", encoding="utf-8") as target:
            target.write(_text(chosen.address, chosen.prefix))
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


def _refuse_public(address: str) -> None:
    named = next((found for form in (HTTPS, SSH, SHORT) if (found := form.fullmatch(address))), None)
    if named is None:
        return
    with tempfile.TemporaryDirectory(prefix="steer-it-") as folder:
        env = {name: value for name in WAYS if (value := os.environ.get(name))}
        env.update(HOME=folder, XDG_CONFIG_HOME=folder, GIT_CONFIG_NOSYSTEM="1")
        if _git(Path(folder), "ls-remote", "--", f"https://{named['host']}/{named['path']}", env=env) is not None:
            raise SourceError(PUBLIC)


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
        return _rows(folder)


def _git(folder: Path, *words: str, env: dict[str, str] | None = None) -> str | None:
    kept = env if env is not None else {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", *words], cwd=folder, env={**kept, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None
