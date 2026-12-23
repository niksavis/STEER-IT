import re
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, frames, kept, panels, scene, spotlight, tracks
from steer_it import stage as stage_module
from steer_it.cells import width_of
from steer_it.progress import Finished, Progress
from steer_it.session import Call, Group, Kind, Latest
from steer_it.stage import Stage, number
from tests import test_team as crowds
from tests.test_attention import staged

SIZES = ((150, 46), (168, 59), (170, 56), (250, 80))
NARROW = ((80, 20), (80, 24), (100, 30), (120, 40), (140, 52), (170, 24))
CROWDS = ((0, 0), (1, 0), (1, 1), (3, 1), (9, 0), (9, 1), (12, 1), (13, 0), (25, 2), (50, 3), (100, 1))


def painted(stage: Stage) -> tuple[frames.Canvas, list[str], list[str]]:
    canvas = frames.Canvas(stage.columns, stage.rows)
    shown = spotlight.draw(canvas, stage.rows - 2, stage)
    return canvas, [line.text for line in canvas.lines()], shown


def axis_of(lines: list[str]) -> int:
    return next(place for place, line in enumerate(lines) if line.rstrip().endswith("now"))


def held(stage: Stage, command: str) -> Stage:
    row = stage.waiting[0]
    stage.view.rows[stage.view.rows.index(row)] = replace(row, prompts=[{"id": "3", "tool": "Bash", "command": command, "answer": "http://localhost:8080/3"}])
    return stage


class Spotlight(unittest.TestCase):
    def test_each_session_has_a_place_to_click_or_is_named_by_the_scroll_line(self):
        for columns, rows in (*SIZES, *NARROW):
            for count, waiting in CROWDS:
                with self.subTest(size=(columns, rows), count=count, waiting=waiting):
                    stage = staged(count, waiting, columns, rows)
                    canvas, lines, _ = painted(stage)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual("".join(lines[-2:]).strip(), "")
                    self.assertEqual(set(stage.view.order), {row.key for row in stage.view.rows})
                    clickable = {place for line in range(rows) for _, _, place in canvas.places[line]}
                    hidden = sum(int(more) for line in lines for more in re.findall(r" (\d+) (?:above|below|more idle) ", line))
                    self.assertGreaterEqual(len(clickable) + hidden, count)
                    self.assertLessEqual({row.number for row in stage.waiting}, clickable)

    def test_the_question_of_the_oldest_wait_stands_whole_and_the_others_come_after_it(self):
        stage = held(staged(9, 3, 170, 56), "python3 tools/prices.py --apply")
        _, lines, shown = painted(stage)
        first, *others = stage.waiting
        text = "\n".join(lines)
        self.assertIn("! 3 sessions need you", lines[0])
        self.assertIn("python3 tools/prices.py --apply", text)
        self.assertIn(f"open {number(first)} to answer", text)
        after = "\n".join(line[122:] for line in lines[: axis_of(lines)])
        for row in others:
            self.assertRegex(after, rf"! +{number(row)} ")
        self.assertEqual(shown, ["3"])

    def test_a_small_window_shows_the_question_whole_and_cuts_no_text(self):
        for columns, rows in NARROW:
            for count, waiting in ((1, 1), (3, 1), (9, 1), (12, 3), (50, 3)):
                with self.subTest(size=(columns, rows), count=count, waiting=waiting):
                    lines = painted(held(staged(count, waiting, columns, rows), "python3 tools/prices.py --apply"))[1]
                    self.assertIn("python3 tools/prices.py --apply", "\n".join(lines))
                    self.assertNotIn("…", "\n".join(lines))

    def test_a_bar_of_work_is_one_row_high_and_a_wait_two(self):
        for columns, rows in (*SIZES, *NARROW):
            for waiting in (0, 1):
                with self.subTest(size=(columns, rows), waiting=waiting):
                    stage = staged(7, waiting, columns, rows)
                    stage = replace(stage, feed=crowds.feed_of(stage.view))
                    canvas, lines, _ = painted(stage)
                    first, left = axis_of(lines) + 1, tracks.left_of(columns)
                    for row in stage.view.rows:
                        own = [lines[line][left : columns - 3] for line in range(first, rows) if any(place == row.number and start < 5 for start, _, place in canvas.places[line])]
                        self.assertLessEqual(sum("▆" in text for text in own), 1)
                        self.assertLessEqual(sum("█" in text for text in own), 2 if row.waits else 0)

    def test_each_working_session_says_what_it_does_now(self):
        for columns, rows in SIZES[1:]:
            for count in (7, 9):
                with self.subTest(size=(columns, rows), count=count):
                    stage = staged(count, 0, columns, rows)
                    known = sum(row.session.group is Group.WORKING and row.session.text == "Edit session.py" for row in stage.view.rows)
                    self.assertGreaterEqual(known, 1)
                    self.assertEqual("\n".join(painted(stage)[1]).count("Edit session.py"), known)

    def test_the_line_of_now_never_names_a_tool(self):
        stage = staged(9, 0, 168, 59)
        row = next(row for row in stage.view.rows if row.session.group is Group.WORKING)
        for action, expected in (
            ("Bash: Count the open bills", "Count the open bills"),
            ("REPL", ""),
            ("Edit: src/prices.py", "edits src/prices.py"),
            ("mcp__shop__orders: Read the orders", "Read the orders"),
            ("Edit session.py", "Edit session.py"),
        ):
            with self.subTest(action=action):
                self.assertEqual(panels.doing(stage, replace(row, session=replace(row.session, action=action, text=""))), expected)

    def test_a_reported_line_is_shown_only_while_it_is_newer_than_the_start_of_the_work(self):
        stage = staged(9, 0, 168, 59)
        row = next(row for row in stage.view.rows if row.session.group is Group.WORKING)
        began = stage.feed.lanes.began(row)
        for at, expected in ((began - 1, ""), (stage.now - 1, "ready for restart"), (None, "")):
            with self.subTest(at=at):
                told = {**row.told, "now": "ready for restart", "now_at": at}
                self.assertEqual(panels.doing(stage, replace(row, told=told, session=replace(row.session, action="", text=""))), expected)

    def test_with_nothing_finished_the_chosen_session_shows_its_last_answer_beside_the_usage(self):
        stage = told(staged(7, 0, 168, 59), Latest(("The bill page is done.",), crowds.NOW - 60, ()))
        stage = replace(stage, feed=crowds.feed_of(stage.view))
        stage.view.usage = True
        with mock.patch.object(panels, "limits", return_value=[("claude", "week", "unknown")]):
            text = "\n".join(painted(stage)[1])
        self.assertEqual(text.count("The bill page is done."), 1)
        self.assertIn(f"LAST ANSWER OF {number(stage.chosen)}", text)

    def test_a_question_that_is_cut_allows_no_key(self):
        stage = held(staged(9, 1, 170, 56), "python3 tools/prices.py " + "--supplier north " * 200)
        self.assertEqual(painted(stage)[2], [])

    def test_the_sessions_keep_their_order_when_one_starts_to_wait(self):
        for count in (3, 6, 9):
            orders = []
            for waiting in (0, 1):
                canvas, lines, _ = painted(staged(count, waiting, 170, 56))
                orders.append(list(dict.fromkeys(place for line in range(axis_of(lines), 56) for start, _, place in canvas.places[line] if start < 5)))
            self.assertEqual(orders[0], orders[1], count)
            self.assertEqual(len(orders[0]), count)

    def test_a_finish_of_another_day_says_the_day(self):
        stage = staged(3, 0, 170, 56)
        row = stage.view.rows[0]
        midnight = time.mktime((*time.localtime(stage.now)[:3], 0, 0, 0, 0, 0, -1))
        stage.view.progress = Progress(finished=[Finished(midnight - 60, row.session.name, "Undo", row.project, "r-1")], is_read=True)
        day = time.strftime("%a", time.localtime(midnight - 60))
        lines = painted(stage)[1]
        self.assertRegex("\n".join(lines), rf"✓ {day} +1 Undo")
        self.assertNotIn("done today", lines[0])

    def test_a_project_colour_is_no_colour_of_a_state(self):
        states = {found.rpartition(";")[2] for found in (frames.HOT, frames.WARM, frames.NOW, cockpit.ASKED, frames.PICK)}
        self.assertFalse(states & {str(colour) for pair in stage_module.TINTS for colour in pair})
        self.assertEqual(len(stage_module.TINTS), cockpit.COLOURS)


def told(stage: Stage, latest: Latest | None) -> Stage:
    stage.view.rows = [replace(row, session=replace(row.session, tool="claude", latest=latest)) for row in stage.view.rows]
    return stage


class OneToThree(unittest.TestCase):
    def latest(self, stage, lines=30, calls=40):
        said = tuple(f"line {place} of the answer" for place in range(lines))
        return Latest(said, stage.now - 60, tuple(Call(f"Bash: step {place}", stage.now - 90 * place, None if place == 0 else 7.0) for place in range(calls)))

    def test_a_session_that_works_shows_its_call_and_the_answer_only_in_free_rows(self):
        for columns, rows in SIZES:
            for count in (1, 2, 3):
                with self.subTest(size=(columns, rows), count=count):
                    stage = staged(count, 0, columns, rows)
                    lines = painted(told(stage, self.latest(stage)))[1]
                    works = sum(row.session.group is Group.WORKING for row in stage.view.rows)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual("\n".join(lines).count("Edit session.py"), works)
                    title = next((place for place, line in enumerate(lines) if "LAST ANSWER OF 1" in line), rows)
                    self.assertNotIn("of the answer", "\n".join(lines[:title]))
                    self.assertIn("line 29 of the answer", "\n".join(lines[title:] or ["line 29 of the answer"]))

    def test_a_session_that_waits_shows_the_end_of_its_answer_beside_the_question(self):
        stage = staged(2, 1, 170, 56)
        lines = painted(told(stage, self.latest(stage)))[1]
        self.assertIn("line 29 of the answer", "\n".join(lines[: axis_of(lines)]))

    def test_a_folder_without_a_tracker_gets_one_line_and_no_internal_word(self):
        for columns, rows in SIZES:
            stage = staged(1, 0, columns, rows)
            told(stage, self.latest(stage))
            stage.view.tracked, stage.view.goals, stage.view.progress = False, {}, Progress()
            text = "\n".join(painted(stage)[1])
            self.assertEqual(text.count("steer workspace init FOLDER"), 1)
            for word in ("ledger", "null", "done today", "JUST FINISHED", "not read yet", "no record"):
                self.assertNotIn(word, text)

    def test_without_a_session_the_first_screen_says_how_to_start(self):
        for tracked in (True, False):
            stage = staged(0, 0, 170, 56)
            stage.view.tracked = tracked
            text = "\n".join(painted(stage)[1])
            self.assertIn("[s]  start a session", text)
            self.assertEqual("steer workspace init FOLDER" in text, not tracked)

    def test_no_more_than_three_empty_rows_follow_each_other(self):
        for columns, rows in SIZES[:3]:
            for count, waiting in ((2, 0), (2, 1), (3, 0), (3, 1)):
                stage = staged(count, waiting, columns, rows)
                stage = replace(stage, feed=crowds.feed_of(stage.view))
                lines = painted(told(stage, self.latest(stage)))[1][:-2]
                longest = max(len(run) for run in "".join("." if line.strip(" │┃▌") else " " for line in lines).split("."))
                self.assertLessEqual(longest, 3, (columns, rows, count, waiting))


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
    def lines(self, stage: Stage) -> list[str]:
        return [line.text for line in scene.draw(stage.view, [], stage.now, stage.columns, stage.rows, [cockpit.Line("")], stage.feed, "").lines]

    def test_space_changes_between_the_two_views(self):
        stage = staged(50, 1, 170, 56)
        for on_board, word in ((False, "[Space] board"), (True, "[Space] Spotlight")):
            stage.view.board = on_board
            lines = self.lines(stage)
            self.assertIn(word, "\n".join(lines[-3:]))
            self.assertEqual(any("TASK" in line for line in lines), on_board)

    def test_the_board_is_offered_only_when_the_sessions_do_not_fit_and_the_way_back_always(self):
        stage = staged(7, 0, 170, 56)
        self.assertNotIn("[Space]", "\n".join(self.lines(stage)))
        stage.view.board = True
        self.assertIn("[Space] Spotlight", "\n".join(self.lines(stage)))

    def test_a_small_window_has_one_view_and_does_not_name_another(self):
        for columns, rows in NARROW:
            stage = staged(50, 1, columns, rows)
            stage.view.board = True
            text = "\n".join(self.lines(stage))
            self.assertEqual((stage.view.big, stage.view.wide), (True, False))
            self.assertNotIn("[Space]", text)
            self.assertNotIn("TASK", text)


if __name__ == "__main__":
    unittest.main()
