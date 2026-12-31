import json
import os
import socket
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from steer_it import question_hook, question_reader
from steer_it.question_reader import Boxes
from steer_it.session import Group, Session
from tests import test_question_hook as hooks

PLUM = Session(Group.WAITING, "claude", "herb-garden", "", "", 1.0, id="plum", pid=os.getppid())


class Reads(hooks.Hook):
    def setUp(self) -> None:
        super().setUp()
        self.boxes = Boxes()
        self.addCleanup(self.boxes.close)

    def found(self, session: Session = PLUM) -> question_reader.Box | None:
        until = time.monotonic() + 5
        while time.monotonic() < until:
            self.boxes.look()
            if any(box.session for box in self.boxes.held.values()):
                break
            time.sleep(0.01)
        return self.boxes.of(session)

    def test_the_answer_of_the_person_reaches_the_one_box_that_was_read(self) -> None:
        with self.waiting() as (_, said):
            box = self.found()
            self.assertEqual([option.label for option in box.questions[0].options], ["Leek", "Pumpkin (Recommended)"])
            self.assertEqual(self.boxes.joined([PLUM, replace(PLUM, id="pear")]), {"plum": box})
            self.assertEqual(self.boxes.answer(box, 2), "")
            self.ended()
            self.assertEqual(self.boxes.answer(box, 1), question_hook.CLOSED)
        self.assertEqual(len(said.getvalue().splitlines()), 1)
        self.assertIn('"answers": {"Which soup do we cook?": "Pumpkin (Recommended)"}', said.getvalue())

    def test_a_box_belongs_only_to_the_waiting_session_that_its_process_stands_below(self) -> None:
        with self.waiting():
            self.assertIsNotNone(self.found())
            for case, session in {
                "another id": replace(PLUM, id="pear"),
                "the same id in another process": replace(PLUM, pid=os.getpid()),
                "no process": replace(PLUM, pid=None),
                "a session that works": replace(PLUM, group=Group.WORKING),
                "another tool": replace(PLUM, tool="codex"),
            }.items():
                with self.subTest(case=case):
                    self.assertIsNone(self.boxes.of(session))

    def test_two_boxes_of_one_session_are_no_box(self) -> None:
        with self.waiting():
            box = self.found()
            self.boxes.held[self.folder / "question-1.sock"] = box
            self.assertIsNone(self.boxes.of(PLUM))
            del self.boxes.held[self.folder / "question-1.sock"]
            self.assertIs(self.boxes.of(PLUM), box)

    def test_a_box_that_closes_is_seen_at_once_and_takes_no_answer(self) -> None:
        with self.waiting() as (_, said):
            box = self.found()
            self.assertFalse(self.boxes.moved())
            self.saved = None
            self.ended()
            self.assertTrue(self.boxes.moved())
            self.assertEqual((self.boxes.of(PLUM), self.boxes.held, self.boxes.answer(box, 1)), (None, {}, question_hook.CLOSED))
        self.assertEqual(said.getvalue(), "")

    def test_the_refusal_of_the_hook_is_told_by_its_name(self) -> None:
        with self.waiting() as (_, said):
            box = self.found()
            self.is_person = False
            self.assertEqual(self.boxes.answer(box, 1), question_hook.PERSONS)
            self.is_person, box.mark = True, "0" * 64
            self.assertEqual(self.boxes.answer(box, 1), question_hook.CHANGED)
            self.assertEqual(said.getvalue(), "")

    def test_the_socket_of_another_user_is_never_read(self) -> None:
        with self.waiting(), mock.patch.object(question_reader.os, "getuid", return_value=os.getuid() + 1):
            self.boxes.look()
            self.assertEqual(self.boxes.held, {})
            self.assertEqual(len(self.boxes.not_before), 1)

    def test_a_folder_that_cannot_be_read_is_no_box(self) -> None:
        with mock.patch.object(question_reader.asked, "folder", side_effect=PermissionError):
            self.boxes.look()
        self.assertEqual(self.boxes.held, {})


class Hostile(hooks.Hook):
    def served(self, says: bytes, replies: bytes | None = None) -> Boxes:
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(self.folder / "question-7.sock"))
        server.listen(4)
        self.got = []

        def runs() -> None:
            line, _ = server.accept()
            with line:
                line.settimeout(5)
                try:
                    line.sendall(says)
                    if replies is not None:
                        self.got.append(line.recv(4096))
                        line.sendall(replies)
                        line.recv(1)
                except OSError:
                    return

        thread = threading.Thread(target=runs, daemon=True)
        thread.start()
        boxes = Boxes()
        self.addCleanup(thread.join, 5)
        self.addCleanup(boxes.close)
        until = time.monotonic() + 5
        while time.monotonic() < until:
            boxes.look()
            if boxes.not_before or any(box.session for box in boxes.held.values()):
                break
            time.sleep(0.01)
        return boxes

    def test_text_of_another_form_is_no_question(self) -> None:
        good = {"session": "plum", "questions": hooks.ONE}
        for says in (b"\n", b"no\n", b"[]\n", b"null\n", json.dumps(good | {"session": 7}).encode() + b"\n", json.dumps(good | {"questions": []}).encode() + b"\n", b'{"questions": [[]], "session": "plum"}\n', b"[" * 60000 + b"\n", b"\xff\n", b"x" * (question_reader.question_box.LONGEST + 9)):
            with self.subTest(says=says[:30]):
                self.assertEqual(self.served(says).held, {})
                (self.folder / "question-7.sock").unlink()

    def test_after_an_unclear_reply_nobody_says_that_the_answer_arrived_or_did_not(self) -> None:
        good = json.dumps({"session": "plum", "questions": hooks.ONE}).encode() + b"\n"
        for replies in (b"no\n", b"[]\n", b"{}\n", b'{"taken": 1, "why": ""}\n', b'{"taken": false, "why": "because"}\n', b'{"taken": false, "why": []}\n', b"x" * 5000, b""):
            with self.subTest(replies=replies[:30]), mock.patch.object(question_reader, "ANSWER_WITHIN", 0.3):
                boxes = self.served(good, replies)
                box = boxes.of(PLUM)
                self.assertEqual(boxes.answer(box, 1), question_reader.UNKNOWN)
                self.assertEqual(json.loads(self.got[0]), {"answer": 1, "mark": box.mark})
                (self.folder / "question-7.sock").unlink()


if __name__ == "__main__":
    unittest.main()
