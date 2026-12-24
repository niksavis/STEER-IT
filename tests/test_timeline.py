import os
import time
import unittest
from dataclasses import replace
from itertools import product
from unittest import mock

from steer_it import frames, herdr, scene, spotlight, timeline
from steer_it.cells import width_of
from steer_it.cockpit import Line
from steer_it.frames import HOT, PAST, SOFT, TEXT
from steer_it.lanes import Lane
from steer_it.progress import Finished, Progress
from steer_it.session import Group
from steer_it.stage import Stage, tint_of
from tests.test_attention import staged

HOUR = 3600


def one(columns: int, *changes: tuple[float, object], active: float | None = None) -> Stage:
    stage = staged(1, 0, columns, 40)
    row = stage.view.rows[0]
    group = Group.WORKING if changes and changes[-1][1] is Group.WORKING else Group.IDLE
    row = replace(row, session=replace(row.session, group=group, since=stage.now - changes[-1][0] if changes else None, active=None if active is None else stage.now - active))
    stage.view.rows[:] = [row]
    lane = stage.feed.lanes.lanes[row.key] = Lane(row.name)
    for ago, state in changes:
        lane.change(stage.now - ago, state)
    return stage


def drawn(stage: Stage, solid: bool = True, above: bool = False) -> tuple[list[str], frames.Canvas, int]:
    size = timeline.width(stage.columns)
    left = stage.columns - size
    canvas = frames.Canvas(stage.columns, 7)
    timeline.heads(canvas, 0, left, size, stage)
    timeline.grid(canvas, 1, 5, left, size, stage)
    timeline.lane(canvas, 3, left, size, stage.view.rows[0], stage, above, solid)
    lines = [line.text for line in canvas.lines()]
    assert not any(line[:left].strip() for line in lines), "the timeline stands in the area of the list"
    assert {width_of(line) for line in lines} == {stage.columns}
    return [line[left:] for line in lines], canvas, left


class Timeline(unittest.TestCase):
    def test_each_label_stands_exactly_above_its_line_without_a_gap(self):
        for columns in (200, 168, 150, 120, 100, 80, 72):
            for shift in range(0, 3600, 420):
                stage = one(columns)
                stage = replace(stage, now=stage.now + shift)
                lines, canvas, left = drawn(stage)
                for at in range(len(lines[0])):
                    if lines[0][at] == ":":
                        self.assertTrue({line[at] for line in lines[1:6]} <= set("│┬┴┼┤├"), (columns, shift, at))
                        is_hour = lines[0][at + 1 : at + 3] == "00"
                        self.assertEqual(canvas.styles[0][left + at], frames.strong(TEXT) if is_hour else SOFT)
                now = lines[0].index("now")
                self.assertEqual(lines[0][now - 2 : now], "  ", (columns, shift))
                self.assertRegex(lines[0], ":[03]0", (columns, shift)) if columns >= 110 else None

    def test_work_is_a_half_bar_and_waiting_a_full_one_in_its_own_colour(self):
        stage = one(168, (2 * HOUR, Group.WORKING), (HOUR, "waits"), (HOUR / 2, Group.WORKING))
        lines, canvas, left = drawn(stage)
        tint = tint_of(stage, stage.view.rows[0])[0]
        bars = [(glyph, canvas.styles[3][left + at]) for at, glyph in enumerate(lines[3]) if glyph in "▄█"]
        self.assertEqual([bar for at, bar in enumerate(bars) if at == 0 or bars[at - 1] != bar], [("▄", tint), ("█", PAST), ("▄", tint)])
        stage = one(168, (2 * HOUR, Group.WORKING), (HOUR, "waits"))
        row = stage.view.rows[0]
        stage.view.rows[0] = replace(row, told={**row.told, "question": "north or south?", "asked_at": stage.now - HOUR, "open": True})
        lines, canvas, left = drawn(stage)
        self.assertEqual({canvas.styles[3][left + at] for at, glyph in enumerate(lines[3]) if glyph == "█"}, {HOT})

    def _screens(self, stage: Stage) -> dict[tuple, str]:
        found = {}
        for columns, rows in ((160, 48), (80, 24)):
            for view in ("cards", "board", "details"):
                stage.view.press("\x1b", stage.now)
                stage.view.board = view == "board"
                if view == "details":
                    stage.view.press("d", stage.now)
                lines = scene.draw(stage.view, [], stage.now, columns, rows, [Line("")], stage.feed).lines
                found[columns, view] = "\n".join(line.text for line in lines)
        return found

    def test_a_short_pause_starts_no_new_time_beside_its_unbroken_bar(self):
        for short in (Group.IDLE, Group.UNKNOWN, "away"):
            stage = one(160, (65 * 60, Group.WORKING), (11 * 60, short), (10 * 60, Group.WORKING))
            self.assertEqual(stage.lasted(stage.view.rows[0]), 65 * 60, short)
            for where, text in self._screens(stage).items():
                with self.subTest(short=short, where=where):
                    self.assertRegex(text, r"\b1h 05m\b")
                    self.assertNotRegex(text, r"\b10 ?m(in)?\b")

    def test_a_long_pause_a_question_and_other_work_start_a_new_time(self):
        for changes, minutes in (
            (((3900, Group.WORKING), (720, Group.IDLE), (600, Group.WORKING)), 10),
            (((3900, Group.WORKING), (660, "waits"), (600, Group.WORKING)), 10),
            (((3900, Group.IDLE), (660, Group.WORKING), (600, Group.IDLE)), 10),
            (((3900, Group.IDLE), (660, Group.UNKNOWN), (600, Group.IDLE)), 65),
        ):
            stage = one(160, *changes)
            self.assertEqual(stage.lasted(stage.view.rows[0]), minutes * 60, changes)

    def test_a_wait_counts_from_this_question(self):
        stage = one(160, (3900, "waits"), (660, Group.WORKING), (600, "waits"))
        row = stage.view.rows[0]
        stage.view.rows[0] = replace(row, told={**row.told, "question": "north or south?", "asked_at": stage.now - 600, "open": True})
        self.assertEqual(stage.lasted(stage.view.rows[0]), 600)
        for where, text in self._screens(stage).items():
            with self.subTest(where=where):
                self.assertRegex(text, r"\b10 ?m(in)?\b")
                self.assertNotRegex(text, r"\b1h 05m\b")

    def test_a_question_soon_after_another_one_counts_from_itself(self):
        for changes in (((3900, "waits"), (80, Group.IDLE), (20, "waits")), ((3900, Group.WORKING), (1800, "waits"))):
            stage = one(160, *changes)
            row = stage.view.rows[0]
            stage.view.rows[0] = replace(row, told={**row.told, "question": "north or south?", "asked_at": stage.now - 20, "open": True})
            self.assertEqual(stage.lasted(stage.view.rows[0]), 20, changes)

    def test_a_wait_that_only_herdr_saw_counts_from_the_moment_it_was_seen(self):
        for tool, columns, rows in product(("codex", "copilot"), (160, 80), (48, 24)):
            stage = replace(one(columns, (3600, Group.WORKING), (1500, "waits"), (1200, Group.WORKING), (60, "waits")), rows=rows)
            row = stage.view.rows[0]
            works = replace(row.session, tool=tool, group=Group.WORKING, since=stage.now - 3600)
            blocked = {"pane_id": "w1:p1", "agent": tool, "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": works.id}}
            with mock.patch.object(herdr, "inside", return_value=True), mock.patch.object(herdr, "_tabs", return_value=[]), mock.patch.object(herdr, "_last_known", return_value=([blocked], {}, time.monotonic())):
                (waits,) = herdr.with_waiting([works], tool)
            stage.view.rows[0] = replace(row, session=waits)
            text = "\n".join(line.text for line in scene.draw(stage.view, [], stage.now, columns, rows, [Line("")], stage.feed).lines)
            with self.subTest(tool=tool, size=(columns, rows)):
                self.assertEqual((waits.group, waits.since), (Group.WAITING, works.since))
                self.assertEqual(stage.lasted(stage.view.rows[0]), 60)
                self.assertNotRegex(text, r"\b1h\b")
                stage.feed.lanes.lanes.clear()
                self.assertIsNone(stage.lasted(stage.view.rows[0]))

    def _through_herdr(self, stage: Stage, tool: str, status: str, turn: float) -> Stage:
        row = stage.view.rows[0]
        works = replace(row.session, tool=tool, group=Group.WORKING, since=stage.now - turn)
        agent = {"pane_id": "w1:p1", "agent": tool, "agent_status": status, "tab_id": "w1:t1", "agent_session": {"value": works.id}}
        with mock.patch.object(herdr, "inside", return_value=True), mock.patch.object(herdr, "_tabs", return_value=[]), mock.patch.object(herdr, "_last_known", return_value=([agent], {}, time.monotonic())):
            (found,) = herdr.with_waiting([works], tool)
        stage.view.rows[0] = replace(row, session=found)
        return stage

    def test_work_after_an_answer_in_herdr_counts_from_the_answer_and_not_from_the_turn(self):
        for tool, waited in product(("codex", "copilot"), (10, 60, 300)):
            stage = self._through_herdr(one(160, (3660, Group.WORKING), (600 + waited, "waits"), (600, Group.WORKING)), tool, "working", 3660)
            row = stage.view.rows[0]
            self.assertEqual((row.session.group, row.since), (Group.WORKING, stage.now - 3660))
            self.assertEqual(stage.lasted(row), 600, (tool, waited))
            for where, text in self._screens(stage).items():
                times = "\n".join(line for line in text.split("\n") if "Worked" not in line)
                with self.subTest(tool=tool, waited=waited, where=where):
                    self.assertRegex(times, r"\b10 ?m(in)?\b")
                    self.assertNotRegex(times, r"\b1h 0[0-9]m\b")
            for ago, fresh in ((620 + waited, False), (300, True)):
                told = replace(row, told={**row.told, "now": "waters the ferns", "now_at": stage.now - ago})
                self.assertEqual(spotlight._fresh(stage, told), fresh, (tool, waited, ago))

    def test_the_time_of_the_tool_holds_where_the_cockpit_did_not_look(self):
        for between, minutes in (("away", 61), (Group.UNKNOWN, 61), (Group.IDLE, 10)):
            stage = self._through_herdr(one(160, (3660, Group.WORKING), (1200, between), (600, Group.WORKING)), "codex", "working", 3660)
            self.assertEqual(stage.lasted(stage.view.rows[0]), minutes * 60, between)

    def test_a_wait_in_herdr_goes_on_over_a_minute_in_which_the_cockpit_did_not_look(self):
        for between, ago in (("away", 1800), (Group.UNKNOWN, 1800), (Group.WORKING, 600), (Group.IDLE, 600)):
            stage = self._through_herdr(one(160, (3600, Group.WORKING), (1800, "waits"), (660, between), (600, "waits")), "codex", "blocked", 3600)
            self.assertEqual(stage.lasted(stage.view.rows[0]), ago, between)

    def test_a_wait_that_only_herdr_saw_stands_in_the_order_of_its_turn(self):
        stage = staged(2, 0, 160, 48)
        first, second = stage.view.rows[:2]
        claude = replace(first, session=replace(first.session, group=Group.WAITING, since=stage.now - 1800))
        codex = replace(second, session=replace(second.session, tool="codex", group=Group.WAITING, since=stage.now - 3600, wait_began_unseen=True))
        stage.view.rows[:] = [claude, codex]
        self.assertEqual([row.key for row in stage.waiting], [codex.key, claude.key])
        self.assertEqual([row.key for row in stage.view.urgent()], [codex.key, claude.key])

    def test_words_from_before_a_short_pause_are_not_the_words_of_now(self):
        stage = one(160, (900, Group.WORKING), (300, Group.IDLE), (240, Group.WORKING))
        row = stage.view.rows[0]
        for ago, fresh in ((400, False), (200, True)):
            told = replace(row, told={**row.told, "now": "waters the ferns", "now_at": stage.now - ago})
            self.assertEqual(spotlight._fresh(stage, told), fresh, ago)

    def test_a_bar_leaves_a_gap_to_the_bar_of_the_next_row(self):
        lines, _, _ = drawn(one(168, (2 * HOUR, Group.WORKING), (HOUR, "waits")), solid=False)
        self.assertNotRegex("".join(lines), "█")
        self.assertRegex(lines[3], "▄{10,}▆{10,}")

    def test_without_colour_waiting_has_its_own_sign(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            stage = one(168, (2 * HOUR, Group.WORKING), (HOUR, "waits"))
            self.assertRegex(drawn(stage)[0][3], "▄{10,}!{10,}")
            canvas = frames.Canvas(168, 1)
            canvas.lanes = stage.view.rows
            timeline.key_line(canvas, 0, 90, 167, stage)
            self.assertIn("! waited", canvas.lines()[0].text)

    def test_a_short_piece_of_work_is_never_lost(self):
        lines, _, _ = drawn(one(168, (HOUR, Group.WORKING), (HOUR - 200, Group.IDLE)))
        self.assertGreaterEqual(lines[3].count("▄"), 1)

    def test_a_session_without_history_draws_no_bar(self):
        self.assertNotRegex(drawn(one(168))[0][3], "[▄█]")

    def test_a_check_mark_stands_above_the_time_of_a_finished_record(self):
        stage = one(168, (2 * HOUR, Group.WORKING))
        name = stage.view.rows[0].session.name
        stage.view.progress = Progress(finished=[Finished(stage.now - HOUR, name, "Undo", "orchard", "r-1"), Finished(stage.now - HOUR, "someone-else", "Undo", "orchard", "r-2")], is_read=True)
        lines, _, _ = drawn(stage, above=True)
        self.assertEqual([line.count("✓") for line in lines], [0, 0, 1, 0, 0, 0, 0])
        whole = lines[0].index("now")
        self.assertAlmostEqual(lines[2].index("✓") / whole, 1 - HOUR / timeline.span(timeline.width(168)), delta=0.08)

    def test_the_window_is_the_shortest_that_holds_all_bars(self):
        for ago, until, hours in ((0.7, 0.4, 1), (1.2, 1, 1.5), (1.6, 1, 2), (2.5, 2, 3), (3.2, 2, 3.5), (9, 5, 6), (9, 8, 1)):
            stage = one(168, (ago * HOUR, Group.WORKING), (until * HOUR, Group.IDLE))
            for later in range(0, 900, 60):
                plot = timeline._plot(20, 148, replace(stage, now=stage.now + later))
                self.assertAlmostEqual((plot.end - plot.start) / HOUR, hours, delta=0.03 * hours, msg=(ago, later))

    def test_no_signal_is_dots(self):
        lines, _, _ = drawn(one(168, (1.9 * HOUR, Group.UNKNOWN)))
        self.assertGreater(lines[3].count("·"), 12)

    def test_the_legend_names_only_what_occurs(self):
        for changes, words in (([], ["idle"]), ([(HOUR, Group.WORKING)], ["worked", "idle"]), ([(HOUR, "waits"), (HOUR / 2, Group.UNKNOWN)], ["waited", "idle", "no signal"])):
            stage, canvas = one(168, *changes), frames.Canvas(168, 1)
            canvas.lanes = stage.view.rows
            start = timeline.key_line(canvas, 0, 90, 167, stage)
            text = canvas.lines()[0].text
            self.assertEqual([word for word in ("worked", "waited", "idle", "quiet", "no signal") if word in text], words)
            self.assertEqual(text[:start].strip(), "")

    def test_a_crowd_draws_inside_the_area_at_each_size(self):
        for columns in (200, 168, 120, 80, 72):
            stage = staged(30, 4, columns, 40)
            for row in stage.view.rows:
                stage.view.rows.remove(row)
                stage.view.rows.insert(0, row)
                drawn(stage)


if __name__ == "__main__":
    unittest.main()