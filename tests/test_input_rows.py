import unittest

from steer_it import input_rows

MEASURED = {12: 3, 13: 3, 17: 3, 18: 4, 19: 4, 20: 5, 21: 5, 22: 6, 23: 6, 24: 7, 26: 8, 28: 9, 30: 10, 35: 12, 40: 15, 50: 20}


class Rows(unittest.TestCase):
    def test_the_limit_is_the_number_of_rows_that_were_measured(self):
        self.assertEqual({high: input_rows.shown(high) for high in MEASURED}, MEASURED)

    def test_a_tab_without_a_measured_height_takes_one_row(self):
        self.assertEqual({input_rows.shown(high) for high in range(-1, 12)}, {1})

    def test_a_text_fits_up_to_its_last_row(self):
        for high, rows in MEASURED.items():
            for word, cells in (("x", 1), ("\u68a8", 2)):
                most = rows * 75 // cells
                with self.subTest(high=high, word=word):
                    self.assertTrue(input_rows.fits(word * (most - rows), 80, high))
                    self.assertFalse(input_rows.fits(word * (most + rows), 80, high))

    def test_a_word_that_does_not_fit_in_the_row_begins_a_new_one(self):
        for text, fits in ((" ".join(["p" * 40] * 3), True), (" ".join(["p" * 40] * 4), False), ("p" + " " * 140, True), ("p" + " " * 300, False)):
            with self.subTest(text[:3]):
                self.assertEqual(input_rows.fits(text, 80, 13), fits)

    def test_a_tab_without_room_for_a_sign_takes_nothing(self):
        self.assertFalse(input_rows.fits("x", 5, 40))
