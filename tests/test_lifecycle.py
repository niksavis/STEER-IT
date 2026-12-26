import json
import os
import subprocess
import tempfile
import sys
import threading
import time
import unittest
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import caller, control, half_way, lifecycle, move, restart, seen, tracker
from steer_it.lifecycle import MOVES, STATES, LifecycleError, book
from steer_it.session import SourceError, state_folder


class Crash(BaseException):
    pass


class Ledger(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        patch.start()
        self.addCleanup(patch.stop)
        for name in tracker.AGENTS:
            os.environ.pop(name, None)
        person = mock.patch.object(caller, "find", return_value=caller.Caller(person=True))
        person.start()
        self.addCleanup(person.stop)
        entries = mock.patch.object(control.claude, "_entries", return_value=[])
        self.entries = entries.start()
        self.addCleanup(entries.stop)
        self.calls = []

    def undo(self, *kinds, fail=(), crash=()):
        def one(kind):
            def run(target):
                if (kind, target) in crash:
                    raise Crash()
                self.calls.append((kind, target))
                if (kind, target) in fail:
                    raise OSError(f"{target} has changes")

            return run

        return {kind: one(kind) for kind in kinds}

    def active(self, session, *effects):
        with book() as ledger:
            ledger.create(session)
            ledger.start(session, [(kind, target, lambda: None) for kind, target in effects], {})

    def state(self, session):
        with book() as ledger:
            return ledger.read(session)

    def put(self, session, state):
        with book() as ledger:
            ledger.create(session)
            ledger._save({**ledger.read(session), "state": state})


class Moves(Ledger):
    def test_every_move_outside_the_list_is_refused_by_name(self):
        for before, after in product(STATES, STATES):
            with self.subTest(before=before, after=after):
                session = f"claude-{before}-{after}"
                self.put(session, before)
                with book() as ledger:
                    if after in MOVES.get(before, ()):
                        self.assertEqual(ledger.move(session, after)["state"], after)
                    else:
                        with self.assertRaisesRegex(LifecycleError, f"{session} cannot move from {before} to {after}"):
                            ledger.move(session, after)

    def test_a_key_needs_a_known_tool_and_a_checked_name(self):
        self.assertEqual(lifecycle.key("codex", "plum"), "codex-plum")
        with self.assertRaisesRegex(LifecycleError, "not a tool STEER-IT starts"):
            lifecycle.key("vim", "plum")
        with self.assertRaises(lifecycle.SourceError):
            lifecycle.key("claude", "../plum")

    def test_a_new_record_is_refused_while_the_old_one_runs(self):
        self.active("claude-plum")
        self.active("codex-plum-2")
        for session, told in (("claude-plum", "plum is active. Stop it first: steer stop plum"), ("codex-plum-2", "plum-2 is active. Stop it first: steer stop SESSION_ID --tool codex")):
            with self.subTest(session), book() as ledger, self.assertRaises(LifecycleError) as caught:
                ledger.create(session)
            self.assertEqual(str(caught.exception), told)


class Undo(Ledger):
    def test_the_undos_run_in_reverse_order_of_registration(self):
        self.active("claude-plum", ("worktree", "orchard"), ("branch", "harness/plum"), ("process", "4242"))
        with book() as ledger:
            record = ledger.end("claude-plum", self.undo("worktree", "branch", "process"))
        self.assertEqual(self.calls, [("process", "4242"), ("branch", "harness/plum"), ("worktree", "orchard")])
        self.assertEqual(record["state"], "ended")

    def test_one_failing_undo_does_not_stop_the_others_and_names_the_effect(self):
        self.active("claude-plum", ("worktree", "orchard"), ("branch", "harness/plum"), ("process", "4242"))
        undo = self.undo("worktree", "branch", "process", fail={("branch", "harness/plum")})
        with book() as ledger:
            record = ledger.end("claude-plum", undo)
        self.assertEqual([kind for kind, _ in self.calls], ["process", "branch", "worktree"])
        self.assertEqual(record["state"], "failed")
        self.assertEqual(record["left"], ["branch harness/plum: harness/plum has changes"])

    def test_a_second_end_of_an_ended_record_runs_no_undo_again(self):
        self.active("codex-p4242", ("worktree", "orchard"), ("process", "4242@1.0"))
        with book() as ledger:
            ledger.end("codex-p4242", self.undo("worktree", "process"))
        self.calls.clear()
        with book() as ledger:
            record = ledger.end("codex-p4242", self.undo("worktree", "process"))
        self.assertEqual(self.calls, [])
        self.assertEqual(record["state"], "ended")

    def test_a_later_stop_retries_only_what_is_left(self):
        self.active("claude-plum", ("worktree", "orchard"), ("branch", "harness/plum"))
        with book() as ledger:
            ledger.end("claude-plum", self.undo("worktree", "branch", fail={("branch", "harness/plum")}))
        self.calls.clear()
        with book() as ledger:
            record = ledger.end("claude-plum", self.undo("worktree", "branch"))
        self.assertEqual(self.calls, [("branch", "harness/plum")])
        self.assertEqual((record["state"], record["left"]), ("ended", []))

    def test_an_effect_that_was_never_made_counts_as_undone(self):
        self.active("claude-plum", ("worktree", "orchard"), ("process", "4242"))

        def gone(target):
            raise ProcessLookupError(target)

        with book() as ledger:
            record = ledger.end("claude-plum", {**self.undo("worktree"), "process": gone})
        self.assertEqual((record["state"], record["left"]), ("ended", []))
        self.assertEqual(self.calls, [("worktree", "orchard")])

    def test_a_session_string_that_is_no_key_is_refused(self):
        with book() as ledger, self.assertRaisesRegex(LifecycleError, "is not a session key"):
            ledger.create("claude-../../plum")

    def test_an_unknown_effect_stays_and_is_named(self):
        self.active("claude-plum", ("lock", "orchard.lock"))
        with book() as ledger:
            record = ledger.end("claude-plum", {})
        self.assertEqual(record["state"], "failed")
        self.assertIn("lock orchard.lock", record["left"][0])


class Effects(Ledger):
    def test_a_start_that_fails_half_way_undoes_what_it_registered(self):
        def broken():
            raise OSError("no space left")

        undo = self.undo("worktree", "branch")
        with book() as ledger:
            ledger.create("claude-plum")
            steps = [("worktree", "orchard", lambda: None), ("branch", "harness/plum", broken)]
            with self.assertRaisesRegex(LifecycleError, "did not start: branch harness/plum: no space left"):
                ledger.start("claude-plum", steps, undo)
        self.assertEqual(self.calls, [("branch", "harness/plum"), ("worktree", "orchard")])
        self.assertEqual(self.state("claude-plum")["state"], "ended")

    def test_the_effect_is_in_the_record_before_it_is_made(self):
        seen = []

        def make():
            with open(lifecycle.folder() / "claude-plum.json", encoding="utf-8") as file:
                seen.append(json.load(file)["effects"])

        with book() as ledger:
            ledger.create("claude-plum")
            ledger.start("claude-plum", [("worktree", "orchard", make)], {})
        self.assertEqual(seen, [[{"kind": "worktree", "target": "orchard", "undone": False}]])

    def test_an_ending_session_takes_no_new_effect(self):
        self.active("claude-plum", ("worktree", "orchard"))
        with book() as ledger, self.assertRaises(Crash):
            ledger.end("claude-plum", self.undo("worktree", crash={("worktree", "orchard")}))
        with book() as ledger, self.assertRaisesRegex(LifecycleError, "claude-plum is ending and takes no new process"):
            ledger.register("claude-plum", "process", "4242")

    def test_a_start_that_died_is_ended_by_the_next_stop(self):
        with book() as ledger:
            ledger.create("claude-plum")
            ledger.move("claude-plum", "starting")
            ledger.register("claude-plum", "worktree", "orchard")
        with book() as ledger:
            record = ledger.end("claude-plum", self.undo("worktree"))
        self.assertEqual((record["state"], self.calls), ("ended", [("worktree", "orchard")]))


class SecondStop(Ledger):
    def test_two_stops_at_once_run_each_undo_once(self):
        self.active("claude-plum", ("worktree", "orchard"), ("process", "4242"))
        waiting = threading.Event()
        undo = self.undo("worktree", "process")
        first_process = undo["process"]
        real_flock = lifecycle.fcntl.flock

        def flock(handle, operation):
            if threading.current_thread() is second:
                waiting.set()
            return real_flock(handle, operation)

        ran = []
        results = {}
        errors = []

        def slow(target):
            second.start()
            waiting.wait(5)
            first_process(target)
            ran.append(threading.current_thread().name)

        def stop(given):
            try:
                with book() as ledger:
                    results[threading.current_thread().name] = ledger.end("claude-plum", given)
            except BaseException as error:
                errors.append(error)

        first = threading.Thread(target=stop, args=({**undo, "process": slow},), name="first")
        second = threading.Thread(target=stop, args=(undo,), name="second")
        with mock.patch.object(lifecycle.fcntl, "flock", flock):
            first.start()
            first.join(5)
            second.join(5)
        self.assertEqual(errors, [])
        self.assertTrue(waiting.is_set())
        self.assertEqual(ran, ["first"])
        self.assertEqual([results[name]["left"] for name in ("first", "second")], [[], []])
        self.assertEqual(sorted(self.calls), [("process", "4242"), ("worktree", "orchard")])
        self.assertEqual(self.state("claude-plum")["state"], "ended")

    def test_a_stop_after_a_crash_finishes_the_end_from_the_record(self):
        self.active("claude-plum", ("worktree", "orchard"), ("process", "4242"))
        with book() as ledger, self.assertRaises(Crash):
            ledger.end("claude-plum", self.undo("worktree", "process", crash={("worktree", "orchard")}))
        self.assertEqual(self.calls, [("process", "4242")])
        self.calls.clear()
        with book() as ledger:
            record = ledger.end("claude-plum", self.undo("worktree", "process"))
        self.assertEqual((record["state"], self.calls), ("ended", [("worktree", "orchard")]))


class Children(Ledger):
    def family(self):
        with book() as ledger:
            ledger.create("claude-head", pid=111)
            ledger.start("claude-head", [("worktree", "orchard", lambda: None)], {})
            for child in ("claude-pear", "claude-plum"):
                ledger.adopt("claude-head", child)
                ledger.start(child, [("process", child, lambda: None)], {})
            ledger.register("claude-head", "lock", "orchard.lock")

    def test_a_parent_ends_its_children_before_its_own_effects(self):
        self.family()
        with book() as ledger:
            record = ledger.end("claude-head", self.undo("worktree", "process", "lock"))
        self.assertEqual(
            self.calls,
            [("process", "claude-plum"), ("process", "claude-pear"), ("lock", "orchard.lock"), ("worktree", "orchard")],
        )
        self.assertEqual(record["state"], "ended")
        self.assertEqual({self.state(child)["state"] for child in ("claude-pear", "claude-plum")}, {"ended"})

    def test_a_child_that_cannot_end_leaves_its_parent_failed(self):
        self.family()
        undo = self.undo("worktree", "process", "lock", fail={("process", "claude-pear")})
        with book() as ledger:
            record = ledger.end("claude-head", undo)
        self.assertEqual(record["state"], "failed")
        self.assertIn("child claude-pear", record["left"][0])
        self.assertIn(("worktree", "orchard"), self.calls)

    def test_the_child_is_registered_with_its_parent_before_it_exists(self):
        with book() as ledger:
            ledger.create("claude-head")
            ledger.start("claude-head", [], {})
            ledger.register("claude-head", "child", "claude-gone")
            record = ledger.end("claude-head", {})
        self.assertEqual(record["state"], "ended")

    def test_a_dead_parent_is_ended_with_its_children_and_a_living_one_stays(self):
        self.family()
        with book() as ledger:
            ledger.create("claude-alive", pid=222)
            ledger.start("claude-alive", [], {})
            ended = ledger.reap(self.undo("worktree", "process", "lock"), alive=lambda pid: pid == 222)
        self.assertEqual([record["session"] for record in ended], ["claude-head"])
        self.assertEqual(self.state("claude-plum")["state"], "ended")
        self.assertEqual(self.state("claude-alive")["state"], "active")

    def test_a_corrupt_record_is_named_and_the_others_still_end(self):
        with book() as ledger:
            ledger.create("claude-head", pid=2**22 + 7)
            ledger.start("claude-head", [], {})
        (lifecycle.folder() / "claude-broken.json").write_text("{")
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            control.reap()
        printed = "".join(call.args[0] for call in out.write.call_args_list)
        warned = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("ended claude-head", printed)
        self.assertIn("skipped claude-broken", warned)
        self.assertIn("claude-broken.json does not hold a session record", warned)
        with book() as ledger, self.assertRaisesRegex(LifecycleError, "does not hold a session record"):
            ledger.read("claude-broken")

    def test_steer_it_stop_ends_its_record_and_survives_a_corrupt_one(self):
        (lifecycle.folder()).mkdir(parents=True, exist_ok=True)
        (lifecycle.folder() / "claude-plum.json").write_text("{")
        with mock.patch("sys.stderr") as err:
            control._end_record("claude", "plum", "session-id")
        warned = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("plum stopped, but the record of claude-plum and its worktree stay", warned)

    def test_steer_it_stop_and_up_end_the_sessions_of_a_dead_parent(self):
        with book() as ledger:
            ledger.create("claude-head", pid=2**22 + 7)
            ledger.start("claude-head", [], {})
            ledger.adopt("claude-head", "claude-plum")
            ledger.start("claude-plum", [], {})
        with mock.patch("sys.stdout") as out:
            control.reap()
        printed = "".join(call.args[0] for call in out.write.call_args_list)
        self.assertIn("ended claude-head, whose process no longer runs", printed)
        self.assertEqual(self.state("claude-plum")["state"], "ended")


def scratch_worktree(test):
    root = Path(os.environ["XDG_STATE_HOME"])
    (root / ".steer-it").mkdir()
    (root / ".steer-it" / "workspace.toml").write_text("")
    repository = root / "orchard"
    repository.mkdir()
    alone = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env_patch = mock.patch.dict(os.environ, alone, clear=True)
    env_patch.start()
    test.addCleanup(env_patch.stop)
    git = ["git", "-C", str(repository), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "seed"], check=True)
    worktree = root / "orchard-plum"
    subprocess.run([*git, "worktree", "add", "-q", "-b", "plum", str(worktree)], check=True)
    return root, repository, worktree


class TrunRuns(Ledger):
    def setUp(self):
        super().setUp()
        self.root, _, self.worktree = scratch_worktree(self)
        self.runs = self.root / "terminal" / "runs"
        self.runs.mkdir(parents=True)

    def run_file(self, name, folder, pid, command="sleep 600", age=0):
        lines = [f"description: {name}", f"folder: {folder}", "async_after: 0"]
        lines += [f"pid: {pid}"] if pid else []
        path = self.runs / f"{name}.cmd"
        path.write_text("\n".join([*lines, f"command: {command}"]) + "\n")
        if age:
            written = time.time() - age
            os.utime(path, (written, written))

    def sleeper(self, folder):
        process = subprocess.Popen(["sleep", "600"], cwd=folder, start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def test_only_the_runs_of_the_worktree_are_its_effects(self):
        self.run_file("inside", self.worktree / "src", 4242, "printf 'a\npid: 9'\npid: 9")
        self.run_file("outside", self.root / "orchard", 4343)
        self.run_file("old", self.worktree, None)
        found = lifecycle.trun_runs(self.worktree)
        self.assertEqual([(run["run"], run["pid"]) for run in found], [("inside", 4242), ("old", None)])

    def test_the_stop_ends_the_background_run_before_it_removes_the_worktree(self):
        process = self.sleeper(self.worktree)
        self.run_file("server", self.worktree, process.pid)
        self.active("claude-plum", ("worktree", str(self.worktree)))
        with book() as ledger:
            record = ledger.end("claude-plum", lifecycle.UNDO)
        self.assertEqual((record["state"], record["left"]), ("ended", []))
        self.assertIsNotNone(process.wait(5))
        self.assertFalse(self.worktree.exists())

    def test_a_pid_that_now_works_elsewhere_is_left_alone(self):
        stranger = self.sleeper(self.root)
        self.run_file("server", self.worktree, stranger.pid)
        self.active("claude-plum", ("worktree", str(self.worktree)))
        with book() as ledger:
            ledger.end("claude-plum", lifecycle.UNDO)
        self.assertIsNone(stranger.poll())
        self.assertFalse(self.worktree.exists())

    def test_a_stale_pid_that_names_steer_it_itself_is_left_alone(self):
        script = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "from steer_it import lifecycle\n"
            "runs = Path(os.environ['XDG_STATE_HOME']) / 'terminal' / 'runs'\n"
            "(runs / 'self.cmd').write_text(f'folder: {os.getcwd()}\\npid: {os.getpid()}\\ncommand: steer-it stop\\n')\n"
            "lifecycle.end_worktree(os.getcwd())\n"
            "print('alive')\n"
        )
        source = str(Path(lifecycle.__file__).resolve().parents[1])
        child = subprocess.run(
            [sys.executable, "-c", script],
            cwd=self.worktree,
            env={**os.environ, "PYTHONPATH": source},
            start_new_session=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual((child.returncode, child.stdout.strip()), (0, "alive"), child.stderr)
        self.assertFalse(self.worktree.exists())

    def test_a_pid_reused_after_the_run_ended_is_left_alone(self):
        self.run_file("server", self.worktree, 1, age=60)
        reused = self.sleeper(self.worktree)
        self.run_file("server", self.worktree, reused.pid, age=60)
        self.assertFalse(lifecycle._is_run(reused.pid, time.time() - 60, self.worktree))
        self.assertTrue(lifecycle._is_run(reused.pid, time.time(), self.worktree))
        self.active("claude-plum", ("worktree", str(self.worktree)))
        with book() as ledger:
            ledger.end("claude-plum", lifecycle.UNDO)
        self.assertIsNone(reused.poll())

    def test_a_relative_folder_is_not_in_the_worktree(self):
        self.run_file("relative", "orchard-plum", 4242)
        here = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        self.assertEqual(lifecycle.trun_runs(self.worktree), [])

    def test_end_process_ends_the_booked_process(self):
        process = self.sleeper(self.worktree)
        lifecycle.end_process(lifecycle.process_target(process.pid))
        self.assertIsNotNone(process.wait(5))

    def test_a_process_that_reused_the_booked_pid_is_left_alone(self):
        reused = self.sleeper(self.worktree)
        self.active("claude-plum", ("process", f"{reused.pid}@{time.time() - 60:.3f}"))
        with book() as ledger:
            record = ledger.end("claude-plum", lifecycle.UNDO)
        self.assertEqual((record["state"], record["left"]), ("ended", []))
        self.assertIsNone(reused.poll())

    def test_a_process_target_without_a_booked_time_is_refused(self):
        with self.assertRaisesRegex(LifecycleError, "names no booked time"):
            lifecycle.end_process("4242")

    def test_a_booked_time_that_is_not_finite_or_is_in_the_future_is_refused(self):
        process = self.sleeper(self.worktree)
        for booked in ("inf", "Infinity", "1e999", "nan", f"{time.time() + 3600:.3f}"):
            with self.subTest(booked=booked), self.assertRaisesRegex(LifecycleError, "names no booked time"):
                lifecycle.end_process(f"{process.pid}@{booked}")
        self.assertIsNone(process.poll())

    def test_end_process_never_signals_steer_it_itself(self):
        script = (
            "import os\n"
            "from steer_it import lifecycle\n"
            "try:\n"
            "    lifecycle.end_process(lifecycle.process_target(os.getpid()))\n"
            "except lifecycle.LifecycleError as error:\n"
            "    print(error)\n"
            "print('alive')\n"
        )
        source = str(Path(lifecycle.__file__).resolve().parents[1])
        child = subprocess.run(
            [sys.executable, "-c", script],
            env={**os.environ, "PYTHONPATH": source},
            start_new_session=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertIn("is STEER-IT itself or its shell", child.stdout)
        self.assertTrue(child.stdout.strip().endswith("alive"))

    def test_a_process_that_leads_no_group_is_not_a_run(self):
        process = subprocess.Popen(["sleep", "600"], cwd=self.worktree)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertNotEqual(os.getpgid(process.pid), process.pid)
        self.assertFalse(lifecycle._is_run(process.pid, time.time(), self.worktree))
        with self.assertRaises(ProcessLookupError):
            lifecycle.end_process(lifecycle.process_target(process.pid))
        self.assertIsNone(process.poll())

    def test_a_worktree_with_changes_stays_and_is_named(self):
        (self.worktree / "notes.txt").write_text("unsaved")
        self.active("claude-plum", ("worktree", str(self.worktree)))
        with book() as ledger:
            record = ledger.end("claude-plum", lifecycle.UNDO)
        self.assertEqual(record["state"], "failed")
        self.assertIn(f"worktree {self.worktree}", record["left"][0])
        self.assertTrue(self.worktree.exists())


class StartBooks(Ledger):
    def setUp(self):
        super().setUp()
        self.root, self.repository, self.worktree = scratch_worktree(self)
        (self.worktree / "src").mkdir()
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        self.started = []
        patches = [
            mock.patch.object(control.herdr, "inside", return_value=False),
            mock.patch.object(control, "_action", return_value=self.begin),
            mock.patch.object(control.claude, "pid", return_value=4242),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def begin(self, name, sandbox, started, **task):
        self.started.append(name)
        started("session-id")

    def test_a_main_checkout_is_refused(self):
        with self.assertRaisesRegex(LifecycleError, "is a main checkout, not a linked worktree"):
            lifecycle.linked_worktree(str(self.repository))

    def test_a_folder_outside_git_is_refused(self):
        with self.assertRaisesRegex(LifecycleError, "is not in a git repository"):
            lifecycle.linked_worktree(str(self.root / "terminal"))

    def test_a_linked_worktree_is_named_by_its_top_folder(self):
        self.assertEqual(lifecycle.linked_worktree(str(self.worktree / "src")), self.worktree.resolve())

    def test_start_with_the_flag_books_the_session_and_its_worktree(self):
        os.chdir(self.worktree / "src")
        self.assertEqual(control.start("plum", "claude", None, ends_worktree=True), 0)
        record = self.state("claude-plum")
        self.assertEqual((record["state"], record["pid"]), ("active", 4242))
        self.assertEqual(record["effects"], [{"kind": "worktree", "target": str(self.worktree.resolve()), "undone": False}])

    def test_start_without_the_flag_books_no_worktree(self):
        os.chdir(self.worktree)
        self.assertEqual(control.start("plum", "claude", None), 0)
        self.assertEqual(self.state("claude-plum")["effects"], [])

    def test_start_in_a_main_checkout_with_the_flag_starts_nothing(self):
        os.chdir(self.repository)
        with mock.patch("sys.stderr") as err:
            self.assertEqual(control.start("plum", "claude", None, ends_worktree=True), 1)
        self.assertEqual(self.started, [])
        self.assertIn("is a main checkout", "".join(call.args[0] for call in err.write.call_args_list))

    def test_copilot_refuses_the_flag(self):
        os.chdir(self.worktree)
        with mock.patch("sys.stderr"):
            self.assertEqual(control.start("plum", "copilot", None, ends_worktree=True), 1)
        self.assertEqual(self.started, [])

    def sleeper(self):
        process = subprocess.Popen(["sleep", "600"], cwd=self.worktree, start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def test_a_crashed_record_does_not_remove_the_worktree_of_a_new_start(self):
        os.chdir(self.worktree)
        with mock.patch.object(control.claude, "pid", return_value=2**22 + 7):
            control.start("plum", "claude", None, ends_worktree=True)
        live = self.sleeper()
        with mock.patch.object(control.claude, "pid", side_effect=[None, live.pid]), mock.patch("sys.stdout"):
            self.assertEqual(control.start("plum", "claude", None, ends_worktree=True), 0)
        with mock.patch("sys.stdout"):
            control.reap()
        record = self.state("claude-plum")
        self.assertEqual((record["state"], record["pid"]), ("active", live.pid))
        self.assertTrue(self.worktree.exists())
        self.assertIsNone(live.poll())

    def restarted(self, **more):
        os.chdir(self.worktree)
        first = self.sleeper()
        with mock.patch.object(control.claude, "pid", return_value=first.pid):
            control.start("plum", "claude", None, ends_worktree=True)
        os.chdir(self.root)
        first.kill()
        first.wait()
        live, run = self.sleeper(), self.sleeper()
        runs = self.root / "terminal" / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        (runs / "server.cmd").write_text(f"folder: {self.worktree}\npid: {run.pid}\ncommand: sleep 600\n")
        self.entries.return_value = [{"sessionId": "session-id", "name": "plum", "pid": live.pid, "cwd": str(self.worktree), **more}]
        return live, run

    def said(self, act):
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            act()
        return "".join(call.args[0] for each in (out, err) for call in each.write.call_args_list)

    def nothing_ended(self, *processes):
        self.assertTrue(self.worktree.exists())
        self.assertEqual([process.poll() for process in processes], [None] * len(processes))

    def test_a_start_and_a_stop_of_another_session_leave_a_restarted_session_its_worktree(self):
        live, run = self.restarted()
        said = self.said(lambda: control.start("cherry", "claude", None))
        self.nothing_ended(live, run)
        self.assertNotIn("claude-plum", said)
        with book() as ledger:
            ledger._save({**ledger.read("claude-plum"), "pid": 2**22 + 7})
        with mock.patch.object(control, "_action", return_value=lambda name: "cherry-id"), mock.patch.object(control.herdr, "find", return_value=None):
            self.assertEqual(control.stop("cherry", "claude"), 0)
        self.nothing_ended(live, run)
        record = self.state("claude-plum")
        self.assertEqual((record["state"], record["pid"]), ("active", live.pid))
        live.kill()
        live.wait()
        control._end_record("claude", "plum", "session-id")
        self.assertEqual(self.state("claude-plum")["state"], "ended")
        self.assertIsNotNone(run.wait(5))
        self.assertFalse(self.worktree.exists())

    def test_a_session_is_found_by_its_conversation_or_by_its_name_in_the_worktree(self):
        for more in ({"name": "pear"}, {"sessionId": "after-clear", "cwd": str(self.worktree / "src")}):
            with self.subTest(more=more):
                live, run = self.restarted(**more)
                self.said(control.reap)
                self.nothing_ended(live, run)
                self.assertEqual((self.state("claude-plum")["pid"], self.state("claude-plum")["conversation"]), (live.pid, more.get("sessionId", "session-id")))
                with book() as ledger:
                    ledger.end("claude-plum", {"worktree": lambda target: None})

    def test_a_worktree_in_which_a_process_lives_stays_whatever_the_book_says(self):
        live, run = self.restarted(sessionId="other", cwd=str(self.root))
        with mock.patch.object(lifecycle, "LEAVES_WITHIN", 0.2):
            said = self.said(control.reap)
        self.nothing_ended(live, run)
        self.assertIn(f"sleep (process {live.pid}) works in it, so it stays and STEER-IT ended none of its runs. Background runs that go on: server (end it: kill -- -{run.pid}).", said)
        self.assertIn(f"git worktree remove {self.worktree}", said)

    def test_a_process_that_does_not_end_with_its_run_keeps_the_worktree(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        self.entries.return_value = []
        deaf = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(600)"], cwd=self.worktree, start_new_session=True, stdout=subprocess.PIPE)
        self.addCleanup(deaf.stdout.close)
        self.addCleanup(deaf.wait)
        self.addCleanup(deaf.kill)
        deaf.stdout.readline()
        (self.root / "terminal" / "runs" / "deaf.cmd").write_text(f"folder: {self.worktree}\npid: {deaf.pid}\ncommand: deaf\n")
        with mock.patch.object(lifecycle, "LEAVES_WITHIN", 0.2):
            said = self.said(control.reap)
        self.nothing_ended(deaf)
        self.assertIsNotNone(run.wait(5))
        self.assertIn(f"(process {deaf.pid}) works in it, so it stays. STEER-IT ended 2 of its runs", said)

    def test_nothing_ends_when_the_sessions_cannot_be_read(self):
        live, run = self.restarted()
        self.entries.side_effect = SourceError("claude agents --json failed")
        said = self.said(control.reap)
        self.nothing_ended(live, run)
        self.assertIn("skipped claude-plum: STEER-IT cannot see if the session runs, so it ended nothing: claude agents --json failed", said)
        self.assertEqual(self.state("claude-plum")["state"], "active")

    def test_nothing_ends_during_a_restart_or_after_one_that_stopped_half_way(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        self.entries.return_value = []
        with move._one_move():
            self.assertIn("moves or restarts another session now", self.said(control.reap))
        self.nothing_ended(run)
        place = state_folder() / restart.FOLDER / "plum.json"
        seen._replace(place, half_way.note("session-id", "plum", str(self.worktree), [live.pid, "1"]))
        self.assertIn("skipped claude-plum: a restart of plum goes on or stopped half way, so its worktree and the runs in it stay", self.said(control.reap))
        self.nothing_ended(run)
        with mock.patch.object(control.claude, "pid", return_value=None):
            self.assertIn("so its worktree and the runs in it stay. See it: steer restart plum.", self.said(lambda: control._clear("claude", "plum")))
        self.nothing_ended(run)
        self.assertEqual(self.state("claude-plum")["state"], "ended")

    def test_nothing_ends_when_the_start_cannot_tell_whether_it_stands_in_the_worktree(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        self.entries.return_value = []
        os.chdir(self.worktree)
        programs = self.root / "broken"
        programs.mkdir()
        (programs / "git").write_text("\0no program")
        for mode, said in ((0o755, "git could not start"), (None, "git is not on PATH")):
            (programs / "git").chmod(mode) if mode else (programs / "git").unlink()
            with self.subTest(said), mock.patch.dict(os.environ, {"PATH": str(programs)}), mock.patch.object(control.claude, "pid", return_value=None):
                with self.assertRaisesRegex(SourceError, said):
                    control._clear("claude", "plum")
            self.nothing_ended(run)
            self.assertEqual(self.state("claude-plum")["state"], "active")

    def test_a_session_listed_without_a_process_ends_only_when_claude_code_says_it_is_over(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        for state in ("done", "failed", "working", "blocked", "a new state"):
            with self.subTest(state=state):
                self.entries.return_value = [{"sessionId": "session-id", "id": "4f2a", "name": "plum", "cwd": str(self.worktree), "state": state}]
                said = self.said(control.reap)
                self.nothing_ended(run)
                self.assertIn(f"plum has no process now, but it can go on, so its worktree and the runs in it stay. Go on with it: claude attach 4f2a. Background runs that go on: server (end it: kill -- -{run.pid}).", said)
                self.assertIn(f"git worktree remove {self.worktree}", said)
        self.assertTrue(all(call.kwargs.get("every") for call in self.entries.call_args_list))
        self.entries.return_value = [{**self.entries.return_value[0], "state": "stopped"}]
        self.assertIn("ended claude-plum, whose process no longer runs.", self.said(control.reap))
        self.assertIsNotNone(run.wait(5))
        self.assertFalse(self.worktree.exists())

    def test_a_session_that_can_go_on_in_the_worktree_keeps_it_under_each_name(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        for entry in ({"name": "pear"}, {}, {"name": "pear", "cwd": str(self.worktree / "src")}):
            with self.subTest(entry=entry):
                self.entries.return_value = [{"sessionId": "other", "id": "5b3c", "cwd": str(self.worktree), "state": "done", **entry}]
                said = self.said(control.reap)
                self.nothing_ended(run)
                self.assertIn(f"{entry.get('name', 'a session without a name')} has no process now, but it can go on", said)
                self.assertIn("claude attach 5b3c", said)
                self.assertEqual(self.state("claude-plum")["state"], "active")
        self.said(lambda: control.start("cherry", "claude", None))
        self.nothing_ended(run)

    def test_a_stop_under_a_new_name_ends_the_booked_worktree(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        self.entries.return_value = [{"sessionId": "session-id", "id": "4f2a", "name": "pear", "cwd": str(self.worktree), "state": "done"}]
        self.said(lambda: control._end_record("claude", "pear", "session-id"))
        self.assertEqual(self.state("claude-plum")["state"], "ended")
        self.assertIsNotNone(run.wait(5))
        self.assertFalse(self.worktree.exists())

    def test_a_record_ends_when_its_session_has_no_process_and_no_folder(self):
        live, run = self.restarted()
        for process in (live, run):
            process.kill()
            process.wait()
        self.entries.return_value = [{"sessionId": "session-id", "id": "4f2a", "name": "plum", "cwd": str(self.worktree), "state": "done"}]
        self.worktree.rename(self.root / "elsewhere")
        self.assertIn("ended claude-plum, whose process no longer runs.", self.said(control.reap))
        self.assertEqual(self.state("claude-plum")["state"], "ended")

    def test_a_stop_of_another_session_with_the_name_leaves_the_booked_one_its_worktree(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        asleep = {"sessionId": "session-id", "id": "4f2a", "name": "plum", "cwd": str(self.worktree), "state": "done"}
        for place, reason in ((self.root, "the record is of another conversation with this name"), (self.worktree, "plum has no process now, but it can go on")):
            with self.subTest(place=place.name):
                self.entries.return_value = [asleep, {"sessionId": "second", "id": "5b3c", "name": "plum", "cwd": str(place), "state": "stopped"}]
                with mock.patch.object(control, "_action", return_value=lambda name: "second"), mock.patch.object(control.herdr, "find", return_value=None):
                    said = self.said(lambda: control.stop("plum", "claude"))
                self.nothing_ended(run)
                self.assertIn(f"plum stopped, but the record of claude-plum and its worktree stay: {reason}", said)
                self.assertEqual(self.state("claude-plum")["state"], "active")

    def test_a_stop_ends_the_worktree_of_a_conversation_that_got_a_new_id(self):
        live, run = self.restarted()
        live.kill()
        live.wait()
        self.entries.return_value = [{"sessionId": "after-clear", "id": "5b3c", "name": "plum", "cwd": str(self.worktree), "state": "stopped"}]
        self.said(lambda: control._end_record("claude", "plum", "after-clear"))
        self.assertEqual(self.state("claude-plum")["state"], "ended")
        self.assertFalse(self.worktree.exists())

    def test_a_start_refuses_when_the_conversation_of_the_name_runs_under_another_name(self):
        live, run = self.restarted(name="pear")
        with mock.patch.object(control.claude, "pid", return_value=None):
            said = self.said(lambda: self.assertEqual(control.start("plum", "claude", None), 1))
        self.nothing_ended(live, run)
        self.assertIn(f"its conversation runs in process {live.pid}", said)

    def test_a_running_session_of_the_name_refuses_the_start(self):
        os.chdir(self.worktree)
        live = self.sleeper()
        with mock.patch.object(control.claude, "pid", return_value=live.pid):
            control.start("plum", "claude", None)
            with mock.patch("sys.stderr") as err:
                self.assertEqual(control.start("plum", "claude", None), 1)
        self.assertEqual(self.started, ["plum"])
        self.assertIn("steer: plum is active. Stop it first: steer stop plum", "".join(call.args[0] for call in err.write.call_args_list))

    def test_an_unknown_pid_books_no_record(self):
        os.chdir(self.worktree)
        with mock.patch.object(control.claude, "pid", return_value=None), mock.patch("sys.stderr") as err:
            self.assertEqual(control.start("plum", "claude", None, ends_worktree=True), 0)
        with book() as ledger:
            self.assertIsNone(ledger.read("claude-plum"))
        self.assertIn("its process is unknown", "".join(call.args[0] for call in err.write.call_args_list))

    def test_steer_it_stop_removes_the_booked_worktree(self):
        os.chdir(self.worktree)
        control.start("plum", "claude", None, ends_worktree=True)
        os.chdir(self.root)
        control._end_record("claude", "plum", "session-id")
        self.assertEqual(self.state("claude-plum")["state"], "ended")
        self.assertFalse(self.worktree.exists())


class CodexBooks(Ledger):
    def setUp(self):
        super().setUp()
        self.root, self.repository, self.worktree = scratch_worktree(self)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        self.failure = None
        self.session = f"codex-p{os.getpid()}"
        patches = [
            mock.patch.object(control.herdr, "inside", return_value=False),
            mock.patch.object(control.herdr, "find", return_value=None),
            mock.patch.object(control, "_action", side_effect=lambda tool, action: getattr(self, action)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def start(self, name, sandbox, started, **task):
        started("")
        if self.failure:
            raise SourceError(self.failure)

    def stop(self, name):
        return name

    def child(self):
        process = subprocess.Popen(["sleep", "600"])
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def test_codex_start_books_its_own_process_and_worktree(self):
        os.chdir(self.worktree)
        self.assertEqual(control.start(None, "codex", None, ends_worktree=True), 0)
        record = self.state(self.session)
        self.assertEqual((record["state"], record["pid"]), ("active", os.getpid()))
        self.assertEqual(record["effects"], [{"kind": "worktree", "target": str(self.worktree.resolve()), "undone": False}])

    def test_a_codex_start_that_fails_keeps_the_worktree(self):
        os.chdir(self.worktree)
        self.failure = "codex is not on PATH"
        with mock.patch("sys.stderr"):
            self.assertEqual(control.start(None, "codex", None, ends_worktree=True), 1)
        self.assertEqual(self.state(self.session)["state"], "ended")
        self.assertTrue(self.worktree.exists())

    def test_the_parents_of_a_process_include_this_test(self):
        self.assertIn(os.getpid(), lifecycle.ancestors(self.child().pid))

    def test_codex_stop_ends_the_record_of_the_process_that_became_codex(self):
        os.chdir(self.worktree)
        control.start(None, "codex", None, ends_worktree=True)
        os.chdir(self.root)
        with mock.patch.object(control.codex, "process", return_value=self.child().pid):
            control._stop("thread-1", "codex")
        self.assertEqual(self.state(self.session)["state"], "ended")
        self.assertFalse(self.worktree.exists())

    def test_codex_stop_leaves_the_record_of_another_process(self):
        os.chdir(self.worktree)
        control.start(None, "codex", None, ends_worktree=True)
        other = subprocess.Popen(["sleep", "600"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        with book() as ledger:
            record = ledger.read(self.session)
            ledger._save({**record, "pid": other.pid})
        os.chdir(self.root)
        with mock.patch.object(control.codex, "process", return_value=self.child().pid):
            control._stop("thread-1", "codex")
        self.assertEqual(self.state(self.session)["state"], "active")
        self.assertTrue(self.worktree.exists())

    def test_codex_stop_ends_the_record_of_a_process_that_exits_when_archived(self):
        inner = self.child()
        with book() as ledger:
            ledger.create("codex-pinner", pid=inner.pid)
            ledger.start("codex-pinner", [], {})

        def archive(name):
            inner.kill()
            inner.wait()
            return name

        self.stop = archive
        with mock.patch.object(control.codex, "process", return_value=inner.pid):
            control._stop("thread-1", "codex")
        self.assertEqual(self.state("codex-pinner")["state"], "ended")

    def test_codex_stop_ends_only_the_nearest_record(self):
        os.chdir(self.worktree)
        control.start(None, "codex", None, ends_worktree=True)
        inner = self.child()
        with book() as ledger:
            ledger.create("codex-pinner", pid=inner.pid)
            ledger.start("codex-pinner", [], {})
        os.chdir(self.root)
        with mock.patch.object(control.codex, "process", return_value=inner.pid):
            control._stop("thread-2", "codex")
        self.assertEqual(self.state("codex-pinner")["state"], "ended")
        self.assertEqual(self.state(self.session)["state"], "active")
        self.assertTrue(self.worktree.exists())

    def test_an_inner_record_that_fails_the_start_check_stops_the_walk(self):
        os.chdir(self.worktree)
        control.start(None, "codex", None, ends_worktree=True)
        os.chdir(self.root)
        for booked in (None, "soon", time.time() - 3600):
            with self.subTest(booked=booked):
                inner = self.child()
                with book() as ledger:
                    ledger.create("codex-pinner", pid=inner.pid)
                    record = ledger.start("codex-pinner", [], {})
                    changed = {key: value for key, value in record.items() if key != "booked"}
                    ledger._save(changed if booked is None else {**changed, "booked": booked})
                with mock.patch.object(control.codex, "process", return_value=inner.pid):
                    control._stop("thread-2", "codex")
                self.assertEqual(self.state("codex-pinner")["state"], "active")
                self.assertEqual(self.state(self.session)["state"], "active")
                self.assertTrue(self.worktree.exists())
                with book() as ledger:
                    ledger.end("codex-pinner", {})

    def test_codex_stop_leaves_a_record_booked_before_its_pid_started(self):
        os.chdir(self.worktree)
        control.start(None, "codex", None, ends_worktree=True)
        with book() as ledger:
            record = ledger.read(self.session)
            ledger._save({**record, "booked": time.time() - 3600 * 24 * 365})
        os.chdir(self.root)
        with mock.patch.object(control.codex, "process", return_value=self.child().pid):
            control._stop("thread-1", "codex")
        self.assertEqual(self.state(self.session)["state"], "active")
        self.assertTrue(self.worktree.exists())

    def test_the_herdr_tab_gets_the_flag_as_a_flag(self):
        os.chdir(self.worktree)
        with (
            mock.patch.object(control.herdr, "inside", return_value=True),
            mock.patch.object(control.herdr, "open_tab") as tab,
            mock.patch.object(control.codex, "check"),
            mock.patch("sys.stdout"),
        ):
            self.assertEqual(control.start(None, "codex", None, ends_worktree=True), 0)
        arguments = tab.call_args.args
        self.assertIn("--ends-worktree", arguments)
        self.assertFalse(any("ends_worktree" in str(argument) for argument in arguments))


class OwnProgram(unittest.TestCase):
    def test_a_tab_runs_the_program_that_was_started_under_either_name(self):
        for name in ("steer", "steer-it", "steerly"):
            with mock.patch.object(sys, "argv", [f"/venv/bin/{name}"]):
                self.assertEqual(control._program(), f"/venv/bin/{name}")
        with mock.patch.object(sys, "argv", ["/x/steer_it/__main__.py"]):
            self.assertEqual(control._program(), "steer-it")


if __name__ == "__main__":
    unittest.main()
