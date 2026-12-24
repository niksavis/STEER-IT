import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from steer_it import beside, consent, engine, goal, guard, home, resolver, workspace
from steer_it.session import SourceError

PERSON = "steer: only a person in a terminal can run steer setup, because it asks before it writes. Run it there yourself"
PACKAGES = {"apt": "sudo apt install", "dnf": "sudo dnf install", "pacman": "sudo pacman -S"}
AGENTS = {
    "claude": ("Claude Code", "https://code.claude.com/docs/en/setup"),
    "codex": ("Codex", "https://developers.openai.com/codex/cli"),
    "copilot": ("Copilot", "https://docs.github.com/en/copilot/how-tos/copilot-cli/install-copilot-cli"),
}
NO_AGENT = "steer: STEER-IT found none of the three agent tools. Install one of them and sign in to it, then run steer setup again. Nothing was written."
NO_GIT = "steer: STEER-IT needs git. Install it, then run steer setup again. Nothing was written."
WRITES = {
    ".git": "a Git repository for the workspace",
    str(workspace.LEDGER): "the tracker, for goals and tasks",
    str(resolver.FILE.parent): "the list of your projects",
    str(resolver.PRIVATE): "private notes of STEER-IT, which Git does not show",
}
MOST_NAMES = 20
AGAIN = "Run steer setup again: it goes on with what is missing."
OTHER_COCKPIT = "steer: another terminal shows a cockpit that does not know this workspace. Press q there, then run steer setup again."
STILL_RUNS = "steer: the cockpit that does not know this workspace got the signal to end and still runs. Run steer setup again in a moment."
TRUST = """\
Claude Code starts no session in a folder until you trust it there. In another terminal, run each line below.
Sign in when it asks, answer that you trust the folder, then type /exit. Skip a line where you did this before."""
NOT_TRUSTED = "If Claude Code says Workspace not trusted, run claude once in that folder and answer that you trust it."


def run(folder: str) -> int:
    if consent.by_an_agent() or not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout)):
        print(PERSON, file=sys.stderr)
        return 1
    try:
        return _set_up(Path(folder))
    except SourceError as error:
        print(f"steer: {visible(str(error))}", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print(f"\nsteer: stopped. {AGAIN}", file=sys.stderr)
    return 1


def _set_up(folder: Path) -> int:
    if refusal := _tools():
        print(refusal, file=sys.stderr)
        return 1
    root, why = _root(folder)
    fresh = not resolver.workspace_file(root).is_file()
    missing = _missing(root)
    found, left_out = _projects(root)
    print(f"\nWorkspace: {root}{why}")
    for name, reason in left_out:
        print(f"  left out: {visible(name)}, because {visible(reason)}")
    changed = False
    if missing or found:
        _show(root, missing, found)
        if not _yes("Write this?"):
            print("Nothing was written.")
            if missing:
                return 0
        else:
            _write(root, missing, found)
            changed = True
    instructed = _instruct(root)
    if changed:
        _trust(root)
    elif not missing and not found and not instructed:
        print(f"nothing to change. {NOT_TRUSTED if shutil.which('claude') else ''}".rstrip())
    return _open(root, fresh)


def visible(text: str) -> str:
    return "".join(letter if letter.isprintable() else ascii(letter)[1:-1] for letter in text)


def _yes(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


def _tools() -> str:
    print("Tools")
    git = _tool("git", "STEER-IT cannot make a workspace")
    _tmux()
    _tool("bwrap", "Codex and Copilot cannot start", "bubblewrap")
    agents = [_agent(program, *named) for program, named in AGENTS.items()]
    return NO_GIT if not git else NO_AGENT if not any(agents) else ""


def _tool(program: str, without: str, package: str = "") -> bool:
    name = package or program
    there = shutil.which(program) is not None
    print(f"  {name}: " + ("found" if there else f"missing, so {without}. {_install(name)}"))
    return there


def _tmux() -> None:
    least = ".".join(map(str, engine.LEAST))
    version = _tmux_version()
    if version and version >= engine.LEAST:
        print("  tmux: found")
        return
    state = f"{'.'.join(map(str, version))} is older than {least}" if version else "its version is unknown" if shutil.which("tmux") else "missing"
    print(f"  tmux: {state}, so the cockpit has no tabs. STEER-IT needs {least} or later. {_install('tmux')}")


def _tmux_version() -> tuple[int, int] | None:
    if not shutil.which("tmux"):
        return None
    try:
        return engine.TmuxEngine(engine.folder()).version()
    except (engine.EngineError, OSError, subprocess.SubprocessError):
        return None


def _install(package: str) -> str:
    manager = next((name for name in PACKAGES if shutil.which(name)), None)
    return f"To install it: {PACKAGES[manager]} {package}" if manager else f"Install the package {package}"


def _agent(program: str, name: str, page: str) -> bool:
    there = shutil.which(program) is not None
    print(f"  {name}: " + ("found" if there else f"not found. To install it: {page}"))
    return there


def _root(folder: Path) -> tuple[Path, str]:
    try:
        start = folder.expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise SourceError(f"steer setup cannot read {str(folder)!r} ({type(error).__name__})") from None
    if not start.is_dir():
        raise SourceError(f"steer setup finds no folder {start}. Name the folder that holds your projects")
    if not str(start).isprintable():
        raise SourceError(f"steer setup refuses {start}: the path holds a character that cannot be printed. Rename the folder")
    try:
        return resolver.workspace(start), ""
    except resolver.NoWorkspace:
        return _new_root(start)


def _new_root(start: Path) -> tuple[Path, str]:
    _refuse_home(start)
    if _projects(start)[0]:
        if not (start / ".git").exists() and (outer := guard.repository(start)):
            raise SourceError(f"steer setup refuses {start}: it is inside the Git repository {outer}. Name a folder outside it that holds your projects")
        return start, ""
    inside = guard.repository(start)
    if inside is None:
        raise SourceError(f"steer setup finds no Git project directly in {start}. Name the folder that holds your projects, as in steer setup FOLDER. For a new project, run git init in its folder first")
    project = resolver.checkout(inside)
    _refuse_home(project)
    above = project.parent
    if _holds_home(above) or guard.repository(above):
        return project, f"\n{project.name} is a project, and the folder above it cannot be a workspace, so the project is the workspace itself."
    return above, f"\n{project.name} is a project, so the folder above it becomes the workspace."


def _holds_home(folder: Path) -> bool:
    person = Path.home().resolve()
    return folder == person or folder in person.parents


def _refuse_home(folder: Path) -> None:
    if _holds_home(folder):
        raise SourceError(f"steer setup refuses {folder}: your home folder and the folders above it cannot be a workspace. Name the folder that holds your projects, or one project, as in steer setup FOLDER")


def _missing(root: Path) -> list[str]:
    there = {
        ".git": (root / ".git").exists(),
        str(workspace.LEDGER): workspace.has_ledger(root) and bool(workspace.orchestration_record(goal.Ledger(root), root.name)),
        str(resolver.FILE.parent): resolver.workspace_file(root).is_file(),
        str(resolver.PRIVATE): resolver.has_private_folder(root),
    }
    return [name for name in WRITES if not there[name]]


def _entries(root: Path) -> list[Path]:
    try:
        return sorted(root.iterdir())
    except OSError as error:
        raise SourceError(f"steer setup cannot read {root}: {error.strerror or type(error).__name__}") from None


def _projects(root: Path) -> tuple[list[str], list[tuple[str, str]]]:
    listed = {(root / name).resolve() for name in resolver.projects(root)} if resolver.workspace_file(root).is_file() else set()
    found, left_out = [], []
    for child in _entries(root):
        if child.name == ".git" or not os.path.lexists(child / ".git") or child.resolve() in listed:
            continue
        if reason := _why_not(child, root):
            left_out.append((child.name, reason))
        else:
            found.append(child.name)
    return found, left_out


def _why_not(child: Path, root: Path) -> str:
    if child.is_symlink():
        return "it is a link"
    if not child.name.isprintable():
        return "its name holds a character that cannot be printed"
    try:
        workspace.project(child, root)
    except SourceError as error:
        return str(error).partition(f"{child}: ")[2] or str(error)
    return ""


def _show(root: Path, missing: list[str], found: list[str]) -> None:
    listing = str(resolver.FILE.parent)
    names = missing if listing in missing or not found else [*missing, listing]
    wide = max(map(len, names))
    print("STEER-IT writes in this folder:")
    for name in names:
        print(f"  {name:{wide}}  {WRITES[name]}")
    if found:
        print("These Git projects go on the list and stay repositories of their own:")
        for name in found:
            print(f"  {name}")
    print("STEER-IT commits nothing.")
    if ".git" in missing and (plain := _plain(root)):
        more = f" and {len(plain) - MOST_NAMES} more" if len(plain) > MOST_NAMES else ""
        print(f"These are no Git projects, so the new repository could take them up when you commit there later: {', '.join(plain[:MOST_NAMES])}{more}")


def _plain(root: Path) -> list[str]:
    own = {Path(name).parts[0] for name in WRITES}
    return [visible(child.name) for child in _entries(root) if child.name not in own and not os.path.lexists(child / ".git")]


def _write(root: Path, missing: list[str], found: list[str]) -> None:
    try:
        if missing:
            workspace.init(root)
        for name in found:
            workspace.add(root / name, root, instruct=False)
        if left := _missing(root):
            raise SourceError(f"{', '.join(left)} is still missing in {root}")
    except SourceError as error:
        raise SourceError(f"{error}. {AGAIN}") from None
    print("Done.")


def _instruct(root: Path) -> bool:
    waiting = [name for name in resolver.projects(root) if workspace.wants_claude_file((root / name).resolve())]
    if not waiting:
        return False
    print("\nClaude Code reads the AGENTS.md of a project only through a CLAUDE.md. STEER-IT can write that file, with one line that names AGENTS.md:")
    for name in waiting:
        print(f"  {name}/{workspace.CLAUDE_FILE}")
    if not _yes("Write this in your projects?"):
        print("Your projects are unchanged.")
        return True
    for name in waiting:
        print(workspace.claude_file((root / name).resolve(), name))
    return True


def _trust(root: Path) -> None:
    if not shutil.which("claude"):
        return
    print(f"\n{TRUST}")
    for place in (root, *(root / name for name in _chosen(resolver.projects(root)))):
        print(f"  {command(place, 'claude')}")
    print(f"For another project, do the same before its first session.\nTo open the cockpit later: {command(root, 'steer')}")
    input("Press Enter to open the cockpit. ")


def command(place: Path, program: str) -> str:
    return f"cd {shlex.quote(str(place))} && {program}"


def _chosen(names: list[str]) -> list[str]:
    if len(names) < 2:
        return names
    print("Your projects:")
    for number, name in enumerate(names, 1):
        print(f"  {number}  {name}")
    while True:
        words = input("Which do you want to use now? Type the numbers, as in 1 2, or press Enter for none: ").replace(",", " ").split()
        if all(word.isascii() and word.isdigit() and 1 <= int(word) <= len(names) for word in words):
            return [name for number, name in enumerate(names, 1) if str(number) in {str(int(word)) for word in words}]
        print(f"Type numbers from 1 to {len(names)}.")


def _open(root: Path, fresh: bool) -> int:
    if beside.name():
        print(f"Open the cockpit with: steer beside {beside.name()}")
        return 0
    os.chdir(root)
    if refusal := _end_other_cockpit(root, fresh):
        print(refusal, file=sys.stderr)
        return 1
    return home.host()


def _end_other_cockpit(root: Path, fresh: bool) -> str:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if home.unfit(hosting):
            return ""
        with hosting.turn():
            found = hosting.cockpit()
            if found is None or (not fresh and _knows(found.pid, root)):
                return ""
            if hosting.attached():
                return OTHER_COCKPIT
            return "" if hosting.end_cockpit(found) else STILL_RUNS
    except (engine.EngineError, OSError, subprocess.SubprocessError):
        return ""


def _knows(pid: int, root: Path) -> bool:
    try:
        return resolver.workspace(Path(f"/proc/{pid}/cwd").resolve(strict=True)) == root
    except SourceError:
        return False
    except OSError:
        return True
