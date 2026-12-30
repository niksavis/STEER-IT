import contextlib
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from collections import Counter
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, control, copilot, engine, entries, herdr, kept_tabs, opening, role, tracker, up, up_tab, wall
from steer_it.session import Group, Session
from tests.test_engine import wait_until
from tests.test_host_start import BACKGROUND_ID, Started

TOOLS = ("claude", "codex", "copilot")
NAMES = {"claude": "plum", "codex": "pear", "copilot": "fig"}
KEYS = {"claude": "claude:name:plum", "codex": "codex:entry:pear", "copilot": "copilot:name:fig"}


class UpTab(Started):
    def setUp(self):
        super().setUp()
        self.log = self.root / "opened"
        self._program(
            "steer",
            f'echo "$*|$PWD|$STEER_IT_HOSTED|$STEER_IT_FROM_COCKPIT" >> {shlex.quote(str(self.log))}\n'
            f'for a in "$@"; do case "$a" in --prompt=*) /bin/cat "${{a#--prompt=}}" >> {shlex.quote(str(self.root / "message"))} ;; esac; done\n'
            "exec sleep 600",
        )
        self.states: dict[str, str] = {}
        patches = (
            mock.patch.object(sys, "argv", [str(self.bin / "steer"), "up"]),
            mock.patch.object(herdr, "inside", return_value=False),
            mock.patch.object(copilot, "state_of", side_effect=lambda name: self.states.get(name, "new")),
            mock.patch.object(codex, "runs_in", return_value=False),
            *(mock.patch.object(tool, check) for tool in (copilot, codex) for check in ("available", "check")),
            mock.patch.object(wall, "refuse_linked_start"),
            mock.patch.object(control, "reap"),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        for variable in tracker.AGENTS:
            os.environ.pop(variable, None)
        self.file = self.workspace / "steer-it.toml"

    def _open_steer_it(self) -> engine.Handle:
        self.hosting.start(["/bin/sleep", "600"])
        return engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))

    def _write(self, *tools: str, more: str = "") -> None:
        self.file.write_text("".join(f'[[session]]\nname = "{NAMES[tool]}"\ntool = "{tool}"\nfolder = "orchard"\n{more}' for tool in tools))

    def _up(self, code: int = 0) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            self.assertEqual(up.run(str(self.file)), code, said.getvalue())
        return said.getvalue()

    def _keys(self) -> Counter[str]:
        return Counter(re.sub("(?<=^codex:entry:)[0-9a-f]{12}:", "", window.key) for window in self.hosting.windows())

    def _opened(self, count: int) -> list[str]:
        read = lambda: self.log.read_text().splitlines() if self.log.exists() else []
        wait_until(lambda: len(read()) >= count, f"{count} starts")
        return read()

    def test_each_entry_opens_in_a_tab_with_the_start_command_of_its_tool(self):
        self._open_steer_it()
        self._write(*TOOLS)
        said = self._up()
        self.assertEqual(self._keys(), Counter(KEYS.values()))
        place = f"{self.workspace / 'orchard'}|1|"
        self.assertEqual(sorted(self._opened(3)), sorted((f"start plum --tool claude|{place}", f"start --tool codex|{place}", f"start fig --tool copilot|{place}")))
        for name in NAMES.values():
            self.assertIn(f"{name} opens in a tab of STEER-IT.", said)

    def test_a_second_run_before_a_tool_shows_itself_opens_no_second_tab(self):
        self._open_steer_it()
        self._write(*TOOLS)
        self._up()
        said = self._up()
        self.assertEqual(self._keys(), Counter(KEYS.values()))
        for name in NAMES.values():
            self.assertIn(f"{name} has a tab of STEER-IT already.", said)

    def test_a_tab_that_another_run_opened_after_the_look_is_not_opened_twice(self):
        self._open_steer_it()
        self._write(*TOOLS)
        self._up()
        with mock.patch.object(up_tab.Tabs, "has", return_value=False):
            said = self._up()
        self.assertEqual(self._keys(), Counter(KEYS.values()))
        self.assertEqual(said.count("has a tab of STEER-IT already."), 3)

    def test_entries_open_when_no_terminal_shows_the_cockpit_or_its_process_ended(self):
        cockpit = self._open_steer_it()
        self._attach_client()
        self.assertTrue(self.hosting.attached())
        self._engine("detach-client", "-s", "=steer-it")
        wait_until(lambda: not self.hosting.attached(), "no client")
        self._write("codex", "claude")
        self._up()
        self.assertEqual(self._keys(), Counter((KEYS["codex"], KEYS["claude"])))
        os.kill(int(self._engine("display-message", "-p", "-t", f"{cockpit}.0", "#{pane_pid}")), signal.SIGKILL)
        wait_until(lambda: not self.hosting.cockpit_alive(), "the end of the cockpit process")
        self._write(*TOOLS)
        self._up()
        self.assertEqual(self._keys(), Counter(KEYS.values()))

    def test_without_steer_it_codex_and_copilot_are_refused_and_claude_starts_in_the_background(self):
        self._write(*TOOLS)
        said = self._up(code=1)
        self.assertFalse(self.hosting.running())
        self.assertFalse(self.log.exists())
        for command in ("steer start --tool codex", "steer start fig --tool copilot"):
            self.assertRegex(said, f"STEER-IT is not open with tabs. Run steer in a terminal first, .*{command}")
        self.assertEqual(claude.names(), {"plum"})

    def test_with_other_settings_folders_than_steer_it_no_tab_opens_and_claude_starts_with_the_folders_of_the_caller(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("CODEX_HOME", None)
            self._open_steer_it()
        self._write(*TOOLS)
        for name in ("CLAUDE_CONFIG_DIR", "XDG_STATE_HOME", "CODEX_HOME", "COPILOT_HOME", "HOME"):
            with self.subTest(name), mock.patch.dict(os.environ, {name: str(self.root / "other")}):
                tabs, why_not = up_tab.of_steer_it()
                self.assertIsNone(tabs)
                self.assertIn(f"another value of {name} than this terminal", why_not)
        with mock.patch.dict(os.environ):
            del os.environ["CLAUDE_CONFIG_DIR"]
            self.assertIsNone(up_tab.of_steer_it()[0])
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.root / "other")}):
            said = self._up(code=1)
        self.assertEqual(self._keys(), Counter())
        self.assertEqual(claude.names(), {"plum"})
        self.assertIn("than this terminal, so steer up opens nothing in its tabs. Run steer up in a tab of STEER-IT to use the value there. Claude Code sessions start in the background.", said)
        for command in ("steer start --tool codex", "steer start fig --tool copilot"):
            self.assertRegex(said, f"needs a tab. The running STEER-IT has another value of CODEX_HOME .*{command}")
        self._up()
        self.assertEqual(self._keys()[KEYS["codex"]], 1)

    def test_a_folder_that_other_users_can_reach_starts_claude_in_the_background_as_before(self):
        self._write(*TOOLS)
        open_to_all = self.root / "temp" / f"steer-it-{os.getuid()}"
        open_to_all.mkdir(parents=True)
        open_to_all.chmod(0o755)
        with mock.patch.dict(os.environ), mock.patch.object(engine.tempfile, "gettempdir", return_value=str(self.root / "temp")):
            del os.environ["XDG_RUNTIME_DIR"]
            said = self._up(code=1)
        self.assertEqual(claude.names(), {"plum"})
        self.assertIn("STEER-IT cannot open here, because", said)
        self.assertIn("steer start --tool codex", said)

    def test_a_server_that_does_not_answer_stops_no_start_that_needs_no_tab_of_it(self):
        self._open_steer_it()
        self._write(*TOOLS)
        silent = mock.patch.object(engine.TmuxEngine, "running", side_effect=subprocess.TimeoutExpired(["tmux", "secret-place"], 5))
        with silent:
            said = self._up(code=1)
        self.assertEqual(claude.names(), {"plum"})
        self.assertIn("The tabs of STEER-IT did not answer: tmux gave no answer in", said)
        self.assertNotIn("secret-place", said)
        herdr.inside.return_value = True
        with silent, mock.patch.object(herdr, "find", return_value=True), mock.patch.object(herdr, "open_tab") as opened:
            self.assertNotIn("did not answer", self._up())
        self.assertEqual({call.args[0] for call in opened.call_args_list}, {"pear", "fig"})

    def test_two_codex_entries_with_one_name_in_two_folders_open_both(self):
        self._open_steer_it()
        (self.workspace / "meadow").mkdir()
        self._write("codex")
        self._up()
        self.file.write_text('[[session]]\nname = "pear"\ntool = "codex"\nfolder = "meadow"\n')
        self._up()
        self.assertIn("pear has a tab of STEER-IT already.", self._up())
        self.assertEqual(self._keys(), Counter({KEYS["codex"]: 2}))
        self.assertEqual({line.split("|")[1] for line in self._opened(2)}, {str(self.workspace / place) for place in ("orchard", "meadow")})

    def _keep(self, *tabs: dict[str, str], running: str = "") -> None:
        kept_tabs.place().parent.mkdir(parents=True, exist_ok=True)
        kept_tabs.place().write_text(json.dumps({"engine": running, "tabs": [{"id": "0199", "place": str(self.workspace / "orchard"), **tab} for tab in tabs]}))

    def test_after_a_restart_an_entry_whose_tab_comes_back_is_not_started(self):
        kept = [{"tool": tool, "name": name, "key": up_tab.key(name, tool, self.workspace / "orchard")} for tool, name in NAMES.items()]
        self._write(*TOOLS)
        self._keep(*kept)
        said = self._up()
        self._open_steer_it()
        said += self._up()
        self._keep(*kept, running=kept_tabs.identity(self.hosting))
        said += self._up()
        self.assertEqual(self._keys(), Counter())
        self.assertFalse(self.log.exists())
        self.assertEqual(claude.names(), set())
        for name in NAMES.values():
            self.assertEqual(said.count(f"{name} is not started: its tab {name} comes back"), 3, said)

    def test_a_running_claude_session_whose_tab_comes_back_gets_no_second_tab(self):
        self._open_steer_it()
        self._list_the_new_session("plum")
        self._write("claude")
        self._keep({"tool": "claude", "name": "plum", "id": BACKGROUND_ID})
        self.assertIn("its tab plum comes back", self._up())
        self.assertEqual(self._keys(), Counter())

    def test_a_kept_tab_that_does_not_come_back_stops_no_start(self):
        self._open_steer_it()
        self._write(*TOOLS)
        now, meadow = kept_tabs.identity(self.hosting), str(self.workspace / "meadow")
        shown = [{"tool": tool, "name": name, "handle": "@99"} for tool, name in NAMES.items()]
        others = [{"tool": "claude", "name": "fig"}, {"tool": "codex", "name": "pear", "place": meadow}, {"tool": "copilot", "name": "plum"}]
        others.append({"tool": "codex", "name": "lime", "key": up_tab.key("lime", "codex", self.workspace / "orchard")})
        empty = [{"tool": tool, "name": name, "id": ""} for tool, name in NAMES.items()]
        another = f"{kept_tabs._boot()} {os.getpid()} {kept_tabs.seat.started(os.getpid())}"
        for tabs, running in ((shown, now), (others, ""), (empty, ""), ([{**tab, "handle": ""} for tab in shown], another)):
            with self.subTest(tabs=tabs):
                self._keep(*tabs, running=running)
                self.assertNotIn("is not started", self._up())
                self.assertEqual(self._keys(), Counter(KEYS.values()))
                for window in self.hosting.windows():
                    self.hosting.close(window.handle)

    def test_a_tab_that_came_back_and_does_not_show_its_session_yet_gets_no_second_one(self):
        self._open_steer_it()
        back = {"claude": f"claude:{BACKGROUND_ID}", "codex": "", "copilot": "copilot:0199"}
        for stuck in (False, True):
            with self.subTest(stuck=stuck):
                handles = {tool: self.hosting.open(name, ["sleep", "600"], {}, back[tool]) for tool, name in NAMES.items()}
                self._keep(*({"tool": tool, "name": name, "key": back[tool], "handle": handles[tool], "stuck": stuck} for tool, name in NAMES.items()), running=kept_tabs.identity(self.hosting))
                self._write(*TOOLS)
                said = self._up()
                self.assertEqual([f"{name} has a tab of STEER-IT already." in said for name in NAMES.values()], [not stuck] * 3, said)
                self.assertEqual(len(self.hosting.windows()), 6 if stuck else 3)
                for window in self.hosting.windows():
                    self.hosting.close(window.handle)

    def test_a_system_that_keeps_no_list_of_tabs_starts_every_entry(self):
        self._open_steer_it()
        self._write(*TOOLS)
        with mock.patch.object(entries, "BOOT", self.workspace / "no-such-file"):
            said = self._up()
        self.assertEqual(self._keys(), Counter(KEYS.values()), said)

    def test_a_long_name_that_the_list_of_tabs_cuts_is_still_the_same_session(self):
        self._open_steer_it()
        long = {"claude": "p" * 50, "copilot": "f" * 50}
        self.file.write_text("".join(f'[[session]]\nname = "{name}"\ntool = "{tool}"\nfolder = "orchard"\n' for tool, name in long.items()))
        for key in ("{tool}:name:{name}", "{tool}:0199"):
            with self.subTest(key=key):
                self._keep(*({"tool": tool, "name": engine.printable(name), "key": key.format(tool=tool, name=name)} for tool, name in long.items()))
                self.assertEqual(self._up().count("is not started: its tab"), 2)
        self.assertEqual(self._keys(), Counter())
        self._keep(*({"tool": tool, "name": engine.printable(name), "key": f"{tool}:name:{name}q"} for tool, name in long.items()))
        self._up()
        self.assertEqual(self._keys(), Counter(f"{tool}:name:{name}" for tool, name in long.items()))

    def test_a_codex_tab_without_the_name_of_the_entry_counts_by_its_folder(self):
        self._open_steer_it()
        self._write("codex")
        for key in ("", "codex:0199", opening.codex_key(self.workspace / "orchard")):
            with self.subTest(key=key):
                self._keep({"tool": "codex", "name": "orchard", "key": key})
                self.assertIn("pear is not started: its tab orchard comes back", self._up())
        self.assertEqual(self._keys(), Counter())

    def test_inside_herdr_a_kept_tab_stops_no_start(self):
        self._write("codex")
        self._keep({"tool": "codex", "name": "pear"})
        herdr.inside.return_value = True
        with mock.patch.object(herdr, "find", return_value=True), mock.patch.object(herdr, "open_tab") as opened:
            self._up()
        opened.assert_called_once()

    def test_a_codex_session_that_s_opened_and_that_does_not_show_itself_yet_is_not_opened_again(self):
        self._open_steer_it()
        opener = opening.Opener(self.hosting)
        for _ in range(2):
            opener.start("codex", "orchard", [str(self.bin / "steer"), "start", "--tool", "codex"], self.workspace / "orchard", False)
        self._opened(2)
        self._write("codex")
        self.assertIn("pear: a Codex session runs in its folder already.", self._up())
        self.assertEqual(len(self.hosting.windows()), 2)
        (self.workspace / "meadow").mkdir()
        self.file.write_text('[[session]]\nname = "pear"\ntool = "codex"\nfolder = "meadow"\n')
        self._up()
        self.assertEqual(len(self.hosting.windows()), 3)

    def test_an_ended_tab_with_the_list_of_conversations_stays_when_the_entry_starts_again(self):
        self._open_steer_it()
        self._write("codex", "copilot")
        keys = [up_tab.key(NAMES[tool], tool, self.workspace / "orchard") for tool in ("codex", "copilot")]
        lists = {self.hosting.open("list", ["sh", "-c", "echo two conversations; exit 1"], {}, key, None) for key in keys}
        wait_until(lambda: sum(window.ended for window in self.hosting.windows()) == 2, "two ended lists")
        self._up()
        self._opened(2)
        windows = self.hosting.windows()
        self.assertEqual({window.handle for window in windows if window.ended}, lists)
        self.assertEqual(Counter(window.key for window in windows if not window.ended), Counter(keys))

    def test_a_tab_that_does_not_answer_in_time_says_no_command(self):
        self._open_steer_it()
        self._write("codex")
        with mock.patch.object(engine.TmuxEngine, "open", side_effect=subprocess.TimeoutExpired(["tmux", "secret-place"], 5)):
            said = self._up(code=1)
        self.assertIn("tmux gave no answer in", said)
        self.assertNotIn("secret-place", said)

    def test_a_session_that_runs_is_not_started_again(self):
        self._open_steer_it()
        self.states["fig"] = "runs"
        self._list_the_new_session("plum")
        self._write(*TOOLS)
        with mock.patch.object(codex, "runs_in", return_value=True):
            said = self._up()
        self.assertFalse(self.log.exists())
        self.assertEqual(self._keys(), Counter([f"claude:{BACKGROUND_ID}"]))
        [window] = self.hosting.windows()
        wait_until(lambda: self._shows(window.handle, f"ATTACHED {BACKGROUND_ID}"), "the running session in its tab")
        self.assertIn("plum opens in a tab of STEER-IT.", said)
        for told in ("plum runs already", "fig runs already", "pear: a Codex session runs in its folder already"):
            self.assertIn(told, said)

    def test_a_running_claude_session_with_a_tab_gets_no_second_one(self):
        self._open_steer_it()
        self._list_the_new_session("plum")
        self._write("claude")
        for number, wanted in enumerate((f"claude:{BACKGROUND_ID}", KEYS["claude"])):
            with self.subTest(wanted):
                handle = self.hosting.open("plum", ["/bin/sleep", "600"], {}, wanted)
                self.assertNotIn("opens in a tab", self._up())
                self.assertEqual(self._keys(), Counter([wanted]))
                self.hosting.close(handle)
        for answer in (mock.Mock(return_value=object()), mock.Mock(side_effect=up_tab.host_tab.SeveralTabs("two"))):
            with mock.patch.object(up_tab.host_tab, "of", answer):
                self.assertNotIn("opens in a tab", self._up())
            self.assertEqual(self._keys(), Counter())

    def test_an_ended_copilot_session_opens_again_once(self):
        self._open_steer_it()
        self.states["fig"] = "ended"
        self._write("copilot")
        self.assertIn("fig ran before. It opens again.", self._up())
        self._up()
        self.assertEqual(self._keys(), Counter([KEYS["copilot"]]))
        self.assertEqual(self._opened(1), [f"attach fig --tool copilot|{self.workspace / 'orchard'}||"])

    def test_an_agent_gives_no_full_access_and_no_tab_opens(self):
        self._open_steer_it()
        self._write("codex", "copilot", more='access = "full"\n')
        for state in ("new", "ended"):
            self.states["fig"] = state
            with mock.patch.dict(os.environ, {next(iter(tracker.AGENTS)): "1"}):
                self.assertIn(control.FULL_ACCESS_FOR_A_PERSON, self._up(code=1))
        self.assertEqual(self._keys(), Counter())
        self._up()
        self.assertEqual([line.partition("|")[0].endswith(" --full-access") for line in self._opened(2)], [True, True])

    def test_the_first_message_reaches_the_tab_and_none_stays_when_no_tab_opens(self):
        (self.workspace / "task.txt").write_text("Water the plum tree.")
        self._open_steer_it()
        self._write("copilot", more='prompt = "task.txt"\nmodel = "auto"\n')
        self._up()
        [line] = self._opened(1)
        self.assertIn("--model=auto", line)
        wait_until(lambda: (self.root / "message").exists() and (self.root / "message").read_text() == "Water the plum tree.", "the first message")
        kept = control.state_folder() / control.FIRST_MESSAGES
        before = set(kept.iterdir())
        self._write("codex", more='prompt = "task.txt"\n')
        with mock.patch.object(engine.TmuxEngine, "open", side_effect=engine.EngineError("no window")):
            self.assertIn("The tabs of STEER-IT did not answer: no window", self._up(code=1))
        self.assertEqual(set(kept.iterdir()), before)

    def test_a_role_with_saved_choices_goes_to_the_tab_and_does_not_read_them_again(self):
        self._open_steer_it()
        self.file.write_text('[[session]]\nname = "Orchestrator"\nrole = "orchestrator"\n')
        with mock.patch.object(role, "check"):
            self._up()
        self.assertEqual(self._opened(1), [f"start Orchestrator --tool claude --role=orchestrator --unsaved|{self.workspace}|1|"])

    def test_a_codex_tab_says_who_approves_unless_it_has_full_access(self):
        self._open_steer_it()
        self._write("codex")
        self._up()
        [window] = self.hosting.windows()
        self.assertIn(codex.APPROVES_HERE, self._engine("show-options", "-wqv", "-t", window.handle, "pane-border-format"))
        self.hosting.close(window.handle)
        self._write("codex", more='access = "full"\n')
        self._up()
        [window] = self.hosting.windows()
        self.assertNotIn(codex.APPROVES_HERE, self._engine("show-options", "-wqv", "-t", window.handle, "pane-border-format"))

    def test_the_cockpit_links_a_codex_session_to_the_tab_that_steer_up_opened(self):
        self._open_steer_it()
        self._write("codex")
        self._up()
        [window] = self.hosting.windows()
        opener = opening.Opener(self.hosting)
        opener._read_windows()
        session = Session(Group.IDLE, "codex", "", "orchard", "", None, id="0199", place=str(self.workspace / "orchard"), pid=window.pane_pid)
        [linked] = opener.link_codex([session])
        self.assertEqual((linked.tab, linked.tab_name), (window.handle, "pear"))

    def test_herdr_keeps_its_tabs_unless_the_command_runs_in_a_tab_of_steer_it(self):
        self._open_steer_it()
        herdr.inside.return_value = True
        self.assertEqual(up_tab.of_steer_it(), (None, ""))
        own = self.hosting.open("shell", ["/bin/sleep", "600"], {}, "terminal:1")
        [pid] = [window.pane_pid for window in self.hosting.windows() if window.handle == own]
        with mock.patch.object(up_tab.os, "getsid", return_value=pid):
            self.assertIsNotNone(up_tab.of_steer_it()[0])
