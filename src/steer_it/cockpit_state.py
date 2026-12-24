import contextlib
import fcntl
import json
import os
import select
import socket
import stat
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

from steer_it import beside, caller, cockpit, engine, needs, privacy, role_holder, seat, verifier
from steer_it.session import Session, SourceError

MESSAGE = {"op": "state"}
LINE = json.dumps(MESSAGE).encode("ascii") + b"\n"
LONGEST = 4096
READ_WITHIN = 1.0
ANSWER_WITHIN = 5.0
FRESH_FOR = 5.0
WAITING = 8
NOT_IN_CODEX_OR_COPILOT = "The cockpit is private: steer cockpit state does not run in a Codex or Copilot session. To see the sessions, run: steer needs --json"
OTHER_USER = "the cockpit answers only its own user"
NOT_KNOWN = "the cockpit does not know this message"
LEFT = "the program that asked is gone"
ONLY = "only a person in a terminal and the Orchestrator or the Overseer that STEER-IT started see the cockpit, and STEER-IT does not know this caller as one of them"
STILL = "the cockpit drew nothing in the last 5 seconds: a session has the whole window, or the cockpit is busy"
NO_COCKPIT = "no open cockpit listens. Open one with steer. A cockpit that opened while another one ran does not listen"
NO_ANSWER = "the cockpit gave no answer"
NOT_LISTED = "the cockpit does not list your session yet, so it cannot check it. Ask again in some seconds"
NOT_CHECKED = "the cockpit could not check who asks. A state file of STEER-IT can be damaged"


class Latest(NamedTuple):
    at: float
    screen: dict
    sessions: list[dict]


def run() -> int:
    try:
        if caller.find().codex_or_copilot:
            raise SourceError(NOT_IN_CODEX_OR_COPILOT)
        screen, missing = _asked()
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    listed, code = needs.as_json()
    print(json.dumps({**listed, "screen": screen, "screen_missing": missing}))
    return code


def _asked() -> tuple[dict | None, str | None]:
    try:
        replies = verifier.exchange(_place() / "socket", MESSAGE, ANSWER_WITHIN, os.getuid())
    except (FileNotFoundError, ConnectionRefusedError):
        return None, NO_COCKPIT
    except (OSError, ValueError, engine.EngineError):
        return None, NO_ANSWER
    reply = replies[0] if replies and isinstance(replies[0], dict) else {}
    if refused := reply.get("refused"):
        raise SourceError(str(refused))
    screen = reply.get("screen")
    return (screen, None) if isinstance(screen, dict) else (None, str(reply.get("missing") or NO_ANSWER))


def picture(view: cockpit.View, page: str, box: str | None, mouse: bool, columns: int, rows: int) -> dict:
    row = view.selected()
    return {
        "page": page,
        "box": box,
        "chosen": {"tool": row.session.tool, "number": cockpit.number_of(row), "id": None if row.session.tool in privacy.CODEX_OR_COPILOT_TOOLS else row.session.id or None} if row else None,
        "toggles": {"usage": view.usage, "details": view.details, "changes": view.changes, "ended": view.ended, "helpers": view.helpers, "idle": view.idles, "mouse": mouse},
        "size": {"columns": columns, "rows": rows},
        "at": round(time.time(), 3),
    }


def _place() -> Path:
    return engine.folder().parent / "cockpit"


def _folder() -> Path:
    place = _place()
    for above in (*beside.steps(place.parent), place):
        above.mkdir(mode=0o700, exist_ok=True)
    about = place.lstat()
    if not stat.S_ISDIR(about.st_mode) or about.st_uid != os.getuid() or about.st_mode & 0o077:
        raise PermissionError("the folder of the cockpit must be a folder of this user with mode 0700")
    return place


class Listener:
    def __init__(self) -> None:
        self.latest: Latest | None = None
        self.server: socket.socket | None = None
        self.place: Path | None = None
        self.lock: int | None = None
        self.closed = False
        try:
            self._listen()
        except (OSError, ValueError, engine.EngineError):
            self.close()

    def _listen(self) -> None:
        folder = _folder()
        self.lock = os.open(folder / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        place = folder / "socket"
        place.unlink(missing_ok=True)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(place))
        self.place = place
        place.chmod(0o600)
        self.server.listen(WAITING)
        threading.Thread(target=self._serve, args=(self.server,), daemon=True).start()

    def publish(self, screen: dict, sessions: list[Session]) -> None:
        self.latest = Latest(time.monotonic(), screen, [{"sessionId": one.id, "pid": one.pid} for one in sessions if one.tool == caller.CLAUDE and one.id and one.pid])

    def close(self) -> None:
        self.closed = True
        if self.server is not None:
            with contextlib.suppress(OSError):
                self.server.shutdown(socket.SHUT_RDWR)
            self.server.close()
        if self.place is not None:
            with contextlib.suppress(OSError):
                self.place.unlink()
        if self.lock is not None:
            os.close(self.lock)
        self.server = self.place = self.lock = None

    def _serve(self, server: socket.socket) -> None:
        while not self.closed:
            try:
                connection, _ = server.accept()
            except OSError:
                time.sleep(0.1)
                continue
            with connection, contextlib.suppress(OSError, ValueError):
                reply = self._answer(connection, _ticks())
                connection.settimeout(READ_WITHIN)
                connection.sendall(json.dumps(reply).encode("ascii") + b"\n")

    def _answer(self, connection: socket.socket, accepted: float) -> dict:
        try:
            return self._reply(connection, accepted)
        except Exception:
            return {"screen": None, "missing": NOT_CHECKED}

    def _reply(self, connection: socket.socket, accepted: float) -> dict:
        pid, user = _peer(connection)
        if user != os.getuid():
            return {"refused": OTHER_USER}
        if _line(connection) != LINE:
            return {"refused": NOT_KNOWN}
        began = seat.started(pid)
        if began is None or began > accepted:
            return {"refused": LEFT}
        who, latest = caller.of(pid), self.latest
        sees = who.person or (who.process is not None and latest is not None and role_holder.holds(who.process, latest.sessions))
        if seat.started(pid) != began or _left(connection):
            return {"refused": LEFT}
        if who.codex_or_copilot:
            return {"refused": NOT_IN_CODEX_OR_COPILOT}
        if not sees:
            listed = latest is not None and any(who.process and each["pid"] == who.process[0] for each in latest.sessions)
            return {"screen": None, "missing": ONLY if listed or who.process is None else NOT_LISTED}
        if latest is None or time.monotonic() - latest.at > FRESH_FOR:
            return {"screen": None, "missing": STILL}
        return {"screen": latest.screen, "missing": None}


def _ticks() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK")


def _peer(connection: socket.socket) -> tuple[int, int]:
    pid, user, _ = verifier.PEER.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, verifier.PEER.size))
    return pid, user


def _left(connection: socket.socket) -> bool:
    poll = select.poll()
    poll.register(connection, 0)
    return bool(poll.poll(0))


def _line(connection: socket.socket) -> bytes:
    found, until = b"", time.monotonic() + READ_WITHIN
    while not found.endswith(b"\n") and len(found) <= LONGEST:
        if (left := until - time.monotonic()) <= 0:
            return b""
        connection.settimeout(left)
        try:
            part = connection.recv(LONGEST + 1 - len(found))
        except TimeoutError:
            return b""
        if not part:
            return b""
        found += part
    return found
