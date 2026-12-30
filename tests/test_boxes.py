import contextlib
import errno
import io
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from steer_it import aside, boxes, caller, claude, entries, mail, mail_command
from steer_it.session import SourceError

SOURCE = Path(__file__).resolve().parents[1] / "src"
KILLED = """
import os, sys
from steer_it import boxes, entries, mail
step, action = sys.argv[1:]
real = {"entry": (entries, "_write"), "ends": (boxes, "_move"), "handed": (os, "rename"), "moved": (mail, "_new")}[step]
def dies(*given):
    if step == "entry":
        kept(*given)
    os.kill(os.getpid(), 9)
kept = getattr(*real)
setattr(*real, dies)
if action == "add":
    entries.add("W1", tool="claude", folder="/work", conversation="two")
else:
    entries.close("W1", entries.read("W1")["number"], free=True)
"""


class OwnBoxes(unittest.TestCase):
    def setUp(self) -> None:
        place = tempfile.TemporaryDirectory(prefix="steer-it-boxes-")
        self.addCleanup(place.cleanup)
        there = mock.patch.dict(os.environ, {"XDG_STATE_HOME": place.name})
        there.start()
        self.addCleanup(there.stop)
        self.tickets = {name: self.start(name, name) for name in ("O1", "W1", "W2")}

    def start(self, name: str, conversation: str) -> entries.Ticket:
        ticket = entries.add(name, tool="claude", folder="/work", role="worker", conversation=conversation)
        entries.give_up(ticket)
        return ticket

    def end(self, name: str) -> None:
        entries.close(name, entries.read(name)["number"])

    def run_as(self, name: str, work: str, *given: object) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(mail_command, "me", return_value=(name, entries.read(name)["number"])), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = getattr(mail_command, work)(*given)
        return code, out.getvalue(), err.getvalue()

    def note(self, sender: str, receiver: str, text: str, question: bool = True) -> None:
        self.assertEqual(self.run_as(sender, "send", receiver, text, question, None)[::2], (0, ""))

    def read(self, name: str) -> str:
        code, out, err = self.run_as(name, "read")
        self.assertEqual((code, err), (0, ""))
        return out

    def put_aside(self, name: str, shown: list[dict] | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(caller, "find", return_value=caller.Caller(person=True)),
            mock.patch.object(aside.sys, "stdin", mock.Mock(isatty=lambda: True)),
            mock.patch.object(claude, "_entries", return_value=shown or []),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            return aside.run(name), out.getvalue(), err.getvalue()

    def refusal(self, name: str) -> str:
        before = entries.place(name).read_bytes()
        with self.assertRaises(SourceError) as raised:
            self.start(name, "another")
        self.assertEqual(entries.place(name).read_bytes(), before)
        return str(raised.exception)

    def killed(self, step: str, action: str) -> None:
        done = subprocess.run([sys.executable, "-c", KILLED, step, action], env={**os.environ, "PYTHONPATH": str(SOURCE)}, capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (-9, ""))

    def kept_boxes(self) -> list[Path]:
        return sorted((mail._boxes().parent / "aside").glob("*"))


class Given(OwnBoxes):
    def test_a_session_of_the_list_has_a_box_and_uses_it(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.assertIn("> which tree?", self.read("W1"))
        self.assertIn("1-O1  question to W1: read", self.run_as("O1", "sent")[1])

    def test_a_closed_entry_has_no_open_box(self) -> None:
        self.end("W1")
        self.assertEqual(mail._box("W1")["closed"], boxes.SESSION_ENDED)
        self.assertEqual(self.run_as("W1", "send", "O1", "hello", False, None), (1, "", "steer: W1 has no open box\n"))

    def test_the_same_conversation_gets_its_open_messages_again(self) -> None:
        for name in ("W1", "O1"):
            sender = "W2"
            self.note(sender, name, f"which tree, {name}?")
            self.end(name)
            self.start(name, name)
            with self.subTest(name):
                self.assertIn(f"> which tree, {name}?", self.read(name))
        self.assertEqual(self.kept_boxes(), [])

    def test_a_restart_keeps_the_open_messages(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.read("W1")
        entries.give_up(entries.again("W1"))
        found = self.read("W1")
        self.assertIn("The session was started again.", found)
        self.assertIn("> which tree?", found)

    def test_a_name_with_open_messages_is_refused_with_the_number_and_three_ways(self) -> None:
        for name in ("W1", "O1"):
            for text in ("one?", "two?"):
                self.note("W2", name, text)
            self.end(name)
            found = self.refusal(name)
            with self.subTest(name):
                self.assertIn("holds 2 open messages", found)
                for way in ("Bring that session back", "choose another name", f"steer set-aside {name}"):
                    self.assertIn(way, found)
                code, out, err = self.put_aside(name, [{"pid": 1, "name": name, "sessionId": "another"}])
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Open messages from other sessions that ended with it: 2.", out)
                self.start(name, "another")
                self.assertEqual(self.read(name), "No open message.\n")

    def test_a_question_that_the_old_session_asked_holds_its_name_too(self) -> None:
        self.note("W1", "O1", "may I?")
        self.read("O1")
        self.end("W1")
        self.assertIn("holds 1 open message.", self.refusal("W1"))
        self.assertIn("were withdrawn: 1.", self.put_aside("W1")[1])
        self.assertIn("The question from W1 to O1: withdrawn. Stop the work on it.", self.read("O1"))

    def test_a_name_without_open_messages_is_given_again_and_nothing_old_is_read(self) -> None:
        self.note("O1", "W1", "an old note", False)
        self.read("W1")
        self.end("W1")
        self.start("W1", "another")
        self.assertEqual(self.read("W1"), "No open message.\n")
        ((_, *_, old),) = [self.kept_boxes()] if len(self.kept_boxes()) > 1 else [(None, *self.kept_boxes())]
        self.assertTrue((old / "ended" / "00000001-O1").exists())

    def test_the_sender_sees_the_end_of_each_message(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.read("W1")
        self.note("W2", "W1", "a note", False)
        self.end("W1")
        self.put_aside("W1")
        found = self.read("O1")
        self.assertIn("The question from O1 to W1: W1 was replaced, no answer. W1 had this already. Look at the work before you give it to another session.", found)
        self.assertIn("1-O1  question to W1: W1 was replaced, no answer", self.run_as("O1", "sent")[1])
        self.assertIn("The note from W2 to W1: W1 was replaced, no answer.", self.read("W2"))
        self.assertIn("> a note", self.read("W2") + self.kept_boxes()[0].joinpath("in", "00000001-W2").read_text().replace('"text": "', "> "))

    def test_a_replaced_name_takes_no_message(self) -> None:
        self.end("W1")
        self.put_aside("W1")
        code, out, err = self.run_as("O1", "send", "W1", "hello", False, None)
        self.assertEqual((code, out, self.run_as("O1", "sent")[1]), (1, "", "This session sent no message.\n"))
        self.assertIn("W1 has no box, because no session with this name is on the list", err)
        mail.send("O1", "W1", mail.NOTE, "hello")
        self.assertIn("No session has the name W1.", self.run_as("O1", "sent")[1])

    def test_the_running_session_of_the_same_conversation_keeps_its_box(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.end("W1")
        code, out, err = self.put_aside("W1", [{"pid": 1, "name": "other", "sessionId": "W1"}, {"pid": 2, "name": "W1", "sessionId": "another"}])
        self.assertEqual((code, out, self.kept_boxes()), (1, "", []))
        self.assertIn("a running session with the conversation of W1", err)

    def test_a_takeover_that_failed_loses_no_message(self) -> None:
        self.note("O1", "W1", "before")
        self.end("W1")
        self.start("W1", "W1")
        self.note("W2", "W1", "in between")
        self.end("W1")
        self.assertIn("holds 2 open messages", self.refusal("W1"))
        for sender, text in (("O1", "before"), ("W2", "in between")):
            self.assertIn(f"The question from {sender} to W1: W1 ended at", self.read(sender))
        self.put_aside("W1")
        for sender in ("O1", "W2"):
            self.assertIn("W1 was replaced, no answer", self.read(sender))

    def test_sent_names_a_receiver_that_ended_and_was_not_opened_again(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.assertIn("1-O1  question to W1: stored (W1 ended and was not opened again)", self.run_as("O1", "sent")[1])
        self.read("W1")
        with mock.patch.object(mail, "ANSWER_SECONDS", -1):
            self.assertIn("1-O1  question to W1: read (W1 ended and was not opened again)", self.run_as("O1", "sent")[1])


class SameName(OwnBoxes):
    def replaced(self) -> None:
        self.end("W1")
        self.assertEqual(self.put_aside("W1")[::2], (0, ""))
        self.start("W1", "another")

    def test_the_first_message_of_the_new_session_arrives(self) -> None:
        self.note("W1", "O1", "from the old one")
        self.read("O1")
        self.replaced()
        self.note("W1", "O1", "from the new one")
        self.assertIn("> from the new one", self.read("O1"))
        self.replaced()
        self.note("W1", "O1", "from the third one")
        self.assertIn("STEER-IT message 3-W1.", self.read("O1"))

    def test_a_late_answer_to_the_old_session_does_not_reach_the_new_one(self) -> None:
        self.note("W1", "O1", "may I?")
        self.read("O1")
        carried = mail._carried

        def answers_late(*given: object) -> dict:
            found = carried(*given)
            if not late:
                late.append(mail.send("O1", "W1", mail.ANSWER, "yes", of="00000001-W1", result="answered"))
            return found

        for early in (False, True):
            late: list = []
            with self.subTest(early), mock.patch.object(mail, "_carried", answers_late if early else carried):
                self.end("W1")
                self.put_aside("W1")
            self.start("W1", f"another {early}")
            if not early:
                with contextlib.suppress(SourceError):
                    mail.send("O1", "W1", mail.ANSWER, "yes", of="00000001-W1", result="answered")
            self.assertEqual(self.read("W1"), "No open message.\n")

    def test_an_answer_arrives_while_the_question_is_not_filed_yet(self) -> None:
        self.note("W2", "O1", "may I?")
        self.read("O1")
        box = mail._boxes() / "W2"
        (box / "sent" / "00000001-W2").rename(box / "out" / "00000001-W2")
        self.assertEqual(self.run_as("O1", "answer", "1-W2", "yes")[::2], (0, ""))
        self.assertIn("> yes", self.read("W2"))

    def test_a_late_receipt_for_the_old_session_stops_nobody(self) -> None:
        self.note("W1", "O1", "a note", False)
        self.replaced()
        self.assertIn("> a note", self.read("O1"))
        self.assertEqual(self.read("W1"), "No open message.\n")
        self.assertEqual(self.run_as("W1", "sent"), (0, "This session sent no message.\n", ""))


class OneHolder(OwnBoxes):
    WHOLE = 0o700

    def closed_part(self, name: str, part: str, mode: int = 0o500) -> Path:
        place = mail._boxes() / name / part
        place.chmod(mode)
        self.addCleanup(self.opened, name, part)
        return place

    def opened(self, name: str, part: str) -> None:
        for place in (mail._boxes() / name / part, *(box / part for box in self.kept_boxes())):
            with contextlib.suppress(FileNotFoundError):
                place.chmod(self.WHOLE)

    def replaced(self, name: str, conversation: str) -> None:
        self.assertEqual(self.put_aside(name)[::2], (0, ""))
        self.start(name, conversation)

    def test_what_an_old_session_wrote_is_not_shown_to_the_new_one(self) -> None:
        for number, how in enumerate(("ends", "goes aside")):
            self.note("W2", "W1", f"is it done, {how}?")
            self.read("W1")
            self.note("O1", "W1", "OLD NOTE", False)
            self.note("W2", "O1", f"may I, {how}?")
            self.read("O1")
            self.assertEqual(self.run_as("O1", "answer", f"{2 * number + 2}-W2", "OLD ANSWER")[::2], (0, ""))
            self.end("O1")
            self.start("O1", f"another {how}")
            self.end("W1")
            self.end("W2")
            with self.subTest(how, ended=True):
                self.assertEqual(self.read("O1"), "No open message.\n")
            if how == "goes aside":
                self.replaced("W1", "another")
                self.replaced("W2", "another")
            else:
                self.start("W1", "W1")
                self.start("W2", "W2")
            with self.subTest(how):
                self.assertEqual(self.read("O1"), "No open message.\n")

    def test_a_message_that_waited_for_the_old_session_ends_with_it(self) -> None:
        for number, (box, part) in enumerate((("O1", "sent"), ("W1", "in"), ("W1", "box.json"))):
            place = mail._boxes() / box / part
            if part == "box.json":
                place.write_text("{")
            else:
                self.closed_part(box, part)
            self.assertEqual(self.run_as("O1", "send", "W1", f"FOR THE OLD ONE {part}", True, None)[0], 0)
            self.end("W1")
            with self.subTest(part):
                self.assertIn("holds 1 open message.", self.refusal("W1"))
                code, out, err = self.put_aside("W1")
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Open messages from other sessions that ended with it: 1.", out)
                self.start("W1", f"another {number}")
                self.opened(box, part)
                self.assertEqual(self.read("W1"), "No open message.\n")
                self.assertIn(f"{number + 1}-O1  question to W1: W1 was replaced, no answer", self.run_as("O1", "sent")[1])
                self.assertIn("W1 was replaced, no answer", self.read("O1"))
        self.note("O1", "W1", "for the new one")
        self.assertIn("> for the new one", self.read("W1"))

    def test_a_box_that_nobody_can_list_gives_its_waiting_message_to_no_new_session(self) -> None:
        self.closed_part("O1", "sent")
        self.assertEqual(self.run_as("O1", "send", "W1", "FOR THE OLD ONE", True, None)[0], 0)
        self.closed_part("O1", "out", 0)
        self.end("W1")
        self.start("W1", "another")
        for part in ("out", "sent"):
            self.opened("O1", part)
        self.assertEqual(self.read("W1"), "No open message.\n")
        self.assertIn("W1 was replaced, no answer", self.read("O1"))
        self.note("O1", "W1", "for the new one")
        self.assertIn("> for the new one", self.read("W1"))

    def test_the_first_message_to_the_new_session_arrives_after_the_box_of_its_sender_is_repaired(self) -> None:
        for number, (part, reads_first) in enumerate((("sent", True), ("sent", False), ("out", True), ("out", False))):
            self.closed_part("O1", part, 0)
            self.end("W1")
            self.start("W1", f"another {number}")
            self.opened("O1", part)
            if reads_first:
                self.read("W1")
                self.read("O1")
            with self.subTest(part, reads_first=reads_first):
                self.note("O1", "W1", f"for the new one {number}")
                self.assertIn(f"> for the new one {number}", self.read("W1"))
                self.assertEqual(self.run_as("W1", "answer", f"{number + 1}-O1", "yes")[::2], (0, ""))

    def test_a_box_whose_own_folder_is_closed_can_go_aside(self) -> None:
        for what in ("a note", "a notice", "a note to itself"):
            if what == "a notice":
                self.note("O1", "W1", "may I?")
                self.read("W1")
                self.assertEqual(self.run_as("O1", "withdraw", mail.code(max(mail._names(mail._boxes() / "O1" / "sent"))))[0], 0)
            else:
                self.note("O1" if what == "a note" else "W1", "W1", what, False)
            self.closed_part("W1", "in")
            self.read_past_damage("W1")
            if what == "a note to itself":
                self.run_as("W1", "send", "W1", "one more", False, None)
            self.end("W1")
            with self.subTest(what):
                self.assertIn("steer set-aside W1", self.refusal("W1"))
                self.replaced("W1", f"after {what}")
                self.assertEqual(self.read("W1"), "No open message.\n")
                self.read("O1")

    def test_an_answer_in_a_box_that_lost_its_first_file_still_arrives(self) -> None:
        for number, damage in enumerate(("{", "a folder", "an entry")):
            self.note("O1", "W1", "which tree?")
            self.read("W1")
            first = mail._boxes() / "W1" / "box.json"
            first.write_text("{")
            self.assertIn("Stored: ", self.run_as("W1", "answer", f"{number + 1}-O1", f"the old one, {number}")[1])
            if damage == "a folder":
                first.unlink()
                first.mkdir()
            self.end("W1")
            with self.subTest(damage):
                self.assertIn("steer set-aside W1", self.refusal("W1"))
                if damage == "an entry":
                    entries.place("W1").write_text("{")
                self.replaced("W1", f"after {damage}")
                self.assertIn(f"> the old one, {number}", self.read("O1"))
                self.assertEqual(self.read("W1"), "No open message.\n")

    def test_a_part_that_is_no_folder_is_kept_beside_a_new_one(self) -> None:
        away = Path(os.environ["XDG_STATE_HOME"]) / "away"
        away.mkdir(mode=0o755)
        for number, damage in enumerate(("a file", "a link")):
            self.note("O1", "W1", "which tree?")
            self.end("W1")
            place = mail._boxes() / "W1" / "in"
            place.rename(place.with_name("in-before"))
            if damage == "a file":
                place.write_text("")
            else:
                place.symlink_to(away)
            with self.subTest(damage):
                self.replaced("W1", f"another {number}")
                self.assertEqual(self.read("W1"), "No open message.\n")
                self.assertEqual(len(list(self.kept_boxes()[-1].glob("in.*"))), 1)
        self.assertEqual((away.stat().st_mode & 0o777, list(away.iterdir())), (0o755, []))

    def test_a_link_in_place_of_a_box_changes_nothing_behind_it(self) -> None:
        away = Path(os.environ["XDG_STATE_HOME"]) / "away"
        self.end("W1")
        (mail._boxes() / "W1").rename(away)
        away.chmod(0o755)
        (mail._boxes() / "W1").symlink_to(away)
        before = sorted(away.rglob("*"))
        code, _, err = self.put_aside("W1")
        self.assertEqual((code, self.kept_boxes()), (1, []))
        self.assertIn("cannot be read or moved (Not a directory)", err)
        self.assertEqual((away.stat().st_mode & 0o777, sorted(away.rglob("*"))), (0o755, before))

    def test_who_must_still_be_told_is_kept_when_the_next_box_is_damaged_too(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.read("W1")
        self.end("W1")
        self.closed_part("O1", "receipt")
        self.replaced("W1", "another")
        (mail._boxes() / "W1" / "box.json").write_text("{")
        self.end("W1")
        self.start("W1", "a third one")
        self.opened("O1", "receipt")
        self.assertIn("W1 was replaced, no answer", self.read("O1"))

    def test_two_closed_boxes_that_wait_for_each_other_can_both_go_aside(self) -> None:
        for sender, receiver in (("O1", "W1"), ("W1", "O1")):
            self.closed_part(receiver, "in")
            self.run_as(sender, "send", receiver, f"a note from {sender}", False, None)
        self.end("W1")
        self.end("O1")
        code, _, err = self.put_aside("W1")
        self.assertEqual((code, self.kept_boxes()), (1, []))
        self.assertIn("1 message of W1 could not be carried to O1 yet", err)
        self.assertIn("When the box of another session is damaged, end that session and set it aside first", err)
        self.replaced("O1", "another")
        self.replaced("W1", "another")
        self.assertEqual((self.read("W1"), self.read("O1")), ("No open message.\n", "No open message.\n"))

    def test_a_damaged_box_of_a_sender_keeps_no_other_name(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.read("W1")
        self.end("W1")
        self.closed_part("O1", "receipt")
        self.replaced("W1", "another")
        self.assertEqual(self.read_past_damage("W1"), "No open message.\n")
        self.end("W1")
        self.start("W1", "a third one")
        self.opened("O1", "receipt")
        self.assertIn("The question from O1 to W1: W1 was replaced, no answer. W1 had this already.", self.read("O1"))

    def test_a_damaged_box_can_go_aside_itself(self) -> None:
        self.note("O1", "W1", "which tree?")
        self.end("W1")
        receipts = mail._boxes() / "O1" / "receipt"
        receipts.rename(receipts.with_name("receipt-before"))
        receipts.write_text("")
        self.replaced("W1", "another")
        self.end("O1")
        self.replaced("O1", "another")
        self.assertEqual((self.read("O1"), self.read("W1")), ("No open message.\n", "No open message.\n"))

    def read_past_damage(self, name: str) -> str:
        code, out, _ = self.run_as(name, "read")
        self.assertEqual(code, 0)
        return out

    def test_a_box_that_lost_its_first_file_still_holds_its_name(self) -> None:
        for gone_before in (False, True):
            self.note("O1", "W1", "FOR THE OLD ONE")
            self.end("W1")
            (mail._boxes() / "W1" / "box.json").unlink()
            with self.subTest(gone_before):
                if gone_before:
                    self.read("W2")
                self.assertIn("holds 1 open message.", self.refusal("W1"))
                self.replaced("W1", f"another {gone_before}")
                self.assertEqual(self.read("W1"), "No open message.\n")
                self.assertIn("W1 was replaced, no answer", self.read("O1"))

    def test_a_receiver_that_could_not_be_told_is_told_later(self) -> None:
        self.note("W1", "O1", "may I?")
        self.read("O1")
        self.end("W1")
        self.closed_part("O1", "in")
        self.replaced("W1", "another")
        self.opened("O1", "in")
        found = self.read("O1")
        self.assertIn("The question from W1 to O1: withdrawn. Stop the work on it.", found)
        self.assertNotIn("still open", found)
        self.end("O1")
        self.start("O1", "another")

    def test_a_note_of_a_replaced_session_can_still_be_read(self) -> None:
        self.note("W1", "O1", "a note", False)
        self.end("W1")
        self.replaced("W1", "another")
        self.assertIn("> a note", self.read("O1"))


class Damage(OwnBoxes):
    def test_a_damaged_entry_goes_aside_with_its_box(self) -> None:
        self.note("O1", "W1", "which tree?")
        entries.place("W1").write_text("{")
        code, out, err = self.put_aside("W1")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Its box was moved too.", out)
        self.start("W1", "another")
        self.assertEqual(self.read("W1"), "No open message.\n")
        self.assertIn("W1 was replaced, no answer", self.read("O1"))

    def test_a_damaged_box_is_named_and_can_go_aside(self) -> None:
        self.note("O1", "W1", "which tree?")
        (mail._boxes() / "W1" / "box.json").write_text("{")
        self.end("W1")
        self.assertIn("holds 1 open message.", self.refusal("W1"))
        self.assertEqual(self.put_aside("W1")[::2], (0, ""))
        self.start("W1", "another")
        self.assertEqual(self.read("W1"), "No open message.\n")

    def test_a_box_that_cannot_be_moved_refuses_only_its_name(self) -> None:
        self.end("W1")
        with mock.patch.object(boxes.os, "rename", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.assertIn("(No space left on device)", self.refusal("W1"))
            self.start("W9", "nine")
        self.start("W1", "another")

    def test_what_is_not_carried_keeps_the_box_in_place(self) -> None:
        with self.closed_box("O1"):
            self.run_as("W1", "send", "O1", "a note", False, None)
            self.end("W1")
            self.assertIn("1 message of W1 could not be carried", self.refusal("W1"))
            self.assertEqual(self.run_as("W2", "send", "W1", "which tree?", True, None)[0], 0)
            code, _, err = self.put_aside("W1")
            self.assertEqual((code, self.kept_boxes()), (1, []))
            self.assertIn("1 message of W1 could not be carried", err)
            self.assertRegex(err, r"O1: \d+ not carried \(The file holds no message\)")
            self.assertIn("1-W2  question to W1: stored", self.run_as("W2", "sent")[1])
        self.assertEqual(self.put_aside("W1")[0], 0)
        self.assertIn("> a note", self.read("O1"))

    @contextlib.contextmanager
    def closed_box(self, name: str) -> Iterator[None]:
        place = mail._boxes() / name / "box.json"
        whole = place.read_text()
        place.write_text("{")
        yield
        place.write_text(whole)

    def test_a_file_among_the_kept_boxes_stops_no_name(self) -> None:
        self.end("W1")
        self.put_aside("W1")
        (mail._boxes().parent / "aside" / "W1.5").write_text("")
        self.start("W1", "another")
        self.note("W1", "O1", "from the new one")
        self.assertIn("> from the new one", self.read("O1"))

    def test_the_number_of_open_messages_is_none_when_nobody_can_read_it(self) -> None:
        self.assertEqual((boxes.waiting("W1"), boxes.waiting("no-box"), boxes.waiting("../x")), (0, 0, None))
        self.note("O1", "W1", "which tree?")
        self.assertEqual(boxes.waiting("W1"), 1)
        with mock.patch.object(mail, "_names", side_effect=PermissionError(errno.EACCES, "Permission denied")):
            self.assertIsNone(boxes.waiting("W1"))


class Stopped(OwnBoxes):
    def test_a_stop_between_the_entry_and_its_box_is_repaired_by_the_next_command(self) -> None:
        self.end("W1")
        self.killed("entry", "add")
        self.assertIn(mail._box("W1")["closed"], (mail.FREE,))
        self.assertEqual(self.read("O1"), "No open message.\n")
        self.assertIsNone(mail._box("W1")["closed"])
        self.killed("entry", "close")
        self.assertIsNotNone(mail._box("W1")["closed"])

    def test_a_first_start_that_stops_before_its_box_gets_one(self) -> None:
        entries._write(entries.read("W1") | {"name": "W9"})
        self.assertIsNone(mail._box("W9"))
        self.read("O1")
        self.assertIsNone(mail._box("W9")["closed"])

    def test_a_stop_on_the_way_aside_is_finished_by_the_second_run(self) -> None:
        for step in ("ends", "handed", "moved"):
            self.note("O1", "W1", f"which tree, {step}?")
            self.killed(step, "close")
            with self.subTest(step):
                self.assertEqual(self.put_aside("W1")[::2], (0, ""))
                self.assertEqual(mail._box("W1")["closed"], mail.FREE)
                self.start("W1", f"after {step}")
                self.assertEqual(self.read("W1"), "No open message.\n")
                self.assertIn("W1 was replaced, no answer", self.read("O1"))
        self.assertEqual(len(self.kept_boxes()), 3)

    def test_a_box_that_was_moved_without_a_new_one_gets_it_with_the_next_command(self) -> None:
        self.end("W1")
        self.killed("moved", "close")
        self.assertIsNone(mail._box("W1"))
        self.read("O1")
        self.assertEqual(mail._box("W1")["closed"], mail.FREE)

    def test_two_starts_with_one_name_give_one_box(self) -> None:
        self.end("W1")

        def start(conversation: str) -> bool:
            try:
                entries.add("W1", tool="claude", folder="/work", conversation=conversation)
            except SourceError:
                return False
            return True

        with ThreadPoolExecutor(2) as runs:
            self.assertEqual(sorted(runs.map(start, ("two", "three"))), [False, True])
        self.assertEqual((len(self.kept_boxes()), mail._box("W1")["closed"]), (1, None))


if __name__ == "__main__":
    unittest.main()
