import unittest
from dataclasses import replace

from steer_it import attention, frames, timeline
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
        long = " ".join(f"part{place}" for place in range(150))
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            lines, shown = drawn(staged(4, 1, columns, rows, command=long))
            self.assertNotIn("part149", "\n".join(lines))
            self.assertIn("…", "\n".join(lines))
            self.assertEqual(shown, [])

    def test_the_area_keeps_its_height_when_somebody_starts_to_wait(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            stages = [replace(staged(9, waiting, columns, rows), low=low) for waiting in (0, 1, 5) for low in (False, True)]
            self.assertEqual(len({attention.height(stage) for stage in stages}), 1)

    def test_each_way_to_answer_names_its_own_keys(self):
        stage = staged(4, 1, 120, 40, chosen=4)
        ways = ((Way("a tab", "press F12", hosted=True), "[Enter] answer"), (Way("a tab", "press F12"), "[Enter] answer in its window"), (None, "answer in its own window"))
        for way, said in ways:
            stage.view.way_of = lambda session, way=way: way
            text = "\n".join(drawn(stage)[0])
            self.assertIn(said, text)
            self.assertEqual("[Enter]" in text, way is not None)

    def test_a_calm_screen_is_one_line_without_a_frame(self):
        made = crowds.crowd(6, 0)
        made[-1] = (replace(made[-1][0], group=Group.IDLE, name="tide", text="Shall I go on with the pages?"), {})
        stage = Stage(crowds.view_of(made), crowds.feed_of(View()), crowds.NOW, 120, 40)
        first, *rest = drawn(stage)[0]
        self.assertRegex(first, r"^ STEER-IT   ● \d work   \? 1 question for you   .*nobody needs you +\d\d:\d\d $")
        self.assertEqual("".join(rest).strip(), "")
        stage.view.failed = True
        self.assertIn("nobody is known to need you", drawn(stage)[0][0])
        self.assertIn("No session runs now. [s] starts one.", drawn(staged(0, 0, 120, 40))[0][0])

    def test_one_waiting_session_stands_large_with_its_question_and_keys(self):
        lines, _ = drawn(staged(9, 1, 168, 59, chosen=4))
        self.assertIn("┏━ 1 NEEDS YOU ━", lines[0])
        self.assertRegex(lines[0], r"━ ● 4 work   ○ 3 idle   × 1 no signal   9 sessions   \d\d:\d\d ━┓$")
        self.assertIn("fix-login   waits 1 minute   claude in shop", lines[1])
        self.assertIn("Run the database migration now?", lines[3])
        self.assertIn("[1] choose   [Enter] answer", lines[5])
        self.assertEqual([line[4:8] for line in lines[1:6]], list(attention.ONE))

    def test_each_large_digit_is_five_rows_high_and_differs_from_the_others(self):
        seen = set()
        for value in range(10):
            canvas = frames.Canvas(12, 5)
            attention._digits(canvas, 0, 0, value, 5)
            rows = tuple(line.text for line in canvas.lines())
            self.assertTrue(all(row.strip() for row in rows), value)
            seen.add(rows)
        self.assertEqual(len(seen), 10)
        self.assertIn(("██████      ", *["    ██      "] * 4), seen)

    def test_several_waiting_sessions_have_one_line_each_the_longest_wait_first(self):
        lines, _ = drawn(staged(40, 7, 168, 59, chosen=2))
        self.assertIn(" 7 NEED YOU ", lines[0])
        self.assertEqual([line.split()[1] for line in lines[1:5]], ["1", "2", "3", "4"])
        self.assertEqual([line.split()[3] for line in lines[1:5]], ["7m", "6m", "5m", "4m"])
        self.assertIn("+3 more   [w] next   [Enter] answer 2", lines[5])
        lines, _ = drawn(staged(40, 7, 80, 24, chosen=12))
        self.assertIn("+5 more   [w] next   [number] choose", lines[3])

    def test_a_held_command_in_a_line_counts_as_shown_only_when_it_is_whole(self):
        self.assertEqual(drawn(staged(9, 3, 168, 59, command=COMMAND))[1], ["3"])
        self.assertEqual(drawn(staged(9, 3, 168, 59, command="word " * 60))[1], [])

    def test_the_map_stands_at_the_same_place_when_somebody_waits(self):
        calm, alarm = (replace(staged(60, waiting, 168, 59), low=True) for waiting in (0, 3))
        start = 168 - timeline.width(168)
        signs = [["".join(sign if sign.isdigit() or sign == " " else "x" for sign in line[start:]) for line in drawn(stage)[0]] for stage in (calm, alarm)]
        self.assertEqual(*signs)
        self.assertNotIn("Orchestrator", "".join(line[start:] for line in drawn(alarm)[0]))
        self.assertTrue(all(line[start - 2 : start] == "  " for line in drawn(alarm)[0]))

    def test_while_the_person_types_no_line_names_enter(self):
        for waiting in (1, 2):
            text = "\n".join(drawn(staged(4, waiting, 120, 40, TYPE))[0])
            self.assertIn("type your answer below", text)
            self.assertNotIn("[Enter]", text)
        self.assertIn("[F12] list   [1] choose", "\n".join(drawn(staged(4, 1, 120, 40, TYPE, chosen=3))[0]))


if __name__ == "__main__":
    unittest.main()
