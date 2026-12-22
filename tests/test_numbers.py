import unittest

from steer_it import cockpit, watch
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
        self.assertEqual(typed(self.digits, "1", 101.0), KEYS[0])
        self.assertEqual(typed(self.digits, "2", 101.5), KEYS[11])
        self.assertEqual(typed(self.digits, "2", 101.5 + watch.NEXT_DIGIT), KEYS[1])

    def test_a_number_that_no_session_has_starts_again_with_the_last_digit(self):
        self.assertEqual(typed(self.digits, "19", 101.0), KEYS[8])
        self.assertIsNone(typed(self.digits, "0", 110.0))
        self.assertEqual(typed(self.digits, "10", 120.0), KEYS[9])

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

    def test_numbers_that_the_person_moved_count_at_once(self):
        self.digits.pressed("e")
        self.digits.paint(listed(*KEYS[5:14]), 300.0)
        self.assertEqual(typed(self.digits, "1", 300.01), KEYS[5])


class Listed(unittest.TestCase):
    def show(self, view: cockpit.View, *sessions: Session) -> cockpit.View:
        view.update(list(sessions), cockpit.identities(list(sessions)), lambda session: "orchard", lambda session: {}, lambda session: [])
        return view

    def one(self, name: str, tool: str = "claude") -> Session:
        return Session(Group.WORKING, tool, name, "", "", 100.0, id=name)

    def test_the_numbers_follow_the_list_without_a_gap_after_a_session_went(self):
        view = self.show(cockpit.View(), self.one("fig"), self.one("lime"), self.one("plum"))
        self.assertEqual([cockpit.number_of(row) for row in view.rows], [1, 2, 3])
        self.show(view, self.one("lime"), self.one("plum"), self.one("pear"))
        self.assertEqual([(cockpit.number_of(row), row.name) for row in view.rows], [(1, "lime"), (2, "plum"), (3, "pear")])
        self.assertEqual(list(view.numbers_now()), [1, 2, 3])

    def test_each_tool_has_a_name_at_every_width_and_no_two_look_the_same(self):
        rows = [self.show(cockpit.View(), self.one("fig", tool)).rows[0] for tool in ("claude", "codex", "copilot", "another-tool", "")]
        self.assertEqual([cockpit.tool_of(row, 12) for row in rows], ["claude", "codex", "copilot", "another-tool", "?"])
        for room in range(3, 13):
            shown = [cockpit.tool_of(row, room) for row in rows]
            self.assertEqual((len(set(shown)), all(0 < len(text) <= room for text in shown)), (5, True), (room, shown))


if __name__ == "__main__":
    unittest.main()
