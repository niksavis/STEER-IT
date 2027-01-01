import contextlib
import io
import json
import os
import shlex
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

from steer_it import chat_question, consent, guess, hook, person_box, question, seen
from steer_it.person_box import ANSWER, DECIDE, Task
from steer_it.transcript import asked_in

ID = "0a1b2c3d-1111-4222-8333-444455556666"
NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
ASKS = "The seeds are in.\n\nShall I water the ferns?"
LIST = "Two things are open.\n\n1. Shall I water the ferns?\n2. Shall I prune the plum tree?"


class ChatQuestionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        self.yes = mock.Mock(return_value=True)
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name, "CLAUDE_CODE_SESSION_ID": ID}, clear=True),
            mock.patch("sys.argv", ["/venv/bin/steer"]),
            mock.patch.object(seen, "now", return_value=NOW),
            mock.patch.object(seen, "vendor_process", return_value=None),
            mock.patch.object(consent, "read_answers", self.yes),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def stop(self, answer=ASKS, **other):
        event = {"hook_event_name": "Stop", "session_id": ID, "cwd": "/", "stop_hook_active": False, "last_assistant_message": answer} | other
        output = io.StringIO()
        given = io.BytesIO(json.dumps({name: value for name, value in event.items() if value is not None}).encode())
        with mock.patch("sys.stdin", mock.Mock(buffer=given)), mock.patch.object(hook.signal, "signal"), contextlib.redirect_stdout(output):
            self.assertEqual(hook.run(state=True), 0)
        return output.getvalue()

    def state(self):
        return seen.read(seen.path("", "claude", ID)).get("state")

    def task(self, text, closed_at=None):
        made = person_box.add(f"claude-{ID}", Task(ANSWER, text, opened_at=(NOW - timedelta(hours=2)).isoformat()))
        if closed_at:
            with mock.patch.object(seen, "now", return_value=closed_at):
                person_box.close(made, person_box.SAID)

    def test_a_question_in_the_chat_is_told_to_the_session_once_in_a_turn(self):
        for answer in (ASKS, LIST):
            with self.subTest(answer=answer):
                said = json.loads(self.stop(answer))
                self.assertEqual(said["decision"], "block")
                self.assertIn("steer ask --question 'TEXT'", said["reason"])
                self.assertEqual(self.stop(answer, stop_hook_active=True), "")

    def test_the_session_is_not_saved_as_idle_while_it_goes_on(self):
        seen.write({"hook_event_name": "UserPromptSubmit", "session_id": ID, "cwd": "/", "prompt": "Plant the seeds"}, lambda: NOW)
        self.stop()
        self.assertEqual(self.state(), "working")
        self.stop(stop_hook_active=True)
        self.assertEqual(self.state(), "idle")

    def test_nothing_is_said_when_there_is_nothing_to_ask(self):
        cases = {
            "no question": {"answer": "The seeds are in."},
            "no answer": {"answer": None},
            "an answer of another form": {"answer": ["Shall I water the ferns?"]},
            "a turn that a hook already continued": {"stop_hook_active": True},
            "a program that does not say if a hook continued the turn": {"stop_hook_active": None},
            "another event": {"hook_event_name": "SubagentStop"},
            "no session": {"session_id": None},
        }
        for name, given in cases.items():
            with self.subTest(name):
                self.assertEqual(self.stop(**given), "")
        with self.subTest("control"):
            self.assertNotEqual(self.stop(), "")

    def test_nothing_is_read_without_the_yes_of_the_person(self):
        self.yes.return_value = False
        with mock.patch.object(chat_question, "asked_in") as reads:
            self.assertEqual(self.stop(), "")
        reads.assert_not_called()

    def test_codex_and_copilot_hear_nothing(self):
        for name in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with self.subTest(name), mock.patch.dict(os.environ, {name: ID}):
                self.assertEqual(self.stop(), "")

    def test_a_hook_below_a_codex_or_copilot_process_without_a_variable_says_nothing(self):
        for own in ({}, {"CLAUDE_CODE_SESSION_ID": "outer"}):
            with mock.patch.dict(os.environ, own):
                if not own:
                    del os.environ["CLAUDE_CODE_SESSION_ID"]
                for tool, speaks in (("codex", False), ("copilot", False), ("claude", True)):
                    with self.subTest(tool=tool, own=own), mock.patch.object(seen, "vendor_process", return_value=(77, 4242, tool)):
                        self.assertEqual(self.stop() != "", speaks)

    def test_a_line_that_takes_too_long_to_read_is_left_out_and_the_state_is_saved(self):
        for stars, speaks in ((1000, True), (60_000, False)):
            with self.subTest(stars=stars):
                self.assertEqual(self.stop(f"{'* ' * stars}\n\n{ASKS}") != "", speaks)
        self.assertEqual(self.state(), "idle")

    def test_a_question_copied_without_its_list_number_is_the_same_task(self):
        for number in ("1.", "1)", "(1)", "**1.**"):
            for text in ("Shall I water the ferns?", "Which color?"):
                with self.subTest(number=number, text=text):
                    answer = asked_in(f"One is open.\n\n{number} {text}")
                    self.assertIsNone(guess.without_tasks(answer, 0, {guess.TASKS: [(text, None)]}))
        self.assertIn("Leave out only a list number", json.loads(self.stop())["reason"])

    def test_a_question_that_is_an_open_task_is_not_asked_for_again(self):
        self.task("Shall I water the ferns?")
        self.assertEqual(self.stop(), "")
        self.assertNotEqual(self.stop(LIST), "")
        self.task("Shall I prune the plum tree?")
        self.assertEqual(self.stop(LIST), "")

    def test_a_session_with_an_open_task_hears_how_to_close_the_one_that_a_new_wording_replaces(self):
        self.assertNotIn("--close", self.stop())
        self.task("Shall I water the roses?", closed_at=NOW - timedelta(hours=1))
        self.assertNotIn("--close", self.stop())
        self.task("Shall I water the ferns today?")
        self.assertIn("steer ask --close NUMBER --note TEXT", json.loads(self.stop())["reason"])

    def test_a_question_and_its_task_in_the_same_words_show_once_and_one_answer_removes_both(self):
        asked = NOW - timedelta(hours=3)
        text = "Shall I water the ferns this evening or tomorrow morning?"
        answer = asked_in(f"The seeds are in.\n\nI recommend this evening.\n\n{text}")

        def left(task):
            return guess.without_tasks(answer, asked.timestamp(), {guess.TASKS: question.texts_by().get(ID, [])} if task else {})

        self.assertEqual(left(False).line, text)
        made = person_box.add(f"claude-{ID}", Task(DECIDE, text, options=("This evening", "Tomorrow morning"), recommended=1, opened_at=(NOW - timedelta(hours=2)).isoformat()))
        self.assertIsNone(left(True))
        person_box.close(made, person_box.SAID)
        self.assertIsNone(left(True))

    def test_a_question_asked_after_its_task_was_answered_is_new(self):
        self.task("Shall I water the ferns?", closed_at=NOW - timedelta(hours=1))
        self.assertNotEqual(self.stop(), "")

    def test_a_fault_in_the_look_at_the_answer_keeps_the_state(self):
        with mock.patch.object(chat_question, "asked_in", side_effect=OSError):
            self.assertEqual(self.stop(), "")
        self.assertEqual(self.state(), "idle")

    def test_the_command_in_the_text_is_one_that_steer_it_takes(self):
        said = json.loads(self.stop())["reason"]
        words = shlex.split(said[said.index("steer ask") : said.index(". TEXT is")])
        self.assertEqual(words, ["steer", "ask", "--question", "TEXT"])


if __name__ == "__main__":
    unittest.main()
