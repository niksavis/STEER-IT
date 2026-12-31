import contextlib
import io
import json
import os
import shlex
import sys
from unittest import mock

from steer_it import codex, control, copilot, herdr, tracker, wall
from tests.test_engine import wait_until
from tests.test_host_start import Started

OPEN_TAB = herdr.open_tab
CLOSED = json.dumps({"id": "cli:tab:create", "error": {"code": "server_not_running", "message": "no herdr server is running"}}, separators=(",", ":"))
MADE = json.dumps({"result": {"tab": {"tab_id": "w1:t2"}, "root_pane": {"pane_id": "w1:p2"}}})


class ClosedHerdr(Started):
    def setUp(self):
        super().setUp()
        self.log = self.root / "opened"
        self._program("steer", f'echo "$*|$STEER_IT_HOSTED" >> {shlex.quote(str(self.log))}\nexec sleep 600')
        self.here = []
        for patch in (
            mock.patch.object(sys, "argv", [str(self.bin / "steer"), "start"]),
            mock.patch.object(herdr, "open_tab", OPEN_TAB),
            *(mock.patch.object(tool, "check") for tool in (copilot, codex)),
            *(mock.patch.object(tool, "start", side_effect=lambda *given, _name=tool.__name__, **more: self.here.append(_name)) for tool in (copilot, codex)),
            mock.patch.object(wall, "refuse_linked_start"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for variable in tracker.AGENTS:
            os.environ.pop(variable, None)
        os.environ.update({"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p1", "HERDR_WORKSPACE_ID": "w1"})
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.workspace)
        self._herdr(CLOSED, 1)

    def _herdr(self, answer: str, code: int) -> None:
        self._program("herdr", f'echo "$*" >> {shlex.quote(str(self.root / "herdr-calls"))}\necho {shlex.quote(answer)} >&{2 if code else 1}\nexit {code}')

    def _start(self, name: str | None, tool: str, code: int = 0, **task: str | None) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said), mock.patch.object(sys, "stdin", io.StringIO()):
            self.assertEqual(control.start(name, tool, None, **task), code, said.getvalue())
        return said.getvalue()

    def _opened(self) -> list[str]:
        wait_until(lambda: self.log.exists() and self.log.read_text().endswith("\n"), "the start in the tab")
        return self.log.read_text().splitlines()

    def test_claude_starts_without_a_tab_and_no_herdr_tab_is_named(self):
        said = self._start("plum", "claude")
        self.assertNotIn("Herdr", said)
        self.assertIn("Open it: steer attach plum", said)

    def test_an_agent_gets_a_tab_of_steer_it_for_a_tool_that_needs_one(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        for name, tool, command in ((None, "codex", "start --tool codex"), ("fig", "copilot", "start fig --tool copilot")):
            with self.subTest(tool):
                self.log.unlink(missing_ok=True)
                said = self._start(name, tool)
                self.assertIn(f"{name or tool} opens in a tab of STEER-IT.", said)
                self.assertNotIn("Herdr", said)
                self.assertEqual(self._opened(), [f"{command}|1"])
        self.assertEqual(self.here, [])

    def test_the_tab_of_steer_it_gets_the_flag_that_ends_the_worktree(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        with mock.patch.object(control, "_ending_worktree", return_value=str(self.workspace)):
            self._start(None, "codex", ends_worktree=True)
        self.assertEqual(self._opened(), ["start --tool codex --ends-worktree|1"])

    def test_an_agent_without_a_tab_and_without_a_terminal_reads_the_command_for_the_person(self):
        os.environ["CLAUDECODE"] = "1"
        for name, tool, command in ((None, "codex", "steer start --tool codex"), ("fig", "copilot", "steer start fig --tool copilot")):
            with self.subTest(tool):
                said = self._start(name, tool, 1)
                self.assertIn(f"Ask the person to run in a terminal: {command}", said)
                self.assertNotIn("Herdr", said)
        self.assertEqual(self.here, [])

    def test_a_person_gets_the_tool_in_the_window_of_the_command(self):
        self.hosting.start(["/bin/sleep", "600"])
        self._start(None, "codex")
        self.assertEqual(self.here, ["steer_it.codex"])
        self.assertFalse(self.log.exists())

    def test_an_open_herdr_gets_its_tab_as_before(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        self._herdr(MADE, 0)
        self.assertIn("fig opens in a new Herdr tab.", self._start("fig", "copilot"))
        self._start("plum", "claude")
        calls = (self.root / "herdr-calls").read_text().splitlines()
        self.assertEqual([" ".join(call.split()[:2]) for call in calls], ["tab create", "pane run"] * 2)
        self.assertFalse(self.log.exists())

    def test_another_failure_of_herdr_names_the_command_that_opens_the_session(self):
        self._herdr("no space for a tab.", 1)
        said = self._start("plum", "claude")
        self.assertIn("plum runs, but its Herdr tab did not open: no space for a tab. Open it: steer attach plum", said)
        self.assertIn("no space for a tab. To open it in this window, run the same command again with --here", self._start("fig", "copilot", 1))
        self.assertEqual(self.here, [])

    def test_the_first_message_leaves_no_copy(self):
        message = self.root / "message.txt"
        message.write_text("water the trees")
        self._start(None, "codex", prompt=str(message))
        self.assertEqual(self.here, ["steer_it.codex"])
        self.assertEqual(list((self.state_home / "steer-it" / control.FIRST_MESSAGES).glob("*")), [])
