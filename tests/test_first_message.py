import contextlib
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import codex, control, copilot, engine
from steer_it.session import SourceError

MESSAGE = "Fix the login page.\nThen tell me — what changed."
SAID = {"codex": f"{codex.APPROVES}\n", "copilot": f"steer: {copilot.DEFAULT_MODEL}\n"}
OUTSIDE = ("HERDR_ENV", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", engine.FROM_COCKPIT)


class FirstMessageInAHerdrTab(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        self.kept = self.root / "state" / "steer-it" / control.FIRST_MESSAGES
        environment = {name: value for name, value in os.environ.items() if name not in OUTSIDE} | {"HOME": str(self.root / "home"), "XDG_STATE_HOME": str(self.root / "state")}
        self.runs = {}
        for patch in (
            mock.patch.dict(os.environ, environment, clear=True),
            mock.patch.object(codex.wall, "around", return_value=["true"]),
            mock.patch.object(copilot, "_saved", return_value=[]),
            mock.patch.object(codex, "_limits", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for driver in (codex, copilot):
            patch = mock.patch.object(driver, "run_as_itself")
            self.runs[driver] = patch.start()
            self.addCleanup(patch.stop)

    def prompt(self):
        path = self.root / "message.txt"
        path.write_text(MESSAGE, encoding="utf-8")
        return path

    def open_tab(self, tool, prompt, **opened):
        with (
            mock.patch.object(control.herdr, "inside", return_value=True),
            mock.patch.object(control.herdr, "open_tab", **opened) as tab,
            contextlib.redirect_stdout(io.StringIO()) as said,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = control.start("plum" if tool == "copilot" else None, tool, None, prompt=str(prompt))
        return code, tab.call_args.args if tab.called else (), said.getvalue()

    def run_in_the_tab(self, tool, arguments):
        given = next(part.removeprefix("--prompt=") for part in arguments if part.startswith("--prompt="))
        with contextlib.redirect_stderr(io.StringIO()) as told:
            code = control.start("plum" if tool == "copilot" else None, tool, None, here=True, prompt=given)
        return code, told.getvalue()

    def test_the_tab_gives_the_message_after_the_cockpit_removed_its_file(self):
        for tool, driver in (("codex", codex), ("copilot", copilot)):
            with self.subTest(tool=tool):
                prompt = self.prompt()
                code, arguments, _ = self.open_tab(tool, prompt)
                self.assertEqual(code, 0)
                prompt.unlink()
                self.assertEqual(self.run_in_the_tab(tool, arguments), (0, SAID[tool]))
                self.assertTrue(self.runs[driver].call_args.args[-1].endswith(MESSAGE))

    def test_no_copy_of_the_message_stays_after_the_tab_read_it(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                _, arguments, _ = self.open_tab(tool, self.prompt())
                copies = list(self.kept.iterdir())
                self.assertEqual([oct(copy.stat().st_mode & 0o777) for copy in copies], ["0o600"])
                self.run_in_the_tab(tool, arguments)
                self.assertEqual(list(self.kept.iterdir()), [])

    def test_the_file_of_the_person_stays(self):
        prompt = self.prompt()
        _, arguments, _ = self.open_tab("codex", prompt)
        self.run_in_the_tab("codex", arguments)
        self.assertEqual(self.run_in_the_tab("codex", [f"--prompt={prompt}"]), (0, SAID["codex"]))
        self.assertEqual(prompt.read_text(encoding="utf-8"), MESSAGE)

    def test_no_copy_stays_when_the_tab_does_not_open(self):
        code, _, _ = self.open_tab("codex", self.prompt(), side_effect=SourceError("no herdr"))
        self.assertEqual(code, 1)
        self.assertEqual(list(self.kept.iterdir()), [])
        with self.assertRaises(PermissionError):
            self.open_tab("codex", self.prompt(), side_effect=PermissionError())
        self.assertEqual(list(self.kept.iterdir()), [])

    def test_the_message_stays_when_the_start_in_the_tab_is_refused(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                _, arguments, _ = self.open_tab(tool, self.prompt())
                with mock.patch.object(codex.wall, "around", side_effect=SourceError("bwrap is not on PATH")):
                    self.assertEqual(self.run_in_the_tab(tool, arguments), (1, "steer: bwrap is not on PATH\n"))
                self.assertEqual(self.run_in_the_tab(tool, arguments), (0, SAID[tool]))
                self.assertTrue(self.runs[codex if tool == "codex" else copilot].call_args.args[-1].endswith(MESSAGE))

    def test_a_copy_that_no_tab_read_goes_at_a_later_start(self):
        self.open_tab("codex", self.prompt())
        old = next(self.kept.iterdir())
        os.utime(old, (time.time() - control.FIRST_MESSAGE_KEPT - 1,) * 2)
        _, arguments, _ = self.open_tab("codex", self.prompt())
        self.assertFalse(old.exists())
        self.assertEqual(self.run_in_the_tab("codex", arguments), (0, SAID["codex"]))

    def test_a_copy_that_no_tab_read_goes_at_a_later_stop(self):
        self.open_tab("codex", self.prompt())
        old = next(self.kept.iterdir())
        control.reap()
        self.assertTrue(old.exists())
        os.utime(old, (time.time() - control.FIRST_MESSAGE_KEPT - 1,) * 2)
        control.reap()
        self.assertFalse(old.exists())

    def test_the_start_says_when_codex_itself_drops_the_message(self):
        self.assertIn(control.CODEX_DROPS, self.open_tab("codex", self.prompt())[2])
        self.assertNotIn(control.CODEX_DROPS, self.open_tab("copilot", self.prompt())[2])


if __name__ == "__main__":
    unittest.main()
