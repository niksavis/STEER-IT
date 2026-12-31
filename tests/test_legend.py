import re
import unittest
from unittest import mock

from steer_it import board, frames, lanes, openings, scene, spotlight, team
from steer_it.cockpit import GUESSED, View
from steer_it.session import Group
from steer_it.stage import Stage
from tests import test_areas
from tests import test_team as crowds

BARS, SQUARES = "▄▆", "▆▌▁▖"
SAMPLE = re.compile(rf"([{SQUARES}]+) (?:(\d+) today|= (\d+) tasks)")
SIZES = ((1, 1), (3, 1), (6, 3), (7, 3), (12, 5), (12, 6))


def worked(count: int, projects: int, waiting: int = 0) -> Stage:
    stage = test_areas.staged(count, projects, 168, 59, waiting)
    for row in stage.view.rows:
        lane = lanes.Lane(row.session.name, seen=crowds.NOW)
        for at, state in ((crowds.NOW - 7200, Group.WORKING), (crowds.NOW - 1800, "waits" if row.waits else Group.IDLE), (crowds.NOW - 600, "waits" if row.waits else row.session.group)):
            if lane.state() != state:
                lane.changes.append((at, state))
                lane.times.append(at)
        stage.feed.lanes.lanes[row.key] = lane
    return stage


def text_of(canvas: frames.Canvas, line: int) -> str:
    return "".join(glyph or " " for glyph in canvas.glyphs[line])


def colour(canvas: frames.Canvas, line: int, at: int) -> str:
    return canvas.styles[line][at].removeprefix("1;")


def before(canvas: frames.Canvas, word: str) -> tuple[int, set[str]]:
    line = next(line for line in range(canvas.rows) if re.search(rf"[{BARS}] {word}\b", text_of(canvas, line)))
    at, found = text_of(canvas, line).index(f" {word}") - 1, set[str]()
    while (canvas.glyphs[line][at] or " ") in BARS:
        found.add(colour(canvas, line, at))
        at -= 1
    return line, found


def colours(canvas: frames.Canvas, lines: range, left: int, glyphs: str) -> set[str]:
    return {colour(canvas, line, at) for line in lines for at in range(left, canvas.columns) if (canvas.glyphs[line][at] or " ") in glyphs} - {frames.HOT}


def framed(stage: Stage) -> tuple[frames.Canvas, list[tuple[int, int, int, int]]]:
    canvas, boxes = frames.Canvas(stage.columns, stage.rows), []
    drawn = canvas.box

    def box(left: int, top: int, right: int, bottom: int, *look: object) -> None:
        if not look or look[0] != frames.HOT:
            boxes.append((left, top, right, bottom))
        drawn(left, top, right, bottom, *look)

    with mock.patch.object(canvas, "box", box):
        spotlight.draw(canvas, stage.rows - 2, stage)
    legend, _ = before(canvas, "worked")
    return canvas, [found for found in boxes if found[1] > legend]


class Legends(unittest.TestCase):
    def test_worked_is_explained_in_each_colour_that_its_bars_have(self):
        for count, projects in SIZES:
            for waiting in (0, 1):
                with self.subTest(sessions=count, projects=projects, waiting=waiting):
                    stage = worked(count, projects, waiting)
                    canvas, boxes = framed(stage)
                    line, sample = before(canvas, "worked")
                    self.assertEqual(sample, colours(canvas, range(line + 1, min(top for _, top, _, _ in boxes)), 30, BARS))
                    self.assertEqual(len(sample), projects)

    def test_the_board_explains_worked_in_each_colour_that_its_bars_have(self):
        for count, projects in SIZES:
            with self.subTest(sessions=count, projects=projects):
                stage = worked(count, projects)
                canvas = frames.Canvas(stage.columns, stage.rows)
                board.draw(canvas, stage.rows - 2, stage)
                board.legend(canvas, stage.rows - 1, stage)
                _, sample = before(canvas, "worked")
                top = next(line for line in range(canvas.rows) if text_of(canvas, line).rstrip().endswith("now"))
                bottom = next(line for line in range(canvas.rows) if re.search("○ IDLE|JUST FINISHED", text_of(canvas, line)) and line > top)
                self.assertEqual(sample, colours(canvas, range(top + 1, bottom), board._grid(stage).lane, BARS))

    def test_a_small_window_explains_only_the_bars_that_are_in_view(self):
        for count, projects in SIZES:
            stage, made, plain = worked(count, projects), list[frames.Canvas](), frames.Canvas
            with mock.patch.object(frames, "Canvas", lambda *size: made.append(plain(*size)) or made[-1]):
                scene.draw(stage.view, [], stage.now, 80, 24, [], stage.feed)
            with self.subTest(sessions=count, projects=projects):
                line, sample = before(made[0], "worked")
                self.assertEqual(sample, colours(made[0], range(line), 58, BARS))

    def test_each_frame_explains_its_squares_in_the_colours_that_they_have(self):
        for count, projects in SIZES:
            canvas, boxes = framed(worked(count, projects))
            for left, top, right, bottom in boxes:
                marks, samples, today = set[str](), set[str](), set[str]()
                for line in range(top, bottom + 1):
                    text, taken = text_of(canvas, line)[left : right + 1], set[int]()
                    for found in SAMPLE.finditer(text):
                        taken |= set(range(*found.span(1)))
                        samples |= {colour(canvas, line, left + at) for at in range(*found.span(1))}
                        today |= {colour(canvas, line, left + at) for at in range(*found.span(1)) if found[2]}
                    marks |= {colour(canvas, line, left + at) for at, glyph in enumerate(text) if glyph in SQUARES and at not in taken}
                marks -= {frames.PICK}
                bright = colour(canvas, top, left + 2)
                with self.subTest(sessions=count, projects=projects, frame=text_of(canvas, top)[left : right + 1]):
                    self.assertIn(bright, marks)
                    self.assertEqual(today, {bright})
                    self.assertLessEqual(samples, marks)

    def test_the_help_shows_a_sign_in_the_colour_that_it_has_and_only_where_it_is_drawn(self):
        for columns, leads in ((team.SIDE_BY_SIDE, False), (team.SIDE_BY_SIDE - 1, True)):
            lines = openings.keys(View(), "turn off", "let the mouse mark text", [], columns).fill(columns, 60)
            with self.subTest(columns=columns):
                asked = next(line for line in lines if "it may ask, a guess" in line.text)
                self.assertIn(GUESSED, [style for _, _, style in asked.marks])
                self.assertEqual(any(team.LEAD in line.text for line in lines), leads)

    def test_the_help_in_a_small_window_keeps_each_key_and_says_which_text_is_hidden(self):
        note = "Codex and Copilot: text hidden here, shown only outside tmux, screen, zellij and herdr."
        for room in (14, 30):
            lines = openings.keys(View(), "turn off", "let the mouse mark text", [note], 80).fill(78, room)
            text = " ".join(" ".join(line.text for line in lines).split())
            with self.subTest(room=room):
                self.assertLessEqual(len(lines), room)
                self.assertIn(note, text)
                for key in ("PgUp PgDn", "F6", "f F8", "Enter", "Del", "Space", "Esc"):
                    self.assertIn(key, text)

    def test_the_help_names_the_key_for_questions_under_open_and_write(self):
        for tabs, columns in ((False, 80), (True, 80), (True, 160)):
            view = View()
            view.tabs = tabs
            groups = dict(openings.groups(view, "turn off", "let the mouse mark text", columns))
            text = " ".join(" ".join(line.text for line in openings.keys(view, "turn off", "let the mouse mark text", [], columns).fill(columns - 2, 21)).split())
            with self.subTest(tabs=tabs, columns=columns):
                self.assertEqual([key for key, told in groups["Open and write"] if "questions" in told], ["f" if tabs else "f F8"])
                self.assertIn("answer here: the questions", text)
                self.assertEqual("F8 the same as f, from a tab" in text, tabs)

    def test_the_help_names_the_key_for_questions_also_where_only_six_rows_have_room(self):
        view = View()
        view.tabs = True
        text = " ".join(" ".join(line.text for line in openings.keys(view, "turn off", "let the mouse mark text", ["a note"], 80).fill(78, 6)).split())
        self.assertIn("f answer here: the questions", text)
        self.assertIn("F8 the same as f, from a tab", text)


if __name__ == "__main__":
    unittest.main()
