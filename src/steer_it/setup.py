import contextlib
import json
import os
import pwd
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from steer_it import beside, bundle, clones, consent, engine, goal, guard, home, note_files, notes, private_notes, resolver, sealed, seat, shared, workspace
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
RULES = str(workspace.LEDGER / ".gitattributes")
WRITES = {
    ".git": "a Git repository for the workspace",
    bundle.CONFIG: "the address of the repository that holds your tasks",
    str(workspace.LEDGER): "the tracker, for goals and tasks",
    RULES: "rules for Git, so that it can join the tasks of two computers",
    str(resolver.FILE.parent): "the list of your projects",
    str(resolver.PRIVATE): "private notes of STEER-IT, which Git does not show",
}
LISTINGS = (resolver.FILE.parent, resolver.LEGACY_FILE.parent)
FOLDERS = (Path(".basicly"), workspace.LEDGER, *LISTINGS, resolver.PRIVATE)
ELSEWHERE = (bundle.CONFIG, f".basicly/{bundle.CONFIG}", str(workspace.LEDGER / bundle.CONFIG), str(workspace.LEDGER / "redirect"))
MOST_NAMES = 20
GPG_SECONDS = 20
MOST_BYTES = 1 << 30
MOST_LINE = 1 << 24
INNER_LEVELS = 3
LEDGER_FILES = ("checkpoint-", "events-", "pending-")
AGAIN = "Run steer setup again: it goes on with what is missing."
OTHER_COCKPIT = "steer: another terminal shows a cockpit that does not know this workspace. Press q there, then run steer setup again."
STILL_RUNS = "steer: the cockpit that does not know this workspace got the signal to end and still runs. Run steer setup again in a moment."
TRUST = """\
Claude Code starts no session in a folder until you trust it there. In another terminal, run each line below.
Sign in when it asks, answer that you trust the folder, then type /exit. Skip a line where you did this before."""
NOTES = """\
Sessions keep notes with steer facts add. STEER-IT can share those that are not private with your other computers.
If you say yes, these notes leave this computer and go to the private repository {address}, on a branch of their own with the name steer-notes:
  {open} of this computer, and each later one. Everyone who can read that repository can read them.
  A note that you delete later stays in the history of that repository.
  {private}."""
PRIVATE_HERE = "Private notes stay on this computer: {number}"
PRIVATE_THERE = "Your private notes go there too, locked with the key of this computer: {number}"
PRIVATE_NOTES = """\
STEER-IT can also share your private notes with your other computers. gpg locks them with a key before they leave this computer.
If you say yes, they go to the private repository {address}, next to the other notes:
  {private} of this computer, and each later one. Nobody can read them there without the key.
  Everyone who can read that repository sees that locked files exist, how large they are and when they change.
  A private note that you delete later stays in the history of that repository, locked. Whoever gets the key can read also the old ones.
  The key lies in a file of your user on this computer. Codex and Copilot sessions see neither the key nor a private note. A Claude Code session can read both."""
PRIVATE_STAY = "Your private notes stay on this computer. {reason}"
NO_GPG = "To share them locked with a key, STEER-IT needs gpg, and it does not work here. {install}, then run: steer setup {folder} --share {address}"
OTHER_KEY = """\
Another computer already has a key for private notes there. Type the key that steer facts key prints on that computer.
Press Enter alone to stop. Type new to make another key, when nobody has the key any more: then nobody can open what is there now."""
MADE = """\
Your private notes have a key now. To see it, run: steer facts key
Keep it in your password manager: without it and without this computer nobody can open the notes. Your other computer asks for it in steer setup."""
NOTES_UNTESTED = "STEER-IT could not test whether everyone can read {address}, so no note goes there. To test it again, run: steer setup {folder} --share {address}"
NOT_TRUSTED = "If Claude Code says Workspace not trusted, run this once in another terminal and answer that you trust the folder: {command}\nDo the same in the folder of each project that you use."

type Change = tuple[str, int, str, dict[str, object]]


def run(folder: str, share: str = "", earlier: bool = False) -> int:
    if not earlier and (consent.by_an_agent() or not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))):
        print(PERSON, file=sys.stderr)
        return 1
    try:
        if earlier:
            print(shared.earlier(_root(Path(folder))[0]))
            return 0
        return _set_up(Path(folder), share)
    except SourceError as error:
        print(f"steer: {visible(str(error))}", file=sys.stderr)
    except OSError as error:
        print(f"steer: steer setup cannot use {visible(str(error.filename or 'a file'))}: {error.strerror or type(error).__name__}", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print(f"\nsteer: stopped. {AGAIN}", file=sys.stderr)
    return 1


def _set_up(folder: Path, share: str) -> int:
    if refusal := _tools():
        print(refusal, file=sys.stderr)
        return 1
    root, why = _root(folder)
    with shared.Sending(root) as sending:
        if not share and not sending.settled():
            raise SourceError(f"steer setup has not finished sending the tasks of {root} to a shared repository. To finish, run: {bundle.sharing(root)}")
        plan = shared.plan(root, share, _choose_workspace) if share else None
        if (plan and plan.done) or (root / bundle.ARCHIVE).is_dir():
            shared.read(root)
        joins = plan if plan and plan.joins else None
        missing = _missing(root, joins is not None)
        found, left_out = _projects(root)
        if missing or found:
            _refuse_unsafe(root, missing, plan is not None and plan.done)
        print(f"\nWorkspace: {root}{why}")
        for name, reason in left_out:
            print(f"  left out: {visible(name)}, because {visible(reason)}")
        changed = False
        if missing or found:
            _show(root, missing, found)
            if joins:
                print(f"The tasks here are then those of {joins.address}: {joins.there} so far. {shared.LATER.format(address=joins.address)}")
                if not joins.tested:
                    print(shared.UNTESTED)
            if not _yes("Write this?"):
                print("Nothing was written.")
                if missing:
                    return 0
            else:
                _write(root, missing, found, joins)
                changed = True
        if plan and not plan.joins and not plan.done:
            changed = _send(root, plan, sending) or changed
        elif plan:
            if plan.joins:
                shared.read(root)
            sending.finish()
            print(f"This workspace shares its tasks through {plan.address}.")
        elif not _elsewhere(root):
            print(shared.ONLY_HERE.format(folder=shlex.quote(str(root))))
    _offer_notes(root, asked=bool(share))
    _offer_private_notes(root, asked=bool(share))
    instructed = _instruct(root)
    if changed or instructed:
        _trust(root)
    else:
        if not missing and not found:
            print("nothing to change.", *clones.hints(root), sep="\n")
        if shutil.which("claude"):
            print(NOT_TRUSTED.format(command=command(root, "claude")))
    return _open(root)


def _send(root: Path, plan: shared.Plan, sending: shared.Sending) -> bool:
    print(f"\n{shared.told(root, plan)}")
    if not _yes("Send the tasks?"):
        print("Nothing was sent now. Your tasks stay on this computer.")
        return False
    print("Sending the tasks. This can take a minute.")
    try:
        sending.send(plan)
    except shared.AsideError:
        raise
    except SourceError as error:
        raise SourceError(f"{error}. Your tasks are still on this computer. When the cause is gone, run steer setup with --share again: it goes on where it stopped") from None
    print(f"Done. On your other computer, run this for the folder that holds your projects:\n  steer setup FOLDER --share {shlex.quote(plan.address)}")
    return True


def _offer_notes(root: Path, asked: bool) -> None:
    address = shared.address_of(root)
    if not address or notes.address() or notes.answered() and not asked:
        return
    try:
        if not shared.refuse_public(address, "notes"):
            raise SourceError(NOTES_UNTESTED.format(address=shlex.quote(address), folder=shlex.quote(str(root))))
    except SourceError as error:
        print(f"Your notes stay on this computer. {error}")
        return
    locks = bool(private_notes.key(address))
    private = (PRIVATE_THERE if locks else PRIVATE_HERE).format(number=_notes(notes.counts()[1]))
    print(f"\n{NOTES.format(address=address, open=_notes(notes.counts()[0]), private=private)}")
    if not _yes("Share these notes?" if locks else "Share the notes that are not private?"):
        notes.choose("")
        print("Your notes stay on this computer.")
        return
    notes.choose(address)
    if notes.sync():
        print("The next session start or steer facts sync tries it again.")


def _offer_private_notes(root: Path, asked: bool) -> None:
    address = notes.address()
    if not address or address != shared.address_of(root) or private_notes.key() or private_notes.answered() and not asked:
        return
    where = {"address": shlex.quote(address), "folder": shlex.quote(str(root))}
    if not sealed.works(note_files.folder(), time.monotonic() + GPG_SECONDS):
        print(PRIVATE_STAY.format(reason=NO_GPG.format(install=_install("gnupg"), **where)))
        return
    try:
        if not shared.refuse_public(address, "notes"):
            raise SourceError(NOTES_UNTESTED.format(**where))
        print(f"\n{PRIVATE_NOTES.format(address=address, private=_notes(notes.counts()[1]))}")
        if not _yes("Share the private notes, locked with a key?"):
            private_notes.choose("")
            print(PRIVATE_STAY.format(reason="").strip())
            return
        there = notes.locked_files()
        given = private_notes.held_key()
        if given and there and not private_notes.opens(there, given, time.monotonic() + GPG_SECONDS):
            raise SourceError(private_notes.OTHER_KEY.format(file=note_files.place(private_notes.FILE), address=address))
        given = given or (_typed_key(there) if there else sealed.new_key())
    except SourceError as error:
        print(PRIVATE_STAY.format(reason=error))
        return
    if not given:
        print(PRIVATE_STAY.format(reason="").strip())
        return
    private_notes.choose(given)
    if notes.sync():
        print("The next session start or steer facts sync tries it again.")
    if not there or not private_notes.opens(there, given, time.monotonic() + GPG_SECONDS):
        print(MADE)


def _typed_key(there: dict[str, bytes]) -> str:
    print(OTHER_KEY)
    while words := input("The key: ").strip():
        if words.lower() == "new":
            return sealed.new_key()
        if not (given := sealed.typed(words)):
            print("This is no key of STEER-IT, or one letter is wrong. Nothing was written.")
        elif not private_notes.opens(there, given, time.monotonic() + GPG_SECONDS):
            print("This key opens none of the private notes there. Nothing was written.")
        else:
            return given
    return ""


def _notes(number: int) -> str:
    return f"{number} {'note' if number == 1 else 'notes'}"


def _choose_workspace(names: dict[str, str]) -> str:
    print("\nThe repository holds the tasks of more than one workspace:")
    prefixes = sorted(names)
    for number, prefix in enumerate(prefixes, 1):
        print(f"  {number}  {visible(names[prefix])} ({prefix})")
    while True:
        word = input("Which one do you want to use here? Type its number: ").strip()
        if word.isascii() and word.isdigit() and 1 <= int(word) <= len(prefixes):
            return prefixes[int(word) - 1]
        print(f"Type a number from 1 to {len(prefixes)}.")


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
    _refuse_unprintable(start)
    try:
        root, why = resolver.workspace(start), ""
    except resolver.NoWorkspace:
        root, why = _new_root(start)
        _refuse_inner_workspace(root)
    _refuse_unprintable(root)
    return root, why


def _refuse_unprintable(folder: Path) -> None:
    if not str(folder).isprintable():
        raise SourceError(f"steer setup refuses {folder}: the path holds a character that cannot be printed. Rename the folder")


def _refuse_inner_workspace(root: Path) -> None:
    if inner := _inner_workspace(root):
        name = inner.relative_to(root)
        raise SourceError(
            f"steer setup refuses {root}: {name} in it is a workspace of its own, and a workspace cannot hold another one. "
            f"To use {name}, run steer setup {shlex.quote(str(inner))}. To use {root.name}, move {resolver.workspace_file(inner).parent} away first"
        )


def _inner_workspace(root: Path) -> Path | None:
    level = [root]
    for _ in range(INNER_LEVELS):
        level = [child for folder in level for child in _folders(folder)]
        if inner := next((child for child in level if resolver.workspace_file(child).is_file()), None):
            return inner
        level = [child for child in level if not os.path.lexists(child / ".git")]
    return None


def _folders(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as entries:
            return sorted(Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []


def _new_root(start: Path) -> tuple[Path, str]:
    _refuse_home(start)
    itself = guard.is_repository(start)
    if any(not itself or (start / name / ".git").is_dir() for name in _projects(start)[0]):
        if not itself and (outer := guard.repository(start)):
            raise SourceError(f"steer setup refuses {start}: it is inside the Git repository {outer}. Name a folder outside it that holds your projects")
        if itself and _can_hold(start.parent):
            return start, f"\n{start.name} is a Git repository that holds other projects, so it becomes the workspace itself. To use the folder above it, answer n and run: steer setup {shlex.quote(str(start.parent))}"
        return start, ""
    inside = guard.repository(start)
    if inside is None:
        raise SourceError(f"steer setup finds no Git project directly in {start}. Name the folder that holds your projects, as in steer setup FOLDER. For a new project, run git init in its folder first")
    project = resolver.checkout(inside)
    _refuse_unprintable(project)
    _refuse_home(project)
    above = project.parent
    if not _can_hold(above):
        return project, f"\n{project.name} is a project, and the folder above it cannot be a workspace, so the project is the workspace itself."
    return above, f"\n{project.name} is a project, so the folder above it becomes the workspace."


def _can_hold(folder: Path) -> bool:
    return not _holds_home(folder) and guard.repository(folder) is None and os.access(folder, os.W_OK | os.X_OK)


def _holds_home(folder: Path) -> bool:
    return any(folder == person or folder in person.parents for person in _homes())


def _homes() -> list[Path]:
    named = [os.environ.get("HOME", "")]
    with contextlib.suppress(KeyError):
        named.append(pwd.getpwuid(os.getuid()).pw_dir)
    if not any(named):
        raise SourceError("steer setup finds no home folder for you, so it cannot tell which folder is safe. Set HOME, then run it again")
    return [Path(name).resolve() for name in named if name]


def _refuse_home(folder: Path) -> None:
    if _holds_home(folder):
        raise SourceError(f"steer setup refuses {folder}: your home folder and the folders above it cannot be a workspace. Name the folder that holds your projects, or one project, as in steer setup FOLDER")


def _missing(root: Path, joins: bool = False) -> list[str]:
    tracked = joins or bool(_elsewhere(root)) or _has_record(root / workspace.LEDGER)
    there = {
        ".git": guard.is_repository(root),
        bundle.CONFIG: not joins,
        str(workspace.LEDGER): tracked,
        RULES: not tracked or (guard.is_repository(root) and clones.ready(root)),
        str(resolver.FILE.parent): resolver.workspace_file(root).is_file(),
        str(resolver.PRIVATE): resolver.has_private_folder(root),
    }
    return [name for name in WRITES if not there[name]]


def _elsewhere(root: Path) -> str:
    return next((name for name in ELSEWHERE if os.path.lexists(root / name)), "")


def _has_record(ledger: Path) -> bool:
    if not ledger.is_dir():
        return False
    places = [place for place in sorted(ledger.iterdir()) if place.name.startswith(LEDGER_FILES) and place.suffix == ".jsonl" and place.is_file() and not place.is_symlink()]
    if sum(place.stat().st_size for place in places) > MOST_BYTES:
        raise SourceError(f"steer setup refuses {ledger}: it is too large for a tracker of STEER-IT. Move it away, then run steer setup again")
    changes: list[Change] = []
    for place in places:
        with place.open("rb") as lines:
            changes.extend(change for line in iter(lambda lines=lines: lines.readline(MOST_LINE), b"") if (change := _change(line)))
    records: dict[str, dict[str, object]] = {}
    for record, _, _, values in sorted(changes, key=lambda change: change[:3]):
        records.setdefault(record, {}).update(values)
    return any(_text(held.get("title")).startswith(goal.RECORD_PREFIX) and held.get("status") != "closed" and not held.get("gone") for held in records.values())


def _change(line: bytes) -> Change | None:
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(event, dict):
        return None
    record, seq, fields, payload = event.get("record"), event.get("seq", event.get("max_seq")), event.get("fields"), event.get("payload")
    if not isinstance(record, str) or not isinstance(seq, int):
        return None
    if isinstance(fields, dict):
        values = {"title": _text(fields.get("title")), "status": _text(event.get("status")), "gone": bool(event.get("tombstoned"))}
    elif not isinstance(payload, dict):
        return None
    elif event.get("kind") == "tombstone":
        values = {"gone": True}
    elif event.get("kind") == "field" and payload.get("name") == "title":
        values = {"title": _text(payload.get("value"))}
    elif event.get("kind") in ("created", "status"):
        values = {name: _text(payload[name]) for name in ("title", "status") if name in payload}
    else:
        return None
    return record, seq, _text(event.get("id")), values


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _refuse_unsafe(root: Path, missing: list[str], known: bool = False) -> None:
    if missing and (name := _elsewhere(root)) and not (known and name == bundle.CONFIG):
        raise SourceError(f"steer setup refuses {root}: {name} in it sends the tracker to another place. If that is what you want, run steer workspace init {shlex.quote(str(root))}, then steer setup again")
    if not os.access(root, os.W_OK | os.X_OK):
        raise SourceError(f"steer setup cannot write in {root}. Name a folder where you can write")
    git = root / ".git"
    if ".git" in missing and os.path.lexists(git) and (git.is_symlink() or not git.is_dir() or _entries(git)):
        raise SourceError(f"steer setup refuses {git}: it is no Git repository. Move it away, then run steer setup again")
    if ".git" in missing:
        _refuse_above(root)
    for name in FOLDERS if missing else LISTINGS:
        folder = root / name
        if known and folder == root / workspace.LEDGER and folder.is_file() and not folder.is_symlink():
            continue
        held = _entries(folder) if folder.is_dir() and not folder.is_symlink() and name != FOLDERS[0] else []
        if link := next((place for place in (folder, *held) if place.is_symlink()), None):
            raise SourceError(f"steer setup refuses {link}: it is a link, and STEER-IT writes only inside the workspace. Move the link away, then run steer setup again")
        if folder.exists() and not folder.is_dir():
            raise SourceError(f"steer setup refuses {folder}: it is a file, and STEER-IT needs a folder there. Move it away, then run steer setup again")
        if odd := next((place for place in held if not (place.is_file() or place.is_dir())), None):
            raise SourceError(f"steer setup refuses {odd}: it is neither a file nor a folder. Move it away, then run steer setup again")
    resolver.refuse_two_folders(root)


def _refuse_above(root: Path) -> None:
    for folder in root.parents:
        if os.path.lexists(folder / ".git"):
            raise SourceError(f"steer setup refuses {root}: it is below {folder / '.git'}. Name a folder outside {folder}, or move that .git away when it is no repository of yours")
        if (folder / bundle.CONFIG).is_file():
            raise SourceError(f"steer setup refuses {root}: {folder / bundle.CONFIG} sends its tracker to another place. To keep the tracker in {root.name}, run git init there, then run steer setup again")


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
    shown = {name: resolver.workspace_file(root).parent.name if name == listing else name for name in names}
    wide = max(map(len, shown.values()))
    print("STEER-IT writes in this folder:")
    for name in names:
        print(f"  {shown[name]:{wide}}  {WRITES[name]}")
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
    return [visible(child.name) for child in _entries(root) if child.name not in own and (child.is_symlink() or not guard.is_repository(child))]


def _write(root: Path, missing: list[str], found: list[str], joins: shared.Plan | None = None) -> None:
    said: list[str] = []
    try:
        if missing:
            for name in (".git", workspace.LEDGER):
                with contextlib.suppress(OSError):
                    (root / name).rmdir()
            if joins:
                shared.join(root, joins)
            record = workspace.init(root, joins.prefix if joins else None)
            said = clones.inspect(root, record)
            if str(resolver.FILE.parent) in missing:
                os.utime(root / resolver.PRIVATE / ".gitignore")
        for name in found:
            workspace.add(root / name, root, instruct=False)
        if left := [name for name in _missing(root) if name != str(workspace.LEDGER)]:
            raise SourceError(f"{', '.join(left)} is still missing in {root}")
    except SourceError as error:
        raise SourceError(f"{error}. {AGAIN}") from None
    print(*said, "Done.", sep="\n")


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
        try:
            print(workspace.claude_file((root / name).resolve(), name))
        except SourceError as error:
            print(f"steer: {visible(str(error))}", file=sys.stderr)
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


def _open(root: Path) -> int:
    if beside.name():
        print(f"Open the cockpit with: steer beside {beside.name()}")
        return 0
    os.chdir(root)
    if refusal := _end_other_cockpit(root):
        print(refusal, file=sys.stderr)
        return 1
    home.host_in_place()


def _end_other_cockpit(root: Path) -> str:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if home.unfit(hosting):
            return ""
        with hosting.turn():
            found = hosting.cockpit()
            if found is None or _knows(found.pid, root):
                return ""
            if hosting.attached():
                return OTHER_COCKPIT
            return "" if hosting.end_cockpit(found) else STILL_RUNS
    except (engine.EngineError, OSError, subprocess.SubprocessError):
        return ""


def _knows(pid: int, root: Path) -> bool:
    try:
        made = (root / resolver.PRIVATE / ".gitignore").stat().st_mtime
        ticks = seat.started(pid)
        runs_here = resolver.workspace(Path(f"/proc/{pid}/cwd").resolve(strict=True)) == root
    except SourceError:
        return False
    except OSError:
        return True
    if ticks is None:
        return True
    began = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) + ticks / os.sysconf("SC_CLK_TCK")
    return runs_here and (began > made or made > time.time())
