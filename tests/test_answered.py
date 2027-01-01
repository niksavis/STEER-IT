import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, consent, guess, idle, keepalive, needs, overseer, own_prompt, register, state, status, transcript, watch
from steer_it.masking import masked_lines
from steer_it.open_question import OpenQuestions
from steer_it.person_answer import CHOSEN, Answer
from steer_it.person_box import Task
from steer_it.session import Group, Session

ASKED, NOW = 1_800_000_000, 1_800_007_200
QUESTION = "north or south?"
HUMAN = {"origin": {"kind": "human"}, "promptSource": "typed"}
PEER = {"origin": {"kind": "peer"}, "promptSource": "system", "isMeta": True}
COMPACT = "<command-name>/compact</command-name>\n<command-message>compact</command-message>"
NO_ANSWER = {
    "another session": {"text": "the shed is done", **PEER},
    "a task notice": {"text": "the build ended", "origin": {"kind": "task-notification"}, "promptSource": "system"},
    "a scheduled prompt": {"text": "look at the gate", "isMeta": True, "promptSource": "system"},
    "a line that STEER-IT types": {"text": keepalive.TEXT, **HUMAN},
    "a command": {"text": COMPACT},
    "the output of a command": {"text": "<local-command-stdout>Compacted</local-command-stdout>"},
    "a command of a skill": {"text": "<command-message>tidy</command-message>\n<command-name>/tidy</command-name>", "origin": {"kind": "human"}},
    "a shell command": {"text": "<bash-input>ls</bash-input>"},
    "the output of a shell command": {"text": "<bash-stdout>shed</bash-stdout><bash-stderr></bash-stderr>"},
    "a prompt that Claude Code sends itself": {"text": "Continue from where you left off.", "origin": {"kind": "auto-continuation"}, "promptSource": "system", "isMeta": True},
    "the Escape key": {"text": "[Request interrupted by user]"},
}


class Answered(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        kept = {name: value for name, value in os.environ.items() if name not in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        places = {"XDG_STATE_HOME": "state", "XDG_CONFIG_HOME": "config", "CLAUDE_CONFIG_DIR": "claude"}
        environment = mock.patch.dict(os.environ, {**kept, **{name: str(self.root / place) for name, place in places.items()}}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.allow(True)
        self.path = self.root / "claude" / "projects" / "-orchard" / "plum.jsonl"
        self.path.parent.mkdir(parents=True)
        self.path.touch()
        self.session = Session(Group.IDLE, "claude", "plum", "orchard", "", NOW - 60, id="plum")

    def allow(self, answers: bool) -> None:
        consent.config_path().parent.mkdir(parents=True, exist_ok=True)
        consent.config_path().write_text(f"read_sessions = true\nread_answers = {str(answers).lower()}\n")

    def ask(self, at: int = ASKED, question: str = QUESTION) -> None:
        self.save("needs-you", at, question)

    def save(self, name: str, at: int, question: str = QUESTION) -> None:
        with mock.patch.object(state.time, "time", return_value=at), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(state.save(name, "plum-7", None, None, question, "plum"), 0)

    def typed(self, at: float, text: str = "north", **about: object) -> None:
        self.write({"type": "user", "timestamp": datetime.fromtimestamp(at, UTC).isoformat(), "message": {"content": text}, **about})

    def write(self, *records: dict) -> None:
        with self.path.open("a") as saved:
            saved.writelines(json.dumps(record) + "\n" for record in records)

    def open_since(self) -> float | None:
        return needs.asked_at(self.session, state.reported(), NOW)

    def test_a_message_of_the_person_after_the_question_closes_it(self):
        self.typed(ASKED - 600, **HUMAN)
        self.ask()
        self.assertEqual(self.open_since(), ASKED)
        self.typed(ASKED + 600, **HUMAN)
        self.assertIsNone(self.open_since())
        self.assertEqual(state.reported()[("claude", "plum")]["item"], "plum-7")

    def test_a_question_saved_again_after_the_answer_is_open_with_its_new_time(self):
        for again in (QUESTION, "east or west?"):
            with self.subTest(again=again):
                self.path.write_text("")
                self.ask(ASKED, QUESTION)
                self.typed(ASKED + 600, **HUMAN)
                self.ask(ASKED + 900, again)
                self.assertEqual(self.open_since(), ASKED + 900)
                self.typed(ASKED + 1200, **HUMAN)
                self.assertIsNone(self.open_since())
                (state.folder("") / "claude-plum.json").unlink()

    def test_a_question_that_first_stood_beside_another_state_is_open_when_the_session_asks_it_after_a_message(self):
        for before in ("idle", "working"):
            with self.subTest(before=before):
                self.path.write_text("")
                self.save(before, ASKED)
                self.typed(ASKED + 600, **HUMAN)
                self.ask(ASKED + 900)
                self.assertEqual(self.open_since(), ASKED + 900)
                (state.folder("") / "claude-plum.json").unlink()

    def test_a_question_saved_again_while_no_answer_was_read_stays_open_when_answers_are_read_again(self):
        self.ask()
        self.typed(ASKED + 600, **HUMAN)
        self.allow(False)
        self.ask(ASKED + 900)
        self.allow(True)
        self.assertIsNotNone(self.open_since())
        self.typed(ASKED + 1200, **HUMAN)
        self.assertIsNone(self.open_since())

    def test_a_record_with_an_older_time_after_the_answer_does_not_hide_it(self):
        older = {
            "a summary": {"type": "user", "isCompactSummary": True, "message": {"content": "the story so far"}},
            "a local command": {"type": "system", "subtype": "local_command", "content": "tidy"},
            "a queued message": {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "and the shed", **HUMAN}},
        }
        filler = {"type": "assistant", "timestamp": datetime.fromtimestamp(ASKED + 900, UTC).isoformat(), "message": {"content": [{"type": "text", "text": "x" * 1000}]}}
        for tail in (2000, transcript.TAIL_BYTES):
            for source, record in older.items():
                with self.subTest(source=source, tail=tail), mock.patch.object(transcript, "TAIL_BYTES", tail), mock.patch.object(state, "CONVERSATIONS", OpenQuestions()):
                    self.path.write_text("")
                    self.ask()
                    self.typed(ASKED + 600, **HUMAN)
                    self.write(record | {"timestamp": datetime.fromtimestamp(ASKED - 10, UTC).isoformat()}, *[filler] * 5)
                    self.assertIsNone(self.open_since())

    def test_the_same_question_saved_again_without_an_answer_keeps_its_time(self):
        self.ask()
        self.typed(ASKED + 60, "the shed is done", **PEER)
        self.ask(ASKED + 900)
        self.assertEqual(self.open_since(), ASKED)

    def test_an_own_answer_to_a_task_closes_only_the_saved_question_with_the_same_words(self):
        for asked, question, closes in (
            ("Shall the shed stay open?", "Shall the shed stay open?", True),
            ("Shall the shed stay open?", "The roof is dry. Shall the shed stay open?", False),
            ("Shall the shed stay open?", "Which name? Shall the shed stay open?", False),
            ("Shall the shed stay open?", "north or south?", False),
            ("Shall I rotate the garden token now?", "Shall I rotate the garden token now?", True),
            ("Shall I rotate the garden token now?", "Shall I paint the garden token now?", False),
        ):
            with self.subTest(question=question), mock.patch.object(state, "CONVERSATIONS", OpenQuestions()):
                self.path.write_text("")
                self.ask(question=question)
                task = Task("decide", masked_lines(asked), options=("Yes", "No"), number=3)
                self.typed(ASKED + 60, own_prompt.of(task, Answer(CHOSEN, 1.0, 1), "⠋⠙⠹⠸"), **HUMAN)
                self.assertEqual(self.open_since(), None if closes else ASKED)
                self.ask(ASKED + 900, question)
                self.assertEqual(self.open_since(), ASKED + 900 if closes else ASKED)
                (state.folder("") / "claude-plum.json").unlink()

    def test_a_message_that_the_person_did_not_type_closes_nothing(self):
        for source, record in NO_ANSWER.items():
            with self.subTest(source=source):
                self.path.write_text("")
                self.ask()
                self.typed(ASKED + 600, **record)
                self.assertEqual(self.open_since(), ASKED)
                self.typed(ASKED + 700, **HUMAN)
                self.assertIsNone(self.open_since())

    def test_each_reader_gives_the_same_answer(self):
        self.ask()
        known = watch.Known()
        self.assertEqual(self.readers(known), dict.fromkeys(("cockpit", "status", "overseer", "idle"), True))
        self.typed(ASKED + 600, **HUMAN)
        self.assertEqual(self.readers(known), dict.fromkeys(("cockpit", "status", "overseer", "idle"), False))

    def test_a_saved_question_still_asks_while_another_session_makes_its_session_work(self):
        self.typed(ASKED - 600, "tidy the shed", **HUMAN)
        self.answers(ASKED - 1, f"The shed is tidy. {QUESTION}")
        self.ask()
        self.assertEqual(self.word("idle"), "asks you")
        self.typed(ASKED + 600, "the gate is done", **PEER)
        self.assertEqual(self.word("busy"), "asks you")
        self.answers(ASKED + 610, "I read the message about the gate.")
        self.assertEqual([self.word("busy"), self.word("idle")], ["asks you", "asks you"])
        self.typed(ASKED + 700, **HUMAN)
        self.assertIsNone(self.word("busy"))

    def answers(self, at: int, text: str) -> None:
        self.write({"type": "assistant", "timestamp": datetime.fromtimestamp(at, UTC).isoformat(), "message": {"id": f"answer-{at}", "content": [{"type": "text", "text": text}]}})

    def word(self, status: str) -> str | None:
        found = claude._session({"pid": 11, "sessionId": "plum", "name": "plum", "cwd": "/work/orchard", "status": status, "kind": "interactive"}, {}, set())
        assert found is not None
        told = state.reported()
        return guess.word(found, {"question": needs.question_of(found, needs.Context(told, {}, None, []))})

    def readers(self, known: watch.Known) -> dict[str, bool]:
        with (
            mock.patch.object(needs, "context", return_value=needs.Context({}, {}, None, [])),
            mock.patch.object(needs, "tracked", return_value=None),
            mock.patch.object(needs, "collect", return_value=([self.session], [])),
            mock.patch.object(known.goals, "refresh"),
            mock.patch.object(known.claims, "refresh"),
            mock.patch.object(watch.time, "time", return_value=NOW),
            contextlib.redirect_stdout(io.StringIO()) as checked,
        ):
            row = known.about(self.session, known.read([self.session]))
            overseer.check(60)
        self.assertEqual(bool(row["question"]), bool(row["asked_at"]))
        return {
            "cockpit": row["question"] == QUESTION,
            "status": "needs-you" in status.report([(self.session, self.session)], status.reported(), NOW) and QUESTION in status.report([(self.session, self.session)], status.reported(), NOW),
            "overseer": "saved a question" in checked.getvalue(),
            "idle": not idle._rests(self.session, state.reported(), NOW),
        }

    def test_without_a_readable_conversation_the_question_stays_open(self):
        self.ask()
        self.typed(ASKED + 600, **HUMAN)
        self.allow(False)
        self.assertEqual(self.open_since(), ASKED)
        self.allow(True)
        self.path.unlink()
        self.assertEqual(self.open_since(), ASKED)

    def test_an_identity_that_names_another_folder_opens_no_conversation(self):
        self.ask()
        self.typed(ASKED + 600, **HUMAN)
        outside = self.root / "claude" / "outside.jsonl"
        self.path.rename(outside)
        record = state.as_saved()[("claude", "plum")] | {"id": "../../outside"}
        self.assertEqual(state.still_open({("claude", "plum"): record}), {("claude", "plum"): record})

    def test_the_task_of_a_session_is_found_without_its_conversation(self):
        self.ask()
        with mock.patch.object(OpenQuestions, "typed_after", side_effect=AssertionError("a conversation was opened")), mock.patch.object(register.claude, "_entries", return_value=[{"name": "orchard", "sessionId": "plum"}]):
            self.assertEqual(register.current("orchard"), "plum-7")

    def test_an_old_question_stays_open_and_its_answer_is_found_behind_a_long_turn(self):
        long_ago = ASKED - 30 * 86400
        filler = {"type": "assistant", "timestamp": datetime.fromtimestamp(ASKED, UTC).isoformat(), "message": {"content": [{"type": "text", "text": "x" * 1000}]}}
        with mock.patch.object(transcript, "TAIL_BYTES", 2000):
            self.ask(long_ago)
            self.typed(long_ago - 60, **HUMAN)
            self.write(*[filler] * 5)
            self.assertEqual(self.open_since(), long_ago)
            self.path.write_text("")
            self.typed(long_ago + 60, **HUMAN)
            self.write(*[filler] * 5)
            with mock.patch.object(state, "CONVERSATIONS", OpenQuestions()):
                self.assertIsNone(self.open_since())

    def test_a_message_in_the_second_of_the_question_does_not_close_it(self):
        self.ask()
        self.typed(ASKED + 0.9, **HUMAN)
        self.assertEqual(self.open_since(), ASKED)


if __name__ == "__main__":
    unittest.main()
