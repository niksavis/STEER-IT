import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bring, idle, role
from steer_it.session import Group, Session, SourceError

NOW = 100_000.0
MINUTE = 60


class Idle(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.sessions, self.told, self.held, self.unread, self.problems = [], {}, {}, [], {}
        self.first, self.free = {}, {}
        self.reads, self.status, self.broken, self.closed_ledger = 0, {}, None, False
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}),
            mock.patch.object(idle.needs, "collect", side_effect=self.collect),
            mock.patch.object(idle.needs, "claims_of", side_effect=self.claims),
            mock.patch.object(idle.resolver, "workspace", side_effect=self.workspace),
            mock.patch.object(idle.order, "ledgers", return_value={"ws": self.root}),
            mock.patch.object(idle.goal.Ledger, "show", side_effect=lambda name: {"status": self.status[name]}),
            mock.patch.object(idle.goal.Ledger, "active", side_effect=self.active),
            mock.patch.object(idle.state, "reported", side_effect=lambda: self.told),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def collect(self, tools, every):
        self.assertTrue(every)
        name = tools[0].__name__.rsplit(".")[-1]
        if name in self.problems:
            return [], [self.problems[name]]
        return [session for session in self.sessions if session.tool == name], []

    def active(self):
        if self.closed_ledger:
            raise SourceError("no answer")
        return []

    def workspace(self, folder):
        if self.broken:
            raise SourceError(self.broken)
        return folder

    def claims(self, _):
        self.reads += 1
        return {name: dict.fromkeys(records, "") for name, records in self.held.items()}, self.unread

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
        self.status = {"ws-7": "in_progress"}
        self.assertIn("plum holds ws-7", self.look()[0])

    def test_a_worker_is_named_once_for_each_time_that_it_is_idle(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        self.assertEqual(len(self.look()), 1)
        self.first, self.free = {}, {}
        self.assertEqual(self.look(later=30), [])
        self.sessions = [self.worker("plum", minutes=-10)]
        self.assertEqual(len(self.look(later=30)), 1)

    def test_a_tool_that_gives_no_time_counts_from_the_first_look(self):
        self.sessions, self.held = [self.worker("plum", since=False)], {"plum": ["ws-1"]}
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(later=15), ["Idle: plum holds ws-1 and is idle for 15m (limit 15m)"])
        self.assertEqual(self.look(later=40), [])

    def test_a_saved_task_that_the_tracker_shows_as_closed_does_not_count(self):
        self.sessions, self.told = [self.worker("plum")], {("claude", "id-plum"): {"state": "working", "item": "ws-7: login"}}
        self.status = {"ws-7": "closed"}
        self.assertEqual(self.look(), [])
        self.held = {"plum": ["ws-8"]}
        self.assertIn("plum holds ws-8", self.look(later=15)[0])

    def test_a_saved_record_that_cannot_be_read_is_read_again(self):
        self.sessions, self.told = [self.worker("plum")], {("claude", "id-plum"): {"state": "working", "item": "ws-7"}}
        self.closed_ledger = True
        with mock.patch.object(idle.goal.Ledger, "show", side_effect=SourceError("no answer")):
            self.assertEqual(self.look(), [])
        self.status, self.closed_ledger = {"ws-7": "open"}, False
        self.assertEqual(len(self.look(later=1)), 1)

    def test_a_saved_record_that_the_tracker_does_not_know_counts(self):
        self.sessions, self.told = [self.worker("plum")], {("claude", "id-plum"): {"state": "working", "item": "ws-404"}}
        with mock.patch.object(idle.goal.Ledger, "show", side_effect=SourceError("the tracker refused")):
            self.assertEqual(self.look(), ["Idle: plum holds ws-404 and is idle for 20m (limit 15m)"])

    def test_a_question_that_leaves_the_time_as_it_was_names_nobody_again(self):
        self.held = {"plum": ["ws-1"]}
        for later, group, lines in ((0, Group.IDLE, 1), (1, Group.WAITING, 0), (2, Group.IDLE, 0)):
            self.sessions = [self.worker("plum", group)]
            self.assertEqual(len(self.look(later=later)), lines)

    def test_a_time_that_is_missing_for_some_looks_names_nobody_again(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        self.assertEqual(len(self.look()), 1)
        with_time = self.sessions
        for later in (1, 20, 40):
            self.sessions = [self.worker("plum", since=False)]
            self.assertEqual(self.look(later=later), [])
            self.sessions = with_time
            self.assertEqual(self.look(later=later + 1), [])

    def test_a_saved_task_that_is_no_record_counts(self):
        self.sessions, self.told = [self.worker("plum")], {("claude", "id-plum"): {"state": "working", "item": "write the guide"}}
        self.assertIn("plum holds write the guide", self.look()[0])

    def test_a_session_whose_state_is_unknown_for_one_look_is_not_named_twice(self):
        self.sessions, self.held = [self.worker("plum", tool="codex")], {"plum": ["ws-1"]}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(len(self.look()), 1)
            idle_again = self.sessions
            self.sessions = [self.worker("plum", Group.UNKNOWN, tool="codex")]
            self.assertEqual(self.look(later=1), [])
            self.sessions = idle_again
            self.assertEqual(self.look(later=2), [])

    def test_a_tool_that_cannot_be_read_for_one_look_names_nobody_twice(self):
        self.sessions, self.held = [self.worker("plum")], {"plum": ["ws-1"]}
        self.assertEqual(len(self.look()), 1)
        self.problems = {"claude": "no answer"}
        self.assertEqual(self.look(later=1), [])
        self.problems = {"codex": "not here"}
        self.assertEqual(self.look(later=2), [])

    def test_a_session_without_a_time_is_named_again_after_it_worked(self):
        self.problems = {"codex": "not here", "copilot": "not here"}
        self.held = {"plum": ["ws-1"]}
        self.sessions = [self.worker("plum", minutes=200)]
        self.assertEqual(len(self.look()), 1)
        self.sessions = [self.worker("plum", Group.WORKING)]
        self.assertEqual(self.look(), [])
        for start in (0, 100):
            self.sessions = [self.worker("plum", since=False)]
            self.assertEqual(self.look(later=start), [])
            self.assertEqual(len(self.look(later=start + 15)), 1)
            self.sessions = [self.worker("plum", Group.WORKING, since=False)]
            self.assertEqual(self.look(later=start + 16), [])

    def test_a_workspace_that_cannot_be_read_is_read_again(self):
        self.sessions, self.held, self.broken = [self.worker("plum")], {"plum": ["ws-1"]}, "bad file"
        self.assertEqual(self.look(), [])
        self.broken = None
        self.assertEqual(len(self.look(later=1)), 1)

    def test_a_task_that_comes_while_the_worker_is_idle_is_found_later(self):
        self.sessions = [self.worker("plum")]
        self.assertEqual(self.look(), [])
        self.held = {"plum": ["ws-1"]}
        self.assertEqual(self.look(later=1), [])
        self.assertEqual(len(self.look(later=15)), 1)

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
        self.root = Path(folder.name).resolve()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        (self.root / ".git").mkdir()
        self.alive = [7, 7, 7, None]
        self.found = [[], ["Idle: plum"]]
        self.waited = []
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}),
            mock.patch("sys.argv", [str(self.root / "steer")]),
            mock.patch.object(idle.seen, "vendor_process", return_value=(4242, 7, "claude")),
            mock.patch.object(idle.seen, "started", side_effect=lambda _: self.alive.pop(0)),
            mock.patch.object(idle, "look", side_effect=lambda *_: self.found.pop(0)),
            mock.patch.object(idle.time, "sleep", side_effect=self.waited.append),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def watch(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            return idle.watch("/"), said.getvalue()

    def test_it_waits_and_then_wakes_the_session_with_the_line(self):
        self.assertEqual(self.watch(), (idle.WAKES, "Idle: plum\n"))
        self.assertEqual(self.waited, [60])

    def test_it_ends_in_silence_when_the_session_is_gone(self):
        self.alive, self.found = [7, None], [[]]
        self.assertEqual(self.watch(), (0, ""))

    def test_a_second_watch_for_the_same_session_ends_at_once(self):
        with idle._only((4242, 7, "claude")):
            self.alive = [7]
            self.assertEqual(self.watch(), (0, ""))
        self.assertEqual(len(self.found), 2)

    def test_both_waiting_shells_of_one_session_are_its_own_and_no_other_shell(self):
        program = self.root / "steer"
        wait = "import fcntl, sys, time; held = open(sys.argv[1], 'w'); fcntl.flock(held, fcntl.LOCK_EX); time.sleep(60)"
        pid, began = os.getpid(), idle.seen.started(os.getpid())
        places = {"mail": idle._place(pid, began, idle.BRING), "orchestrator": idle._place(pid, began)}
        for place in places.values():
            place.parent.mkdir(parents=True, exist_ok=True)
        program.write_text(f"#!/bin/sh\n[ $1 = mail ] && place='{places['mail']}' || place='{places['orchestrator']}'\nexec {sys.executable} -c \"{wait}\" \"$place\" $3\n")
        program.chmod(0o755)
        lines = {"mail": bring.hook(str(program)), "orchestrator": idle.hook(str(program), "--workspace=/w"), "other": "sleep 60; true"}
        shells = {name: subprocess.Popen(["sh", "-c", line], start_new_session=True) for name, line in lines.items()}
        try:
            until = time.monotonic() + 10
            while time.monotonic() < until and not all(any(idle._holds(each.pid, place) for each in idle.processes.tree(shells[name].pid, idle.processes.every())) for name, place in places.items()):
                time.sleep(0.02)
            own = idle.own(pid, began, [str(program)], idle.processes.every())
            self.assertEqual({name for name, shell in shells.items() if shell.pid in own}, {"mail", "orchestrator"})
            self.assertEqual(len(own), 4)
        finally:
            for shell in shells.values():
                os.killpg(shell.pid, 9)
                shell.wait()

    def test_the_files_of_an_ended_session_go_and_the_own_ones_stay(self):
        folder = idle._place(1, 1, idle.BRING).parent
        folder.mkdir(parents=True)
        for name in ("4242-7.json", "4242-7.change", "77-3.lock", "77-3.json", "77-3.change", "88-5.json"):
            (folder / name).touch()
        with mock.patch.object(idle.seen, "started", side_effect=lambda pid: {88: 5}.get(pid)), idle._only((4242, 7, "claude"), idle.BRING):
            self.assertEqual({each.name for each in folder.iterdir()}, {"4242-7.lock", "4242-7.json", "4242-7.change", "88-5.json"})

    def test_only_the_code_of_a_finding_wakes_the_session(self):
        hook = json.loads(role.task("claude", {"role": "orchestrator"}, self.root)["hooks"])["Stop"][1]["hooks"][0]["command"]
        program = self.root / "steer"
        for code, wakes in ((idle.WAKES, 2), (0, 0), (1, 0), (2, 0), (127, 0)):
            with self.subTest(code):
                program.write_text(f"#!/bin/sh\necho $1 $2 $3 >&2\nexit {code}\n")
                program.chmod(0o755)
                done = subprocess.run(["sh", "-c", hook], capture_output=True, text=True)
                self.assertEqual(done.returncode, wakes)
                self.assertEqual(done.stderr, f"orchestrator watch --workspace={self.root}\n")

    def test_a_look_that_fails_is_repeated_and_says_nothing(self):
        self.found = [PermissionError("/secret/place"), ["Idle: plum"]]
        with mock.patch.object(idle, "look", side_effect=self.found):
            self.assertEqual(self.watch(), (idle.WAKES, "Idle: plum\n"))
        self.assertEqual(self.waited, [60])


if __name__ == "__main__":
    unittest.main()
