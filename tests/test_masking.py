import unittest

from steer_it.masking import masked, masked_lines


class SecretWordsInARow(unittest.TestCase):
    def test_the_value_after_two_or_more_secret_words_is_hidden(self):
        for text, shown in (
            ("token password plum7 fig", "token *** fig"),
            ("bearer token plum7 fig", "bearer *** fig"),
            ("bearer token password plum7 fig", "bearer *** fig"),
            ("token bearer plum7 fig", "token *** fig"),
            ("token: password: plum7 fig", "token: *** fig"),
            ("export AUTH=token plum7 fig", "export AUTH=*** fig"),
            ("PASSWORD token='plum 7' fig", "PASSWORD *** fig"),
        ):
            with self.subTest(text=text):
                self.assertEqual(masked(text), shown)
                self.assertEqual(masked_lines(text), shown)

    def test_a_value_that_begins_like_a_secret_word_is_hidden(self):
        for text in ("password=token7 fig", "password token7 fig", "password=secret-7 fig", "bearer token7 fig"):
            with self.subTest(text=text):
                for shown in (masked(text), masked_lines(text)):
                    self.assertNotIn("7", shown)

    def test_words_and_value_on_different_lines(self):
        for text in ("token password\nplum7\nfig", "token\npassword\nplum7\nfig", "bearer \\\ntoken \\\nplum7\nfig"):
            with self.subTest(text=text):
                shown = masked_lines(text)
                self.assertNotIn("plum7", shown)
                self.assertEqual(shown.count("\n"), text.count("\n"))
                self.assertTrue(shown.endswith("fig"))


if __name__ == "__main__":
    unittest.main()
