import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import quiet_check

QUIET = {"sessions": 10, "seconds": 30, "waiting": 10, "cpu": 0.3, "mib": 60.0, "most_cpu": 0.3, "most_mib": 60.0, "ends": [0] * 10}


class QuietCheck(unittest.TestCase):
    def test_each_kind_of_fault_is_named_and_a_quiet_run_passes(self):
        self.assertEqual(quiet_check.failures(QUIET), [])
        for changed, said in (
            ({"waiting": 9}, "ended while its session lived"),
            ({"ends": [0] * 9 + [86]}, "woke its session or failed"),
            ({"ends": [0] * 9 + [None]}, "did not end with its session"),
            ({"most_cpu": 0.31}, "of CPU"),
            ({"most_mib": 60.1}, "MiB"),
        ):
            with self.subTest(said):
                found = quiet_check.failures({**QUIET, **changed})
                self.assertEqual(len(found), 1)
                self.assertIn(said, found[0])

    def test_a_program_that_ends_early_or_never_or_whose_look_fails_is_named(self):
        fails = quiet_check.ONE.replace('return_value={"name": name, "number": 1}', "side_effect=OSError")
        for one, warm, said in (
            ("raise SystemExit(1)", 1.0, "ended while its session lived"),
            ("import time\ntime.sleep(60)", 0.1, "did not end with its session"),
            (fails, 5.0, "ended while its session lived"),
        ):
            with self.subTest(said, one=one[:20]), mock.patch.multiple(quiet_check, ONE=one, WARM=warm, ENDS_WITHIN=0.5):
                self.assertIn(said, "\n".join(quiet_check.failures(quiet_check.measure(1, 0.1))))

    def test_outside_github_it_starts_nothing(self):
        said = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}), mock.patch.object(quiet_check, "measure") as measure, contextlib.redirect_stderr(said):
            self.assertEqual(quiet_check.main(), 2)
        measure.assert_not_called()
        self.assertIn("runs only on GitHub", said.getvalue())


if __name__ == "__main__":
    unittest.main()
