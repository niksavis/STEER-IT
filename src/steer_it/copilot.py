import os
import re
import signal
import sys
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from steer_it import ask_box, consent, facts, herdr, json_answer, mail, person_answer, seen, wall
from steer_it.session import EVENTS, FULL_ACCESS, LOOK, ROLES, Group, Kind, Session, SourceError, WrongUse, on_terminal, process_folder, prompt_text, run_as_itself, state_folder
from steer_it.transcript import Answer, asked_as, ends_with_a_question, newest_records, part, shown_line, time_of

NO_AUTOCOMPACT = (
    "Copilot has no such setting as --autocompact. Start Copilot without it. "
    "Copilot shortens a conversation at a share of its size, which the variable COPILOT_BACKGROUND_COMPACTION_THRESHOLD sets"
)
LOCK = re.compile(r"inuse\.([0-9]{1,10})\.lock")
PROCESSES = Path("/proc")
ALLOW_ALL = "COPILOT_ALLOW_ALL"
PACKAGE = "GitHub Copilot CLI"
IDLE_AFTER = ("assistant.turn_end", "abort", "session.start", "session.resume")
HELPER_ENDED = (*IDLE_AFTER, "subagent.completed", "subagent.failed")
BUSY_AFTER = ("assistant.turn_start", "user.message", "tool.execution_start", "tool.execution_complete")
FAR_BYTES = 8 * 1024 * 1024
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
STOPS_WITHIN = 10
NO_MODEL = ("model_not_found", "model_not_available", "model_not_supported")
NOT_OF_THE_TURN = ("hook", "persistence")
MODEL_MISSING = re.compile(r"\bmodel\b(?! provider is\b).*\b(?:not (?:available|enabled|found|supported)|unavailable|does not exist)\b", re.IGNORECASE)
OTHER_MODEL = "Type /model in its window, or start a new session with --model auto."
DEFAULT_MODEL = "Copilot starts with its default model. If it says that the model is not available, start a new session with --model auto."


def read() -> list[Session]:
    home = _home()
    if not home.is_dir():
        raise SourceError("Copilot: not shown, because its folder .copilot does not exist.")
    if not PROCESSES.is_dir():
        raise SourceError("Copilot: not shown, because only Linux tells which sessions run.")
    running = _running(home)
    listed = herdr.with_waiting([_session(folder, process) for folder, process in running.items()], "copilot")
    listed = herdr.with_unlisted(listed, list(running.values()), "copilot", only_blocked=True)
    return with_tab_names(listed)


def with_tab_names(listed: list[Session]) -> list[Session]:
    started = {} if consent.read_sessions() or not any(session.tab_name for session in listed) else _started()
    return [replace(session, name_of_tab_only=session.name_of_tab_only or session.tab_name not in _names(session, started)) if session.tab_name else session for session in listed]


def processes() -> dict[str, int]:
    return dict(held())


def held() -> list[tuple[str, int]]:
    return [(folder.name, process) for folder, process in _locks(_home())]


def saved(talk: str) -> bool:
    return (_home() / "session-state" / talk / "events.jsonl").is_file()


def home() -> str:
    return os.path.realpath(_home())


def known(talk: str) -> bool:
    return os.path.lexists(_home() / "session-state" / talk / "workspace.yaml")


def about(talk: str) -> tuple[float | None, str, str]:
    folder = _home() / "session-state" / talk
    try:
        written = (folder / "events.jsonl").stat().st_mtime
    except OSError:
        return None, "", ""
    name = _about(folder / "workspace.yaml").get("name", "") if consent.read_sessions() else ""
    return written, name, ""


def _running(home: Path) -> dict[Path, int]:
    return dict(_locks(home))


def _locks(home: Path) -> list[tuple[Path, int]]:
    return [(lock.parent, int(lock.name.split(".")[1])) for lock in (home / "session-state").glob("*/inuse.*.lock") if _runs(lock)]


def _names(session: Session, started: dict[str, str]) -> tuple[str, ...]:
    return (session.name, session.id, started.get(session.id, "")) if session.id else ()


def available() -> None:
    wall.check("copilot", PACKAGE)


def check(
    name: str | None,
    sandbox: str | None,
    prompt: str | None = None,
    agent: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    autocompact: str | None = None,
) -> None:
    if not name:
        raise json_answer.WrongUse("give the session a name. Run: steer start NAME --tool copilot", next_step="steer start NAME --tool copilot")
    if agent:
        raise WrongUse("--agent is for Claude Code. Start Copilot without it.")
    if autocompact:
        raise WrongUse(NO_AUTOCOMPACT)
    if effort is not None and effort not in EFFORTS:
        raise WrongUse(f"Invalid --effort for copilot. Choose from {', '.join(EFFORTS)}.")
    _refuse_sandbox(sandbox)
    if _saved(name):
        raise SourceError(f"a Copilot session has the name {name}. Choose another name, or run: steer attach {name} --tool copilot", next_step=LOOK)
    if prompt:
        prompt_text(prompt)
    _hidden_from_copilot()


def start(
    name: str | None,
    sandbox: str | None,
    started: Callable[[str], tuple[str, int] | None],
    prompt: str | None = None,
    agent: str | None = None,
    model: str | None = None,
    role: str | None = None,
    effort: str | None = None,
    plugin: str | None = None,
    fixed: Iterable[Path] = (),
    autocompact: str | None = None,
) -> None:
    check(name, sandbox, prompt, agent, model, effort, autocompact)
    told = [f"--interactive={facts.before(prompt_text(prompt), facts.NOT_PRIVATE)}"] if prompt else []
    chosen = ([f"--model={model}"] if model else []) + ([f"--plugin-dir={plugin}"] if plugin else []) + ([f"--agent={role}"] if role else [])
    if effort:
        chosen.append(f"--reasoning-effort={effort}")
    command = _hidden_from_copilot(fixed)
    session = str(uuid.uuid4())
    if not model:
        print(f"steer: {DEFAULT_MODEL}", file=sys.stderr, flush=True)
    command, _ = ask_box.opened(_with_box(command, started(session), is_new=True), "copilot", session)
    _open(command, sandbox, f"--session-id={session}", f"--name={name}", *chosen, *told)


def attach(name: str, sandbox: str | None, fixed: Iterable[Path] = (), opens: Callable[[str], tuple[str, int] | None] | None = None) -> None:
    _refuse_sandbox(sandbox)
    folder = _one(name)
    if _processes(folder):
        raise SourceError(f"{name} runs in another window. Use that window, or run: steer stop {name} --tool copilot")
    command = _hidden_from_copilot(fixed)
    if opens:
        command = _with_box(command, opens(folder.name))
    command, box = ask_box.opened(command, "copilot", folder.name)
    told = [f"--interactive={text}" for text in (person_answer.notice("copilot", folder.name) if box else [])]
    _open(command, sandbox, f"--plugin-dir={ROLES}", f"--resume={folder.name}", *told)


def state_of(name: str) -> str:
    found = _saved(name)
    if found:
        return "runs" if any(map(_processes, found)) else "ended"
    return "new" if consent.read_sessions() or not _unnamed() else "unknown"


def _unnamed() -> bool:
    named = _started()
    return any(not named.get(folder.name) for folder in _folders())


def stop(name: str) -> str:
    folder = _one(name)
    if not (processes := _processes(folder)):
        raise SourceError(f"{name} does not run.")
    for process in processes:
        os.kill(process, signal.SIGTERM)
    deadline = time.monotonic() + STOPS_WITHIN
    while _processes(folder):
        if time.monotonic() > deadline:
            raise SourceError(f"{name} still runs after {STOPS_WITHIN} seconds. Close its window.")
        time.sleep(0.2)
    print(f"Stopped. Open it again: steer attach {name} --tool copilot")
    return folder.name


def _refuse_sandbox(sandbox: str | None) -> None:
    if sandbox and sandbox != FULL_ACCESS:
        raise WrongUse("--sandbox is for Codex. Start Copilot without it.")
    if sandbox and _own_starter():
        raise SourceError("this repository starts Copilot with its own script .scripts/copilot, so STEER-IT cannot give it full access. Start Copilot without --full-access.")


def _home() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")


def _folders() -> list[Path]:
    return [path.parent for path in (_home() / "session-state").glob("*/workspace.yaml")]


def _saved(name: str) -> list[Path]:
    if not consent.read_sessions():
        named = _started()
        return [folder for folder in _folders() if name in (folder.name, named.get(folder.name))]
    return [folder for folder in _folders() if name in (folder.name, _about(folder / "workspace.yaml").get("name"))]


def _started() -> dict[str, str]:
    found: dict[str, str] = {}
    for one in newest_records(state_folder() / EVENTS):
        if one.get("event") == "start" and one.get("tool") == "copilot" and isinstance(one.get("name"), str):
            found.setdefault(str(one.get("id")), one["name"])
    return found


def first_name(conversation: str) -> str:
    return _started().get(conversation, "")


def _one(name: str) -> Path:
    found = _saved(name)
    if len(found) != 1:
        raise SourceError(f"{len(found)} Copilot sessions have the name or id {name}. Run: steer needs")
    return found[0]


def _processes(folder: Path) -> list[int]:
    return [int(lock.name.split(".")[1]) for lock in folder.glob("inuse.*.lock") if _runs(lock)]


def _hidden_from_copilot(fixed: Iterable[Path] = ()) -> list[str]:
    return wall.around("copilot", PACKAGE, facts.FROM_COPILOT, (*wall.other_homes("copilot"), *herdr.folders()), fixed)


def _with_box(command: list[str], listed: tuple[str, int] | None, is_new: bool = False) -> list[str]:
    if not listed:
        return command
    try:
        return wall.with_box(command, mail.begins(*listed, is_new))
    except (SourceError, OSError) as error:
        why = error if isinstance(error, SourceError) else error.strerror or type(error).__name__
        print(f"steer: the wall opens no box for {seen.clean(listed[0], 64)}, so steer mail does not work in this session: {why}", file=sys.stderr, flush=True)
        return command


def _open(command: list[str], sandbox: str | None, *arguments: str) -> None:
    if sandbox != FULL_ACCESS and os.environ.pop(ALLOW_ALL, ""):
        print(f"steer: Copilot starts without {ALLOW_ALL}. To give it full access, add --full-access.", file=sys.stderr)
    run_as_itself(*command, *(["--allow-all"] if sandbox == FULL_ACCESS else []), *arguments)


def _own_starter() -> bool:
    here = Path.cwd()
    top = next((folder for folder in (here, *here.parents) if (folder / ".git").exists()), here)
    return (top / ".scripts" / "copilot").exists()


def _runs(lock: Path) -> bool:
    named = LOCK.fullmatch(lock.name)
    if not named:
        return False
    try:
        return b"copilot" in (PROCESSES / named[1] / "cmdline").read_bytes()
    except OSError:
        return False


def _session(folder: Path, process: int) -> Session:
    kind = Kind.WINDOW if on_terminal(process) else Kind.UNKNOWN
    if not consent.read_sessions():
        place = process_folder(process) or "?"
        return Session(Group.UNKNOWN, "copilot", folder.name, Path(place).name, "", None, id=folder.name, place=place, kind=kind)
    group, text, since, fault = _state(folder / "events.jsonl")
    about = _about(folder / "workspace.yaml")
    place = about.get("cwd") or "?"
    return Session(group, "copilot", about.get("name") or folder.name, Path(place).name, text, since, id=folder.name, place=place, kind=kind, fault=fault, active=since if group is Group.UNKNOWN else None, answer=_asked(folder / "events.jsonl", text) if group is Group.IDLE and not fault and ends_with_a_question(text) else None)


def _state(events: Path) -> tuple[Group, str, float | None, str]:
    answered = set()
    ended = {}
    idle_since = None
    said = ""
    older = changed = whole = False
    for record in newest_records(events, FAR_BYTES):
        kind = record.get("type")
        data = part(record, "data")
        helper = str(record.get("agentId") or "")
        if helper and (helper in ended or whole):
            continue
        if helper and kind in HELPER_ENDED:
            ended[helper] = time_of(record)
            continue
        changed = changed or kind == "session.model_change"
        if kind == "session.error" and not older and not helper and data.get("errorType") not in NOT_OF_THE_TURN:
            fault = "" if changed else _error(data)
            return Group.IDLE, fault, time_of(record), fault
        if kind == "permission.completed":
            answered.add(data.get("requestId"))
        elif idle_since is not None and not helper:
            whole = whole or kind == "user.message" or kind in IDLE_AFTER[1:]
            if kind == "assistant.message":
                said = said or shown_line(data.get("content"))
            older = older or kind in ("user.message", "assistant.turn_start") or bool(said)
            if said and whole:
                break
        elif kind == "permission.requested" and data.get("requestId") not in answered:
            return Group.WAITING, "permission prompt", time_of(record), ""
        elif kind in BUSY_AFTER:
            return Group.UNKNOWN, "", time_of(record), ""
        elif kind in IDLE_AFTER:
            idle_since = time_of(record) or 0
            older = kind in ("session.start", "session.resume")
            whole = kind != "assistant.turn_end" or not ended
    if ended and idle_since is None:
        return Group.UNKNOWN, "", next(iter(ended.values())), ""
    return Group.IDLE, said, idle_since, ""


def helper_runs(talk: str) -> bool:
    ended = set()
    for record in newest_records(_home() / "session-state" / talk / "events.jsonl", FAR_BYTES):
        helper, kind = str(record.get("agentId") or ""), record.get("type")
        if not helper and kind in ("session.start", "session.resume"):
            return False
        if helper and kind in HELPER_ENDED:
            ended.add(helper)
        elif helper and helper not in ended:
            return True
    return False


def _asked(events: Path, said: str) -> Answer | None:
    messages = (part(record, "data") for record in newest_records(events, FAR_BYTES) if record.get("type") == "assistant.message" and not record.get("agentId"))
    return asked_as(said, next((data.get("content") for data in messages if shown_line(data.get("content"))), None))


def _error(data: dict) -> str:
    message = data.get("message")
    lines = [line.strip() for line in message.splitlines() if line.strip()] if isinstance(message, str) else []
    said = lines[0] if lines else "Copilot stopped with an error."
    missing = data.get("providerErrorCode") in NO_MODEL or data.get("errorCode") in NO_MODEL or MODEL_MISSING.search(said)
    return f"{said} {OTHER_MODEL}" if missing else said


def _about(workspace: Path) -> dict[str, str]:
    try:
        lines = workspace.read_text().splitlines()
    except (OSError, ValueError):
        return {}
    pairs = (line.partition(": ") for line in lines if not line.startswith(" "))
    return {key: value.strip().strip("'\"") for key, _, value in pairs}
