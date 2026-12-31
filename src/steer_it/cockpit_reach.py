import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

from steer_it import caller, cockpit_rules, cockpit_words, engine
from steer_it.cockpit_peer import Peer

LONGEST = 65536
LONGEST_ANSWER = 1 << 20
MOST = 10_000
TOOLS = ("claude", "codex", "copilot")
PAGES = ("cards", "board", "list", "tasks", "goals", "screen", "docked", "beside")
BOXES = ("panel", "goal", "goal-question", "stop", "keys", "note", "question", "number")
TOGGLES = ("usage", "details", "changes", "ended", "helpers", "idle", "mouse")
ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")


def place() -> Path:
    return engine.folder().parent / "cockpit"


def ask(message: dict, within: float, lost: str = cockpit_words.NO_ANSWER) -> dict:
    return ask_one(message, within, lost)[0]


def ask_one(message: dict, within: float, lost: str = cockpit_words.NO_ANSWER) -> tuple[dict, int | None]:
    sent = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            until = time.monotonic() + within
            connection.settimeout(within)
            connection.connect(str(place() / "socket"))
            with Peer(connection) as peer:
                if not _of_a_person(peer) and not _in_own_tabs(peer):
                    return {"code": cockpit_words.RECEIVER}, None
                sent = True
                connection.sendall(json.dumps(message).encode("ascii") + b"\n")
                found = json.loads(_line(connection, until))
                return (found, peer.pid) if isinstance(found, dict) and peer.same() else ({"code": lost}, None)
    except (FileNotFoundError, ConnectionRefusedError):
        return {"code": lost if sent else cockpit_words.NO_COCKPIT}, None
    except (OSError, ValueError, RecursionError, engine.EngineError):
        return {"code": lost if sent else cockpit_words.NO_ANSWER}, None


def _of_a_person(peer: Peer) -> bool:
    return peer.user == os.getuid() and caller.is_cockpit(peer.pid) and caller.of(peer.pid).person and peer.same()


def _in_own_tabs(peer: Peer) -> bool:
    try:
        found = engine.TmuxEngine(engine.folder()).cockpit()
    except (engine.EngineError, subprocess.SubprocessError):
        return False
    return peer.user == os.getuid() and found is not None and found.pid == peer.pid and caller.is_cockpit(peer.pid) and peer.same()


def _line(connection: socket.socket, until: float) -> bytes:
    found = b""
    while not found.endswith(b"\n"):
        if (left := until - time.monotonic()) <= 0 or len(found) > LONGEST_ANSWER:
            raise TimeoutError("no whole answer")
        connection.settimeout(left)
        if not (part := connection.recv(LONGEST)):
            raise ValueError("no whole answer")
        found += part
    return found


def code(reply: dict, lost: str = cockpit_words.NO_ANSWER) -> str:
    found = reply.get("code")
    return found if isinstance(found, str) and found in cockpit_words.WORDS else lost


def wait(reply: dict) -> int | None:
    found = reply.get("wait")
    return found if _number(found) and found <= cockpit_rules.TAB_RESTS_FOR else None


def screen(found: object) -> dict | None:
    if not isinstance(found, dict) or found.keys() != {"page", "box", "chosen", "toggles", "part", "for_you", "size", "at"}:
        return None
    toggles, size, at = found["toggles"], found["size"], found["at"]
    known = (
        found["page"] in PAGES
        and (found["box"] is None or found["box"] in BOXES)
        and (found["chosen"] is None or chosen(found["chosen"]) is not None)
        and isinstance(toggles, dict) and toggles.keys() == set(TOGGLES) and all(isinstance(on, bool) for on in toggles.values())
        and (found["part"] is None or _part(found["part"]))
        and _number(found["for_you"])
        and isinstance(size, dict) and size.keys() == {"columns", "rows"} and all(_number(each) for each in size.values())
        and isinstance(at, float)
    )
    return found if known else None


def lines(found: object) -> list[str] | None:
    return found if isinstance(found, list) and len(found) <= MOST and all(isinstance(line, str) and line.isprintable() for line in found) else None


def chosen(found: object) -> dict | None:
    if not isinstance(found, dict) or found.keys() != {"tool", "number", "id"}:
        return None
    own = found["id"]
    return found if found["tool"] in TOOLS and _number(found["number"]) and (own is None or (isinstance(own, str) and ID.fullmatch(own))) else None


def _part(found: object) -> bool:
    return isinstance(found, dict) and found.keys() == {"first", "last", "of"} and all(_number(each) for each in found.values()) and 1 <= found["first"] <= found["last"] + 1 <= found["of"] + 1


def _number(found: object) -> bool:
    return type(found) is int and 0 <= found <= MOST
