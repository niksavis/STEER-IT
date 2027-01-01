import contextlib
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

from steer_it import consent, open_question, own_proof, person_box, transcript
from steer_it.own_proof import Sent
from steer_it.person_answer import OWN_LEFT, OWN_SENDS, Answer, step
from steer_it.person_box import Task
from steer_it.session import SourceError

LOOKS_EVERY = 2.0


class Finder:
    def __init__(self, wake: Callable[[], None]) -> None:
        self.wake = wake
        self._read: dict[tuple[str, str], tuple[Path, int]] = {}
        self._worker: threading.Thread | None = None
        self._next = 0.0

    def looks(self, tasks: list[tuple[Task, Answer]]) -> None:
        wanted = [(task, answer) for task, answer in tasks if not task.closed and step(task)[0] in (OWN_SENDS, OWN_LEFT)]
        if not wanted or time.monotonic() < self._next or (self._worker and self._worker.is_alive()):
            return
        self._next = time.monotonic() + LOOKS_EVERY
        self._worker = threading.Thread(target=self.find, args=(wanted,), daemon=True)
        self._worker.start()

    def find(self, tasks: list[tuple[Task, Answer]]) -> None:
        if not consent.read_answers():
            return
        for task, answer in tasks:
            with contextlib.suppress(OSError, SourceError):
                sent = own_proof.sent_of(task, answer)
                if sent and not sent.said and any(self._came(task, sent, each) for each in person_box.conversations(task.key)):
                    self.wake()

    def _came(self, task: Task, sent: Sent, conversation: str) -> bool:
        one = sent.mark, conversation
        path, until = self._read.get(one) or (transcript.conversation(transcript.claude_folder(), conversation), 0)
        if path is None or (size := path.stat().st_size) == until:
            return False
        most = size - until + transcript.TAIL_BYTES if 0 < until < size else open_question.FARTHEST
        for line in transcript.newest_lines(path, most):
            if found := _sent_in(line, sent):
                own_proof.heard(task.key, *found)
                return True
        self._read[one] = path, size
        return False


def _sent_in(line: bytes, sent: Sent) -> tuple[str, float] | None:
    if sent.mark.encode() not in line and json.dumps(sent.mark)[1:-1].encode() not in line.lower():
        return None
    with contextlib.suppress(ValueError, RecursionError):
        record = json.loads(line)
        said = open_question.text_of_the_person(record) if isinstance(record, dict) and not record.get("isSidechain") else None
        at = transcript.time_of(record) if said and sent.mark in said else None
        if said and at is not None and at >= sent.answer.at:
            return said, at
    return None
