import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import consent, live, pace, pace_report, stop
from steer_it.session import SourceError

NOW = 1_800_000_000
RESET = NOW - 5 * 3600
RESET_TEXT = "2027-01-15T03:00:00Z"
ENTRY = {"at": RESET_TEXT, "source": "owner 03:01 UTC"}
ENDS = NOW + 4 * 86400
LEFT_OUT = "weekly reset: 2027-01-15 03:00 UTC (owner 03:01 UTC); left out of the 7-day window: board (it has readings from before the reset and did not record the reset)"


def week(marks, reset_at=None):
    found = {"used_percentage": marks[-1][1], "resets_at": ENDS, "read_at": marks[-1][0], "readings": marks}
    return found if reset_at is None else {**found, "reset_at": reset_at}


def saw_the_reset(at=RESET, used=16.0):
    return week([[at, 0.0], [NOW - 30, used]], at)


def kept_the_old_percent(reset_at=None, last=NOW - 20):
    return week([[RESET - 7200, 98.0], [last, 100.0]], reset_at)


class WeeklyReset(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"BASICLY_USAGE_SNAPSHOT_DIR": folder.name, "XDG_STATE_HOME": str(self.folder / "state"), "XDG_CONFIG_HOME": str(self.folder / "config")})
        environment.start()
        self.addCleanup(environment.stop)

    def writers(self, **weeks):
        for name, seven in weeks.items():
            five = {"used_percentage": 30.0, "resets_at": NOW + 3600, "read_at": NOW - 10, "readings": [[NOW - 10, 30.0]]}
            document = {"format": pace.FORMAT, "version": pace.VERSION, "writer": name, "windows": {"five_hour": five, "seven_day": seven}}
            (self.folder / f"{name}.json").write_text(json.dumps(document))

    def settings(self, text):
        pace.settings_path().parent.mkdir(parents=True, exist_ok=True)
        pace.settings_path().write_text(text)

    def printed(self, entry=None):
        self.settings(json.dumps({} if entry is None else {"weekly_reset": entry}))
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), mock.patch.object(pace, "now", return_value=NOW):
            self.assertEqual(pace_report.show(), 0, errors.getvalue())
        return output.getvalue()

    def in_the_cockpit(self):
        with mock.patch.object(consent, "read_sessions", return_value=False):
            feed = live.Feed(NOW)
            feed.refresh(NOW)
        return feed.tools(100, NOW)[0][2].used

    def test_the_writer_that_kept_the_old_percent_is_left_out_everywhere(self):
        for missed, last, seen_at in ((None, RESET + 16, RESET), (RESET - 601, NOW - 20, RESET + 600)):
            with self.subTest(missed=missed, last=last):
                self.writers(statusline=saw_the_reset(), other=saw_the_reset(seen_at), board=kept_the_old_percent(missed, last))
                self.assertIn("\nadvice: Claude Code: finish (100.0% of the 7-day window is used; ", self.printed())
                self.assertEqual((self.in_the_cockpit(), stop.line(NOW)[1]), (100.0, True))
                printed = self.printed(ENTRY)
                self.assertIn("7-day: 16.0% used", printed)
                self.assertIn("seven_day today: used 16.0 since 03:", printed)
                self.assertEqual([line for line in printed.splitlines() if line.startswith("weekly reset")], [LEFT_OUT])
                self.assertIn("\nadvice: Claude Code: one more (", printed)
                self.assertEqual((self.in_the_cockpit(), stop.line(NOW)[1]), (16.0, False))
                chosen = pace.windows(NOW)["seven_day"]
                (self.folder / "board.json").unlink()
                self.assertEqual(pace.windows(NOW)["seven_day"], chosen)

    def test_a_writer_that_saw_the_reset_or_started_after_it_still_counts(self):
        for other in (kept_the_old_percent(RESET - 600), week([[RESET + 60, 99.0], [NOW - 30, 100.0]])):
            with self.subTest(other=other):
                self.writers(statusline=saw_the_reset(), board=other)
                printed = self.printed(ENTRY)
                self.assertIn("7-day: 100.0% used", printed)
                self.assertIn("\nweekly reset: 2027-01-15 03:00 UTC (owner 03:01 UTC); no writer is left out\n", printed)

    def test_the_source_is_printed_on_one_line_without_control_characters(self):
        self.writers(statusline=saw_the_reset())
        printed = self.printed({"at": RESET_TEXT, "source": "by" + chr(0xD800) + "\n " + chr(27) + "[2J hand"})
        self.assertIn("\nweekly reset: 2027-01-15 03:00 UTC (by? ?[2J hand); no writer is left out\n", printed)

    def test_an_entry_that_does_not_count_changes_nothing_and_says_why(self):
        shape = "it needs at, a time with its zone, and a source"
        for entry, seen_at, why in (
            (ENTRY, RESET + 601, "2027-01-15 03:00 UTC: no writer recorded a reset within 10 minutes of it"),
            ({**ENTRY, "at": "2027-01-15T08:00:00Z"}, NOW - 60, "2027-01-15 08:00 UTC is not in the past"),
            ({**ENTRY, "at": "2027-01-15T09:00:00Z"}, NOW - 60, "2027-01-15 09:00 UTC is not in the past"),
            ({**ENTRY, "at": "9999-12-31T23:59:59.999999Z"}, RESET, "9999-12-31 23:59 UTC is not in the past"),
            ({**ENTRY, "at": "2027-01-12T07:59:00Z"}, RESET, "2027-01-12 07:59 UTC is outside the running weekly window"),
            ({**ENTRY, "at": "2027-01-15 at three"}, RESET, shape),
            ({**ENTRY, "at": "2027-01-15T03:00:00"}, RESET, shape),
            ({**ENTRY, "at": "0001-01-01T00:00:00+14:00"}, RESET, shape),
            ({**ENTRY, "at": "9999-12-31T23:59:59-14:00"}, RESET, shape),
            ({**ENTRY, "at": RESET}, RESET, shape),
            ({"source": "owner"}, RESET, shape),
            ({"at": RESET_TEXT}, RESET, shape),
            ({"at": RESET_TEXT, "source": " "}, RESET, shape),
            ({"at": RESET_TEXT, "source": 3}, RESET, shape),
            (RESET_TEXT, RESET, shape),
            ([], RESET, shape),
            (False, RESET, shape),
        ):
            with self.subTest(entry=entry):
                self.writers(statusline=saw_the_reset(seen_at), board=kept_the_old_percent())
                without = self.printed()
                self.assertIn("7-day: 100.0% used", without)
                printed = self.printed(entry)
                added = [line for line in printed.splitlines() if line.startswith("weekly reset")]
                self.assertEqual(len(added), 1)
                self.assertTrue(added[0].startswith(f"weekly reset: the entry weekly_reset in {pace.settings_path()} has no effect: "), added[0])
                self.assertIn(why, added[0])
                self.assertEqual([line for line in printed.splitlines() if line not in added], without.splitlines())
                self.assertEqual(self.in_the_cockpit(), 100.0)

    def test_the_cockpit_still_shows_the_usage_when_the_settings_cannot_be_read(self):
        self.writers(statusline=saw_the_reset())
        for text in ("{", "[]", "[" * 100_000):
            with self.subTest(text=text[:2]):
                self.settings(text)
                self.assertEqual(self.in_the_cockpit(), 16.0)
                with self.assertRaisesRegex(SourceError, "pace.json"):
                    pace.settings()


if __name__ == "__main__":
    unittest.main()
