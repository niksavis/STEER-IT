import unittest

from steer_it import bring

OURS, THE_PERSON = "<task-notification>\n<summary>STEER-IT brought a message</summary>", "please go on"


def after(kept: bring.Kept, wakes: int, now: float, sender: str = "O1") -> bring.Kept:
    for _ in range(wakes):
        kept = kept.woken(now, [sender]).prompt(OURS, True).rests(now)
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

    def test_a_working_session_never_starts_the_count_again(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0).prompt(THE_PERSON, False)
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
        kept = kept.prompt(OURS, True)
        self.assertEqual(kept.rests(100.0).wakes, bring.MOST_IN_A_ROW)
        self.assertEqual(kept.ran().rests(100.0).row_ends(100.0), 100.0)
        self.assertFalse(kept.ran().asks())

    def test_a_permission_dialog_for_the_receipt_ends_that_way_for_the_session(self) -> None:
        kept = after(bring.Kept(), bring.MOST_IN_A_ROW, 100.0).was_asked()
        self.assertFalse(kept.asks())
        self.assertFalse(after(kept.ran(), bring.MOST_IN_A_ROW, 200.0).asks())

    def test_a_turn_that_another_program_started_counts_too(self) -> None:
        self.assertEqual(bring.Kept().prompt("<task-notification>\n<summary>Background command</summary>", False).wakes, 1)
        self.assertEqual(bring.Kept().prompt(THE_PERSON, False).wakes, 0)


class Brake(unittest.TestCase):
    def test_twenty_wakes_from_one_sender_and_then_none(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE - 1, 100.0)
        self.assertEqual(kept.stopped(100.0), set())
        kept = after(kept, 1, 100.0)
        self.assertEqual(kept.stopped(100.0), {"O1"})
        self.assertEqual(kept.stopped(100.0 + bring.WITHIN - 1), {"O1"})
        self.assertEqual(kept.stopped(100.0 + bring.WITHIN), set())

    def test_another_sender_is_not_stopped(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        self.assertEqual(after(kept, 1, 100.0, "O2").stopped(100.0), {"O1"})

    def test_a_receipt_a_pause_and_a_new_start_do_not_lift_it(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        self.assertEqual(kept.ran().rests(200.0).starts(250.0).stopped(300.0), {"O1"})

    def test_only_a_prompt_of_the_person_lifts_it(self) -> None:
        kept = after(bring.Kept(), bring.MOST_FROM_ONE, 100.0)
        for prompt in (OURS, "  <task-notification>", '<cross-session-message from="W2">', "Another Claude session sent a message while you were working:"):
            with self.subTest(prompt):
                self.assertEqual(kept.prompt(prompt, False).stopped(100.0), {"O1"})
        self.assertEqual(kept.prompt(THE_PERSON, False).stopped(100.0), set())


class OfferedAgain(unittest.TestCase):
    def test_once_for_each_start_and_each_prompt_of_the_person(self) -> None:
        kept = bring.Kept().starts(100.0)
        self.assertTrue(kept.may_offer_again())
        self.assertFalse(kept.offered().may_offer_again())
        self.assertFalse(kept.offered().prompt(OURS, True).rests(101.0).may_offer_again())
        kept = kept.offered().prompt(THE_PERSON, False)
        self.assertFalse(kept.may_offer_again())
        self.assertTrue(kept.rests(101.0).may_offer_again())


if __name__ == "__main__":
    unittest.main()
