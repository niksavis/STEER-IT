import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, live, pace, team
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

    def text(self, columns=120, now=NOW):
        return [line.text for line in self.feed.usage(columns, now)]

    def test_the_timeline_puts_the_strip_of_each_session_in_its_row_and_usage_below(self):
        self.see(NOW, one("fig", Group.IDLE), one("lime", Group.IDLE))
        for second in range(1, 120):
            self.see(NOW + second, one("fig", Group.WORKING if 30 <= second < 90 else Group.IDLE), one("lime", Group.IDLE))
        self.view.press("l", NOW)
        lines = [line.text for line in team.draw(self.view, [], NOW + 120, 120, 30, [], self.feed).lines]
        fig, lime = (next(line for line in lines if f" {name} " in line).replace("┊", "") for name in ("fig", "lime"))
        self.assertRegex(fig, r"│┈*▁+▆+▁+│$")
        self.assertRegex(lime, r"│┈*▁+│$")
        self.assertRegex(next(line for line in lines if "┴" in line), r"┴─*\d\d:\d\d")
        self.assertEqual([line.split()[0] for line in lines[-3:]], ["claude", "codex", "copilot"])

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
        lines = self.text()
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], r"^▸ claude +5h █+░* +73%  in 1h 00m +7d █+░* +90%  in 4d 2h +read 2m ago$")

    def test_usage_without_a_reading_or_after_the_reset_is_unknown(self):
        self.feed.windows = {"five_hour": window(73, resets_in=-1)}
        claude = self.text()[0]
        self.assertIn("5h unknown: reset at", claude)
        self.assertIn("7d unknown: no reading of the last 10 minutes", claude)
        with mock.patch.object(pace, "windows", side_effect=OSError):
            self.feed.refresh(NOW)
        self.assertEqual(self.feed.windows, {})

    def test_the_head_names_the_five_hour_window_from_120_columns(self):
        self.see(NOW, one("fig"))
        for windows, wanted in (({"five_hour": window(13)}, "5h 13%"), ({}, "5h no reading")):
            self.feed.windows = windows
            for columns in (119, 120, 200):
                head = team.draw(self.view, [], NOW, columns, 30, [], self.feed).lines[0].text
                self.assertEqual(wanted in head, columns >= 120, (columns, head))


if __name__ == "__main__":
    unittest.main()
