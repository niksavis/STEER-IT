import json
import os
import re
import sys
from pathlib import Path

from steer_it import claude, seen
from steer_it.session import Session, SourceError, state_folder, tokens

FOLDER = "start-values"
SIZE = 200_000
AUTO = "auto"
SIZED = "autoCompactWindow"
EVENTS = ("SessionStart", "UserPromptSubmit")
PLAIN = ("--agent", "--model", "--effort")
TEXTS = ("--system-prompt", "--append-system-prompt", "--system-prompt-file", "--append-system-prompt-file")
SETTINGS = ("settings.json", "settings.local.json")
AGENT_NAME = re.compile(r"^name:\s*[\"']?(?P<name>[^\"'\n]+?)[\"']?\s*$", re.MULTILINE)
AGAIN = ("--resume", "-r", "--continue", "-c")
UNREADABLE = "a command line that STEER-IT cannot read"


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


def options(given: list[str]) -> dict[str, object]:
    found, size, left = {}, None, iter(given)
    for word in left:
        if word == "--":
            break
        option, equals, value = word.partition("=")
        if option in AGAIN:
            found["again"] = True
        if option not in (*PLAIN, *TEXTS, "--agents", "--settings", "--autocompact"):
            continue
        value = value if equals else next(left, "")
        if option in PLAIN:
            found[option.removeprefix("--")] = value
        elif option in TEXTS:
            found["text"] = True
        elif option == "--autocompact":
            size = _size(value)
        else:
            held = _object(option, value)
            if option == "--agents":
                found["agents"] = sorted(held)
            else:
                found |= {"hooks": True} if held.get("hooks") else {}
                found |= {"autocompact": held[SIZED]} if isinstance(held.get(SIZED), int) else {}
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


def sized(session_id: str, given: list[str], folder: str) -> tuple[list[str], str]:
    if size := options(given).get("autocompact"):
        return given, f"Its autocompact size stays {shown(size)}"
    if _is_size(size := read(session_id).get("autocompact")):
        return [*given, f"--autocompact={shown(size)}"], f"It gets back the autocompact size of its start, {shown(size)}"
    if size := set_by_person(folder):
        return given, f"Its autocompact size is {shown(size)}, from your settings"
    return [*given, f"--autocompact={shown(SIZE)}"], f"STEER-IT does not know its autocompact size, so it gets {shown(SIZE)}"


def _is_size(size: object) -> bool:
    return size == AUTO or isinstance(size, int)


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


def _process(about: dict) -> list:
    return [about.get("pid"), about.get("procStart")]


def _now(about: dict) -> dict[str, object]:
    if job := about.get("jobId"):
        flags = seen.read(claude._config() / "jobs" / str(job) / "state.json").get("respawnFlags") if str(job).isalnum() else None
        if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
            raise ValueError("the options of a background session that it cannot read")
        return options(flags)
    return options(words(about["pid"]))


def started(name: str, session_id: str, role: str | None, given: dict[str, str | None]) -> None:
    try:
        _started(name, session_id, role, given)
    except (OSError, ValueError, SourceError) as error:
        print(f"steer: {name} started, but STEER-IT did not keep its start values: {error}", file=sys.stderr)


def _started(name: str, session_id: str, role: str | None, given: dict[str, str | None]) -> None:
    about = claude.running(session_id) or {}
    record: dict[str, object] = {option: given[option] for option in ("agent", "model", "effort") if given.get(option)}
    if size := given.get("autocompact"):
        record["autocompact"] = tokens(size)
    if role:
        record["role"] = role
    record |= {"hooks": True} if given.get("hooks") else {}
    record |= {"text": True} if role and given.get("system") else {}
    _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": _process(about), **record})


def at_event(event: dict) -> None:
    session_id = event.get("session_id")
    process = seen.vendor_process(os.getppid())
    if event.get("hook_event_name") not in EVENTS or not isinstance(session_id, str) or process is None or process[2] != "claude":
        return
    about = claude.saved(process[0], session_id)
    if not about:
        return
    record = read(session_id)
    now = {option: value for option, value in _now(about).items() if option not in ("agents", "again")}
    if not record:
        named = {"agent": about["agent"]} if isinstance(about.get("agent"), str) else {}
        late = {"late": True} if _now(about).get("again") else {}
        _keep(session_id, {"v": seen.FORMAT, "id": session_id, "process": _process(about), **late, **named, **now})
    elif compared(record, about) == ([], []):
        _keep(session_id, {**record, **now, "process": _process(about)})
    else:
        _keep(session_id, {**record, **now})


def moved(session_id: str, before: list, given: list[str]) -> None:
    record, about = read(session_id), claude.running(session_id)
    if about and record and record.get("process") == before:
        _keep(session_id, {**record, **{option: value for option, value in options(given).items() if option not in ("agents", "again")}, "process": _process(about)})


def compare(session: Session) -> tuple[list[str], list[str]] | None:
    record = read(session.id)
    about = claude.saved(session.pid, session.id)
    if not record or not about or (record.get("late") and not record.get("autocompact")):
        return None
    return compared(record, about)


def compared(record: dict, about: dict) -> tuple[list[str], list[str]]:
    if record.get("process") == _process(about):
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
    if record.get("hooks") and not now.get("hooks"):
        lost.append(f"the hooks of {role}")
    if record.get("text") and not now.get("text"):
        (unknown if about.get("jobId") else lost).append(f"the text of {role}")
    if agent := record.get("agent"):
        if about.get("agent") != agent:
            lost.append(f"its agent {agent}")
        elif agent not in now.get("agents", ()) and not _has_file(agent, Path(folder)):
            unknown.append(f"its agent {agent} (STEER-IT finds no file of it)")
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
