import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from steer_it import brief, deferred, status
from steer_it.session import SourceError

TODAY = date(2026, 12, 11)


def held(record, *comments):
    return {"record": record, "status": "deferred", "comments": list(comments)}


class Line(unittest.TestCase):
    def test_each_deferred_record_shows_its_reopen_trigger(self):
        for comments, line in (
            (("[note] older", "[reopen 2026-12-15] measurement date"), "reopen 2026-12-15 (measurement date)"),
            (("[reopen on first live one-tool worker start]",), "reopen on first live one-tool worker start"),
            (("[reopen on " + "long " * 30 + "event]",), "reopen on " + "long " * 30 + "event"),
            (("[standing] the facts lane stays open",), "standing (the facts lane stays open)"),
            (("[standing 2026-12-11T17:15Z dev] the facts lane stays open",), "standing (the facts lane stays open)"),
            (("[reopen 2026-12-15] first", "[standing] now standing", "[note] later"), "standing (now standing)"),
            (("[deferred 2026-12-10T20:55Z dev] parked",), "no reopen trigger"),
            ((), "no reopen trigger"),
            (("[reopen soon] maybe",), "no reopen trigger (unreadable: [reopen soon])"),
        ):
            with self.subTest(comments=comments):
                self.assertEqual(deferred.line(held("ws-a", *comments), TODAY), f"deferred ws-a: {line}")

    def test_a_date_of_today_or_earlier_is_due_and_names_the_command(self):
        for day in ("2026-12-11", "2026-12-01"):
            self.assertEqual(
                deferred.line(held("ws-a", f"[reopen {day}] measurement date"), TODAY),
                f"deferred ws-a: DUE, reopen {day} has come (measurement date); run: steer ledger update ws-a --status open",
            )

    def test_a_long_reason_is_cut_to_one_line_without_control_characters(self):
        shown = deferred.line(held("ws-a", "[standing] \x1b[31m" + "word " * 60 + "\nsecond line"), TODAY)
        self.assertLessEqual(len(shown), 140)
        self.assertTrue(shown.isprintable())


class Status(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        self.tracker({"records": [held("ws-b", "[reopen 2099-12-15] measurement date")]})
        for patch in (
            mock.patch.object(status.overload, "line", return_value=""),
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": str(self.root / "state"), "PATH": f"{self.root / 'bin'}:/usr/bin:/bin"}, clear=True),
            mock.patch.object(deferred.goal.bundle, "tracker", lambda verb, *rest: ["basicly", "tracker", verb, *rest]),
            mock.patch.object(status.needs, "collect", return_value=([], [])),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)

    def tracker(self, answer, code=0):
        program = self.root / "bin" / "basicly"
        program.parent.mkdir(exist_ok=True)
        (self.root / "answer.json").write_text(json.dumps(answer))
        program.write_text(f'#!/bin/sh\necho "$@" > {self.root}/called\ncat {self.root}/answer.json\necho broken ledger >&2\nexit {code}\n')
        program.chmod(0o755)

    def printed(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(status.run(), 0)
        return output.getvalue()

    def test_status_lists_the_deferred_records_after_the_seat_line(self):
        lines = self.printed().splitlines()
        self.assertEqual(lines[-1], "deferred ws-b: reopen 2099-12-15 (measurement date)")
        self.assertTrue(lines[-2].startswith("Overseer seat:"))
        self.assertEqual((self.root / "called").read_text(), "tracker list --status deferred\n")

    def test_brief_shows_the_same_line(self):
        text, _ = status.lines()
        self.assertIn("deferred ws-b: reopen 2099-12-15 (measurement date)", brief.render("ws-1", [], text.splitlines(), [], []))

    def test_a_tracker_that_fails_gives_one_line_and_keeps_the_status(self):
        self.tracker({}, code=1)
        lines = self.printed().splitlines()
        self.assertEqual(lines[-1], "deferred records: cannot read the tracker (the tracker refused: broken ledger)")
        with mock.patch.object(deferred.goal.Ledger, "deferred", side_effect=SourceError("no\nanswer")):
            self.assertEqual(self.printed().splitlines()[-1], "deferred records: cannot read the tracker (no answer)")

    def test_tracker_output_that_is_no_text_gives_one_line(self):
        (self.root / "bin" / "basicly").write_text("#!/bin/sh\nprintf '{\"records\": [\\377]}'\n")
        self.assertIn("deferred records: cannot read the tracker (", self.printed().splitlines()[-1])

    def test_a_broken_workspace_file_gives_one_line(self):
        (self.root / ".steer-it" / "workspace.toml").write_text("version = [")
        self.assertIn("deferred records: cannot read the workspace (", self.printed().splitlines()[-1])

    def test_status_still_prints_in_a_folder_that_was_deleted(self):
        gone = self.root / "lane"
        gone.mkdir()
        os.chdir(gone)
        gone.rmdir()
        self.assertTrue(self.printed().splitlines()[-1].startswith("Overseer seat:"))

    def test_a_tracker_that_does_not_answer_is_cut_off(self):
        (self.root / "bin" / "basicly").write_text("#!/bin/sh\nexec sleep 30\n")
        began = time.monotonic()
        with mock.patch.object(deferred.goal, "DEFERRED_SECONDS", 0.1):
            self.assertIn("deferred records: cannot read the tracker (the tracker gave no answer", self.printed())
        self.assertLess(time.monotonic() - began, 10)

    def test_outside_a_workspace_and_in_a_codex_session_no_line_and_no_tracker_call(self):
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t1"}):
            self.assertNotIn("deferred", self.printed())
        (self.root / ".steer-it" / "workspace.toml").unlink()
        self.assertNotIn("deferred", self.printed())
        self.assertFalse((self.root / "called").exists())


if __name__ == "__main__":
    unittest.main()
