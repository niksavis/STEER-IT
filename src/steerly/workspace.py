import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from steerly import goal, resolver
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


def init(folder: Path, prefix: str = PREFIX, run: Run | None = None, ledger: goal.Open | None = None) -> str:
    run = run or _run
    ledger = ledger or goal.Ledger
    if not PREFIX_SHAPE.fullmatch(prefix):
        raise SourceError(f"steerly workspace init refuses --prefix {prefix!r}: use lowercase letters and digits, starting with a letter, as in --prefix acme")
    root = _folder(folder)
    if not (root / ".git").exists():
        _checked(run(["git", "init", "-q"], root), "git init")
    _listed(root)
    if (root / LEDGER).exists():
        found = [entry for entry in ledger(root).unclosed() if goal.title_of(entry).startswith(goal.RECORD_PREFIX)]
        names = ", ".join(f"{entry.get('record')} ({entry.get('status')})" for entry in found)
        if len(found) > 1:
            raise SourceError(
                f"steerly workspace init refuses: the ledger of {root.name} holds {len(found)} orchestration records that are not closed ({names}); "
                "close all but one with basicly-tracker close, then run it again"
            )
        if found:
            record = str(found[0].get("record"))
            if found[0].get("status") not in goal.ACTIVE:
                raise SourceError(
                    f"steerly workspace init refuses: the orchestration record {names} is not active. "
                    f"Reopen it with: basicly-tracker update .basicly/ledger {record} --status open"
                )
            return record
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


def _folder(folder: Path) -> Path:
    try:
        root = folder.expanduser().resolve()
        outer = next((parent for parent in root.parents if (parent / ".git").exists()), None)
        if outer and not (root / ".git").exists():
            raise SourceError(f"steerly workspace init refuses {root}: it is inside the git repository {outer}. Run steerly workspace init {outer}, or name a folder outside it")
        if root.exists() and not root.is_dir():
            raise SourceError(f"steerly workspace init refuses {root}: it is a file. Name a folder, as in steerly workspace init acme")
        if (main := resolver.checkout(root)) != root:
            raise SourceError(f"steerly workspace init refuses {root}: it is a git worktree of {main}. Run steerly workspace init {main}")
        if holder := next((parent for parent in root.parents if any((parent / name).is_file() for name in (resolver.FILE, resolver.OLD_FILE))), None):
            raise SourceError(f"steerly workspace init refuses {root}: it is inside the workspace {holder}. A workspace holds projects, not another workspace")
        root.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError) as error:
        raise SourceError(f"steerly workspace init cannot make the folder {folder}: {error.strerror if isinstance(error, OSError) and error.strerror else error}") from None
    return root


def _listed(root: Path) -> None:
    path = root / resolver.FILE
    if not path.exists():
        try:
            path.parent.mkdir(exist_ok=True)
            path.write_text(resolver.EMPTY, encoding="utf-8")
        except OSError as error:
            raise SourceError(f"steerly workspace init cannot write {resolver.FILE}: {error.strerror or type(error).__name__}") from None
    resolver.projects(root)


def _checked(done: subprocess.CompletedProcess[str], what: str) -> subprocess.CompletedProcess[str]:
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise SourceError(f"{what} failed: {said[-1] if said else f'exit {done.returncode}'}")
    return done


def run_init(folder: str, prefix: str) -> int:
    try:
        print(init(Path(folder), prefix))
    except SourceError as error:
        print(f"steerly: {error}", file=sys.stderr)
        return 1
    return 0
