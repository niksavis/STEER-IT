import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import seat, seat_hook

NOW = datetime(2026, 12, 10, 21, 0, tzinfo=UTC)
ORCH = {"pid": 10, "name": "Orchestrator", "sessionId": "0rch0000-made-up"}
ME = "0ver5eer-made-up"


def event(name="PreToolUse", **extra):
    return json.dumps({"agent_type": "overseer", "hook_event_name": name, "session_id": ME, **extra})


class Hook(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)
        self.entries = [ORCH]
        self.now = NOW
        for patch in (
            mock.patch.object(seat, "here", return_value="machine-1"),
            mock.patch.object(seat, "_now", side_effect=lambda: self.now),
            mock.patch.object(seat.claude, "_entries", side_effect=lambda: self.entries),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_other_agents_and_other_events_pass_without_a_seat_check(self):
        for raw in (
            json.dumps({"agent_type": "worker", "hook_event_name": "PreToolUse", "session_id": ME}),
            json.dumps({"hook_event_name": "PreToolUse", "session_id": ME}),
            event("PostToolUse"),
            "not json",
            "[]",
        ):
            self.assertEqual(seat_hook.answer(raw), (0, ""), raw)
        self.assertEqual(seat.read(), {})

    def test_the_first_call_admits_and_a_later_call_renews(self):
        self.assertEqual(seat_hook.answer(event("SessionStart")), (0, ""))
        self.assertEqual((seat.read()["session"], seat.read()["lease_until"]), (ME, "2026-12-10T21:15:00+00:00"))
        self.now = NOW + timedelta(minutes=10)
        self.assertEqual(seat_hook.answer(event()), (0, ""))
        self.assertEqual(seat.read()["lease_until"], "2026-12-10T21:25:00+00:00")
        self.assertEqual(seat.read()["admitted_at"], "2026-12-10T21:00:00+00:00")

    def test_a_second_overseer_is_blocked_on_a_tool_call_and_told_on_start(self):
        seat_hook.answer(event())
        other = event().replace(ME, "an0ther0-made-up")
        code, text = seat_hook.answer(other)
        self.assertEqual(code, 2)
        self.assertIn("Overseer refused: Overseer 0ver5eer on host machine-1 holds the seat until 2026-12-10T21:15:00+00:00; one Overseer at a time. If this session was stopped or released, end it. The person or the Orchestrator runs: steer overseer check", text)
        code, text = seat_hook.answer(other.replace("PreToolUse", "SessionStart"))
        self.assertEqual(code, 0)
        self.assertIn("one Overseer at a time", text)

    def test_a_released_session_is_refused_and_not_admitted_again(self):
        seat_hook.answer(event())
        seat._end(ME, NOW, "released_at")
        code, text = seat_hook.answer(event())
        self.assertEqual(code, 2)
        self.assertIn("a stopped Overseer does not restart. End this session. The Orchestrator starts a new Overseer.", text)

    def test_a_stopped_session_is_told_to_end_and_gets_no_command(self):
        seat_hook.answer(event())
        seat._end(ME, NOW, "stopped_at")
        for name, code in (("PreToolUse", 2), ("SessionStart", 0)):
            with self.subTest(event=name):
                told = seat_hook.answer(event(name))
                self.assertEqual(told[0], code)
                self.assertTrue(told[1].endswith("End this session. The Orchestrator starts a new Overseer."), told[1])
                self.assertNotIn("steer", told[1])

    def test_a_released_session_whose_seat_went_to_another_is_told_to_end_too(self):
        seat_hook.answer(event())
        seat._end(ME, NOW, "released_at")
        seat_hook.answer(event().replace(ME, "an0ther0-made-up"))
        code, text = seat_hook.answer(event())
        self.assertEqual(code, 2)
        self.assertIn("one Overseer at a time. If this session was stopped or released, end it. The person or the Orchestrator runs: steer overseer check", text)

    def test_each_refused_call_stays_refused_and_says_who_runs_the_check(self):
        seat_hook.answer(event().replace(ME, "an0ther0-made-up"))
        held = seat.read()
        no_session = json.dumps({"agent_type": "overseer", "hook_event_name": "PreToolUse"})
        cases = {
            "another holds the seat": (event(), held, [ORCH], {}),
            "subagent": (event(agent_id="a1"), {}, [ORCH], {}),
            "no session": (no_session, {}, [ORCH], {}),
            "not JSON": ('{"agent_type": "overseer", broken', {}, [ORCH], {}),
            "too large": (event() + " " * seat_hook.INPUT_MAX, {}, [ORCH], {}),
            "no Orchestrator": (event(), {}, [], {}),
            "two Orchestrators": (event(), {}, [ORCH, {**ORCH, "pid": 11, "sessionId": "0rch0001-made-up"}], {}),
            "Codex": (event(), {}, [ORCH], {"CODEX_THREAD_ID": "x"}),
            "Copilot": (event(), {}, [ORCH], {"COPILOT_AGENT_SESSION_ID": "x"}),
            "no machine id": (event(), {}, [ORCH], {"here": ""}),
            "error": (event(), OSError("disk"), [ORCH], {}),
        }
        for name, (raw, record, self.entries, variables) in cases.items():
            machine = variables.pop("here", "machine-1")
            read = {"side_effect": record} if isinstance(record, OSError) else {"return_value": record}
            with self.subTest(case=name), mock.patch.object(seat, "read", **read), mock.patch.object(seat, "here", return_value=machine), mock.patch.dict(os.environ, variables):
                code, text = seat_hook.answer(raw)
                self.assertEqual(code, 2)
                self.assertTrue(text.endswith("The person or the Orchestrator runs: steer overseer check"), text)
                self.assertNotIn("Run:", text)
                self.assertNotIn("..", text)

    def test_a_subagent_a_missing_session_and_bad_input_are_refused(self):
        code, text = seat_hook.answer(event(agent_id="a1"))
        self.assertEqual(code, 2)
        self.assertIn("runs only as the main session", text)
        code, text = seat_hook.answer(json.dumps({"agent_type": "overseer", "hook_event_name": "PreToolUse"}))
        self.assertEqual((code, text), (2, seat_hook.NO_SESSION))
        self.assertEqual(seat_hook.answer('{"agent_type": "overseer", broken'), (2, seat_hook.UNREAD))
        self.assertEqual(seat_hook.answer(event() + " " * seat_hook.INPUT_MAX), (2, seat_hook.UNREAD))
        self.assertEqual(seat.read(), {})

    def test_no_orchestrator_and_a_codex_or_copilot_session_are_refused(self):
        self.entries = []
        code, text = seat_hook.answer(event())
        self.assertEqual(code, 2)
        self.assertIn("0 live Orchestrator session(s)", text)
        self.entries = [ORCH]
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "x"}):
            code, text = seat_hook.answer(event())
        self.assertEqual(code, 2)
        self.assertIn("steer seat does not run in a Codex or Copilot session", text)
        self.assertEqual(seat.read(), {})

    def test_an_error_fails_closed_for_the_overseer_only(self):
        with mock.patch.object(seat, "read", side_effect=OSError("disk")):
            self.assertEqual(seat_hook.answer(event()), (2, seat_hook.CRASHED.format(name="OSError")))
            self.assertEqual(seat_hook.answer(json.dumps({"agent_type": "worker", "hook_event_name": "PreToolUse"})), (0, ""))
        Path(self.folder, "steer-it").mkdir()
        lock = Path(self.folder, "steer-it", seat.LOCK)
        lock.touch()
        with mock.patch.object(seat.time, "sleep") as paused:
            code, text = seat_hook.answer(event())
        self.assertEqual((code, paused.call_count), (2, seat.LOCK_TRIES))
        self.assertIn("locked by another call", text)
        os.utime(lock, (0, 0))
        with mock.patch.object(seat.time, "sleep"):
            self.assertEqual(seat_hook.answer(event()), (0, ""))
        self.assertFalse(lock.exists())

    def test_the_seat_is_bound_to_the_claude_process_above_the_hook(self):
        with mock.patch.object(seat, "claude_process", return_value={"pid": 4242, "pid_start": 99}) as found:
            seat_hook.answer(event("SessionStart"))
        found.assert_called_once_with(os.getppid())
        self.assertEqual((seat.read()["pid"], seat.read()["pid_start"]), (4242, 99))

    def test_a_session_that_resumes_under_a_new_process_keeps_the_seat(self):
        for name in ("SessionStart", "PreToolUse"):
            running, above = {100: 7}, [{"pid": 100, "pid_start": 7}]
            Path(self.folder, "steer-it", seat.FILE).unlink(missing_ok=True)
            with self.subTest(event=name), mock.patch.multiple(seat, started=running.get, gone=lambda pid, running=running: pid not in running), mock.patch.object(seat, "claude_process", side_effect=lambda _, above=above: above[-1]):
                seat_hook.answer(event("SessionStart"))
                running.pop(100)
                self.assertIn("EMPTY, since its process ended", seat.line(NOW))
                running[200] = 9
                above.append({"pid": 200, "pid_start": 9})
                self.assertEqual(seat_hook.answer(event(name)), (0, ""))
                self.assertIn("held by 0ver5eer", seat.line(NOW))
                self.assertEqual((seat.read()["pid"], seat.read()["pid_start"], seat.read()["host"]), (200, 9, "machine-1"))
                held, running[300] = seat.read(), 11
                above.append({"pid": 300, "pid_start": 11})
                for other in ("SessionStart", "PreToolUse"):
                    self.assertIn("one Overseer at a time", seat_hook.answer(event(other).replace(ME, "an0ther0-made-up"))[1])
                self.assertEqual(seat.read(), held)

    def test_a_hook_without_a_claude_process_above_keeps_the_stored_one(self):
        with mock.patch.object(seat, "claude_process", return_value={"pid": 100, "pid_start": 7}):
            seat_hook.answer(event("SessionStart"))
        with mock.patch.object(seat, "claude_process", return_value={}), mock.patch.object(seat.claude, "_entries", side_effect=AssertionError):
            self.assertEqual(seat_hook.answer(event()), (0, ""))
        self.assertEqual((seat.read()["pid"], seat.read()["pid_start"]), (100, 7))

    def test_claude_process_walks_up_to_the_first_claude_ancestor(self):
        stats = {30: ("sh", 20), 20: ("claude", 1), 40: ("bash", 1)}

        def stat(pid):
            name, parent = stats[pid]
            return f"{pid} ({name}) S {parent} " + " ".join(["0"] * 17) + f" {pid * 10} 0 0"

        with mock.patch.object(seat, "Path", side_effect=lambda text: mock.Mock(read_text=lambda **_: stat(int(text.split("/")[2])))):
            self.assertEqual(seat.claude_process(30), {"pid": 20, "pid_start": 200})
            self.assertEqual(seat.claude_process(40), {})

    def test_the_command_reads_stdin_and_a_crash_exits_2(self):
        root = Path(__file__).resolve().parents[1]
        environment = {**os.environ, "PYTHONPATH": str(root / "src")}
        done = subprocess.run([sys.executable, "-m", "steer_it", "overseer", "hook"], input=json.dumps({"agent_type": "worker"}), capture_output=True, text=True, env=environment, check=False)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        broken = Path(self.folder, "a-file")
        broken.touch()
        done = subprocess.run([sys.executable, "-m", "steer_it", "overseer", "hook"], input=event(), capture_output=True, text=True, env={**environment, "XDG_STATE_HOME": str(broken)}, check=False)
        self.assertEqual(done.returncode, 2)
        self.assertIn("Overseer refused", done.stderr)
        with mock.patch.object(sys, "stdin", io.StringIO(event(agent_id="a1"))), mock.patch.object(sys, "stderr", io.StringIO()) as said, mock.patch.object(sys, "excepthook"):
            self.assertEqual(seat_hook.run(), 2)
        self.assertIn("runs only as the main session", said.getvalue())
        with mock.patch.object(seat_hook.os, "_exit", side_effect=SystemExit) as ended, mock.patch.object(sys, "stderr", io.StringIO()) as said:
            with self.assertRaises(SystemExit):
                seat_hook.fail_closed(RuntimeError, RuntimeError("x"), None)
        ended.assert_called_once_with(2)
        self.assertEqual(said.getvalue().strip(), seat_hook.CRASHED.format(name="RuntimeError"))


if __name__ == "__main__":
    unittest.main()
