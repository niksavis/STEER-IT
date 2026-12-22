import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import lessons

ORCH_LINE = {
    "event": "add",
    "id": "0a1b2c3d",
    "time": "2026-12-01T10:00:00+00:00",
    "member": "plum",
    "what": "an old made-up lesson",
    "requirement": "a made-up requirement",
    "enforcement": "a made-up check",
    "record": "pear-1",
    "scope": "local",
}


class Lessons(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / lessons.MARKER).write_text("")
        (self.root / lessons.LOG).write_text(json.dumps(ORCH_LINE) + "\n")
        environment = mock.patch.dict(os.environ, {lessons.ROOT_ENV: folder.name, "ORCH_MEMBER": "fig"})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)

    def call(self, run, *arguments):
        printed, said = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
            code = run(*arguments)
        return code, printed.getvalue(), said.getvalue()

    def events(self):
        return [json.loads(line) for line in (self.root / lessons.LOG).read_text().splitlines()]

    def add(self, what="a new made-up lesson"):
        return self.call(lessons.add, what, "a made-up rule", "a made-up test", "pear-2", "basicly")

    def test_an_added_lesson_has_the_fields_of_an_orch_lesson_and_is_listed_first(self):
        code, printed, _ = self.add()
        self.assertEqual(code, 0)
        added = self.events()[-1]
        self.assertEqual(set(added), set(ORCH_LINE))
        self.assertEqual((added["member"], added["scope"], added["record"]), ("fig", "basicly", "pear-2"))
        self.assertEqual(printed, f"lesson {added['id']} added\n")
        _, shown, _ = self.call(lessons.show, [])
        self.assertTrue(shown.startswith(f"{added['id']} ("), shown)
        self.assertIn("0a1b2c3d (2026-12-01, plum, local, pear-1)\n  what: an old made-up lesson", shown)

    def test_words_filter_and_a_closed_lesson_is_not_listed(self):
        self.add()
        with (self.root / lessons.LOG).open("a") as log:
            log.write(json.dumps({"event": "close", "id": "0a1b2c3d", "time": "2026-12-02T10:00:00+00:00", "member": "plum", "change": "done"}) + "\n")
        _, shown, _ = self.call(lessons.show, [])
        self.assertNotIn("0a1b2c3d", shown)
        _, shown, _ = self.call(lessons.show, ["NEW", "rule"])
        self.assertIn("a new made-up lesson", shown)
        _, shown, _ = self.call(lessons.show, ["nothing-like-this"])
        self.assertEqual(shown, "No open lesson holds these words.\n")

    def test_a_codex_or_copilot_session_is_refused(self):
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with mock.patch.dict(os.environ, {variable: "t1"}):
                for run, arguments in ((lessons.show, ([],)), (lessons.add, ("w", "r", "e", "pear-2", "local"))):
                    code, printed, said = self.call(run, *arguments)
                    self.assertEqual(code, 1)
                    self.assertEqual(printed, "")
                    self.assertIn(lessons.NOT_IN_CODEX_OR_COPILOT, said)
        self.assertEqual(len(self.events()), 1)

    def test_a_person_in_a_terminal_adds_a_lesson_without_claude_code(self):
        with mock.patch.dict(os.environ):
            for variable in ("ORCH_MEMBER", "CLAUDE_CODE_SESSION_ID", "CLAUDECODE"):
                os.environ.pop(variable, None)
            with mock.patch.object(lessons.claude, "_entries", side_effect=AssertionError("asked Claude Code")):
                self.assertEqual(self.add()[0], 0)
            self.assertEqual(self.events()[-1]["member"], lessons.PERSON)
            for variable in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
                with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}), mock.patch.object(lessons.claude, "_entries", return_value=[]):
                    code, _, said = self.add()
                    self.assertEqual((code, len(self.events())), (1, 2))
                    self.assertIn("does not know the name of this session", said)

    def test_an_empty_list_names_no_words_that_nobody_gave(self):
        (self.root / lessons.LOG).unlink()
        self.assertEqual(self.call(lessons.show, [])[1], "No open lesson.\n")

    def test_a_secret_or_a_missing_text_writes_nothing(self):
        token = "ghp_" + "Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z5A"
        code, _, said = self.add(f"the token {token}")
        self.assertEqual(code, 1)
        self.assertIn("github-token", said)
        code, _, said = self.add(" ")
        self.assertEqual(code, 1)
        self.assertIn("--what TEXT", said)
        self.assertEqual(len(self.events()), 1)


if __name__ == "__main__":
    unittest.main()
