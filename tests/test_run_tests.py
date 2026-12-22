import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_tests

GOOD = "import unittest\n\n\nclass Good(unittest.TestCase):\n    def test_one(self):\n        self.assertTrue(True)\n\n    def test_two(self):\n        self.assertTrue(True)\n"
BAD = GOOD.replace("assertTrue(True)", "assertTrue(False)", 1)
ENDS = "import os\n" + GOOD.replace("self.assertTrue(True)", "os._exit(0)", 1)
LATE = "import time\n" + GOOD.replace("self.assertTrue(True)", "time.sleep(60)", 1)
UNREADABLE = "import nothing_with_this_name\n"
FEWER = GOOD + "\n\ndef setUpModule():\n    raise unittest.SkipTest('left out')\n"


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.names = [f"test_part_{number}.py" for number in range(3)]
        for name in self.names:
            (self.folder / name).write_text(GOOD)

    def result(self):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            return run_tests.main([str(self.folder)]), said.getvalue()

    def test_all_tests_run_and_pass(self):
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertIn("6 of 6 tests ran", said)

    def test_one_fault_in_any_process_fails_the_run_and_is_shown(self):
        for name in self.names:
            for fault, text, shown in ((BAD, "a failure", "AssertionError"), (ENDS, "an end without a result", "ended without a result"), (UNREADABLE, "a file that cannot be read", "nothing_with_this_name"), (FEWER, "tests that did not run", "4 tests ran, and 6 were found")):
                with self.subTest(text, name=name):
                    (self.folder / name).write_text(fault)
                    code, said = self.result()
                    self.assertEqual(code, 1, said)
                    self.assertIn(shown, said)
                    (self.folder / name).write_text(GOOD)

    def test_a_process_that_does_not_end_fails(self):
        (self.folder / self.names[0]).write_text(LATE)
        part = run_tests.run(self.folder, self.names[0], 1)
        self.assertFalse(part.passed)
        self.assertIn("no result after 1 seconds", part.output)

    def test_the_gate_runs_this_program(self):
        listed = (Path(__file__).resolve().parents[1] / "basicly.toml").read_text()
        self.assertIn('"scripts/run_tests.py"]\nmodes = ["full"]', listed)

    def test_the_program_ends_with_the_code_of_the_result(self):
        (self.folder / self.names[1]).write_text(BAD)
        program = Path(run_tests.__file__)
        self.assertEqual(subprocess.run([sys.executable, "-B", str(program), str(self.folder)], capture_output=True).returncode, 1)
