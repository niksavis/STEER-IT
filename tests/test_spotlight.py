import re
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, frames, kept, scene, spotlight
from steer_it.cells import width_of
from steer_it.progress import Finished, Progress
from steer_it.session import Group, Kind
from steer_it.stage import Stage, number
from tests.test_attention import staged

SIZES = ((150, 46), (168, 59), (170, 56), (250, 80))
CROWDS = ((0, 0), (1, 0), (1, 1), (3, 1), (9, 0), (9, 1), (12, 1), (13, 0), (25, 2), (50, 3), (100, 1))


def painted(stage: Stage) -> tuple[frames.Canvas, list[str], list[str]]:
    canvas = frames.Canvas(stage.columns, stage.rows)
    shown = spotlight.draw(canvas, stage.rows - 2, stage)
    return canvas, [line.text for line in canvas.lines()], shown


def held(stage: Stage, command: str) -> Stage:
    row = stage.waiting[0]
    stage.view.rows[stage.view.rows.index(row)] = replace(row, prompts=[{"id": "3", "tool": "Bash", "command": command, "answer": "http://localhost:8080/3"}])
    return stage


class Spotlight(unittest.TestCase):
    def test_each_session_has_a_place_to_click_or_is_named_by_the_scroll_line(self):
        for columns, rows in SIZES:
            for count, waiting in CROWDS:
                with self.subTest(size=(columns, rows), count=count, waiting=waiting):
                    stage = staged(count, waiting, columns, rows)
                    canvas, lines, _ = painted(stage)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual("".join(lines[-2:]).strip(), "")
                    self.assertEqual(set(stage.view.order), {row.key for row in stage.view.rows})
                    clickable = {place for line in range(rows) for _, _, place in canvas.places[line]}
                    hidden = sum(int(every) - (int(last) - int(first) + 1) for line in lines for first, last, every in re.findall(r" (\d+)-(\d+) of (\d+) ", line))
                    self.assertGreaterEqual(len(clickable) + hidden, count)
                    self.assertLessEqual({row.number for row in stage.waiting}, clickable)

    def test_the_question_of_the_oldest_wait_stands_whole_and_the_others_come_after_it(self):
        stage = held(staged(9, 3, 170, 56), "python3 tools/prices.py --apply")
        _, lines, shown = painted(stage)
        first, *others = stage.waiting
        text = "\n".join(lines)
        self.assertIn("! WAITS FOR YOU", text)
        self.assertIn("python3 tools/prices.py --apply", text)
        self.assertIn(f"[{number(first)}] choose", text)
        after = "\n".join(line[126:] for line in lines[: lines.index(next(line for line in lines if "THE LAST" in line))])
        for row in others:
            self.assertRegex(after, rf"! {number(row)} ")
        self.assertEqual(shown, ["3"])

    def test_a_question_that_is_cut_allows_no_key(self):
        stage = held(staged(9, 1, 170, 56), "python3 tools/prices.py " + "--supplier north " * 200)
        self.assertEqual(painted(stage)[2], [])

    def test_the_cards_stay_where_they_are_when_a_session_starts_to_wait(self):
        for count in (3, 6, 9):
            places = []
            for waiting in (0, 1):
                lines = painted(staged(count, waiting, 170, 56))[1]
                axis = next(place for place, line in enumerate(lines) if "THE LAST" in line)
                places.append(next(place for place, line in enumerate(lines) if place > axis and "┌" in line))
            self.assertEqual(places[0], places[1], count)

    def test_a_finish_of_another_day_says_the_day(self):
        stage = staged(3, 0, 170, 56)
        row = stage.view.rows[0]
        midnight = time.mktime((*time.localtime(stage.now)[:3], 0, 0, 0, 0, 0, -1))
        stage.view.progress = Progress(finished=[Finished(midnight - 60, row.session.name, "Undo", row.project, "r-1")], is_read=True)
        last = time.strftime("%H:%M", time.localtime(midnight - 60))
        self.assertIn(f"yesterday {last}", "\n".join(painted(stage)[1]))
        self.assertNotIn("1, last", "\n".join(painted(stage)[1]))

    def test_a_project_colour_is_no_colour_of_a_state(self):
        states = {found.rpartition(";")[2] for found in (frames.HOT, frames.WARM, frames.NOW, cockpit.ASKED, frames.PICK)}
        self.assertFalse(states & {str(colour) for pair in spotlight.TINTS for colour in pair})
        self.assertEqual(len(spotlight.TINTS), cockpit.COLOURS)


class Colours(unittest.TestCase):
    def test_a_project_keeps_its_colour_when_others_come_and_go(self):
        view = cockpit.View()
        rows = staged(9, 0, 170, 56).view.rows
        view.rows = [replace(rows[0], project=name) for name in ("orchard", "harbor")]
        view._colour()
        first = dict(view.tints)
        self.assertEqual(len(set(first.values())), 2)
        view.rows = [replace(rows[0], project=name) for name in ("lantern", "harbor", "meadow")]
        view._colour()
        self.assertEqual({name: view.tints[name] for name in first}, first)
        self.assertEqual(len({view.tints[name] for name in ("lantern", "harbor", "meadow")}), 3)

    def test_the_colours_are_the_same_after_a_restart(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kept, "state_folder", return_value=Path(folder)):
            self.assertEqual(kept.tints(), {})
            kept.keep_tints({"orchard": 2, "harbor": 0})
            self.assertEqual(kept.tints(), {"orchard": 2, "harbor": 0})
            (Path(folder) / kept.TINTS).write_text("no list")
            self.assertEqual(kept.tints(), {})


class Runs(unittest.TestCase):
    def test_a_run_of_a_program_gets_no_number_and_is_counted(self):
        sessions = [row.session for row in staged(4, 0, 170, 56).view.rows]
        works = next(session for session in sessions if session.group is Group.WORKING)
        listed = [*sessions, *(replace(works, id=f"run-{place}", name=f"run-{place}", kind=Kind.RUN) for place in range(2))]
        listed.append(replace(works, id="run-9", name="run-9", kind=Kind.RUN, group=Group.STOPPED))
        view = cockpit.View()
        view.update(listed, cockpit.identities(listed), lambda one: "orchard", lambda one: {}, lambda one: [], {})
        self.assertEqual((len(view.rows), view.runs), (4, 2))
        self.assertFalse([key for key in view.numbers if "run-" in str(key)])
        stage = replace(staged(4, 0, 170, 56), view=view)
        self.assertIn("2 helper runs", painted(stage)[1][0])


class Switch(unittest.TestCase):
    def test_space_changes_between_the_two_views_and_l_opens_the_screen(self):
        stage = staged(9, 1, 170, 56)
        for on_board, word in ((False, "[Space] board"), (True, "[Space] Spotlight")):
            stage.view.board = on_board
            lines = [line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [cockpit.Line("")], stage.feed, "").lines]
            self.assertIn(word, "\n".join(lines[-3:]))
            self.assertEqual(any("AFTER THIS" in line for line in lines), not on_board)

    def test_a_window_that_is_too_small_for_it_keeps_the_former_keys(self):
        stage = staged(9, 1, 120, 40)
        lines = [line.text for line in scene.draw(stage.view, [], stage.now, 120, 40, [cockpit.Line("")], stage.feed, "").lines]
        self.assertFalse(stage.view.big)
        self.assertNotIn("[Space] board", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
