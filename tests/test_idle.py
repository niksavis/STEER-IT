import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import idle
from steer_it.session import Group, Session

NOW = 100_000.0
MINUTE = 60


class Idle(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.sessions, self.told, self.held, self.unread, self.problems = [], {}, {}, [], []
        self.first, self.free = {}, set()
        self.reads = 0
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}),
            mock.patch.object(idle.needs, "collect", side_effect=lambda *_, **__: (self.sessions, self.problems)),
            mock.patch.object(idle.needs, "claims_here", side_effect=self.claims),
            mock.patch.object(idle.state, "reported", side_effect=lambda: self.told),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def claims(self, _):
        self.reads += 1
        return self.held, self.unread

    def worker(self, name, group=Group.IDLE, minutes=20.0, tool="claude", since=True):
        return Session(group, tool, name, "orchard", "", NOW - minutes * MINUTE if since else None, id=f"id-{name}")

    def look(self, later=0.0):
        return idle.look(self.root, NOW + later * MINUTE, self.first, self.free)

    def test_an_idle_worker_with_a_task_is_named_with_the_task_and_the_time(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        self.assertEqual(self.look(), ["Idle: plum holds ws-1 and is idle for 20m (limit 15m)"])

    def test_the_line_comes_at_the_limit_and_not_before(self):
        self.sessions, self.held = [self.worker("plum", minutes=14.9)], {"plum": ["ws-1"]}
        self.assertEqual(self.look(), [])
        self.assertEqual(self.reads, 0)
        self.assertEqual(len(self.look(later=0.1)), 1)

    def test_one_idle_worker_among_ten_sessions_is_the_only_one_named(self):
        busy = [self.worker(f"busy-{number}", Group.WORKING, 90) for number in range(9)]
        self.sessions = [*busy, self.worker("plum")]
        self.held = {session.name: ["ws-1"] for session in self.sessions}
        self.assertEqual([line.split()[1] for line in self.look()], ["plum"])

    def test_a_worker_without_a_task_or_with_a_question_and_the_leads_are_not_named(self):
        self.sessions = [self.worker("free"), self.worker("asks"), self.worker("waits", Group.WAITING), self.worker("Orchestrator"), self.worker("Overseer")]
        self.held = {name: ["ws-1"] for name in ("asks", "waits", "Orchestrator", "Overseer")}
        self.told = {("claude", "id-asks"): {"state": "needs-you", "waiting": "which one?", "waiting_at": NOW - 60}}
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(later=1), [])
        self.assertEqual(self.reads, 1)

    def test_a_task_that_the_worker_reported_itself_counts(self):
        self.sessions, self.told = [self.worker("plum")], {("claude", "id-plum"): {"state": "working", "item": "ws-7"}}
        self.assertIn("plum holds ws-7", self.look()[0])

    def test_a_worker_is_named_once_for_each_time_that_it_is_idle(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        self.assertEqual(len(self.look()), 1)
        self.first, self.free = {}, set()
        self.assertEqual(self.look(later=30), [])
        self.sessions = [self.worker("plum", minutes=-10)]
        self.assertEqual(len(self.look(later=30)), 1)

    def test_a_tool_that_gives_no_time_counts_from_the_first_look(self):
        self.sessions, self.held = [self.worker("plum", since=False)], {"plum": ["ws-1"]}
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(later=15), ["Idle: plum holds ws-1 and is idle for 15m (limit 15m)"])
        self.assertEqual(self.look(later=40), [])

    def test_a_tracker_that_cannot_be_read_is_read_again(self):
        self.sessions, self.unread = [self.worker("plum")], ["not read"]
        self.assertEqual(self.look(), [])
        self.held, self.unread = {"plum": ["ws-1"]}, []
        self.assertEqual(len(self.look(later=1)), 1)

    def test_a_line_that_cannot_be_saved_as_said_is_not_given(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        (self.root / "state").write_text("a file")
        for _ in range(2):
            with self.assertRaises(OSError):
                self.look()

    def test_a_codex_worker_is_reported_without_its_texts(self):
        self.sessions, self.told = [self.worker("secret name", tool="codex")], {("codex", "id-secret name"): {"state": "working", "item": "secret text"}}
        with contextlib.redirect_stdout(io.StringIO()):
            line = self.look()[0]
        self.assertNotIn("secret", line)
        self.assertIn("a codex session", line)


class Watch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.alive = [7, 7, 7, None]
        self.found = [[], ["Idle: plum"]]
        self.waited = []
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}),
            mock.patch.object(idle.seen, "vendor_process", return_value=(4242, 7, "claude")),
            mock.patch.object(idle.seen, "started", side_effect=lambda _: self.alive.pop(0)),
            mock.patch.object(idle, "look", side_effect=lambda *_: self.found.pop(0)),
            mock.patch.object(idle.time, "sleep", side_effect=self.waited.append),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def watch(self, event='{"cwd": "/"}'):
        said = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(event)), contextlib.redirect_stderr(said):
            return idle.watch(), said.getvalue()

    def test_it_waits_and_then_wakes_the_session_with_the_line(self):
        self.assertEqual(self.watch(), (2, "Idle: plum\n"))
        self.assertEqual(self.waited, [60])

    def test_it_ends_in_silence_when_the_session_is_gone(self):
        self.alive, self.found = [7, None], [[]]
        self.assertEqual(self.watch(), (0, ""))

    def test_a_second_watch_for_the_same_session_ends_at_once(self):
        with idle._only((4242, 7, "claude")):
            self.alive = [7]
            self.assertEqual(self.watch(), (0, ""))
        self.assertEqual(len(self.found), 2)

    def test_an_event_that_cannot_be_read_wakes_nobody(self):
        for event in ("no json", "{}", "[]"):
            with self.subTest(event):
                self.alive = [7]
                self.assertEqual(self.watch(event)[0], 0)

    def test_a_look_that_fails_is_repeated_and_says_nothing(self):
        self.found = [PermissionError("/secret/place"), ["Idle: plum"]]
        with mock.patch.object(idle, "look", side_effect=self.found):
            self.assertEqual(self.watch(), (2, "Idle: plum\n"))
        self.assertEqual(self.waited, [60])


if __name__ == "__main__":
    unittest.main()
