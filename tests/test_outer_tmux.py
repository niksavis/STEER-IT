import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import engine, opening, outer_tmux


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

    def test_nobody_sees_the_cockpit_behind_a_tab_or_when_its_own_tmux_gives_no_answer(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.looks.return_value = [(self.program, "focused")]
        self.looks_on()
        for shown, looks, seen in ((None, None, True), ("@4", None, False), (engine.EngineError("gone"), None, False), (None, engine.EngineError("gone"), False)):
            with self.subTest(shown=shown, looks=looks):
                hosting.shown.side_effect, hosting.looks.side_effect = [shown], looks
                self.assertEqual(bool(opening.Opener(hosting).sight()), seen)
