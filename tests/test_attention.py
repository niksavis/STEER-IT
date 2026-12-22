import unittest
from dataclasses import replace

from steer_it import attention, frames
from steer_it.cells import width_of
from steer_it.cockpit import View
from steer_it.opening import Way
from steer_it.session import Group
from steer_it.stage import LIST, TYPE, Stage
from tests import test_team as crowds

COMMAND = "git push origin main"


def staged(count: int, waiting: int, columns: int, rows: int, mode: str = LIST, command: str = "", chosen: int = 1) -> Stage:
    view = crowds.view_of(crowds.crowd(count, waiting))
    if command:
        view.rows[0] = replace(view.rows[0], prompts=[{"id": "3", "tool": "Bash", "command": command, "answer": "http://localhost:8080/3"}])
    if view.rows:
        view.choose(view.rows[min(chosen, len(view.rows)) - 1].number)
    return Stage(view, crowds.feed_of(View()), crowds.NOW, columns, rows, mode)


def drawn(stage: Stage, above: int = 2) -> tuple[list[str], list[str]]:
    size = attention.height(stage)
    canvas = frames.Canvas(stage.columns, above + size + 2)
    shown = attention.draw(canvas, above, size, stage)
    lines = [line.text for line in canvas.lines()]
    outside = [*lines[:above], *lines[above + size :]]
    assert not "".join(outside).strip(), "a text stands outside of the area"
    return lines[above : above + size], shown


class Attention(unittest.TestCase):
    def test_each_size_and_count_draws_whole_lines_inside_the_area(self):
        for columns in (12, 20, 40, 80, 81, 119, 120, 170, 250):
            for rows in (24, 40, 60):
                for count, waiting in ((0, 0), (1, 0), (1, 1), (12, 3), (50, 9)):
                    for mode in (LIST, TYPE):
                        lines, _ = drawn(staged(count, waiting, columns, rows, mode, COMMAND if waiting else ""))
                        self.assertEqual({width_of(line) for line in lines}, {columns}, (columns, rows, count, waiting))

    def test_a_held_command_counts_as_shown_only_when_all_of_it_can_be_read(self):
        lines, shown = drawn(staged(4, 1, 80, 24, command=COMMAND))
        self.assertIn(f"Bash: {COMMAND}", "\n".join(lines))
        self.assertEqual(shown, ["3"])
        long = " ".join(f"part{place}" for place in range(60))
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            lines, shown = drawn(staged(4, 1, columns, rows, command=long))
            self.assertNotIn("part59", "\n".join(lines))
            self.assertIn("…", "\n".join(lines))
            self.assertEqual(shown, [])

    def test_the_area_keeps_its_height_when_somebody_starts_to_wait(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            self.assertEqual(attention.height(staged(9, 0, columns, rows)), attention.height(staged(9, 5, columns, rows)))

    def test_a_calm_screen_says_that_nobody_needs_the_person_and_lists_a_last_question(self):
        made = crowds.crowd(6, 0)
        made[-1] = (replace(made[-1][0], group=Group.IDLE, name="tide", text="Shall I go on with the pages?"), {})
        view = crowds.view_of(made)
        text = "\n".join(drawn(Stage(view, crowds.feed_of(View()), crowds.NOW, 120, 40))[0])
        self.assertNotIn("NEEDS YOU", text)
        self.assertIn("Nobody needs you.", text)
        self.assertIn("asked: Shall I go on with the pages?", text)

    def test_the_calm_area_tells_who_works_longest_and_what_ended_last(self):
        made = crowds.crowd(6, 0)
        view = crowds.view_of(made)
        feed = crowds.feed_of(view)
        now = crowds.NOW + 600
        view = crowds.view_of(made[:-1])
        feed.update(view.rows, now)
        text = "\n".join(drawn(Stage(view, feed, now, 170, 50))[0])
        self.assertIn("Works longest", text)
        self.assertRegex(text, rf"Ended last +{made[-1][0].name}, 10m ago")
        self.assertNotIn("Works longest", "\n".join(drawn(staged(0, 0, 170, 50))[0]))

    def test_waiting_sessions_without_a_cell_stand_in_a_cell_of_their_own(self):
        stage = staged(50, 9, 170, 50)
        text = "\n".join(drawn(stage)[0])
        self.assertIn("NEEDS YOU: 9", text)
        self.assertIn("+7 MORE", text)
        named = {number for number in range(1, 10) if f"[{number}]" in text or f" {number} " in text or f" {number}," in text}
        self.assertTrue(named >= {3, 4, 5}, text)

    def test_the_bar_grows_with_the_wait_on_one_scale(self):
        stage = staged(4, 1, 120, 40)
        for minutes, steps in ((0, 1), (1, 1), (2, 2), (9, 5), (18, 10), (300, 10)):
            row = replace(stage.view.rows[0], session=replace(stage.view.rows[0].session, since=crowds.NOW - 60 * minutes))
            stage.view.rows[0] = row
            canvas = frames.Canvas(120, 7)
            attention.draw(canvas, 0, 7, stage)
            loud = [style for start, end, style in canvas.lines()[5].marks for _ in range(start, end) if start >= 2 and end <= 12]
            self.assertEqual(sum(style == frames.strong(frames.NEED) for style in loud), steps, minutes)

    def test_each_way_to_answer_names_its_own_keys(self):
        stage = staged(4, 2, 120, 40, chosen=4)
        ways = ((Way("a tab", "press F12", hosted=True), "[Enter] to answer"), (Way("a tab", "press F12"), "to answer in its window"), (None, "answer in its own window"))
        for way, said in ways:
            stage.view.way_of = lambda session, way=way: way
            text = "\n".join(drawn(stage)[0])
            self.assertIn(said, text)
            self.assertEqual("[Enter]" in text, way is not None)

    def test_while_the_person_types_no_cell_names_enter(self):
        text = "\n".join(drawn(staged(4, 2, 120, 40, TYPE))[0])
        self.assertIn("type your answer below", text)
        self.assertIn("[F12], then [2]", text)
        self.assertNotIn("[Enter]", text)


if __name__ == "__main__":
    unittest.main()
