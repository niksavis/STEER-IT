import contextlib
import json
import os
import re
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from steer_it import ask_box, consent, facts, herdr, lifecycle, memory_place, person_answer, person_box, repository, tracker, wall
from steer_it.session import FULL_ACCESS, NAME, Group, Kind, Session, SourceError, WrongUse, not_started, on_terminal, process_folder, prompt_text, run_as_itself, run_tool, state_folder, tokens
from steer_it.transcript import TAIL_BYTES, Answer, asked_as, ends_with_a_question, newest_records, part, shown_line, time_of

LOCKS = Path("/proc/locks")
SANDBOX = "workspace-write"
READ = "read-only"
READS = "steer: Codex opens this conversation read-only and asks before it changes a file. To let it change files, type /permissions in Codex."
APPROVES = "steer: Codex starts so that you approve what it does outside its sandbox, not its automatic reviewer. A rule for apps in your Codex settings, or a command that you allowed before, stays. To change this for one session, type /permissions in Codex."
APPROVES_HERE = "Started so that you approve. Change it: /permissions"
ALONE = "--no-daemon"
NO_LIMITS = ("--sandbox", "danger-full-access")
ASKS = ("--ask-for-approval", "on-request")
ASKS_THE_PERSON = ("-c", 'approvals_reviewer="user"')
HOME_FOLDER = "Codex cannot start at the top of the home folder. Start it in a project folder."
HELPER = "a helper of another conversation"
BEGUN_BY = {Kind.STARTED: HELPER, Kind.BACKGROUND: "started with codex exec"}
NOT_KNOWN = "who started it is not known"
NO_THREAD = "steer: this name does not tell which conversation it is, so steer ask --list does not show its earlier tasks. Open it with its id to see them."
THREAD = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PROFILES = {SANDBOX: ":workspace", READ: ":read-only"}


def read(only_reads: bool = False) -> list[Session]:
    running = _running()
    if not only_reads:
        _note_boxes(running)
    threads = Counter(running.values())
    reads = consent.read_sessions()
    sessions = [
        replace(session, kind=Kind.WINDOW, pid=process)
        if session.kind is Kind.UNKNOWN and (reads or threads[process] == 1) and on_terminal(process) else session
        for session, process in running.items()
    ]
    return herdr.with_unlisted(herdr.with_waiting(sessions, "codex", _tabs(running)), list(running.values()), "codex", reads)


def _note_boxes(running: dict[Session, int]) -> None:
    with contextlib.suppress(OSError):
        boxes = person_box.running()
        threads: dict[str, list[str]] = {}
        for session, process in running.items() if boxes else ():
            name = next((boxes[pid] for pid in (process, *lifecycle.ancestors(process)) if pid in boxes), "")
            if name and session.kind is not Kind.STARTED:
                threads.setdefault(name, []).append(session.id)
        for name, held in threads.items():
            person_box.holds(name, held)


def tabs() -> dict[str, str]:
    try:
        return _tabs(_running())
    except SourceError:
        return {}


def _tabs(running: dict[Session, int]) -> dict[str, str]:
    candidates = Counter(process for session, process in running.items() if session.kind is not Kind.STARTED)
    return {tab: session.id for session, process in running.items() if session.kind is not Kind.STARTED and candidates[process] == 1 and (tab := _own_tab(process))}


def _own_tab(process: int) -> str:
    folder = Path("/proc") / str(process)
    try:
        if ALONE.encode() not in (folder / "cmdline").read_bytes().split(b"\0"):
            return ""
        variables = (folder / "environ").read_bytes().split(b"\0")
    except OSError:
        return ""
    return next((line.partition(b"=")[2].decode(errors="replace") for line in variables if line.startswith(b"HERDR_TAB_ID=")), "")


def _running() -> dict[Session, int]:
    home = _home()
    return {session: process for thread, process in writers().items() if (session := _session(home, thread, process))}


def writers() -> dict[str, int]:
    home = _home()
    if not home.is_dir():
        raise SourceError("Codex: not shown, because its folder .codex does not exist.")
    try:
        locks = [line.split() for line in LOCKS.read_text().splitlines() if "->" not in line]
    except OSError:
        raise SourceError("Codex: not shown, because only Linux tells which sessions run.") from None
    held = {lock[-3].split(":")[-1]: int(lock[-4]) for lock in locks}
    found = {lock.stem: process for lock in (home / "thread-writer-locks").glob("[!.]*.lock") if (process := held.get(_inode(lock)))}
    return _without_helpers(home, found)


def _without_helpers(home: Path, found: dict[str, int]) -> dict[str, int]:
    many = Counter(found.values())
    kept = {thread: process for thread, process in found.items() if many[process] > 1 and _rollout(home, thread)}
    return {thread: process for thread, process in found.items() if thread in kept or process not in kept.values()}


def models() -> dict[str, list[str]]:
    try:
        catalog = json.loads((_home() / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    entries = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(entries, list):
        return {}
    choices = {}
    for model in entries:
        if not isinstance(model, dict) or model.get("visibility") != "list":
            continue
        slug, levels = model.get("slug"), model.get("supported_reasoning_levels")
        if isinstance(slug, str) and NAME.fullmatch(slug) and isinstance(levels, list):
            choices[slug] = [
                level["effort"] for level in levels
                if isinstance(level, dict) and isinstance(level.get("effort"), str) and NAME.fullmatch(level["effort"])
            ]
    return choices


def check(
    name: str | None, sandbox: str | None, prompt: str | None = None,
    model: str | None = None, effort: str | None = None, autocompact: str | None = None, **task: str | None,
) -> None:
    for option, value in (("model", model), ("effort", effort)):
        if value is not None and not NAME.fullmatch(value):
            raise WrongUse(f"Invalid --{option}. Run: steer start --tool codex --model MODEL --effort high")
    if given := [f"--{option}" for option, value in task.items() if value]:
        raise WrongUse(f"{' and '.join(given)} is for Claude Code. Start Codex without it.")
    if prompt:
        prompt_text(prompt)
    _window(autocompact)
    _refuse_home()
    wall.refuse_linked_start()


def _window(autocompact: str | None) -> list[str]:
    return ["-c", f"model_auto_compact_token_limit={tokens(autocompact)}"] if autocompact else []


def _refuse_home() -> None:
    if Path.cwd() == Path.home().resolve():
        raise SourceError(HOME_FOLDER)


def start(
    name: str | None,
    sandbox: str | None,
    started: Callable[[str], None],
    prompt: str | None = None,
    instructions: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    fixed: Iterable[Path] = (),
    autocompact: str | None = None,
    **task: str | None,
) -> None:
    check(name, sandbox, prompt, model, effort, autocompact, **task)
    if name:
        raise WrongUse("Codex takes no name at the start. Run: steer start --tool codex", next_step="steer start --tool codex")
    options = ["--model", model] if model else []
    if effort:
        options.extend(["-c", f"model_reasoning_effort={json.dumps(effort)}"])
    options.extend(_window(autocompact))
    if instructions:
        options.extend(["-c", f"developer_instructions={instructions}"])
    if prompt:
        options.extend(["--", facts.before(prompt_text(prompt), facts.NOT_PRIVATE)])
    command = _command(sandbox, fixed=fixed, thread="")
    started("")
    _run(command, options)


def available() -> None:
    try:
        wall.check("codex", "Codex")
        run_tool("codex", "login", "status")
    except SourceError as error:
        raise SourceError(f"Codex is not available: {error}") from None


def process(thread: str) -> int | None:
    try:
        running = _running()
    except SourceError:
        return None
    return next((pid for session, pid in running.items() if session.id == thread), None)


def born(thread: str) -> float | None:
    try:
        found = uuid.UUID(thread)
    except ValueError:
        return None
    return (found.int >> 80) / 1000 if found.version == 7 else None


def thread(name: str) -> str | None:
    try:
        return str(uuid.UUID(name))
    except ValueError:
        pass
    if not consent.read_sessions():
        return None
    return next((str(one["id"]) for one in newest_records(_home() / "session_index.jsonl") if one.get("id") and one.get("thread_name") == name), None)


def place(thread: str) -> str:
    path = _rollout(_home(), thread) if consent.read_sessions() else None
    return str(_start(path).get("cwd") or "") if path else ""


def runs_in(folder: Path) -> bool:
    home = _home()
    if not home.is_dir():
        return False
    return any(session.place == str(folder) for session in read())


def attach(name: str, sandbox: str | None, fixed: Iterable[Path] = ()) -> None:
    sandbox = sandbox or READ
    if sandbox == READ:
        print(READS, file=sys.stderr, flush=True)
    if not (known := _thread(name)):
        print(NO_THREAD, file=sys.stderr, flush=True)
    _open(sandbox, [known or name, *(person_answer.notice("codex", known) if known else [])], "resume", fixed=fixed, thread=known)


def saved(thread: str) -> bool:
    return _rollout(_home(), thread) is not None


def about(thread: str) -> tuple[float | None, str, str]:
    home = _home()
    path = _rollout(home, thread)
    try:
        written = path.stat().st_mtime if path else None
    except OSError:
        written = None
    if not path or not written:
        return None, "", ""
    if not consent.read_sessions():
        return written, "", NOT_KNOWN
    start, name = _start(path), _name(home, thread)
    known = isinstance(start.get("source"), str) or start.get("thread_source") == "subagent"
    return written, name if name != thread else "", BEGUN_BY.get(_kind(home, start)[0], "") if known else NOT_KNOWN


def stop(name: str) -> str:
    run_tool("codex", "archive", name)
    print(f"Archived. Bring it back: codex unarchive {name}")
    return name


def _limits(sandbox: str, fixed: Iterable[Path] = (), box: Path | None = None) -> list[str]:
    files = {facts.PRIVATE: "deny", facts.OPEN: "read", facts.FROM_COPILOT: "read"}
    if sandbox == SANDBOX:
        files[facts.FROM_CODEX] = "write"
    for store in files:
        (state_folder() / store).mkdir(mode=0o700, parents=True, exist_ok=True)
    wall.closed_vaults()
    rules = {str(state_folder() / store): access for store, access in files.items()} | tracker.rules("write" if sandbox == SANDBOX else "read")
    rules[str(wall.closed_briefs())] = "deny"
    if memory := memory_place.opened():
        rules[str(memory)] = "read"
    here, private, fixed = Path.cwd(), wall.private_folders(), list(fixed)
    committed = [file.place for file in repository.committed(here, private)]
    closed = [folder for folder in private if not any(place.is_relative_to(folder) for place in committed)]
    rules |= {str(folder): "deny" for folder in (*closed, *repository.hidden(here, fixed), *wall.other_homes("codex"))}
    rules |= {str(place): "read" for place in repository.kept(here, fixed)}
    if sandbox == SANDBOX:
        rules |= {str(ledger): "write" for ledger in wall.ledgers(fixed, "codex")}
    if box:
        rules |= {str(box / part): "write" if is_open else "read" for part, is_open in person_box.PARTS.items()}
    rules = ",".join(f"{json.dumps(path)}={json.dumps(access)}" for path, access in rules.items())
    profile = f"permissions.steer-it={{extends={json.dumps(PROFILES[sandbox])},filesystem={{{rules}}}}}"
    return [*ASKS_THE_PERSON, "-c", f'sandbox_mode="{sandbox}"', "-c", 'default_permissions="steer-it"', "-c", profile]


def _open(sandbox: str | None, last: list[str], *action: str, fixed: Iterable[Path] = (), thread: str | None = None) -> None:
    _run(_command(sandbox, *action, fixed=fixed, thread=thread), last)


def _command(sandbox: str | None, *action: str, fixed: Iterable[Path] = (), thread: str | None = None) -> list[str]:
    _refuse_home()
    fixed = list(fixed)
    around = wall.around("codex", "Codex", facts.FROM_CODEX, (*wall.other_homes("codex"), *herdr.folders()), fixed)
    around, box = (around, None) if thread is None else ask_box.opened(around, "codex", thread)
    limits = [ALONE, *(NO_LIMITS if sandbox == FULL_ACCESS else _limits(sandbox or SANDBOX, fixed, box)), *ASKS]
    command = [*around, *action, *limits]
    if sandbox != FULL_ACCESS:
        print(APPROVES, file=sys.stderr, flush=True)
    return command


def _run(command: list[str], last: list[str]) -> None:
    try:
        run_as_itself(*command, *last)
    except OSError as error:
        raise SourceError(not_started(command[0], error, "codex is not on PATH. Install Codex or add it to PATH.")) from None


def _home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _rollout(home: Path, thread: str) -> Path | None:
    return next((home / "sessions").glob(f"**/rollout-*-{thread}.jsonl"), None)


def _inode(lock: Path) -> str:
    try:
        return str(lock.stat().st_ino)
    except OSError:
        return ""


def _session(home: Path, thread: str, process: int) -> Session | None:
    if not consent.read_sessions():
        place = process_folder(process) or "?"
        return Session(Group.UNKNOWN, "codex", thread, Path(place).name, "", None, id=thread, place=place)
    path = _rollout(home, thread)
    start = _start(path) if path else {}
    group, text, since, active = _state(path) if path else (Group.IDLE, "", None, None)
    place = str(start.get("cwd") or "?")
    name = _name(home, thread)
    nickname = start.get("agent_nickname")
    if name == thread and isinstance(nickname, str) and nickname:
        name = nickname
    kind, parent = _kind(home, start)
    return Session(group, "codex", name, Path(place).name, text, since, id=thread, place=place, kind=kind, parent=parent, active=active, answer=_asked(path, text) if path and group is Group.IDLE and ends_with_a_question(text) else None)


def _kind(home: Path, start: dict) -> tuple[Kind, str]:
    if start.get("thread_source") == "subagent":
        parent = start.get("parent_thread_id")
        return Kind.STARTED, _name(home, parent) if isinstance(parent, str) and parent else ""
    if start.get("source") == "exec":
        return Kind.BACKGROUND, ""
    return Kind.UNKNOWN, ""

def _start(path: Path) -> dict:
    try:
        with path.open() as rollout:
            return part(json.loads(rollout.readline()), "payload")
    except (OSError, ValueError, AttributeError, RecursionError):
        return {}


def _state(path: Path) -> tuple[Group, str, float | None, float | None]:
    active = None
    for record in newest_records(path):
        active = active or time_of(record)
        event = part(record, "payload")
        if record.get("type") != "event_msg":
            continue
        if event.get("type") in ("task_complete", "turn_aborted"):
            return Group.IDLE, shown_line(event.get("last_agent_message")), time_of(record), active
        if event.get("type") == "task_started":
            return Group.UNKNOWN, "", time_of(record), active
    unused = path.stat().st_size <= TAIL_BYTES
    return Group.IDLE if unused else Group.UNKNOWN, "", None, active


def _asked(path: Path, said: str) -> Answer | None:
    ended = (event for record in newest_records(path) if record.get("type") == "event_msg" and (event := part(record, "payload")).get("type") in ("task_complete", "turn_aborted"))
    return asked_as(said, next(ended, {}).get("last_agent_message"))


def _thread(name: str) -> str:
    if THREAD.fullmatch(name):
        return name
    if not consent.read_sessions():
        return ""
    names: dict[object, object] = {}
    for record in newest_records(_home() / "session_index.jsonl"):
        names.setdefault(record.get("id"), record.get("thread_name"))
    found = [thread for thread, given in names.items() if given == name and isinstance(thread, str) and THREAD.fullmatch(thread)]
    return found[0] if len(found) == 1 else ""


def _name(home: Path, thread: str) -> str:
    for record in newest_records(home / "session_index.jsonl"):
        if record.get("id") == thread and record.get("thread_name"):
            return str(record["thread_name"])
    return thread
