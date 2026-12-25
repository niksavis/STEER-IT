import contextlib
import re
import shutil
import time
from dataclasses import dataclass

from steer_it import claude, herdr, masking, own_delivery
from steer_it.own_delivery import MARKERS, Refused, Unclear
from steer_it.session import SourceError

READY = ("idle", "done")
RULE = re.compile(r"─+")
COLOR = re.compile(r"\x1b\[[0-9;]*m")
ATTACH_ID = re.compile(r"[0-9a-f]{8}[0-9a-f-]*")
COLOR_LEFT = re.compile(r"[\x1b?]\[[0-9;?]*[A-Za-z]")
WORD = re.compile(r"[^\s\"'<>]+")
OF_A_PATH = ("/", chr(92), "~")
SENT, NOT_SENT, NOT_KNOWN = "sent", "not sent", "typed, not confirmed"
UNREAD = "STEER-IT reads no conversation, so it does not know if the session read it"
LONGEST_REASON = 400
LONGEST_ERROR = 2000
EMPTY = re.compile(r"\s*(?:\x1b\[0m)*(?:\x1b\[2m[^\x1b]*(?:\x1b\[0m)+)?\s*")


@dataclass(frozen=True)
class Result:
    state: str
    at: float | None
    reason: str
    tool: str
    session: str
    name: str
    pane: str
    read: float | None = None
    read_missing: str = UNREAD


def send(to: str, text: str, session: str | None = None, for_claude: str = "") -> Result:
    seen = {"tool": "", "session": session or "", "pane": ""}
    state, at, reason = SENT, None, ""
    try:
        if not text.strip():
            raise Refused("the text is empty")
        if not _to_own_tab(to, text, for_claude, session, seen):
            _to_herdr(to, text + for_claude, session, seen)
        at = time.time()
    except Refused as refusal:
        state, reason = NOT_SENT, _one_line(str(refusal))
    except Unclear as unclear:
        state, reason = NOT_KNOWN, _one_line(str(unclear))
    return Result(state=state, at=at, reason=reason, name=_printable(to), **seen)


def deliver(to: str, text: str, session: str | None = None) -> str:
    return _to_own_tab(to, text, "", session, {}) or _deliver(to, text, session, {})


def where(pane: str) -> str:
    return f"{'STEER-IT tab' if pane.startswith('@') else 'Herdr pane'} {pane}"


def _to_own_tab(to: str, text: str, for_claude: str, session: str | None, seen: dict[str, str]) -> str:
    target = own_delivery.find(to, session)
    if target is None:
        return ""
    seen.update(tool=target.tool, session=target.session, pane=target.window.handle)
    return own_delivery.deliver(target, to, text + for_claude if target.tool == "claude" else text)


def _to_herdr(to: str, text: str, session: str | None, seen: dict[str, str]) -> None:
    if text.lstrip().startswith("-"):
        raise Refused("the text starts with a minus sign, and herdr would read it as an option; start it with a word")
    running = _running(to)
    if not running or (session is not None and session not in running):
        raise Refused(f"no running Claude session has the name {to}{' and this id' if session is not None else ''}; STEER-IT delivers to Codex and Copilot only in a STEER-IT tab, and to no ended session")
    _deliver(to, text, session or (running[0] if len(running) == 1 else None), seen)


def _running(to: str) -> list[str]:
    try:
        return claude.session_ids(to)
    except (SourceError, OSError, ValueError) as error:
        raise Refused(f"STEER-IT could not read the running sessions: {_clean(error)}") from None


def _one_line(text: str) -> str:
    line = _printable(" ".join(text.split()))
    half = LONGEST_REASON // 2
    return line if len(line) <= LONGEST_REASON else f"{line[:half]} ... {line[-half:]}"


def _clean(error: Exception) -> str:
    text = str(error)
    kept = text if len(text) <= LONGEST_ERROR else text[:LONGEST_ERROR].rpartition(" ")[0]
    plain = _printable(" ".join(COLOR_LEFT.sub("", kept).replace("?", "").split()))
    return masking.masked(WORD.sub(_without_path, plain))


def _without_path(word: re.Match) -> str:
    return "(path)" if any(sign in word[0] for sign in OF_A_PATH) else word[0]


def _printable(text: str) -> str:
    return "".join(each for each in text if each.isprintable())


def _deliver(to: str, text: str, session: str | None, seen: dict[str, str]) -> str:
    try:
        agent = _agent(to, session, seen)
        pane = str(agent["pane_id"])
        before = _checked(to, pane, not _reported(agent))
        again = herdr.screen(pane, "ansi")
        _no_marker(to, COLOR.sub("", again))
        if _box(again) != before:
            raise Refused(f"the screen of {to} changed between two reads; deliver it when the pane is still")
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        if shutil.which("herdr") is None:
            raise Refused(f"no STEER-IT tab shows {to}, and herdr is not on PATH") from None
        raise Refused(f"STEER-IT could not read the pane of {to}: {_clean(error)}") from None
    try:
        herdr.prompt(pane, text)
    except UnicodeDecodeError:
        raise Unclear(
            f"herdr agent prompt to {to} gave an answer that STEER-IT cannot read. The order may be typed in pane {pane}. Look at that pane before you send it again."
        ) from None
    except herdr.NotStarted as error:
        raise Refused(f"herdr could not start with this text: {_clean(error)}") from None
    except SourceError as error:
        if "agent_blocked" in str(error):
            raise Refused(f"Herdr reports that {to} waits on a dialog") from None
        raise Unclear(
            f"herdr agent prompt to {to} ended without a clear result ({_clean(error)}). The order may be typed in pane {pane}. Look at that pane before you send it again."
        ) from None
    _left(to, pane, not _reported(agent))
    return pane


def _left(to: str, pane: str, named: bool) -> None:
    until = time.monotonic() + own_delivery.WITHIN
    while time.monotonic() < until:
        with contextlib.suppress(SourceError, OSError, ValueError):
            if _empty(_box(herdr.screen(pane, "ansi")), to, named):
                return
        time.sleep(own_delivery.LOOK_EVERY)
    raise Unclear(f"the input of {to} did not get empty after Enter. The order may be typed in pane {pane}. Look at that pane before you send it again.")


def shown(to: str, session: str) -> tuple[str, bool]:
    try:
        agent = _agent(to, session)
        pane = str(agent["pane_id"])
        screen = herdr.screen(pane, "text")
        try:
            _checked(to, pane, not _reported(agent))
        except Refused:
            return screen, False
        return screen, True
    except (SourceError, OSError, ValueError, KeyError, TypeError) as error:
        raise Refused(f"STEER-IT could not read the pane of {to}: {error}") from None


def _agent(to: str, session: str | None = None, seen: dict[str, str] | None = None) -> dict:
    seen = {} if seen is None else seen
    ids = [session] if session else claude.session_ids(to)
    if len(ids) != 1:
        raise Refused(f"{len(ids)} running Claude sessions have the name {to}; STEER-IT delivers only to one")
    seen["session"] = ids[0]
    agents = herdr.agents()
    found = [agent for agent in agents if _reported(agent) == ids[0]] or _attached(to, ids[0], agents)
    if len(found) != 1:
        raise Refused(f"{len(found)} Herdr panes show the session {to}; STEER-IT delivers only to one")
    seen.update(tool=str(found[0].get("agent") or ""), pane=str(found[0].get("pane_id") or ""))
    if found[0].get("agent") != "claude":
        raise Refused(f"{to} is not a Claude pane; STEER-IT delivers to Claude panes only")
    if found[0].get("agent_status") not in READY:
        raise Refused(f"Herdr reports {to} as {found[0].get('agent_status')}; STEER-IT delivers only to an idle pane")
    return found[0]


def _reported(agent: dict) -> str:
    return (agent.get("agent_session") or {}).get("value") or ""


def _attached(to: str, session: str, agents: list[dict]) -> list[dict]:
    silent = [agent for agent in agents if agent.get("agent") == "claude" and not _reported(agent)]
    found = [agent for agent in silent if any(_attaches(command, session) for command in herdr.commands(str(agent["pane_id"])))]
    return found if found and claude.session_ids(to) == [session] else []


def _attaches(command: list[str], session: str) -> bool:
    return len(command) == 3 and command[0].rsplit("/", 1)[-1] == "claude" and command[1] == "attach" and bool(ATTACH_ID.fullmatch(command[2])) and session.startswith(command[2])


def _checked(to: str, pane: str, named: bool = False) -> list[str]:
    _no_marker(to, herdr.screen(pane, "text"))
    lines = _box(herdr.screen(pane, "ansi"))
    if not _empty(lines, to, named):
        raise Refused(f"the input of {to} holds text or is not on screen; deliver it after the person sends or clears it")
    return lines


def _no_marker(to: str, screen: str) -> None:
    marker = next((each for each in MARKERS if each in screen.lower()), None)
    if marker:
        raise Refused(f'the screen of {to} shows "{marker}"; it may be a dialog that only the person answers')


def _box(screen: str) -> list[str]:
    lines = [line.rstrip("\r") for line in screen.split("\n")]
    rules = [index for index, line in enumerate(lines) if RULE.fullmatch(COLOR.sub("", line).rstrip())]
    return lines[: rules[-1] + 1] if rules else lines


def _empty(lines: list[str], to: str, named: bool = False) -> bool:
    plain = [COLOR.sub("", line) for line in lines]
    inputs = [index for index, line in enumerate(plain) if line.startswith("❯")]
    if not inputs or inputs[-1] != len(lines) - 2 or inputs[-1] == 0:
        return False
    above = re.fullmatch(rf"─+(?: {re.escape(to)} ─+){'' if named else '?'}", plain[inputs[-1] - 1].rstrip())
    rest = lines[inputs[-1]].split("❯", 1)[1]
    return bool(above and EMPTY.fullmatch(rest))
