import unittest
from dataclasses import replace
from unittest import mock

from steer_it import frames, letters, spotlight, team
from steer_it.cockpit import Row
from steer_it.needs import Context, about
from steer_it.session import Group, Session
from steer_it.stage import Stage
from tests import test_areas

SIZES = ((3, 3), (7, 3), (12, 5))


def picture(stage: Stage) -> frames.Canvas:
    canvas = frames.Canvas(stage.columns, stage.rows)
    spotlight.draw(canvas, stage.rows - 2, stage)
    return canvas


def text_of(canvas: frames.Canvas, line: int) -> str:
    return "".join(glyph or " " for glyph in canvas.glyphs[line])


def solid(canvas: frames.Canvas, last: int) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in range(1, last):
        for glyph, style in zip(canvas.glyphs[line], canvas.styles[line], strict=True):
            if (glyph or " ") in "█▀▄▒":
                found[style.removeprefix("1;")] = found.get(style.removeprefix("1;"), 0) + 1
    return found


def words_in(canvas: frames.Canvas, words: str, style: str) -> bool:
    shape = [".".join(letters.SHAPES[one].split()[row] for one in words) for row in range(5)]
    dots: list[list[str]] = []
    for line in range(1, 12):
        upper, under = [], []
        for glyph, worn in zip(canvas.glyphs[line], canvas.styles[line], strict=True):
            on = (glyph or " ") if worn.removeprefix("1;") == style else " "
            upper.append("." if on in "█▀" else "#")
            under.append("." if on in "█▄" else "#")
        dots += [upper, under]
    rows = ["".join(row) for row in dots]
    return any(all(rows[top + at][left : left + len(shape[0])] == shape[at] for at in range(5)) for top in range(len(rows) - 4) for left in range(len(rows[0]) - len(shape[0])))


def head_of(canvas: frames.Canvas) -> int:
    return next(line for line in range(canvas.rows) if "THE LAST" in text_of(canvas, line))


class Heads(unittest.TestCase):
    def test_with_nobody_waiting_the_words_stand_large_in_the_calm_colour(self):
        for count, projects in SIZES:
            with self.subTest(sessions=count):
                canvas = picture(test_areas.staged(count, projects, 168, 59))
                self.assertTrue(words_in(canvas, "NOBODY NEEDS YOU", spotlight.CALM))
                self.assertNotIn(frames.HOT, solid(canvas, head_of(canvas)))

    def test_a_failed_read_never_claims_that_nobody_needs_him(self):
        stage = test_areas.staged(7, 3, 168, 59)
        stage.view.failed = True
        canvas = picture(stage)
        self.assertNotIn(spotlight.CALM, solid(canvas, head_of(canvas)))
        self.assertIn("Nobody is known to need you.", "\n".join(text_of(canvas, line) for line in range(head_of(canvas))))

    def test_a_waiting_session_takes_the_place_of_the_calm_words_and_moves_nothing(self):
        for count, projects in SIZES:
            with self.subTest(sessions=count):
                stage = test_areas.staged(count, projects, 168, 59)
                calm = picture(stage)
                row = stage.view.rows[-1]
                stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.WAITING, text="permission prompt"), prompts=[{"id": "3", "tool": "Bash", "command": "make the-bill"}])
                hot = picture(stage)
                self.assertEqual((head_of(calm), calm.places[head_of(calm) :]), (head_of(hot), hot.places[head_of(hot) :]))
                self.assertNotIn(spotlight.CALM, solid(hot, head_of(hot)))
                self.assertIn(frames.HOT, solid(hot, head_of(hot)))
                top = "\n".join(text_of(hot, line) for line in range(head_of(hot)))
                self.assertIn(team.called(row), top)
                self.assertIn("make the-bill", top)

    def test_a_reported_none_is_no_task_before_the_tracker_was_read(self):
        session = Session(Group.WORKING, "claude", "plum", "/w/plum", "", None, id="p-1")
        for item, shown in (("none", None), ("No task", None), ("plum-7", "plum-7")):
            with mock.patch("steer_it.needs._record", return_value={"item": item}), mock.patch("steer_it.needs._claims", return_value={}):
                self.assertEqual(about(session, Context({}, {}, [], []))["task"], shown)


if __name__ == "__main__":
    unittest.main()
