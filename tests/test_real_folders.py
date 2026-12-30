import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = {
    "a write of the state": "kept_tabs._write('', [])",
    "a read of the state": "(session.state_folder() / 'tabs.json').open()",
    "a write that a broad except hides": "hidden()",
    "a folder of the engine": "engine.folder().mkdir(parents=True)",
    "a call of the engine": "subprocess.run(['true', '-S', str(engine.folder() / 'engine')])",
    "a child with the real state": "subprocess.run([sys.executable, '-m', 'steer_it', '--version'], env=REAL)",
}
MODULE = """\
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import tests
from steer_it import engine, kept_tabs, session

REAL = {**os.environ, "XDG_STATE_HOME": os.environ["REAL_STATE"], "XDG_RUNTIME_DIR": os.environ["REAL_RUNTIME"]}


def hidden():
    try:
        kept_tabs._write("", [])
    except BaseException:
        pass


class One(unittest.TestCase):
    def test_one(self):
        with mock.patch.dict(os.environ, {{}} if {own} else REAL):
            {line}
"""


class RealFolders(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state, self.runtime = self.root / "home" / ".local" / "state", self.root / "run"
        for folder in (self.state, self.runtime):
            folder.mkdir(parents=True)

    def _run(self, line: str, own: bool, *command: str) -> subprocess.CompletedProcess[str]:
        (self.root / "test_made_up.py").write_text(MODULE.replace("{{}}", "{}").replace("{own}", str(own)).replace("{line}", textwrap.dedent(line)))
        places = {"HOME": str(self.root / "home"), "XDG_RUNTIME_DIR": str(self.runtime), "REAL_STATE": str(self.state), "REAL_RUNTIME": str(self.runtime)}
        environment = {name: value for name, value in os.environ.items() if name != "XDG_STATE_HOME"} | places | {"PYTHONPATH": os.pathsep.join([str(self.root), str(ROOT / "src"), str(ROOT)])}
        return subprocess.run([sys.executable, "-B", *command], env=environment, cwd=ROOT, capture_output=True, text=True)

    def test_a_test_that_uses_a_real_folder_of_the_person_fails_and_changes_nothing(self):
        for name, line in CASES.items():
            with self.subTest(name):
                done = self._run(line, False, "-m", "unittest", "test_made_up")
                self.assertNotEqual(done.returncode, 0, done.stderr)
                self.assertIn("of the person", done.stderr)
                self.assertEqual([*self.state.iterdir(), *self.runtime.iterdir()], [])

    def test_a_test_without_folders_of_its_own_gets_throwaway_ones(self):
        for name, line in CASES.items():
            if "REAL" in line or "open()" in line:
                continue
            with self.subTest(name):
                done = self._run(line, True, "-m", "unittest", "test_made_up")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual([*self.state.iterdir(), *self.runtime.iterdir()], [])

    def test_a_test_in_a_removed_folder_can_still_use_other_files(self):
        done = self._run("gone = tempfile.mkdtemp(); os.chdir(gone); os.rmdir(gone); open(os.environ['XDG_STATE_HOME'] + '/x', 'w').close(); self.assertRaises(FileNotFoundError, open, 'x')", True, "-m", "unittest", "test_made_up")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_test_run_of_the_gates_has_the_guard(self):
        for asked in ("tests", str(ROOT / "tests")):
            with self.subTest(asked):
                look = f"import sys; sys.argv = ['run_tests.py']; sys.path.insert(0, 'scripts'); import run_tests; run_tests.guard({asked!r}); print(hasattr(sys, 'steer_it_tests_keep_out'))"
                self.assertEqual(self._run("pass", True, "-c", look).stdout, "True\n")


if __name__ == "__main__":
    unittest.main()
