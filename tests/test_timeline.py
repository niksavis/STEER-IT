import unittest
from dataclasses import replace

from steer_it import frames, timeline
from steer_it.cells import width_of
from steer_it.frames import BEFORE, NEED, NOW, SOFT, WHITE
from steer_it.lanes import Lane
from steer_it.session import Group
from steer_it.stage import Stage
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


def drawn(stage: Stage, loose: bool = True) -> tuple[list[str], frames.Canvas, int]:
    size = timeline.width(stage.columns)
    left = stage.columns - size
    canvas = frames.Canvas(stage.columns, 6)
    timeline.heads(canvas, 0, left, size, stage)
    timeline.grid(canvas, 1, 4, left, size, stage)
    timeline.lane(canvas, 2, left, size, stage.view.rows[0], stage, loose)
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
                        self.assertEqual({line[at] for line in lines[1:5]}, {"│"}, (columns, shift, at))
                        is_hour = lines[0][at + 1 : at + 3] == "00"
                        self.assertEqual(canvas.styles[0][left + at], frames.strong(WHITE) if is_hour else SOFT)
                        self.assertEqual(canvas.styles[1][left + at], timeline.FULL_LINE if is_hour else timeline.HALF_LINE)
                now = lines[0].index("now") + 1
                self.assertEqual({line[now] for line in lines[1:5]}, {"┃"})
                self.assertIn(":00", lines[0], (columns, shift)) if columns >= 110 else None

    def test_the_scale_depends_only_on_the_window(self):
        self.assertEqual([timeline.span(columns) / HOUR for columns in (200, 168, 120, 80)], [3, 3, 2, 1])
        self.assertEqual([timeline.width(columns) for columns in (168, 80, 72, 71)], [82, 22, 22, 0])

    def test_work_that_ended_and_work_of_this_turn_have_their_own_colour(self):
        stage = one(168, (2 * HOUR, Group.WORKING), (1.5 * HOUR, Group.IDLE), (HOUR, Group.WORKING), (HOUR / 2, "waits"), (HOUR / 4, Group.WORKING))
        lines, canvas, left = drawn(stage)
        styles = [canvas.styles[2][left + at] for at, glyph in enumerate(lines[2]) if glyph in "█▐▌"]
        self.assertEqual([style for at, style in enumerate(styles) if at == 0 or styles[at - 1] != style], [BEFORE, NOW, NEED, NOW])
        self.assertEqual(lines[2][lines[0].index("now")], "█")

    def test_idle_time_is_the_empty_grid(self):
        lines, _, _ = drawn(one(168, (2 * HOUR, Group.IDLE)))
        self.assertEqual(lines[2], lines[3])
        self.assertEqual(drawn(one(168))[0][2], lines[3])

    def test_a_bar_has_half_blocks_at_its_ends_only_in_loose_rows(self):
        found = set()
        for shift in range(0, 600, 60):
            stage = one(168, (2 * HOUR + shift, Group.WORKING), (HOUR + shift / 2, Group.IDLE))
            loose, tight = drawn(stage)[0][2], drawn(stage, loose=False)[0][2]
            bar = "".join(glyph for glyph in loose if glyph in "█▐▌")
            self.assertRegex(bar, "^▐?█+▌?$")
            found |= set(bar)
            self.assertEqual({glyph for glyph in tight if glyph in "█▐▌▆"}, {"▆"})
        self.assertEqual(found, set("█▐▌"))

    def test_a_short_piece_of_work_is_never_lost(self):
        lines, _, _ = drawn(one(168, (HOUR, Group.WORKING), (HOUR - 5, Group.IDLE)))
        self.assertEqual(sum(glyph in "█▐▌" for glyph in lines[2]), 1)

    def test_no_signal_is_dots_and_leaves_the_grid(self):
        lines, _, _ = drawn(one(168, (2.9 * HOUR, Group.UNKNOWN)))
        self.assertGreater(lines[2].count("·"), 20)
        self.assertEqual([at for at, glyph in enumerate(lines[2]) if glyph in "│┃"], [at for at, glyph in enumerate(lines[3]) if glyph in "│┃"])

    def test_a_quiet_session_shows_a_thin_line_since_its_last_sign(self):
        stage = one(168, (2 * HOUR, Group.WORKING), active=HOUR)
        self.assertIsNotNone(stage.still(stage.view.rows[0]))
        lines, _, _ = drawn(stage)
        self.assertRegex(lines[2], "█▌?━{20,}┃")

    def test_the_legend_names_only_what_occurs(self):
        for changes, words in (([], []), ([(HOUR, Group.WORKING)], ["works"]), ([(HOUR, Group.WORKING), (HOUR / 2, Group.IDLE)], ["worked"]), ([(HOUR, "waits"), (HOUR / 2, Group.UNKNOWN)], ["waited for you", "no signal"])):
            stage, canvas = one(168, *changes), frames.Canvas(168, 1)
            start = timeline.legend(canvas, 0, 166, stage)
            text = canvas.lines()[0].text
            self.assertEqual([word for word in ("works", "worked", "waited for you", "quiet", "no signal") if word in text], words)
            self.assertEqual(len(text.rstrip()), 167 if words else 0)
            self.assertEqual(text[:start].strip(), "")
        canvas = frames.Canvas(80, 1)
        timeline.legend(canvas, 0, 79, one(80, (HOUR, "waits"), (HOUR / 2, Group.UNKNOWN)), left=62)
        self.assertEqual(canvas.lines()[0].text.strip(), "█ waited for you")

    def test_a_crowd_draws_inside_the_area_at_each_size(self):
        for columns in (200, 168, 120, 80, 72):
            stage = staged(30, 4, columns, 40)
            for row in stage.view.rows:
                stage.view.rows.remove(row)
                stage.view.rows.insert(0, row)
                drawn(stage)


if __name__ == "__main__":
    unittest.main()
