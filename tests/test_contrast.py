import re
import unicodedata
import unittest
from collections.abc import Iterator
from dataclasses import replace

from steer_it import cockpit, frames, scene, spotlight, stage, team
from steer_it.cockpit import Line
from steer_it.lanes import Lane
from steer_it.live import Meter
from steer_it.session import Group
from tests import test_team as crowds
from tests.test_attention import COMMAND, staged

LEVELS = (0, 95, 135, 175, 215, 255)
GROUNDS = {"black": (0, 0, 0), "1e1e1e": (30, 30, 30)}
SIZES = ((160, 48), (120, 40), (80, 24))
MARKS = "█▄▆▁▒●○┃■□▀"
OLD, FRESH = 3 * 3600, 60


def light(parts: tuple[int, ...]) -> float:
    red, green, blue = (part / 255 / 12.92 if part / 255 <= 0.04045 else ((part / 255 + 0.055) / 1.055) ** 2.4 for part in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(colour: int, ground: tuple[int, ...]) -> float:
    parts = (8 + 10 * (colour - 232),) * 3 if colour >= 232 else tuple(LEVELS[(colour - 16) // step % 6] for step in (36, 6, 1))
    return (light(parts) + 0.05) / (light(ground) + 0.05)


def read(percent: float, age: float) -> Meter:
    return Meter(percent, False, crowds.NOW + 8000, crowds.NOW - age, "")


def screen(columns: int, rows: int, count: int = 9, waiting: int = 0, age: float = FRESH, **state: bool) -> list[Line]:
    stand = staged(count, waiting, columns, rows, command=COMMAND if waiting else "")
    view, feed = stand.view, stand.feed
    feed.tools = lambda columns, now: [("claude", read(73, age), read(91, age)), ("codex", "not reported by Codex", read(22, age))]
    for row in view.rows:
        lane = feed.lanes.lanes[row.key] = Lane(row.name)
        for ago, group in ((3900, Group.WORKING), (3000, Group.WAITING), (2400, Group.IDLE), (600, Group.WORKING)):
            lane.change(stand.now - ago, group)
    for name, value in state.items():
        setattr(view, name, value)
    return scene.draw(view, [], stand.now, columns, rows, cockpit.key_lines(team.keys(view, False), columns, 1), feed).lines


def coloured(lines: list[Line]) -> Iterator[tuple[str, int]]:
    for line in lines:
        looks = [line.style] * len(line.text)
        for start, end, look in line.marks:
            looks[start:end] = [look] * (end - start)
        for glyph, look in zip(line.text, looks, strict=True):
            if found := re.search(r"38;5;(\d+)", look):
                yield glyph, int(found[1])


def screens() -> Iterator[tuple[str, list[Line]]]:
    for columns, rows in SIZES:
        for waiting in (0, 2):
            for state in ({}, {"board": True}, {"details": True}, {"changes": True}, {"ended": True}, {"failed": True}):
                for age in (FRESH, OLD):
                    yield f"{columns}x{rows} waiting={waiting} {state} age={age}", screen(columns, rows, 9, waiting, age, **state)


class Contrast(unittest.TestCase):
    def test_the_measure_knows_black_white_and_a_known_grey(self):
        self.assertAlmostEqual(contrast(231, GROUNDS["black"]), 21, places=2)
        self.assertAlmostEqual(contrast(244, GROUNDS["1e1e1e"]), 4.22, places=2)

    def test_each_letter_and_each_mark_on_the_screens_can_be_read_on_both_grounds(self):
        letters, marks = {}, {}
        for name, lines in screens():
            for glyph, colour in coloured(lines):
                if glyph in MARKS:
                    marks.setdefault(colour, (glyph, name))
                elif unicodedata.category(glyph)[0] in "LNPS" and not "─" <= glyph <= "╿":
                    letters.setdefault(colour, (glyph, name))
        self.assertGreater(len(letters), 8)
        self.assertGreater(len(marks), 8)
        for found, least in ((letters, 4.5), (marks, 3)):
            for colour, (glyph, name) in found.items():
                for ground, parts in GROUNDS.items():
                    with self.subTest(colour=colour, ground=ground, glyph=glyph, screen=name):
                        self.assertGreaterEqual(contrast(colour, parts), least)

    def test_each_colour_of_a_project_a_line_with_a_meaning_and_a_quiet_card_stands_out(self):
        for colour in {colour for pair in (*stage.TINTS, stage.PLAIN) for colour in pair} | {int(look.split(";")[-1]) for look in (frames.HALF, frames.PAST, frames.HOUR)}:
            for ground, parts in GROUNDS.items():
                with self.subTest(colour=colour, ground=ground):
                    self.assertGreaterEqual(contrast(colour, parts), 3)
        for look in spotlight.DIMMED.values():
            for ground, parts in GROUNDS.items():
                with self.subTest(look=look, ground=ground):
                    self.assertGreaterEqual(contrast(int(look.split(";")[-1]), parts), 4.5)


class OldUsage(unittest.TestCase):
    def bars(self, columns: int, rows: int, age: float, **state: bool) -> list[tuple[str, int]]:
        lines = screen(columns, rows, age=age, **state)
        usage = [line for line in lines if re.search(r"(?:claude|codex|5h|7d|5 hours|week).*[▄▆▒]+▁", line.text)]
        return [(glyph, colour) for glyph, colour in coloured(usage) if glyph in "▄▆▒"]

    def test_the_bar_of_an_old_reading_looks_different_with_and_without_colour(self):
        for name, columns, rows, state in (("front", 160, 48, {}), ("board", 160, 48, {"board": True}), ("box", 120, 40, {}), ("box with details", 160, 48, {"details": True})):
            with self.subTest(name=name):
                fresh, old = (self.bars(columns, rows, age, **state) for age in (FRESH, OLD))
                self.assertTrue(fresh and old)
                self.assertFalse({glyph for glyph, _ in fresh} & {glyph for glyph, _ in old})
                self.assertFalse({colour for _, colour in fresh} & {colour for _, colour in old})
