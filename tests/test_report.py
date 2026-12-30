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

from steer_it import bundle, report

MOMENT = time.gmtime(1_800_000_000)
FAKE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STEER_IT_TEST_ARGV"], "a") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
print("{}")
"""


class Report(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        tool = Path(folder.name) / "basicly"
        tool.write_text(FAKE)
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        self.calls = Path(folder.name) / "calls"
        environment = mock.patch.dict(os.environ, {"PATH": f"{folder.name}{os.pathsep}{os.environ['PATH']}", "STEER_IT_TEST_ARGV": str(self.calls), "HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("XDG_STATE_HOME", None)
        fake = mock.patch.object(bundle, "tracker", lambda verb, *rest: ["basicly", "tracker", verb, *rest])
        fake.start()
        self.addCleanup(fake.stop)

    def run_report(self, *arguments):
        printed, said = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
            code = report.write(*arguments)
        return code, printed.getvalue(), said.getvalue()

    def written(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def test_a_report_is_written_on_the_record_through_the_tracker(self):
        code, printed, _ = self.run_report("demo-cb7so", "needs-decision", "PR 55 is green.", "merge it")
        self.assertEqual(code, 0)
        [argv] = self.written()
        self.assertEqual(argv[:3], ["tracker", "comment", "demo-cb7so"])
        text = argv[3].removeprefix("--text=")
        self.assertRegex(text, r"^\[report \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\] Report on demo-cb7so: needs-decision\.\nPR 55 is green\.\nRecommended: merge it$")
        self.assertEqual(printed, text + "\n" + report.SENT_NOTHING + "\n")

    def test_the_text_matches_orch_report(self):
        self.assertEqual(report.report_text("demo-51ij3.66616", "done", "Merged.", None, MOMENT), "[report 2027-01-15T08:00:00Z] Report on demo-51ij3.66616: done.\nMerged.")

    def test_a_secret_is_refused_and_nothing_is_written(self):
        token = "ghp_" + "Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z5A"
        code, _, said = self.run_report("demo-cb7so", "working", f"the token is {token}", None)
        self.assertEqual(code, 1)
        self.assertIn("secret scanner flags this report (github-token)", said)
        self.assertEqual(self.written(), [])

    def test_wrong_input_is_refused_and_nothing_is_written(self):
        for arguments, words in (
            (("demo-cb7so", "busy", "text", None), "not one of working, done, blocked, needs-decision"),
            (("demo-cb7so", "needs-decision", "text", None), "--recommend TEXT"),
            (("demo-cb7so", "working", " ", None), "--summary TEXT"),
            (("cb7so", "working", "text", None), "is not PREFIX-ID"),
            (("demo-cb7so", "working", f"see {Path.home()}/notes", None), "names your home folder"),
        ):
            code, _, said = self.run_report(*arguments)
            self.assertEqual(code, 1, arguments)
            self.assertIn(words, said)
        self.assertEqual(self.written(), [])


if __name__ == "__main__":
    unittest.main()
