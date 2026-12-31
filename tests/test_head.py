import re
import unittest
from dataclasses import replace
from itertools import product
from unittest import mock

from steer_it import frames, letters, signs, spotlight, team
from steer_it.needs import Context, about
from steer_it.session import Group, Session
from steer_it.stage import Stage
from tests import test_areas, test_team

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


GREENS = {"38;5;65", "38;5;71"}


def words_in(canvas: frames.Canvas, words: str, style: str, cut_out: bool = True) -> bool:
    shape = [".".join(letters.SHAPES[one].split()[row] for one in words) for row in range(5)]
    dots: list[list[str]] = []
    on_mark, off_mark = (".", "#") if cut_out else ("#", ".")
    for line in range(1, 12):
        upper, under = [], []
        for glyph, worn in zip(canvas.glyphs[line], canvas.styles[line], strict=True):
            on = (glyph or " ") if worn.removeprefix("1;") == style else " "
            upper.append(on_mark if on in "█▀" else off_mark)
            under.append(on_mark if on in "█▄" else off_mark)
        dots += [upper, under]
    rows = ["".join(row) for row in dots]
    return any(all(rows[top + at][left : left + len(shape[0])] == shape[at] for at in range(5)) for top in range(len(rows) - 4) for left in range(len(rows[0]) - len(shape[0])))


def head_of(canvas: frames.Canvas) -> int:
    return next(place for place, line in enumerate(canvas.lines()) if place > 1 and re.match(r" [┌┏] \S", line.text))


class Heads(unittest.TestCase):
    def test_with_no_known_wait_the_words_stand_in_one_line_and_without_a_signal_colour(self):
        for (count, projects), read in product(SIZES, (True, False)):
            with self.subTest(sessions=count, read=read):
                stage = test_areas.staged(count, projects, 168, 59)
                if read:
                    test_team.all_read(stage.view)
                canvas = picture(stage)
                said, colour = (signs.NOTHING, frames.SOFT) if read else (f"{len(stage.view.unchecked())} not checked", frames.WHITE.removeprefix("1;"))
                at = text_of(canvas, 0).index(said)
                self.assertEqual({style.removeprefix("1;") for style in canvas.styles[0][at : at + len(said)]}, {colour})
                self.assertFalse(words_in(canvas, said.upper(), colour, cut_out=read))
                self.assertNotIn(said, "".join(text_of(canvas, line) for line in range(1, canvas.rows)))
                self.assertFalse({*GREENS, frames.HOT} & set(solid(canvas, head_of(canvas))))

    def test_a_failed_read_never_claims_that_nothing_waits(self):
        stage = test_areas.staged(7, 3, 168, 59)
        stage.view.failed = True
        canvas = picture(stage)
        self.assertFalse(GREENS & set(solid(canvas, head_of(canvas))))
        self.assertIn("sessions not checked", "\n".join(text_of(canvas, line) for line in range(head_of(canvas))))

    def test_a_waiting_session_takes_the_place_of_the_calm_words_and_moves_nothing(self):
        for count, projects in SIZES:
            with self.subTest(sessions=count):
                stage = test_areas.staged(count, projects, 168, 59)
                test_team.all_read(stage.view)
                calm = picture(stage)
                row = stage.view.rows[-1]
                stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.WAITING, text="permission prompt"), prompts=[{"id": "3", "tool": "Bash", "command": "make the-bill"}])
                hot = picture(stage)
                self.assertEqual((head_of(calm), calm.places[head_of(calm) :]), (head_of(hot), hot.places[head_of(hot) :]))
                self.assertFalse(GREENS & set(solid(hot, head_of(hot))))
                self.assertIn(frames.HOT, solid(hot, head_of(hot)))
                top = "\n".join(text_of(hot, line) for line in range(head_of(hot)))
                self.assertTrue(all(words_in(hot, part, frames.HOT, cut_out=False) for part in team.called(row).upper().split("-")))
                self.assertIn("make the-bill", top)

    def test_a_name_without_room_for_large_letters_stands_whole_in_the_text(self):
        stage = test_areas.staged(7, 3, 168, 59)
        name = "the-long-name-of-a-session-that-nobody-shortens"
        row = stage.view.rows[-1]
        stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.WAITING, name=name, text="permission prompt"))
        canvas = picture(stage)
        self.assertIn(name[:12], "\n".join(text_of(canvas, line) for line in range(head_of(canvas))))

    def test_each_character_of_a_name_has_a_large_letter(self):
        for one in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._- ":
            with self.subTest(one):
                rows = letters.SHAPES[one].split()
                self.assertEqual((len(rows), len({len(row) for row in rows})), (5, 1))

    def test_what_comes_next_stands_under_the_cards_with_a_title_for_each_project(self):
        stage = test_areas.staged(7, 5, 168, 59)
        titles = {name: f"Write the {name} part of the plan so that each reader finds the date, the owner and the check of it" for name in test_areas.PROJECTS[:5]}
        stage.view.progress = replace(stage.view.progress, following=titles)
        canvas = picture(stage)
        top = [text_of(canvas, line) for line in range(head_of(canvas), canvas.rows)]
        found = [name for name in titles if any(f"{name}  " in line and "Write the" in line for line in top)]
        self.assertEqual((found, "more, [b]" in "".join(top)), (list(titles), False))

    def test_a_reported_none_is_no_task_before_the_tracker_was_read(self):
        session = Session(Group.WORKING, "claude", "plum", "/w/plum", "", None, id="p-1")
        for item, shown in (("none", None), ("No task", None), ("plum-7", "plum-7")):
            with mock.patch("steer_it.needs._record", return_value={"item": item}), mock.patch("steer_it.needs._claims", return_value={}):
                self.assertEqual(about(session, Context({}, {}, [], []))["task"], shown)


if __name__ == "__main__":
    unittest.main()
