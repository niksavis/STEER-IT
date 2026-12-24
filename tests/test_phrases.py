import unittest
from unittest import mock

from steer_it import phrases


class Phrases(unittest.TestCase):
    def test_a_text_that_fits_stands_whole(self):
        for shorten in (phrases.whole, phrases.told, phrases.short):
            self.assertEqual(shorten("Water the ferns. Feed the cat.", 40), ["Water the ferns. Feed the cat."])

    def test_a_long_text_ends_after_its_last_sentence_or_clause_that_fits(self):
        text = "Water the ferns, feed the cat, sweep the yard, paint the fence"
        self.assertEqual(phrases.told(text, 34), ["Water the ferns, feed the cat…"])
        self.assertEqual(phrases.short(text, 34), ["Water the ferns, feed the cat"])
        self.assertEqual(phrases.whole("Water the ferns. Feed the cat.", 20), ["Water the ferns."])
        self.assertEqual(phrases.whole("Water the ferns every day", 10), [])

    def test_a_very_long_text_costs_no_more_folding_than_a_short_one(self):
        for shorten in (phrases.whole, phrases.told, phrases.short):
            for end in (", ", ". "):
                folded = []
                for count in (100, 1000):
                    with mock.patch.object(phrases, "folded", wraps=phrases.folded) as fold:
                        shorten("goal: " + f"ship it{end}" * count, 46, 2)
                    folded.append(fold.call_count)
                with self.subTest(shorten=shorten.__name__, end=end):
                    self.assertEqual(folded[0], folded[1])


if __name__ == "__main__":
    unittest.main()
