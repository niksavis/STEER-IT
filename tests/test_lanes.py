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
        self.assertRegex(lines[0], r"^  kiwi +▁+▆+   ● works 1m +1 turn · 1m work$")
        self.assertRegex(lines[1], r"^  fig +▁+▆+▁+   ○ idle 2m +1 turn · 2m work$")
        self.assertRegex(lines[2].strip(), r"^\d\d:\d\d +\d\d:\d\d +\d\d:\d\d$")
        self.assertTrue(all(len(line) <= 120 for line in lines))

    def test_a_short_turn_is_still_seen_and_a_wait_is_red(self):
        self.run_plan({"fig": [(0, Group.IDLE), (500, Group.WORKING), (505, Group.WAITING), (520, Group.IDLE)]}, 3600)
        line = self.lanes.lines(5, 100, T0 + 3600)[0]
        self.assertIn("▆", line.text)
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

    def test_a_session_that_leaves_ends_its_lane_and_its_work(self):
        self.run_plan({"fig": [(0, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 60)
        for second in range(60, 3600, 30):
            self.view.update([one("kiwi", Group.IDLE)], cockpit.identities([one("kiwi", Group.IDLE)]), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
        fig = next(line.text for line in self.lanes.lines(5, 120, T0 + 3600) if "fig" in line.text)
        self.assertRegex(fig, r"▆ +· gone +1 turn · 1m work$")

    def test_work_after_an_answered_question_is_a_turn_and_a_clock_jump_keeps_order(self):
        self.run_plan({"fig": [(0, Group.WAITING), (10, Group.WORKING), (60, Group.IDLE)]}, 70)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 70)[0].text, r"1 turn · 0m work$")
        self.lanes.update(self.view.rows, T0 - 3600)
        lane = next(iter(self.lanes.lanes.values()))
        self.assertEqual(lane.times, sorted(lane.times))

    def test_a_long_state_never_runs_into_the_score(self):
        self.run_plan({"fig": [(0, Group.UNKNOWN)]}, 11400, step=4)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 11400)[0].text, r"\? works or waits 3h 10m {2,}no turn yet$")

    def test_a_wait_inside_a_turn_is_the_same_turn(self):
        self.run_plan({"fig": [(0, Group.IDLE), (10, Group.WORKING), (20, Group.WAITING), (30, Group.WORKING), (40, Group.IDLE)]}, 60)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 60)[0].text, r"1 turn · 0m work$")

    def test_every_line_fits_at_every_width_and_wide_names_keep_the_column(self):
        self.run_plan({"名前のとても長いセッション": [(0, Group.IDLE), (5, Group.UNKNOWN)], "fig": [(0, Group.WORKING)]}, 30)
        for columns in range(20, 201):
            lines = self.lanes.lines(5, columns, T0 + 11400)
            self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in lines), columns)
            if columns >= 40:
                self.assertTrue(lines, columns)
        lanes_only = [line.text for line in self.lanes.lines(5, 120, T0 + 30)[:2]]
        starts = {cockpit.width_of(text[: next(index for index, character in enumerate(text) if character in "▆▁▄·")]) for text in lanes_only}
        self.assertEqual(len(starts), 1)

    def test_working_and_waiting_lanes_have_one_height_and_never_touch_the_lane_above(self):
        below_the_top = {" ", "·", "▁", "▂", "▃", "▄", "▅", "▆"}
        working, waiting = lanes.CELLS[lanes.Group.WORKING][0], lanes.CELLS["waits"][0]
        self.assertEqual(working, waiting)
        self.assertLessEqual({glyph for glyph, _ in lanes.CELLS.values()}, below_the_top)

    def test_two_draws_a_second_apart_without_a_change_are_the_same(self):
        self.run_plan({"fig": [(0, Group.IDLE), (30, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 125)
        bottom = cockpit.key_lines([("q", "quit")], 100, 2)

        def frame(now):
            return [line.text for line in cockpit.draw(self.view, [], now, 100, 40, bottom, self.lanes.lines).lines]

        self.assertEqual(frame(T0 + 125), frame(T0 + 126))

    def test_the_columns_never_narrow_while_the_cockpit_runs(self):
        def heads(names):
            sessions = [one(name, Group.IDLE) for name in names]
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            bottom = cockpit.key_lines([("q", "quit")], 100, 2)
            return next(line.text for line in cockpit.draw(self.view, [], T0, 100, 40, bottom).lines if "SESSION" in line.text)

        heads(["fig", "pear-long-worker-name"])
        for columns_of in (lambda text: text.index("TOOL"), lambda text: text.index("RECORD")):
            self.assertEqual(columns_of(heads(["fig", "pear-long-worker-name"])), columns_of(heads(["fig"])))

    def test_a_short_wait_and_a_lane_that_left_stay_in_the_strip_every_second(self):
        self.lanes = lanes.Lanes(T0 + 3)
        for second in range(3, 400):
            sessions = [one("fig", Group.WAITING if second < 5 else Group.IDLE)] + ([one("pear", Group.WORKING)] if second < 6 else [])
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
            for columns in (80, 120):
                drawn = self.lanes.lines(5, columns, T0 + second)
                texts = [line.text for line in drawn]
                self.assertTrue(any(mark[2] == cockpit.NEEDS_LINE and "▆" in line.text[mark[0] : mark[1]] for line in drawn if "fig" in line.text for mark in line.marks), (second, columns, texts))
                self.assertTrue(any("pear" in text for text in texts), (second, columns, texts))

    def test_a_working_lane_changes_once_a_minute(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 32)
        self.assertEqual([line.text for line in self.lanes.lines(5, 120, T0 + 31)], [line.text for line in self.lanes.lines(5, 120, T0 + 32)])

    def test_two_sessions_that_differ_at_the_end_of_a_long_name_look_different(self):
        for stem in ("orchard-worker-", "orchard-long-worker-", "orchard-very-long-pruning-worker-number-"):
            sessions = [one(stem + "1", Group.IDLE), one(stem + "2", Group.IDLE)]
            view = cockpit.View()
            view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            for columns in (50, 80, 100, 140, 200):
                rows = [line.text for line in cockpit.draw(view, [], T0, columns, 40, []).lines if line.row and not line.text.startswith("      │ ")]
                self.assertEqual(len(rows), 2, (stem, columns))
                self.assertNotEqual(rows[0][6:].replace("▶", " "), rows[1][6:].replace("▶", " "), (stem, columns, rows))
                self.assertTrue(all(cockpit.width_of(row) <= columns for row in rows), (stem, columns))

    def test_the_time_axis_keeps_a_gap_between_its_times_at_80_columns(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 600)
        axis = self.lanes.lines(5, 80, T0 + 600)[-1].text
        self.assertNotRegex(axis, r"\d\d:\d\d\d")

    def test_no_change_and_no_room_say_so(self):
        self.assertEqual([line.text.strip() for line in self.lanes.lines(5, 100, T0)], ["nothing has changed yet"])
        self.run_plan({"fig": [(0, Group.WORKING)]}, 10)
        self.assertEqual(self.lanes.lines(2, 100, T0 + 10), [])
        self.assertEqual(self.lanes.lines(5, 26, T0 + 10), [])


if __name__ == "__main__":
    unittest.main()
