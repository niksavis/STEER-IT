import resource
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import process_memory

ROOT = Path(__file__).resolve().parents[1]
SMALL = 300
MADE_UP = f"""import itertools
import subprocess
import sys
import unittest

from tests import process_memory

process_memory.limit({SMALL} << 20)
ENDLESS = "tuple(range(10**9))"


class MadeUp(unittest.TestCase):
    def test_1_a_list_without_an_end(self):
        next(key for key in ("a", *(f"a{{number}}" for number in itertools.count(2))) if key == "b")

    def test_2_the_same_in_a_part_of_a_test(self):
        with self.subTest("part"):
            list(itertools.count())

    def test_3_a_program_that_the_test_starts(self):
        done = subprocess.run([sys.executable, "-c", ENDLESS], capture_output=True, text=True)
        self.assertIn("MemoryError", done.stderr)

    def test_4_the_next_test_still_runs(self):
        print("the next test ran", flush=True)
"""


class ProcessMemory(unittest.TestCase):
    def setUp(self):
        self.addCleanup(resource.setrlimit, resource.RLIMIT_DATA, resource.getrlimit(resource.RLIMIT_DATA))

    def test_each_test_process_has_the_limit(self):
        self.assertLessEqual(resource.getrlimit(resource.RLIMIT_DATA)[0], process_memory.MOST)

    def test_a_lower_limit_of_the_person_stays(self):
        process_memory.limit(process_memory.MOST // 2)
        process_memory.limit()
        self.assertEqual(resource.getrlimit(resource.RLIMIT_DATA)[0], process_memory.MOST // 2)

    def test_only_the_test_without_an_end_fails_and_it_names_the_limit(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "tests").mkdir()
        for name in ("__init__.py", "process_memory.py", "real_folders.py"):
            shutil.copy(ROOT / "tests" / name, folder / "tests")
        (folder / "tests/test_made_up.py").write_text(MADE_UP)
        for way in (["-m", "unittest", "tests.test_made_up"], [str(ROOT / "scripts/run_tests.py"), "tests"]):
            with self.subTest(way[0]):
                done = subprocess.run([sys.executable, "-B", *way], cwd=folder, capture_output=True, text=True, timeout=60)
                said = done.stdout + done.stderr
                self.assertEqual(done.returncode, 1, said)
                self.assertIn("Ran 4 tests", said)
                self.assertIn("FAILED (errors=2)", said)
                self.assertEqual(said.count(process_memory.WHY.format(size=SMALL)), 2, said)
                self.assertIn("the next test ran", said)


if __name__ == "__main__":
    unittest.main()
