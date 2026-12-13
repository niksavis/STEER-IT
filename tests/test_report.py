import contextlib
import io
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steerly import report

MOMENT = time.gmtime(1_800_000_000)
FAKE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STEERLY_TEST_ARGV"], "a") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
"""


class Report(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        tool = Path(folder.name) / "basicly"
        tool.write_text(FAKE)
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        self.calls = Path(folder.name) / "calls"
        environment = mock.patch.dict(os.environ, {"PATH": f"{folder.name}{os.pathsep}{os.environ['PATH']}", "STEERLY_TEST_ARGV": str(self.calls)})
        environment.start()
        self.addCleanup(environment.stop)

    def run_report(self, *arguments):
        printed, said = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
            code = report.write(*arguments)
        return code, printed.getvalue(), said.getvalue()

    def written(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def test_a_report_is_written_on_the_record_through_basicly_tracker_write(self):
        code, printed, _ = self.run_report("steerly-cb7so", "needs-decision", "PR 55 is green.", "merge it")
        self.assertEqual(code, 0)
        [argv] = self.written()
        self.assertEqual(argv[:6], ["tracker", "write", "--", "comments", "add", "steerly-cb7so"])
        self.assertRegex(argv[6], r"^\[report \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\] Report on steerly-cb7so: needs-decision\.\nPR 55 is green\.\nRecommended: merge it$")
        self.assertEqual(printed, argv[6] + "\n" + report.SENT_NOTHING + "\n")

    def test_the_text_matches_orch_report(self):
        self.assertEqual(report.report_text("steerly-51ij3.66616", "done", "Merged.", None, MOMENT), "[report 2027-01-15T08:00:00Z] Report on steerly-51ij3.66616: done.\nMerged.")

    def test_a_secret_is_refused_and_nothing_is_written(self):
        token = "ghp_" + "Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z5A"
        code, _, said = self.run_report("steerly-cb7so", "working", f"the token is {token}", None)
        self.assertEqual(code, 1)
        self.assertIn("secret scanner flags this report (github-token)", said)
        self.assertEqual(self.written(), [])

    def test_wrong_input_is_refused_and_nothing_is_written(self):
        for arguments, words in (
            (("steerly-cb7so", "busy", "text", None), "not one of working, done, blocked, needs-decision"),
            (("steerly-cb7so", "needs-decision", "text", None), "--recommend TEXT"),
            (("steerly-cb7so", "working", " ", None), "--summary TEXT"),
            (("cb7so", "working", "text", None), "is not PREFIX-ID"),
            (("steerly-cb7so", "working", f"see {Path.home()}/notes", None), "names your home folder"),
        ):
            code, _, said = self.run_report(*arguments)
            self.assertEqual(code, 1, arguments)
            self.assertIn(words, said)
        self.assertEqual(self.written(), [])


if __name__ == "__main__":
    unittest.main()
