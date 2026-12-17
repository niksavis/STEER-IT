import unittest

from steerly import cockpit, lanes
from steerly.session import Group, Session

T0 = 1_797_549_000.0


def one(name, group):
    return Session(group, "claude", name, "orchard", "x", T0, id=f"id-{name}")


class LanesTest(unittest.TestCase):
    def setUp(self):
        self.view = cockpit.View()
        self.lanes = lanes.Lanes(T0)

    def run_plan(self, plan, until, step=1, skip=()):
        for second in range(0, until, step):
            if any(start <= second < end for start, end in skip):
                continue
            sessions = []
            for name, steps in plan.items():
                found = [group for at, group in steps if at <= second]
                if found:
                    sessions.append(one(name, found[-1]))
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)

    def test_each_session_is_one_lane_with_its_turns_its_state_and_a_time_axis(self):
        self.run_plan({"fig": [(0, Group.IDLE), (60, Group.WORKING), (180, Group.IDLE)], "kiwi": [(0, Group.IDLE), (240, Group.WORKING)]}, 300)
        lines = [line.text for line in self.lanes.lines(5, 120, T0 + 300)]
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], r"^  kiwi +▁+█+   ● works 1m +1 turn · 1m work$")
        self.assertRegex(lines[1], r"^  fig +▁+█+▁+   ○ idle 2m +1 turn · 2m work$")
        self.assertRegex(lines[2].strip(), r"^\d\d:\d\d +\d\d:\d\d +\d\d:\d\d$")
        self.assertTrue(all(len(line) <= 120 for line in lines))

    def test_a_short_turn_is_still_seen_and_a_wait_is_red(self):
        self.run_plan({"fig": [(0, Group.IDLE), (500, Group.WORKING), (505, Group.WAITING), (520, Group.IDLE)]}, 3600)
        line = self.lanes.lines(5, 100, T0 + 3600)[0]
        self.assertIn("▇", line.text)
        self.assertIn((cockpit.NEEDS_LINE), [mark[2] for mark in line.marks])

    def test_time_away_is_unknown_and_no_work(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 600, skip=((100, 500),))
        line = self.lanes.lines(5, 100, T0 + 600).pop(0).text
        self.assertIn("·", line)
        self.assertRegex(line, r"1 turn · 3m work$")

    def test_working_and_waiting_lanes_come_first_and_rows_are_limited(self):
        self.run_plan({"apple": [(0, Group.IDLE), (10, Group.WORKING), (20, Group.IDLE)], "pear": [(0, Group.IDLE), (30, Group.WAITING)], "plum": [(0, Group.IDLE)]}, 60)
        names = [line.text.split()[0] for line in self.lanes.lines(3, 100, T0 + 60)]
        self.assertEqual(names[:2], ["pear", "apple"])
        self.assertEqual(len(names), 3)

    def test_no_change_and_no_room_say_so(self):
        self.assertEqual([line.text.strip() for line in self.lanes.lines(5, 100, T0)], ["nothing has changed yet"])
        self.run_plan({"fig": [(0, Group.WORKING)]}, 10)
        self.assertEqual(self.lanes.lines(2, 100, T0 + 10), [])
        self.assertEqual(self.lanes.lines(5, 50, T0 + 10), [])


if __name__ == "__main__":
    unittest.main()
