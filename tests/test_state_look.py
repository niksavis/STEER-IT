import os
import re
import unittest
from unittest import mock

from steer_it import openings
from steer_it.cockpit import ASKED, GUESSED, Screen, View
from steer_it.frames import HOT, NOW, SOFT
from steer_it.session import Group, Session
from tests import test_team
from tests.test_team import crowd, drawn, feed_of, style_at, view_of

MADE = {
    "harbour": (Group.WORKING, "Edit report.py", NOW, "●"),
    "orchard": (Group.IDLE, "The change is made.", SOFT, "○"),
    "granary": (Group.IDLE, "Which colour do you want?", GUESSED, "?"),
    "windmill": (Group.WAITING, "Delete the old index?", HOT, "!"),
    "quarry": (Group.IDLE, "The service did not answer.", ASKED, "▲"),
}
FAULTS = {"quarry": "error"}
CARDS, LISTS = ((150, 46), (170, 56), (380, 58)), ((150, 38), (120, 40), (80, 24), (60, 16))
PLAIN_LIST = {HOT: "38;5;209", SOFT: "38;5;244"}
TIME_LANES = ((150, 46), (170, 56), (120, 40), (80, 24))


def screen_of(names: tuple[str, ...], columns: int, rows: int, board: bool = False) -> Screen:
    view = view_of([(Session(MADE[name][0], "claude", name, "", MADE[name][1], test_team.NOW - 300, id=name, fault=FAULTS.get(name, "")), {}) for name in names])
    view.board = board
    return drawn(view, columns, rows, feed_of(view))


def parts_of(screen: Screen, name: str) -> list[tuple[str, list[str]]]:
    found = []
    number = list(MADE).index(name) + 1
    for line in screen.lines:
        for left, right, row in line.places or [(0, len(line.text), line.row)]:
            if row == number:
                found.append((line.text[left:right], [style_at(line, at).removeprefix("1;") for at in range(left, min(right, len(line.text)))]))
    return found


def loud(screen: Screen) -> set[str]:
    return {style.removeprefix("1;") for line in screen.lines for style in (line.style, *(style for _, _, style in line.marks))} & {HOT, ASKED, PLAIN_LIST[HOT]}


class InColour(unittest.TestCase):
    def test_the_number_and_the_name_of_each_session_have_the_colour_of_its_state(self):
        for columns, rows in (*CARDS, *LISTS):
            screen = screen_of(tuple(MADE), columns, rows)
            for number, (name, (_, _, tone, _)) in enumerate(MADE.items(), 1):
                tone = PLAIN_LIST.get(tone, tone) if columns == 60 else tone
                with self.subTest(size=(columns, rows), name=name):
                    looks = [styles for text, styles in parts_of(screen, name) if name in text]
                    self.assertTrue(looks)
                    for (text, _), styles in zip([part for part in parts_of(screen, name) if name in part[0]], looks, strict=True):
                        at = text.index(name)
                        self.assertEqual(set(styles[at : at + len(name)]), {tone})
                        self.assertEqual(styles[text.index(str(number))], tone)

    def test_a_card_has_the_state_on_its_whole_edge_and_across_its_line_of_state(self):
        edges = {"harbour": ("┃", "━"), "orchard": (" ", " "), "granary": ("┃", "━"), "windmill": (" ", "█"), "quarry": ("┃", "━")}
        for columns, rows in CARDS:
            screen = screen_of(tuple(MADE), columns, rows)
            for name, (edge, fill) in edges.items():
                with self.subTest(size=(columns, rows), name=name):
                    tone, sign = MADE[name][2:]
                    parts = parts_of(screen, name)
                    top = next(place for place, (text, _) in enumerate(parts) if re.match(rf".\d {name}", text))
                    card = [part for part in parts[top:] if len(part[0]) == len(parts[top][0])]
                    self.assertGreater(len(card), 8)
                    if name != "windmill":
                        self.assertEqual({text[0] for text, _ in card}, {edge})
                    if edge != " ":
                        self.assertEqual({styles[0] for _, styles in card}, {tone})
                    state, styles = next((text, styles) for text, styles in card if re.match(rf".{re.escape(sign)} [A-Z]", text))
                    rest = state[re.match(r".. (?:ASKS YOU|MAY ASK|[A-Z]+)(?: +\d+ min)?", state).end() :].strip()
                    self.assertEqual(set(rest), set(fill.strip()))
                    if rest:
                        self.assertEqual(styles[state.rindex(fill)], tone)

    def test_only_a_session_that_waits_has_a_heavy_frame_and_red(self):
        for columns, rows in (*CARDS, *LISTS):
            with self.subTest(size=(columns, rows)):
                self.assertEqual(loud(screen_of(("harbour", "orchard"), columns, rows)), set())
                self.assertEqual(loud(screen_of(("harbour", "orchard", "granary"), columns, rows)), set())
                self.assertTrue(loud(screen_of(tuple(MADE), columns, rows)) - {ASKED})
        for columns, rows in CARDS:
            with self.subTest(size=(columns, rows)):
                calm = "".join(line.text for line in screen_of(("harbour", "orchard"), columns, rows).lines)
                self.assertNotRegex(calm, "[┏┓┗┛┲┱]")
                card = next(line.text for line in screen_of(tuple(MADE), columns, rows).lines if "┌ shop " in line.text)
                self.assertRegex(card, "[┲┏]━+[┓┱]")

    def test_the_time_lane_of_a_guess_is_quiet_and_the_legend_names_it(self):
        for columns, rows in TIME_LANES:
            with self.subTest(size=(columns, rows)):
                lanes = [(text, styles) for text, styles in parts_of(screen_of(tuple(MADE), columns, rows, board=True), "granary") if re.search("[█▆]{9}", text)]
                self.assertTrue(lanes)
                self.assertEqual({styles[at] for text, styles in lanes for at in range(text.index("granary") + 8 if "granary" in text else 1, len(text)) if text[at] in "█▆"}, {GUESSED})
        screen = screen_of(tuple(MADE), 170, 56, board=True)
        legend = next(line for line in screen.lines if "worked" in line.text)
        self.assertRegex(legend.text, r"██ asks you +██ may ask")
        self.assertEqual(style_at(legend, legend.text.index("██ may ask")), GUESSED)

    def test_the_help_explains_the_signs_in_their_colours(self):
        lines = openings.keys(View(), "turn off", "let the mouse mark text", [], 170).fill(170, 60)
        for words, tone in (("it asks you, it waits", f"1;{HOT}"), ("it may ask, a guess", GUESSED), ("it works", f"1;{NOW}"), ("it is idle", SOFT), ("it stopped with an error", f"1;{ASKED}")):
            with self.subTest(words=words):
                line = next(line for line in lines if words in line.text)
                self.assertIn(tone, [style for _, _, style in line.marks])


class WithoutColour(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"NO_COLOR": "1"}))

    def test_each_line_with_a_name_has_the_sign_of_its_state_and_no_other(self):
        for columns, rows in (*CARDS, *LISTS):
            screen = screen_of(tuple(MADE), columns, rows)
            for name, (_, _, _, sign) in MADE.items():
                with self.subTest(size=(columns, rows), name=name):
                    parts = [text for text, _ in parts_of(screen, name)]
                    self.assertTrue(any(name in text and sign in text for text in parts) or any(re.match(rf".{re.escape(sign)} [A-Z]", text) for text in parts))
                    for text in parts:
                        if name in text:
                            self.assertEqual(set(re.findall(r"[●○▲]|(?<= )[?!](?= )", text)) - {sign}, set())

    def test_the_time_lanes_tell_a_question_from_a_wait(self):
        for columns, rows in TIME_LANES:
            screen = screen_of(tuple(MADE), columns, rows, board=True)
            for name, sign in (("granary", "?"), ("windmill", "!")):
                with self.subTest(size=(columns, rows), name=name):
                    self.assertTrue(any(re.search(rf"{re.escape(sign)}{{9}}", text) for text, _ in parts_of(screen, name)))
        self.assertRegex(next(line.text for line in screen_of(tuple(MADE), 170, 56, board=True).lines if "worked" in line.text), r"! asks you +\? may ask")


class Counted(unittest.TestCase):
    def test_a_session_with_an_error_is_counted_as_an_error_and_not_as_idle(self):
        for columns, rows in ((150, 46), (120, 40)):
            with self.subTest(size=(columns, rows)):
                first = screen_of(tuple(MADE), columns, rows).lines[0].text
                self.assertIn("○ 1 idle", first)
                self.assertIn("▲ 1 with an error", first)
        first = screen_of(("orchard", "quarry"), 72, 12).lines[0].text
        self.assertIn("▲ 1 with an error", first)
        self.assertNotIn("○ 2 idle", first)


class Hidden(unittest.TestCase):
    def test_the_last_line_of_the_table_names_the_state_of_sessions_that_do_not_fit(self):
        view = view_of(crowd(100, 1))
        lines = [line for line in drawn(view, 150, 46, feed_of(view)).lines if re.search(r"↓ \d+ more: ", line.text)]
        self.assertEqual(len(lines), 1)
        shown = {row for line in drawn(view, 150, 46, feed_of(view)).lines for _, _, row in line.places}
        found = re.search(r"more: ([●·] (?:\d+ )+)", lines[0].text)
        self.assertIsNotNone(found)
        self.assertFalse({int(number) for number in re.findall(r"\d+", found[1])} & shown)


if __name__ == "__main__":
    unittest.main()
