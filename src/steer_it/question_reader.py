import contextlib
import json
import os
import select
import socket
import time
from collections.abc import Iterable
from pathlib import Path

from steer_it import asked, question_box, question_hook
from steer_it.cockpit_peer import Peer
from steer_it.lifecycle import ancestors
from steer_it.question_box import Question
from steer_it.session import Group, Session

AGAIN_AFTER = 5.0
ANSWER_WITHIN = 3.0
MOST_BOXES = 64
UNKNOWN = "unknown"
FAILED = (OSError, KeyError, ValueError, RecursionError)


class Box:
    def __init__(self, connection: socket.socket) -> None:
        self.connection = connection
        self.peer = Peer(connection)
        self.above = ancestors(self.peer.pid)
        self.heard = b""
        self.session = self.mark = ""
        self.questions: tuple[Question, ...] = ()
        self.stands = True

    def fileno(self) -> int:
        return self.connection.fileno()

    def hear(self) -> None:
        try:
            more = self.connection.recv(question_box.LONGEST)
        except BlockingIOError:
            return
        except OSError:
            more = b""
        if not more or self.session or len(self.heard) + len(more) > question_box.LONGEST + 1:
            self.close()
            return
        self.heard += more
        if not self.heard.endswith(b"\n"):
            return
        try:
            told = json.loads(self.heard)
            self.questions, self.mark = question_box.read(told["questions"]), question_box.mark(told["questions"])
            self.session = question_box.said(told["session"])
        except (ValueError, KeyError, TypeError, RecursionError):
            self.close()

    def close(self) -> None:
        self.stands = False
        with self.peer:
            self.connection.close()

    def belongs(self, session: Session) -> bool:
        return self.stands and bool(self.session) and self.session == session.id and session.tool == "claude" and session.group is Group.WAITING and session.pid in self.above and self.peer.same()


class Boxes:
    def __init__(self) -> None:
        self.held: dict[Path, Box] = {}
        self.not_before: dict[Path, float] = {}

    def look(self) -> None:
        try:
            places = sorted(asked.folder().glob(question_box.FILES))[:MOST_BOXES]
        except FAILED:
            places = []
        now = time.monotonic()
        self.not_before = {place: at for place, at in self.not_before.items() if place in places and at > now}
        for place in places:
            if place not in self.held and place not in self.not_before:
                self._dial(place, now)
        self._hear(0)

    def _dial(self, place: Path, now: float) -> None:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.setblocking(False)
        try:
            connection.connect(str(place))
            box = Box(connection)
        except OSError:
            connection.close()
            self.not_before[place] = now + AGAIN_AFTER
            return
        if box.peer.user == os.getuid():
            self.held[place] = box
        else:
            box.close()
            self.not_before[place] = now + AGAIN_AFTER

    def _hear(self, within: float) -> bool:
        ready = select.select([box for box in self.held.values() if box.stands], [], [], within)[0]
        for box in ready:
            box.hear()
        for place, box in list(self.held.items()):
            if not box.stands:
                del self.held[place]
                self.not_before[place] = time.monotonic() + AGAIN_AFTER
        return bool(ready)

    def moved(self) -> bool:
        return self._hear(0)

    def of(self, session: Session) -> Box | None:
        found = [box for box in self.held.values() if box.belongs(session)]
        return found[0] if len(found) == 1 else None

    def joined(self, sessions: Iterable[Session]) -> dict[str, Box]:
        return {session.id: box for session in sessions if (box := self.of(session)) is not None}

    def answer(self, box: Box, number: int) -> str:
        self.moved()
        if not box.stands or not box.peer.same():
            return question_hook.CLOSED
        try:
            box.connection.settimeout(ANSWER_WITHIN)
            box.connection.sendall(json.dumps({"answer": number, "mark": box.mark}).encode("ascii") + b"\n")
        except (BrokenPipeError, ConnectionResetError):
            box.close()
            return question_hook.CLOSED
        except OSError:
            box.close()
            return UNKNOWN
        try:
            return self._reply(box)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            box.close()
            return UNKNOWN
        finally:
            with contextlib.suppress(OSError):
                box.connection.setblocking(False)

    def _reply(self, box: Box) -> str:
        heard = b""
        until = time.monotonic() + ANSWER_WITHIN
        while not heard.endswith(b"\n"):
            box.connection.settimeout(max(until - time.monotonic(), 0.01))
            more = box.connection.recv(question_hook.LONGEST_ANSWER)
            if not more or len(heard) + len(more) > question_hook.LONGEST_ANSWER:
                raise ValueError
            heard += more
        told = json.loads(heard)
        if told["taken"] is True:
            return ""
        return told["why"] if told["taken"] is False and told["why"] in question_hook.REFUSALS else UNKNOWN

    def close(self) -> None:
        for box in self.held.values():
            box.close()
        self.held.clear()
