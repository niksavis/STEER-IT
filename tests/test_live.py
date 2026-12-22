import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, live, pace, scene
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
        self.see(now, one("fig"))
        lines = [line.text for line in scene.draw(self.view, [], now, columns, 45, [], self.feed).lines]
        return lines[next(place for place, line in enumerate(lines) if line.startswith("── usage ")) + 1 :]

    def test_the_timeline_puts_the_strip_of_each_session_in_its_row_and_usage_below(self):
        self.see(NOW, one("fig", Group.IDLE), one("lime", Group.IDLE))
        for second in range(1, 120):
            self.see(NOW + second, one("fig", Group.WORKING if 30 <= second < 90 else Group.IDLE), one("lime", Group.IDLE))
        screen = scene.draw(self.view, [], NOW + 120, 120, 45, [], self.feed)
        lines = [line.text for line in screen.lines]
        fig, lime = ("\n".join(line.text for line in screen.lines if line.row == row.number) for row in sorted(self.view.rows, key=lambda row: row.name))
        self.assertRegex(fig, r"[─┼]+█+[─┼]+")
        self.assertIn("1m in all", fig)
        self.assertRegex(lime, r"[─┼]{9}")
        self.assertNotIn("█", lime)
        self.assertRegex(lines[1], r"\d\d:\d\d.*now")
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
        self.assertRegex(lines[0], r"^ +claude +5h +━+ 73%  resets in 1h 00m +week +━+ 90%  resets in 4d 2h")
        self.assertRegex(self.text(170)[0], r"read 2m ago *$")

    def test_usage_without_a_reading_or_after_the_reset_is_unknown(self):
        self.feed.windows = {"five_hour": window(73, resets_in=-1)}
        claude = self.text()[0]
        self.assertIn("unknown: reset at", claude)
        self.assertNotIn("73%", claude)
        self.feed.windows = {}
        self.assertIn("unknown: no reading of the last 10 minutes", self.text()[0])
        with mock.patch.object(pace, "windows", side_effect=OSError):
            self.feed.refresh(NOW)
        self.assertEqual(self.feed.windows, {})

    def test_a_low_window_names_the_highest_use_of_each_tool_in_one_line(self):
        self.see(NOW, one("fig"))
        self.feed.windows = {"five_hour": window(13), "seven_day": window(41)}
        for columns, rows in ((100, 30), (170, 30)):
            lines = [line.text for line in scene.draw(self.view, [], NOW, columns, rows, [], self.feed).lines]
            self.assertIn("claude week 41%", lines[-1], (columns, rows))
            self.assertNotIn("── usage", "\n".join(lines))

    def test_the_choice_of_the_usage_and_of_the_changes_stays_after_a_restart(self):
        self.assertEqual((live.usage_shown(), live.changes_shown()), (True, False))
        for usage, changes in ((False, False), (False, True), (False, True), (True, True), (True, False)):
            live.keep(usage, changes)
            self.assertEqual((live.usage_shown(), live.changes_shown()), (usage, changes))


if __name__ == "__main__":
    unittest.main()
