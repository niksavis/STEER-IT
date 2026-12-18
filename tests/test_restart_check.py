import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "restart_check.py"


def row(key, pid, task="orchard-7", state="idle", resume=None):
    return {"id": key, "name": f"tree-{key}", "pid": pid, "task": task, "state": state, "resume": resume}


def check(before, after):
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for name, rows in (("before.json", before), ("after.json", after)):
            path = Path(folder) / name
            path.write_text(json.dumps({"version": 1, "sessions": rows}), encoding="utf-8")
            paths.append(str(path))
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), *paths], capture_output=True, text=True)
    return result.returncode, result.stdout.splitlines()[-1] if result.stdout else result.stderr


class RestartCheck(unittest.TestCase):
    def test_a_session_that_runs_again_with_its_id_and_task_continues(self):
        self.assertEqual(check([row("a1", 100)], [row("a1", 200)]), (0, "Test 3 check: PASS; 1 stopped session(s) continue or show needs resume with their task"))

    def test_a_stopped_session_that_shows_needs_resume_with_its_task_passes(self):
        after = [row("a1", None, state="stopped", resume="needs resume")]
        self.assertEqual(check([row("a1", 100)], after)[0], 0)

    def test_a_session_with_the_same_pid_was_not_stopped(self):
        self.assertEqual(check([row("a1", 100)], [row("a1", 100)]), (3, "Test 3 check: NOT TESTED; no session stopped between the two reads"))

    def test_a_session_whose_id_changed_fails(self):
        self.assertEqual(check([row("a1", 100)], [row("b2", 200)]), (1, "Test 3 check: FAIL"))

    def test_a_session_without_a_task_that_is_gone_is_neither_lost_nor_a_pass(self):
        gone = "Test 3 check: NOT TESTED; 1 session(s) are gone and had no task, repeat with no one-shot session running"
        free, good, lost = row("a1", 100, task=None), row("c3", 300), row("e5", 500)
        cases = (
            ("gone without a task beside a good one", [free, good], [row("c3", 400)], 3, gone),
            ("only gone without a task", [free], [], 3, gone),
            ("a real loss wins", [free, good, lost], [row("c3", 400)], 1, "Test 3 check: FAIL"),
            ("none gone", [free, good], [free, row("c3", 400)], 0, "Test 3 check: PASS; 1 stopped session(s) continue or show needs resume with their task"),
        )
        for name, before, after, code, line in cases:
            with self.subTest(name):
                self.assertEqual(check(before, after), (code, line))

    def test_a_session_that_lost_its_task_fails(self):
        self.assertEqual(check([row("a1", 100)], [row("a1", 200, task=None)]), (1, "Test 3 check: FAIL"))

    def test_a_session_with_another_task_fails(self):
        self.assertEqual(check([row("a1", 100)], [row("a1", 200, task="orchard-8")]), (1, "Test 3 check: FAIL"))

    def test_a_stopped_session_without_a_task_fails(self):
        after = [row("a1", None, task=None, state="stopped", resume="needs resume")]
        self.assertEqual(check([row("a1", 100)], after), (1, "Test 3 check: FAIL"))

    def test_one_failed_session_fails_the_check_beside_a_passing_one(self):
        before = [row("a1", 100), row("c3", 300)]
        after = [row("a1", 200), row("c3", 400, task=None)]
        self.assertEqual(check(before, after), (1, "Test 3 check: FAIL"))

    def test_a_session_without_a_pid_before_is_not_judged(self):
        self.assertEqual(check([row("a1", None)], [])[0], 3)

    def test_unreadable_input_names_the_right_command(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "before.json"
            bad.write_text("no json", encoding="utf-8")
            result = subprocess.run([sys.executable, "-I", str(SCRIPT), str(bad), str(bad)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("steer-it needs --json", result.stderr)


if __name__ == "__main__":
    unittest.main()
