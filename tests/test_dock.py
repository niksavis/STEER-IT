import itertools
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
import unittest
from unittest import mock

from steer_it import cockpit, cockpit_rules, engine, herdr, mouse, opening, openings, person_page, scene, team, watch
from steer_it.session import Group, Session, SourceError
from tests.test_cockpit import NOW, one
from tests.test_engine import Hosting, wait_until
from tests.test_host_enter import ATTACH_ID, Stubbed, plum


class Dock(Hosting):
    def _panes(self, target: str) -> list[str]:
        return self._engine("list-panes", "-t", target, "-F", "#{pane_id}").splitlines()

    def _active(self, target: str) -> str:
        return self._engine("display-message", "-p", "-t", target, "#{pane_id}")

    def test_keys_typed_while_docked_reach_the_session_in_the_cockpit_window(self):
        cockpit = self._cockpit()
        keys = self.root / "keys"
        hosted = self._hosted("typing", 'cat -v > "$1/keys"')
        pane = self._panes(hosted)[0]
        self._attach_client()
        self.hosting.dock(hosted)
        self.assertEqual(self.hosting.docked(), hosted)
        self.assertIn(pane, self._panes(cockpit))
        self.assertIsNone(self.hosting.shown())
        self._released()
        self._press("h", "i", "Enter")
        wait_until(lambda: keys.exists() and keys.read_text().endswith("\n"), "the docked program to read the line")
        self.assertEqual(keys.read_text(), "hi\n")

    def test_the_docked_session_gets_the_size_of_the_panel_so_it_draws_whole(self):
        self._cockpit()
        sizes = self.root / "sizes"
        hosted = self._hosted("sizes", 'while :; do stty size > "$1/sizes"; sleep 0.1; done')
        self._attach_client()
        self.hosting.show(hosted)
        wait_until(lambda: sizes.exists() and sizes.read_text().split()[1:] == ["100"], "the size of the client")
        full = sizes.read_text().split()
        self.hosting.dock(hosted)
        wait_until(lambda: sizes.read_text().split() not in ([], full), "the size of the panel")
        rows, columns = (int(part) for part in sizes.read_text().split())
        self.assertLess(rows, int(full[0]))
        self.assertEqual(columns, int(full[1]))
        self.hosting.show(hosted)
        wait_until(lambda: sizes.read_text().split() == full, "the full size again")

    def test_the_docked_session_gets_the_lines_that_the_cockpit_leaves_for_it(self):
        self._cockpit()
        hosted = self._hosted("idle", "exec sleep 600")
        pane = self._panes(hosted)[0]
        for lines in (9, 14):
            with self.subTest(lines=lines):
                self.hosting.dock(hosted, share=lines)
                self.assertEqual(self._engine("display-message", "-p", "-t", pane, "#{pane_height}"), str(lines))
                self.hosting.undock()

    def test_a_board_drawn_at_the_top_right_of_a_docked_session_shows_whole(self):
        cockpit = self._cockpit()
        board = 'while :; do s=$(' + (shutil.which("stty") or "stty") + ' size); r=${s% *}; c=${s#* }; printf "\\033[H\\033[2J\\033[1;%sHBOARD-TASKS\\033[2;1HSIZE=%s\\033[%s;1Hprompt> " $((c - 10)) "$s" "$r"; sleep 0.1; done'
        hosted = self._hosted("board", board)
        pane = self._panes(hosted)[0]
        full = int(self._engine("display-message", "-p", "-t", pane, "#{pane_height}"))
        self.hosting.dock(hosted)
        self.assertIn(pane, self._panes(cockpit))
        height, width = (int(part) for part in self._engine("display-message", "-p", "-t", pane, "#{pane_height} #{pane_width}").split())
        self.assertLess(height, full)

        def drawn() -> list[str]:
            return [line.rstrip() for line in self.hosting.tmux("capture-pane", "-p", "-t", pane).stdout.split("\n")]

        wait_until(lambda: drawn()[1] == f"SIZE={height} {width}", "the board redrawn at the size of the docked pane")
        self.assertEqual(drawn()[0], " " * (width - 11) + "BOARD-TASKS")
        self.assertEqual(drawn()[height - 1], "prompt>")

    def test_f12_in_the_docked_session_gives_the_keys_back_to_the_cockpit(self):
        cockpit = self._cockpit()
        keys = self.root / "keys"
        hosted = self._hosted("typing", 'cat -v > "$1/keys"')
        pane = self._panes(hosted)[0]
        self._attach_client()
        self.hosting.dock(hosted)
        self.assertEqual(self._active(cockpit), pane)
        self._press("F12")
        wait_until(lambda: self._active(cockpit) != pane, "F12 to select the cockpit pane")
        self.assertIsNone(self.hosting.shown())
        self.assertEqual(self.hosting.docked(), hosted)
        self.hosting.dock(hosted)
        self._released()
        self._press("x", "Enter")
        wait_until(lambda: keys.exists() and keys.read_text().endswith("\n"), "the line after docking again")
        self.assertEqual(keys.read_text(), "x\n")

    def test_f12_while_a_session_is_docked_tells_the_cockpit_to_close_the_panel(self):
        heard = self.root / "heard"
        stty = shutil.which("stty") or "/bin/stty"
        cockpit = self._cockpit(f'{stty} raw -echo; exec cat -v > "{heard}"')
        hosted = self._hosted("typing", "exec sleep 600")
        pane = self._panes(hosted)[0]
        self._attach_client()
        self.hosting.dock(hosted)
        self._press("F12")
        wait_until(lambda: heard.exists() and heard.read_text() == "^[[24~", "F12 to reach the cockpit from the docked session")
        self.assertNotEqual(self._active(cockpit), pane)
        self._press("F12")
        wait_until(lambda: heard.read_text() == "^[[24~^[[24~", "F12 in the cockpit list to reach the cockpit while a session is docked")
        self.assertIsNone(self.hosting.shown())
        self.hosting.undock()
        self._press("F12")
        self._press("z")
        wait_until(lambda: heard.read_text().endswith("z"), "the next key to reach the cockpit")
        self.assertEqual(heard.read_text(), "^[[24~^[[24~z")

    def test_undock_puts_the_session_back_in_its_own_window(self):
        cockpit = self._cockpit()
        hosted = self._hosted("idle", "exec sleep 600")
        pane = self._panes(hosted)[0]
        self.hosting.dock(hosted)
        self.hosting.undock()
        self.assertIsNone(self.hosting.docked())
        self.assertEqual(self._panes(hosted), [pane])
        self.assertEqual(len(self._panes(cockpit)), 1)
        self.hosting.undock()

    def test_show_and_close_undock_first(self):
        cockpit = self._cockpit()
        shown = self._hosted("shown", "exec sleep 600")
        closed = self._hosted("closed", "exec sleep 600")
        pane = self._panes(shown)[0]
        self._attach_client()
        self.hosting.dock(shown)
        self.hosting.show(shown)
        self.assertIsNone(self.hosting.docked())
        self.assertEqual(self.hosting.shown(), shown)
        self.assertEqual(self._panes(shown), [pane])
        self.hosting.dock(closed)
        self.hosting.close(closed)
        self.assertIsNone(self.hosting.docked())
        self.assertEqual(len(self._panes(cockpit)), 1)
        self.assertEqual([window.handle for window in self.hosting.windows()], [shown])

    def test_docking_another_session_swaps_the_panel(self):
        cockpit = self._cockpit()
        first = self._hosted("first", "exec sleep 600")
        second = self._hosted("second", "exec sleep 600")
        second_pane = self._panes(second)[0]
        self.hosting.dock(first)
        self.hosting.dock(second)
        self.assertEqual(self.hosting.docked(), second)
        self.assertEqual(len(self._panes(cockpit)), 2)
        self.assertIn(second_pane, self._panes(cockpit))
        self.assertEqual(len(self._panes(first)), 1)

    def test_a_docked_session_that_fails_keeps_the_client_attached(self):
        self._cockpit()
        hosted = self._hosted("failing", "read line; exit 3")
        self._attach_client()
        self.hosting.dock(hosted)
        self._released()
        self._press("Enter")
        wait_until(lambda: any(window.ended for window in self.hosting.windows() if window.handle == hosted), "the docked session to be seen as ended")
        self.assertTrue(self._engine("list-clients", "-F", "#{client_name}"))

    def test_a_restarted_cockpit_puts_the_docked_session_back(self):
        cockpit = self._cockpit()
        hosted = self._hosted("idle", "exec sleep 600")
        pane = self._panes(hosted)[0]
        self.hosting.dock(hosted)
        self._cockpit()
        self.assertIsNone(self.hosting.docked())
        self.assertEqual(self._panes(hosted), [pane])
        self.assertEqual(len(self._panes(cockpit)), 1)


class Ending(Hosting):
    def _panes(self, target: str) -> list[str]:
        return self._engine("list-panes", "-t", target, "-F", "#{pane_id}").splitlines()

    def _ended(self, handle: engine.Handle) -> bool:
        return any(window.ended for window in self.hosting.windows() if window.handle == handle)

    def test_a_docked_session_that_exits_cleanly_is_ended_and_its_window_goes_on_undock(self):
        self._cockpit()
        hosted = self._hosted("clean", "read line; exit 0")
        self._attach_client()
        self.hosting.dock(hosted)
        self.assertFalse(self._ended(hosted))
        self._released()
        self._press("Enter")
        wait_until(lambda: self._ended(hosted), "the docked session to be seen as ended")
        self.hosting.undock()
        self.assertEqual(self.hosting.windows(), [])

    def test_a_docked_session_that_fails_stays_as_an_ended_window_after_undock(self):
        self._cockpit()
        hosted = self._hosted("failed", "read line; exit 3")
        self._attach_client()
        self.hosting.dock(hosted)
        self._released()
        self._press("Enter")
        wait_until(lambda: self._ended(hosted), "the docked session to be seen as ended")
        self.hosting.undock()
        self.assertEqual([(window.handle, window.ended, window.exit_code) for window in self.hosting.windows()], [(hosted, True, 3)])

    def test_undock_and_stop_end_the_placeholder_process(self):
        self._cockpit()
        hosted = self._hosted("idle", "exec sleep 600")
        self.hosting.dock(hosted)
        holder = self._panes(hosted)[0]
        pid = int(self._engine("display-message", "-p", "-t", holder, "#{pane_pid}"))
        self.hosting.undock()
        wait_until(lambda: not _alive(pid), "the placeholder to end after undock")
        self.hosting.dock(hosted)
        pid = int(self._engine("display-message", "-p", "-t", self._panes(hosted)[0], "#{pane_pid}"))
        self.hosting.stop()
        wait_until(lambda: not _alive(pid), "the placeholder to end after stop")

    def test_ctrl_c_in_the_placeholder_does_not_end_a_docked_session(self):
        self._cockpit()
        hosted = self._hosted("alive", "exec sleep 600")
        self.hosting.dock(hosted)
        holder = self._panes(hosted)[0]
        wait_until(lambda: self._engine("display-message", "-p", "-t", holder, "#{pane_current_command}") == "tail", "the placeholder to be ready")
        self._engine("send-keys", "-t", holder, "C-c")
        self._engine("send-keys", "-t", holder, "C-\\")
        time.sleep(0.5)
        self.assertEqual(self._engine("display-message", "-p", "-t", holder, "#{pane_dead}"), "0")
        self.assertFalse(self._ended(hosted))
        self.assertEqual(self.hosting.docked(), hosted)

    def test_the_cockpit_is_read_from_its_own_pane_while_a_session_is_docked(self):
        self._cockpit("echo COCKPIT-OWN-LINE; exec sleep 600")
        hosted = self._hosted("noisy", "echo SESSION-LINE; exec sleep 600")
        self.hosting.dock(hosted)
        self.assertTrue(self.hosting.cockpit_alive())
        wait_until(lambda: "COCKPIT-OWN-LINE" in self.hosting.cockpit_tail(), "the cockpit line")
        self.assertNotIn("SESSION-LINE", self.hosting.cockpit_tail())

    def test_a_lost_placeholder_still_gives_the_session_a_window_with_its_key(self):
        cockpit = self._cockpit()
        hosted = self.hosting.open("keyed", ["sh", "-c", "exec sleep 600"], {}, key="claude:name:keyed")
        pane = self._panes(hosted)[0]
        self.hosting.dock(hosted)
        self._engine("kill-pane", "-t", self._panes(hosted)[0])
        self.hosting.undock()
        self.assertIsNone(self.hosting.docked())
        self.assertEqual(self._panes(cockpit), [self._panes(cockpit)[0]])
        windows = self.hosting.windows()
        self.assertEqual([window.key for window in windows], ["claude:name:keyed"])
        self.assertEqual(self._panes(windows[0].handle), [pane])


def _said(value):
    if isinstance(value, Exception):
        raise value
    return value


class InAHerdrPane(unittest.TestCase):
    def test_the_keyboard_is_here_only_when_herdr_says_that_the_pane_of_the_cockpit_has_it(self):
        self.enterContext(mock.patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p7"}))
        os.environ.pop("STEER_IT_BESIDE", None)
        opener = opening.Opener()
        self.addCleanup(herdr.SILENT_UNTIL.clear)
        run = self.enterContext(mock.patch.object(herdr.subprocess, "run"))
        for code, said, here in ((0, {"pane": {"focused": True}}, True), (0, {"pane": {"focused": False}}, False), (1, {}, None), (0, {}, None), (0, {"pane": {}}, None), (0, {"pane": {"focused": "yes"}}, None)):
            with self.subTest(code=code, said=said):
                run.return_value = subprocess.CompletedProcess([], code, json.dumps({"result": said}), "")
                self.assertIs(opener.keyboard_here(), here)
                self.assertEqual(run.call_args.args[0], ["herdr", "pane", "get", "w1:p7"])
        run.side_effect = subprocess.TimeoutExpired("herdr", 2)
        self.assertIsNone(opener.keyboard_here())
        os.environ["HERDR_ENV"] = "0"
        self.assertIs(opener.keyboard_here(), True)

    def test_each_person_at_a_hosted_cockpit_is_asked_for_in_the_herdr_of_that_person(self):
        self.enterContext(mock.patch.dict(os.environ, {"HERDR_ENV": "0", "HERDR_SOCKET_PATH": "/none/first.sock", "HERDR_CLIENT_SOCKET_PATH": "/none/client.sock"}))
        os.environ.pop("STEER_IT_BESIDE", None)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(herdr, "PROCESSES", root))
        for pid, variables in ((11, b"HERDR_ENV=1\0HERDR_PANE_ID=w1:p7\0HERDR_SOCKET_PATH=/none/second.sock\0"), (12, b"TERM=xterm\0"), (13, b"HERDR_ENV=1\0HERDR_PANE_ID=w1:p9\0")):
            (root / str(pid)).mkdir()
            (root / str(pid) / "environ").write_bytes(variables)
        self.addCleanup(herdr.SILENT_UNTIL.clear)
        asked = []

        def answer(words, env, **_):
            asked.append((words[-1], env.get("HERDR_SOCKET_PATH"), env.get("HERDR_CLIENT_SOCKET_PATH")))
            return subprocess.CompletedProcess([], 0, json.dumps({"result": {"pane": {"focused": words[-1] == "w1:p9"}}}), "")

        self.enterContext(mock.patch.object(herdr.subprocess, "run", side_effect=answer))
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.docked.return_value = hosting.shown.return_value = None
        opener = opening.Opener(hosting)
        for viewers, here in (([11], False), ([12], True), ([11, 12], True), ([11, 13], True), ([], True), ([11, 14], None)):
            with self.subTest(viewers=viewers):
                hosting.viewers.return_value = viewers
                self.assertIs(opener.keyboard_here(), here)
        self.assertEqual(set(asked), {("w1:p7", "/none/second.sock", None), ("w1:p9", None, None)})

    def test_the_cockpit_is_on_the_screen_only_in_front_with_a_person_whose_keyboard_is_there(self):
        self.enterContext(mock.patch.object(herdr, "place_of", return_value=("w1:p1", {})))
        opener = opening.Opener(mock.create_autospec(engine.TmuxEngine, instance=True))
        seen = ((None, [1], True, True), ("@4", [1], True, False), (None, [], True, False), (None, [1], False, False), (engine.EngineError("gone"), [1], True, False), (None, engine.EngineError("gone"), True, False))
        below = ((None, False), ("@4", True), ("@4", False))
        for (docked, above), (front, viewers, focused, here) in itertools.product(below, seen):
            opener.hosting.docked.return_value = docked
            opener.hosting.place.return_value = engine.Place(None, docked, above, bool(docked))
            here = here and (above or docked is None)
            with self.subTest(docked=docked, above=above, front=front, viewers=viewers, focused=focused), mock.patch.object(herdr, "focused", return_value=focused):
                opener.hosting.shown.side_effect = lambda front=front: _said(front)
                opener.hosting.viewers.side_effect = lambda viewers=viewers: _said(viewers)
                self.assertIs(opener.on_screen(), here)

    def test_a_tab_rests_only_while_it_is_in_front_and_its_last_key_can_be_read(self):
        opener = opening.Opener(mock.create_autospec(engine.TmuxEngine, instance=True))
        self.enterContext(mock.patch.object(opening.time, "time", return_value=1000.0))
        self.assertIsNone(opening.Opener().tab_rests())
        for front, docked, last, rests in (("@4", None, 700.0, 300.0), (None, None, 700.0, None), (None, "@4", 700.0, None), ("@4", None, engine.EngineError("gone"), None), ("@4", None, ValueError("no number"), None), (engine.EngineError("gone"), None, 700.0, None)):
            with self.subTest(front=front, docked=docked, last=last):
                opener.hosting.docked.side_effect = lambda docked=docked: _said(docked)
                opener.hosting.shown.side_effect = lambda front=front: _said(front)
                opener.hosting.last_key.side_effect = lambda last=last: _said(last)
                self.assertEqual(opener.tab_rests(), rests)

    def test_one_person_who_is_not_known_refuses_the_action_and_each_person_is_asked_at_the_same_time(self):
        opener = opening.Opener(mock.create_autospec(engine.TmuxEngine, instance=True))
        opener.hosting.docked.return_value = opener.hosting.shown.return_value = None
        self.enterContext(mock.patch.object(herdr, "place_of", side_effect=lambda pid: ("w1:p1", {"HERDR_SOCKET_PATH": str(pid)})))
        for answers, here in (((None, True), None), ((True, None), None), ((None, False), None), ((None, None), None), ((True, False), True), ((False, True), True), ((False, False), False)):
            together, asked = threading.Barrier(2), []

            def focused(_, sockets):
                person = int(sockets["HERDR_SOCKET_PATH"])
                asked.append(person)
                together.wait(5)
                if answers[person] is None:
                    raise SourceError("herdr pane get gave no answer in 2 seconds.")
                return answers[person]

            opener.hosting.viewers.return_value = [0, 1]
            with self.subTest(answers=answers), mock.patch.object(herdr, "focused", side_effect=focused):
                self.assertIs(opener.keyboard_here(), here)
                self.assertEqual(sorted(asked), [0, 1])
                busy = cockpit_rules.Rules(0.0).busy(cockpit_rules.Place(keyboard_here=opener.keyboard_here()), 1000.0)
                self.assertEqual(busy is None, here is True)

class Opened(Stubbed):
    def test_a_hosted_session_docks_takes_keys_and_enter_shows_it_whole(self):
        cockpit = self._cockpit()
        self._stub('cat -v > "$XDG_STATE_HOME/keys"')
        self.state_home.mkdir(exist_ok=True)
        opener = opening.Opener(self.hosting)
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID="w1:p7", HERDR_SOCKET_PATH="/none/herdr.sock")
        os.environ.pop("HERDR_CLIENT_SOCKET_PATH", None)
        focused = self.enterContext(mock.patch.object(opening.herdr, "focused", return_value=True))
        self._attach_client()
        os.environ["HERDR_ENV"] = "0"
        self._enter(opener)
        handle = self.hosting.windows()[0].handle
        self.assertIs(opener.keyboard_here(), False)
        self.hosting.show_cockpit()
        self.assertIs(opener.keyboard_here(), True)
        focused.assert_called_once_with("w1:p7", {"HERDR_SOCKET_PATH": "/none/herdr.sock"})
        focused.return_value = False
        self.assertIs(opener.keyboard_here(), False)
        focused.side_effect = SourceError("herdr pane get gave no answer in 2 seconds.")
        self.assertIsNone(opener.keyboard_here())
        focused.side_effect = None
        focused.return_value = True
        self.assertEqual(opener.dock(plum()), "")
        self.assertTrue(opener.docked())
        self.assertIs(opener.keyboard_here(), False)
        with mock.patch.object(self.hosting, "shown", side_effect=engine.EngineError("lost")), mock.patch.object(self.hosting, "docked", return_value=None):
            self.assertIsNone(opener.keyboard_here())
        opener.follow(plum())
        self.assertTrue(opener.typing())
        self.hosting.focus_cockpit()
        self.assertFalse(opener.typing())
        opener.dock(plum())
        self.assertEqual(len(self._engine("list-panes", "-t", cockpit, "-F", "#{pane_id}").splitlines()), 2)
        self._released()
        self._press("o", "k", "Enter")
        keys = self.state_home / "keys"
        wait_until(lambda: keys.exists() and keys.read_text().endswith("\n"), "the docked claude to read the line")
        self.assertEqual(keys.read_text(), "ok\n")
        opener.follow(None)
        self.assertFalse(opener.docked())
        opener.dock(plum())
        self._enter(opener)
        self.assertFalse(opener.docked())
        self.assertEqual(self.hosting.shown(), handle)

    def test_the_key_line_offers_tab_to_type_into_a_hosted_session(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = []
        view = cockpit.View()
        view.way_of = opening.Opener(hosting).way
        self.assertIn("[Tab] write", self._drawn(view, [one("fig", attach_id=ATTACH_ID)], None)[-1])
        self.assertIn(("Tab", "write to fig"), team.keys(view, True))

    def test_the_line_above_a_docked_session_names_it_and_says_who_gets_the_keys(self):
        view = cockpit.View()
        starter = watch.Starter(Path("/none"))
        for typing, told, way, bar in ((True, "your keys go here", "", "[Alt+H] back to the lanes"), (False, "its screen", "[Tab] write to it  [Esc] front page", "[Esc] front page")):
            for sessions in ([one("fig")], [one("fig", Group.WAITING), one("kiwi")]):
                with self.subTest(typing=typing, sessions=len(sessions)):
                    self._drawn(view, sessions, None)
                    opened, keys = watch._opened(starter, view, view.selected(), person_page.Tasks(), openings.Goals(), mock.Mock(), mock.Mock(), [], 100, True, typing, False, mock.Mock(), mouse.Mouse())
                    lines = self._drawn(view, sessions, opened, keys, rows=12)
                    title = next(line for line in lines if line.startswith("── fig "))
                    self.assertIn(told, title)
                    self.assertIn(way, title)
                    self.assertIn(bar, lines[-1])

    def _drawn(self, view: cockpit.View, sessions: list[Session], opened: scene.Opened | None, keys: cockpit.Bar | None = None, rows: int = 28) -> list[str]:
        view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
        bar = cockpit.key_lines(team.keys(view) if keys is None else keys, 100, 1)
        return [line.text for line in scene.draw(view, [], NOW, 100, rows, bar, opened=opened).lines]


class Resting(unittest.TestCase):
    def test_f12_or_esc_closes_the_panel_only_while_a_session_is_docked_and_tab_writes_again(self):
        for key in ("\x1b", "\x1b[24~"):
            self.assertTrue(watch.closes_panel(key, True))
            self.assertFalse(watch.closes_panel(key, False))
        self.assertFalse(watch.closes_panel("\t", True))
        self.assertFalse(watch.closes_panel("x", True))

    def test_moving_across_50_sessions_docks_once_after_the_selection_rests(self):
        rest = watch.Rest(0.3)
        moves = [rest.settled(f"session-{step}", step * 0.05) for step in range(50)]
        self.assertEqual(moves, [False] * 50)
        self.assertTrue(rest.moving)
        self.assertFalse(rest.settled("session-49", 2.7))
        self.assertTrue(rest.settled("session-49", 2.8))
        self.assertFalse(rest.moving)


class Alive(unittest.TestCase):
    def test_a_process_that_is_gone_while_its_state_is_read_is_not_alive(self):
        self.assertTrue(_alive(os.getpid()))
        for gone in (FileNotFoundError, ProcessLookupError):
            with self.subTest(gone=gone.__name__), mock.patch.object(Path, "read_text", side_effect=gone):
                self.assertFalse(_alive(os.getpid()))
        with mock.patch.object(Path, "read_text", side_effect=PermissionError), self.assertRaises(PermissionError):
            _alive(os.getpid())


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        state = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return "Z" not in state.split(")")[-1].split()[0]


if __name__ == "__main__":
    unittest.main()
