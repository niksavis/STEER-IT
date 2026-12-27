import unittest

from steer_it import bring


class Row(unittest.TestCase):
    def test_eight_wakes_in_a_row_and_then_a_pause(self) -> None:
        row = bring.Row()
        for _ in range(bring.MOST_IN_A_ROW):
            self.assertTrue(row.may_wake(100.0))
            row = row.woken().turn().rests(100.0)
        self.assertFalse(row.may_wake(100.0))
        self.assertFalse(row.may_wake(100.0 + bring.PAUSE - 0.01))
        self.assertTrue(row.may_wake(100.0 + bring.PAUSE))

    def test_the_pause_starts_the_count_again(self) -> None:
        row = bring.Row(wakes=bring.MOST_IN_A_ROW).rests(100.0)
        later = 100.0 + bring.PAUSE
        self.assertEqual(row.counted(later).woken().wakes, 1)
        self.assertEqual(row.counted(later - 0.01).wakes, bring.MOST_IN_A_ROW)

    def test_a_working_session_never_starts_the_count_again(self) -> None:
        row = bring.Row(wakes=bring.MOST_IN_A_ROW).rests(100.0).turn()
        self.assertFalse(row.may_wake(10_000.0))

    def test_a_clock_that_went_back_proves_no_pause(self) -> None:
        self.assertFalse(bring.Row(wakes=bring.MOST_IN_A_ROW).rests(100.0).may_wake(5.0))

    def test_the_limits_stay_below_what_was_measured(self) -> None:
        self.assertLess(bring.MOST_IN_A_ROW, 9)
        self.assertGreater(bring.PAUSE, 2.42)


if __name__ == "__main__":
    unittest.main()
