import unittest
from unittest import mock

from steer_it import phrases


class Phrases(unittest.TestCase):
    def test_a_text_that_fits_stands_whole(self):
        for shorten in (phrases.whole, phrases.told, phrases.short):
            self.assertEqual(shorten("Water the ferns. Feed the cat.", 40), ["Water the ferns. Feed the cat."])

    def test_a_question_keeps_to_its_lines_with_each_ending(self):
        for asks in ('May I send the letter to "every reader of the paper?"', "May I send the letter now (or do you want to read it first?)", "May I send the letter to every reader of the paper\uff1f", "May I send the letter to every reader of the paper, yes or no"):
            for most in (1, 2):
                with self.subTest(asks=asks, most=most):
                    lines = phrases.question(asks, 14, most)
                    self.assertLessEqual(len(lines), most)
                    self.assertTrue(lines[-1].endswith("…"))
        self.assertEqual(phrases.question('It is ready. Send "it?"', 12), ['Send "it?"'])

    def test_several_questions_keep_their_numbers_and_say_that_more_follows(self):
        asks = "1. Shall the old table stay? 2) The pier is new. Which one comes first? 3. Is Monday right?"
        self.assertEqual(" ".join(phrases.question(asks, 42, 2)), "1. Shall the old table stay? 2) Which one comes first? 3. Is Monday right?")
        self.assertEqual(phrases.question(asks, 40), ["1. Shall the old table stay? 2) Which…"])
        self.assertEqual(phrases.question("1. Shall the table of the first pier stay?", 20), ["1. Shall the table…"])
        self.assertEqual(phrases.question("It runs on version 3. It is ready now. Shall I send it?", 24), ["Shall I send it?"])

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
