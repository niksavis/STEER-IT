import contextlib
import io
import json
import os
import shlex
import sys
from unittest import mock

from steer_it import claude, codex, control, copilot, engine, entries, herdr, json_answer, lifecycle, opening, seen, tab_name, tracker, up, up_tab, wall
from steer_it.session import Group, Kind, Session
from tests.test_engine import wait_until
from tests.test_host_start import BACKGROUND_ID, Started

OPEN_TAB = herdr.open_tab
CLOSED = json.dumps({"id": "cli:tab:create", "error": {"code": "server_not_running", "message": "no herdr server is running"}}, separators=(",", ":"))
MADE = json.dumps({"result": {"tab": {"tab_id": "w1:t2"}, "root_pane": {"pane_id": "w1:p2"}}})


class Closed(Started):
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


class ClosedHerdr(Closed):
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
                self.assertIn(f"{name or tab_name.of(self.workspace)} opens in a tab of STEER-IT.", said)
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
            self.assertIn(f"{tab_name.of(self.workspace)}{f' {number}' if number > 1 else ''} opens in a tab of STEER-IT.", self._start(None, "codex", prompt=str(message)))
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

    def test_a_codex_start_with_a_name_gives_the_tab_that_name_and_codex_none(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        self.assertIn("pear opens in a tab of STEER-IT.", self._start("pear", "codex"))
        self.assertEqual(self._opened(), ["start --tool codex|1"])
        self.assertEqual([window.name for window in self.hosting.windows() if window.key], ["pear"])

    def test_a_start_with_the_name_of_an_open_tab_of_any_tool_is_refused_with_a_free_name(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["CLAUDECODE"] = "1"
        self._start("fig", "copilot")
        self._start("pear", "codex")
        self._opened(2)
        for name, tool in (("fig", "codex"), ("pear", "codex"), ("pear", "copilot")):
            with self.subTest(name=name, tool=tool):
                self.assertIn(f"The name {name} is in use: an open session has it. Nothing was started. A free name: {name}-2.", self._start(name, tool, 1))
        self.assertEqual([window.name for window in self.hosting.windows() if window.key], ["fig", "pear"])
        self._start("fig-2", "codex")
        self.assertIn("A free name: fig-3.", self._start("fig", "codex", 1))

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

    def test_an_open_herdr_gets_the_tab_of_a_person_as_before(self):
        self.hosting.start(["/bin/sleep", "600"])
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
        self.assertIn("STEER-IT does not run with its tabs.", said)
        self.assertTrue(said.endswith(f"{self._command('steer', 'start', 'fig', '--tool', 'copilot')}\n"), said)
        self.assertEqual(self.here, [])

    def test_the_first_message_leaves_no_copy(self):
        message = self.root / "message.txt"
        message.write_text("water the trees")
        self._start(None, "codex", prompt=str(message))
        self.assertEqual(self.here, ["steer_it.codex"])
        self.assertEqual(list((self.state_home / "steer-it" / control.FIRST_MESSAGES).glob("*")), [])


class ByAnAgent(Closed):
    def setUp(self):
        super().setUp()
        os.environ["CLAUDECODE"] = "1"

    def _json(self, name: str | None, tool: str, code: int = 0, **more: object) -> dict:
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(io.StringIO()), mock.patch.object(sys, "stdin", io.StringIO()):
            self.assertEqual(json_answer.give("start", lambda: control.start(name, tool, None, **more)), code, said.getvalue())
        return json.loads(said.getvalue())

    def _keys(self) -> list[str]:
        return [window.key for window in self.hosting.windows() if window.key]

    def _in_a_terminal(self, below: str | None = "claude"):
        terminal = mock.Mock(wraps=io.StringIO(), isatty=mock.Mock(return_value=True))
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stdout(terminal))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(mock.patch.object(sys, "stdin", mock.Mock(isatty=mock.Mock(return_value=True))))
        stack.enter_context(mock.patch.object(seen, "vendor", side_effect=lambda pid: below if pid == os.getppid() else None))
        return stack

    def test_each_tool_opens_in_a_tab_of_steer_it_inside_and_outside_herdr_and_leaves_the_page_that_shows(self):
        self.hosting.start(["/bin/sleep", "600"])
        self._herdr(MADE, 0)
        shown = self.hosting.shown()
        for place in ("an open Herdr", "no Herdr"):
            if place == "no Herdr":
                herdr.inside.return_value = False
            for name, tool, key in (("fig", "copilot", "copilot:name:fig"), (None, "codex", opening.codex_key(self.workspace)), ("plum", "claude", f"claude:{BACKGROUND_ID}")):
                with self.subTest(place, tool=tool), self._in_a_terminal():
                    self.assertEqual(control.start(name, tool, None), 0)
                    self.assertEqual(self._keys(), [key])
                    self.assertEqual(self.hosting.shown(), shown)
                    for window in self.hosting.windows():
                        self.hosting.close(window.handle)
            (self.root / "agents.json").write_text("[]")
        self.assertEqual(self.here, [])
        self.assertFalse((self.root / "herdr-calls").exists())

    def test_the_json_answer_says_that_the_session_stands_in_a_tab_of_steer_it(self):
        self.hosting.start(["/bin/sleep", "600"])
        for name, tool in (("fig", "copilot"), (None, "codex"), ("plum", "claude")):
            with self.subTest(tool):
                answer = self._json(name, tool)
                self.assertEqual((answer["done"], answer["name"], answer["where"]), (True, name or tab_name.of(self.workspace), "steer-it-tab"))
        self.assertEqual(len(self._keys()), 3)

    def test_claude_starts_in_the_background_without_steer_it_and_the_answer_names_no_tab(self):
        self.assertNotIn("where", self._json("plum", "claude"))
        self.assertEqual(claude.names(), {"plum"})
        self.assertFalse(self.hosting.running())

    def test_codex_and_copilot_without_steer_it_start_nothing_also_in_a_terminal_and_in_an_open_herdr(self):
        self._herdr(MADE, 0)
        for name, tool in (("fig", "copilot"), (None, "codex")):
            with self.subTest(tool):
                with self._in_a_terminal():
                    self.assertEqual(control.start(name, tool, None), 1)
                answer = self._json(name, tool, 1)
                self.assertEqual((answer["done"], answer["refused"], answer["next"]), (False, "not-possible", "steer cockpit open"))
                self.assertIn("STEER-IT does not run with its tabs.", " ".join(answer["errors"]))
        self.assertEqual(self.here, [])
        self.assertFalse((self.root / "herdr-calls").exists())
        self.assertFalse(self.hosting.running())

    def test_other_folders_than_steer_it_start_no_codex_and_no_copilot_and_claude_in_the_background(self):
        self.hosting.start(["/bin/sleep", "600"])
        os.environ["COPILOT_HOME"] = str(self.root / "other")
        for name, tool in (("fig", "copilot"), (None, "codex")):
            with self.subTest(tool):
                answer = self._json(name, tool, 1)
                self.assertEqual(answer["next"], "only a person")
                self.assertIn("The running STEER-IT has another value of COPILOT_HOME than this session", " ".join(answer["errors"]))
                self.assertNotIn("steer up", " ".join(answer["errors"]))
        self.assertNotIn("where", self._json("plum", "claude"))
        self.assertEqual((self.here, self._keys(), claude.names()), ([], [], {"plum"}))

    def test_here_is_refused_for_an_agent_while_steer_it_runs(self):
        self.hosting.start(["/bin/sleep", "600"])
        for name, tool in (("fig", "copilot"), (None, "codex"), ("plum", "claude")):
            with self.subTest(tool):
                answer = self._json(name, tool, 1, here=True)
                self.assertEqual(answer["refused"], "wrong-use")
                self.assertIn("--here is for a person", " ".join(answer["errors"]))
        self.assertEqual((self.here, self._keys(), claude.names()), ([], [], set()))

    def test_claude_whose_tab_does_not_open_runs_and_the_text_says_how_to_open_it(self):
        self.hosting.start(["/bin/sleep", "600"])
        with mock.patch.object(engine.TmuxEngine, "open", side_effect=engine.EngineError("tmux new-window failed: no space")):
            said = self._start("plum", "claude")
        self.assertIn("plum runs, but its tab of STEER-IT did not open", said)
        self.assertIn("Open it: steer attach plum", said)
        self.assertNotIn("Nothing was started", said)
        self.assertEqual(claude.names(), {"plum"})

    def test_a_person_who_types_the_start_keeps_the_window(self):
        self.hosting.start(["/bin/sleep", "600"])
        del os.environ["CLAUDECODE"]
        herdr.inside.return_value = False
        with self._in_a_terminal():
            for name, tool in (("fig", "copilot"), (None, "codex"), ("plum", "claude")):
                self.assertEqual(control.start(name, tool, None), 0)
        self.assertEqual((self.here, self._keys(), claude.names()), (["steer_it.copilot", "steer_it.codex"], [], {"plum"}))

    def test_a_person_in_a_tab_of_a_steer_it_that_an_agent_opened_keeps_the_window(self):
        self.hosting.start(["/bin/sleep", "600"])
        self.assertTrue(opening.of_an_agent(self.hosting))
        herdr.inside.return_value = False
        with self._in_a_terminal(below=None):
            for more in ({}, {"here": True}):
                for name, tool in (("fig", "copilot"), (None, "codex")):
                    with self.subTest(tool, **more):
                        self.assertEqual(control.start(name, tool, None, **more), 0)
            self.assertEqual(control.start("plum", "claude", None), 0)
        self.assertEqual((self.here, self._keys(), claude.names()), (["steer_it.copilot", "steer_it.codex"] * 2, [], {"plum"}))

    def test_codex_and_copilot_count_as_agents_when_the_tool_above_cannot_be_seen(self):
        del os.environ["CLAUDECODE"]
        self.hosting.start(["/bin/sleep", "600"])
        for variable, tool, name in (("CODEX_THREAD_ID", "copilot", "fig"), ("COPILOT_AGENT_SESSION_ID", "codex", None)):
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "t-1"}), self._in_a_terminal(below=None):
                self.assertEqual(control.start(name, tool, None, here=True), 1)
                self.assertEqual(control.start(name, tool, None), 0)
        self.assertEqual((self.here, len(self._keys())), ([], 2))

    def test_an_agent_with_a_closed_input_starts_as_an_agent(self):
        with mock.patch.object(sys, "stdin", None), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(control.start("plum", "claude", None), 0)
            self.assertEqual(control.start("fig", "copilot", None), 1)
        self.assertIn("STEER-IT does not run with its tabs.", said.getvalue())
        self.assertEqual((claude.names(), self.here), ({"plum"}, []))

    def test_a_person_with_the_variable_of_an_agent_gets_the_herdr_tab_as_before_and_no_full_access(self):
        self._herdr(MADE, 0)
        with self._in_a_terminal(below=None):
            self.assertEqual(control.start("fig", "copilot", None), 0)
            self.assertEqual(control.start("fig", "copilot", control.FULL_ACCESS), 1)
        self.assertEqual((self.root / "herdr-calls").read_text().count("tab create"), 1)
        self.assertEqual(self.here, [])


class ItsWindow(Closed):
    def _row(self, tool: str, conversation: str, pid: int | None) -> Session:
        return Session(Group.IDLE, tool, "pear", "work", "", None, id=conversation, kind=Kind.WINDOW, pid=pid)

    def test_a_session_that_steer_it_started_says_that_it_runs_in_the_window_of_the_command(self):
        pid = self.stand_in.pid
        with lifecycle.book() as book:
            book.create(f"codex-p{pid}", pid=pid)
        entries.enter(*entries.add("fig", tool="copilot", folder=str(self.workspace), start={"home": str(self.root)}, conversation="c-1"))
        for row in (self._row("codex", "t-1", pid), self._row("copilot", "c-1", None)):
            with self.subTest(row.tool):
                said = opening.Opener(self.hosting).open(row, mock.Mock())
                self.assertIn("It runs in the window where steer start", said.why)
                self.assertNotIn("did not open", said.why)

    def test_a_session_that_steer_it_did_not_start_keeps_its_text(self):
        for row in (self._row("codex", "t-1", self.stand_in.pid), self._row("codex", "t-2", None), self._row("copilot", "c-2", None), self._row("claude", "s-1", self.stand_in.pid)):
            with self.subTest(row.tool, conversation=row.id):
                self.assertEqual(opening.why_not(row), opening.WHY_NOT[Kind.WINDOW])

    def test_an_entry_that_cannot_be_read_keeps_the_text(self):
        with mock.patch.object(entries, "every", side_effect=OSError("gone")), mock.patch.object(lifecycle, "book", side_effect=OSError("gone")):
            for row in (self._row("codex", "t-1", self.stand_in.pid), self._row("copilot", "c-1", None)):
                self.assertEqual(opening.why_not(row), opening.WHY_NOT[Kind.WINDOW])
