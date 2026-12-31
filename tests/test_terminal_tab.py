import contextlib
import io
import os
import pwd
import shlex
import subprocess
from unittest import mock

from steer_it import engine, home, opening, start_panel, terminal, watch
from steer_it.session import Group
from tests.test_engine import LIMIT, wait_until
from tests.test_kept_tabs import Kept
from tests.test_start_panel import CTRL_R, ENTER, LEFT, RIGHT, TAB, Workspace, installed

SHELL = 'echo "SHELL $*|$PWD|${STEER_IT_HOSTED-no}|${STEER_IT_FROM_COCKPIT-no}"; read -r word; exit "${word:-0}"'


class Tab(Kept):
    def setUp(self):
        super().setUp()
        self._program("shell", SHELL)
        patched = mock.patch.dict(os.environ, {"SHELL": str(self.bin / "shell")})
        patched.start()
        self.addCleanup(patched.stop)

    def _terminal(self, opener: opening.Opener, name: str = "orchard-terminal") -> engine.Handle:
        starter = watch.Starter(self.workspace, opener, installed("claude"), lambda *_: start_panel.Verdict())
        self._type(starter, "s", RIGHT, TAB, LEFT, ENTER)
        self.assertEqual(starter.told, f"starting {name} in a window of STEER-IT; to come back here, press Alt+H")
        [window] = [window for window in self.hosting.windows() if window.name == name]
        self._wait_shows(window.handle, "SHELL")
        self._refresh(opener)
        return window.handle

    def _end(self, handle: engine.Handle, code: int) -> None:
        self._engine("send-keys", "-t", handle, str(code), "Enter")
        wait_until(lambda: handle not in {window.handle for window in self.hosting.windows()}, "the tab to close")

    def test_enter_opens_a_login_shell_in_the_chosen_folder_and_shows_it(self):
        opener = self._opener()
        handle = self._terminal(opener)
        self._wait_shows(handle, f"SHELL -l|{self.orchard}|no|no")
        self.assertEqual(self.hosting.shown(), handle)

    def test_a_second_terminal_in_the_same_folder_gets_its_own_tab(self):
        opener = self._opener()
        first = self._terminal(opener)
        self.assertNotEqual(self._terminal(opener, "orchard-terminal-2"), first)

    def test_each_terminal_opens_again_in_its_folder_after_the_engine_was_killed_twice(self):
        self._terminal(self._opener())
        for _ in range(2):
            self._crash()
            opener = self._opener()
            [window] = self.hosting.windows()
            self.assertEqual((window.name, window.key), ("orchard-terminal", "terminal:name:orchard-terminal"))
            self._wait_shows(window.handle, f"SHELL -l|{self.orchard}|no|no")
            self.assertEqual(opener.came_back(), "1 tab of the last time is open again")

    def test_a_terminal_that_opens_again_says_in_one_sentence_that_it_is_empty(self):
        handle = self._terminal(self._opener())
        self.assertNotIn("after a restart", self._engine("capture-pane", "-p", "-J", "-t", handle))
        self._crash()
        self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"SHELL -l|{self.orchard}")
        shown = self._engine("capture-pane", "-p", "-J", "-t", window.handle)
        self.assertTrue(shown.startswith("steer: this terminal opened again in its folder after a restart, and the programs that ran here and their output are gone.\nSHELL -l"), shown)

    def _own_tmux(self, name: str, *args: str) -> str:
        argv = ["tmux", "-S", str(self.root / name), "-f", "/dev/null", *args]
        done = subprocess.run(argv, env=engine.bare_environment() | {"SHELL": "/bin/sh"}, capture_output=True, text=True, check=True, timeout=LIMIT)
        return done.stdout.strip()

    def _own_session(self, name: str, session: str, program: str) -> dict[str, str]:
        pane = self._own_tmux(name, "new-session", "-d", "-s", session, "-x", "80", "-y", "20", "-P", "-F", "#{pane_id}", program)
        return {"TMUX": f"{self.root / name},1,0", "TMUX_PANE": pane}

    def _types_steer(self, inside: dict[str, str], seen: bool = True) -> tuple[int, bool, str]:
        with (
            mock.patch.dict(os.environ, inside),
            mock.patch.object(engine.TmuxEngine, "attached", return_value=seen),
            mock.patch.object(home, "after_each_crash", return_value=7) as goes_on,
            contextlib.redirect_stdout(io.StringIO()) as said,
            contextlib.redirect_stderr(said),
        ):
            return home.host(), goes_on.called, said.getvalue()

    def test_steer_in_a_tmux_of_the_person_that_a_tab_shows_never_attaches_the_engine_inside_itself(self):
        for name in ("mine", "inner"):
            self.addCleanup(self._own_tmux, name, "kill-server")
        inner = self._own_session("inner", "one", "exec sleep 600")
        cleared = self._own_session("inner", "two", "exec sleep 600")
        shown = self._own_session("mine", "shown", "echo SHELL; exec sleep 600")
        hidden = self._own_session("mine", "hidden", "exec sleep 600")
        self._own_tmux("mine", "new-window", "-d", "-t", "=shown:", f"exec tmux -S {shlex.quote(str(self.root / 'inner'))} attach -t =one")
        self._own_tmux("mine", "new-window", "-d", "-t", "=shown:", f"env -u TMUX -u TMUX_PANE tmux -S {shlex.quote(str(self.root / 'inner'))} attach -t =two; exit")
        [pane] = self._own_tmux("mine", "list-panes", "-t", "=shown:0", "-F", "#{pane_pid}").split()
        self.assertEqual(self._types_steer(shown), (7, True, ""))
        self._program("shell", f"exec tmux -S {shlex.quote(str(self.root / 'mine'))} attach -t =shown")
        handle = self._terminal(self._opener())
        wait_until(lambda: len(self._own_tmux("inner", "list-clients").splitlines()) == 2, "the tmux inside the tmux")
        tab = {"TMUX": f"{self.hosting.socket},1,0", "TMUX_PANE": "%9999"}
        for place, inside in (("a tmux that the tab shows", shown), ("a tmux inside that tmux", inner), ("one that was started with TMUX cleared", cleared), ("another multiplexer that began in the tab", tab)):
            with self.subTest(place=place):
                self.hosting.show(handle)
                code, went_on, said = self._types_steer(inside)
                self.assertEqual((code, went_on, self.hosting.shown()), (0, False, None))
                self.assertIn("this terminal is a tab of STEER-IT already", said)
        parents = home.lifecycle.ancestors
        with (
            self.subTest(place="a shell that cleared TMUX"),
            mock.patch.object(home.lifecycle, "ancestors", side_effect=lambda pid: [int(pane)] if pid == os.getpid() else parents(pid)),
        ):
            self.assertEqual(self._types_steer({})[:2], (0, False))
        for place, inside in (("a session that no tab shows", hidden), ("a tmux that ended", {"TMUX": f"{self.root / 'gone'},1,0", "TMUX_PANE": "%0"})):
            with self.subTest(place=place):
                self.assertEqual(self._types_steer(inside), (7, True, ""))
        with self.subTest(place="the same tmux in another terminal while nobody looks at STEER-IT"):
            code, went_on, said = self._types_steer(shown, seen=False)
            self.assertEqual((code, went_on), (1, False))
            self.assertIn("this tmux is also open in a terminal tab of STEER-IT", said)
        with (
            self.subTest(place="a tab whose cockpit had stopped"),
            mock.patch.dict(os.environ, shown),
            mock.patch.object(engine.TmuxEngine, "cockpit", side_effect=[None, self.hosting.cockpit()]),
            mock.patch.object(home, "after_each_crash", return_value=None),
            mock.patch.object(engine.TmuxEngine, "attach") as attach,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(home.host(), 1)
            attach.assert_not_called()

    def test_a_shell_that_ends_closes_its_tab_for_good_with_every_exit_code(self):
        for code in (0, 3):
            for again in (False, True):
                with self.subTest(code=code, again=again):
                    opener = self._opener()
                    handle = self._terminal(opener)
                    if again:
                        self._crash()
                        opener = self._opener()
                        [window] = self.hosting.windows()
                        handle = window.handle
                        self._wait_shows(handle, "SHELL")
                    self._end(handle, code)
                    with mock.patch.object(opening.kept_tabs, "GONE_AFTER", 0):
                        self._refresh(opener)
                    self._crash()
                    self._opener()
                    self.assertEqual(self.hosting.windows(), [])

    def test_a_terminal_whose_folder_is_gone_says_so_and_comes_back_with_the_folder(self):
        self._terminal(self._opener())
        self._crash()
        self.orchard.rmdir()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, "of this terminal does not exist, so it opened in your home folder")
        self._wait_shows(window.handle, f"SHELL -l|{os.path.expanduser('~')}|no|no")
        self._refresh(opener)
        self.orchard.mkdir()
        self._crash()
        self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"SHELL -l|{self.orchard}")

    def test_an_agent_that_runs_in_a_terminal_does_not_turn_it_into_the_tab_of_that_agent(self):
        writer = self._writer("01a2ad14-80ad-75e3-86da-d42eb9653a80")
        self._program("shell", shlex.join(writer))
        opener = self._opener()
        starter = watch.Starter(self.workspace, opener, installed("claude"), lambda *_: start_panel.Verdict())
        self._type(starter, "s", RIGHT, TAB, LEFT, ENTER)
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, "WRITES")
        self._refresh(opener)
        self._program("shell", SHELL)
        self._crash()
        self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"SHELL -l|{self.orchard}")

    def test_no_terminal_is_a_session_that_waits(self):
        opener = self._opener()
        self._terminal(opener)
        self.assertEqual(opener.failed_starts([]), [])
        self.assertEqual([session for session in opener.with_waits([]) if session.group is Group.WAITING], [])
        opener.mark([])
        self.assertEqual(self._engine("show-options", "-gqv", "@waits").strip(), "0")


class Shell(Workspace):
    def test_the_shell_is_the_one_of_the_person_and_never_a_missing_one(self):
        own = pwd.struct_passwd(("me", "x", os.getuid(), 0, "", "/", "/bin/sh"))
        with mock.patch.object(terminal.pwd, "getpwuid", return_value=own):
            for named, expected in (("/bin/bash", "/bin/bash"), ("/bin/no-such-shell", "/bin/sh"), ("bash", "/bin/sh"), ("", "/bin/sh"), ("/etc", "/bin/sh")):
                with self.subTest(named=named), mock.patch.dict(os.environ, {"SHELL": named}):
                    self.assertEqual(terminal.shell(), [expected, "-l"])


class Panel(Workspace):
    def hosted(self, *tools: str) -> tuple[watch.Starter, mock.Mock]:
        hosting = mock.Mock()
        hosting.windows.return_value = []
        return watch.Starter(self.workspace, opening.Opener(hosting), installed(*(tools or ("claude",)))), hosting

    def test_the_terminal_is_the_last_tool_and_asks_only_for_a_folder_and_a_name(self):
        starter, _ = self.hosted("claude", "codex")
        self.press(starter, "s", TAB, LEFT)
        self.assertEqual(self.said(starter), "opens a terminal in orchard as orchard-terminal")
        self.assertEqual(starter.panel.fields(), [start_panel.FOLDER, start_panel.TOOL, start_panel.SESSION_NAME])
        for columns in (80, 100, 160):
            shown = self.shown(starter, columns)
            self.assertIn("terminal", shown)
            for field in ("First message", "Model", "Effort", "Access", "role and record"):
                self.assertNotIn(field, shown)
        self.press(starter, CTRL_R)
        self.assertEqual(starter.panel.fields(), [start_panel.FOLDER, start_panel.TOOL, start_panel.SESSION_NAME])

    def test_a_terminal_opens_beside_the_worker_of_the_folder_and_without_any_agent_program(self):
        held = start_panel.Verdict("no", ())
        for tools in (("claude",), ("none",)):
            with self.subTest(tools=tools):
                starter, hosting = self.hosted(*tools)
                starter.rule = lambda *_: held
                self.press(starter, "s", TAB, LEFT)
                self.assertEqual(self.said(starter), "opens a terminal in orchard as orchard-terminal")

    def test_a_terminal_opens_in_a_folder_outside_the_workspace(self):
        starter, hosting = self.hosted()
        self.press(starter, "s", *str(self.root), TAB, LEFT, ENTER)
        self.assertEqual(hosting.open.call_args.args[4], self.root)

    def test_a_role_offers_no_terminal(self):
        starter, _ = self.hosted("claude", "codex")
        starter.open_role("orchestrator")
        self.press(starter, LEFT)
        self.assertEqual(starter.panel.plan(set()).tool, "codex")
        self.press(starter, RIGHT)
        self.assertEqual(starter.panel.plan(set()).tool, "claude")

    def test_a_cockpit_without_tabs_says_what_a_terminal_needs(self):
        for herdr in (False, True):
            with self.subTest(herdr=herdr), mock.patch.object(watch.herdr, "inside", return_value=herdr):
                starter = self.starter()
                self.press(starter, "s", TAB, LEFT)
                self.assertEqual(self.said(starter), "cannot start: terminal needs a tab: run steer without --plain, with tmux 3.2 or later")
                self.press(starter, ENTER)
                self.assertEqual(self.started(starter), [])
                self.assertIsNotNone(starter.panel)

    def test_the_name_of_a_terminal_fits_the_longest_name(self):
        long = self.workspace / ("a" * 90)
        self.assertEqual(start_panel.suggested(long, set(), terminal.ENDING), "a" * 51 + "-terminal")
        self.assertLessEqual(len(start_panel.suggested(long, {"a" * 51 + "-terminal"}, terminal.ENDING)), start_panel.NAME_LENGTH)
