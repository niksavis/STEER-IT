import contextlib
import json
import os
import shlex
import subprocess
import time
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import beside
from steer_it.processes import SHELLS
from steer_it.session import Group, Kind, Session, SourceError, missing, on_terminal, private, state_folder, visible

PROCESSES = Path("/proc")
TIMEOUT_SECONDS = 20
QUICK_SECONDS = 2
FOCUS_SECONDS = 5
KNOWN_FOR = 30
SILENT_FOR = 10
SILENT_UNTIL: dict[tuple[str, ...], float] = {}
PROGRAMS: dict[str, dict[int, str]] = {}
LAST: dict[str, tuple[list[dict], dict[str, str], float]] = {}
NO_MESSAGE = "no message yet"
ASKS = "a question or a permission prompt, in its Herdr tab"
PASSED_ON = ("XDG_STATE_HOME", "COPILOT_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR")
TRACKER_SESSION = "BASICLY_TRACKER_SESSION"
SOCKETS = ("HERDR_SOCKET_PATH", "HERDR_CLIENT_SOCKET_PATH")
NESTED = {"TMUX", "STY", "ZELLIJ"}
NO_SERVER = '"code":"server_not_running"'


class NotStarted(SourceError):
    pass


class Closed(SourceError):
    pass


@dataclass(frozen=True)
class Tab:
    id: str
    name: str
    tool: str


def inside() -> bool:
    return os.environ.get("HERDR_ENV") == "1" and not beside.name()


def folders() -> list[Path]:
    return [Path.home() / ".config" / "herdr", *(Path(os.environ[name]).parent for name in SOCKETS if os.environ.get(name))]


def open_tab(name: str, tool: str, *command: str) -> str:
    place = os.environ.get("HERDR_WORKSPACE_ID")
    passed = [part for key in PASSED_ON if key in os.environ for part in ("--env", f"{key}={os.environ[key]}")]
    passed += ["--env", f"{TRACKER_SESSION}={name}"]
    where = ["--workspace", place] if place else []
    made = _ask("tab", "create", "--label", name, "--cwd", os.getcwd(), "--no-focus", *where, *passed)
    try:
        tab, pane = made["tab"]["tab_id"], made["root_pane"]["pane_id"]
    except (KeyError, TypeError):
        tab = pane = None
    if not isinstance(tab, str) or not isinstance(pane, str):
        raise SourceError("herdr tab create gave no usable answer.")
    with open(_saved(), "a", opener=private) as file:
        file.write(json.dumps({"id": tab, "name": name, "tool": tool}) + "\n")
    _call("pane", "run", pane, shlex.join(command))
    return tab


def focus(tab: str) -> None:
    _call("tab", "focus", tab, within=FOCUS_SECONDS)


def focus_pane(pane: str) -> None:
    _call("agent", "focus", pane, within=FOCUS_SECONDS)


def saved_tabs() -> list[tuple[str, str, str]]:
    return [(tab.id, tab.name, tab.tool) for tab in _tabs()]


def focused(pane: str, sockets: dict[str, str] | None = None) -> bool:
    try:
        found = _ask("pane", "get", pane, within=QUICK_SECONDS, sockets=sockets)["pane"]["focused"]
    except (KeyError, TypeError):
        found = None
    if not isinstance(found, bool):
        raise SourceError("herdr pane get gave no usable answer.")
    return found


def _variables(pid: int) -> dict[str, str]:
    return dict(each.partition("=")[::2] for each in os.fsdecode((PROCESSES / str(pid) / "environ").read_bytes()).split("\0"))


def _sits_in(pid: int, pane: str) -> bool:
    here = pane, {name: os.environ[name] for name in SOCKETS if name in os.environ}
    try:
        return bool(pane) and place_of(pid) == here and not NESTED & _variables(pid).keys() and on_terminal(pid)
    except OSError:
        return False


def place_of(pid: int) -> tuple[str, dict[str, str]] | None:
    variables = _variables(pid)
    if variables.get("HERDR_ENV") != "1":
        return None
    return variables.get("HERDR_PANE_ID", ""), {name: variables[name] for name in SOCKETS if name in variables}


def session_places(within: float = TIMEOUT_SECONDS) -> dict[str, tuple[str, str]]:
    return {name: (tab, _text(agent, "pane_id")) for agent in _blocked_last(agents(within)) if (name := session_id(agent)) and (tab := _text(agent, "tab_id"))}


def find(name: str, tool: str, known: dict[str, str]) -> tuple[Tab, str] | None:
    if not inside():
        return None
    labels = tab_labels()
    sessions = {tab: session_id(agent) for agent in agents() if (tab := _text(agent, "tab_id"))} | known
    for tab in reversed(_tabs()):
        if tab.tool == tool and labels.get(tab.id) == tab.name and name in (tab.name, sessions.get(tab.id)):
            return tab, sessions.get(tab.id, "")
    return None


def with_waiting(sessions: list[Session], tool: str, known: dict[str, str] | None = None) -> list[Session]:
    if not sessions or not inside():
        return sessions
    every, labels, answered_at = _last_known()
    agents = [agent for agent in every if agent.get("agent") == tool]
    late = time.monotonic() - answered_at >= KNOWN_FOR
    saved = {tab.id: tab.name for tab in _tabs() if tab.tool == tool}
    tabs, exact = {}, {name: agent for agent in _blocked_last(agents) if (name := session_id(agent))}
    alone = Counter(_text(agent, "tab_id") for agent in agents)

    def pane(session: Session, agent: dict) -> str:
        tab, name = _text(agent, "tab_id"), session_id(agent)
        sure = (known or {}).get(tab) == session.id or (saved.get(tab) == session.name and labels.get(tab) == saved.get(tab))
        return _text(agent, "pane_id") if (name == session.id if name else tab and sure and alone[tab] == 1) else ""

    for agent in agents:
        tab = _text(agent, "tab_id")
        tabs |= {key: agent for key in (session_id(agent), saved.get(tab), (known or {}).get(tab)) if key}
    found = [exact.get(session.id) or tabs.get(session.id) or tabs.get(session.name) for session in sessions]
    if late:
        return [replace(session, group=Group.UNKNOWN) if agent and session.group in (Group.IDLE, Group.WORKING) else session for session, agent in zip(sessions, found)]
    return [_with_tab(replace(session, pane=pane(session, agent), pane_tab=_text(agent, "tab_id")) if agent else session, agent, saved, labels) for session, agent in zip(sessions, map(_if_sure, sessions, found))]


def _if_sure(session: Session, agent: dict | None) -> dict | None:
    if not agent or agent.get("agent_status") != "blocked" or session_id(agent) == session.id:
        return agent
    return None if session_id(agent) else {"tab_id": agent.get("tab_id")}


def with_unlisted(listed: list[Session], held_by: list[int], tool: str, places_known: bool = True, only_blocked: bool = False) -> list[Session]:
    found = unlisted(listed, tool, held_by, places_known, only_blocked)
    own = {row.id: row for row in found if row.id}
    return [*(_in_pane(session, own[session.id]) if session.id in own else session for session in listed), *(row for row in found if not row.id)]


def _in_pane(session: Session, row: Session) -> Session:
    tab, named = (row.tab, row.tab_name) if row.tab else (session.tab, session.tab_name)
    session = replace(session, pane=row.pane, pane_tab=row.pane_tab, tab=tab, tab_name=named, name_of_tab_only=tab != session.tab)
    return session if session.group is Group.WAITING else replace(session, group=row.group, text=row.text, wait_began_unseen=True)


def unlisted(listed: list[Session], tool: str, held_by: Collection[int], places_known: bool = True, only_blocked: bool = False) -> list[Session]:
    if not inside():
        return []
    every, labels, answered_at = LAST["states"] if listed and "states" in LAST else _last_known(QUICK_SECONDS)
    if time.monotonic() - answered_at >= KNOWN_FOR:
        return []
    saved = {tab.id: tab.name for tab in _tabs() if tab.tool == tool}
    taken = {session.pane for session in listed if session.pane}
    unplaced = {session.place for session in listed if not session.pane and session.kind is Kind.UNKNOWN}
    every = [agent for agent in every if agent.get("agent") == tool]
    waiting = [session for session in listed if session.group is Group.WAITING]
    placed = {session.id: session.pane for session in listed if session.pane}
    found, ask = [], True
    for agent in every:
        pane, tab, told = _text(agent, "pane_id"), _text(agent, "tab_id"), session_id(agent)
        unseen = agent.get("agent_status") == "blocked" and not any((pane and session.pane == pane) or (told and session.id == told) for session in waiting)
        sure = not only_blocked and pane and tab and not told and pane not in taken and (places_known or not unplaced)
        if not unseen and not sure:
            continue
        place = _text(agent, "cwd")
        began = time.monotonic()
        processes, current = _foreground(pane, ask)
        ask = ask and time.monotonic() - began < QUICK_SECONDS
        held = [pid for pid in held_by if pid in processes]
        process = None if held else next((pid for pid, program in processes.items() if program == tool), None)
        sure = sure and process and place not in unplaced
        ended = current and all(program.removeprefix("-") in SHELLS for program in processes.values())
        if not sure and (ended or not unseen):
            continue
        near = [(session, pid) for session, pid in zip(listed, held_by) if placed.get(session.id, pane) == pane] if unseen else []
        here = [session for session, pid in near if (pid in held if current else session.group is Group.WAITING and _sits_in(pid, pane))]
        leads = [(session, pid) for session, pid in zip(listed, held_by) if pid in held and session.kind is not Kind.STARTED]
        own = leads[0][0].id if current and len(leads) == 1 and set(held) == {leads[0][1]} and leads[0][0] in here else ""
        waits = next((session.id for session in here if session.group is Group.WAITING), "")
        if own or waits:
            placed[own or waits] = pane
        if waits and not own:
            continue
        shown = "" if sure or not tab else f"tab {visible(tab)}"
        name = saved[tab] if tab in saved and labels.get(tab) == saved[tab] else NO_MESSAGE if sure else shown
        group = Group.IDLE if agent.get("agent_status") == "idle" else Group.UNKNOWN
        session = Session(group, tool, name, Path(place).name, "", None, id=own, place=place, tab_name=shown, pid=process, kind=Kind.WINDOW, pane=pane, pane_tab=tab)
        found.append(_with_tab(session, agent, saved, labels))
    return found


def _foreground(pane: str, ask: bool) -> tuple[dict[int, str], bool]:
    try:
        if not ask or not pane:
            raise SourceError("another pane of Herdr is slow")
        listed = _ask("pane", "process-info", "--pane", pane, within=QUICK_SECONDS)["process_info"]["foreground_processes"]
        PROGRAMS[pane] = {int(process["pid"]): str(process.get("name")) for process in listed}
    except (SourceError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return {pid: name for pid, name in PROGRAMS.get(pane, {}).items() if name.removeprefix("-") not in SHELLS and (PROCESSES / str(pid)).exists()}, False
    return PROGRAMS[pane], True


def _last_known(first: float = TIMEOUT_SECONDS) -> tuple[list[dict], dict[str, str], float]:
    within = QUICK_SECONDS if LAST else first
    every, labels, answered_at = LAST.get("states", ([], {}, float("-inf")))
    store = bool(LAST) or first == TIMEOUT_SECONDS
    with contextlib.suppress(SourceError):
        every, answered_at = agents(within), time.monotonic()
        labels = tab_labels(within)
        store = True
    if store:
        LAST["states"] = every, labels, answered_at
    return every, labels, answered_at


def _with_tab(session: Session, agent: dict | None, saved: dict[str, str], labels: dict[str, str]) -> Session:
    if not agent:
        return session
    if session.kind is Kind.UNKNOWN:
        session = replace(session, kind=Kind.WINDOW)
    tab = _text(agent, "tab_id")
    if tab in saved and labels.get(tab) == saved[tab]:
        session = replace(session, tab=tab, tab_name=saved[tab])
    if agent.get("agent_status") == "blocked" and session.group is not Group.WAITING:
        session = replace(session, group=Group.WAITING, text=ASKS, wait_began_unseen=True)
    if agent.get("agent_status") == "working" and session.group is Group.UNKNOWN:
        session = replace(session, group=Group.WORKING)
    return session


def tab_labels(within: float = TIMEOUT_SECONDS) -> dict[str, str]:
    return {tab["tab_id"]: visible(tab.get("label") or "") for tab in _listed("tab", within)}


def session_id(agent: dict) -> str:
    session = agent.get("agent_session")
    return _text(session, "value") if isinstance(session, dict) else ""


def agents(within: float = TIMEOUT_SECONDS) -> list[dict]:
    return _listed("agent", within)


def _listed(kind: str, within: float) -> list[dict]:
    answer = _ask(kind, "list", within=within)
    found = answer.get(f"{kind}s") if isinstance(answer, dict) else None
    if not isinstance(found, list) or not all(map(USABLE[kind], found)):
        raise SourceError(f"herdr {kind} list gave no usable answer.")
    return found


def _blocked_last(found: list[dict]) -> list[dict]:
    return sorted(found, key=lambda agent: agent.get("agent_status") == "blocked")


def _is_agent(entry: object) -> bool:
    if not _has_texts(entry, "agent", "agent_status", "tab_id", "pane_id", "cwd"):
        return False
    session = entry.get("agent_session")
    return session is None or _has_texts(session, "value")


def _is_tab(entry: object) -> bool:
    return _has_texts(entry, "tab_id", "label") and bool(entry.get("tab_id"))


def _has_texts(entry: object, *names: str) -> bool:
    return isinstance(entry, dict) and all(isinstance(entry.get(name), str | None) for name in names)


USABLE = {"agent": _is_agent, "tab": _is_tab}


def _text(entry: dict, name: str) -> str:
    value = entry.get(name)
    return value if isinstance(value, str) else ""


def screen(pane: str, form: str, within: float = TIMEOUT_SECONDS) -> str:
    return _call("pane", "read", pane, "--source", "visible", "--format", form, within=within)


def commands(pane: str) -> list[list[str]]:
    found = []
    for process in _ask("pane", "process-info", "--pane", pane)["process_info"]["foreground_processes"]:
        try:
            line = (PROCESSES / str(int(process["pid"])) / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue
        found.append(line.decode("utf-8", "replace").rstrip("\0").split("\0"))
    return found


def processes(pane: str) -> dict:
    return _ask("pane", "process-info", "--pane", pane)["process_info"]


def notify(title: str, text: str) -> None:
    _call("notification", "show", title, f"--body={text}", "--sound=request", within=QUICK_SECONDS)


def interrupt(pane: str) -> None:
    _call("pane", "send-keys", pane, "ctrl+c")


def type_command(pane: str, words: list[str]) -> None:
    _call("pane", "run", pane, shlex.join(words))


def prompt(pane: str, text: str) -> None:
    _call("agent", "prompt", pane, text, both=True)


def close(tab: Tab) -> None:
    _call("tab", "close", tab.id)


def _saved() -> Path:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    return state_folder() / "tabs.jsonl"


def _tabs() -> list[Tab]:
    try:
        return [Tab(**json.loads(line)) for line in (state_folder() / "tabs.jsonl").read_text().splitlines()]
    except FileNotFoundError:
        return []


def _ask(*arguments: str, within: float = TIMEOUT_SECONDS, sockets: dict[str, str] | None = None) -> dict:
    try:
        return json.loads(_call(*arguments, within=within, sockets=sockets))["result"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise SourceError(f"herdr {arguments[0]} {arguments[1]} gave no usable answer.") from None


def _call(*arguments: str, both: bool = False, within: float = TIMEOUT_SECONDS, sockets: dict[str, str] | None = None) -> str:
    if beside.name():
        raise SourceError("a second STEER-IT does not use Herdr, because the panes there belong to the first one.")
    reached = os.environ if sockets is None else sockets
    asked, target = " ".join(arguments[:2]), (*(reached.get(name, "") for name in SOCKETS), *arguments[:4])
    if within <= QUICK_SECONDS and time.monotonic() < SILENT_UNTIL.get(target, 0.0):
        raise SourceError(f"herdr {asked} gave no answer a moment ago.")
    variables = None if sockets is None else {name: value for name, value in os.environ.items() if name not in SOCKETS} | sockets
    try:
        result = subprocess.run(
            ["herdr", *arguments], capture_output=True, text=True, timeout=within, stdin=subprocess.DEVNULL, env=variables
        )
    except FileNotFoundError:
        raise SourceError("herdr is not on PATH. Install Herdr or add it to PATH.") from None
    except subprocess.TimeoutExpired:
        SILENT_UNTIL[target] = time.monotonic() + SILENT_FOR
        raise SourceError(f"herdr {asked} gave no answer in {within:g} seconds.") from None
    except UnicodeDecodeError:
        raise SourceError(f"herdr {asked} gave no usable answer.") from None
    except (OSError, ValueError) as error:
        if isinstance(error, OSError) and missing("herdr", error):
            raise NotStarted("herdr is not on PATH. Install Herdr or add it to PATH.") from None
        raise NotStarted(f"herdr {asked} could not start: {error}") from None
    SILENT_UNTIL.pop(target, None)
    if result.returncode != 0:
        if NO_SERVER in f"{result.stderr}{result.stdout}".replace(" ", ""):
            raise Closed("Herdr is closed.")
        told = f"{result.stderr}\n{result.stdout}" if both else (result.stderr or result.stdout)
        raise SourceError(told.strip() or f"herdr {arguments[0]} {arguments[1]} failed.")
    return result.stdout
