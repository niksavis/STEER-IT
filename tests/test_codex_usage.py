import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import codex_usage, copilot_usage, live
from tests.test_cockpit import NOW


def limits(primary=None, secondary=None, at="1970-01-01T02:46:40Z"):
    return {"timestamp": at, "type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": {"limit_id": "codex", "primary": primary, "secondary": secondary}}}


class CodexUsageTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in sorted(self.home.rglob("*"), reverse=True) if path.is_file()])
        (self.home / "steer-it").mkdir()
        (self.home / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        patcher = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home), "XDG_STATE_HOME": str(self.home / "state")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, *events, day="2026/12/17", name="rollout-2026-12-17T10-00-00-a.jsonl", stamp=None):
        folder = self.home / "sessions" / day
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text("".join(json.dumps(event) + "\n" for event in events))
        if stamp is not None:
            os.utime(path, (stamp, stamp))
        return path

    def test_no_session_file_is_no_source(self):
        self.assertIsNone(codex_usage.windows())

    def test_the_last_reading_of_the_newest_session_counts(self):
        week = {"used_percent": 1.0, "window_minutes": 10080, "resets_at": NOW + 3600}
        self.session(limits({**week, "used_percent": 40.0}), stamp=1)
        self.session(limits(week), limits({**week, "used_percent": 12.5}, {"used_percent": 3, "window_minutes": 300, "resets_at": NOW + 60}), name="rollout-b.jsonl", stamp=2)
        self.assertEqual(codex_usage.windows(), {"seven_day": {"used_percentage": 12.5, "resets_at": NOW + 3600, "read_at": NOW}, "five_hour": {"used_percentage": 3.0, "resets_at": NOW + 60, "read_at": NOW}})

    def test_a_session_without_a_reading_falls_back_to_an_older_one_and_bad_lines_are_skipped(self):
        self.session(limits({"used_percent": 7, "window_minutes": 10080, "resets_at": NOW + 1}), stamp=1)
        path = self.session({"type": "session_meta"}, name="rollout-b.jsonl", stamp=2)
        path.write_text(path.read_text() + '{"rate_limits": broken\n' + json.dumps(limits({"used_percent": True, "window_minutes": 10080, "resets_at": 1})) + "\n")
        self.assertEqual(codex_usage.windows(), {})
        path.write_text('{"type": "session_meta"}\n')
        self.assertEqual(codex_usage.windows()["seven_day"]["used_percentage"], 7.0)

    def test_a_resumed_session_in_an_old_folder_counts_when_it_was_written_last(self):
        self.session(limits({"used_percent": 12, "window_minutes": 10080, "resets_at": NOW + 1}), stamp=1)
        for day in ("2026/12/14", "2026/12/15", "2026/12/16"):
            self.session({"type": "session_meta"}, day=day, stamp=0)
        self.session(limits({"used_percent": 80, "window_minutes": 10080, "resets_at": NOW + 1}), day="2026/11/02", stamp=5)
        self.assertEqual(codex_usage.windows()["seven_day"]["used_percentage"], 80.0)

    def test_strange_values_are_left_out_and_never_raise(self):
        self.session(limits({"used_percent": 10**400, "window_minutes": 10080, "resets_at": 1}, {"used_percent": 1, "window_minutes": [300], "resets_at": 1}))
        self.assertEqual(codex_usage.windows(), {})

    def test_an_unknown_window_length_is_left_out(self):
        self.session(limits({"used_percent": 9, "window_minutes": 60, "resets_at": NOW + 1}))
        self.assertEqual(codex_usage.windows(), {})


class PanelTest(unittest.TestCase):
    def lines(self, codex, copilot=None, room=20, columns=170, limit=1900.0):
        feed = live.Feed(NOW)
        feed.windows = {"five_hour": {"used_percentage": 50, "resets_at": NOW + 600, "read_at": NOW}}
        feed.codex, feed.copilot, feed.limit = codex, copilot, limit
        return [line.text for line in feed.lines(room, columns, NOW)]

    def month(self, spent):
        return copilot_usage.Month(spent, 3, NOW - 86400, NOW + 3 * 86400, NOW - 120)

    def test_each_tool_has_one_row_and_the_closest_one_is_marked(self):
        claude, codex, copilot = self.lines({"seven_day": {"used_percentage": 70, "resets_at": NOW + 7200, "read_at": NOW - 60}}, self.month(26))[-3:]
        self.assertRegex(claude, r"^  claude +5h █+░+ +50%  in 10m   7d unknown: no reading of the last 10 minutes")
        self.assertRegex(codex, r"^▸ codex +5h not reported by Codex +7d █+░+ +70%  in 2h 00m +read 1m ago$")
        self.assertRegex(copilot, r"^  copilot +mo █░+ +≥1%  ≥26 of 1900 credits on this machine, resets \w+ \d+ +read 2m ago$")
        self.assertEqual(len({line.index("7d") if "7d" in line else line.index("mo") for line in (claude, codex, copilot)}), 1)

    def test_no_source_shows_no_number(self):
        codex, copilot = self.lines(None)[-2:]
        self.assertRegex(codex, r"^  codex +no source: no Codex session file was found$")
        self.assertRegex(copilot, r"^  copilot +no source: no Copilot session folder was found$")
        self.assertNotIn("%", codex + copilot)
        self.assertFalse(any(character.isdigit() for character in (codex + copilot).replace("5h", "")))

    def test_an_old_codex_reading_and_the_copilot_count_are_at_least(self):
        codex = self.lines({"seven_day": {"used_percentage": 20, "resets_at": NOW + 7200, "read_at": NOW - 700}})[-2]
        self.assertIn("≥20%", codex)
        self.assertIn("≥", self.lines({}, self.month(1900 * 0.9))[-1])

    def test_a_reading_from_before_its_reset_is_unknown(self):
        self.assertIn("7d unknown: reset at", self.lines({"seven_day": {"used_percentage": 99, "resets_at": NOW - 1, "read_at": NOW - 9000}})[-2])

    def test_the_limit_is_the_persons_and_spent_credits_fill_the_bar(self):
        self.assertIn("≥100%  ≥4000 of 3800", self.lines({}, self.month(4000), limit=3800.0)[-1])
        self.assertEqual(copilot_usage.limit({"copilot_monthly_ai_credits": 3800}), 3800.0)
        for wrong in (0, 0.4, -1, True, "many", 10**12):
            self.assertEqual(copilot_usage.limit({"copilot_monthly_ai_credits": wrong}), 1900.0)

    def test_small_windows_keep_three_tool_rows_and_narrow_ones_keep_this_machine(self):
        for room, size in ((2, 0), (3, 3), (4, 4), (5, 5)):
            self.assertEqual(len(self.lines({}, self.month(26), room=room)), size)
        codex = {"seven_day": {"used_percentage": 40, "resets_at": NOW + 7200, "read_at": NOW}, "five_hour": {"used_percentage": 70, "resets_at": NOW + 60, "read_at": NOW}}
        for columns in range(40, 201):
            lines = self.lines(codex, self.month(26), columns=columns, room=3)
            self.assertTrue(all(len(line) <= columns for line in lines), columns)
            self.assertIn("≥1%", lines[-1], columns)
            self.assertIn("70%", lines[-2], columns)
            self.assertIn("50%", lines[-3], columns)
            if columns >= 50:
                self.assertIn("this machine", lines[-1], columns)
            if "credits" in lines[-1]:
                self.assertIn("resets", lines[-1], columns)

    def test_a_row_without_source_never_pushes_the_others_out(self):
        feed = live.Feed(NOW)
        feed.windows = {"five_hour": {"used_percentage": 42, "resets_at": NOW + 600, "read_at": NOW}, "seven_day": {"used_percentage": 3, "resets_at": NOW + 7200, "read_at": NOW}}
        for columns in range(40, 201):
            claude, codex, copilot = [line.text for line in feed.lines(3, columns, NOW)]
            self.assertIn("5h", claude, columns)
            self.assertIn("42%", claude, columns)
            self.assertIn("no source", codex + copilot, columns)
            self.assertTrue(all(len(line) <= columns for line in (claude, codex, copilot)), columns)

    def test_a_refresh_reads_codex_and_copilot_and_drops_strange_values(self):
        feed = live.Feed(NOW)
        with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", return_value={"seven_day": {"used_percentage": float("nan"), "resets_at": NOW + 1, "read_at": NOW}}), mock.patch.object(copilot_usage.Reader, "month", return_value=self.month(5)):
            feed.refresh(NOW)
        self.assertEqual((feed.codex, feed.copilot.spent), ({}, 5))
        for error in (OSError, TypeError, OverflowError):
            with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", side_effect=error), mock.patch.object(copilot_usage.Reader, "month", side_effect=error):
                feed.read_at = None
                feed.refresh(NOW)
            self.assertIsNone(feed.codex)
            self.assertIsNone(feed.copilot)


if __name__ == "__main__":
    unittest.main()
