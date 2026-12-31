import re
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
ROOM = 160
MADE_UP = f"""import asyncio
import itertools
import subprocess
import sys
import unittest

from tests import process_memory

process_memory.ROOM = {ROOM} << 20
process_memory.limit({SMALL} << 20)
KEPT = []
ENDLESS = "tuple(range(10**9))"


def fill(rows):
    for number in itertools.count():
        rows.append(f"row {{number}}")


class AClassThatKeepsItsList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = []
        fill(cls.rows)

    def test_never(self):
        pass


class MadeUp(unittest.TestCase):
    def test_1_a_list_without_an_end(self):
        next(key for key in ("a", *(f"a{{number}}" for number in itertools.count(2))) if key == "b")

    def test_2_the_same_in_a_part_of_a_test(self):
        with self.subTest("part"):
            list(itertools.count())

    def test_3_a_program_that_the_test_starts(self):
        done = subprocess.run([sys.executable, "-c", ENDLESS], capture_output=True, text=True)
        self.assertIn("MemoryError", done.stderr)

    def test_4_a_list_that_the_test_keeps(self):
        self.rows = []
        fill(self.rows)

    def test_5_the_next_test_still_runs(self):
        self.assertEqual(len(bytearray(50 << 20)), 50 << 20)
        print("ran after the list on self", flush=True)

    def test_6_a_list_that_the_module_keeps(self):
        fill(KEPT)

    def test_7_the_next_test_still_runs(self):
        self.assertEqual(len(bytearray(50 << 20)), 50 << 20)
        print("ran after the list in the module", len(KEPT) > 0, flush=True)

    def test_8_a_chain_that_the_test_keeps(self):
        self.last = None
        while True:
            self.last = (self.last,)

    def test_9_another_error_because_of_it(self):
        self.rows = []
        try:
            fill(self.rows)
        except MemoryError as error:
            raise RuntimeError("no answer") from error


class MadeUpLater(unittest.IsolatedAsyncioTestCase):
    async def test_1_a_task_of_a_group(self):
        self.rows = []
        async with asyncio.TaskGroup() as group:
            group.create_task(self.fill())

    async def fill(self):
        fill(self.rows)

    async def test_2_a_plain_failure(self):
        self.fail("plain")
"""


class ProcessMemory(unittest.TestCase):
    def setUp(self):
        self.addCleanup(resource.setrlimit, resource.RLIMIT_DATA, resource.getrlimit(resource.RLIMIT_DATA))

    def test_each_test_process_has_the_limit(self):
        self.assertLessEqual(resource.getrlimit(resource.RLIMIT_DATA)[0], process_memory.MOST)

    def test_a_lower_limit_of_the_person_stays(self):
        run = "import resource; from tests import process_memory; process_memory.limit(); print(resource.getrlimit(resource.RLIMIT_DATA)[0] >> 20)"
        start = f"import os, resource, sys; resource.setrlimit(resource.RLIMIT_DATA, ({SMALL} << 20, resource.getrlimit(resource.RLIMIT_DATA)[1])); os.execv(sys.executable, [sys.executable, '-B', '-c', {run!r}])"
        done = subprocess.run([sys.executable, "-c", start], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.stdout, done.returncode), (f"{SMALL}\n", 0), done.stderr)

    def test_only_the_tests_without_an_end_fail_and_they_name_the_limit(self):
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
                self.assertIn("Ran 11 tests", said)
                self.assertIn("FAILED (failures=1, errors=8)", said)
                sizes = [int(size) for size in re.findall(re.escape(process_memory.WHY).replace(r"\{size\}", r"(\d+)"), said)]
                self.assertEqual((len(sizes), min(sizes)), (8, SMALL), said)
                self.assertLessEqual(max(sizes), SMALL + 2 * ROOM, said)
                self.assertIn("ran after the list on self", said)
                self.assertIn("ran after the list in the module True", said)


if __name__ == "__main__":
    unittest.main()
