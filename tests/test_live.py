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
        top = next(place for place, line in enumerate(lines) if " USAGE " in line)
        left = lines[top].rfind("─" if "┌─ USAGE" in lines[top] else "━", 0, lines[top].index(" USAGE ")) - 1
        box = [line[left + 1 : -1].strip() for line in lines[top + 1 : next(place for place in range(top + 1, len(lines)) if lines[place][left] in "└┗")]]
        return [line for line in box if line]

    def test_the_timeline_puts_the_strip_of_each_session_in_its_row_and_usage_below(self):
        self.see(NOW, one("fig", Group.IDLE), one("lime", Group.IDLE))
        for second in range(1, 120):
            self.see(NOW + second, one("fig", Group.WORKING if 30 <= second < 90 else Group.IDLE), one("lime", Group.IDLE))
        screen = scene.draw(self.view, [], NOW + 120, 120, 45, [], self.feed)
        lines = [line.text for line in screen.lines]
        fig, lime = ("\n".join(line.text[start:end] for line in screen.lines for start, end, number in line.places if number == row.number) for row in sorted(self.view.rows, key=lambda row: row.name))
        self.assertRegex(fig, r"[─┼]+▄+[─┼]+")
        number = next(row.number for row in self.view.rows if row.name == "fig")
        title = next(place for place, line in enumerate(lines) if f"━ {number}  fig ━" in line)
        self.assertIn("Worked      1m in 1 turn", "\n".join(lines[title:]))
        self.assertNotIn("  lime ━", "\n".join(lines[title:]))
        self.assertRegex(lime, r"[─┼]{9}")
        self.assertNotRegex(lime, "[▄▆]")
        self.assertRegex(lines[1], r"\d\d:\d\d.*now")
        self.assertEqual([line.split()[0] for line in self.text(now=NOW + 120)], ["claude", "codex", "copilot"])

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
        self.assertEqual([line.split()[0] for line in lines], ["claude", "week", "codex", "copilot"])
        self.assertRegex(lines[0], r"^claude +5 hours +▆+▁+ +73% +used, resets in 1h 00m$")
        self.assertRegex(lines[1], r"^week +▆+▁+ +90% +high, resets in 4d 2h$")
        self.assertRegex(self.text(170)[0], r"^claude +5 hours +▄+▁+ +73% used, resets in 1h 00m")
        self.feed.windows = {"five_hour": window(73, read_ago=660), "seven_day": window(90, 4 * 86400 + 7200)}
        self.assertRegex(self.text()[0], r"73% +used, (?:resets in 1h 00m, )?read 11m ago$")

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
            told = [place for place, line in enumerate(lines) if line.startswith(" claude week 41% ")]
            self.assertEqual([lines[place - 1][0] for place in told], ["└"], (columns, rows))
            self.assertNotIn("─ USAGE ", "\n".join(lines).replace("━", "─"))

    def test_the_choice_of_the_usage_and_of_the_changes_stays_after_a_restart(self):
        self.assertEqual((live.usage_shown(), live.changes_shown()), (True, False))
        for usage, changes in ((False, False), (False, True), (False, True), (True, True), (True, False)):
            live.keep(usage, changes)
            self.assertEqual((live.usage_shown(), live.changes_shown()), (usage, changes))

    def test_one_choice_is_kept_and_the_others_stay(self):
        live.keep(False, True)
        live.keep(details=True)
        self.assertEqual((live.usage_shown(), live.changes_shown()), (False, True))
        live.keep(usage=True)
        self.assertEqual((live.usage_shown(), live.changes_shown()), (True, True))


if __name__ == "__main__":
    unittest.main()
