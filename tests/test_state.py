import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import facts, state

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


if __name__ == "__main__":
    unittest.main()
