import unittest

from steer_it.cells import width_of
from steer_it.cockpit import Line
from steer_it.frames import EDGE, Canvas


def texts(canvas: Canvas) -> list[str]:
    return [line.text for line in canvas.lines()]


def looks(line: Line, at: int) -> str:
    return next((style for start, end, style in line.marks if start <= at < end), "")


class Frames(unittest.TestCase):
    def test_boxes_that_share_a_line_have_one_joint_at_each_meeting(self):
        canvas = Canvas(11, 5)
        canvas.box(0, 0, 10, 4)
        canvas.down(4, 0, 4)
        canvas.across(2, 0, 10)
        self.assertEqual(texts(canvas), ["┌───┬─────┐", "│   │     │", "├───┼─────┤", "│   │     │", "└───┴─────┘"])

    def test_every_line_has_the_whole_width_at_each_size_with_wide_letters_and_long_titles(self):
        for columns in range(1, 60):
            for rows in (1, 2, 3, 7):
                canvas = Canvas(columns, rows)
                canvas.box(0, 0, columns - 1, rows - 1)
                canvas.title(0, 0, columns - 1, [("木のセッション" * 3, ""), ("5 work", "38;5;78")])
                canvas.put(1, 1, "木木木木 e\N{COMBINING ACUTE ACCENT} fig " * 4, "1", columns - 2)
                canvas.shade(0, rows - 1, 0, columns - 1, "48;5;236")
                for line in canvas.lines():
                    self.assertEqual(width_of(line.text), columns, (columns, rows, line.text))
                    self.assertTrue(all(0 <= start < end <= len(line.text) for start, end, _ in line.marks))

    def test_a_title_stands_in_the_line_and_keeps_both_corners(self):
        canvas = Canvas(30, 3)
        canvas.box(0, 0, 29, 2)
        canvas.title(0, 0, 29, [("SESSIONS", ""), ("5 work and a text too long for this", "")])
        self.assertEqual(texts(canvas)[0], "┌─ SESSIONS ─────────────────┐")
        short = Canvas(12, 3)
        short.box(0, 0, 11, 2)
        short.title(0, 0, 11, [("SESSIONS OF NOW", "")])
        self.assertEqual(texts(short)[0], "┌─ SESSI… ─┐")

    def test_a_background_covers_the_whole_block_with_its_lines_and_keeps_the_colour_of_each_text(self):
        canvas = Canvas(20, 4)
        canvas.down(10, 0, 3)
        canvas.put(1, 2, Line("fig works", "", ((4, 9, "38;5;78"),)))
        canvas.put(2, 2, "loud", "1;48;5;209")
        canvas.shade(1, 2, 0, 19, "48;5;236")
        above, first, second, below = canvas.lines()
        self.assertTrue(all("48;5;236" in looks(first, at) for at in range(20)))
        self.assertEqual((looks(first, 6), looks(first, 11), looks(first, 0)), ("38;5;78;48;5;236", "48;5;236", "48;5;236"))
        self.assertEqual((looks(second, 2), looks(second, 10)), ("1;48;5;209", f"{EDGE};48;5;236"))
        self.assertNotIn("48;5;236", "".join(style for line in (above, below) for _, _, style in line.marks))

    def test_a_text_over_half_of_a_wide_letter_leaves_no_line_too_long_or_too_short(self):
        for at in range(6):
            canvas = Canvas(8, 1)
            canvas.put(0, 0, "木木木木")
            canvas.put(0, at, "x")
            self.assertEqual(width_of(texts(canvas)[0]), 8, at)
            self.assertIn("x", texts(canvas)[0])

    def test_keys_and_sessions_are_found_at_their_letters_after_wide_ones(self):
        canvas = Canvas(30, 2)
        end = canvas.put(0, 0, "木木 ")
        last = canvas.put(0, end, "[Space] open")
        canvas.key(0, end, last, " ")
        canvas.own(0, 0, 7)
        line = canvas.lines()[0]
        start, stop, key = line.keys[0]
        self.assertEqual((line.text[start:stop], key, line.row, canvas.lines()[1].row), ("[Space] open", " ", 7, 0))


if __name__ == "__main__":
    unittest.main()
