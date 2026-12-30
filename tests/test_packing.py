import re
import unittest
from itertools import pairwise

from steer_it import cockpit, openings
from tests.test_team import NOW, crowd, drawn, feed_of, listed, reads, texts, view_of


class Packed(unittest.TestCase):
    def test_each_session_has_its_number_name_state_tool_and_time_when_lines_are_short(self):
        for count, waiting, columns, rows in ((32, 2, 80, 24), (50, 5, 80, 24), (50, 5, 120, 30), (100, 3, 140, 40)):
            view = view_of(crowd(count, waiting))
            screen = drawn(view, columns, rows, feed_of(view))
            with self.subTest(count=count, columns=columns, rows=rows):
                self.assertEqual(listed(screen), {row.number for row in view.rows})
                for row in view.rows:
                    cells = [line.text[left:right] for line in screen.lines for left, right, number in line.places if number == row.number and re.match(r"[ ▌] *\d+[!●◐○·?]", line.text[left:right])]
                    if not cells:
                        self.assertTrue(row.waits, row.name)
                        self.assertRegex("\n".join(texts(screen)), rf"┃! *{row.number}  {row.name}")
                        continue
                    self.assertRegex(cells[0], rf"[ ▌] *{row.number}[!●◐○·?][ ▌]{row.name[:2]}")
                    self.assertIn(cockpit.tool_of(row, 3), cells[0])
                    self.assertRegex(cells[0], r"\d+[mh]")

    def test_a_click_on_a_cell_chooses_its_session(self):
        view = view_of(crowd(50, 5))
        screen = drawn(view, 80, 24, feed_of(view))
        for line in screen.lines:
            for left, right, number in line.places:
                cell = line.text[left:right]
                if found := re.match(r"▌? *(\d+)[!●○·?]", cell):
                    self.assertEqual(int(found[1]), number)

    def test_the_cells_keep_the_order_of_the_numbers_when_a_session_waits(self):
        for count, waiting in ((12, 3), (20, 1), (50, 5)):
            view = view_of(crowd(count, waiting))
            drawn(view, 100, 24, feed_of(view))
            found = {row.key: row for row in view.rows}
            self.assertEqual([row.number for key in view.order if not (row := found[key]).waits], [row.number for row in view.rows if not row.waits])
            view.press(cockpit.HOME[0], NOW)
            self.assertEqual(view.selected().number, found[view.order[0]].number)

    def test_two_cells_on_a_line_stand_apart_unless_a_name_needs_the_column(self):
        for count, columns, rows, apart in ((50, 80, 24, 0), (30, 80, 34, 1), (50, 120, 40, 1), (100, 160, 45, 1)):
            view = view_of(crowd(count, 5))
            lines = [sorted(line.places) for line in drawn(view, columns, rows, feed_of(view)).lines if len(line.places) > 1]
            self.assertTrue(lines)
            for places in lines:
                for (_, end, number), (start, _, other) in pairwise(places):
                    self.assertGreaterEqual(start, end + apart, f"{number} and {other} at {columns}x{rows}")

    def test_the_arrows_and_the_pages_reach_each_session_of_the_cells(self):
        view = view_of(crowd(50, 5))
        met = set()
        drawn(view, 80, 24, feed_of(view))
        view.press(cockpit.HOME[0], NOW)
        for _ in range(49):
            drawn(view, 80, 24, feed_of(view))
            met.add(view.selected().number)
            view.press(cockpit.DOWN[0], NOW)
        met.add(view.selected().number)
        self.assertEqual(met, {row.number for row in view.rows})

    def test_a_panel_leaves_the_cells_of_all_sessions_on_the_screen(self):
        view = view_of(crowd(50, 1))
        feed = feed_of(view)
        for opened in (reads(), openings.keys(view, "turn off", "let the mouse mark text", [], 170), openings.stop(view.rows[1], "stop it? y/n")):
            screen = drawn(view, 170, 55, feed, opened=opened)
            self.assertEqual(listed(screen), {row.number for row in view.rows})
            self.assertRegex("\n".join(texts(screen)), r"\d\d:\d\d.*now")
