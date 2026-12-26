import contextlib
import fcntl
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import bundle, clones, goal, guard, resolver
from steer_it.session import SourceError, ledger_write, not_started

LEDGER = bundle.LEDGER
CLAUDE_FILE = Path(".claude") / "CLAUDE.md"
CLAUDE_TEXT = "# CLAUDE.md\n\n@../AGENTS.md\n"
AGENTS_FILE = "AGENTS.md"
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
    except OSError as error:
        raise SourceError(not_started(argv[0], error, f"{argv[0]} is not on PATH. Install it, then run steer workspace init again")) from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"{argv[0]} gave no answer in 120 seconds. Run steer workspace init again") from None


def init(folder: Path, prefix: str | None = None, run: Run | None = None, ledger: goal.Open | None = None) -> str:
    run = run or _run
    ledger = ledger or goal.Ledger
    if prefix is not None and not PREFIX_SHAPE.fullmatch(prefix):
        raise SourceError(f"steer workspace init refuses --prefix {prefix!r}: use lowercase letters and digits, starting with a letter, as in --prefix acme")
    root = _folder(folder)
    held = orchestration_record(ledger(root), root.name) if has_ledger(root) else ""
    if prefix or not held:
        ledger_write(root)
    if not (root / ".git").exists():
        _checked(run(["git", "init", "-q"], root), "git init")
    _listed(root)
    resolver.make_private_folder(root)
    resolver.refuse_two_folders(root)
    fresh = not has_ledger(root)
    if prefix and not fresh and clones.ready(root):
        clones.refuse_guess(root, prefix, lambda: held)
    if held:
        return held
    prefix = prefix or clones.prefix_here(root) or PREFIX
    title = f"{goal.RECORD_PREFIX} {root.name}"
    with bundle.writing(root):
        done = _checked(
            run(bundle.tracker("create", "--prefix", prefix, "--title", title, "--description", CONTEXT.format(name=root.name)), root),
            "the tracker",
        )
    try:
        record = json.loads(done.stdout).get("record")
    except (ValueError, AttributeError):
        record = None
    if not isinstance(record, str) or not record:
        raise SourceError("the tracker printed no record id. Run steer workspace init again")
    if fresh:
        clones.prepare(root, lambda: record)
    return record


def has_ledger(root: Path) -> bool:
    folder = root / LEDGER
    if not folder.is_dir():
        return folder.exists() or (root / bundle.CONFIG).is_file()
    held = list(folder.iterdir())
    return not held or bundle.vaulted(folder) or any(entry.name == "redirect" or (entry.name.startswith(("events-", "pending-")) and entry.suffix == ".jsonl" and entry.is_file() and entry.stat().st_size > 0) for entry in held)


def orchestration_record(tracker: goal.Ledger, name: str) -> str:
    found = [entry for entry in tracker.unclosed() if goal.title_of(entry).startswith(goal.RECORD_PREFIX)]
    names = ", ".join(f"{entry.get('record')} ({entry.get('status')})" for entry in found)
    if len(found) > 1:
        raise SourceError(
            f"steer workspace init refuses: the ledger of {name} holds {len(found)} orchestration records that are not closed ({names}); "
            "close all but one with steer ledger close, then run it again"
        )
    if found and found[0].get("status") not in goal.ACTIVE:
        raise SourceError(
            f"steer workspace init refuses: the orchestration record {names} is not active. "
            f"Reopen it with: steer ledger update {shlex.quote(str(found[0].get('record')))} --status open"
        )
    return str(found[0].get("record")) if found else ""


def add(path: Path, start: Path, instruct: bool = True) -> list[str]:
    root = resolver.workspace(start)
    listed = project(path, root)
    name = listed.relative_to(root).as_posix()
    if not name.isprintable():
        raise SourceError(f"steer workspace add refuses {name!r}: the path holds a character that cannot be printed")
    file = resolver.workspace_file(root).resolve()
    try:
        with _alone(file.parent):
            if listed in [(root / other).resolve() for other in resolver.projects(root)]:
                return [f"{name} is in {resolver.FILE} already", *([claude_file(listed, name)] if instruct else [])]
            after = _with_entry(file.read_bytes().decode("utf-8"), name)
            if not (os.access(file, os.W_OK) and os.access(file.parent, os.W_OK)):
                raise SourceError(f"steer workspace add cannot write {resolver.FILE}: the file or its folder is read-only")
            said = [claude_file(listed, name)] if instruct else []
            fresh = file.with_name(f"{file.name}.new")
            fresh.write_bytes(after.encode("utf-8"))
            fresh.chmod(stat.S_IMODE(file.stat().st_mode))
            fresh.replace(file)
    except OSError as error:
        raise SourceError(f"steer workspace add cannot write {resolver.FILE}: {error.strerror or type(error).__name__}") from None
    return [f"{name} added to {resolver.FILE}", *said]


@contextlib.contextmanager
def _alone(folder: Path) -> Iterator[None]:
    handle = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)


def _with_entry(before: str, name: str) -> str:
    end = "\r\n" if "\r\n" in before else "\n"
    entry = end.join(["[[project]]", f"path = {json.dumps(name, ensure_ascii=False)}", ""])
    after = f"{before.rstrip()}{end}{end}{entry}" if before.strip() else entry
    try:
        tomllib.loads(after)
    except tomllib.TOMLDecodeError:
        raise SourceError(f"steer workspace add cannot add an entry to {resolver.FILE}. Write each project there as [[project]] with path, then run it again") from None
    return after


def project(path: Path, root: Path) -> Path:
    try:
        found = path.expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise SourceError(f"steer workspace add cannot read {str(path)!r} ({type(error).__name__})") from None
    if root not in found.parents:
        raise SourceError(f"steer workspace add refuses {found}: it is not a folder below the workspace {root}. Move the project there")
    if not guard.is_repository(found) or not _target(found / ".git").is_dir():
        raise SourceError(f"steer workspace add refuses {found}: it is no git repository. Name the top folder of the project")
    if (main := resolver.checkout(found)) != found:
        raise SourceError(f"steer workspace add refuses {found}: it is a git worktree. Name its main checkout {main}")
    if resolver.workspace_file(found).is_file():
        raise SourceError(f"steer workspace add refuses {found}: it is a workspace of its own. A workspace holds projects, not another workspace")
    return found


def _target(marker: Path) -> Path:
    if marker.is_dir():
        return marker
    try:
        return marker.parent / marker.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    except (OSError, ValueError) as error:
        raise SourceError(f"steer workspace add cannot read the .git file of {marker.parent} ({type(error).__name__})") from None


def wants_claude_file(project: Path) -> bool:
    held = any(os.path.lexists(project / place) for place in ("CLAUDE.md", CLAUDE_FILE))
    folder = (project / CLAUDE_FILE).parent
    return (project / AGENTS_FILE).is_file() and not held and not folder.is_symlink() and (folder.is_dir() or not folder.exists())


def claude_file(project: Path, name: str) -> str:
    for found in (project / "CLAUDE.md", project / CLAUDE_FILE):
        if found.exists() or found.is_symlink():
            return f"{name} has a {found.relative_to(project)}; STEER-IT leaves it as it is"
    folder = (project / CLAUDE_FILE).parent
    if not folder.resolve().is_relative_to(project):
        raise SourceError(f"steer workspace add refuses {name}: its {folder.name} folder is a link to a place outside the project")
    if not (project / AGENTS_FILE).is_file():
        return f"{name} has no {AGENTS_FILE}, so STEER-IT writes no {CLAUDE_FILE} there"
    try:
        folder.mkdir(exist_ok=True)
        with open(project / CLAUDE_FILE, "x", encoding="utf-8") as file:
            file.write(CLAUDE_TEXT)
    except OSError as error:
        raise SourceError(f"STEER-IT cannot write {CLAUDE_FILE} in {name}: {error.strerror or type(error).__name__}") from None
    return f"{CLAUDE_FILE} written in {name}, so that Claude Code reads its AGENTS.md; commit it there"


def _folder(folder: Path) -> Path:
    try:
        root = folder.expanduser().resolve()
        outer = next((parent for parent in root.parents if (parent / ".git").exists()), None)
        if outer and not (root / ".git").exists():
            raise SourceError(f"steer workspace init refuses {root}: it is inside the git repository {outer}. Run steer workspace init {shlex.quote(str(outer))}, or name a folder outside it")
        if root.exists() and not root.is_dir():
            raise SourceError(f"steer workspace init refuses {root}: it is a file. Name a folder, as in steer workspace init acme")
        if (main := resolver.checkout(root)) != root:
            raise SourceError(f"steer workspace init refuses {root}: it is a git worktree of {main}. Run steer workspace init {shlex.quote(str(main))}")
        if holder := next((parent for parent in root.parents if any((parent / name).is_file() for name in (resolver.FILE, resolver.LEGACY_FILE, resolver.OLD_FILE))), None):
            raise SourceError(f"steer workspace init refuses {root}: it is inside the workspace {holder}. A workspace holds projects, not another workspace")
        if not (root / LEDGER).exists():
            ledger_write(root)
        root.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError) as error:
        raise SourceError(f"steer workspace init cannot make the folder {folder}: {error.strerror if isinstance(error, OSError) and error.strerror else error}") from None
    return root


def _listed(root: Path) -> None:
    path = resolver.workspace_file(root)
    if not path.exists():
        try:
            path.parent.mkdir(exist_ok=True)
            path.write_text(resolver.EMPTY, encoding="utf-8")
        except OSError as error:
            raise SourceError(f"steer workspace init cannot write {resolver.FILE}: {error.strerror or type(error).__name__}") from None
    resolver.projects(root)


def _checked(done: subprocess.CompletedProcess[str], what: str) -> subprocess.CompletedProcess[str]:
    if done.returncode != 0:
        raise SourceError(f"{what} failed: {bundle.reason(done)}")
    return done


def run_init(folder: str, prefix: str | None) -> int:
    try:
        record = init(Path(folder), prefix)
        print(record, flush=True)
        root = Path(folder).expanduser().resolve()
        print(*_git_rules(root, record, prefix or ""), _next_step(root), sep="\n", file=sys.stderr)
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _git_rules(root: Path, record: str, prefix: str) -> list[str]:
    try:
        return clones.inspect(root, record, prefix)
    except SourceError as error:
        return [f"steer: {error}"]


def _next_step(root: Path) -> str:
    place = shlex.quote(str(root)) if str(root).isprintable() else "FOLDER"
    enter = "" if _is_here(root) else f"cd {place} && "
    if resolver.projects(root):
        return f"Next, open the cockpit:\n  {enter}steer"
    return f"Next, for each Git project in this workspace:\n  {enter}steer workspace add PROJECT\nThen open the cockpit:\n  {enter}steer"


def _is_here(root: Path) -> bool:
    try:
        return root.samefile(os.curdir)
    except OSError:
        return False


def run_add(path: str) -> int:
    try:
        print("\n".join(add(Path(path), Path.cwd())))
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0
