import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from steer_it.session import SourceError

PACKAGED = Path(__file__).with_name("bundled")
CHECKOUT = Path(__file__).resolve().parents[2] / ".basicly" / "core"
PLACES = {"tracker": Path("kit") / "tracker", "hooks": Path("hooks")}
LEDGER = Path(".basicly") / "ledger"
CONFIG = ".basicly-tracker.toml"
ROWS = Path(__file__).with_name("tracker_rows.py")
HELD = ("list", "--json", "--all-projects")
FOLDER = ("describe", "--json", "--vault-folder")
SECONDS = 60
FOLDERLESS = ("sync",)
READS = ("ready", "list", "show", "blocked", "fields", "scaffold")
WRITES = ("start", "finish", "create", "child", "update", "claim", "unassign", "comment", "dep", "undep", "reparent", "mark-ready", "review", "confirm", "close", "config", "resolve", "sync")
PROGRAM = r"\b(?:basicly[- ]tracker|python3 \S+/cli\.py)"
OFFERED = "(" + "|".join((*READS, *WRITES)) + r")(?![\w-])"
TYPED = re.compile(rf"{PROGRAM} {OFFERED}(?: (?:\.basicly/ledger|<ledger>)(?= ))?")
PLACED = re.compile(rf"{PROGRAM} {OFFERED} \.basicly/ledger(?= )")
BARE = re.compile(r"(\brun |\bthen |`)(sync\b|(?:claim|unassign) (?=[a-z][\w.]*-\w))")
VAULT = re.compile(r"(steer ledger [^`\n,;]*?) --vault [^\s`,;]+")
ESCAPED = re.compile(r"\\([0-7]{3})")
PINNED = re.compile(r"this ledger pins tracker (\S+) and this tracker is (\S+);")


def part(name: str) -> Path:
    for folder in (PACKAGED / name, CHECKOUT / PLACES[name]):
        if folder.is_dir():
            return folder
    raise SourceError(f"this copy of STEER-IT holds no {name} folder. Install STEER-IT again")


def tracker(verb: str, *rest: str) -> list[str]:
    kit = part("tracker")
    if (verb, *rest) in (HELD, FOLDER):
        return [sys.executable, str(ROWS), str(kit), verb]
    return [sys.executable, str(kit / "cli.py"), verb, *([] if verb in FOLDERLESS else [str(LEDGER)]), *rest]


def home(start: Path) -> Path:
    for folder in (start, *start.absolute().parents):
        if any((folder / name).exists() for name in (LEDGER, CONFIG, ".git")):
            return folder
    return start


def vaults() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(os.environ.get("BASICLY_TRACKER_STATE") or Path(base) / "basicly-tracker") / "vaults"


def answer(start: Path, verb: str, *rest: str, seconds: float = SECONDS, extra: Mapping[str, str] | None = None) -> dict:
    root = home(start)
    if (verb, *rest) != FOLDER and _hidden(root):
        raise SourceError("the tracker vault of this repository is closed for this session, so nothing was read or fetched. Its owner opens it with steer tracker allow, in a terminal in that repository")
    try:
        done = subprocess.run(tracker(verb, *rest), capture_output=True, encoding="utf-8", cwd=root, env={**os.environ, **(extra or {})}, stdin=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise SourceError(f"the tracker gave no answer in {seconds:g} seconds") from None
    except OSError as error:
        raise SourceError(f"the tracker gave no answer: {error.strerror or type(error).__name__}") from None
    if done.returncode != 0:
        raise SourceError(f"the tracker refused: {reason(done)}")
    return read(done.stdout)


def vaulted(start: Path) -> bool:
    for folder in (start.absolute(), *start.absolute().parents):
        if (folder / CONFIG).is_file():
            return True
        if (folder / ".git").exists():
            return False
    return False


def _hidden(root: Path) -> bool:
    if not vaulted(root):
        return False
    held = mounts()
    if held.get(str(vaults().resolve())) != "tmpfs":
        return False
    return str(Path(str(answer(root, *FOLDER)["folder"])).resolve()) not in held


def mounts() -> dict[str, str]:
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return {}
    return {ESCAPED.sub(lambda found: chr(int(found[1], 8)), line.split()[4]): line.partition(" - ")[2].split()[0] for line in lines}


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
