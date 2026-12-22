import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import control, copilot
from steer_it.session import Group

AT = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
GONE = "Model 'gone-1' is not available. Available models: plum-1"
ASKED = ("user.message", {"content": "Reply ok."})
BEGAN = ("assistant.turn_start", {"turnId": "0"})
ENDED = ("assistant.turn_end", {"turnId": "0"})
ANSWERED = ("assistant.message", {"content": "Pruned."})


def failed(message=GONE, **more):
    return ("session.error", {"errorType": "query", "message": message, **more})


class CopilotModel(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.events = Path(folder.name) / "events.jsonl"

    def state(self, *events):
        self.events.write_text("".join(json.dumps({"type": kind, "timestamp": AT.isoformat(), "data": data}) + os.linesep for kind, data in events))
        return copilot._state(self.events)

    def test_a_missing_model_says_why_and_what_starts_copilot(self):
        for name, events in {
            "after the turn ended": (ASKED, BEGAN, ENDED, failed()),
            "before the turn began": (ASKED, failed()),
            "before the message was kept": (("session.start", {}), failed()),
            "then the window closed": (ASKED, BEGAN, ENDED, failed(), ("session.shutdown", {})),
        }.items():
            with self.subTest(name):
                group, text, since = self.state(*events)
                self.assertEqual((group, since), (Group.IDLE, AT.timestamp()))
                self.assertEqual(text, f"{GONE} {copilot.OTHER_MODEL}")
                self.assertIn("--model auto", text)

    def test_the_answer_of_a_provider_without_the_model_names_the_option(self):
        said = "Model 'gone-1' not found on provider at http://127.0.0.1:1/v1 (HTTP 404)."
        text = self.state(ASKED, BEGAN, ENDED, failed(said + "\n  Check that the model is available on your provider.", providerErrorCode="model_not_found"))[1]
        self.assertEqual(text, f"{said} {copilot.OTHER_MODEL}")

    def test_another_error_is_shown_without_the_model_option(self):
        self.assertEqual(self.state(ASKED, BEGAN, failed("You have no quota left."))[:2], (Group.IDLE, "You have no quota left."))
        self.assertEqual(self.state(ASKED, BEGAN, failed(None))[1], "Copilot stopped with an error.")

    def test_an_older_error_is_not_shown_again(self):
        self.assertEqual(self.state(ASKED, failed(), ASKED, BEGAN)[0], Group.UNKNOWN)
        self.assertEqual(self.state(ASKED, failed(), ASKED, BEGAN, ANSWERED, ENDED)[1], "Pruned.")
        self.assertEqual(self.state(ASKED, failed(), ASKED, BEGAN, ENDED)[1], "")
        self.assertEqual(self.state(ASKED, failed(), ("session.resume", {}))[1], "")


class CopilotStart(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / ".steer-it").mkdir()
        (Path(folder.name) / ".steer-it" / "workspace.toml").write_text("")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}),
            mock.patch.object(copilot, "_saved", return_value=[]),
            mock.patch.object(copilot, "_hidden_from_copilot", return_value=["copilot"]),
            mock.patch.object(copilot, "run_as_itself"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def said(self, model, inside):
        with (
            mock.patch.object(control.herdr, "inside", return_value=inside),
            mock.patch.object(control.herdr, "open_tab"),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(control.start("plum", "copilot", None, model=model), 0)
        return out.getvalue() + err.getvalue()

    def test_a_start_on_the_default_model_names_the_option_that_always_starts(self):
        for inside in (True, False):
            with self.subTest(inside=inside):
                self.assertIn("--model auto", self.said(None, inside))
                self.assertNotIn("--model auto", self.said("auto", inside))


if __name__ == "__main__":
    unittest.main()
