import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import control, copilot, privacy
from steer_it.session import Group, Session

AT = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
GONE = "Model 'gone-1' is not available. Available models: plum-1"
ASKED = ("user.message", {"content": "Reply ok."})
BEGAN = ("assistant.turn_start", {"turnId": "0"})
ENDED = ("assistant.turn_end", {"turnId": "0"})
ANSWERED = ("assistant.message", {"content": "Pruned."})


def failed(message=GONE, **more):
    return ("session.error", {"errorType": "query", "message": message} | more)


class CopilotModel(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.events = Path(folder.name) / "events.jsonl"

    def state(self, *events):
        self.events.write_text("".join(json.dumps({"type": kind, "timestamp": AT.isoformat(), "data": data} | dict(*more)) + os.linesep for kind, data, *more in events))
        return copilot._state(self.events)

    def test_a_missing_model_says_why_and_what_starts_copilot(self):
        for name, events in {
            "after the turn ended": (ASKED, BEGAN, ENDED, failed()),
            "before the turn began": (ASKED, failed()),
            "before the message was kept": (("session.start", {}), failed()),
            "then the window closed": (ASKED, BEGAN, ENDED, failed(), ("session.shutdown", {})),
        }.items():
            with self.subTest(name):
                group, text, since, fault, settled = self.state(*events)
                self.assertEqual((fault, settled), (text, False))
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
        self.assertNotIn(copilot.OTHER_MODEL, self.state(ASKED, failed("The model provider is unavailable (503)."))[1])
        for said in ("The model 'x' does not exist or you do not have access to it.", "Model x is not enabled for this account."):
            self.assertIn(copilot.OTHER_MODEL, self.state(ASKED, failed(said))[1])

    def test_an_error_that_does_not_end_the_turn_hides_nothing(self):
        waits = ("permission.requested", {"requestId": "1"})
        runs = ("tool.execution_start", {})
        for name, error in {
            "subagent": (*failed("Boom"), {"agentId": "a1"}),
            "hook": failed("Hook command timed out", errorType="hook"),
            "persistence": failed("The disk is full", errorType="persistence"),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.state(ASKED, BEGAN, waits, error)[:2], (Group.WAITING, "permission prompt"))
                self.assertEqual(self.state(ASKED, BEGAN, runs, error)[0], Group.UNKNOWN)
                self.assertEqual(self.state(ASKED, BEGAN, ANSWERED, ENDED, error)[:2], (Group.IDLE, "Pruned."))
                self.assertEqual(self.state(ASKED, BEGAN, ANSWERED, ENDED, error)[3], "")

    def test_the_advice_goes_when_the_person_chose_another_model(self):
        self.assertEqual(self.state(ASKED, failed(), ("session.model_change", {"newModel": "plum-1"}))[:2], (Group.IDLE, ""))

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

    def test_a_start_on_the_default_model_names_the_option_for_another_model(self):
        for inside in (True, False):
            with self.subTest(inside=inside):
                self.assertIn("--model auto", self.said(None, inside))
                self.assertNotIn("--model auto", self.said("auto", inside))


    def test_a_shared_terminal_shows_neither_the_error_nor_the_last_action(self):
        for tool in ("codex", "copilot"):
            session = Session(Group.IDLE, tool, "pear", "", "secret-1", None, id="pear", action="secret-2", fault="secret-3")
            with self.subTest(tool), mock.patch.dict(os.environ, {"HERDR_ENV": "1"}), mock.patch("sys.stdout.isatty", return_value=True):
                shown = privacy.seen(session)
                self.assertEqual((shown.text, shown.action, shown.fault), ("", "", ""))


if __name__ == "__main__":
    unittest.main()
