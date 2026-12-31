import contextlib
import io
import json
import os
import shlex
import sys
from unittest import mock

from steer_it import codex, control, copilot, engine, herdr, json_answer, opening, tracker, up, up_tab, wall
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

    def _start(self, name: str | None, tool: str, code: int = 0, sandbox: str | None = None, **task: str | None) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said), mock.patch.object(sys, "stdin", io.StringIO()):
            self.assertEqual(control.start(name, tool, sandbox, **task), code, said.getvalue())
        return said.getvalue()

    def _opened(self, count: int = 1) -> list[str]:
        wait_until(lambda: self.log.exists() and self.log.read_text().count("\n") >= count, "the start in the tab")
        return self.log.read_text().splitlines()

    def _command(self, *words: str) -> str:
        return f"Ask the person to run in a terminal: cd {shlex.quote(os.getcwd())} && {shlex.join(words)}"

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
        message = self.root / "first message.txt"
        message.write_text("water the trees")
        for name, tool, words in ((None, "codex", ("steer", "start")), ("fig", "copilot", ("steer", "start", "fig"))):
            with self.subTest(tool):
                said = self._start(name, tool, 1)
                self.assertTrue(said.endswith(f"{self._command(*words, '--tool', tool)}\n"), said)
                self.assertNotIn("Herdr", said)
                said = self._start(name, tool, 1, sandbox="read-only", prompt=str(message), model="m1")
                self.assertTrue(said.endswith(f"{self._command(*words, '--tool', tool, f'--prompt={message}', '--model=m1', '--sandbox=read-only')}\n"), said)
        self.assertEqual(self.here, [])

    def test_the_command_for_the_person_names_no_copy_of_a_saved_first_message(self):
        os.environ["CLAUDECODE"] = "1"
        with mock.patch.object(control, "filled", side_effect=lambda tool, given: (tool, {**given, "prompt": control._keep("water the trees")})):
            said = self._start("fig", "copilot", 1)
        self.assertTrue(said.endswith(f"{self._command('steer', 'start', 'fig', '--tool', 'copilot')}\n"), said)

    def test_the_command_for_the_person_keeps_the_choice_to_use_nothing_saved(self):
        os.environ["CLAUDECODE"] = "1"
        command = f"{self._command('steer', 'start', '--tool', 'codex', '--role=overseer', '--unsaved')}\n"
        self.assertTrue((said := self._start("Boss", "codex", 1, role="overseer", unsaved=True)).endswith(command), said)
        self._herdr("no space for a tab.", 1)
        self.assertTrue((said := self._start("Boss", "codex", 1, role="overseer", unsaved=True)).endswith(command), said)

    def test_a_tab_of_steer_it_that_does_not_open_names_the_command(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        message = self.root / "message.txt"
        message.write_text("water the trees")
        with mock.patch.object(engine.TmuxEngine, "open", side_effect=engine.EngineError("tmux new-window failed: no space")):
            for name, tool, words in ((None, "codex", ()), ("fig", "copilot", ("fig",))):
                with self.subTest(tool):
                    said = self._start(name, tool, 1, prompt=str(message))
                    self.assertIn("tmux new-window failed: no space. Look first if STEER-IT shows a new tab for it.", said)
                    self.assertTrue(said.endswith(f"{self._command('steer', 'start', *words, '--tool', tool, f'--prompt={message}')}\n"), said)
        self.assertEqual(list((self.state_home / "steer-it" / control.FIRST_MESSAGES).glob("*")), [])

    def test_each_codex_start_of_an_agent_in_one_folder_gets_a_tab_of_its_own(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        message = self.root / "message.txt"
        for number in (1, 2, 3):
            message.write_text(f"tree {number}")
            self.assertIn("codex opens in a tab of STEER-IT.", self._start(None, "codex", prompt=str(message)))
            self._opened(number)
        key = opening.codex_key(self.workspace)
        self.assertEqual([window.key for window in self.hosting.windows() if window.key], [key, f"{key[:-1]}.2:", f"{key[:-1]}.3:"])
        first, second, third = (window for window in self.hosting.windows() if window.key)
        tabs = up_tab.Tabs(self.hosting)
        self.hosting.close(first.handle)
        self.hosting.close(third.handle)
        self.assertTrue(tabs.by_hand(self.workspace))
        self.hosting.close(second.handle)
        self.assertFalse(tabs.by_hand(self.workspace))
        kept = (self.state_home / "steer-it" / control.FIRST_MESSAGES).glob("*")
        self.assertEqual(sorted(one.read_text() for one in kept), ["tree 1", "tree 2", "tree 3"])

    def test_a_second_start_with_the_same_name_fails_and_says_that_nothing_started(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        self._start("fig", "copilot")
        self._opened()
        self.assertIn("fig has a tab of STEER-IT already. Nothing was started. Give the new session another name", self._start("fig", "copilot", 1))
        self.assertEqual(len(self._opened()), 1)

    def test_the_json_answer_holds_the_name_of_the_session_in_the_tab(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(json_answer.give("start", lambda: control.start("fig", "copilot", None)), 0)
        answer = json.loads(said.getvalue())
        self.assertEqual((answer["done"], answer["name"], answer["id"]), (True, "fig", None))

    def test_steer_up_still_needs_the_open_herdr(self):
        self.hosting.start(["/bin/sleep", "600"])
        file = self.workspace / "steer-it.toml"
        file.write_text("".join(f'[[session]]\nname = "{name}"\ntool = "{tool}"\n' for name, tool in (("fig", "copilot"), ("pear", "codex"))))
        for tool in (copilot, codex):
            patch = mock.patch.object(tool, "available")
            patch.start()
            self.addCleanup(patch.stop)
        calls = self.root / "herdr-calls"
        for variable in ("", "CLAUDECODE"):
            for answer in (CLOSED, "no space for a tab."):
                with self.subTest(variable or "a person", answer=answer), contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
                    if variable:
                        os.environ[variable] = "1"
                    self._herdr(answer, 1)
                    calls.unlink(missing_ok=True)
                    self.assertEqual(up.run(str(file)), 1)
                    self.assertEqual(sum(call.startswith("tab create") for call in calls.read_text().splitlines()), 2)
                    for name in ("fig", "pear"):
                        self.assertIn(f"{name} was not started.", said.getvalue())
                    self.assertNotIn("--here", said.getvalue())
                    self.assertNotIn("Ask the person", said.getvalue())
        self.assertEqual(self.here, [])
        self.assertFalse(self.log.exists())
        self.assertEqual(len(self.hosting.windows()), 0)

    def test_a_person_gets_the_tool_in_the_window_of_the_command(self):
        self.hosting.start(["/bin/sleep", "600"])
        self._start(None, "codex")
        self.assertEqual(self.here, ["steer_it.codex"])
        self.assertFalse(self.log.exists())

    def test_a_person_gets_codex_from_the_saved_choices_of_a_role_with_a_name(self):
        with mock.patch.object(control, "filled", side_effect=lambda tool, given: ("codex", given)):
            self._start("Boss", None, role="overseer")
        self._start("Boss", "codex", role="overseer", save=True)
        self.assertEqual(self.here, ["steer_it.codex"] * 2)
        self.assertEqual([call.args[0] for call in codex.start.call_args_list], [None, None])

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
        os.environ["CLAUDECODE"] = "1"
        said = self._start("fig", "copilot", 1)
        self.assertTrue(said.endswith(f"no space for a tab. {self._command('steer', 'start', 'fig', '--tool', 'copilot')}\n"), said)
        self.assertEqual(self.here, [])

    def test_the_first_message_leaves_no_copy(self):
        message = self.root / "message.txt"
        message.write_text("water the trees")
        self._start(None, "codex", prompt=str(message))
        self.assertEqual(self.here, ["steer_it.codex"])
        self.assertEqual(list((self.state_home / "steer-it" / control.FIRST_MESSAGES).glob("*")), [])
