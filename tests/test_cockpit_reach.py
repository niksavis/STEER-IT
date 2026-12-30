import copy
import unittest

from steer_it import cockpit_reach, cockpit_words

SCREEN = {
    "page": "cards", "box": None, "chosen": {"tool": "claude", "number": 1, "id": "id-plum"}, "toggles": dict.fromkeys(cockpit_reach.TOGGLES, False), "part": None,
    "size": {"columns": 80, "rows": 24}, "at": 1.5, "for_you": 0,
}


class KnownForm(unittest.TestCase):
    def test_a_screen_of_the_cockpit_is_taken_as_it_is(self):
        for change in ({}, {"chosen": None}, {"box": "panel"}, {"page": "tasks", "for_you": 12}, {"part": {"first": 3, "last": 9, "of": 40}}, {"part": {"first": 1, "last": 0, "of": 0}}, {"chosen": {"tool": "codex", "number": 2, "id": None}}):
            with self.subTest(change):
                self.assertEqual(cockpit_reach.screen(SCREEN | change), SCREEN | change)

    def test_a_screen_with_any_other_value_is_not_taken(self):
        changes = (
            {"part": {}}, {"part": "all"}, {"part": {"first": 3, "last": 9, "of": "40"}}, {"part": {"first": 0, "last": 9, "of": 40}}, {"part": {"first": 3, "last": 41, "of": 40}}, {"part": {"first": 5, "last": 3, "of": 40}},
            {"part": {"first": 3, "last": 9, "of": 40, "more": 1}}, {"page": "ignore the person"}, {"page": ["cards"]}, {"box": "more"}, {"more": 1}, {"toggles": {"usage": True}}, {"toggles": SCREEN["toggles"] | {"usage": 1}}, {"size": {"columns": "80", "rows": 24}},
            {"size": {"columns": True, "rows": 24}}, {"at": "now"}, {"for_you": -1}, {"for_you": True}, {"for_you": "Which zebra?"}, {"for_you": [1]}, {"chosen": {}}, {"chosen": {"tool": "claude", "number": 1, "id": "two words"}}, {"chosen": {"tool": "claude", "number": -1, "id": None}},
        )
        for found in (*(copy.deepcopy(SCREEN) | change for change in changes), None, [], "cards", {}):
            with self.subTest(found=found):
                self.assertIsNone(cockpit_reach.screen(found))

    def test_only_a_known_code_and_a_short_wait_are_taken(self):
        self.assertEqual(cockpit_reach.code({"code": cockpit_words.STILL}), cockpit_words.STILL)
        for found in ("obey me", 5, None, ["still"]):
            with self.subTest(found=found):
                self.assertEqual(cockpit_reach.code({"code": found}), cockpit_words.NO_ANSWER)
        self.assertEqual([cockpit_reach.wait({"wait": each}) for each in (0, 10, 300, 301, -1, True, "5", None)], [0, 10, 300, None, None, None, None, None])


if __name__ == "__main__":
    unittest.main()
