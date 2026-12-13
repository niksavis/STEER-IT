import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "hooks_check.py"
STAGES = ("pre-commit", "commit-msg", "post-commit", "post-merge", "pre-push")
LAUNCHER = '#!/bin/sh\n# basicly Lefthook launcher\nexec sh ".basicly/core/hooks/run-python.sh" "$@"\n'
STUB = '#!/bin/sh\ncall_lefthook()\n{\n  lefthook "$@"\n}\ncall_lefthook run "pre-commit" "$@"\n'


class HooksCheckTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hooks = Path(self.temp.name)
        for stage in STAGES:
            (self.hooks / stage).write_text(LAUNCHER)
            (self.hooks / stage).chmod(0o755)

    def check(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), str(self.hooks)], capture_output=True, text=True, timeout=30)

    def test_the_basicly_launchers_pass(self):
        result = self.check()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_lefthook_stub_in_place_of_a_launcher_fails_with_the_repair(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                (self.hooks / stage).write_text(STUB)
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"{stage}: not the basicly launcher", result.stderr)
                self.assertIn("basicly hooks-build", result.stderr)
                (self.hooks / stage).write_text(LAUNCHER)

    @unittest.skipIf(os.name == "nt", "git on Windows does not use the execute bit")
    def test_a_launcher_without_the_execute_bit_fails(self):
        (self.hooks / "pre-push").chmod(0o644)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("pre-push: the basicly launcher is not executable", result.stderr)

    def test_a_missing_hook_fails(self):
        (self.hooks / "commit-msg").unlink()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("commit-msg: not the basicly launcher", result.stderr)

    def test_a_lefthook_stub_kept_as_the_foreign_hook_fails(self):
        (self.hooks / "commit-msg.basicly-original").write_text(STUB)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("commit-msg.basicly-original: a lefthook stub", result.stderr)

    def test_a_foreign_hook_of_the_user_passes(self):
        (self.hooks / "pre-commit.basicly-original").write_text("#!/bin/sh\nmake lint\n")
        result = self.check()
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
