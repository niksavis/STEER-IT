import unittest
from dataclasses import asdict

from steer_it import bring

OURS, THE_PERSON = "<task-notification>\n<summary>STEER-IT brought a message</summary>", "please go on"


def after(kept: bring.Kept, wakes: int, now: float, sender: str = "O1") -> bring.Kept:
    for _ in range(wakes):
        kept = kept.woken(now, [sender]).prompt(OURS, True, now).rests(now)
    return kept


class Row(unittest.TestCase):
    def test_eight_wakes_in_a_row_and_then_a_pause(self) -> None:
        kept = bring.Kept()
        for _ in range(bring.MOST_IN_A_ROW):
            self.assertEqual(kept.row_ends(100.0), 100.0)
            kept = after(kept, 1, 100.0)
        self.assertEqual(kept.row_ends(100.0), 100.0 + bring.PAUSE)
        self.assertEqual(kept.row_ends(100.0 + bring.PAUSE - 0.01), 100.0 + bring.PAUSE)
        self.assertEqual(kept.row_ends(200.0), 200.0)

    def test_the_pause_starts_the_count_again(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0)
        self.assertEqual(kept.woken(100.0 + bring.PAUSE, ["O1"]).wakes, 1)

    def test_each_pause_starts_the_count_again_also_before_a_turn_of_another_program(self) -> None:
        notice = "<task-notification>\n<summary>Background command</summary>"
        for number in range(1, bring.MOST_IN_A_ROW + 1):
            with self.subTest(number):
                kept = after(bring.Kept(), number, 100.0)
                self.assertEqual(kept.woken(100.0 + bring.PAUSE, ["O1"]).wakes, 1)
                self.assertEqual(kept.prompt(notice, False, 100.0 + bring.PAUSE).wakes, 1)
                self.assertEqual(kept.prompt(THE_PERSON, False, 100.0 + bring.PAUSE).wakes, 0)
                self.assertEqual(kept.typed(100.0 + bring.PAUSE).wakes, 0)
                self.assertEqual(kept.prompt(notice, False, 100.0 + bring.PAUSE - 0.01).wakes, number + 1)

    def test_the_turn_of_a_message_does_not_take_its_own_wake_out_of_the_count(self) -> None:
        self.assertEqual(bring.Kept().rests(100.0).woken(101.0, ["O1"]).prompt(OURS, True, 100.0 + bring.PAUSE).wakes, 1)

    def test_a_working_session_never_starts_the_count_again(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0).prompt(THE_PERSON, False, 100.0)
        self.assertGreater(kept.row_ends(10_000.0), 10_000.0)

    def test_a_clock_that_went_back_proves_no_pause(self) -> None:
        self.assertGreater(after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0).row_ends(5.0), 5.0)

    def test_the_limits_stay_below_what_was_measured(self) -> None:
        self.assertLess(bring.MOST_IN_A_ROW, 9)
        self.assertGreater(bring.PAUSE, 2.04)

    def test_only_a_receipt_that_ran_starts_the_count_again(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW - 1, 100.0)
        self.assertFalse(kept.asks())
        kept = kept.woken(100.0, ["O1"])
        self.assertTrue(kept.asks())
        kept = kept.prompt(OURS, True, 100.0)
        self.assertEqual(kept.rests(100.0).wakes, bring.MOST_IN_A_ROW)
        self.assertEqual(kept.ran().rests(100.0).row_ends(100.0), 100.0)
        self.assertFalse(kept.ran().asks())

    def test_a_permission_dialog_for_the_receipt_ends_that_way_for_the_session(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0).was_asked()
        self.assertFalse(kept.asks())
        self.assertFalse(after(kept.ran(), bring.MOST_IN_A_ROW, 200.0).asks())

    def test_a_turn_that_another_program_started_counts_too(self) -> None:
        self.assertEqual(bring.Kept().prompt("<task-notification>\n<summary>Background command</summary>", False, 1.0).wakes, 1)
        self.assertEqual(bring.Kept().prompt(THE_PERSON, False, 1.0).wakes, 0)


class Brake(unittest.TestCase):
    def test_each_message_of_one_wake_counts(self) -> None:
        kept = bring.Kept().woken(100.0, ["O1"] * 12 + ["O2"])
        self.assertEqual((kept.wakes, kept.room("O1"), kept.room("O2")), (1, bring.MOST_FROM_ONE - 12, bring.MOST_FROM_ONE - 1))
        kept = kept.woken(101.0, iter(["O1"] * (bring.MOST_FROM_ONE - 12)))
        self.assertEqual(kept.stopped(), {"O1"})

    def test_twenty_wakes_from_one_sender_and_then_none(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE - 1, 100.0)
        self.assertEqual(kept.stopped(), set())
        self.assertEqual(after(kept, 1, 100.0 + 9 * 3600).stopped(), {"O1"})

    def test_another_sender_is_not_stopped(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        self.assertEqual(after(kept, 1, 100.0, "O2").stopped(), {"O1"})

    def test_a_receipt_a_pause_and_a_new_start_do_not_lift_it(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        self.assertEqual(kept.ran().rests(200.0).starts(250.0).stopped(), {"O1"})

    def test_only_a_prompt_of_the_person_lifts_it(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        for prompt in (OURS, "  <task-notification>", '<cross-session-message from="W2">', "Another Claude session sent a message while you were working:"):
            with self.subTest(prompt):
                self.assertEqual(kept.prompt(prompt, False, 100.0).stopped(), {"O1"})
        self.assertEqual(kept.prompt(THE_PERSON, False, 100.0).stopped(), set())

    def test_a_finished_task_takes_only_the_messages_before_it_from_the_count_of_that_sender(self) -> None:
        kept = after(after(after(bring.Kept(), 15, 100.0), 5, 200.0), bring.MOST_FROM_ONE, 100.0, "O2")
        for at, room in ((99.0, 0), (100.0, 15), (150.0, 15), (200.0, 20)):
            with self.subTest(at):
                done = kept.finished("O1", at)
                self.assertEqual((done.room("O1"), done.finished("O1", at).room("O1"), done.room("O2")), (room, room, 0))

    def test_only_a_stopped_sender_with_a_waiting_message_is_held_and_the_person_lets_it_go_on(self) -> None:
        kept = after(after(bring.Kept(), bring.MOST_FROM_ONE, 100.0), bring.MOST_FROM_ONE, 100.0, "O2")
        self.assertEqual(kept.holds(["O2", "O3"]).waits, ("O2",))
        self.assertEqual(kept.holds(["O2"]).holds([]).waits, ())
        for lifted in (kept.holds(["O2"]).goes_on(), kept.holds(["O2"]).prompt(THE_PERSON, False, 100.0)):
            self.assertEqual((lifted.waits, lifted.stopped()), ((), set()))

    def test_the_session_scheduled_only_the_texts_that_it_gave_and_the_newest_stay(self) -> None:
        kept = bring.Kept()
        for number in range(bring.SCHEDULED_KEPT + 1):
            kept = kept.schedules(f" look {number}\n")
        self.assertEqual([kept.scheduled_it(text) for text in ("look 0", "look 1", "look 50 ", "look 51")], [False, True, True, False])
        self.assertNotIn("look", str(asdict(kept)))
        self.assertEqual(kept.schedules("look 1").scheduled[-1], bring.Kept().schedules("look 1").scheduled[0])

    def test_a_state_file_of_the_version_before_still_counts(self) -> None:
        kept = after(bring.Kept(), 3, 100.0)
        old = {name: value for name, value in asdict(kept).items() if name not in ("waits", "scheduled")}
        self.assertEqual(bring.Kept.of(old), kept)
        full = kept.schedules("look").holds(["O1"])
        self.assertEqual(bring.Kept.of(asdict(full)), full)


class OfferedAgain(unittest.TestCase):
    def test_once_for_each_start_and_each_prompt_of_the_person(self) -> None:
        kept = bring.Kept().starts(100.0)
        self.assertTrue(kept.may_come_again("a"))
        kept = kept.gave({"a"}, {"a", "b"})
        self.assertFalse(kept.may_come_again("a"))
        self.assertTrue(kept.may_come_again("b"))
        self.assertFalse(kept.prompt(OURS, True, 101.0).rests(101.0).may_come_again("a"))
        kept = kept.prompt(THE_PERSON, False, 101.0)
        self.assertFalse(kept.may_come_again("a"))
        self.assertTrue(kept.rests(101.0).may_come_again("a"))

    def test_only_keys_that_are_still_unread_are_kept(self) -> None:
        self.assertEqual(bring.Kept().gave({"a", "b"}, {"a", "b"}).gave({"c"}, {"b", "c"}).brought, ("b", "c"))


class Damaged(unittest.TestCase):
    def test_a_state_with_a_wrong_value_starts_at_the_pause_and_offers_nothing_again(self) -> None:
        good = asdict(bring.Kept().starts(1.0))
        self.assertEqual(bring.Kept.of(good), bring.Kept().starts(1.0))
        for name, value in (("sent", {"O1": [10**400]}), ("rests_since", "x"), ("brought", None), ("wakes", True)):
            with self.subTest(name):
                self.assertEqual(bring.Kept.of(good | {name: value}), bring.Kept(wakes=bring.MOST_IN_A_ROW, asked=True))


if __name__ == "__main__":
    unittest.main()
