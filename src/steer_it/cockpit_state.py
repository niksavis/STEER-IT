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
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from steer_it import beside, caller, cockpit, cockpit_log, cockpit_reach, cockpit_tab, cockpit_turn, cockpit_words, delivery, engine, needs, privacy, role_holder, tab_screen, up_tab
from steer_it.cockpit_peer import Peer
from steer_it.cockpit_rules import Asked, HandOver, Limits, Refusal
from steer_it.session import Session, SourceError

MESSAGE = {"op": "state"}
LINE = json.dumps(MESSAGE).encode("ascii") + b"\n"
READ = {"op": "read"}
READ_LINE = json.dumps(READ).encode("ascii") + b"\n"
CHOOSE = "choose"
LONGEST = 4096
READ_WITHIN = 1.0
ANSWER_WITHIN = 5.0
FRESH_FOR = 5.0
WAITING = 8


class Latest(NamedTuple):
    at: float
    screen: dict
    sessions: list[dict]
    lines: list[str] | None = None


def run() -> int:
    try:
        if caller.find().codex_or_copilot:
            raise SourceError(cockpit_words.WORDS[cockpit_words.CODEX])
        screen, missing = _asked()
    except (SourceError, *up_tab.FAILED) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    listed, code = needs.as_json()
    print(json.dumps({**listed, "screen": screen, "screen_missing": missing}))
    return code


def _asked() -> tuple[dict | None, str | None]:
    reply = cockpit_reach.ask(MESSAGE, ANSWER_WITHIN)
    if screen := cockpit_reach.screen(reply.get("screen")):
        return {**screen, "actions": cockpit_log.last(), "tabs": cockpit_tab.tabs()}, None
    code = cockpit_reach.code(reply)
    if code in cockpit_words.REFUSED:
        raise SourceError(cockpit_words.WORDS[code])
    return None, cockpit_words.WORDS[code]


def without_secrets(lines: list[str]) -> list[str]:
    return [delivery.COLOR.sub("", each).rstrip() for each in tab_screen.safe("\n".join(lines))]


def picture(view: cockpit.View, page: str, box: str | None, mouse: bool, columns: int, rows: int, part: dict | None = None, for_you: int = 0) -> dict:
    row = view.selected()
    return {
        "page": page,
        "box": box,
        "chosen": chosen(row) if row else None,
        "toggles": {"usage": view.usage, "details": view.details, "changes": view.changes, "ended": view.ended, "helpers": view.helpers, "idle": view.idles, "mouse": mouse},
        "part": part,
        "for_you": for_you,
        "size": {"columns": columns, "rows": rows},
        "at": round(time.time(), 3),
    }


def chosen(row: cockpit.Row) -> dict:
    own = None if row.session.tool in privacy.CODEX_OR_COPILOT_TOOLS or not cockpit_reach.ID.fullmatch(row.session.id) else row.session.id
    return {"tool": row.session.tool, "number": cockpit.number_of(row), "id": own}


def action(line: bytes) -> dict | None:
    try:
        found = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict):
        return None
    if cockpit_turn.known(found):
        return found
    if found.get("op") != CHOOSE or len(found) != 2:
        return None
    name = found.get("name")
    return found if (isinstance(name, str) and name) or found.get("next_waiting") is True or found.get("role") == "orchestrator" else None


def _folder() -> Path:
    place = cockpit_reach.place()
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
        self.wake: Callable[[], object] = lambda: None
        self.shut: Callable[[], str] = lambda: cockpit_words.PERSONS
        self.actions = HandOver(lambda: self.wake())
        self.limits = Limits()
        self.slots = threading.BoundedSemaphore(WAITING)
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

    def publish(self, screen: dict, sessions: list[Session], lines: list[str] | None = None) -> None:
        self.latest = Latest(time.monotonic(), screen, [{"sessionId": one.id, "pid": one.pid} for one in sessions if one.tool == caller.CLAUDE and one.id and one.pid], lines)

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
            accepted = _ticks()
            self.slots.acquire()
            try:
                threading.Thread(target=self._talk, args=(connection, accepted), daemon=True).start()
            except RuntimeError:
                connection.close()
                self.slots.release()

    def _talk(self, connection: socket.socket, accepted: float) -> None:
        try:
            with connection, contextlib.suppress(OSError, ValueError):
                reply = self._answer(connection, accepted)
                connection.settimeout(READ_WITHIN)
                connection.sendall(json.dumps(reply).encode("ascii") + b"\n")
        finally:
            self.slots.release()

    def _answer(self, connection: socket.socket, accepted: float) -> dict:
        try:
            with Peer(connection) as peer:
                return self._reply(connection, peer, accepted)
        except Exception:
            return {"code": cockpit_words.NOT_CHECKED}

    def _reply(self, connection: socket.socket, peer: Peer, accepted: float) -> dict:
        if peer.user != os.getuid():
            return {"code": cockpit_words.OTHER_USER}
        line = _line(connection)
        asked = None if line in (LINE, READ_LINE) else action(line)
        if asked is None and line not in (LINE, READ_LINE):
            return {"code": cockpit_words.NOT_KNOWN}
        if peer.began is None or peer.began > accepted:
            return {"code": cockpit_words.LEFT}
        who, latest = caller.of(peer.pid), self.latest
        may = role_holder.holds if asked is None else role_holder.leads
        allowed = who.person or (who.process is not None and latest is not None and may(who.process, latest.sessions))
        if not peer.same() or _left(connection):
            return {"code": cockpit_words.LEFT}
        if who.codex_or_copilot:
            return {"code": cockpit_words.CODEX}
        if not allowed:
            listed = latest is not None and any(who.process and each["pid"] == who.process[0] for each in latest.sessions)
            only = cockpit_words.ONLY if asked is None else cockpit_words.ONLY_LEAD
            return {"code": only if listed or who.process is None else cockpit_words.NOT_LISTED}
        if asked is not None:
            return self._act(Asked(asked, cockpit_log.PERSON if who.person else cockpit_log.LEAD, lambda: _still_waits(peer, connection)), who.process)
        if latest is None or time.monotonic() - latest.at > FRESH_FOR:
            return {"code": cockpit_words.STILL}
        if line == LINE:
            return {"screen": latest.screen}
        if code := self.shut():
            return {"code": code}
        return {"screen": latest.screen, "lines": None if latest.lines is None else without_secrets(latest.lines)}

    def _act(self, asked: Asked, process: tuple[int, int] | None) -> dict:
        answer = self.limits.refuses(process, time.monotonic()) or self.actions.ask(asked)
        return {"code": answer.code, "wait": answer.wait} if isinstance(answer, Refusal) else answer


def _ticks() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK")


def _still_waits(peer: Peer, connection: socket.socket) -> bool:
    try:
        return peer.same() and not _left(connection)
    except (OSError, TypeError, ValueError):
        return False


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
    return found if len(found) <= LONGEST else b""
