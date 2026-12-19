import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, facts


class TrunLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "bin").mkdir()
        self.prompt = self.root / "prompt.md"
        self.prompt.write_text("water the trees")

    def told(self, prompt):
        with mock.patch.dict(os.environ, {"PATH": str(self.root / "bin")}), mock.patch.object(claude, "run_as_itself") as run:
            claude.open_here("plum", prompt)
        return list(run.call_args.args)

    def system(self, options):
        found = [option.removeprefix("--append-system-prompt=") for option in options if option.startswith("--append-system-prompt=")]
        return found[0].splitlines() if found else []

    def test_a_worker_is_told_to_use_trun_only_when_trun_is_on_path(self):
        for prompt in (None, str(self.prompt)):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.system(self.told(prompt)).count(claude.TRUN), 0)
        trun = self.root / "bin" / "trun"
        trun.write_text("#!/bin/sh\n")
        trun.chmod(0o755)
        for prompt in (None, str(self.prompt)):
            with self.subTest(prompt=prompt):
                options = self.told(prompt)
                self.assertEqual(self.system(options).count(claude.TRUN), 1)
                self.assertEqual(options[-1].endswith("water the trees"), prompt is not None)
        self.assertEqual(self.system(self.told(None)), [facts.NOTICE, claude.TRUN])

    def test_the_trun_line_names_the_claude_code_limit(self):
        self.assertIn("-a at most 590", claude.TRUN)
        self.assertIn("Bash tool timeout above it", claude.TRUN)
        self.assertNotIn("\n", claude.TRUN)


if __name__ == "__main__":
    unittest.main()
