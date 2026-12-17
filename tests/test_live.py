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

    def see(self, now, *sessions, told=None):
        self.view.update(list(sessions), cockpit.identities(list(sessions)), lambda one: one.folder, lambda one: (told or {}).get(one.name, {}), lambda one: [])
        self.feed.update(self.view.rows, now)

    def text(self, room=20, columns=120, now=NOW):
        return [line.text for line in self.feed.lines(room, columns, now)]

    def told(self):
        return [line.split("  ", 1)[1] for line in self.text() if "(orchard)" in line]

    def test_the_first_look_is_no_news(self):
        self.see(NOW, one("fig"), one("lime", Group.IDLE))
        self.assertEqual(self.told(), [])
        self.assertIn(" nothing has changed yet", self.text())

    def test_a_change_is_told_newest_first_with_the_time_it_worked(self):
        self.see(NOW, one("fig", Group.IDLE))
        self.see(NOW + 60, one("fig"))
        self.see(NOW + 60, one("fig"))
        self.see(NOW + 780, one("fig", Group.IDLE))
        self.see(NOW + 800, one("fig", Group.WAITING))
        self.see(NOW + 900, one("fig", Group.IDLE))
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

    def test_usage_shows_percent_reset_and_age(self):
        self.feed.windows = {"five_hour": window(73), "seven_day": window(90, 4 * 86400 + 7200)}
        lines = self.text(room=live.LEAST)
        self.assertEqual(len(lines), live.LEAST)
        self.assertIn("read 2m ago", lines[1])
        self.assertRegex(lines[2], r"5 hours +█{22}░{8}  73%  resets in 1h 00m")
        self.assertRegex(lines[3], r"7 days +█{27}░{3}  90%  resets in 4d 2h")

    def test_usage_without_a_reading_or_after_the_reset_is_unknown(self):
        self.feed.windows = {"five_hour": window(73, resets_in=-1)}
        lines = self.text(room=live.LEAST)
        self.assertIn("unknown: the window was reset", lines[2])
        self.assertIn("unknown: no reading", lines[3])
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
