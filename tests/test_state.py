import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import cli, facts, state

IDENTITIES = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")


class Save(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        kept = {name: value for name, value in os.environ.items() if name not in IDENTITIES}
        environment = mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.root = Path(folder.name) / "steerly"

    def save(self, code=0, the_state="working", session=None, **texts):
        texts = {"item": "", "now": "", "next": "", "waiting": "", **texts}
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(state.save(the_state, session=session, **texts), code, errors.getvalue())
        return output.getvalue() + errors.getvalue()

    def test_a_claude_session_saves_its_state_in_the_steerly_state_folder(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "0a1b-2c3d"}):
            self.save(item="steerly-51ij3", now="building", next="push", waiting="a decision")
        saved = self.root / "states" / "claude-0a1b-2c3d.json"
        record = json.loads(saved.read_text())
        self.assertEqual(
            {key: record[key] for key in ("tool", "id", "state", "item", "now", "next", "waiting")},
            {"tool": "claude", "id": "0a1b-2c3d", "state": "working", "item": "steerly-51ij3", "now": "building", "next": "push", "waiting": "a decision"},
        )
        self.assertIsInstance(record["at"], int)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

    def test_a_codex_or_copilot_session_saves_in_its_own_store(self):
        for variable, store in (("CODEX_THREAD_ID", facts.FROM_CODEX), ("COPILOT_AGENT_SESSION_ID", facts.FROM_COPILOT)):
            with self.subTest(variable=variable), mock.patch.dict(os.environ, {variable: "t1", "CLAUDE_CODE_SESSION_ID": "outer"}):
                self.save(the_state="idle")
                self.assertTrue(any((self.root / store / "states").glob("*-t1.json")))

    def test_a_later_save_replaces_the_state_of_the_same_session(self):
        self.save(session="plum")
        self.save(the_state="needs-you", session="plum")
        self.assertEqual(json.loads((self.root / "states" / "claude-plum.json").read_text())["state"], "needs-you")

    def test_wrong_input_is_refused_by_name(self):
        self.assertIn("no session id", self.save(code=1))
        self.assertIn("is not one of", self.save(code=1, the_state="busy", session="plum"))
        self.assertIn("--now needs one line", self.save(code=1, session="plum", now="x" * 201))
        self.assertIn("--waiting needs one line", self.save(code=1, session="plum", waiting="a\nb"))
        self.assertIn("session id", self.save(code=1, session="../up"))
        self.assertFalse((self.root / "states").exists())


class Keep(Save):
    def read(self, session="plum"):
        return json.loads((self.root / "states" / f"claude-{session}.json").read_text())

    def test_without_a_state_each_value_that_the_call_does_not_name_stays(self):
        self.save(session="plum", item="plum-1", now="building", next="push", waiting="a key")
        self.save(the_state=None, session="plum", item=None, now="testing", next=None, waiting="", last="checks green")
        self.save(the_state=None, session="plum", item=None, now=None, next="merge", waiting=None)
        found = self.read()
        self.assertEqual(
            {key: found[key] for key in ("state", "item", "now", "next", "waiting", "last", "last_ok")},
            {"state": "working", "item": "plum-1", "now": "testing", "next": "merge", "waiting": "", "last": "checks green", "last_ok": True},
        )

    def test_with_a_state_the_four_texts_are_replaced_and_the_last_result_stays(self):
        self.save(session="plum", item="plum-1", now="building", last="checks red", failed=True)
        self.save(the_state="idle", session="plum", item="plum-2", now=None, next=None, waiting=None)
        found = self.read()
        self.assertEqual([found[key] for key in ("state", "item", "now", "last", "last_ok")], ["idle", "plum-2", "", "checks red", False])

    def test_a_first_call_without_a_state_saves_the_values(self):
        self.save(the_state=None, session="plum", last="checks green")
        self.assertEqual((self.read()["state"], self.read()["last"]), ("", "checks green"))
        self.assertIn(("claude", "plum"), state.reported())

    def test_a_refusal_stays_until_the_next_state_or_a_result_that_is_ok(self):
        for later, left in (({"the_state": "working"}, ""), ({"the_state": None, "last": "green"}, ""), ({"the_state": None, "last": "red", "failed": True}, "hook refused"), ({"the_state": None, "now": "x"}, "hook refused")):
            with self.subTest(later=later):
                self.save(the_state=None, session="plum", refusal="hook refused")
                self.save(session="plum", **later)
                self.assertEqual(self.read()["refusal"], left)

    def test_the_time_of_the_state_changes_only_with_a_state(self):
        with mock.patch.object(state.time, "time", return_value=1000):
            self.save(session="plum")
        with mock.patch.object(state.time, "time", return_value=2000):
            self.save(the_state=None, session="plum", now="x")
        self.assertEqual((self.read()["state_at"], self.read()["at"]), (1000, 2000))

    def test_a_file_from_before_the_state_time_keeps_its_age(self):
        (self.root / "states").mkdir(parents=True)
        (self.root / "states" / "claude-plum.json").write_text('{"tool": "claude", "id": "plum", "state": "working", "at": 1000}')
        self.save(the_state=None, session="plum", last="done")
        self.assertEqual((self.read()["state"], self.read()["state_at"]), ("working", 1000))

    def test_the_command_passes_each_flag(self):
        for flags, expected in (
            (["--last", "checks green"], {"state": "", "last": "checks green", "last_ok": True}),
            (["--last", "checks red", "--failed", "--refusal", "the hook"], {"last": "checks red", "last_ok": False, "refusal": "the hook"}),
            (["--state", "idle", "--now", "x"], {"state": "idle", "now": "x", "refusal": "", "last": "checks red"}),
        ):
            with mock.patch("sys.argv", ["steerly", "state", "set", "--session", "plum", *flags]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(), 0)
            self.assertEqual({key: self.read()[key] for key in expected}, expected)

    def test_a_damaged_file_is_replaced_and_wrong_new_input_is_refused(self):
        (self.root / "states").mkdir(parents=True)
        for text in ("{", "[]"):
            (self.root / "states" / "claude-plum.json").write_text(text)
            self.save(the_state=None, session="plum", now="x")
            self.assertEqual(self.read()["now"], "x")
        self.assertIn("--failed needs --last", self.save(code=1, session="plum", failed=True))
        self.assertIn("--last needs one line", self.save(code=1, session="plum", last="a\nb"))
        self.assertIn("--refusal needs one line", self.save(code=1, session="plum", refusal="x" * 201))
        self.assertIn("give at least one", self.save(code=1, the_state=None, session="plum", item=None, now=None, next=None, waiting=None))


if __name__ == "__main__":
    unittest.main()
