import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from steerly import overseer, state
from steerly.session import Group, Session

NOW = 1_800_000_000


def waiting(name, minutes, group=Group.WAITING):
    return Session(group, "claude", name, "orchard", "a made-up question", NOW - minutes * 60, id=name)


class Check(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)

    def test_a_session_waiting_over_the_limit_is_listed_and_one_under_it_is_not(self):
        sessions = [waiting("plum", 61), waiting("pear", 59), waiting("fig", 120, Group.IDLE)]
        text, found = overseer.report(2, [(one, one) for one in sessions], 60, NOW)
        lines = text.splitlines()
        self.assertEqual(lines[0], overseer.seat.NOT_HELD)
        self.assertEqual(lines[1], "stale facts: 2; run: steerly facts stale")
        self.assertEqual(lines[2], "sessions waiting 1h or longer: 1")
        self.assertEqual(lines[3], "waits 1h: claude plum (vendor needs-you since 2027-01-15T06:59:00+00:00)")
        self.assertEqual(len(lines), 4)
        self.assertTrue(found)

    def test_an_idle_session_with_an_old_saved_question_is_listed_and_exits_1(self):
        sessions = [waiting(name, 5, Group.IDLE) for name in ("plum", "pear", "fig", "sloe")]
        for name, ago, (said, question) in (("plum", 61, ("needs-you", "a made-up question")), ("pear", 59, ("needs-you", "a made-up question")), ("fig", 90, ("idle", None))):
            with mock.patch.object(state.time, "time", return_value=NOW - ago * 60), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(state.save(said, None, None, None, question, name), 0)
        with mock.patch.object(overseer.needs, "collect", return_value=(sessions, [])), mock.patch.object(overseer.time, "time", return_value=NOW), contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(overseer.check(), 1)
        lines = printed.getvalue().splitlines()
        self.assertEqual(lines[2:], ["sessions waiting 1h or longer: 1", "waits 1h: claude plum (saved a question at 2027-01-15T06:59:00+00:00)"])

    def test_nothing_to_do_exits_0(self):
        printed = io.StringIO()
        with mock.patch.object(overseer.needs, "collect", return_value=([waiting("pear", 5)], [])), contextlib.redirect_stdout(printed):
            self.assertEqual(overseer.check(), 0)
        self.assertIn("stale facts: 0\nsessions waiting 1h or longer: 0", printed.getvalue())

    def test_a_stopped_seat_is_named_first_and_exits_1(self):
        stopped = "Overseer 0ver5eer stopped: its parent Orchestrator 0rch0000 is not live"
        with mock.patch.object(overseer.seat, "enforce", return_value=stopped), mock.patch.object(overseer.needs, "collect", return_value=([], [])), contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(overseer.check(), 1)
        self.assertTrue(printed.getvalue().startswith(stopped + "\n"))

    def test_a_long_wait_exits_1_and_a_shorter_limit_finds_more(self):
        with mock.patch.object(overseer.needs, "collect", return_value=([waiting("pear", 20)], [])), mock.patch.object(overseer.time, "time", return_value=NOW), contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(overseer.check(60), 0)
            self.assertEqual(overseer.check(15), 1)
        self.assertIn("waits 20m: claude pear", printed.getvalue())

    def test_a_codex_or_copilot_session_is_refused(self):
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            said = io.StringIO()
            with mock.patch.dict(os.environ, {variable: "t1"}), contextlib.redirect_stderr(said), mock.patch.object(overseer.needs, "collect") as collect:
                self.assertEqual(overseer.check(), 1)
            collect.assert_not_called()
            self.assertIn(overseer.NOT_IN_CODEX_OR_COPILOT, said.getvalue())


if __name__ == "__main__":
    unittest.main()
