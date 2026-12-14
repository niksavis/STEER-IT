import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from steerly import goal
from steerly.session import SourceError

LEDGER = Path(".basicly") / "ledger"
PREFIX = "ws"
PREFIX_SHAPE = re.compile(r"[a-z][a-z0-9]*")
CONTEXT = (
    "## Context\n\nThe orchestration record of the workspace {name}. "
    "The Orchestrator writes the goals of each day, its decisions and its handovers here."
)

type Run = Callable[[list[str], Path], subprocess.CompletedProcess[str]]


def _run(argv: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, cwd=folder, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False)
    except FileNotFoundError:
        raise SourceError(f"{argv[0]} is not on PATH. Install it, then run steerly workspace init again") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"{argv[0]} gave no answer in 120 seconds. Run steerly workspace init again") from None


def init(folder: Path, prefix: str = PREFIX, run: Run = _run, ledger: goal.Open = goal.Ledger) -> str:
    if not PREFIX_SHAPE.fullmatch(prefix):
        raise SourceError(f"steerly workspace init refuses --prefix {prefix!r}: use lowercase letters and digits, starting with a letter, as in --prefix acme")
    root = folder.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        _checked(run(["git", "init", "-q"], root), "git init")
    if (root / LEDGER).exists():
        found = goal.orchestration_records(ledger(root))
        if len(found) == 1:
            return found[0]
        if found:
            raise SourceError(
                f"steerly workspace init refuses: the ledger of {root.name} holds {len(found)} active orchestration records ({', '.join(found)}); "
                "close all but one with basicly-tracker close, then run it again"
            )
    title = f"{goal.RECORD_PREFIX} {root.name}"
    done = _checked(
        run(["basicly-tracker", "create", str(LEDGER), "--prefix", prefix, "--title", title, "--description", CONTEXT.format(name=root.name)], root),
        "basicly-tracker create",
    )
    try:
        record = json.loads(done.stdout).get("record")
    except (ValueError, AttributeError):
        record = None
    if not isinstance(record, str) or not record:
        raise SourceError("basicly-tracker create printed no record id. Run steerly workspace init again")
    return record


def _checked(done: subprocess.CompletedProcess[str], what: str) -> subprocess.CompletedProcess[str]:
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise SourceError(f"{what} failed: {said[-1] if said else f'exit {done.returncode}'}")
    return done


def run_init(folder: str, prefix: str) -> int:
    print(init(Path(folder), prefix))
    return 0
