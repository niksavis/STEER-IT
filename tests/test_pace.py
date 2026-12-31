import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import json_answer, pace, pace_report

NOW = 1_800_000_000


def window(used, resets, read_at):
    return {"used_percentage": used, "resets_at": resets, "read_at": read_at, "readings": [[read_at, used]]}


class Pace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"BASICLY_USAGE_SNAPSHOT_DIR": folder.name, "XDG_STATE_HOME": str(Path(folder.name) / "state"), "XDG_CONFIG_HOME": str(Path(folder.name) / "config"), "CODEX_HOME": str(Path(folder.name) / "codex"), "COPILOT_HOME": str(Path(folder.name) / "copilot")})
        environment.start()
        self.addCleanup(environment.stop)

    def snapshot(self, name, windows, format="basicly.usage-snapshot"):
        document = {"format": format, "version": 1, "writer": name, "windows": windows}
        (self.folder / f"{name}.json").write_text(json.dumps(document))

    def run_pace(self, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), mock.patch.object(pace, "now", return_value=NOW):
            self.assertEqual(pace_report.show(), code, errors.getvalue())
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
        self.assertIn("stop at 100.0% (owner 18:00 UTC)", self.run_pace())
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

    def last(self, code=0):
        return self.run_pace(code).rstrip().splitlines()[-1]

    def config(self, text):
        path = self.folder / "config" / "steer-it" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_the_burn_of_the_last_half_hour_gives_the_projection_and_one_advice(self):
        readings = [[NOW - 3000, 40.0], [NOW - 1500, 45.0], [NOW - 300, 50.0]]
        self.snapshot("statusline", {"five_hour": {"used_percentage": 50.0, "resets_at": NOW + 7200, "read_at": NOW - 300, "readings": readings}})
        printed = self.run_pace()
        self.assertIn("; burn 14.4%/h (last 30 min), at reset 78.8%", printed)
        self.assertEqual([line for line in printed.splitlines() if "advice" in line], ["advice: Claude Code: one more (78.8% at the reset is under 95.0%, 95% of the target 100.0%)"])

    def test_from_90_percent_it_says_save_and_finish(self):
        readings = [[NOW - 1800, 80.0], [NOW - 60, 91.0]]
        self.snapshot("statusline", {"five_hour": {"used_percentage": 91.0, "resets_at": NOW + 3600, "read_at": NOW - 60, "readings": readings}})
        self.assertEqual(self.last(), "advice: Claude Code: finish (91.0% of the 5-hour window is used; save now, then finish in small steps)")

    def test_too_fast_leaves_one_worker_and_says_when_a_worker_stops(self):
        readings = [[NOW - 1800, 50.0], [NOW, 70.0]]
        self.snapshot("statusline", {"five_hour": {"used_percentage": 70.0, "resets_at": NOW + 3600, "read_at": NOW, "readings": readings}})
        self.assertEqual(
            self.last(),
            "advice: Claude Code: one fewer (110.0% at the reset is over 105.0%, 105% of the target 100.0%; a worker stops when its item is saved, and at least one goes on; one that works alone goes on without helpers)",
        )

    def test_without_recent_readings_the_window_average_is_the_burn(self):
        five = {"used_percentage": 30.0, "resets_at": NOW + 3 * 3600, "read_at": NOW - 60, "readings": [[NOW - 60, 30.0]]}
        self.snapshot("statusline", {"five_hour": five})
        self.assertIn("burn 15.0%/h (window average), at reset 75.0%", self.run_pace())

    def over_the_limit(self, first=0.0):
        self.snapshot("statusline", {
            "five_hour": {"used_percentage": 49.0, "resets_at": NOW + 4680, "read_at": NOW, "readings": [[NOW - 13320, first], [NOW - 1800, 41.9], [NOW, 49.0]]},
            "seven_day": {"used_percentage": 64.0, "resets_at": NOW + 416880, "read_at": NOW, "readings": [[NOW - 36000, 57.0], [NOW, 64.0]]},
        })

    def test_the_target_stands_in_one_line_with_its_three_numbers(self):
        self.over_the_limit()
        printed = self.run_pace()
        self.assertIn("\ntarget: 87.8% = full - (full - even) x weight, with full 100.0, even 12.6, weight 0.14\n", printed)
        self.assertIn("\ntarget from: the 7-day window was at 57.0% when this 5-hour window began, 43.0 points left; a full 5-hour window costs 14.3 points (measured in this window); 23.9 such windows until ", printed)
        self.assertTrue(printed.rstrip().endswith("\nadvice: Claude Code: one more (67.5% at the reset is under 83.4%, 95% of the target 87.8%)"))

    def test_the_last_known_cost_counts_while_a_new_window_has_none(self):
        self.over_the_limit(first=30.0)
        self.assertIn("what a full 5-hour window costs is not measured yet, so it does not count yet)", self.run_pace())
        self.over_the_limit()
        self.run_pace()
        kept = self.folder / "state" / "steer-it" / "pace-cost.json"
        self.assertEqual((json.loads(kept.read_text()), kept.stat().st_mode & 0o777), ({"claude 300/10080": 14.3}, 0o600))
        self.over_the_limit(first=30.0)
        self.assertIn("a full 5-hour window costs 14.3 points (last known)", self.run_pace())
        for text in ("{", "[]", '{"claude 300/10080": "14"}', '{"claude 300/10080": 0}', '{"claude 300/10080": NaN}', "[" * 100_000):
            with self.subTest(text[:30]):
                kept.write_text(text)
                self.assertIn("is not measured yet", self.run_pace())

    def test_a_cost_that_cannot_be_kept_changes_no_answer(self):
        self.over_the_limit()
        (self.folder / "state" / "steer-it" / "pace-cost.json").mkdir(parents=True)
        self.assertIn("(measured in this window)", self.run_pace())

    def test_old_readings_say_their_age_and_how_to_get_a_new_one(self):
        self.snapshot("statusline", {"five_hour": window(60.0, NOW + 3600, NOW - 660)})
        self.assertIn("Claude Code: the last 5-hour reading is 60.0% from 2027-01-15 07:49Z, 11 minutes old, and the limit is 10; the next answer in a Claude Code session gives a new reading.", self.run_pace(code=1))

    def test_an_old_reading_of_a_week_that_is_used_up_still_says_finish(self):
        self.snapshot("statusline", {"five_hour": window(60.0, NOW + 3600, NOW - 660), "seven_day": window(99.0, NOW + 86400, NOW - 660)})
        self.assertTrue(self.last().startswith("advice: Claude Code: finish (99.0% of the 7-day window is used; save now"))

    def test_the_rule_in_force_says_where_each_value_comes_from(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW)})
        self.assertIn('Claude Code: rule: leads = "both", long_from = 50, target = 100, hours_per_day = 24, share = "slide" (the defaults; to change them: [pace] in ', self.run_pace())
        self.settings({"weekly_guard_from_pct": 60})
        self.assertIn(f"long_from = 60, target = 100, hours_per_day = 24, share = \"slide\" (long_from: weekly_guard_from_pct in {pace.settings_path()}; the rest: defaults)", self.run_pace())
        path = self.config('[pace]\nlong_from = 70\ntarget = 90\n[pace.claude]\nshare = "full"\ntarget = 95\n[pace.codex]\ntarget = 5\n')
        self.assertIn(f'long_from = 70, target = 95, hours_per_day = 24, share = "full" (long_from: [pace] in {path}; target, share: [pace.claude] in {path}; the rest: defaults)', self.run_pace())

    def test_a_wrong_setting_names_the_value_and_the_correct_form(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW)})
        for text, told in (
            ('[pace]\nleads = "week"', "leads in [pace] is 'week'. Write one of these: leads = \"short\", leads = \"long\", leads = \"both\""),
            ("[pace]\nleads = [1]", "leads in [pace] is [1]. Write one of these"),
            ('[pace.codex]\nshare = "half"', "share in [pace.codex] is 'half'. Write one of these: share = \"slide\", share = \"even\", share = \"full\""),
            ('[pace]\ntarget = "all"', "target in [pace] is 'all'. Write a number from 1 to 100, for example target = 100"),
            ("[pace]\ntarget = 0", "target in [pace] is 0. Write a number from 1 to 100"),
            ("[pace]\ntarget = true", "target in [pace] is True. Write a number"),
            ("[pace]\nlong_from = nan", "long_from in [pace] is nan. Write a number from 0 to 100, for example long_from = 50"),
            ("[pace]\nhours_per_day = 25", "hours_per_day in [pace] is 25. Write a number from 1 to 24, for example hours_per_day = 24"),
            ("[pace]\ngoal = 1", "[pace] has no setting 'goal'. It has leads, long_from, target, hours_per_day, share, and a table for each tool: [pace.claude], [pace.codex], [pace.copilot]"),
            ("[pace.claude]\ngoal = 1", "[pace.claude] has no setting 'goal'. It has leads, long_from, target, hours_per_day, share"),
            ("[pace]\ntarget = 1" + "0" * 400, "0.... Write a number from 1 to 100"),
            ("[pace]\ntarget = 0x1" + "0" * 5000, "target in [pace] is a number with too many digits. Write a number from 1 to 100"),
            ("[pace]\nclaude = 1", "claude in [pace] is 1. It must be a table"),
            ("pace = 1", "pace is 1. It must be a table"),
            ("[pace", "cannot read "),
        ):
            with self.subTest(text):
                path = self.config(text)
                printed = self.run_pace(code=1)
                self.assertIn(told, printed)
                self.assertIn(str(path), printed)

    def test_codex_and_copilot_have_an_advice_of_their_own_with_consent(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW)})
        at = datetime.fromtimestamp(NOW - 60, UTC).isoformat()
        limits = {"primary": {"used_percent": 35.0, "window_minutes": 10080, "resets_at": NOW + 84 * 3600}, "secondary": {"used_percent": 5.0, "window_minutes": 60, "resets_at": float("inf")}}
        rollout = self.folder / "codex" / "sessions" / "2027" / "01" / "15" / "rollout-a.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text(json.dumps({"timestamp": at, "payload": {"rate_limits": limits}}) + "\n")
        events = self.folder / "copilot" / "session-state" / "one" / "events.jsonl"
        events.parent.mkdir(parents=True)
        events.write_text(json.dumps({"type": "session.shutdown", "timestamp": at, "data": {"totalNanoAiu": 190 * 10**9}}) + "\n")
        os.utime(events, (NOW, NOW))
        self.assertNotIn("Codex", self.run_pace())
        self.config("read_sessions = true\n[pace.copilot]\ntarget = 20\n")
        printed = self.run_pace()
        self.assertIn("\n7-day: 35.0% used, resets 2027-01-18 20:00Z; burn 0.42%/h (window average), at reset 70.", printed)
        self.assertIn("\nmonth: 10.0% used, resets 2027-02-01 00:00Z; burn 0.03%/h (window average), at reset 21.6%\nat least 190 of 1900 credits; STEER-IT sees only the Copilot sessions on this machine\ntarget: 20.0%\n", printed)
        advices = printed.rstrip().splitlines()[-1].split(" | ")
        self.assertEqual([each.split(" (")[0] for each in advices], ["advice: Claude Code: one more", "Codex: one more", "Copilot: one fewer"])

    def codex(self, **primary):
        self.config("read_sessions = true\n")
        limits = {"primary": {"used_percent": 35.0, "window_minutes": 10080, "resets_at": NOW + 84 * 3600} | primary, "secondary": {"used_percent": 40.0, "window_minutes": 300, "resets_at": NOW + 7200}}
        path = self.folder / "codex" / "sessions" / "2027" / "01" / "15" / "rollout-a.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"timestamp": datetime.fromtimestamp(NOW - 60, UTC).isoformat(), "payload": {"rate_limits": limits}}) + "\n")

    def test_a_broken_codex_window_is_left_out_and_stops_nothing(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW)})
        for broken in ({"window_minutes": 10**400}, {"window_minutes": 10**14, "resets_at": 10**15}, {"resets_at": 10**400}, {"used_percent": float("nan")}, {"window_minutes": 0}, {"window_minutes": -5}):
            with self.subTest(str(broken)[:40]):
                self.codex(**broken)
                printed = self.run_pace()
                self.assertIn("\n5-hour: 40.0% used", printed)
                self.assertNotIn("7-day", printed)
                self.assertIn("advice: Claude Code: one more (", printed)

    def test_one_reading_of_codex_is_not_called_the_start_of_the_window(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW)})
        self.codex(used_percent=70.0)
        self.assertIn("the 7-day window was at 70.0% in its first reading, after this 5-hour window began, and what a full 5-hour window costs is not measured yet", self.run_pace())

    def test_a_week_that_reset_is_named_and_does_not_count(self):
        self.snapshot("statusline", {"five_hour": window(41.0, NOW + 3600, NOW - 300), "seven_day": window(96.0, NOW - 120, NOW - 300)})
        self.assertIn("\ntarget: 100.0% (the 7-day window reset after this 5-hour window began, so it does not count)\n", self.run_pace())

    def test_the_json_answer_holds_the_numbers(self):
        self.over_the_limit()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(pace, "now", return_value=NOW):
            self.assertEqual(json_answer.give("pace", pace_report.show), 0)
        found = json.loads(output.getvalue())["usage"]
        self.assertEqual([(each["tool"], each["advice"], each["why"], each["window_minutes"], each["used"]) for each in found], [("claude", "one more", "speed", 300, 49.0)])
        self.assertAlmostEqual(found[0]["projected"], 67.5, delta=0.05)
        self.assertEqual((round(found[0]["target"]["percent"], 1), round(found[0]["target"]["even"], 1), found[0]["rule"]["share"]), (87.8, 12.6, "slide"))
        self.assertEqual([each["minutes"] for each in found[0]["windows"]], [300, 10080])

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

    def test_a_used_up_week_does_not_hold_back_a_short_window_that_has_room(self):
        self.weekly(89.0, 83.0)
        printed = self.run_pace()
        self.assertIn("\nseven_day today: used 6.0 since 00:00 UTC\n", printed)
        self.assertNotIn("hold", printed)
        self.assertNotIn("close idle", printed)
        self.assertIn("\nadvice: Claude Code: one more (", printed)

    def test_from_90_percent_of_the_week_the_missing_cost_is_named_and_no_worker_is_added(self):
        self.weekly(96.0, 90.0)
        printed = self.run_pace()
        self.assertIn("\ntarget: 100.0% (the 7-day window was at 90.0% when this 5-hour window began, and what a full 5-hour window costs is not measured yet, so it does not count yet)\n", printed)
        self.assertTrue(printed.endswith("\nadvice: Claude Code: steady (96.0% of the 7-day window is used, and what a full short window costs is not measured in the running one yet, so no worker is added; go on as before)\n"), printed)

    def test_a_stop_of_the_day_finishes_at_it_and_adds_nobody_near_it(self):
        day = datetime.fromtimestamp(NOW, UTC).date().isoformat()
        self.settings({"stops": {day: {"percent": 41, "source": "owner 08:00 UTC"}}})
        self.weekly(40.0, 39.0)
        self.assertIn("seven_day today: used 1.0 since 00:00 UTC, stop at 41.0% (owner 08:00 UTC)", self.run_pace())
        self.assertEqual(self.last(), "advice: Claude Code: steady (at most 2 points are left to the stop of today, 41.0%, owner 08:00 UTC)")
        self.weekly(41.0, 39.0)
        self.assertEqual(self.last(), "advice: Claude Code: finish (the 7-day window is at 41.0%, the stop of today is 41.0%, owner 08:00 UTC; save now, then finish in small steps)")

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
