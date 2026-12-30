import threading
import unittest
from unittest import mock

from steer_it import cockpit_rules
from steer_it.cockpit_rules import Asked, HandOver, Limits, Place, Refusal, Rules, Shown

PLUM = Shown("Orchestrator", "plum", "12:40")


class Quiet(unittest.TestCase):
    def test_an_action_waits_until_the_person_pressed_no_key_for_ten_seconds(self):
        rules = Rules(0.0)
        rules.key("j", 100.0)
        self.assertEqual(rules.busy(Place(), 100.0), Refusal("key", 10))
        self.assertEqual(rules.busy(Place(), 109.5), Refusal("key", 1))
        self.assertIsNone(rules.busy(Place(), 110.0))

    def test_a_cockpit_that_just_opened_counts_as_a_key(self):
        self.assertEqual(Rules(50.0).busy(Place(), 51.0), Refusal("key", 9))

    def test_each_place_where_the_person_can_be_has_its_own_reason(self):
        for place, code in ((Place(box=True), "box"), (Place(docked=True), "docked"), (Place(small=True), "small"), (Place(keyboard_here=False), "docked"), (Place(keyboard_here=None), "keyboard")):
            with self.subTest(code=code):
                self.assertEqual(Rules(0.0).busy(place, 100.0), Refusal(code))

    def test_a_load_behind_a_tab_waits_until_the_person_pressed_no_key_for_five_minutes(self):
        rules = Rules(0.0)
        rules.touched(1000.0)
        rests = lambda seconds, **more: rules.busy(Place(**({"keyboard_here": False, "tab_rests": seconds} | more)), 1000.0, True)
        self.assertEqual((rests(0.4), rests(-50.0), rests(299.5)), (Refusal("tab", 300), Refusal("tab", 300), Refusal("tab", 1)))
        self.assertIsNone(rests(300.0))
        for more, code in (({"box": True}, "box"), ({"small": True}, "small"), ({"docked": True}, "docked"), ({"keyboard_here": None}, "keyboard"), ({"tab_rests": None}, "docked")):
            with self.subTest(code=code, more=more):
                self.assertEqual(rests(900.0, **more), Refusal(code))
        self.assertEqual(rules.busy(Place(keyboard_here=False, tab_rests=900.0), 1000.0), Refusal("docked"))


class HeldBack(unittest.TestCase):
    def changed(self):
        rules = Rules(0.0)
        rules.changed(PLUM)
        return rules

    def test_a_key_before_the_drawing_and_two_seconds_after_it_starts_nothing(self):
        rules = self.changed()
        self.assertFalse(rules.key("x", 100.0))
        rules.drawn(101.0)
        self.assertFalse(rules.key("x", 102.9))
        self.assertTrue(rules.held_back)
        self.assertEqual(rules.shown, PLUM)
        self.assertTrue(rules.key("x", 103.0))
        self.assertEqual((rules.shown, rules.held_back), (None, False))

    def test_a_second_drawing_does_not_make_the_two_seconds_longer(self):
        rules = self.changed()
        rules.drawn(101.0)
        rules.drawn(102.5)
        self.assertTrue(rules.key("x", 103.0))

    def test_esc_and_q_work_at_once(self):
        for key in ("\x1b", "q"):
            with self.subTest(key=key):
                rules = self.changed()
                self.assertTrue(rules.key(key, 100.0))
                self.assertEqual((rules.shown, rules.held_back), (PLUM, False))

    def test_a_key_that_was_held_back_counts_as_a_key_of_the_person(self):
        rules = self.changed()
        rules.drawn(100.0)
        rules.key("x", 101.0)
        self.assertEqual(rules.busy(Place(), 105.0), Refusal("key", 6))


class Limit(unittest.TestCase):
    def test_the_sixth_action_in_ten_seconds_is_refused_for_this_process_only(self):
        limits = Limits()
        self.assertEqual([limits.refuses("plum", 100.0 + each) for each in range(5)], [None] * 5)
        self.assertEqual(limits.refuses("plum", 105.0), Refusal("limit", 5))
        self.assertIsNone(limits.refuses("pear", 105.0))
        self.assertEqual(limits.refuses("plum", 109.5), Refusal("limit", 1))
        self.assertIsNone(limits.refuses("plum", 110.0))
        self.assertEqual(limits.refuses("plum", 110.5), Refusal("limit", 1))

    def test_a_caller_that_waits_as_long_as_the_refusal_says_is_let_in(self):
        limits = Limits()
        for each in range(5):
            self.assertIsNone(limits.refuses("lead", each * 1.5))
        self.assertEqual(limits.refuses("lead", 7.5), Refusal("limit", 3))
        self.assertIsNone(limits.refuses("lead", 10.5))


class Handing(unittest.TestCase):
    def asked(self, name="plum"):
        return Asked({"op": "choose", "name": name}, name, lambda: True)

    def test_an_action_that_nobody_takes_ends_and_can_never_start_later(self):
        over = HandOver(lambda: None)
        with mock.patch.object(cockpit_rules, "START_WITHIN", 0.01):
            self.assertEqual(over.ask(self.asked()), Refusal("late"))
        self.assertIsNone(over.take())

    def test_an_action_that_was_taken_is_never_called_late(self):
        taken = []
        over = HandOver(lambda: taken.append(over.take()))
        with mock.patch.object(cockpit_rules, "START_WITHIN", 0), mock.patch.object(cockpit_rules, "ANSWER_WITHIN", 0.01):
            self.assertEqual(over.ask(self.asked()), Refusal("unsure"))
        self.assertEqual([each.who for each in taken], ["plum"])

    def test_the_answer_reaches_the_one_who_asked(self):
        over = HandOver(lambda: (over.take(), over.done({"chosen": "plum"})))
        self.assertEqual(over.ask(self.asked()), {"chosen": "plum"})

    def test_each_caller_gets_its_own_answer_when_the_next_one_asks_before_the_first_has_read_it(self):
        for next_is_answered in (True, False):
            with self.subTest(next_is_answered=next_is_answered):
                second = []

                def wake():
                    asked = over.take()
                    if asked.who == "plum":
                        over.done({"chosen": "plum"})
                        second.append(over.ask(self.asked("pear")))
                    elif next_is_answered:
                        over.done({"chosen": "pear"})

                over = HandOver(wake)
                with mock.patch.object(cockpit_rules, "ANSWER_WITHIN", 0.01):
                    self.assertEqual(over.ask(self.asked()), {"chosen": "plum"})
                self.assertEqual(second, [{"chosen": "pear"} if next_is_answered else Refusal("unsure")])

    def test_a_second_action_is_refused_while_the_first_one_runs(self):
        asked, answers = threading.Event(), []
        over = HandOver(asked.set)
        first = threading.Thread(target=lambda: answers.append(over.ask(self.asked())))
        first.start()
        self.assertTrue(asked.wait(20))
        self.assertIsNotNone(over.take())
        self.assertEqual(over.ask(self.asked("pear")), Refusal("another"))
        over.done({"chosen": "plum"})
        first.join(20)
        self.assertEqual(answers, [{"chosen": "plum"}])


if __name__ == "__main__":
    unittest.main()
