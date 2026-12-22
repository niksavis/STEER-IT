import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, live, pace
from steer_it.session import Group
from tests.test_cockpit import NOW, one


def window(used, resets_in=3600, read_ago=120):
    return {"used_percentage": used, "resets_at": NOW + resets_in, "read_at": NOW - read_ago}


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.view = cockpit.View()
        self.feed = live.Feed(NOW)
        config = tempfile.TemporaryDirectory()
        self.addCleanup(config.cleanup)
        (Path(config.name) / "steer-it").mkdir()
        (Path(config.name) / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        for patcher in (mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": config.name, "XDG_STATE_HOME": str(Path(config.name) / "state")}), mock.patch.object(live.codex_usage, "windows", return_value=None), mock.patch.object(live.copilot_usage.Reader, "month", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def see(self, now, *sessions, told=None):
        self.view.update(list(sessions), cockpit.identities(list(sessions)), lambda one: one.folder, lambda one: (told or {}).get(one.name, {}), lambda one: [])
        self.feed.update(self.view.rows, now)

    def text(self, room=20, columns=120, now=NOW):
        return [line.text for line in self.feed.lines(room, columns, now)]

    def test_live_shows_one_lane_per_session_above_the_usage(self):
        self.see(NOW, one("fig", Group.IDLE), one("lime", Group.IDLE))
        for second in range(1, 120):
            self.see(NOW + second, one("fig", Group.WORKING if 30 <= second < 90 else Group.IDLE), one("lime", Group.IDLE))
        lines = self.text(room=12, now=NOW + 120)
        self.assertTrue(lines[1].startswith("━━ LIVE since"))
        self.assertRegex(lines[2].replace("┊", "").replace("┈", ""), r"^  fig +▁+▆+▁+   ○ idle 0m +1 turn · 1m work$")
        self.assertTrue(lines[3].startswith("  lime "))
        self.assertTrue(any(line.startswith("━━ USAGE") for line in lines))

    def test_a_strange_snapshot_never_ends_the_cockpit(self):
        for found in ({"five_hour": window(73, resets_in=-1e17)}, {"five_hour": {**window(73), "read_at": float("nan")}}, {"five_hour": None}):
            with self.subTest(found=found), mock.patch.object(pace, "windows", return_value=found):
                self.feed.read_at = None
                self.feed.refresh(NOW)
                self.assertEqual(self.feed.windows, {})
                self.assertIn("unknown", next(line for line in self.text() if "claude" in line))
        with mock.patch.object(pace, "windows", side_effect=RecursionError):
            self.feed.read_at = None
            self.feed.refresh(NOW)

    def test_usage_shows_percent_reset_and_age(self):
        self.feed.windows = {"five_hour": window(73), "seven_day": window(90, 4 * 86400 + 7200)}
        lines = self.text(room=5)
        self.assertEqual(len(lines), 5)
        self.assertRegex(lines[2], r"^▸ claude +5h █+░* +73%  in 1h 00m +7d █+░* +90%  in 4d 2h +read 2m ago$")

    def test_usage_without_a_reading_or_after_the_reset_is_unknown(self):
        self.feed.windows = {"five_hour": window(73, resets_in=-1)}
        claude = self.text(room=5)[2]
        self.assertIn("5h unknown: reset at", claude)
        self.assertIn("7d unknown: no reading of the last 10 minutes", claude)
        with mock.patch.object(pace, "windows", side_effect=OSError):
            self.feed.refresh(NOW)
        self.assertEqual(self.feed.windows, {})

    def test_the_panel_takes_only_free_rows_and_stays_in_the_window(self):
        self.feed.windows = {"five_hour": window(73), "seven_day": window(90)}
        sessions = [one(f"kiwi{number}") for number in range(9)]
        bottom = cockpit.key_lines([("q", "quit")], 100, 1)
        for columns in (20, 40, 80, 160):
            for rows in range(6, 60):
                self.see(NOW, *sessions)
                before = cockpit.draw(self.view, [], NOW, columns, rows, bottom).lines
                after = cockpit.draw(self.view, [], NOW, columns, rows, bottom, self.feed.lines).lines
                self.assertEqual(len(after), len(before))
                changed = [(old, new) for old, new in zip(before, after) if old != new]
                self.assertTrue(all(old == cockpit.Line("") for old, _ in changed), (columns, rows))
                self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in after), (columns, rows))


if __name__ == "__main__":
    unittest.main()
