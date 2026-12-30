import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, cockpit, facts
from steer_it.session import Group, Session


class TrunLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "bin").mkdir()
        self.prompt = self.root / "prompt.md"
        self.prompt.write_text("water the trees")

    def told(self, prompt):
        with mock.patch.dict(os.environ, {"PATH": str(self.root / "bin")}), mock.patch.object(claude, "run_as_itself") as run:
            claude.open_here("plum", prompt)
        return list(run.call_args.args)

    def system(self, options):
        found = [option.removeprefix("--append-system-prompt=") for option in options if option.startswith("--append-system-prompt=")]
        return found[0].splitlines() if found else []

    def test_a_worker_is_told_to_use_trun_only_when_trun_is_on_path(self):
        for prompt in (None, str(self.prompt)):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.system(self.told(prompt)).count(claude.TRUN), 0)
        trun = self.root / "bin" / "trun"
        trun.write_text("#!/bin/sh\n")
        trun.chmod(0o755)
        for prompt in (None, str(self.prompt)):
            with self.subTest(prompt=prompt):
                options = self.told(prompt)
                self.assertEqual(self.system(options).count(claude.TRUN), 1)
                self.assertEqual(options[-1].endswith("water the trees"), prompt is not None)
        self.assertEqual(self.system(self.told(None)), [facts.NOTICE, facts.TO_THE_PERSON, claude.TRUN])

    def test_the_trun_line_names_the_claude_code_limit(self):
        self.assertIn("-a at most 590", claude.TRUN)
        self.assertIn("Bash tool timeout above it", claude.TRUN)
        self.assertNotIn("\n", claude.TRUN)


class OpenQuestion(unittest.TestCase):
    def test_a_question_is_read_only_after_the_yes_to_the_answers(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "projects" / "garden" / "tree.jsonl"
            saved.parent.mkdir(parents=True)
            asks = {"type": "assistant", "timestamp": "1970-01-01T00:00:40+00:00", "message": {"content": [{"type": "text", "text": "Shall I water the ferns?"}]}}
            peer = {"type": "user", "isMeta": True, "origin": {"kind": "peer"}, "message": {"content": "north"}}
            saved.write_text("".join(json.dumps(record) + "\n" for record in (asks, peer)))
            session = Session(tool="claude", id="tree", name="plum", folder=None, group=Group.WORKING, text="", since=None)
            for allowed, found in ((False, ("", None)), (True, ("Shall I water the ferns?", 40.0))):
                with self.subTest(allowed=allowed), mock.patch.object(claude, "_config", return_value=Path(folder)), mock.patch.object(claude.consent, "read_answers", return_value=allowed):
                    read = claude._with_question({"sessionId": "tree"}, session)
                    self.assertEqual((read.question, read.question_at), found)

    def test_a_prompt_without_an_answer_yet_closes_the_question_of_an_idle_session(self):
        asks = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Shall I water the ferns?"}]}}
        stopped = {"type": "user", "promptSource": "typed", "origin": {"kind": "human"}, "message": {"content": "north"}}
        for allowed, later, found in ((True, [], "Shall I water the ferns?"), (True, [stopped], ""), (False, [stopped], "Shall I water the ferns?")):
            with self.subTest(allowed=allowed, later=len(later)), tempfile.TemporaryDirectory() as folder:
                saved = Path(folder) / "projects" / "garden" / "tree.jsonl"
                saved.parent.mkdir(parents=True)
                saved.write_text("".join(json.dumps(record) + "\n" for record in (asks, *later)))
                yes = {"read_answers": mock.Mock(return_value=allowed), "read_sessions": mock.Mock(return_value=True)}
                with mock.patch.object(claude, "_config", return_value=Path(folder)), mock.patch.multiple(claude.consent, **yes):
                    read = claude._session({"sessionId": "tree", "pid": 1, "status": "idle", "name": "plum"}, {}, set())
                self.assertEqual(read.text, "Shall I water the ferns?")
                self.assertEqual(cockpit.asked(cockpit.Row(("claude", "tree"), 1, read, "garden", {}, [])), found)

    def test_a_password_that_a_sentence_names_shows_in_no_text_of_a_session(self):
        for answer in ("The password is:\nplum7shed", "The password is:\n\n```\nplum7shed\n```", "The password is: plum7shed", "The password is plum7shed"):
            for status in ("idle", "busy"):
                with self.subTest(answer=answer, status=status), tempfile.TemporaryDirectory() as folder:
                    self.assertIn("plum7shed", answer)
                    saved = Path(folder) / "projects" / "garden" / "tree.jsonl"
                    saved.parent.mkdir(parents=True)
                    saved.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}}) + "\n")
                    allowed = {"read_answers": mock.Mock(return_value=True), "read_sessions": mock.Mock(return_value=True)}
                    with mock.patch.object(claude, "_config", return_value=Path(folder)), mock.patch.multiple(claude.consent, **allowed):
                        read = claude._session({"sessionId": "tree", "pid": 1, "status": status, "name": "plum"}, {}, set())
                        said = claude._latest("tree").said
                    for place, shown in (("row", read.text), ("latest", "\n".join(said))):
                        with self.subTest(place=place):
                            self.assertNotIn("plum7shed", shown)
                            self.assertIn("***", shown)

    def test_a_secret_beside_a_question_never_leaves_the_answer(self):
        answers = {
            "on the next line": "I set the password:\nhunter2secret, shall I use it?",
            "after an empty line": "I set the password:\n\nhunter2secret, shall I use it?",
            "on the line before": "I set the password:\nhunter2secret\nShall I use it?",
            "on the same line": "Shall I use password=hunter2secret now?",
        }
        started = {"idle": [], "busy": [{"type": "user", "isMeta": True, "origin": {"kind": "peer"}, "message": {"content": "north"}}]}
        for place, answer in answers.items():
            for status, later in started.items():
                with self.subTest(place=place, status=status), tempfile.TemporaryDirectory() as folder:
                    saved = Path(folder) / "projects" / "garden" / "tree.jsonl"
                    saved.parent.mkdir(parents=True)
                    asks = {"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}}
                    saved.write_text("".join(json.dumps(record) + "\n" for record in (asks, *later)))
                    allowed = {"read_answers": mock.Mock(return_value=True), "read_sessions": mock.Mock(return_value=True)}
                    with mock.patch.object(claude, "_config", return_value=Path(folder)), mock.patch.multiple(claude.consent, **allowed):
                        read = claude._session({"sessionId": "tree", "pid": 1, "status": status, "name": "plum"}, {}, set())
                        said = "\n".join(claude._latest("tree").said)
                    self.assertTrue(read.question)
                    self.assertTrue(read.text)
                    self.assertNotIn("hunter2secret", f"{read.question} {read.text} {read.action}")
                    self.assertTrue(said)
                    self.assertNotIn("hunter2secret", said)


if __name__ == "__main__":
    unittest.main()
