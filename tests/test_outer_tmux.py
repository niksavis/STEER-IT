import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import engine, opening, outer_tmux, start_panel, watch
from steer_it.session import Group, Session


class WhoSeesATerminal(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(self.tmux, "kill-server")
        self.assertEqual(self.tmux("new-session", "-d", "-s", "own", "-x", "80", "-y", "24", "sh", "-c", "sleep 90; :").returncode, 0)
        self.shell = int(self.tmux("display-message", "-p", "-t", "own", "#{pane_pid}").stdout)
        self.program = self.until(lambda: self.children(self.shell))[0]

    def tmux(self, *words):
        return subprocess.run(["tmux", "-S", str(self.root / "own"), "-f", os.devnull, *words], env=engine.bare_environment(), capture_output=True, text=True, timeout=engine.WAIT, check=False)

    def children(self, pid):
        return [int(child) for child in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]

    def until(self, found):
        end = time.monotonic() + 10
        while not (got := found()):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        return got

    def looks_on(self):
        client = subprocess.Popen(["tmux", "-S", str(self.root / "own"), "-C", "attach-session", "-t", "own"], env=engine.bare_environment(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.addCleanup(client.wait)
        self.addCleanup(client.stdin.close)
        self.until(lambda: str(client.pid) in self.tmux("list-clients", "-F", "#{client_pid}").stdout.split())
        return client

    def test_nobody_sees_a_program_in_a_tmux_that_no_terminal_shows(self):
        self.assertEqual(outer_tmux.eyes(self.program), frozenset())
        first = self.looks_on()
        self.assertEqual(outer_tmux.eyes(self.program), {first.pid})
        second = self.looks_on()
        self.assertEqual(outer_tmux.eyes(self.program), {first.pid, second.pid})

    def test_a_terminal_that_only_took_over_the_variables_of_a_tmux_counts_as_seen(self):
        known = self.tmux("display-message", "-p", "-t", "own", "#{socket_path},#{pid},0 #{pane_id}").stdout.split()
        apart = subprocess.Popen(["sleep", "90"], env=os.environ | {"TMUX": known[0], "TMUX_PANE": known[1]}, stdin=subprocess.DEVNULL)
        self.addCleanup(apart.wait)
        self.addCleanup(apart.terminate)
        self.assertEqual(outer_tmux.eyes(apart.pid), {apart.pid})
        self.tmux("kill-server")
        self.assertEqual(outer_tmux.eyes(apart.pid), {apart.pid})

    def test_a_tmux_that_gives_no_answer_hides_only_its_own_terminal_and_costs_one_second(self):
        self.looks_on()
        server = int(self.tmux("display-message", "-p", "#{pid}").stdout)
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.shown.return_value = None
        apart = subprocess.Popen(["sleep", "90"], env={}, stdin=subprocess.DEVNULL)
        self.addCleanup(apart.wait)
        self.addCleanup(apart.terminate)
        hosting.looks.return_value = [(self.program, "focused"), (apart.pid, "focused")]
        self.enterContext(mock.patch.object(outer_tmux.lifecycle, "ancestors", return_value=[]))
        opener = opening.Opener(hosting)
        self.assertEqual({pid for pid, _, _ in opener.sight()}, {self.program, apart.pid})
        self.addCleanup(os.kill, server, 18)
        os.kill(server, 19)
        began = time.monotonic()
        self.assertEqual({pid for pid, _, _ in opener.sight()}, {apart.pid})
        self.assertLess(time.monotonic() - began, outer_tmux.QUICK + 1)

    def test_a_machine_that_can_never_tell_who_looks_counts_as_seen(self):
        for name, broken in {"no tmux program": mock.patch.dict(os.environ, {"PATH": str(self.root)}), "no table of processes": mock.patch.object(outer_tmux.Path, "readlink", side_effect=OSError)}.items():
            with self.subTest(name):
                self.assertEqual(outer_tmux.eyes(self.program), frozenset())
                with broken:
                    self.assertEqual(outer_tmux.eyes(self.program), {self.program})

    def test_a_terminal_in_a_silent_tmux_does_not_hide_the_other_terminal(self):
        first, second = self.looks_on(), self.looks_on()
        ask = subprocess.run

        def one_is_silent(words, **more):
            if words[2] == "/silent":
                raise subprocess.TimeoutExpired(words, outer_tmux.QUICK)
            return ask(words, **more)

        around = outer_tmux.tmux_of
        self.enterContext(mock.patch.object(outer_tmux, "tmux_of", side_effect=lambda pid: ("/silent", "%0") if pid == second.pid else ("", "") if pid == first.pid else around(pid)))
        self.enterContext(mock.patch.object(outer_tmux.lifecycle, "ancestors", return_value=[]))
        self.enterContext(mock.patch.object(outer_tmux.subprocess, "run", side_effect=one_is_silent))
        self.assertEqual(outer_tmux.eyes(self.program), {first.pid})

    def test_keys_ask_who_looks_once_in_a_read_and_only_while_a_question_waits(self):
        opener = mock.create_autospec(opening.Opener, instance=True)
        opener.sight.side_effect = lambda: seen[0]
        seen = [frozenset({(1, "", frozenset({1}))})]
        sight = watch.Sight(opener)
        opener.sight.reset_mock()
        self.assertEqual([sight.pressed(key, False) for key in "yny"], [(False, False)] * 3)
        opener.sight.assert_not_called()
        self.assertEqual([sight.pressed(key, True) for key in "ayny"], [(False, False)] * 4)
        opener.sight.assert_called_once()
        sight.looked, seen[0] = False, frozenset()
        self.assertEqual(sight.pressed("y", True), (True, False))

    def test_an_absence_that_one_look_saw_is_not_forgotten_when_the_person_is_back(self):
        opener = mock.create_autospec(opening.Opener, instance=True)
        here = frozenset({(1, "", frozenset({1}))})
        opener.sight.side_effect = [here, frozenset(), here, here]
        sight = watch.Sight(opener)
        self.assertEqual([sight.differs(), sight.changed(), sight.changed()], [True, True, False])

    def test_a_yes_stops_nothing_when_the_first_question_for_the_tab_in_front_gets_no_answer(self):
        fig = Session(Group.IDLE, "claude", "fig", "", "", 0.0, id="fig")
        for answers, stops in ((True, True), 1), ((False, True), 0):
            with self.subTest(answers):
                opener = mock.create_autospec(opening.Opener, instance=True)
                opener.cockpit_shown.side_effect = answers
                starter = watch.Starter(self.root, opener)
                starter.sessions = [fig]
                starter.stopping, starter.stopping_as, starter.stopping_id = fig, "fig", "fig"
                starter.asked_at = time.monotonic()
                starter.seen_at = starter.asked_at - watch.SEEN_FOR - 1
                with mock.patch.object(starter, "_stop") as stop:
                    starter.press("y", [fig])
                self.assertEqual(stop.call_count, stops)

    def test_a_report_of_the_terminal_in_a_paste_is_no_part_of_the_text(self):
        for report in (watch.LEFT, watch.CAME):
            self.assertEqual(watch.Pasting().grouped([start_panel.PASTED, "a", report, "b", start_panel.PASTE_END]), [report, f"{start_panel.PASTED}ab"])

    def test_nobody_sees_the_cockpit_behind_a_tab_or_when_its_own_tmux_gives_no_answer(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.looks.return_value = [(self.program, "focused")]
        self.looks_on()
        for shown, looks, seen in ((None, None, True), ("@4", None, False), (engine.EngineError("gone"), None, False), (None, engine.EngineError("gone"), False)):
            with self.subTest(shown=shown, looks=looks):
                hosting.shown.side_effect, hosting.looks.side_effect = [shown], looks
                self.assertEqual(bool(opening.Opener(hosting).sight()), seen)
