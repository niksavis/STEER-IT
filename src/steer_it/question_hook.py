import contextlib
import json
import os
import select
import socket
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import asked, caller, question_box
from steer_it.cockpit_peer import Peer, of_a_person

LOOKS_EVERY = 0.5
SENDS_WITHIN = 1.0
MOST_COCKPITS = 8
LONGEST_ANSWER = 4096
CLOSED, CHANGED, PERSONS, UNREAD = "closed", "changed", "persons", "unread"
REFUSALS = (CLOSED, CHANGED, PERSONS, UNREAD)


def wait(event: dict, stands: Callable[[], bool], give: Callable[[str], None]) -> None:
    given, session = event.get("tool_input"), event.get("session_id")
    if not isinstance(given, dict) or not isinstance(session, str):
        return
    raw = given.get("questions")
    box = Waiting(raw, json.dumps({"session": session, "questions": raw}).encode("ascii") + b"\n", stands, lambda answers: give(_answer(given, answers)))
    with _listening() as server:
        box.run(server)


def _answer(given: dict, answers: dict[str, str]) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow", "updatedInput": {**given, "answers": answers}}}})


@contextlib.contextmanager
def _listening() -> Iterator[socket.socket]:
    folder = asked.folder()
    _without_the_dead(folder)
    place = folder / question_box.FILES.replace("*", str(os.getpid()))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        begins = place.with_suffix(".new")
        begins.unlink(missing_ok=True)
        server.bind(str(begins))
        try:
            begins.chmod(0o600)
            server.listen(MOST_COCKPITS)
            server.setblocking(False)
            begins.replace(place)
            yield server
        finally:
            begins.unlink(missing_ok=True)
            place.unlink(missing_ok=True)


def _without_the_dead(folder: Path) -> None:
    for place in folder.glob(question_box.FILES):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.setblocking(False)
            try:
                probe.connect(str(place))
            except ConnectionRefusedError:
                place.unlink(missing_ok=True)
            except OSError:
                continue


class Waiting:
    def __init__(self, raw: object, told: bytes, stands: Callable[[], bool], give: Callable[[dict[str, str]], None]) -> None:
        self.questions = question_box.read(raw)
        if len(told) > question_box.LONGEST:
            raise ValueError
        self.mark, self.told, self.stands, self.give = question_box.mark(raw), told, stands, give
        self.simple = not question_box.in_the_session(self.questions)
        self.heard: dict[socket.socket, bytes] = {}

    def run(self, server: socket.socket) -> None:
        try:
            while self.stands():
                ready, _, _ = select.select([server, *self.heard], [], [], LOOKS_EVERY)
                if server in ready:
                    self._welcome(server)
                for cockpit in [each for each in ready if each is not server]:
                    if self._answered(cockpit):
                        return
        finally:
            for cockpit in self.heard:
                cockpit.close()

    def _welcome(self, server: socket.socket) -> None:
        try:
            cockpit, _ = server.accept()
        except OSError:
            return
        try:
            cockpit.settimeout(SENDS_WITHIN)
            with Peer(cockpit) as peer:
                if len(self.heard) >= MOST_COCKPITS or peer.user != os.getuid() or not caller.is_cockpit(peer.pid):
                    cockpit.close()
                    return
            cockpit.sendall(self.told)
        except OSError:
            cockpit.close()
            return
        self.heard[cockpit] = b""

    def _answered(self, cockpit: socket.socket) -> bool:
        try:
            more = cockpit.recv(LONGEST_ANSWER)
        except OSError:
            more = b""
        self.heard[cockpit] += more
        if not more or len(self.heard[cockpit]) > LONGEST_ANSWER:
            del self.heard[cockpit]
            cockpit.close()
            return False
        line, ended, rest = self.heard[cockpit].partition(b"\n")
        if not ended:
            return False
        self.heard[cockpit] = rest
        chosen, why = self._judged(line, cockpit)
        if chosen is not None:
            question = self.questions[0]
            self.give({question.text: question.options[chosen - 1].label})
        with contextlib.suppress(OSError):
            cockpit.sendall(json.dumps({"taken": not why, "why": why}).encode("ascii") + b"\n")
        return chosen is not None

    def _judged(self, line: bytes, cockpit: socket.socket) -> tuple[int | None, str]:
        try:
            said = json.loads(line)
        except (ValueError, RecursionError):
            return None, UNREAD
        if not isinstance(said, dict) or said.keys() != {"answer", "mark"} or type(said["answer"]) is not int:
            return None, UNREAD
        if said["mark"] != self.mark:
            return None, CHANGED
        if not self.simple or not 1 <= said["answer"] <= len(self.questions[0].options):
            return None, UNREAD
        with Peer(cockpit) as peer:
            if not of_a_person(peer):
                return None, PERSONS
        return (said["answer"], "") if self.stands() else (None, CLOSED)
