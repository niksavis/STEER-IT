import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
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
HOLDER = "BASICLY_HOLDER"
SESSIONS = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")
TYPED = re.compile(r"\b(?:basicly-tracker|python3 \S+/cli\.py) ([a-z-]+) (?:\.basicly/ledger|<ledger>)(?= )")
STEER = r"steer ledger \1"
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
    return [sys.executable, str(kit / "cli.py"), verb, str(LEDGER), *rest]


def home(start: Path) -> Path:
    for folder in (start, *start.absolute().parents):
        if (folder / LEDGER).exists() or (folder / CONFIG).is_file():
            return folder
        if (folder / ".git").exists():
            break
    return start


def answer(start: Path, verb: str, *rest: str, seconds: float = SECONDS) -> dict:
    try:
        done = subprocess.run(tracker(verb, *rest), capture_output=True, encoding="utf-8", cwd=home(start), env=environment(), stdin=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise SourceError(f"the tracker gave no answer in {seconds:g} seconds") from None
    except OSError as error:
        raise SourceError(f"the tracker gave no answer: {error.strerror or type(error).__name__}") from None
    if done.returncode != 0:
        raise SourceError(f"the tracker refused: {reason(done)}")
    return read(done.stdout)


def environment() -> dict[str, str]:
    session = next((os.environ[name] for name in SESSIONS if os.environ.get(name)), "")
    return {**({HOLDER: session} if session else {}), **os.environ}


def typed(text: str) -> str:
    return TYPED.sub(STEER, text)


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
    if told := [str(said[key]) for key in ("refused", "fix") if said.get(key)]:
        text = "; ".join(told)
        if pinned := PINNED.search(text):
            return f"this ledger is made for tracker {pinned[1]}, and this STEER-IT brings tracker {pinned[2]}, so nothing ran. Install the STEER-IT version that brings tracker {pinned[1]}"
        return typed(text)
    lines = (done.stderr or done.stdout).strip().splitlines()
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
