import contextlib
import io
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_tests

PASSES = "self.assertTrue(True)"
GOOD = f"import os\nimport time\nimport unittest\n\n\nclass Good(unittest.TestCase):\n    def test_one(self):\n        {PASSES}\n\n    def test_two(self):\n        {PASSES}\n"
UNREADABLE = "import nothing_with_this_name\n"
FEWER = GOOD + "\n\ndef setUpModule():\n    raise unittest.SkipTest('left out')\n"


def second(text):
    first, last = GOOD.rsplit(PASSES, 1)
    return first + text + last


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.names = [f"test_part_{number}.py" for number in range(3)]
        for name in self.names:
            (self.folder / name).write_text(GOOD)
        self.enterContext(mock.patch.dict(run_tests.SHARES, {self.names[0]: 2}, clear=True))

    def result(self):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            return run_tests.main(self.folder), said.getvalue()

    def test_all_tests_run_once_and_pass(self):
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertIn("6 of 6 tests ran, 0 of them skipped", said)
        self.assertEqual(said.count(": 1 tests in"), 2)
        self.assertEqual(said.count(": 2 tests in"), 2)

    def test_one_fault_in_any_process_fails_the_run_and_is_shown(self):
        fails, ends = "self.fail('planted')", "os._exit(0)"
        faults = {
            "the first test fails": (GOOD.replace(PASSES, fails, 1), "planted"),
            "the second test fails": (second(fails), "planted"),
            "the first process ends without a result": (GOOD.replace(PASSES, ends, 1), "ended with code 0 and without a result"),
            "the second process ends without a result": (second(f"print('Ran 2 tests in 0.1s', flush=True) or {ends}"), "ended with code 0 and without a result"),
            "a failure that the end of the process hides": ("import atexit\n" + second(f"atexit.register(os._exit, 0) and {fails}"), "planted"),
            "the process ends with another code after its tests": ("import atexit\n" + second("atexit.register(os._exit, 3)"), "the tests passed, and then the process ended with code 3"),
            "the file cannot be read": (UNREADABLE, "nothing_with_this_name"),
            "the tests do not run": (FEWER, "did not run: "),
        }
        for name in self.names:
            for fault, (text, shown) in faults.items():
                with self.subTest(fault, name=name):
                    (self.folder / name).write_text(text)
                    code, said = self.result()
                    self.assertEqual(code, 1, said)
                    self.assertIn(shown, said)
            (self.folder / name).write_text(GOOD)

    def test_a_part_that_is_left_out_fails_the_run(self):
        todo = run_tests.parts(self.folder)
        self.assertEqual(len(todo), 4)
        for gone in todo:
            with self.subTest(str(gone)), mock.patch.object(run_tests, "parts", return_value=[part for part in todo if part != gone]):
                code, said = self.result()
                self.assertEqual(code, 1, said)
                self.assertIn(f"did not run: {gone.name.removesuffix('.py')}.Good.test_", said)

    def test_a_lost_test_and_a_second_run_of_another_do_not_cancel(self):
        inner = self.folder / "inner"
        inner.mkdir()
        (inner / "__init__.py").write_text(GOOD)
        (inner / "test_lost.py").write_text(GOOD.replace(PASSES, "self.fail('planted')"))
        code, said = self.result()
        self.assertEqual(code, 1, said)
        self.assertIn("did not run: inner.test_lost.Good.test_one, inner.test_lost.Good.test_two", said)
        self.assertIn("discovery does not list them: inner.Good.test_one", said)

    def test_a_folder_without_tests_fails(self):
        for name in self.names:
            (self.folder / name).unlink()
        code, said = self.result()
        self.assertEqual(code, 1, said)
        self.assertIn("there are no tests", said)

    def test_text_and_children_of_a_passing_test_change_nothing(self):
        child = "import subprocess; print('Ran 5 tests in 1s'); subprocess.Popen(['sleep', '5'])"
        (self.folder / self.names[1]).write_text(GOOD.replace(PASSES, child, 1))
        began = time.monotonic()
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_skipped_test_is_counted_and_named(self):
        (self.folder / self.names[1]).write_text(second("self.skipTest('not here')"))
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertIn(f"ok {self.names[1]}: 2 tests in", said)
        self.assertIn("6 of 6 tests ran, 1 of them skipped", said)

    def test_a_process_that_does_not_end_fails(self):
        (self.folder / self.names[1]).write_text(second("time.sleep(60)"))
        result = run_tests.run(self.folder, run_tests.Part(self.names[1]), 1)
        self.assertFalse(result.passed)
        self.assertIn("no result after 1 seconds", result.output)

    def test_a_process_that_does_not_end_after_its_tests_fails_and_says_so(self):
        (self.folder / self.names[1]).write_text(GOOD.replace(PASSES, "__import__('threading').Thread(target=time.sleep, args=(60,)).start()", 1))
        result = run_tests.run(self.folder, run_tests.Part(self.names[1]), 2)
        self.assertFalse(result.passed)
        self.assertIn("the tests passed, and then the process did not end in 2 seconds", result.output)

    def test_the_program_ends_with_the_code_of_the_result(self):
        for text, code in ((GOOD, 0), (second("self.fail()"), 1)):
            with self.subTest(code=code):
                (self.folder / self.names[1]).write_text(text)
                self.assertEqual(subprocess.run([sys.executable, "-B", run_tests.__file__, str(self.folder)], capture_output=True).returncode, code)

    def test_the_gate_runs_this_program(self):
        listed = (Path(__file__).resolve().parents[1] / "basicly.toml").read_text()
        self.assertIn('"scripts/run_tests.py"]\nmodes = ["full"]', listed)
