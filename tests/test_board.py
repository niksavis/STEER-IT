import re
import time
import unittest
from collections import Counter
from dataclasses import replace

from steer_it import board, cockpit, frames, panels, phrases, scene, timeline
from steer_it.cells import width_of
from steer_it.progress import Finished, Progress
from steer_it.session import Group
from steer_it.stage import Stage, number
from tests.test_attention import staged

SIZES = ((150, 34), (168, 59), (170, 56), (250, 80))


def axis_of(lines: list[str]) -> int:
    return next(place for place, line in enumerate(lines) if line.rstrip().endswith("now"))


def drawn(stage: Stage) -> list[str]:
    canvas = frames.Canvas(stage.columns, stage.rows)
    board.draw(canvas, stage.rows - 2, stage)
    return [line.text for line in canvas.lines()]


class Board(unittest.TestCase):
    def test_each_session_is_on_the_board_or_named_by_the_scroll_line(self):
        for columns, rows in SIZES:
            for count, waiting in ((0, 0), (1, 0), (1, 1), (3, 1), (9, 0), (9, 1), (12, 1), (25, 2), (50, 3), (100, 1)):
                with self.subTest(size=(columns, rows), count=count, waiting=waiting):
                    stage = staged(count, waiting, columns, rows)
                    lines = drawn(stage)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual("".join(lines[-2:]).strip(), "")
                    self.assertEqual(set(stage.view.order), {row.key for row in stage.view.rows})
                    clickable = {place for line in range(rows) for _, _, place in frames_places(stage)[line]}
                    hidden = sum(int(every) - (int(last) - int(first) + 1) for line in lines for first, last, every in re.findall(r"(\d+)-(\d+) of (\d+) [─━]", line))
                    hidden += sum(int(more) for line in lines for more in re.findall(r"(\d+) (?:above|below) ", line))
                    self.assertGreaterEqual(len(clickable) + hidden, count)

    def test_idle_sessions_stand_in_the_small_list_and_take_no_cell(self):
        for columns, rows in SIZES[1:]:
            for count in (7, 12, 50):
                with self.subTest(size=(columns, rows), count=count):
                    stage = staged(count, 1, columns, rows)
                    lines = drawn(stage)
                    idle = [row for row in stage.view.rows if panels.is_idle(row)]
                    top = next(place for place, line in enumerate(lines) if f" {len(idle)} IDLE " in line)
                    listed = {place for line in frames_places(stage)[top:] for _, _, place in line}
                    self.assertEqual(listed, {row.number for row in idle})

    def test_a_text_is_whole_or_a_whole_clause_or_not_there(self):
        text = "Move the price list of each supplier into one table: the old numbers stay readable"
        clause = "Move the price list of each supplier into one table"
        for width in range(12, 90):
            for lines in range(1, 4):
                found = phrases.short(text, width, lines)
                self.assertLessEqual(len(found), lines)
                self.assertLessEqual(max(map(width_of, found), default=0), width)
                self.assertIn(" ".join(found), ("", clause, text))
        self.assertEqual(" ".join(phrases.short(text, 90)), text)
        self.assertEqual(" ".join(phrases.short(text, 60)), clause)
        self.assertEqual(phrases.short(text, 40), [])

    def test_done_today_is_the_sum_of_the_projects_and_names_the_rest(self):
        stage = staged(9, 0, 170, 56)
        now = stage.now
        name = Counter(row.project for row in stage.view.rows).most_common(1)[0][0]
        midnight = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
        records = [Finished(midnight + 1, who, "Undo", where, f"r-{place}") for place, (who, where) in enumerate((("-", name), ("", name), ("lime", name), ("lime", "elsewhere-1")))]
        stage.view.progress = Progress(done={name: (4, 9)}, finished=[*records, Finished(midnight - 5, "lime", "Undo", name, "r-9")], is_read=True)
        text = "\n".join(drawn(stage))
        self.assertIn("4 of 9", text)
        self.assertIn("✓ 4 done today", text)
        self.assertEqual(panels.today(stage).total(), 4)

    def test_one_project_has_one_goal_and_no_record_id(self):
        stage = staged(9, 0, 170, 56)
        stage.view.rows = [replace(row, project="grove" if place < 3 else "orchard") for place, row in enumerate(stage.view.rows)]
        self.assertTrue(any(row.told.get("role") == "orchestrator" for row in stage.view.rows[:3]))
        stage.view.goals = {"grove": "Ship it (plan b)"}
        text = "\n".join(drawn(stage))
        self.assertEqual(text.count("Ship it (plan b)"), 1)
        self.assertNotIn("ORCHESTRATOR", text)
        for told, shown in (("Ship it (tree-ab12.3)", "Ship it"), ("Ship it (tree-ab1, leaf-c2) now", "Ship it now"), ("Ship it (well-known)", "Ship it (well-known)")):
            self.assertEqual(cockpit.without_ids(told), shown)

    def test_a_note_stands_once(self):
        for rows in (34, 56):
            for note in ("The page is off", f"The page {'north ' * 26}"):
                stage = staged(3, 0, 170, rows)
                lines = [line.text for line in scene.draw(stage.view, [], stage.now, 170, rows, [cockpit.Line("")], stage.feed, note).lines]
                self.assertEqual("\n".join(lines).count("The page "), 1, (rows, note))

    def test_a_session_that_works_with_an_open_question_counts_as_waiting(self):
        stage = staged(5, 0, 170, 56)
        row = next(row for row in stage.view.rows if row.session.group is Group.WORKING)
        works = sum(one.session.group is Group.WORKING for one in stage.view.rows)
        place = stage.view.rows.index(row)
        stage.view.rows[place] = replace(row, told={**row.told, "question": "north or south?", "asked_at": stage.now - 700, "open": True})
        lines = drawn(stage)
        top = "\n".join(lines[: axis_of(lines)])
        self.assertIn("needs you", lines[0])
        self.assertIn("north or south?", top)
        self.assertIn(f"Session {number(row)} ", lines[0])
        self.assertRegex("\n".join(lines[axis_of(lines) :]), "! 11m")
        self.assertEqual(sum(one.session.group is Group.WORKING and not one.waits for one in stage.view.rows), works - 1)

    def test_a_question_at_the_end_of_a_stopped_session_is_not_nobody(self):
        stage = staged(5, 0, 170, 56)
        row = stage.view.rows[-1]
        stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.IDLE, text="Shall I go on with the pages?"))
        lines = drawn(stage)
        top = "\n".join(lines[: axis_of(lines)])
        self.assertIn("asked you a question", top)
        self.assertIn("Shall I go on with the pages?", top)
        self.assertNotIn("Nobody needs you", top)

    def test_the_bars_of_the_usage_never_touch(self):
        for count in (3, 7, 9):
            lines = drawn(staged(count, 0, 170, 56))
            top = next(place for place, line in enumerate(lines) if "USAGE " in line)
            bars = [place for place, line in enumerate(lines) if place > top and re.search("[▄▁]{6}", line[108:])]
            self.assertTrue(all(after - before >= 2 for before, after in zip(bars, bars[1:], strict=False)), (count, bars))


def frames_places(stage: Stage) -> list[list[tuple[int, int, int]]]:
    canvas = frames.Canvas(stage.columns, stage.rows)
    board.draw(canvas, stage.rows - 2, stage)
    return canvas.places


class Hours(unittest.TestCase):
    def test_the_half_hours_stand_at_equal_steps_under_their_labels_at_each_minute(self):
        for columns in (150, 168, 170, 250):
            base = staged(2, 0, columns, 56)
            for minute in range(0, 24 * 60, 7):
                stage = replace(base, now=base.now + 60 * minute)
                left = round(columns * 100 / 168)
                canvas = frames.Canvas(columns, 4)
                timeline.heads(canvas, 0, left, columns - left, stage)
                timeline.grid(canvas, 1, 3, left, columns - left, stage)
                heads, line = (canvas.lines()[place].text for place in (0, 2))
                marks = [at for at, glyph in enumerate(line[:-2]) if glyph == "│" and at > left]
                steps = {after - before for before, after in zip(marks, marks[1:], strict=False)}
                self.assertLessEqual(len(steps), 1, (columns, minute))
                named = [found.start() for found in re.finditer(r"\d\d:\d\d", heads)]
                self.assertTrue(all(at + 2 in marks for at in named), (columns, minute, named, marks))
                self.assertGreaterEqual(len(named), len([at for at in marks if left + 2 <= at <= columns - 8]), (columns, minute))


if __name__ == "__main__":
    unittest.main()
