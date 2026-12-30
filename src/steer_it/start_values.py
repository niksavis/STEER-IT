import contextlib
import fcntl
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path

from steer_it import claude, seen
from steer_it.session import TRACKER_SESSION, Session, SourceError, private, state_folder, tokens

FOLDER = "start-values"
SIZE = 200_000
AUTO = "auto"
SIZED = "autoCompactWindow"
EVENTS = ("SessionStart", "UserPromptSubmit")
PLAIN = ("--agent", "--model", "--effort")
TEXTS = ("--system-prompt", "--append-system-prompt", "--system-prompt-file", "--append-system-prompt-file")
SETTINGS = ("settings.json", "settings.local.json")
AGENT_NAME = re.compile(r"^name:\s*[\"']?(?P<name>[^\"'\n]+?)[\"']?\s*$", re.MULTILINE)
FIRST = ("startup", "clear")
NOT_SEEN = [-1, -1]
HOOK_WAITS = 0.2
START_WAITS = 2.0
UNREADABLE = "a command line that STEER-IT cannot read"
STAYS = ("agent", "model", "effort", "text", "autocompact", "tracker")
RESUMES = ("--resume", "-r", "--continue", "-c")
UNSEEN_AGENT = "its agent, which Claude Code does not show after claude --resume"


def words(pid: int) -> list[str]:
    try:
        line = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        line = b""
    found = [word.decode(errors="surrogateescape") for word in line.split(b"\0")[:-1]] if line.endswith(b"\0") and not line.endswith(b"\0\0") else []
    at = next((at for at, word in enumerate(found[:2]) if Path(word).name == "claude"), None)
    if at is None:
        raise ValueError(UNREADABLE)
    return found[at + 1 :]


def _pairs(given: list[str]) -> Iterator[tuple[str, str]]:
    left = iter(given)
    for word in left:
        if word == "--":
            return
        option, equals, value = word.partition("=")
        if option in (*PLAIN, *TEXTS, "--agents", "--settings", "--autocompact"):
            yield option, value if equals else next(left, "")


def options(given: list[str]) -> dict[str, object]:
    found, size = {}, None
    for option, value in _pairs(given):
        if option in PLAIN:
            found[option.removeprefix("--")] = value
        elif option in TEXTS:
            found |= {"text": True} if claude.added_text(value) else {}
        elif option == "--autocompact":
            size = _size(value)
        elif option == "--agents":
            found["agents"] = sorted(_object(option, value))
        else:
            held = _object(option, value)
            found |= {"hooks": sorted(held["hooks"])} if isinstance(held.get("hooks"), dict) and held["hooks"] else {}
            found |= {"autocompact": held[SIZED]} if isinstance(held.get(SIZED), int) else {}
            name = held["env"].get(claude.TRACKER_SESSION) if isinstance(held.get("env"), dict) else None
            found |= {"tracker": name} if isinstance(name, str) and name else {}
    if found.get("agent") == claude.NO_AGENT:
        del found["agent"]
    return found | ({"autocompact": size} if size else {})


def _size(value: str) -> int | str:
    try:
        return AUTO if value == AUTO else tokens(value)
    except SourceError:
        raise ValueError("an autocompact size that STEER-IT cannot read") from None


def _object(option: str, value: str) -> dict:
    try:
        held = json.loads(value)
    except ValueError:
        held = None
    if not isinstance(held, dict):
        raise ValueError(f"{option} in a form that STEER-IT cannot read")
    return held


def shown(size: int | str) -> str:
    return f"{size // 1000}k" if isinstance(size, int) and size % 1000 == 0 else str(size)


def sized(session_id: str, given: list[str], folder: str, chosen: str | None = None) -> tuple[list[str], str]:
    if chosen:
        return [*_without_size(given), f"--autocompact={chosen}"], f"It gets the autocompact size that you named, {chosen}"
    for option, value in _pairs(given):
        if option == "--autocompact" or (option == "--settings" and _is_size(_object(option, value).get(SIZED))):
            return given, "It keeps the autocompact size that it has now"
    if _is_size(size := read(session_id).get("autocompact")):
        return [*given, f"--autocompact={shown(size)}"], f"It gets back the autocompact size of its start, {shown(size)}"
    if size := set_by_person(folder):
        return given, f"Its autocompact size is {shown(size)}, from the settings of Claude Code"
    return [*given, f"--autocompact={shown(SIZE)}"], f"STEER-IT does not know its autocompact size, so it gets {shown(SIZE)}"


def stays(saved: dict[str, object], folder: str) -> str:
    if "autocompact" in saved:
        return "It keeps the autocompact size that it has now"
    if size := set_by_person(folder):
        return f"Its autocompact size is {shown(size)}, from the settings of Claude Code"
    return "It has no autocompact size, and a restart in the background cannot give it one"


def tracker(session_id: str, given: list[str], about: dict) -> str | None:
    record = read(session_id)
    known = options(given).get("tracker") or record.get("tracker") or _tracker_now(record, about)
    return known if isinstance(known, str) else None


def _tracker_now(record: dict, about: dict) -> str | None:
    match record.get("has"):
        case [pid, began, str(name)] if about and [pid, began] == _process(about):
            return name
    return None


def _without_size(given: list[str]) -> list[str]:
    kept, left = [], iter(given)
    for word in left:
        option, equals, value = word.partition("=")
        if option not in ("--autocompact", "--settings"):
            kept.append(word)
            continue
        value = value if equals else next(left, "")
        if option == "--settings":
            kept += [option, json.dumps({name: held for name, held in _object(option, value).items() if name != SIZED})]
    return kept


def _is_size(size: object) -> bool:
    return size == AUTO or isinstance(size, int)


def has_size(about: dict) -> bool:
    return _is_size(_now(about).get("autocompact")) or set_by_person(str(about.get("cwd") or "")) is not None


def set_by_person(folder: str) -> int | None:
    places = [claude._config() / SETTINGS[0], *(Path(folder) / ".claude" / name for name in SETTINGS)]
    sizes = [size for place in places if isinstance(size := seen.read(place).get(SIZED), int)]
    return sizes[-1] if sizes else None


def read(session_id: str) -> dict:
    return seen.read(_place(session_id))


def _place(session_id: str) -> Path:
    return state_folder() / FOLDER / seen.path("", "claude", session_id).name


def _keep(session_id: str, record: dict) -> None:
    if record != read(session_id):
        seen._replace(_place(session_id), record)


@contextlib.contextmanager
def _one_at_a_time(wait: float) -> Iterator[None]:
    folder = state_folder() / FOLDER
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder / ".lock", "a", opener=private) as lock:
        ends = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > ends:
                    raise SourceError("another STEER-IT process holds them") from None
                time.sleep(0.01)
        yield


def _process(about: dict) -> list:
    return [about.get("pid"), about.get("procStart")]


def given(about: dict) -> list[str]:
    if job := about.get("jobId"):
        flags = seen.read(claude._config() / "jobs" / str(job) / "state.json").get("respawnFlags") if str(job).isalnum() else None
        if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
            raise ValueError("the options of a background session that it cannot read")
        return flags
    return words(about["pid"])


def _now(about: dict) -> dict[str, object]:
    return options(given(about))


def started(name: str, session_id: str, role: str | None, given: dict[str, str | None]) -> None:
    try:
        _started(session_id, role, given)
    except (OSError, ValueError, SourceError) as error:
        print(f"steer: {name} started, but STEER-IT did not keep its start values: {error}", file=sys.stderr)


def _started(session_id: str, role: str | None, given: dict[str, str | None]) -> None:
    record: dict[str, object] = {option: given[option] for option in ("agent", "model", "effort") if given.get(option)}
    if record.get("agent") == claude.NO_AGENT:
        del record["agent"]
    if size := given.get("autocompact"):
        record["autocompact"] = tokens(size)
    if role:
        record["role"] = role
    if hooks := given.get("hooks"):
        record["hooks"] = sorted(_object("hooks", hooks))
    if given.get("system"):
        record["text"] = True
    with _one_at_a_time(START_WAITS):
        _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": _process(claude.running(session_id) or {}), **record})


def at_event(event: dict) -> None:
    session_id = event.get("session_id")
    process = seen.vendor_process(os.getppid())
    if event.get("hook_event_name") not in EVENTS or not isinstance(session_id, str) or process is None or process[2] != "claude":
        return
    about = claude.saved(process[0], session_id)
    record = read(session_id)
    if not about or record.get("process") != _process(about) or _tracker_now(record, about) is None:
        with _one_at_a_time(HOOK_WAITS):
            _note(session_id, process[0], about, event.get("source"))


def _note(session_id: str, pid: int, about: dict, source: object) -> None:
    record = read(session_id)
    if source == "resume" and record.get("process") == [None, None]:
        record = {**record, "process": NOT_SEEN}
        _keep(session_id, record)
    try:
        now = _given_now(about)
        name = next((os.environ[variable] for variable in TRACKER_SESSION if os.environ.get(variable)), "")
        now["has"] = [*_process(about), name]
        if name and not (about.get("jobId") and record.get("tracker")):
            now["tracker"] = name
        record = record and {**record, **{key: now[key] for key in ("has", "tracker") if key in now}}
    except (ValueError, KeyError):
        if not record and source in FIRST:
            _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": [pid, None]})
        return
    if record.get("hooks") and now.get("hooks"):
        now["hooks"] = sorted({*_events(record), *_events(now)})
    known, began = record.get("process") or [None, None]
    if not record or (known and known != pid and not began):
        late = {} if source in FIRST else {"late": True}
        _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": _process(about), **late, **now})
    elif not began and (known or source != "resume"):
        _keep(session_id, {**now, **record, "process": _process(about)})
    elif not record.get("agent") and compared(record, about) == ([], []):
        _keep(session_id, {**record, **now, "process": _process(about)})
    else:
        _keep(session_id, {**record, **now})


def _events(record: dict) -> list[str]:
    found = record.get("hooks")
    return found if isinstance(found, list) else []


def _given_now(about: dict) -> dict[str, object]:
    now = {option: value for option, value in _now(about).items() if option != "agents"}
    return now | ({"agent": agent} if (agent := _agent(about)) else {})


def _agent(about: dict) -> str:
    agent = about.get("agent")
    return agent if isinstance(agent, str) and agent != claude.NO_AGENT else ""


def moved(session_id: str, before: list, given: list[str]) -> None:
    with _one_at_a_time(START_WAITS):
        record, about = read(session_id), claude.running(session_id)
        if about and record and record.get("process") == before:
            now = {option: value for option, value in options(given).items() if option != "agents"}
            _keep(session_id, {**record, **now, "process": _process(about)})


def taken(session_id: str, process: list, role: str, given: list[str]) -> None:
    now = {option: value for option, value in options(given).items() if option != "agents"}
    with _one_at_a_time(START_WAITS):
        first = {option: value for option, value in read(session_id).items() if option in STAYS}
        _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": process, "role": role, **first, **now})


def agent_of(session_id: str, about: dict, given: list[str], folder: str) -> tuple[str, str]:
    live, first = _agent(about), read(session_id).get("agent")
    if live or (isinstance(first, str) and first and _has_file(first, Path(folder))):
        return live or str(first), ""
    if first:
        return "", f"its agent {seen.clean(str(first), 64)} (STEER-IT finds no file of it)"
    return "", UNSEEN_AGENT if any(word.partition("=")[0] in RESUMES for word in given) else ""


def put_back(session_id: str, record: dict) -> None:
    with _one_at_a_time(START_WAITS):
        if record:
            _keep(session_id, record)
        else:
            _place(session_id).unlink(missing_ok=True)


def first_known(session: Session) -> bool:
    record = read(session.id)
    pid, began = record.get("process") or [None, None]
    return bool(record) and not record.get("late") and (began is not None or pid is None)


def compare(session: Session) -> tuple[list[str], list[str]] | None:
    record = read(session.id)
    about = claude.saved(session.pid, session.id)
    return compared(record, about) if record else None


def compared(record: dict, about: dict) -> tuple[list[str], list[str]]:
    if about and record.get("process") == _process(about):
        return [], []
    try:
        now = _now(about)
    except (ValueError, KeyError):
        return [], ["its options"]
    lost, unknown = [], []
    size, folder = record.get("autocompact"), str(about.get("cwd") or "")
    if _is_size(size) and not now.get("autocompact") and set_by_person(folder) != size:
        lost.append(f"its autocompact size {shown(size)}")
    role = f"its role {record['role']}" if record.get("role") else "its first start"
    if set(_events(record)) - set(_events(now)):
        lost.append(f"the hooks of {role}")
    if record.get("text") and not now.get("text"):
        (unknown if about.get("jobId") else lost).append(f"the text of {role}")
    if agent := record.get("agent"):
        if _agent(about) != agent:
            lost.append(f"its agent {agent}")
        elif agent not in now.get("agents", ()) and not _has_file(agent, Path(folder)):
            unknown.append(f"its agent {agent} (STEER-IT finds no file of it)")
    held = now.get("tracker") or _tracker_now(record, about)
    if record.get("tracker") and held != record["tracker"]:
        (unknown if held is None else lost).append(f"its tracker session name {seen.clean(str(record['tracker']), 128)}")
    return lost, unknown


def _has_file(agent: str, folder: Path) -> bool:
    for place in (*(each / ".claude" / "agents" for each in (folder, *folder.parents)), claude._config() / "agents"):
        for file in place.glob("**/*.md"):
            try:
                found = AGENT_NAME.search(file.read_text(encoding="utf-8", errors="replace")[:4000])
            except OSError:
                continue
            if found and found["name"] == agent:
                return True
    return False
