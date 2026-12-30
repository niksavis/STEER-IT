import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import pace

NOW = 1_800_000_000


def window(used, resets, read_at):
    return {"used_percentage": used, "resets_at": resets, "read_at": read_at, "readings": [[read_at, used]]}


class Pace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"BASICLY_USAGE_SNAPSHOT_DIR": folder.name, "XDG_STATE_HOME": str(Path(folder.name) / "state")})
        environment.start()
        self.addCleanup(environment.stop)

    def snapshot(self, name, windows, format="basicly.usage-snapshot"):
        document = {"format": format, "version": 1, "writer": name, "windows": windows}
        (self.folder / f"{name}.json").write_text(json.dumps(document))

    def run_pace(self, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), mock.patch.object(pace, "now", return_value=NOW):
            self.assertEqual(pace.show(), code, errors.getvalue())
        return output.getvalue() + errors.getvalue()

    def test_the_newest_fresh_reading_of_each_window_is_printed(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW - 120), "seven_day": window(95.0, NOW + 86400, NOW - 120)})
        self.snapshot("other", {"five_hour": window(43.5, NOW + 3600, NOW - 60)})
        printed = self.run_pace()
        self.assertIn("5-hour: 43.5% used, resets 2027-01-15 09:00Z", printed)
        self.assertIn("7-day: 95.0% used, resets 2027-01-16 08:00Z", printed)

    def test_a_window_read_before_a_reset_another_snapshot_saw_is_left_out(self):
        before = {"used_percentage": 100.0, "resets_at": NOW + 86400, "read_at": NOW - 1800, "readings": [[NOW - 3600, 99.0], [NOW - 1800, 100.0]]}
        after = {"used_percentage": 3.0, "resets_at": NOW + 86400, "read_at": NOW - 60, "reset_at": NOW - 900, "readings": [[NOW - 900, 2.0], [NOW - 60, 3.0]]}
        self.snapshot("board", {"five_hour": window(20.0, NOW + 3600, NOW - 60), "seven_day": before})
        self.snapshot("statusline", {"five_hour": window(20.0, NOW + 3600, NOW - 60), "seven_day": after})
        printed = self.run_pace()
        self.assertIn("7-day: 3.0% used", printed)
        self.assertIn("seven_day today: used 1.0 since", printed)

    def test_a_stop_that_was_set_is_the_stop_of_its_day(self):
        self.weekly(3.0, 2.0)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(pace, "now", return_value=NOW):
            self.assertEqual(pace.set_stop(100.0, " owner 18:00 UTC ", None), 0)
            self.assertEqual(pace.set_stop(90.0, "owner", "2027-01-16"), 0)
        self.assertIn("the stop of 2027-01-15 is 100.0% (owner 18:00 UTC)", output.getvalue())
        self.assertEqual(os.stat(pace.settings_path()).st_mode & 0o777, 0o600)
        self.assertIn("stop at 100.0% (owner 18:00 UTC; budget stop ", self.run_pace())
        self.assertEqual(json.loads(pace.settings_path().read_text())["stops"]["2027-01-16"], {"percent": 90.0, "source": "owner"})

    def test_a_wrong_stop_is_refused_and_writes_nothing(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(pace.set_stop(0.0, "owner", None), 1)
            self.assertEqual(pace.set_stop(97.0, " ", None), 1)
            self.assertEqual(pace.set_stop(97.0, "owner", "2027-13-01"), 1)
        self.assertIn("--day '2027-13-01' is not a UTC day", errors.getvalue())
        self.assertFalse(pace.settings_path().exists())

    def test_two_files_of_one_window_give_the_highest_percent_and_the_newest_reading(self):
        end = NOW + 3600
        for name, first, second, room, shown in (
            ("old file, reset one second later", window(40.0, end + 1, NOW - 7200), window(99.0, end, NOW), (99.0, True), 99.0),
            ("fresh file, reset one second later", window(40.0, end + 1, NOW - 500), window(99.0, end, NOW), (99.0, True), 99.0),
            ("old file with the higher percent", window(99.0, end, NOW - 7200), window(40.0, end + 1, NOW), (99.0, True), 40.0),
            ("two old files", window(40.0, end + 1, NOW - 7200), window(99.0, end, NOW - 3600), (99.0, False), None),
            ("a window before this one", window(99.0, NOW - 1, NOW - 60), window(3.0, end, NOW), (3.0, True), 3.0),
        ):
            for files in ((first, second), (second, first)):
                with self.subTest(name, first=files[0] is first):
                    for place, five in zip(("board", "statusline"), files):
                        self.snapshot(place, {"five_hour": five})
                    self.assertEqual(pace.five_hour(NOW), room)
                    self.assertEqual(pace.windows(NOW).get("five_hour", {}).get("used_percentage"), shown)

    def test_a_damaged_file_counts_as_unknown_and_hides_no_other_file(self):
        good, end, huge = window(20.0, NOW + 3600, NOW - 60), NOW + 3600, 10**400
        document = {"format": pace.FORMAT, "version": pace.VERSION, "writer": "damaged", "windows": {}}
        texts = {f"{key} {value!r:.12}": {**good, key: value} for key in ("used_percentage", "resets_at", "read_at", "reset_at") for value in (huge, -huge, 1e300, -1, float("nan"), float("inf"))}
        texts |= {f"reading {place} {value!r:.12}": {**good, "readings": [[value, 20.0] if place == "time" else [NOW - 60, value]]} for place in ("time", "percent") for value in (huge, 1e300, -1)}
        texts |= {
            "reset later than one window": window(20.0, NOW + 6 * 3600, NOW - 60),
            "read in a time to come": window(20.0, NOW + 3 * 3600, NOW + 2 * 3600),
            "reset in a time to come": {**good, "reset_at": NOW + 1800},
            "over 100 percent": window(101.0, end, NOW - 60),
        }
        texts = {name: json.dumps({**document, "windows": {"five_hour": five}}).encode() for name, five in texts.items()}
        whole = json.dumps({**document, "windows": {"five_hour": good}})
        texts |= {
            "deep nesting": b"[" * 200_000,
            "deep nesting in a good file": whole.replace('"version"', '"more": ' + "[" * 100_000 + "]" * 100_000 + ', "version"').encode(),
            "a number of 5000 digits": whole.replace("20.0", "9" * 5000).encode(),
            "half a file": whole[: len(whole) // 2].encode(),
            "empty": b"",
            "no text": b"\xff\xfe\x00",
        }
        for name, text in texts.items():
            with self.subTest(name):
                (self.folder / "statusline.json").unlink(missing_ok=True)
                (self.folder / "damaged.json").write_bytes(text)
                self.assertEqual((pace.five_hour(NOW), pace.windows(NOW)), ((None, False), {}))
                self.assertIn("no usage snapshot", self.run_pace(code=1))
                self.snapshot("statusline", {"five_hour": window(99.0, end - 1, NOW - 60)})
                self.assertEqual((pace.five_hour(NOW), pace.windows(NOW)["five_hour"]["used_percentage"]), ((99.0, True), 99.0))
                self.assertIn("5-hour: 99.0% used", self.run_pace())

    def test_no_fresh_five_hour_reading_is_refused_with_the_folder(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW - 601)})
        self.snapshot("forged", {"five_hour": window(10.0, NOW + 3600, NOW)}, format="other")
        self.assertIn(str(self.folder), self.run_pace(code=1))

    def test_an_empty_folder_is_refused(self):
        self.assertIn("no usage snapshot", self.run_pace(code=1))

    def test_the_burn_of_the_last_hour_and_half_hour_gives_the_projection_and_advice(self):
        readings = [[NOW - 3000, 40.0], [NOW - 1500, 45.0], [NOW - 300, 50.0]]
        five = {"used_percentage": 50.0, "resets_at": NOW + 7200, "read_at": NOW - 300, "readings": readings}
        self.snapshot("statusline", {"five_hour": five})
        printed = self.run_pace()
        self.assertIn("burn 13.3%/h (last 60 min), 15.0%/h (last 30 min), at reset 76.7%; advice: start", printed)

    def test_a_high_use_window_over_the_limit_advises_closing_idle_sessions(self):
        readings = [[NOW - 1800, 80.0], [NOW - 60, 91.0]]
        five = {"used_percentage": 91.0, "resets_at": NOW + 3600, "read_at": NOW - 60, "readings": readings}
        self.snapshot("statusline", {"five_hour": five})
        self.assertIn("advice: close idle", self.run_pace())

    def test_without_recent_readings_the_window_average_is_the_burn(self):
        five = {"used_percentage": 30.0, "resets_at": NOW + 3 * 3600, "read_at": NOW - 60, "readings": [[NOW - 60, 30.0]]}
        self.snapshot("statusline", {"five_hour": five})
        self.assertIn("burn 15.0%/h (window average), at reset 75.0%; advice: start", self.run_pace())

    def test_a_file_whose_writer_is_not_its_name_is_left_out(self):
        document = {"format": "basicly.usage-snapshot", "version": 1, "writer": "someone", "windows": {"five_hour": window(10.0, NOW + 3600, NOW)}}
        (self.folder / "statusline.json").write_text(json.dumps(document))
        self.assertIn("no usage snapshot", self.run_pace(code=1))

    def weekly(self, used, start):
        midnight = NOW - NOW % 86400
        seven = {"used_percentage": used, "resets_at": NOW + 2 * 86400, "read_at": NOW - 60, "readings": [[midnight - 3600, start], [NOW - 60, used]]}
        self.snapshot("statusline", {"five_hour": window(20.0, NOW + 3600, NOW - 60), "seven_day": seven})

    def settings(self, settings):
        pace.settings_path().parent.mkdir(parents=True, exist_ok=True)
        pace.settings_path().write_text(json.dumps(settings))

    def test_above_the_guard_the_daily_budget_and_the_close_advice_rule(self):
        self.weekly(96.0, 90.0)
        printed = self.run_pace()
        self.assertIn("7-day: 96.0% used, resets 2027-01-17 08:00Z; burn ", printed)
        self.assertIn("; advice: close idle\nseven_day today", printed)
        self.assertIn("seven_day today: used 6.0 since 00:00 UTC, budget 2.0/day ((100 - used) / days to reset), stop at 92.0% (budget stop), over daily budget", printed)
        self.assertIn("weekly guard: binds from 50% 7-day used; at 96.0% the stop rules", printed)
        self.assertTrue(printed.rstrip().endswith("advice: close idle"))

    def test_under_the_guard_the_five_hour_window_rules(self):
        self.weekly(40.0, 39.0)
        printed = self.run_pace()
        self.assertIn("weekly guard: not binding under 50% 7-day used (at 40.0%); the 5-hour window rules", printed)
        self.assertTrue(printed.rstrip().endswith("advice: start"))

    def test_a_stop_of_the_day_binds_under_the_guard_and_holds_near_it(self):
        self.weekly(40.0, 39.0)
        day = datetime.fromtimestamp(NOW, UTC).date().isoformat()
        self.settings({"stops": {day: {"percent": 41, "source": "owner 08:00 UTC"}}})
        printed = self.run_pace()
        self.assertIn("stop at 41.0% (owner 08:00 UTC; budget stop 69.0%), under today's stop", printed)
        self.assertIn("weekly guard: binds by the stop of the day (at 40.0%, guard 50%)", printed)
        self.assertTrue(printed.rstrip().endswith("advice: hold"))

    def test_a_broken_settings_file_is_refused_by_name(self):
        self.weekly(40.0, 39.0)
        self.settings({"weekly_guard_from_pct": "high"})
        self.assertIn("weekly_guard_from_pct needs a number", self.run_pace(code=1))

    def test_the_weekly_burn_is_the_rise_over_the_active_work_of_the_last_three_hours(self):
        five = {"used_percentage": 30.0, "resets_at": NOW + 3600, "read_at": NOW - 60,
                "readings": [[NOW - 3000, 10.0], [NOW - 2400, 15.0], [NOW - 1800, 20.0], [NOW - 1200, 25.0], [NOW - 60, 30.0]]}
        seven = {"used_percentage": 60.0, "resets_at": NOW + 2 * 86400, "read_at": NOW - 60,
                 "readings": [[NOW - 4 * 3600, 52.0], [NOW - 60, 60.0]]}
        self.snapshot("statusline", {"five_hour": five, "seven_day": seven})
        self.assertIn("burn 24.0%/h (active work: 0h20m of the last 3 h)", self.run_pace())

    def test_without_active_work_the_weekly_burn_is_the_window_average(self):
        five = {"used_percentage": 30.0, "resets_at": NOW + 3600, "read_at": NOW - 60, "readings": [[NOW - 60, 30.0]]}
        seven = {"used_percentage": 50.0, "resets_at": NOW + 2 * 86400, "read_at": NOW - 60, "readings": [[NOW - 60, 50.0]]}
        self.snapshot("statusline", {"five_hour": five, "seven_day": seven})
        self.assertIn("burn 0.4%/h (window average; under 15 min of active work in the last 3 h)", self.run_pace())


if __name__ == "__main__":
    unittest.main()
