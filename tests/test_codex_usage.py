import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import codex_usage, live
from tests.test_cockpit import NOW


def limits(primary=None, secondary=None, at="1970-01-01T02:46:40Z"):
    return {"timestamp": at, "type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": {"limit_id": "codex", "primary": primary, "secondary": secondary}}}


class CodexUsageTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in sorted(self.home.rglob("*"), reverse=True) if path.is_file()])
        patcher = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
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


class CodexBarsTest(unittest.TestCase):
    def lines(self, codex, room=20):
        feed = live.Feed(NOW)
        feed.windows = {"five_hour": {"used_percentage": 50, "resets_at": NOW + 600, "read_at": NOW}}
        feed.codex = codex
        return [line.text for line in feed.lines(room, 120, NOW)]

    def test_both_tools_stand_side_by_side_and_each_bar_names_its_tool(self):
        text = self.lines({"seven_day": {"used_percentage": 25, "resets_at": NOW + 7200, "read_at": NOW - 60}})
        self.assertRegex(text[-4], r"^ claude 5 hours +█+░+  50%")
        self.assertIn("claude 7 days", text[-3])
        self.assertRegex(text[-2], r"^ codex 5 hours +not reported by Codex$")
        self.assertEqual(text[-2].index("not"), text[-1].index("█"))
        self.assertRegex(text[-1], r"^ codex 7 days +█+░+  25%  resets in 2h 00m, read 1m ago")

    def test_no_source_shows_no_number(self):
        text = self.lines(None)
        self.assertTrue(all(line.endswith("no source: no Codex session file was found") for line in text[-2:]))
        self.assertFalse(any("%" in line for line in text[-2:]))

    def test_a_reading_from_before_its_reset_is_unknown(self):
        self.assertIn("unknown: the window was reset", self.lines({"seven_day": {"used_percentage": 99, "resets_at": NOW - 1, "read_at": NOW - 9000}})[-1])

    def test_a_small_window_keeps_the_claude_bars_and_drops_the_codex_bars(self):
        text = self.lines({}, room=live.LEAST)
        self.assertEqual(len(text), live.LEAST)
        self.assertFalse(any("codex" in line for line in text))

    def test_a_refresh_reads_codex_and_drops_strange_values(self):
        feed = live.Feed(NOW)
        with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", return_value={"seven_day": {"used_percentage": float("nan"), "resets_at": NOW + 1, "read_at": NOW}}):
            feed.refresh(NOW)
        self.assertEqual(feed.codex, {})
        for error in (OSError, TypeError, OverflowError):
            with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", side_effect=error):
                feed.read_at = None
                feed.refresh(NOW)
            self.assertIsNone(feed.codex)


if __name__ == "__main__":
    unittest.main()
