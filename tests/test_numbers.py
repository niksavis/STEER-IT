import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, kept, watch
from steer_it.session import Group, Session

KEYS = [("claude", f"tree-{place}", "", 1) for place in range(1, 31)]


def listed(*keys: cockpit.Key) -> dict[int, cockpit.Key]:
    return dict(enumerate(keys, 1))


def typed(digits: watch.Digits, text: str, now: float) -> cockpit.Key | None:
    found = None
    for place, digit in enumerate(text):
        digits.pressed(digit)
        found = digits.key(digit, now + place * 0.2)
    return found


class Typing(unittest.TestCase):
    def setUp(self):
        self.digits = watch.Digits()
        self.digits.paint(listed(*KEYS[:14]), 100.0)

    def test_a_digit_chooses_at_once_and_a_second_one_right_after_it_makes_a_larger_number(self):
        self.assertEqual(typed(self.digits, "1", 110.0), KEYS[0])
        self.assertEqual(typed(self.digits, "2", 111.4), KEYS[11])
        self.assertEqual(typed(self.digits, "2", 113.0), KEYS[1])

    def test_two_digits_choose_session_sixty_of_a_hundred(self):
        keys = [("claude", f"tree-{place}", "", 1) for place in range(1, 101)]
        self.digits.paint(listed(*keys), 100.0)
        self.assertEqual(typed(self.digits, "60", 110.0), keys[59])

    def test_a_number_that_no_session_has_chooses_nothing_and_is_named(self):
        self.assertIsNone(typed(self.digits, "19", 101.0))
        self.assertEqual((self.digits.typed, self.digits.wrong), ("", "19"))
        self.assertIsNone(typed(self.digits, "0", 110.0))
        self.assertEqual(typed(self.digits, "10", 120.0), KEYS[9])
        self.assertEqual(self.digits.wrong, "")

    def test_another_key_between_two_digits_ends_the_number(self):
        self.digits.pressed("1")
        self.digits.key("1", 101.0)
        self.digits.pressed("\x1b[B")
        self.assertEqual(typed(self.digits, "2", 101.1), KEYS[1])

    def test_a_digit_means_the_session_that_was_shown_when_the_numbers_have_just_moved(self):
        self.digits.paint(listed(KEYS[20], *KEYS[:14]), 200.0)
        self.assertEqual(typed(self.digits, "1", 200.1), KEYS[0])
        self.assertEqual(typed(self.digits, "1", 202.0), KEYS[20])

    def test_two_changes_in_a_moment_keep_the_numbers_that_a_person_could_read(self):
        self.digits.paint(listed(KEYS[20], *KEYS[:14]), 200.0)
        self.digits.paint(listed(KEYS[21], KEYS[20], *KEYS[:14]), 200.1)
        self.assertEqual(typed(self.digits, "1", 200.2), KEYS[0])

    def test_the_old_number_holds_for_less_than_four_tenths_of_a_second_after_any_other_key(self):
        for keys in ((), ("\x1b[B",), ("\x1b[A", "w"), ("u",), ("e",), ("d", "h")):
            for after, place in ((0.39, 0), (0.41, 20)):
                with self.subTest(keys=keys, after=after):
                    digits = watch.Digits()
                    digits.paint(listed(*KEYS[:14]), 100.0)
                    digits.paint(listed(KEYS[20], *KEYS[:14]), 200.0)
                    for key in keys:
                        digits.pressed(key)
                        digits.paint(listed(KEYS[20], *KEYS[:14]), 200.2)
                    self.assertEqual(typed(digits, "1", 200.0 + after), KEYS[place])

    def test_an_arrow_right_before_the_numbers_move_does_not_count_as_a_move_by_the_person(self):
        self.digits.pressed("\x1b[B")
        self.digits.paint(listed(KEYS[20], *KEYS[:14]), 200.0)
        self.assertEqual(typed(self.digits, "1", 200.1), KEYS[0])

    def test_a_session_that_is_new_on_the_screen_can_be_typed_at_once(self):
        self.digits.paint(listed(KEYS[20], *KEYS[:14]), 200.0)
        self.assertEqual(typed(self.digits, "15", 200.1), KEYS[13])

    def test_numbers_that_the_person_moved_count_at_once(self):
        self.digits.pressed("e")
        self.digits.paint(listed(*KEYS[5:14]), 300.0)
        self.assertEqual(typed(self.digits, "1", 300.01), KEYS[5])


class Saved(unittest.TestCase):
    def test_the_title_file_holds_no_text_of_a_codex_or_copilot_session(self):
        titles = {(tool, f"id-{tool}", name, 1): f"Prune the {tool} hedge" for tool in ("claude", "codex", "copilot") for name in ("", "fig")}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            kept.keep_titles(titles)
            text = (Path(folder) / "steer-it" / kept.TITLES).read_text()
            self.assertEqual(kept.titles(), {key: title for key, title in titles.items() if key[0] == "claude"})
        self.assertIn("Prune the claude hedge", text)
        for tool in ("codex", "copilot"):
            self.assertNotIn(tool, text)


class Listed(unittest.TestCase):
    def show(self, view: cockpit.View, *sessions: Session) -> cockpit.View:
        view.update(list(sessions), cockpit.identities(list(sessions)), lambda session: "orchard", lambda session: {}, lambda session: [])
        return view

    def one(self, name: str, tool: str = "claude") -> Session:
        return Session(Group.WORKING, tool, name, "", "", 100.0, id=name)

    def test_a_number_lasts_until_ten_minutes_after_its_session_went(self):
        with mock.patch("steer_it.cockpit.time.monotonic", return_value=1000.0) as clock:
            view = self.show(cockpit.View(), self.one("fig"), self.one("lime"), self.one("plum"))
            before = {row.name: row.number for row in view.rows}
            self.assertEqual(sorted(before.values()), [1, 2, 3])
            left = [self.one(name) for name in ("lime", "plum")]
            self.show(view, *left, self.one("pear"))
            now = {row.name: row.number for row in view.rows}
            self.assertEqual(now, {"lime": before["lime"], "plum": before["plum"], "pear": 4})
            self.assertEqual(list(view.numbers_now()), sorted(now.values()))
            clock.return_value += cockpit.NUMBER_KEPT + 1
            self.show(view, *left, self.one("pear"), self.one("kiwi"))
            self.assertEqual({row.name: row.number for row in view.rows}, now | {"kiwi": before["fig"]})

    def test_a_number_stays_with_its_session_over_a_restart_in_any_order(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            self.assertEqual(kept.numbers(), {})
            view = self.show(cockpit.View(), self.one("fig"), self.one("lime"), self.one("plum"))
            before = {row.name: row.number for row in view.rows}
            kept.keep_numbers(view.places)
            again = cockpit.View()
            again.remember(kept.numbers(), time.monotonic())
            self.show(again, self.one("plum"))
            self.show(again, self.one("kiwi"), self.one("plum"), self.one("fig"))
            self.assertEqual({row.name: row.number for row in again.rows}, {"plum": before["plum"], "fig": before["fig"], "kiwi": 4})
            self.show(again, replace(self.one("lime"), id="a-new-id"), self.one("kiwi"), self.one("plum"), self.one("fig"))
            self.assertEqual({row.name: row.number for row in again.rows}, before | {"kiwi": 4})
            for damaged in ("", "[]x", "[[1]]", '[[["claude", "fig", "", 1], "no", "fig", null]]', '{"a": 1}'):
                (Path(folder) / "steer-it" / kept.NUMBERS).write_text(damaged)
                self.assertEqual(kept.numbers(), {})

    def test_the_name_of_a_codex_or_copilot_session_is_not_saved_and_its_number_stays(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            view = self.show(cockpit.View(), self.one("fig"), *(replace(self.one("Fix the gate of the orchard", tool), id=f"id-{tool}") for tool in ("codex", "copilot")), replace(self.one("Water the pears", "codex"), id="", pid=0, place="tab-1"), replace(self.one("Water the pears twice", "codex"), id="", pid=0, place=""))
            kept.keep_numbers(view.places)
            text = (Path(folder) / "steer-it" / kept.NUMBERS).read_text()
            self.assertIn("fig", text)
            self.assertNotIn("orchard", text)
            self.assertNotIn("pears", text)
            again = cockpit.View()
            again.remember(kept.numbers(), time.monotonic())
            before = {row.key: row.number for row in view.rows}
            self.show(again, replace(self.one("Another name", "copilot"), id="id-copilot"))
            self.assertEqual([row.number for row in again.rows], [before[row.key] for row in again.rows])

    def test_each_tool_has_a_name_at_every_width_and_no_two_look_the_same(self):
        rows = [self.show(cockpit.View(), self.one("fig", tool)).rows[0] for tool in ("claude", "codex", "copilot", "another-tool", "")]
        self.assertEqual([cockpit.tool_of(row, 12) for row in rows], ["claude", "codex", "copilot", "another-tool", "?"])
        for room in range(3, 13):
            shown = [cockpit.tool_of(row, room) for row in rows]
            self.assertEqual((len(set(shown)), all(0 < len(text) <= room for text in shown)), (5, True), (room, shown))


if __name__ == "__main__":
    unittest.main()
