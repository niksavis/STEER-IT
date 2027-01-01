import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from glob import escape
from itertools import islice
from pathlib import Path

from steer_it import asked, beside, beside_build, bring, consent, facts, json_answer, processes, settled, state as saved_state
from steer_it.masking import masked_lines
from steer_it.open_question import OpenQuestions
from steer_it.session import LOOK, Call, Group, Kind, Latest, Session, SourceError, WrongUse, environment, not_started, prompt_text, run_as_itself, run_tool, tokens
from steer_it.transcript import claude_folder, conversation, last_lines, newest_records, part, shown_line, time_of, together

COMMAND = ["claude", "agents", "--json"]
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TIMEOUT_SECONDS = 20
LISTED_WITHIN = 10
LATEST_MS = 253_402_214_400_000
BUSY = "busy"
RESTS = ("idle", "shell")
OPEN_BOX = "waiting"
UNSAID = "open the session to see why, no reason given"
WAITS_FOR_A_SCRIPT = "Poll"
PERMISSION, INPUT = "permission prompt", "input needed"
CARRIERS = ("Agent", "Task", "Workflow", "REPL", WAITS_FOR_A_SCRIPT)
TRACKER_SESSION = "BASICLY_TRACKER_SESSION"
FEW, LATEST_CALLS, LATEST_LINES, LATEST_RECORDS = 3, 40, 30, 400
OPEN = OpenQuestions()
NO_AGENT = "claude"
CONTEXT = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
TRUN = (
    "Run each long or noisy shell command through trun: trun -a SECONDS -- COMMAND. "
    "Keep -a at most 590 and set the Bash tool timeout above it, or Claude Code moves trun to its own background task."
)


class NotInstalled(SourceError):
    pass


def live_identities() -> list[Session]:
    return [_build(entry, Group.UNKNOWN, "", None, {}) for entry in _entries(every=True) if entry.get("pid")]


def read(only_reads: bool = False) -> list[Session]:
    questions = asked.read(only_reads)
    tasks = {identity for (tool, identity), told in saved_state.as_saved().items() if tool == "claude" and told.get("item")}
    return [session for entry in _entries(every=True) if (session := _session(entry, questions, tasks))]


def start(
    name: str | None,
    sandbox: str | None,
    started: Callable[[str], None],
    prompt: str | None = None,
    agent: str | None = None,
    model: str | None = None,
    system: str | None = None,
    effort: str | None = None,
    agents: str | None = None,
    autocompact: str | None = None,
    hooks: str | None = None,
) -> None:
    if not name:
        raise json_answer.WrongUse("give the session a name. Run: steer start NAME", next_step="steer start NAME")
    _refuse_sandbox(sandbox)
    if _named(name):
        raise SourceError(f"a running session has the name {name}. Choose another name, or run: steer attach {name}", next_step=LOOK)
    run_tool("claude", "--bg", *_settings(name, autocompact, hooks), *_options(name, prompt, system, agents=agents, agent=agent, model=model, effort=effort))
    deadline = time.monotonic() + LISTED_WITHIN
    while not (listed := _named(name)):
        if time.monotonic() > deadline:
            raise json_answer.Unsure("Claude Code started no session that claude agents lists. Run: claude agents")
        time.sleep(0.2)
    session = str(listed[0]["sessionId"])
    started(session)
    print(f"{session}\nOpen it: steer attach {name}")


def _settings(name: str, autocompact: str | None = None, hooks: str | None = None) -> list[str]:
    window = {"autoCompactWindow": tokens(autocompact)} if autocompact else {}
    return [f"--settings={json.dumps({'env': {TRACKER_SESSION: name, **beside_build.given()}, **window, **_hooks(hooks)})}"]


def _hooks(hooks: str | None) -> dict[str, object]:
    return {"hooks": json.loads(hooks)} if hooks else {}


def open_here(name: str, prompt: str | None = None, hooks: str | None = None, **chosen: str) -> None:
    given = beside_build.given()
    settings = json.dumps(_hooks(hooks) | ({"env": given} if given else {})) if hooks or given else None
    options = _options(name, prompt, **chosen, settings=settings)
    if given:
        os.environ["PATH"] = (environment() or given)["PATH"]
        del os.environ[beside.VARIABLE]
    run_as_itself("claude", *options)


def added_text(given: str) -> str:
    return given.replace(facts.NOTICE, "").replace(facts.TO_THE_PERSON, "").replace(TRUN, "").replace(bring.TOLD, "").strip()


def _options(name: str, prompt: str | None, system: str | None = None, **chosen: str | None) -> list[str]:
    added = ([system] if system else []) + ([] if prompt else [facts.NOTICE, facts.TO_THE_PERSON]) + ([TRUN] if shutil.which("trun") else [])
    told = [f"--append-system-prompt={chr(10).join(added)}"] if added else []
    if prompt:
        told += ["--", facts.before(prompt_text(prompt))]
    return [f"--name={name}", *(f"--{option}={value}" for option, value in chosen.items() if value), *told]


def attach(name: str, sandbox: str | None) -> None:
    _refuse_sandbox(sandbox)
    os.execvpe("claude", ["claude", "attach", _background(name)["id"]], environment() or os.environ)


def stop(name: str) -> str:
    entry = _background(name)
    run_tool("claude", "stop", entry["id"])
    session = str(entry["sessionId"])
    try:
        saved_state.clear_item(session)
    except OSError as error:
        print(f"steer: {name} stopped, but its saved task was not cleared, so it can show needs resume: {error}", file=sys.stderr)
    return session


def _refuse_sandbox(sandbox: str | None) -> None:
    if sandbox:
        raise WrongUse("--sandbox is for Codex. Claude Code uses its own settings.")


def names() -> set[str]:
    return {str(entry.get("name")) for entry in _entries() if entry.get("pid")}


def _named(name: str) -> list[dict]:
    return [entry for entry in _entries() if entry.get("pid") and entry.get("name") == name]


def session_ids(name: str) -> list[str]:
    return [str(entry["sessionId"]) for entry in _named(name) if entry.get("sessionId")]


def pid(name: str) -> int | None:
    found = [entry for entry in _named(name) if str(entry.get("pid")).isdigit()]
    return int(found[0]["pid"]) if len(found) == 1 else None


def in_background(name: str) -> tuple[str, str, int] | None:
    found = _in_background(name)
    return (str(found[0]["sessionId"]), str(found[0]["id"]), int(found[0]["pid"])) if len(found) == 1 else None


def _in_background(name: str) -> list[dict]:
    return [entry for entry in _named(name) if entry.get("kind") == "background" and entry.get("id")]


def _background(name: str) -> dict:
    found = _in_background(name)
    if len(found) != 1:
        raise SourceError(f"{len(found)} running background sessions have the name {name}. Run: claude agents")
    return found[0]


def state() -> tuple:
    changed = {}
    for path in (_config() / "sessions").glob("*.json"):
        try:
            changed[path.name] = path.stat().st_mtime_ns
        except OSError:
            continue
    return changed, asked.read()


def _entries(timeout: float = TIMEOUT_SECONDS, every: bool = False) -> list[dict]:
    try:
        result = subprocess.run(
            [*COMMAND, *(["--all"] if every else [])], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=environment()
        )
    except OSError as error:
        kind = NotInstalled if isinstance(error, FileNotFoundError) else SourceError
        raise kind(not_started("claude", error, "claude is not on PATH. Install Claude Code or add it to PATH.")) from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"claude agents --json gave no answer in {timeout} seconds.") from None
    if result.returncode != 0:
        raise SourceError("claude agents --json failed. Run it to see why, or run: claude update")
    try:
        entries = json.loads(result.stdout)
    except (ValueError, RecursionError):
        entries = None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise SourceError("claude agents --json did not print a list of sessions. Run: claude update")
    return [_with_real_time(entry, "startedAt") for entry in entries]


def _with_real_time(found: dict, key: str) -> dict:
    at = found.get(key, 0)
    if isinstance(at, int | float) and 0 <= at <= LATEST_MS:
        return found
    return {name: value for name, value in found.items() if name != key}


def _session(entry: dict, questions: dict[str, str], tasks: set[str]) -> Session | None:
    blocked = entry.get("state") == "blocked"
    if not entry.get("pid"):
        if not blocked and not (entry.get("state") == "done" and entry.get("sessionId") in tasks):
            return None
        session_id = entry.get("id", "")
        resume = f"claude attach {session_id}"
        return replace(_build(entry, Group.STOPPED, f"{resume}  or  claude rm {session_id}", _started(entry), {}), resume_with=resume)
    about = saved(entry["pid"], str(entry.get("sessionId")))
    if entry.get("waitingFor") or entry.get("status") == "waiting" or (blocked and entry.get("status") != "idle"):
        reason = str(entry.get("waitingFor") or UNSAID)
        session = _build(entry, Group.WAITING, reason, _status_since(about), about)
        return replace(session, asked=questions.get(str(entry.get("sessionId")), ""), open_call=_open_call(entry, reason) if consent.read_answers() else "", **_question_that_stands(entry, reason == UNSAID))
    if entry.get("status") == "idle":
        return _with_question(entry, _build(entry, Group.IDLE, shown_line(_last_message(entry)), _status_since(about), about))
    if entry.get("status") == "busy":
        found = _Turn()
        text, action = _activity(entry, found)
        acted = found.acted if action else None
        works = replace(_build(entry, Group.WORKING, text or BUSY, _status_since(about), about), action=action, acted=acted, active=found.active)
        return _with_question(entry, works)
    return None


def _question_that_stands(entry: dict, unsaid: bool) -> dict:
    path = conversation(_config(), str(entry["sessionId"])) if consent.read_answers() and entry.get("sessionId") else None
    if path is None:
        return {}
    answer, at, stands = OPEN.standing(path)
    left = together(settled.left("claude", str(entry["sessionId"]), answer.parts or ((answer, at),))) if answer else None
    return {"answer": answer, "question_at": at, "question": left.line if left and stands and unsaid else ""}


def _with_question(entry: dict, session: Session) -> Session:
    if not consent.read_answers() or not entry.get("sessionId"):
        return session
    path = conversation(_config(), str(entry["sessionId"]))
    answer, at = OPEN.of(path, session.group is Group.IDLE) if path else (None, None)
    return replace(session, answer=answer, question=answer.line if answer else "", question_at=at, question_read=path is not None)


def _build(entry: dict, group: Group, text: str, since: float | None, about: dict) -> Session:
    name = str(entry.get("name") or entry.get("sessionId") or entry.get("pid"))
    identity = str(entry.get("sessionId") or entry.get("id") or "")
    pid = int(entry["pid"]) if str(entry.get("pid")).isdigit() else None
    place = str(entry.get("cwd") or "?")
    attach_id = str(entry.get("id") or "") if entry.get("kind") == "background" or group is Group.STOPPED else ""
    return Session(group, "claude", name, Path(place).name, text, since, id=identity, place=place, pid=pid, attach_id=attach_id, kind=_kind(entry, about))


def _kind(entry: dict, about: dict) -> Kind:
    if entry.get("kind") == "background" or about.get("kind") == "bg":
        return Kind.BACKGROUND
    if about.get("entrypoint") == "sdk-cli":
        return Kind.RUN
    if entry.get("kind") == "interactive" and about.get("entrypoint") == "cli":
        return Kind.WINDOW
    return Kind.UNKNOWN


def _config() -> Path:
    return claude_folder()


def _status_since(about: dict) -> float | None:
    try:
        return about["statusUpdatedAt"] / 1000
    except (KeyError, TypeError):
        return None


def has_conversation(session_id: str) -> bool:
    return conversation(_config(), session_id) is not None


def opened(entry: dict, session_id: str) -> bool:
    return bool(session_id and entry.get("sessionId") == session_id and entry.get("pid") and entry.get("status"))


def saved(pid: object, session_id: str) -> dict:
    found = _saved(pid)
    return found if found.get("sessionId") == session_id else {}


def of_process(pid: int, began: int) -> dict:
    found = _saved(pid)
    return found if (found.get("pid"), found.get("procStart")) == (pid, str(began)) else {}


def _saved(pid: object) -> dict:
    try:
        found = json.loads((_config() / "sessions" / f"{int(str(pid))}.json").read_text())
    except (OSError, ValueError, RecursionError):
        return {}
    return _with_real_time(found, "statusUpdatedAt") if isinstance(found, dict) else {}


def in_background_as(session_id: str) -> list[tuple[int, int, dict]]:
    known = processes.every()
    found = [(int(path.stem), about) for path in (_config() / "sessions").glob("*.json") if path.stem.isdecimal() and (about := _saved(path.stem)).get("sessionId") == session_id]
    return [(pid, known[pid].began, about) for pid, about in found if pid in known and of_process(pid, known[pid].began)]


def shares_name(session_id: str, name: str, drawn: Callable[[str], list[str]]) -> bool:
    known, wanted = processes.every(), drawn(name)
    saved = ((int(path.stem), _saved(path.stem)) for path in (_config() / "sessions").glob("*.json") if path.stem.isdecimal())
    others = [pid for pid, about in saved if about.get("sessionId") != session_id and drawn(str(about.get("name") or "")) == wanted]
    return any(pid in known and of_process(pid, known[pid].began) for pid in others)


def running(session_id: str) -> dict | None:
    for path in (_config() / "sessions").glob("*.json"):
        try:
            saved = json.loads(path.read_text())
            if saved["sessionId"] == session_id:
                os.kill(saved["pid"], 0)
                return _with_real_time(saved, "statusUpdatedAt")
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            continue
    return None


def _started(entry: dict) -> float | None:
    started = entry.get("startedAt")
    return started / 1000 if isinstance(started, int) else None


@dataclass
class _Turn:
    acted: float | None = None
    active: float | None = None


def _activity(entry: dict, turn: _Turn) -> tuple[str, str]:
    said, bare, direct = "", "", False
    for record, blocks in _records(entry, turn):
        if record.get("type") == "user" and not any(block.get("type") == "tool_result" for block in blocks):
            break
        for block in reversed(blocks if record.get("type") == "assistant" else []):
            if block.get("type") == "tool_use" and isinstance(block.get("name"), str):
                inner = block["name"] == WAITS_FOR_A_SCRIPT or record.get("isVirtual")
                if about := "" if direct else _about(record, part(block, "input")):
                    action, turn.acted = masked_lines(f"{block['name']}: {about}"), time_of(record)
                    return said or action, action
                if direct and not inner:
                    return said or masked_lines(bare), masked_lines(bare)
                if not inner:
                    bare, direct, turn.acted = block["name"], True, time_of(record)
                elif not bare:
                    bare, turn.acted = block["name"], time_of(record)
            elif isinstance(block.get("text"), str) and (line := shown_line(block["text"])):
                said = said or line
                if bare:
                    return said, masked_lines(bare)
    return said or masked_lines(bare), masked_lines(bare)


def with_latest(sessions: list[Session]) -> list[Session]:
    seen = [one for one in sessions if one.group is not Group.STOPPED and one.kind is not Kind.RUN]
    known = {one.id: _latest(one.id) for one in seen if one.id} if len(seen) <= FEW and consent.read_answers() else {}
    return [replace(one, latest=known.get(one.id)) for one in sessions]


def _latest(session_id: str) -> Latest:
    said, said_at, calls, ended = (), None, [], {}
    for record, blocks in islice(_records({"sessionId": session_id}), LATEST_RECORDS):
        at = time_of(record)
        if record.get("type") == "user":
            ended |= {block.get("tool_use_id"): at for block in blocks if block.get("type") == "tool_result"}
            continue
        texts = "\n".join(block["text"] for block in blocks if isinstance(block.get("text"), str))
        if not said and (said := last_lines(masked_lines(texts), LATEST_LINES)):
            said_at = at
        if not record.get("isVirtual"):
            calls += [_called(record, block, at, ended) for block in reversed(blocks) if _is_call(block)]
        if said and len(calls) >= LATEST_CALLS:
            break
    return Latest(said, said_at, tuple(calls[:LATEST_CALLS]))


def _is_call(block: dict) -> bool:
    return block.get("type") == "tool_use" and isinstance(block.get("name"), str) and block["name"] != WAITS_FOR_A_SCRIPT


def _called(record: dict, block: dict, at: float | None, ended: dict[object, float | None]) -> Call:
    about, name = _about(record, part(block, "input")), block["name"].rpartition("__")[2]
    done = ended.get(block.get("id"))
    return Call(masked_lines(f"{name}: {about}" if about else name), at, None if at is None or done is None else max(done - at, 0.0))


def _open_call(entry: dict, reason: str) -> str:
    calls = _open_calls(entry) if reason in (PERMISSION, INPUT) else []
    if reason == INPUT:
        asks = [part(call, "input").get("questions") for _, call in calls if call["name"] == "AskUserQuestion"]
        first = asks[0][0] if asks and isinstance(asks[0], list) and asks[0] else None
        said = first.get("question") if isinstance(first, dict) else None
        return masked_lines(said) if isinstance(said, str) and said.strip() else ""
    own = [call for _, call in calls if call["name"] not in CARRIERS]
    if len(own) == 1:
        return f"permission {_wanted(own[0])}"
    if own:
        return f"permission for one of {len(own)} calls: {'; '.join(_wanted(call).partition(' ')[2] for call in own)}"
    named = [f"{call['name']}: {about}" for record, call in calls if (about := _about(record, part(call, "input")))]
    return f"{reason} inside {masked_lines(named[0])}" if named else ""


def _wanted(call: dict) -> str:
    given = part(call, "input")
    for name, lead in (("command", "to run: "), ("file_path", f"for {call['name']}: "), ("url", f"for {call['name']}: ")):
        if isinstance(given.get(name), str) and given[name].strip():
            return lead + masked_lines(given[name])
    return f"for {call['name']}"


def _open_calls(entry: dict) -> list[tuple[dict, dict]]:
    answered, found = set(), []
    for record, blocks in _records(entry):
        results = {block.get("tool_use_id") for block in blocks if block.get("type") == "tool_result"}
        if record.get("type") == "user" and not results:
            break
        answered |= results
        found += [(record, block) for block in reversed(blocks) if block.get("type") == "tool_use" and isinstance(block.get("name"), str) and block.get("id") not in answered]
    return found[::-1]


def _about(record: dict, given: dict) -> str:
    about, path = given.get("description"), given.get("file_path")
    if isinstance(about, str) and about.strip():
        return " ".join(about.split())
    return " ".join(Path(path).name.split()) if isinstance(path, str) and not record.get("isVirtual") else ""


def _last_message(entry: dict) -> str:
    for record, blocks in _records(entry):
        texts = [str(block.get("text") or "") for block in blocks] if record.get("type") == "assistant" else []
        if any(text.strip() for text in texts):
            return "\n".join(texts)
    return ""


def context(session_id: str) -> int | None:
    for record in _saved_records(session_id):
        if record.get("subtype") == "compact_boundary":
            return _count(part(record, "compactMetadata"), ("postTokens",)) or None
        if record.get("type") == "assistant" and (size := _count(part(part(record, "message"), "usage"), CONTEXT)) != 0:
            return size
    return None


def _count(numbers: dict, names: tuple[str, ...]) -> int | None:
    held = [numbers[name] for name in names if name in numbers]
    return sum(held) if all(type(number) is int for number in held) else None


def last_step(session_id: str) -> tuple[float | None, bool]:
    last, ended = None, set()
    for record, blocks in _records({"sessionId": session_id}):
        last = last or time_of(record)
        results = {block.get("tool_use_id") for block in blocks if block.get("type") == "tool_result"}
        if record.get("type") == "user" and not results:
            break
        ended |= results
        if not record.get("isVirtual") and any(block.get("type") == "tool_use" and block.get("id") not in ended for block in blocks):
            return last, True
    return last, False


def _records(entry: dict, turn: _Turn | None = None) -> Iterator[tuple[dict, list[dict]]]:
    for record in _saved_records(str(entry.get("sessionId")), turn):
        if record.get("type") not in ("assistant", "user") or record.get("isMeta"):
            continue
        content = part(record, "message").get("content")
        yield record, [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _saved_records(session_id: str, turn: _Turn | None = None) -> Iterator[dict]:
    if not consent.read_sessions():
        return
    for path in (_config() / "projects").glob(f"*/{escape(session_id)}.jsonl"):
        for record in newest_records(path):
            if turn and turn.active is None:
                turn.active = time_of(record)
            if not record.get("isSidechain"):
                yield record
