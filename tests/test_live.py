import unittest
from unittest import mock

from steerly import cockpit, live, pace
from steerly.session import Group
from tests.test_cockpit import NOW, one


def window(used, resets_in=3600, read_ago=120):
    return {"used_percentage": used, "resets_at": NOW + resets_in, "read_at": NOW - read_ago}


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.view = cockpit.View()
        self.feed = live.Feed(NOW)
        for patcher in (mock.patch.object(live.codex_usage, "windows", return_value=None), mock.patch.object(live.copilot_usage.Reader, "month", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def see(self, now, *sessions, told=None):
        self.view.update(list(sessions), cockpit.identities(list(sessions)), lambda one: one.folder, lambda one: (told or {}).get(one.name, {}), lambda one: [])
        self.feed.update(self.view.rows, now)

    def text(self, room=20, columns=120, now=NOW):
        return [line.text for line in self.feed.lines(room, columns, now)]

    def told(self):
        return [line.split("  ", 1)[1] for line in self.text() if "(orchard)" in line]

    def test_the_first_look_and_a_new_face_are_no_news(self):
        self.see(NOW, one("fig"))
        self.see(NOW + 1, one("fig"), one("lime", Group.IDLE))
        self.assertEqual(self.told(), [])
        self.assertIn(" nothing has changed yet", self.text())

    def test_a_change_is_told_newest_first_with_the_time_it_worked(self):
        for at, state in (*((second, Group.IDLE) for second in range(0, 60, 4)), (60, Group.WORKING), (60, Group.WORKING), *((second, Group.WORKING) for second in range(61, 780, 4)), (780, Group.IDLE), (782, Group.WAITING), (784, Group.IDLE)):
            self.see(NOW + at, one("fig", state))
        self.assertEqual(self.told(), ["○ fig is idle  (orchard)", "! fig needs you  (orchard)", "○ fig finished its turn after 12m  (orchard)", "● fig started to work  (orchard)"])

    def test_work_that_began_before_the_first_look_has_no_length(self):
        self.see(NOW, one("fig"))
        self.see(NOW + 600, one("fig", Group.IDLE))
        self.assertEqual(self.told(), ["○ fig finished its turn  (orchard)"])

    def test_a_session_that_is_gone_for_one_read_or_unfolded_is_no_news(self):
        self.see(NOW, one("fig"))
        self.see(NOW + 1)
        self.see(NOW + 2, one("fig"))
        self.view.ended = True
        self.see(NOW + 3, one("fig"), one("pear", Group.STOPPED))
        self.assertEqual(self.told(), [])

    def test_a_change_seen_after_time_away_has_no_length_and_says_by(self):
        self.see(NOW, one("fig", Group.IDLE))
        self.see(NOW + 1, one("fig"))
        self.see(NOW + 7200, one("fig", Group.IDLE))
        self.assertTrue(any(line.startswith(" by ") and line.endswith("fig finished its turn  (orchard)") for line in self.text(now=NOW + 7200)))

    def test_a_hidden_ended_session_that_comes_back_is_no_news(self):
        self.see(NOW, one("fig"), one("aaa", Group.WAITING))
        for second in range(1, 4):
            self.see(NOW + second, one("aaa", Group.WAITING))
        self.see(NOW + 4, one("fig", Group.IDLE), one("aaa", Group.WAITING))
        self.assertEqual(self.told(), [])

    def test_a_session_that_ended_and_came_back_is_no_news(self):
        self.see(NOW, one("fig"))
        self.view.ended = True
        self.see(NOW + 1, one("fig", Group.STOPPED))
        self.see(NOW + 2, one("fig", Group.IDLE))
        self.assertEqual(self.told(), [])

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
