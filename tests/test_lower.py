import unittest
from dataclasses import replace

from steer_it import frames, live, lower
from steer_it.cells import width_of
from steer_it.session import Group
from steer_it.stage import LIST, READ, TYPE, Stage
from tests import test_team as crowds
from tests.test_attention import COMMAND, staged


def used(percent: float, floor: bool = False, age: float = 60) -> live.Meter:
    return live.Meter(percent, floor, crowds.NOW + 8000, crowds.NOW - age, "")


def with_usage(stage: Stage, *cells: tuple) -> Stage:
    stage.feed.tools = lambda columns, now: list(cells) or [("claude", used(73), used(35)), ("codex", "not reported by Codex", used(79, True, 73 * 3600)), ("copilot", "", used(1, True))]
    return stage


def drawn(stage: Stage, room: int = 30) -> tuple[str, list[str]]:
    size = lower.height(stage, room)
    canvas = frames.Canvas(stage.columns, size + 4)
    shown = lower.draw(canvas, 2, size, stage)
    lines = [line.text for line in canvas.lines()]
    assert not "".join([*lines[:2], *lines[size + 2 :]]).strip(), "a text stands outside of the area"
    assert {width_of(line) for line in lines} == {stage.columns}
    return "\n".join(lines[2 : size + 2]), shown


def last(stage: Stage) -> str:
    canvas = frames.Canvas(stage.columns, 1)
    lower.last_line(canvas, 0, stage)
    text = canvas.lines()[0].text
    assert width_of(text) == stage.columns
    return text


class Lower(unittest.TestCase):
    def test_each_size_draws_whole_lines_inside_the_area(self):
        for columns in (12, 20, 40, 80, 109, 110, 150, 250):
            for rows in (24, 40, 60):
                for count, waiting in ((0, 0), (1, 1), (12, 3), (50, 9)):
                    for mode in (LIST, READ, TYPE):
                        for room in (0, 2, 5, 9, 30):
                            stage = with_usage(staged(count, waiting, columns, rows, mode, COMMAND if waiting else ""))
                            drawn(stage, room)
                            last(stage)

    def test_the_height_changes_only_for_a_session_with_a_held_command(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            stages = [with_usage(staged(12, 3, columns, rows, command=COMMAND, chosen=chosen)) for chosen in range(1, 13)]
            self.assertEqual(len({lower.height(stage, 30) for stage in stages if not stage.chosen.prompts}), 1)

    def test_the_chosen_session_shows_its_whole_held_command_and_says_so(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            text, shown = drawn(with_usage(staged(4, 1, columns, rows, command=COMMAND)))
            self.assertIn(COMMAND, text)
            self.assertEqual(shown, ["3"])
            self.assertEqual(drawn(with_usage(staged(4, 1, columns, rows, command=COMMAND, chosen=4)))[1], [])

    def test_a_question_that_is_cut_in_the_small_box_names_the_key_that_shows_all_of_it(self):
        words = "Do you want me to publish version 7 of the price list as a public page for all of the customers in the north?"
        for count, times, is_cut in ((4, 1, False), (4, 6, True), (10, 1, True)):
            for mode in (LIST, TYPE):
                with self.subTest(count=count, times=times, mode=mode):
                    stage = with_usage(staged(count, 0, 80, 24, mode))
                    row, asks = stage.view.rows[0], " ".join([words] * times)
                    stage.view.rows[0] = replace(row, session=replace(row.session, group=Group.IDLE, text=asks, question=asks, question_read=True))
                    stage.view.choose(row.number)
                    text = drawn(stage, 6 if count == 4 else 5)[0]
                    self.assertEqual("[d] read it all" in text, is_cut and mode == LIST)
                    self.assertEqual("…" in next(line for line in text.splitlines() if "Do you" in line or "the north?" in line), is_cut and count == 10)
        stage = with_usage(staged(10, 0, 80, 24))
        stage.view.rows[0] = replace(stage.view.rows[0], session=replace(stage.view.rows[0].session, group=Group.IDLE, text=words, question=words, question_read=True))
        stage.view.choose(stage.view.rows[0].number)
        stage.view.press("d", stage.now)
        self.assertIn("[Enter] read it all", drawn(stage, 4)[0])
        for high in (5, 6):
            text = drawn(stage, high)[0]
            self.assertNotIn("read it all", text)
            self.assertIn("for all of the customers in the north?", text)

    def test_only_keys_that_work_are_named(self):
        text, _ = drawn(with_usage(staged(4, 0, 170, 50)))
        for key in ("[w]", "[y]", "[Esc]", "[F12]", "[Alt+H]"):
            self.assertNotIn(key, text)
        text, _ = drawn(with_usage(staged(4, 1, 170, 50, TYPE)))
        for key in ("[Enter]", "[Space]", "[w]", "[Tab]"):
            self.assertNotIn(key, text)
        self.assertEqual(last(staged(4, 1, 120, 40, TYPE)).strip().replace("  ", " "), "All keys go to 1. [Alt+H] back to the list")

    def test_the_session_without_a_window_gets_a_reason_and_no_enter(self):
        stage = with_usage(staged(4, 0, 170, 50))
        stage.view.way_of = lambda session: None
        text, _ = drawn(stage)
        self.assertNotIn("[Enter]", text)
        self.assertIn("It runs in another window.", text)

    def test_an_old_reading_shows_its_age_and_that_it_can_only_be_higher(self):
        text, _ = drawn(with_usage(staged(4, 0, 170, 50)))
        self.assertRegex(text, r"codex +week .*≥79% .* read 3d ago")
        text, _ = drawn(with_usage(staged(4, 0, 120, 40)))
        self.assertRegex(text, r"codex +week .*≥79% .* read 3d ago")

    def test_usage_that_is_not_read_names_the_command_that_shows_it(self):
        cells = [(tool, live.NOT_READ.format(tool=tool), "") for tool in ("codex", "copilot")]
        self.assertIn("steer activity on", drawn(with_usage(staged(4, 0, 120, 40), *cells))[0])
        self.assertIn("codex off", drawn(with_usage(staged(4, 0, 80, 24), *cells))[0])

    def test_a_small_window_names_the_usage_of_each_tool_and_the_way_out_of_a_screen(self):
        stage = with_usage(staged(4, 1, 80, 24, READ, COMMAND))
        self.assertIn("copilot month ≥1% used", drawn(stage)[0])
        self.assertIn("[Esc] front page", last(stage))

    def test_no_window_size_names_a_key_that_would_go_to_the_session_as_text(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            stage = with_usage(staged(4, 2, columns, rows, TYPE, COMMAND))
            text = drawn(stage)[0] + last(stage)
            self.assertEqual({part.partition("]")[0] for part in text.split("[")[1:]}, {"Alt+H"})

    def test_the_orchestrator_has_a_key_unless_it_is_chosen(self):
        stage = with_usage(staged(6, 0, 170, 50, chosen=4))
        lead = next(row for row in stage.view.rows if row.told.get("role") == "orchestrator")
        self.assertIn("[o]", last(stage))
        stage.view.choose(lead.number)
        self.assertNotIn("[o]", last(stage) + drawn(stage)[0])

    def test_while_a_screen_is_read_the_way_to_write_and_the_way_out_come_first(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            self.assertTrue(last(staged(4, 1, columns, rows, READ, chosen=3)).strip().startswith("[Tab] answer  [Esc] front page"))
            self.assertTrue(last(staged(4, 1, columns, rows, READ)).strip().startswith("[Tab] write  [Esc] front page"))

    def test_the_age_of_a_reading_is_not_cut(self):
        text, _ = drawn(with_usage(staged(4, 0, 120, 40), ("claude", used(20, age=9000), used(35, age=9000))))
        self.assertEqual(text.count("read 2h 30m ago"), 2)
        text, _ = drawn(with_usage(staged(4, 0, 120, 40), ("claude", used(20, age=90000), used(35, age=90000))))
        self.assertEqual(text.count("read 25h 00m ago"), 2)

    def test_a_started_number_names_the_numbers_that_can_follow(self):
        text = last(replace(staged(50, 0, 120, 40), typed="1"))
        self.assertIn("Number: 1_", text)
        self.assertIn("[0-9] 10 to 19", text)
        self.assertIn("[Esc] cancel", text)
        self.assertNotIn("[s]", text)

    def test_a_wrong_number_says_which_session_stays_chosen(self):
        text = last(replace(staged(12, 0, 120, 40, chosen=4), wrong="57"))
        self.assertIn("No session has the number 57. Back on 4.", text)

    def test_a_fault_of_the_session_stands_first(self):
        stage = with_usage(staged(4, 0, 80, 24, chosen=4))
        row = stage.view.rows[3]
        stage.view.rows[3] = replace(row, session=replace(row.session, group=Group.IDLE, fault="rate limit", text="The service refused the request"))
        text, _ = drawn(stage)
        self.assertIn("Error", text.splitlines()[1])


if __name__ == "__main__":
    unittest.main()
