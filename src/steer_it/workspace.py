import contextlib
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import bundle, goal, guard, resolver
from steer_it.session import SourceError, ledger_write

LEDGER = bundle.LEDGER
CLAUDE_FILE = Path(".claude") / "CLAUDE.md"
CLAUDE_TEXT = "# CLAUDE.md\n\n@../AGENTS.md\n"
IGNORED = f"/{resolver.PRIVATE}/"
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
        raise SourceError(f"{argv[0]} is not on PATH. Install it, then run steer workspace init again") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"{argv[0]} gave no answer in 120 seconds. Run steer workspace init again") from None


def init(folder: Path, prefix: str = PREFIX, run: Run | None = None, ledger: goal.Open | None = None) -> str:
    run = run or _run
    ledger = ledger or goal.Ledger
    if not PREFIX_SHAPE.fullmatch(prefix):
        raise SourceError(f"steer workspace init refuses --prefix {prefix!r}: use lowercase letters and digits, starting with a letter, as in --prefix acme")
    root = _folder(folder)
    held = _held(ledger(root), root.name) if (root / LEDGER).exists() else ""
    if not held:
        ledger_write(root)
    if not (root / ".git").exists():
        _checked(run(["git", "init", "-q"], root), "git init")
    _listed(root)
    _private(root, run)
    if held:
        return held
    title = f"{goal.RECORD_PREFIX} {root.name}"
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
    return record


def _held(tracker: goal.Ledger, name: str) -> str:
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
            f"Reopen it with: steer ledger update {found[0].get('record')} --status open"
        )
    return str(found[0].get("record")) if found else ""


def add(path: Path, start: Path) -> list[str]:
    root = resolver.workspace(start)
    project = _project(path, root)
    name = project.relative_to(root).as_posix()
    if not name.isprintable():
        raise SourceError(f"steer workspace add refuses {name!r}: the path holds a character that cannot be printed")
    file = resolver.workspace_file(root).resolve()
    try:
        with _alone(file.parent):
            if project in [(root / listed).resolve() for listed in resolver.projects(root)]:
                return [f"{name} is in {resolver.FILE} already", _claude_file(project, name)]
            after = _with_entry(file.read_bytes().decode("utf-8"), name)
            if not (os.access(file, os.W_OK) and os.access(file.parent, os.W_OK)):
                raise SourceError(f"steer workspace add cannot write {resolver.FILE}: the file or its folder is read-only")
            said = _claude_file(project, name)
            fresh = file.with_name(f"{file.name}.new")
            fresh.write_bytes(after.encode("utf-8"))
            fresh.chmod(stat.S_IMODE(file.stat().st_mode))
            fresh.replace(file)
    except OSError as error:
        raise SourceError(f"steer workspace add cannot write {resolver.FILE}: {error.strerror or type(error).__name__}") from None
    return [f"{name} added to {resolver.FILE}", said]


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


def _project(path: Path, root: Path) -> Path:
    try:
        project = path.expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise SourceError(f"steer workspace add cannot read {str(path)!r} ({type(error).__name__})") from None
    if root not in project.parents:
        raise SourceError(f"steer workspace add refuses {project}: it is not a folder below the workspace {root}. Move the project there")
    if not guard.is_repository(project) or not _target(project / ".git").is_dir():
        raise SourceError(f"steer workspace add refuses {project}: it is no git repository. Name the top folder of the project")
    if (main := resolver.checkout(project)) != project:
        raise SourceError(f"steer workspace add refuses {project}: it is a git worktree. Name its main checkout {main}")
    if resolver.workspace_file(project).is_file():
        raise SourceError(f"steer workspace add refuses {project}: it is a workspace of its own. A workspace holds projects, not another workspace")
    return project


def _target(marker: Path) -> Path:
    if marker.is_dir():
        return marker
    try:
        return marker.parent / marker.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    except (OSError, ValueError) as error:
        raise SourceError(f"steer workspace add cannot read the .git file of {marker.parent} ({type(error).__name__})") from None


def _claude_file(project: Path, name: str) -> str:
    for found in (project / "CLAUDE.md", project / CLAUDE_FILE):
        if found.exists() or found.is_symlink():
            return f"{name} has a {found.relative_to(project)}; STEER-IT leaves it as it is"
    folder = (project / CLAUDE_FILE).parent
    if not folder.resolve().is_relative_to(project):
        raise SourceError(f"steer workspace add refuses {name}: its {folder.name} folder is a link to a place outside the project")
    try:
        folder.mkdir(exist_ok=True)
        (project / CLAUDE_FILE).write_text(CLAUDE_TEXT, encoding="utf-8")
    except OSError as error:
        raise SourceError(f"steer workspace add cannot write {CLAUDE_FILE} in {name}: {error.strerror or type(error).__name__}") from None
    return f"{CLAUDE_FILE} written in {name}, so that Claude Code reads its AGENTS.md; commit it there"


def _folder(folder: Path) -> Path:
    try:
        root = folder.expanduser().resolve()
        outer = next((parent for parent in root.parents if (parent / ".git").exists()), None)
        if outer and not (root / ".git").exists():
            raise SourceError(f"steer workspace init refuses {root}: it is inside the git repository {outer}. Run steer workspace init {outer}, or name a folder outside it")
        if root.exists() and not root.is_dir():
            raise SourceError(f"steer workspace init refuses {root}: it is a file. Name a folder, as in steer workspace init acme")
        if (main := resolver.checkout(root)) != root:
            raise SourceError(f"steer workspace init refuses {root}: it is a git worktree of {main}. Run steer workspace init {main}")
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


def _private(root: Path, run: Run) -> None:
    folders = resolver.new_private_folders(root)
    for place in (root / resolver.PRIVATE, *(root / resolver.PRIVATE / name for name in resolver.EARLIER)):
        if place.is_symlink() or (place.exists() and not place.is_dir()):
            raise SourceError(f"steer workspace init refuses {place}: it is not a folder of its own. Move it away, then run the command again")
    try:
        if not _ignored(root, run):
            _ignore(root / ".gitignore")
        if not _ignored(root, run):
            raise SourceError(f"Git does not ignore {resolver.PRIVATE} in {root}, so its private files could be committed. Make the last rule of .gitignore {IGNORED}, then run steer workspace init again")
        for folder in folders:
            folder.mkdir(mode=0o700, exist_ok=True)
            folder.chmod(0o700)
    except OSError as error:
        raise SourceError(f"steer workspace init cannot make {resolver.PRIVATE} or name it in .gitignore: {error.strerror or type(error).__name__}") from None


def _ignored(root: Path, run: Run) -> bool:
    return run(["git", "check-ignore", "-q", "--no-index", str(resolver.PRIVATE / resolver.LESSONS / "any")], root).returncode == 0


def _ignore(file: Path) -> None:
    if file.is_symlink():
        raise SourceError(f"{file} is a link, and Git does not read it. Put a file there with the line {IGNORED}, then run steer workspace init again")
    held = file.read_bytes() if file.exists() else b""
    end = b"\r\n" if b"\r\n" in held else b"\n"
    with file.open("ab") as rules:
        rules.write((b"" if not held or held.endswith(b"\n") else end) + IGNORED.encode() + end)


def _checked(done: subprocess.CompletedProcess[str], what: str) -> subprocess.CompletedProcess[str]:
    if done.returncode != 0:
        raise SourceError(f"{what} failed: {bundle.reason(done)}")
    return done


def run_init(folder: str, prefix: str) -> int:
    try:
        print(init(Path(folder), prefix))
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def run_add(path: str) -> int:
    try:
        print("\n".join(add(Path(path), Path.cwd())))
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0
