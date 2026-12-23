import re

from steer_it import claude, herdr
from steer_it.session import SourceError

MARKERS = (
    "esc to cancel",
    "enter to confirm",
    "enter to select",
    "enter to submit",
    "do you want to",
    "would you like to",
    "[y/n]",
    "allow command?",
    "action required",
    "folder access",
    "trust",
    "requests your input",
)
READY = ("idle", "done")
RULE = re.compile(r"─+")
COLOR = re.compile(r"\x1b\[[0-9;]*m")
ATTACH_ID = re.compile(r"[0-9a-f]{8}[0-9a-f-]*")
EMPTY = re.compile(r"\s*(?:\x1b\[0m)*(?:\x1b\[2m[^\x1b]*(?:\x1b\[0m)+)?\s*")


class Refused(Exception):
    pass


class Unclear(Exception):
    pass


def deliver(to: str, text: str, session: str | None = None) -> str:
    try:
        agent = _agent(to, session)
        pane = str(agent["pane_id"])
        before = _checked(to, pane, not _reported(agent))
        again = herdr.screen(pane, "ansi")
        _no_marker(to, COLOR.sub("", again))
        if _box(again) != before:
            raise Refused(f"the screen of {to} changed between two reads; deliver it when the pane is still")
    except (SourceError, OSError, ValueError, KeyError, TypeError) as error:
        raise Refused(f"STEER-IT could not read the pane of {to}: {error}") from None
    try:
        herdr.prompt(pane, text)
    except SourceError as error:
        if "agent_blocked" in str(error):
            raise Refused(f"Herdr reports that {to} waits on a dialog") from None
        raise Unclear(
            f"herdr agent prompt to {to} ended without a clear result ({error}). The order may be typed in pane {pane}. Look at that pane before you send it again."
        ) from None
    return pane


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


def _agent(to: str, session: str | None = None) -> dict:
    ids = [session] if session else claude.session_ids(to)
    if len(ids) != 1:
        raise Refused(f"{len(ids)} running Claude sessions have the name {to}; STEER-IT delivers only to one")
    agents = herdr.agents()
    found = [agent for agent in agents if _reported(agent) == ids[0]] or _attached(to, ids[0], agents)
    if len(found) != 1:
        raise Refused(f"{len(found)} Herdr panes show the session {to}; STEER-IT delivers only to one")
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
