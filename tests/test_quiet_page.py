import re
import unittest
from dataclasses import replace
from itertools import product

from steer_it import frames, spotlight
from steer_it.session import Group
from tests import test_areas
from tests.test_team import LOUD, NOW, crowd, drawn, feed_of, style_at, texts, view_of

SIZES = ((80, 22), (100, 24), (120, 40), (150, 45), (170, 55), (378, 56))
KEY = re.compile(r"\[(?:[a-z?]|Enter|Tab|Space|Esc|\d-\d)\]")
QUESTION = "Shall I also write the page for the guests?"


def fed(view):
    feed = feed_of(view)
    feed.windows = {"five_hour": {"used_percentage": 59, "resets_at": NOW + 3600, "read_at": NOW - 60}}
    return feed


def screen_of(view, columns, rows):
    return drawn(view, columns, rows, fed(view)).lines


class QuietPage(unittest.TestCase):
    def test_the_usage_and_the_keys_never_share_a_line_and_the_last_line_has_only_keys(self):
        for (columns, rows), waiting in product(SIZES, (0, 1)):
            view = view_of(crowd(5, waiting))
            lines = [line.text for line in screen_of(view, columns, rows)]
            usage = [line for line in lines if re.search(r"\d+% used|\b59%", line)]
            with self.subTest(size=(columns, rows), waiting=waiting):
                self.assertTrue(usage)
                self.assertFalse([line for line in usage if KEY.search(line)])
                self.assertTrue(lines[-1].rstrip().endswith("[?] all keys"), lines[-1])

    def test_the_heading_of_the_orchestrator_never_stands_without_a_row_below_it(self):
        for rows, count, waiting in product(range(16, 34), (1, 5, 9), (0, 1)):
            lines = [line.text for line in screen_of(view_of(crowd(count, waiting)), 80, rows)]
            for place, line in enumerate(lines):
                if "ORCHESTRATOR" in line:
                    with self.subTest(rows=rows, count=count, waiting=waiting):
                        self.assertRegex(lines[place + 1], r"No Orchestrator runs|\d")

    def test_a_long_question_is_whole_while_there_is_free_room_beside_it(self):
        asks = " ".join(f"word{number}" for number in range(90)) + "?"
        for count, place in product((1, 5), ("text", "asked")):
            made = [(replace(one, **{place: asks}) if one.group is Group.WAITING else one, told) for one, told in crowd(count, 1)]
            shown = " ".join(line.text for line in screen_of(view_of(made), 380, 56))
            with self.subTest(count=count, place=place):
                self.assertFalse([word for word in asks.split() if word not in shown])

    def test_the_goal_area_is_as_high_as_what_it_shows_and_the_cards_get_the_rest(self):
        first, other = test_areas.PROJECTS[:2]
        for (columns, rows), waiting in product(((188, 57), (250, 60), (380, 56)), (0, 1)):
            for done, today, high in (({}, "", 1), ({}, first, 2), ({first: (69, 112)}, "", 7), ({first: (69, 112)}, other, 7)):
                with self.subTest(size=(columns, rows), waiting=waiting, done=done, today=today):
                    stage = test_areas.staged(6, 2, columns, rows, waiting)
                    view = stage.view
                    view.goals = dict.fromkeys(view.goals, "Bake each day")
                    view.progress = replace(view.progress, done=done, finished=[one for one in view.progress.finished if one.project == today])
                    canvas = frames.Canvas(columns, rows)
                    spotlight.draw(canvas, rows - 2, stage)
                    lines = [line.text for line in canvas.lines()]
                    top = next(place for place, line in enumerate(lines) if "goal: Bake each day" in line)
                    end = next(place for place, line in enumerate(lines) if place > top and line.startswith(" └"))
                    self.assertEqual(lines[top].count("goal: Bake each day"), 2)
                    self.assertEqual(end - top, high)
                    under = " ".join(lines[top:end])
                    self.assertEqual("69 of 112 done" in under, bool(done))
                    self.assertEqual(" today" in under, bool(today))

    def test_the_usage_stands_once_when_nothing_runs(self):
        for columns, rows in SIZES:
            shown = "\n".join(line.text for line in screen_of(view_of([]), columns, rows))
            with self.subTest(size=(columns, rows)):
                self.assertEqual(shown.count("59%"), 1, shown)

    def test_z_hides_the_usage_and_shows_it_again_and_u_changes_nothing(self):
        for columns, rows in SIZES:
            view, seen = view_of(crowd(5, 0)), []
            for key in ("", "z", "z", "u"):
                if key:
                    view.press(key, NOW)
                seen.append("59%" in "\n".join(texts(drawn(view, columns, rows, fed(view)))))
            with self.subTest(size=(columns, rows)):
                self.assertEqual(seen, [True, False, True, True])

    def test_a_guess_is_named_in_a_quiet_colour_and_the_page_still_says_that_nothing_waits(self):
        made = crowd(5, 0)
        made = [(replace(one, group=Group.WORKING), told) for one, told in made]
        made[-1] = (replace(made[-1][0], group=Group.IDLE, name="tide", text=QUESTION, question=QUESTION, question_read=True), made[-1][1])
        for columns, rows in SIZES:
            view = view_of(made)
            lines = screen_of(view, columns, rows)
            shown = "\n".join(line.text for line in lines)
            line = next((line for line in lines if re.search(r"\? .*may ask", line.text)), None)
            with self.subTest(size=(columns, rows)):
                self.assertIsNotNone(line, shown)
                self.assertIn("nothing waits for you", lines[0].text)
                self.assertNotIn("asks you", shown.lower())
                style = style_at(line, line.text.index("may ask"))
                self.assertFalse([loud for loud in LOUD if loud in style], style)
                view.choose(next(row.number for row in view.rows if row.session.name == "tide"))
                self.assertIn(QUESTION[:20], "\n".join(line.text for line in screen_of(view, columns, rows)))


if __name__ == "__main__":
    unittest.main()
