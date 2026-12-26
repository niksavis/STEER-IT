import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import aside, boxes, caller, control, copilot, copilot_list, entries, mail, mail_command
from steer_it.session import SourceError

SOURCE = Path(__file__).resolve().parents[1] / "src"
RUNS = """
import sys
from unittest import mock
from steer_it import control, copilot, entries
work, name, dies, program = sys.argv[1:]
if dies == "killed":
    entries.enter = lambda *given: __import__("os").kill(__import__("os").getpid(), 9)
with mock.patch.object(copilot, "_hidden_from_copilot", return_value=[program]):
    sys.exit(control.start(name, "copilot", None, True) if work == "start" else control.attach(name, "copilot", None))
"""


class Listed(unittest.TestCase):
    def setUp(self) -> None:
        place = tempfile.TemporaryDirectory(prefix="steer-it-listed-")
        self.addCleanup(place.cleanup)
        self.home = Path(place.name)
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("HERDR", "GIT_", "XDG_", "COPILOT", "STEER"))}
        environment = kept | {"HOME": place.name, "XDG_STATE_HOME": f"{place.name}/state", "COPILOT_HOME": f"{place.name}/copilot", "PYTHONPATH": str(SOURCE)}
        there = mock.patch.dict(os.environ, environment, clear=True)
        there.start()
        self.addCleanup(there.stop)
        (self.home / ".steer-it").mkdir()
        (self.home / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        self.program = self.home / "copilot-made-up"
        self.program.write_text("#!/bin/sh\necho started \"$@\"\nread line\n")
        self.program.chmod(0o755)

    def run_it(self, work: str, name: str, dies: str = "", program: str = "") -> subprocess.Popen:
        words = [sys.executable, "-c", RUNS, work, name, dies, program or str(self.program)]
        one = subprocess.Popen(words, cwd=self.home, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.end, one)
        return one

    def begin(self, work: str = "start", name: str = "fig") -> tuple[subprocess.Popen, str]:
        one = self.run_it(work, name)
        line = one.stdout.readline()
        self.assertTrue(line.startswith("started"), line or one.stderr.read())
        return one, line

    def end(self, one: subprocess.Popen) -> None:
        with contextlib.suppress(OSError, ValueError):
            one.communicate("\n", timeout=30)

    def save(self, conversation: str, name: str = "") -> None:
        folder = self.home / "copilot" / "session-state" / conversation
        folder.mkdir(parents=True)
        (folder / "workspace.yaml").write_text(f"cwd: /work\nname: {name}\n" if name else "cwd: /work\n")

    def claude(self, name: str) -> None:
        entries.enter(*entries.add(name, tool="claude", folder="/work", role="worker", conversation="one"))

    def mail(self, name: str, work: str, *given: object) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(mail_command, "me", return_value=(name, 1)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = getattr(mail_command, work)(*given)
        return code, out.getvalue(), err.getvalue()

    def test_a_started_session_is_listed_with_its_process_and_has_a_box(self) -> None:
        one, line = self.begin()
        entry = entries.read("fig")
        self.assertEqual((entry["tool"], entry["folder"], entry["process"]["pid"], entries.state(entry)), ("copilot", str(self.home), one.pid, entries.RUNS))
        self.assertIn(f"--session-id={entry['conversation']}", line)
        self.assertIsNone(mail._box("fig")["closed"])

    def test_an_ended_session_leaves_the_list_and_attach_brings_it_back_with_its_open_message(self) -> None:
        self.claude("O1")
        one, _ = self.begin()
        conversation = entries.read("fig")["conversation"]
        self.save(conversation)
        self.assertEqual(self.mail("O1", "send", "fig", "which tree?", True, None)[::2], (0, ""))
        self.end(one)
        self.assertIn("1-O1  question to fig: stored (fig ended at ", self.mail("O1", "sent")[1])
        self.assertEqual((entries.state(entries.read("fig")), mail._box("fig")["closed"]), (entries.CLOSED, boxes.SESSION_ENDED))
        for name in ("fig", conversation):
            with self.subTest(name):
                again, _ = self.begin("attach", name)
                entry = entries.read("fig")
                self.assertEqual((entry["conversation"], entry["process"]["pid"], entries.state(entry)), (conversation, again.pid, entries.RUNS))
                self.assertEqual(self.mail("O1", "sent")[1], "1-O1  question to fig: stored\n")
                self.end(again)
        self.assertEqual([entry["name"] for entry in entries.every()[0]], ["O1", "fig"])

    def test_a_start_that_fails_or_is_killed_leaves_no_running_session_and_the_name_is_free(self) -> None:
        for dies, program in (("", str(self.home / "gone")), ("killed", "")):
            with self.subTest(dies or "no program"):
                one = self.run_it("start", "fig", dies, program)
                self.end(one)
                self.assertNotEqual(one.returncode, 0)
                self.assertEqual(entries.state(entries.read("fig")), entries.ENDED)
                again, _ = self.begin()
                self.assertEqual(entries.read("fig")["process"]["pid"], again.pid)
                self.end(again)

    def test_a_message_that_arrives_for_a_failed_start_goes_to_the_next_start(self) -> None:
        self.claude("O1")
        for number, program in enumerate((str(self.home / "gone"), ""), 1):
            with self.subTest(program or "ended before Copilot saved the conversation"):
                self.end(self.run_it("start", "fig", "", program))
                self.assertEqual(self.mail("O1", "send", "fig", f"question {number}", True, None)[0], 0)
                again, _ = self.begin()
                self.assertEqual(entries.read("fig")["process"]["pid"], again.pid)
                self.assertIsNone(mail._box("fig")["closed"])
                self.end(again)
        self.assertEqual([(message["text"], state) for message, state, _ in mail.states("O1")], [("question 1", "stored"), ("question 2", "stored")])

    def test_open_messages_keep_the_name_of_a_session_that_copilot_saved_or_that_took_or_sent_one(self) -> None:
        self.claude("O1")
        for name in ("saved", "took", "sent", "elsewhere"):
            with self.subTest(name), mock.patch.dict(os.environ):
                entries.give_up(entries.add(name, tool="copilot", folder="/work", start={"home": copilot.home()}, conversation=f"of-{name}"))
                mail.send("O1", name, mail.QUESTION, "which tree?")
                mail.carry()
                if name == "saved":
                    self.save("of-saved")
                elif name == "elsewhere":
                    self.save("of-elsewhere")
                    os.environ["COPILOT_HOME"] = f"{self.home}/another-copilot"
                elif name == "took":
                    mail.take(name, 1, mail.NOBODY)
                else:
                    mail.send(name, "O1", mail.QUESTION, "may I?")
                one = self.run_it("start", name)
                said = one.communicate("\n", timeout=30)[1]
                self.assertEqual(one.returncode, 1)
                self.assertIn(f"the name {name} is not given again, because the box of the session that had it before holds", said)

    def test_the_same_conversation_of_another_home_or_another_tool_gets_no_box(self) -> None:
        self.claude("O1")
        (self.home / ".config" / "steer-it").mkdir(parents=True)
        (self.home / ".config" / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        for name, tool, start in (("home", "copilot", {"home": "/another"}), ("tool", "claude", None)):
            with self.subTest(name):
                ticket = entries.add(name, tool=tool, folder="/work", start=start, conversation=f"of-{name}")
                entries.give_up(ticket)
                mail.send("O1", name, mail.QUESTION, "which tree?")
                mail.carry()
                entries.close(name, ticket.number)
                before = entries.place(name).read_bytes()
                self.save(f"of-{name}", name)
                one, _ = self.begin("attach", name)
                said = one.communicate("\n", timeout=30)[1]
                self.assertIn(f"steer: {name} has no box: the name {name} is not given again", said)
                self.assertEqual(entries.place(name).read_bytes(), before)

    def test_a_start_refuses_the_name_of_a_running_session_of_claude_code(self) -> None:
        self.claude("fig")
        before = entries.place("fig").read_bytes(), sorted(path.name for path in (mail._boxes() / "fig").rglob("*"))
        one = self.run_it("start", "fig")
        said = one.communicate("\n", timeout=30)
        self.assertEqual((one.returncode, said[0]), (1, ""))
        self.assertIn("steer: fig runs already", said[1])
        self.assertEqual((entries.place("fig").read_bytes(), sorted(path.name for path in (mail._boxes() / "fig").rglob("*"))), before)

    def test_attach_goes_on_without_a_box_when_the_name_belongs_to_another_session(self) -> None:
        one, _ = self.begin()
        self.save(entries.read("fig")["conversation"])
        self.end(one)
        copilot_list.close_ended()
        self.claude("fig")
        again, _ = self.begin("attach")
        self.assertEqual(entries.read("fig")["tool"], "claude")
        self.assertIn("steer: fig has no box: fig runs already", again.communicate("\n", timeout=30)[1])

    def test_a_name_that_the_list_does_not_take_starts_without_a_box(self) -> None:
        one, _ = self.begin(name="my fig")
        self.assertEqual(entries.every(), ([], []))
        self.assertIn("steer: my fig has no box", one.communicate("\n", timeout=30)[1])

    def test_no_line_on_the_screen_holds_a_control_character_of_a_name_or_a_conversation(self) -> None:
        one, _ = self.begin(name="my\x1b]0;fig")
        said = one.communicate("\n", timeout=30)[1]
        self.assertIn("steer: my ]0;fig has no box", said)
        self.assertNotIn("\x1b", said)
        entries.give_up(entries.add("fig", tool="copilot", folder="/work", conversation="$(touch owned)\x1b]0;x"))
        with mock.patch.object(copilot, "processes", return_value={"$(touch owned)\x1b]0;x": 4711}):
            said = self.set_aside("fig")[2]
        self.assertIn("steer stop '$(touch owned) ]0;x' --tool copilot", said)
        self.assertNotIn("\x1b", said)

    def test_only_ended_sessions_of_copilot_are_closed(self) -> None:
        self.claude("O1")
        for name, tool in (("W1", "claude"), ("fig", "copilot")):
            entries.give_up(entries.add(name, tool=tool, folder="/work", conversation=name))
        self.begin(name="plum")
        copilot_list.close_ended()
        self.assertEqual({entry["name"]: entry["open"] for entry in entries.every()[0]}, {"O1": True, "W1": True, "fig": False, "plum": True})

    def test_a_message_to_a_copilot_session_without_a_box_gets_a_clear_answer(self) -> None:
        self.claude("O1")
        self.begin(name="my fig")
        for name, shown in (("fig", "fig"), ("my fig", "my fig"), ("f" * 65, "f" * 64), ("a\x1bb", "a b")):
            with self.subTest(name):
                code, _, err = self.mail("O1", "send", name, "which tree?", True, None)
                self.assertEqual(code, 1)
                self.assertIn(f"steer: {shown} has no box", err)
        self.assertEqual([message for message, state, _ in mail.states("O1") if state == "stored"], [])

    def test_the_sender_sees_that_the_receiver_is_a_copilot_session(self) -> None:
        self.claude("O1")
        entries.give_up(entries.add("W1", tool="claude", folder="/work", conversation="two"))
        self.begin()
        line = "fig is a Copilot session, so this text goes to GitHub Copilot. Send it nothing private."
        for kind in ({}, {"question": True}):
            with self.subTest(kind=kind):
                code, out, _ = self.mail("O1", "send", "fig", f"which tree? {kind}", kind.get("question", False), None)
                self.assertEqual(code, 0)
                self.assertRegex(out, rf"(?m)^{re.escape(line)} To take it back before it is read, run: steer mail withdraw \d-O1$")
        mail.send("fig", "O1", mail.QUESTION, "may I?")
        mail.send("W1", "O1", mail.QUESTION, "and I?")
        mail.carry()
        mail.take("O1", 1)
        self.assertIn(f"{line}\n", self.mail("O1", "answer", "1-fig", "yes")[1])
        self.assertNotIn("Copilot", self.mail("O1", "answer", "1-W1", "yes")[1])
        self.assertNotIn("Copilot", self.mail("O1", "send", "W1", "a note", False, None)[1])
        entries.place("fig").unlink()
        self.assertIn(line, self.mail("O1", "send", "fig", "a note", False, None)[1])
        entries.place("W1").write_text("{")
        self.assertIn("STEER-IT cannot see which coding tool W1 uses. Send it nothing private.", self.mail("O1", "send", "W1", "a second note", False, None)[1])

    def test_sent_shows_when_a_message_was_delivered_and_when_it_was_read(self) -> None:
        self.claude("O1")
        self.begin()
        self.mail("O1", "send", "fig", "which tree?", True, None)
        self.assertNotIn("Delivered", self.mail("O1", "sent")[1])
        with mock.patch.object(mail.time, "time", return_value=1798200000.25):
            mail.take("fig", 1, mail.NOBODY)
        self.assertRegex(self.mail("O1", "sent")[1], r"1-O1  question to fig: delivered \(not known if read\)\. Delivered: 2026-12-25 12:00:00\.250 UTC\n")
        with mock.patch.object(mail.time, "time", return_value=1798200002.5):
            mail.tell("fig", "00000001-O1", mail.READ)
        self.assertRegex(self.mail("O1", "sent")[1], r"question to fig: read \(no answer yet\)\. Delivered: 2026-12-25 12:00:00\.250 UTC\. Read: 2026-12-25 12:00:02\.500 UTC\n")

    def test_a_time_that_cannot_be_right_is_not_shown_as_the_time_of_reading(self) -> None:
        self.claude("O1")
        self.begin()
        for number, wrong in enumerate((4_000_000_000, 1_700_000_000, "soon", None, -1, True), 1):
            with self.subTest(wrong):
                self.mail("O1", "send", "fig", f"note {number}", False, None)
                mail.take("fig", 1, mail.NOBODY)
                before = time.time()
                mail._put(mail._part("fig", "out"), f"{number:08d}-O1~read", {"at": wrong})
                mail.carry()
                self.assertTrue(before <= dict(mail.times("O1", f"{number:08d}-O1"))["read"] <= time.time())

    def test_a_conversation_that_another_copilot_runs_stays_on_the_list(self) -> None:
        entries.give_up(entries.add("fig", tool="copilot", folder="/work", conversation="one"))
        with mock.patch.object(copilot, "processes", return_value={"one": 4711}):
            copilot_list.close_ended()
            self.assertTrue(entries.read("fig")["open"])
            code, _, err = self.set_aside("fig")
        self.assertEqual((code, entries.read("fig")["open"]), (1, True))
        self.assertIn("process 4711", err)
        control.reap()
        self.assertFalse(entries.read("fig")["open"])

    def test_a_lock_file_with_no_process_number_stops_no_other_session(self) -> None:
        entries.give_up(entries.add("fig", tool="copilot", folder="/work", conversation="one"))
        self.save("mine")
        for name in ("self", "1x", "", chr(1633), "99999999999999999999"):
            (self.home / "copilot" / "session-state" / "mine" / f"inuse.{name}.lock").touch()
            (self.home / name).mkdir(exist_ok=True)
            (self.home / name / "cmdline").write_text("copilot")
        with mock.patch.object(copilot, "PROCESSES", self.home):
            self.assertEqual(copilot.processes(), {})
            copilot_list.close_ended()
        self.assertFalse(entries.read("fig")["open"])

    def test_the_line_to_copy_holds_no_command_of_a_conversation(self) -> None:
        entries.give_up(entries.add("fig", tool="copilot", folder="/work", conversation="$(touch owned)\x1b]0;x"))
        out = self.set_aside("fig")[1]
        self.assertIn("steer attach '$(touch owned) ]0;x' --tool copilot\n", out)
        self.assertNotIn("\x1b", out)

    def test_a_person_sets_an_ended_session_aside_and_sees_how_to_open_it(self) -> None:
        self.claude("O1")
        entries.give_up(entries.add("fig", tool="copilot", folder="/work", conversation="one"))
        self.mail("O1", "send", "fig", "which tree?", True, None)
        code, out, _ = self.set_aside("fig")
        self.assertEqual(code, 0)
        self.assertIn("cd /work && steer attach one --tool copilot\n", out)
        self.assertRegex(self.mail("O1", "sent")[1], "question to fig: fig was replaced, no answer")

    def set_aside(self, name: str) -> tuple[int, str, str]:
        out, err, terminal = io.StringIO(), io.StringIO(), mock.Mock()
        terminal.isatty.return_value = True
        person = mock.patch.object(caller, "find", return_value=caller.Caller(person=True))
        listed = mock.patch.object(aside.restart, "shown_as", return_value=None)
        with person, listed, mock.patch.object(sys, "stdin", terminal), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = aside.run(name)
        return code, out.getvalue(), err.getvalue()

    def test_no_tab_opens_for_the_name_of_a_running_session(self) -> None:
        self.claude("fig")
        with mock.patch.object(copilot, "_hidden_from_copilot", return_value=[str(self.program)]), mock.patch.object(control.herdr, "open_tab") as opened, contextlib.chdir(self.home):
            with self.assertRaisesRegex(SourceError, "fig runs already"):
                control._start_in_tab("fig", "copilot", None, {})
            opened.assert_not_called()
            with contextlib.redirect_stdout(io.StringIO()):
                control._start_in_tab("plum", "copilot", None, {})
            opened.assert_called_once()
        self.assertEqual(entries.every()[0], [entries.read("fig")])
