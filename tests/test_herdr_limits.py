import subprocess
import time
import unittest
from unittest import mock

from steer_it import herdr, tab_screen
from steer_it.session import SourceError
from tests.test_cockpit import one


class Limits(unittest.TestCase):
    def setUp(self):
        self.addCleanup(herdr.SILENT_UNTIL.clear)
        herdr.SILENT_UNTIL.clear()
        inside = mock.patch.object(herdr, "inside", return_value=True)
        inside.start()
        self.addCleanup(inside.stop)

    def silent(self):
        return mock.patch.object(herdr.subprocess, "run", side_effect=subprocess.TimeoutExpired("herdr", 1))

    def answers(self, text):
        return mock.patch.object(herdr.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, text, ""))

    def test_each_call_that_the_cockpit_repeats_has_the_short_limit(self):
        pane = '{"result": {"agents": [{"pane_id": "w1:p1", "agent": "claude", "tab_id": "w1:t1", "agent_session": {"value": "pear"}}], "tabs": []}}'
        for name, call in (
            ("screen", lambda: tab_screen.read_claude("w1:p1", "pear")),
            ("states", lambda: herdr.with_waiting([one("pear")], "claude")),
            ("places", lambda: (herdr.session_places(herdr.QUICK_SECONDS), herdr.tab_labels(herdr.QUICK_SECONDS))),
        ):
            with self.subTest(name=name), self.answers(pane) as run:
                call()
                self.assertGreaterEqual(run.call_count, 2)
                self.assertLessEqual({asked.kwargs["timeout"] for asked in run.call_args_list}, {herdr.QUICK_SECONDS})

    def test_a_silent_herdr_is_not_asked_again_at_once(self):
        with self.silent() as run:
            for _ in range(3):
                self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
                herdr.with_waiting([one("pear")], "codex")
            self.assertEqual(run.call_count, 1)
            with mock.patch.object(herdr.time, "monotonic", return_value=time.monotonic() + herdr.SILENT_FOR):
                self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
            self.assertEqual(run.call_count, 2)

    def test_a_person_who_presses_enter_is_not_held_by_the_pause(self):
        with self.silent() as run:
            self.assertRaises(SourceError, herdr.focus_pane, "w1:p1")
            self.assertRaises(SourceError, herdr.focus_pane, "w1:p1")
        self.assertEqual([asked.kwargs["timeout"] for asked in run.call_args_list], [herdr.FOCUS_SECONDS] * 2)

    def test_an_answer_ends_the_pause(self):
        with self.silent():
            self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
        with self.answers('{"result": {"agents": []}}'):
            herdr.agents()
            self.assertEqual(herdr.agents(herdr.QUICK_SECONDS), [])


if __name__ == "__main__":
    unittest.main()
