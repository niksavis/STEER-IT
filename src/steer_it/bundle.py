import contextlib
import fcntl
import importlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from steer_it.session import SourceError

PACKAGED = Path(__file__).with_name("bundled")
CHECKOUT = Path(__file__).resolve().parents[2] / ".basicly" / "core"
PLACES = {"tracker": Path("kit") / "tracker", "hooks": Path("hooks")}
LEDGER = Path(".basicly") / "ledger"
CONFIG = ".basicly-tracker.toml"
SHARING = LEDGER.with_name("ledger-sharing")
ARCHIVE = LEDGER.with_name("ledger-archive")
TO, SENDS, MOVES = "to ", "sends", "moves"
RUN = Path(__file__).with_name("tracker_run.py")
HELD = ("list", "--json", "--all-projects")
FOLDER = ("describe", "--json", "--vault-folder")
EARLIER = ("list", "--json", "--earlier")
TEXTS = ("list", "--json", "--texts")
EVERY_TEXT = (*TEXTS, "--all-projects")
SECONDS = 60
FOLDERLESS = ("sync", "vault-init")
READS = ("ready", "list", "show", "blocked", "fields", "scaffold")
WRITES = ("start", "finish", "create", "child", "update", "claim", "unassign", "comment", "dep", "undep", "reparent", "mark-ready", "review", "confirm", "close", "config", "resolve", "sync")
PROGRAM = r"\b(?:basicly[- ]tracker|python3 \S+/cli\.py)"
OFFERED = "(" + "|".join((*READS, *WRITES)) + r")(?![\w-])"
TYPED = re.compile(rf"{PROGRAM} {OFFERED}(?: (?:\.basicly/ledger|<ledger>)(?= ))?")
PLACED = re.compile(rf"{PROGRAM} {OFFERED} \.basicly/ledger(?= )")
BARE = re.compile(r"(\brun |\bthen |`)(sync\b|(?:claim|unassign) (?=[a-z][\w.]*-\w))")
VAULT = re.compile(r"(steer ledger [^`\n,;]*?) --vault [^\s`,;]+")
PINNED = re.compile(r"this ledger pins tracker (\S+) and this tracker is (\S+);")


class ArchiveError(SourceError):
    pass


def part(name: str) -> Path:
    for folder in (PACKAGED / name, CHECKOUT / PLACES[name]):
        if folder.is_dir():
            return folder
    raise SourceError(f"this copy of STEER-IT holds no {name} folder. Install STEER-IT again")


def tracker(verb: str, *rest: str) -> list[str]:
    kit = part("tracker")
    place = [] if verb in FOLDERLESS or (verb, *rest) in (HELD, FOLDER, EARLIER, TEXTS, EVERY_TEXT) else [str(LEDGER)]
    return [sys.executable, str(RUN), str(kit), verb, *place, *rest]


def home(start: Path) -> Path:
    for folder in (start, *start.absolute().parents):
        if any((folder / name).exists() for name in (LEDGER, CONFIG, ".git")):
            return folder
    return start


def help_of(start: Path, verb: str) -> str:
    done = _ran(verb, "--help", cwd=home(start))
    if done.returncode != 0:
        raise SourceError(f"the tracker refused: {reason(done)}")
    usage, gap, rest = done.stdout.strip().partition("\n\n")
    ahead = f"usage: steer ledger {verb}"
    first, *more = (line.strip() for line in usage.splitlines())
    words = "\n".join([f"{ahead} {first.partition(f' {verb}')[2].strip()}", *(" " * (len(ahead) + 1) + line for line in more)])
    return f"{words}{gap}{rest}\n\nLeave out directory, --vault and --state: STEER-IT uses the tracker of this repository."


def answer(start: Path, verb: str, *rest: str, seconds: float = SECONDS, extra: Mapping[str, str] | None = None, keep: tuple[int, ...] = ()) -> dict:
    root = home(start)
    with writing(root) if verb in WRITES else contextlib.nullcontext():
        done = _ran(verb, *rest, cwd=root, seconds=seconds, extra=extra, keep=keep)
    if done.returncode != 0:
        if not (root / LEDGER).is_dir() and (command := sharing(root)):
            raise SourceError(f"steer setup moves the tasks of this workspace now, or stopped while it moved them. No task is lost. To finish, run this in a terminal: {command}")
        if "archive" in (why := reason(done)) and (root / CONFIG).is_file() and (root / ARCHIVE).is_dir():
            raise ArchiveError(f"the tracker refused: {why}. No task is lost. To go on, run this in a terminal: steer setup {shlex.quote(str(root.absolute()))}")
        raise SourceError(f"the tracker refused: {why}")
    return read(done.stdout)


def _ran(verb: str, *rest: str, cwd: Path, seconds: float = SECONDS, extra: Mapping[str, str] | None = None, keep: tuple[int, ...] = ()) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(tracker(verb, *rest), capture_output=True, encoding="utf-8", cwd=cwd, env={**os.environ, **(extra or {})}, stdin=subprocess.DEVNULL, timeout=seconds, pass_fds=keep)
    except subprocess.TimeoutExpired:
        raise SourceError(f"the tracker gave no answer in {seconds:g} seconds") from None
    except OSError as error:
        raise SourceError(f"the tracker gave no answer: {error.strerror or type(error).__name__}") from None


def noted(text: str) -> tuple[str, str]:
    lines = text.split("\n")[-2::-1]
    return next((line.removeprefix(TO) for line in lines if line.startswith(TO)), ""), next((line for line in lines if line in (SENDS, MOVES)), "")


def sharing(root: Path) -> str:
    try:
        with (root / SHARING).open(encoding="utf-8") as mark:
            address, stage = noted(mark.read())
            if not stage:
                with contextlib.suppress(BlockingIOError):
                    fcntl.flock(mark, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    mark.seek(0)
                    if not noted(mark.read())[1]:
                        return ""
    except FileNotFoundError, NotADirectoryError:
        return ""
    return f"steer setup {shlex.quote(str(root.absolute()))} --share {shlex.quote(address) if address else 'ADDRESS'}"


@contextlib.contextmanager
def writing(root: Path, alone: bool = False) -> Iterator[None]:
    folder = root / LEDGER.parent
    if not folder.is_dir():
        yield
        return
    handle = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX if alone else fcntl.LOCK_SH)
        if not alone and (command := sharing(root)):
            raise SourceError(f"steer setup has not finished sending the tasks of this workspace to a shared repository. Until it has, STEER-IT reads them and writes nothing to them. To finish, run this in a terminal: {command}")
        yield
    finally:
        os.close(handle)


def vaulted(start: Path) -> bool:
    for folder in (start.absolute(), *start.absolute().parents):
        if (folder / CONFIG).is_file():
            return True
        if (folder / ".git").exists():
            return False
    return False


def typed(text: str) -> str:
    return VAULT.sub(r"\1", BARE.sub(r"\1steer ledger \2", TYPED.sub(r"steer ledger \1", text)))


def following(text: str) -> str:
    return PLACED.sub(r"steer ledger \1", text)


def read(text: str) -> dict:
    if "{" not in text:
        raise SourceError("the tracker printed no JSON")
    try:
        found = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        raise SourceError("the tracker printed JSON that STEER-IT cannot read") from None
    return found if isinstance(found, dict) else {}


def reason(done: subprocess.CompletedProcess[str]) -> str:
    try:
        said = read(done.stdout)
    except SourceError:
        said = {}
    if said.get("found") is False:
        return f"it holds no record {said.get('record')}"
    told: list[str] = []
    for key in ("refused", "fix", "next"):
        if isinstance(said.get(key), str) and said[key] not in "; ".join(told):
            told.append(said[key])
    if told:
        text = "; ".join(told)
        if pinned := PINNED.search(text):
            return f"this ledger is made for tracker {pinned[1]}, and this STEER-IT brings tracker {pinned[2]}, so nothing ran. Install the STEER-IT version that brings tracker {pinned[1]}"
        return typed(text)
    lines = (done.stderr or ("" if said else done.stdout)).strip().splitlines()
    return typed(lines[-1]) if lines else f"exit {done.returncode}"


def secret_scan() -> Callable[[str], str | None]:
    path = part("hooks") / "secret-scan.py"
    spec = importlib.util.spec_from_file_location("steer_it_secret_scan", path)
    if not path.is_file() or spec is None or spec.loader is None:
        raise SourceError("this copy of STEER-IT holds no secret scan, so it cannot check the text. Install STEER-IT again")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.rule_hit


def local_refusal() -> Callable[[str], str | None]:
    hooks = str(part("hooks"))
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    try:
        return importlib.import_module("local_runs").refusal
    except ImportError:
        raise SourceError("this copy of STEER-IT holds no check for local test sets. Install STEER-IT again") from None
