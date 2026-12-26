import re
import time
import unittest
from collections import Counter
from dataclasses import replace
from itertools import product
from unittest import mock

from steer_it import board, cockpit, frames, lanes, scene, timeline
from steer_it.cells import width_of
from steer_it.progress import Finished, Progress
from steer_it.session import Group
from steer_it.stage import Stage, number
from tests import test_areas, test_team
from tests.test_attention import staged
from tests.test_lower import used, with_usage

SIZES = ((150, 34), (168, 59), (170, 56), (250, 80))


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

    def test_a_title_is_never_cut_in_the_middle_of_a_word(self):
        words = {"Move", "the", "price", "list", "of", "each", "supplier", "into", "one", "table", "and", "keep", "old", "numbers", "readable"}
        text = "Move the price list of each supplier into one table and keep the old numbers readable"
        for width in range(12, 90):
            for lines in range(1, 4):
                found = board.wrap(text, width, lines)
                self.assertLessEqual(len(found), lines)
                self.assertLessEqual(max(map(width_of, found)), width)
                self.assertLessEqual({word.rstrip("…") for line in found for word in line.split()} - {""}, words)

    def test_done_today_is_the_sum_of_the_projects_and_names_the_rest(self):
        stage = staged(9, 0, 170, 56)
        now = stage.now
        name = Counter(row.project for row in stage.view.rows).most_common(1)[0][0]
        midnight = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
        records = [Finished(midnight + 1, who, "Undo", where, f"r-{place}") for place, (who, where) in enumerate((("-", name), ("", name), ("lime", name), ("lime", "elsewhere-1")))]
        stage.view.progress = Progress(done={name: (4, 9)}, finished=[*records, Finished(midnight - 5, "lime", "Undo", name, "r-9")], is_read=True)
        text = "\n".join(drawn(stage))
        self.assertIn("✓ 3 today", text)
        self.assertIn("4 of 9", text)
        self.assertIn("✓ 4 done today", text)
        self.assertEqual(board._today(stage).total(), 4)

    def test_a_project_without_a_goal_or_a_count_says_so(self):
        self.assertIn("no goal for today", "\n".join(drawn(staged(3, 0, 170, 56))))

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

    def test_a_goal_has_its_name_before_it_in_each_view_of_the_front_page(self):
        long = " ".join(["keep each tree of the orchard green through the whole dry summer"] * 4)
        for goal, first in (("Ship it", "Ship it"), (long, "keep each tree")):
            for count, columns, rows in ((1, 160, 48), (3, 160, 48), (9, 160, 48), (3, 250, 80), (3, 120, 40), (3, 80, 24)):
                if goal == long and columns < 160:
                    continue
                for as_board in (False, True) if count < 9 else (False,):
                    stage = staged(count, 0, columns, rows)
                    stage.view.goals = {row.project: goal for row in stage.view.rows}
                    stage.view.board = as_board
                    text = "\n".join(line.text for line in scene.draw(stage.view, [], stage.now, columns, rows, [cockpit.Line("")], stage.feed).lines)
                    with self.subTest(goal=first, count=count, size=(columns, rows), board=as_board):
                        self.assertRegex(text, rf"(?i)\bgoal:? +{first}")
                        if goal == "Ship it":
                            self.assertEqual(text.count(first), len(re.findall(rf"(?i)\bgoal:? +{first}", text)))

    def test_a_goal_with_a_long_first_word_keeps_its_start(self):
        for goal, count in product(("Internationalization-ready checkout", "Internationalizationreadycheckoutofeachshop"), (1, 3)):
            stage = test_areas.staged(count, 3, 160, 48)
            stage.view.goals = dict.fromkeys(stage.view.goals, goal)
            stage.view.progress = replace(stage.view.progress, done=dict.fromkeys(stage.view.progress.done, (3, 9)))
            stage.view.board = True
            text = "\n".join(line.text for line in scene.draw(stage.view, [], stage.now, 160, 48, [cockpit.Line("")], stage.feed).lines)
            with self.subTest(goal=goal, count=count):
                self.assertIn("goal: Internation", text)
                self.assertNotIn("goal…", text)

    def test_the_first_row_never_says_that_nobody_needs_you(self):
        for columns, rows in ((160, 48), (120, 40), (80, 24), (60, 20)):
            for change in ("calm", "waits", "saved", "asked", "failed", "elsewhere", "asks"):
                stage = staged(3, int(change == "waits"), columns, rows)
                row = stage.view.rows[-1]
                if change == "asked":
                    stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.IDLE, text="Shall I go north?"))
                    self.assertTrue(cockpit.asked(stage.view.rows[-1]))
                if change == "saved":
                    stage.view.rows[-1] = replace(row, told={**row.told, "question": "north or south?", "asked_at": stage.now - 60, "open": True})
                stage.view.failed = change == "failed"
                stage.view.elsewhere = stage.view.waits_elsewhere = int(change == "elsewhere")
                stage.view.asks = "press y to allow it" if change == "asks" else ""
                for as_board in (False, True):
                    stage.view.board = as_board
                    first = scene.draw(stage.view, [], stage.now, columns, rows, [cockpit.Line("")], stage.feed).lines[0].text
                    with self.subTest(size=(columns, rows), change=change, board=as_board):
                        self.assertNotIn("nobody", first.lower())
                        self.assertEqual("sessions not checked" in first, change == "failed", first)

    def test_a_session_that_ended_while_it_waited_was_not_answered(self):
        stage = staged(2, 0, 170, 56)
        seen = [lanes.Event(stage.now - 60, ("claude", name, "", 1), name, state, "waits", 300.0) for name, state in (("fig", Group.STOPPED), ("lime", Group.WORKING))]
        with mock.patch.object(stage.feed.lanes, "events", return_value=seen):
            self.assertEqual([name for _, _, name in board.questions(stage)], ["lime"])

    def test_a_prompt_that_went_away_is_closed_and_never_called_answered(self):
        for as_board in (False, True):
            stage = staged(5, 0, 170, 56)
            seen = [lanes.Event(stage.now - 60, ("claude", "lime", "", 1), "lime", Group.WORKING, "waits", 300.0)]
            with mock.patch.object(stage.feed.lanes, "events", return_value=seen):
                stage.view.board = as_board
                text = " ".join("\n".join(line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [cockpit.Line("")], stage.feed).lines).split())
            self.assertIn("ast question closed at ", text, as_board)
            self.assertIn("lime waited 5 min", text, as_board)
            self.assertNotIn("answered", text, as_board)

    def test_a_closed_question_stands_behind_the_word_that_nothing_waits_for_an_answer(self):
        for (columns, rows), as_board in product(((150, 46), (170, 56), (250, 80)), (False, True)):
            stage = staged(5, 0, columns, rows)
            test_team.all_read(stage.view)
            stage.view.board = as_board
            seen = [lanes.Event(stage.now - 60, ("claude", "lime", "", 1), "lime", Group.WORKING, "waits", 300.0)]
            with self.subTest(size=(columns, rows), board=as_board), mock.patch.object(stage.feed.lanes, "events", return_value=seen):
                lines = scene.draw(stage.view, [], stage.now, columns, rows, [cockpit.Line("")], stage.feed).lines
                closed = time.strftime("%H:%M", time.localtime(stage.now - 60))
                first = next(place for place, line in enumerate(lines) if "othing to answer" in line.text)
                then = next(place for place, line in enumerate(lines) if f"ast question closed at {closed}" in line.text)
                self.assertLess(first, then)
                self.assertIn("lime waited 5 min", " ".join(line.text for line in lines[then : then + 2]))
                self.assertFalse([line.text for line in lines[:first] if re.search("question|lime waited", line.text)])
                self.assertFalse([line.text for line in lines[1 : first + 1] if "5 sessions" in line.text])

    def test_a_long_name_never_takes_the_place_of_the_time_that_it_waited(self):
        name = "the-session-that-waters-the-long-old-hedges"
        for columns, as_board in product((150, 155, 170), (False, True)):
            stage = staged(5, 0, columns, 46)
            test_team.all_read(stage.view)
            stage.view.board = as_board
            seen = [lanes.Event(stage.now - 60, ("claude", name, "", 1), name, Group.WORKING, "waits", 300.0)]
            with self.subTest(columns=columns, board=as_board), mock.patch.object(stage.feed.lanes, "events", return_value=seen):
                text = " ".join(line.text for line in scene.draw(stage.view, [], stage.now, columns, 46, [cockpit.Line("")], stage.feed).lines)
                self.assertRegex(text, r"the-\S*…\S*es waited 5 min")

    def test_the_last_question_is_the_one_that_closed_last(self):
        for as_board in (False, True):
            stage = staged(5, 0, 170, 56)
            test_team.all_read(stage.view)
            stage.view.board = as_board
            seen = [lanes.Event(stage.now - ago, ("claude", name, "", 1), name, Group.WORKING, "waits", lasted) for name, ago, lasted in (("lime", 60, 1800.0), ("fig", 600, 120.0))]
            with self.subTest(board=as_board), mock.patch.object(stage.feed.lanes, "events", return_value=seen):
                text = " ".join(line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [cockpit.Line("")], stage.feed).lines)
                self.assertIn("lime waited 30 min", text)
                self.assertNotIn("fig waited", text)

    def test_a_closed_question_does_not_say_that_nothing_waits_when_a_session_asks_or_was_not_read(self):
        for change, as_board in product(("asks", "not read", "waits"), (False, True)):
            stage = staged(5, int(change == "waits"), 170, 56)
            test_team.all_read(stage.view)
            row = stage.view.rows[-1]
            if change != "waits":
                stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.IDLE, question="", text="Shall I go north?" if change == "asks" else ""))
            stage.view.board = as_board
            seen = [lanes.Event(stage.now - 60, ("claude", "lime", "", 1), "lime", Group.WORKING, "waits", 300.0)]
            with self.subTest(change=change, board=as_board), mock.patch.object(stage.feed.lanes, "events", return_value=seen):
                text = "\n".join(line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [cockpit.Line("")], stage.feed).lines)
                self.assertNotIn("nothing to answer", text.lower())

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
        top = "\n".join(lines[: board.PANEL + 2])
        self.assertIn(f"! {row.session.name} asks", top)
        self.assertIn("north or south?", top)
        self.assertRegex(top, rf"{number(row)}  \S+.* for 11 min")
        self.assertIn("● works on", "\n".join(lines))
        self.assertEqual(sum(one.session.group is Group.WORKING and not one.waits for one in stage.view.rows), works - 1)

    def test_a_held_command_counts_as_shown_only_when_the_board_shows_all_of_it(self):
        long = " ".join(f"part{place}" for place in range(150))
        for columns, rows in SIZES:
            for waiting in (1, 3):
                for command, whole in (("echo tree", True), (long, False)):
                    with self.subTest(size=(columns, rows), waiting=waiting, whole=whole):
                        stage = staged(12, waiting, columns, rows, command=command)
                        canvas = frames.Canvas(columns, rows)
                        shown = board.draw(canvas, rows - 2, stage)
                        text = "\n".join(line.text for line in canvas.lines())
                        self.assertEqual((shown, command.split()[-1] in text), (["3"] if whole else [], whole))

    def test_a_question_at_the_end_of_a_stopped_session_is_not_nobody(self):
        stage = staged(5, 0, 170, 56)
        row = stage.view.rows[-1]
        stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.IDLE, text="Shall I go on with the pages?"))
        top = "\n".join(drawn(stage)[: board.PANEL + 2])
        self.assertIn(f"? {row.session.name} asks", top)
        self.assertIn("Shall I go on with the pages?", top)
        self.assertNotIn("NOTHING WAITING", top)

    def test_a_question_stays_on_the_screen_while_its_session_works_and_counts_as_working(self):
        for columns, rows, as_board in ((170, 56, True), (170, 56, False), (150, 40, True), (120, 40, False), (80, 24, False)):
            stage = staged(5, 0, columns, rows)
            stage.view.board = as_board
            place = next(place for place, row in enumerate(stage.view.rows) if row.session.group is Group.WORKING)
            working = sum(row.session.group is Group.WORKING for row in stage.view.rows)
            row = stage.view.rows[place]
            stage.view.rows[place] = replace(row, session=replace(row.session, question="Shall I go on with the pages?", question_at=stage.now - 720))
            text = " ".join("\n".join(line.text for line in scene.draw(stage.view, [], stage.now, columns, rows, [cockpit.Line("")], stage.feed).lines).split())
            with self.subTest(size=(columns, rows), board=as_board):
                self.assertRegex(text, rf"{re.escape(row.session.name)} asks|1 waiting")
                self.assertIn("Shall I go on with the pages?", text)
                self.assertRegex(text, r"\b12 ?m")
                self.assertRegex(text, rf"\b{working} work")
                self.assertNotRegex(text, "(?i)then stopped|nothing waiting")

    def test_the_bars_of_the_usage_never_touch(self):
        for count in (3, 7, 9):
            lines = drawn(staged(count, 0, 170, 56))
            top = next(place for place, line in enumerate(lines) if " USAGE " in line)
            bars = [place for place, line in enumerate(lines) if place > top and re.search("[▄▁]{6}", line[118:])]
            self.assertTrue(all(after - before >= 2 for before, after in zip(bars, bars[1:], strict=False)), (count, bars))

    def test_the_bars_of_the_usage_on_the_board_have_no_colour(self):
        stage = with_usage(staged(7, 0, 170, 56), ("claude", used(73), used(35)))
        canvas = frames.Canvas(stage.columns, stage.rows)
        board.draw(canvas, stage.rows - 2, stage)
        lines = [line.text for line in canvas.lines()]
        top = next(line for line in range(canvas.rows) if " USAGE " in lines[line])
        left = lines[top].index("USAGE")
        found = {canvas.styles[line][at] for line in range(top + 1, canvas.rows) for at in range(left, canvas.columns) if canvas.glyphs[line][at] == "▄"}
        self.assertTrue(found)
        self.assertLessEqual(found, {frames.TEXT, frames.WHITE})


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
