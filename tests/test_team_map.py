import unittest
from itertools import pairwise

from steer_it import cockpit, frames, team_map
from steer_it.cells import width_of
from steer_it.frames import NEED, NOW, strong
from steer_it.stage import Stage
from tests import test_team as crowds

PROJECTS = ("harbor", "lantern", "meadow", "orchard", "quarry", "a-project-with-a-very-long-name", "tide")


def spread(count: int, waiting: int, projects: int = 7) -> Stage:
    made = crowds.crowd(count, waiting)
    told, place = {id(session): about for session, about in made}, {id(session): at for at, (session, _) in enumerate(made)}
    sessions, view = [session for session, _ in made], cockpit.View()
    view.update(sessions, cockpit.identities(sessions), lambda session: PROJECTS[place[id(session)] * projects // count], lambda session: told[id(session)], lambda session: [])
    return Stage(view, crowds.feed_of(cockpit.View()), crowds.NOW, 168, 59, low=True)


def drawn(stage: Stage, lines: int, room: int) -> tuple[list[str], frames.Canvas, int]:
    canvas = frames.Canvas(room + 6, lines + 2)
    hidden = team_map.draw(canvas, 1, lines, 3, room + 2, stage)
    texts = [line.text for line in canvas.lines()]
    assert not (texts[0] + texts[-1] + "".join(text[:3] + text[room + 3 :] for text in texts)).strip(), "the map leaves its area"
    assert {width_of(text) for text in texts} == {room + 6}
    return texts[1:-1], canvas, hidden


class TeamMap(unittest.TestCase):
    def test_each_session_has_one_place_with_its_own_number(self):
        for count, lines, room in ((1, 7, 82), (9, 7, 82), (40, 7, 82), (100, 7, 82), (30, 4, 78), (100, 7, 98)):
            stage = spread(count, min(count, 2))
            _, canvas, hidden = drawn(stage, lines, room)
            places = [place for row in canvas.places for place in row]
            self.assertEqual((hidden, sorted(number for _, _, number in places)), (0, sorted(row.number for row in stage.view.rows)), (count, room))
            for row in canvas.places:
                self.assertTrue(all(before[1] < after[0] for before, after in pairwise(row)))

    def test_a_small_team_has_one_line_for_each_project(self):
        lines, _, _ = drawn(spread(14, 1), 7, 82)
        self.assertEqual([line[3:].split()[0] for line in lines], ["harbor", "lantern", "a-project-with-…", "meadow", "orchard", "quarry", "tide"])

    def test_a_session_that_waits_is_never_the_one_that_is_left_out(self):
        stage = spread(100, 0)
        rows = stage.view.rows
        waiting = spread(100, 100).view.rows
        rows[-3:] = waiting[-3:]
        lines, canvas, hidden = drawn(stage, 3, 60)
        self.assertGreater(hidden, 20)
        self.assertIn(f"+{hidden}", lines[-1])
        numbers = {number for row in canvas.places for _, _, number in row}
        self.assertTrue(numbers >= {row.number for row in rows[-3:]})
        self.assertEqual(len(numbers), 100 - hidden)

    def test_each_state_has_its_own_sign(self):
        stage = spread(12, 1)
        lines, canvas, _ = drawn(stage, 7, 82)
        text = "\n".join(lines)
        for sign in "!●○×":
            self.assertIn(sign, text)
        styles = {glyph: canvas.styles[row][at] for row, glyphs in enumerate(canvas.glyphs) for at, glyph in enumerate(glyphs) if glyph in ("!", "●")}
        self.assertEqual(styles, {"!": strong(NEED), "●": NOW})

    def test_nothing_is_drawn_without_room_or_sessions(self):
        self.assertEqual(drawn(spread(9, 0), 2, 9)[2], 0)
        stage = spread(1, 0)
        stage.view.rows.clear()
        self.assertEqual("".join(drawn(stage, 3, 40)[0]).strip(), "")


if __name__ == "__main__":
    unittest.main()
