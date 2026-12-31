import contextlib
import io
import json
import os
import shlex
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from steer_it import asked, caller, claude, hook, question_box, question_hook, role, take_over

SOUP = "Which soup do we cook?"
ONE = [{"question": SOUP, "header": "Soup", "multiSelect": False, "options": [{"label": "Leek", "description": "green"}, {"label": "Pumpkin (Recommended)", "description": "orange"}]}]
WAITS = {"status": "waiting", "statusUpdatedAt": 7}


def event(questions: object = ONE, **changes: object) -> dict:
    return {"hook_event_name": "PermissionRequest", "tool_name": "AskUserQuestion", "session_id": "plum", "tool_input": {"questions": questions}} | changes


class Cockpit:
    def __init__(self, place: Path) -> None:
        self.line = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.line.settimeout(5)
        self.line.connect(str(place))
        self.file = self.line.makefile("rb")

    def read(self) -> dict | None:
        said = self.file.readline()
        return json.loads(said) if said else None

    def say(self, line: bytes) -> dict | None:
        self.line.sendall(line)
        return self.read()

    def answer(self, number: object, questions: object = ONE, **more: object) -> dict | None:
        return self.say(json.dumps({"answer": number, "mark": question_box.mark(questions), **more}).encode() + b"\n")

    def close(self) -> None:
        self.file.close()
        self.line.close()


class Hook(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.saved: dict | None = WAITS
        self.is_cockpit = self.is_person = True
        for patch in (
            mock.patch.object(asked, "folder", return_value=self.folder),
            mock.patch.object(claude, "running", side_effect=lambda _: self.saved),
            mock.patch.object(caller, "is_cockpit", side_effect=lambda _: self.is_cockpit),
            mock.patch.object(question_hook, "of_a_person", side_effect=lambda _: self.is_person),
            mock.patch.object(question_hook, "LOOKS_EVERY", 0.02),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def waiting(self, given: dict | None = None) -> Iterator[tuple[Path, io.StringIO]]:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            runs = threading.Thread(target=hook._asks, args=(given or event(),), daemon=True)
            runs.start()
            until = time.monotonic() + 5
            while not (found := list(self.folder.glob(question_box.FILES.replace("*", str(os.getpid()))))) and time.monotonic() < until:
                time.sleep(0.01)
            self.runs = runs
            try:
                yield found[0], said
            finally:
                self.saved = None
                runs.join(5)
        self.assertFalse(runs.is_alive())
        self.assertEqual(list(self.folder.iterdir()), [])

    def cockpit(self, place: Path) -> Cockpit:
        found = Cockpit(place)
        self.addCleanup(found.close)
        return found

    def ended(self) -> None:
        self.runs.join(5)
        self.assertFalse(self.runs.is_alive())


class Asks(Hook):
    def test_the_option_that_the_person_chose_is_the_answer_of_exactly_this_box(self) -> None:
        with self.waiting() as (place, said):
            self.assertEqual(stat.S_IMODE(place.stat().st_mode), 0o600)
            cockpit = self.cockpit(place)
            self.assertEqual(cockpit.read(), {"session": "plum", "questions": ONE})
            self.assertEqual(cockpit.answer(2), {"taken": True, "why": ""})
            self.ended()
        found = json.loads(said.getvalue())["hookSpecificOutput"]
        self.assertEqual((found["hookEventName"], found["decision"]), ("PermissionRequest", {"behavior": "allow", "updatedInput": {"questions": ONE, "answers": {SOUP: "Pumpkin (Recommended)"}}}))

    def test_every_other_tool_and_event_ends_at_once_without_a_word(self) -> None:
        cases = {
            "bash": event(tool_name="Bash", tool_input={"command": "ls"}),
            "an unknown tool": event(tool_name="AskUserQuestionNow"),
            "another case": event(tool_name="askuserquestion"),
            "a tool of a server": event(tool_name="mcp__x__AskUserQuestion"),
            "no tool": {"hook_event_name": "PermissionRequest", "session_id": "plum"},
            "before the tool": event(hook_event_name="PreToolUse"),
            "after the tool": event(hook_event_name="PostToolUse"),
            "no questions": event([]),
            "questions of another kind": event("Which soup?"),
            "no options": event([{"question": SOUP, "options": []}]),
            "a label that is no text": event([{"question": SOUP, "options": [{"label": 1}]}]),
            "an empty question": event([{"question": " ", "options": [{"label": "Leek"}]}]),
            "no session": event(session_id=None),
            "a list as input": event(tool_input=[ONE]),
            "too long": event([{"question": "x" * question_box.LONGEST, "options": [{"label": "Leek"}]}]),
        }
        for case, given in cases.items():
            with self.subTest(case=case), contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(hook._asks(given), 0)
                self.assertEqual((said.getvalue(), list(self.folder.iterdir())), ("", []))

    def test_the_command_reads_its_event_and_a_broken_one_ends_without_a_word(self) -> None:
        for text in ("", "not json", "[]", "null", json.dumps(event(tool_name="Bash"))):
            with self.subTest(text=text), mock.patch("sys.stdin", io.StringIO(text)), mock.patch.object(hook.signal, "signal"), mock.patch.object(hook.signal, "alarm"), contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual((hook.run(question=True), said.getvalue()), (0, ""))

    def test_an_answer_to_other_words_or_of_another_form_answers_nothing(self) -> None:
        other = [{**ONE[0], "question": "Which cake do we bake?"}]
        good = {"answer": 1, "mark": question_box.mark(ONE)}
        with self.waiting() as (place, said):
            cockpit = self.cockpit(place)
            cockpit.read()
            self.assertEqual(cockpit.answer(1, other), {"taken": False, "why": question_hook.CHANGED})
            for number in (0, 3, -1, True, "1", 1.0, None, [1]):
                with self.subTest(number=number):
                    self.assertEqual(cockpit.answer(number), {"taken": False, "why": question_hook.UNREAD})
            for line in (b"\n", b"no\n", b"[]\n", b'{"answer": 1}\n', json.dumps(good | {"more": 1}).encode() + b"\n", b"[" * 3000 + b"\n", b"\xff\n"):
                with self.subTest(line=line[:20]):
                    self.assertEqual(cockpit.say(line), {"taken": False, "why": question_hook.UNREAD})
            self.assertEqual(said.getvalue(), "")
            self.assertEqual(cockpit.answer(1)["taken"], True)
            self.ended()

    def test_only_a_cockpit_reads_the_question_and_only_the_one_of_a_person_answers_it(self) -> None:
        with self.waiting() as (place, said):
            self.is_cockpit = False
            self.assertIsNone(self.cockpit(place).read())
            self.is_cockpit, self.is_person = True, False
            cockpit = self.cockpit(place)
            self.assertEqual(cockpit.read()["session"], "plum")
            self.assertEqual(cockpit.answer(1), {"taken": False, "why": question_hook.PERSONS})
            self.assertEqual(said.getvalue(), "")

    def test_the_second_answer_of_the_same_or_another_cockpit_changes_nothing(self) -> None:
        with self.waiting() as (place, said):
            first, second = self.cockpit(place), self.cockpit(place)
            self.assertEqual((first.read()["session"], second.read()["session"]), ("plum", "plum"))
            line = json.dumps({"answer": 1, "mark": question_box.mark(ONE)}).encode() + b"\n"
            self.assertEqual(first.say(line + line.replace(b"1", b"2", 1)), {"taken": True, "why": ""})
            self.assertIsNone(first.read())
            with contextlib.suppress(OSError):
                self.assertIsNone(second.answer(2))
            self.ended()
        self.assertEqual(len(said.getvalue().splitlines()), 1)
        self.assertIn('"answers": {"Which soup do we cook?": "Leek"}', said.getvalue())

    def test_the_box_that_closed_or_changed_takes_no_answer(self) -> None:
        for case, saved in (("answered in the session", {"status": "busy", "statusUpdatedAt": 8}), ("another box stands", {"status": "waiting", "statusUpdatedAt": 9}), ("the session ended", None)):
            with self.subTest(case=case):
                self.saved = WAITS
                looked = claude.running.call_count
                with mock.patch.object(question_hook, "LOOKS_EVERY", 5.0), self.waiting() as (place, said):
                    cockpit = self.cockpit(place)
                    cockpit.read()
                    until = time.monotonic() + 5
                    while claude.running.call_count < looked + 3 and time.monotonic() < until:
                        time.sleep(0.01)
                    self.saved = saved
                    self.assertEqual(cockpit.answer(1), {"taken": False, "why": question_hook.CLOSED})
                    self.ended()
                self.assertEqual(said.getvalue(), "")

    def test_a_cockpit_that_leaves_or_sends_too_much_ends_no_box(self) -> None:
        with self.waiting() as (place, said):
            self.cockpit(place).close()
            loud = self.cockpit(place)
            loud.read()
            self.assertIsNone(loud.say(b"x" * (question_hook.LONGEST_ANSWER + 1)))
            many = [self.cockpit(place) for _ in range(question_hook.MOST_COCKPITS + 1)]
            self.assertEqual([one.read() is not None for one in many], [True] * question_hook.MOST_COCKPITS + [False])
            self.assertEqual(many[0].answer(1)["taken"], True)
            self.ended()
        self.assertIn("Leek", said.getvalue())

    def test_a_box_with_several_questions_or_more_than_one_answer_is_shown_and_never_answered_here(self) -> None:
        two = [ONE[0], {**ONE[0], "question": "Which bread?"}]
        cases = {
            question_box.SEVERAL: two,
            question_box.MORE_THAN_ONE: [{**ONE[0], "multiSelect": True}],
            question_box.OTHER_PARTS: [{**ONE[0], "preview": "a picture"}],
        }
        for why, questions in cases.items():
            with self.subTest(why=why):
                self.saved = WAITS
                self.assertEqual(question_box.in_the_session(question_box.read(questions)), why)
                with self.waiting(event(questions)) as (place, said):
                    cockpit = self.cockpit(place)
                    self.assertEqual(cockpit.read()["questions"], questions)
                    self.assertEqual(cockpit.answer(1, questions), {"taken": False, "why": question_hook.UNREAD})
                self.assertEqual(said.getvalue(), "")

    def test_a_dead_file_goes_and_the_file_of_a_living_box_stays(self) -> None:
        dead = self.folder / question_box.FILES.replace("*", "1")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as left:
            left.bind(str(dead))
        with self.waiting() as (place, _):
            self.assertEqual(list(self.folder.glob(question_box.FILES)), [place])
            question_hook._without_the_dead(self.folder)
            self.assertTrue(place.exists())

    def test_no_folder_for_the_socket_leaves_the_box_in_the_session(self) -> None:
        with mock.patch.object(asked, "folder", side_effect=PermissionError), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual((hook._asks(event()), said.getvalue()), (0, ""))


class Given(unittest.TestCase):
    def test_the_entry_names_the_one_tool_and_an_older_program_never_denies(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / "steer"
            with mock.patch.object(role, "_program", return_value=str(program)):
                entries = role.with_messages(role.state_hooks())["PermissionRequest"]
            found = [each for each in entries if each.get("matcher") == "AskUserQuestion"]
            self.assertEqual(len(found), 1)
            line = found[0]["hooks"][0]
            self.assertEqual((line["type"], line["timeout"]), ("command", role.WATCH_SECONDS))
            self.assertFalse({"async", "asyncRewake"} & line.keys())
            self.assertEqual(shlex.split(line["command"])[1:3], ["hook", "--question"])
            for code in (0, 1, 2, 127):
                with self.subTest(code=code):
                    program.write_text(f"#!/bin/sh\nexit {code}\n")
                    program.chmod(0o755)
                    self.assertEqual(subprocess.run(["sh", "-c", line["command"]], capture_output=True).returncode, 0)

    def test_a_restart_gives_the_entry_only_to_a_session_that_already_has_our_hooks(self) -> None:
        def entries(given: list[str]) -> list[str]:
            settings = json.loads(given[given.index("--settings") + 1])
            return [each["command"] for entry in settings["hooks"].get("PermissionRequest", []) if entry["matcher"] == question_box.TOOL for each in entry["hooks"]]

        now = role.with_messages(role.state_hooks())
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "look-at-it"}]}
        old = now | {"PermissionRequest": [other, *(entry for entry in now["PermissionRequest"] if entry["matcher"] != question_box.TOOL)]}
        for given in (["--settings", json.dumps({"env": {"A": "b"}, "hooks": old}), "--name", "plum"], [f"--settings={json.dumps({'env': {'A': 'b'}, 'hooks': old})}", "--name=plum"]):
            with self.subTest(given=given[-1]):
                found = take_over.with_new_hooks(given)
                self.assertEqual(len(entries(found)), 1)
                settings = json.loads(found[1])
                self.assertEqual((settings["env"], found[2:]), ({"A": "b"}, given[-1:] if "=" in given[-1] else given[-2:]))
                self.assertIn(other, settings["hooks"]["PermissionRequest"])
                self.assertEqual(take_over.with_new_hooks(found), found)
        for given in ([], ["--name", "plum"], ["--settings", "own.json"], ["--settings", "{}"], ["--settings"], ["--settings", json.dumps({"hooks": role.state_hooks()})], ["--settings", json.dumps({"hooks": {"SessionStart": [7]}})], ["--settings", json.dumps({"hooks": old}), "--settings", "{}"]):
            with self.subTest(given=given):
                self.assertEqual(take_over.with_new_hooks(given), given)

    def test_the_advice_of_the_session_is_read_from_the_whole_word(self) -> None:
        for label, about, advised in (("Leek (Recommended)", "", True), ("Leek", "This is recommended.", True), ("Leek", "", False), ("Leek", "Not recommended", False), ("Unrecommended", "", False)):
            with self.subTest(label=label, about=about):
                self.assertEqual(question_box.Option(label, about).advised, advised)


if __name__ == "__main__":
    unittest.main()
