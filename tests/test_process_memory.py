import resource
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import process_memory

ROOT = Path(__file__).resolve().parents[1]
SMALL = 200
MADE_UP = f"""import itertools
import unittest

from tests import process_memory

process_memory.limit({SMALL} << 20)


class MadeUp(unittest.TestCase):
    def test_a_list_without_an_end(self):
        self.rows = []
        for number in itertools.count():
            self.rows.append(f"row {{number}}")
"""
BESIDE = """import unittest


class Beside(unittest.TestCase):
    def test_a_normal_one(self):
        pass
"""
SHOWS = "import resource, tests; print(resource.getrlimit(resource.RLIMIT_DATA)[0])"


class ProcessMemory(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def test_a_list_without_an_end_fails_the_run_and_ends_no_other_process(self):
        tests = self.root / "tests"
        tests.mkdir()
        for name in ("__init__.py", "process_memory.py", "real_folders.py"):
            shutil.copy(ROOT / "tests" / name, tests)
        (tests / "test_beside.py").write_text(BESIDE)
        (tests / "test_made_up.py").write_text(MADE_UP)
        beside = subprocess.Popen(["sleep", "600"])
        self.addCleanup(beside.wait)
        self.addCleanup(beside.kill)
        both = {
            "unittest": ("-m", "unittest", "tests.test_made_up"),
            "run_tests.py": (str(ROOT / "scripts" / "run_tests.py"), str(tests)),
        }
        for way, words in both.items():
            with self.subTest(way):
                done = subprocess.run([sys.executable, "-B", *words], cwd=self.root, capture_output=True, text=True, timeout=60, check=False)
                said = done.stdout + done.stderr
                self.assertEqual(done.returncode, 1, said)
                self.assertIn("MemoryError", said)
                self.assertIsNone(beside.poll())
        self.assertRegex(said, r"(?m)^ok test_beside\.py: 1 tests in .* s, \d+ MB$")
        self.assertRegex(said, r"(?m)^FAILED test_made_up\.py: \d tests in .* s, (unknown memory|\d+ MB)$")

    def test_each_process_of_a_test_run_has_the_limit(self):
        self.assertIn(resource.getrlimit(resource.RLIMIT_DATA)[0], range(1, process_memory.MOST + 1))

    def test_a_lower_limit_of_the_person_stays(self):
        lower = 300 << 20
        done = subprocess.run([sys.executable, "-B", "-c", SHOWS], cwd=ROOT, capture_output=True, text=True, timeout=60, check=True, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_DATA, (lower, resource.getrlimit(resource.RLIMIT_DATA)[1])))
        self.assertEqual(int(done.stdout), lower)
