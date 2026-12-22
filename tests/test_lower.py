import unittest
from dataclasses import replace

from steer_it import attention, frames, live, lower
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

    def test_the_height_does_not_change_with_the_choice(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            heights = {lower.height(with_usage(staged(12, 3, columns, rows, command=COMMAND, chosen=chosen)), 30) for chosen in range(1, 13)}
            self.assertEqual(len(heights), 1)

    def test_the_chosen_session_shows_its_whole_held_command_and_says_so(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            text, shown = drawn(with_usage(staged(4, 1, columns, rows, command=COMMAND)))
            self.assertIn(COMMAND, text)
            self.assertEqual(shown, ["3"])
            self.assertEqual(drawn(with_usage(staged(4, 1, columns, rows, command=COMMAND, chosen=3)))[1], [])

    def test_only_keys_that_work_are_named(self):
        text, _ = drawn(with_usage(staged(4, 0, 170, 50)))
        for key in ("[w]", "[y]", "[Esc]", "[F12]"):
            self.assertNotIn(key, text)
        text, _ = drawn(with_usage(staged(4, 1, 170, 50, TYPE)))
        self.assertIn("[F12]", text)
        for key in ("[Enter]", "[Space]", "[w]", "[Tab]"):
            self.assertNotIn(key, text)
        self.assertEqual(last(staged(4, 1, 120, 40, TYPE)).strip().replace("  ", " "), "All keys go to 1. [F12] back to the list")

    def test_the_session_without_a_window_gets_a_reason_and_no_enter(self):
        stage = with_usage(staged(4, 0, 170, 50))
        stage.view.way_of = lambda session: None
        text, _ = drawn(stage)
        self.assertNotIn("[Enter]", text)
        self.assertIn("It runs in another window.", text)

    def test_an_old_reading_shows_its_age_and_that_it_can_only_be_higher(self):
        text, _ = drawn(with_usage(staged(4, 0, 170, 50)))
        self.assertIn("closest to its limit: codex, week, at least 79%, read 3d ago", text)
        self.assertIn("≥79%", text)
        text, _ = drawn(with_usage(staged(4, 0, 120, 40)))
        self.assertIn("closest: codex, week, at least 79%, read 3d ago", text)

    def test_usage_that_is_not_read_names_the_command_that_shows_it(self):
        cells = [(tool, live.NOT_READ.format(tool=tool), "") for tool in ("codex", "copilot")]
        self.assertIn("steer activity on", drawn(with_usage(staged(4, 0, 120, 40), *cells))[0])
        self.assertIn("codex off", drawn(with_usage(staged(4, 0, 80, 24), *cells))[0])

    def test_a_small_window_names_the_usage_of_each_tool_and_the_way_out_of_a_screen(self):
        text, _ = drawn(with_usage(staged(4, 1, 80, 24, READ, COMMAND)))
        self.assertIn("copilot month ≥1%", text)
        self.assertIn("[Esc] close", text)

    def test_no_window_size_names_a_key_that_would_go_to_the_session_as_text(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            stage = with_usage(staged(4, 2, columns, rows, TYPE, COMMAND))
            text = drawn(stage)[0] + last(stage)
            self.assertEqual({part.partition("]")[0] for part in text.split("[")[1:]}, {"F12"})

    def test_the_orchestrator_has_a_key_unless_it_is_chosen(self):
        stage = with_usage(staged(6, 0, 170, 50, chosen=4))
        lead = next(row for row in stage.view.rows if row.told.get("role") == "orchestrator")
        self.assertIn("[o]", last(stage))
        self.assertIn("the Orchestrator: ", drawn(stage)[0])
        stage.view.choose(lead.number)
        self.assertNotIn("[o]", last(stage) + drawn(stage)[0])
        alone = with_usage(staged(2, 0, 170, 50))
        self.assertIn("start an Orchestrator", drawn(alone)[0])

    def test_while_a_screen_is_read_the_way_to_write_and_the_way_out_come_first(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            self.assertTrue(last(staged(4, 1, columns, rows, READ)).strip().startswith("[Tab] answer  [Esc] close"))

    def test_the_age_of_a_reading_is_not_cut(self):
        text, _ = drawn(with_usage(staged(4, 0, 120, 40), ("claude", used(20, age=9000), used(35, age=9000))))
        self.assertIn("read, ago", text)
        self.assertIn(" 2h 30m ", text)

    def test_the_low_form_gives_its_rows_to_the_list_and_keeps_the_full_width(self):
        tall = with_usage(staged(12, 3, 200, 56, command=COMMAND))
        low = replace(tall, low=True)
        self.assertLess(lower.height(low, 30), lower.height(tall, 30))
        self.assertLess(attention.height(low), attention.height(tall))
        self.assertEqual(attention.height(low), attention.height(replace(with_usage(staged(12, 0, 200, 56)), low=True)))
        text, shown = drawn(low)
        self.assertIn(COMMAND, text)
        self.assertEqual(shown, ["3"])
        self.assertIn("[Enter] open it and answer", text)

    def test_a_started_number_names_the_numbers_that_can_follow(self):
        text = last(replace(staged(50, 0, 120, 40), typed="1"))
        self.assertIn("Number: 1_", text)
        self.assertIn("[0-9] 10 to 19", text)
        self.assertIn("[Esc] cancel", text)
        self.assertNotIn("[s]", text)

    def test_a_wrong_number_says_which_session_stays_chosen(self):
        text = last(replace(staged(12, 0, 120, 40, chosen=4), wrong="57"))
        self.assertIn("No session 57. Back on 4. Numbers go from 1 to 12.", text)

    def test_a_fault_of_the_session_stands_first(self):
        stage = with_usage(staged(4, 0, 80, 24, chosen=4))
        row = stage.view.rows[3]
        stage.view.rows[3] = replace(row, session=replace(row.session, group=Group.IDLE, fault="rate limit", text="The service refused the request"))
        text, _ = drawn(stage)
        self.assertIn("Error", text.splitlines()[1])


if __name__ == "__main__":
    unittest.main()
