import random
import re
import time
import unittest
from unittest import mock

from steer_it import masking
from steer_it.masking import masked, masked_lines

NEVER = re.compile(r"(?!)()")


class SecretWordsInARow(unittest.TestCase):
    def test_the_value_after_two_or_more_secret_words_is_hidden(self):
        for text, shown in (
            ("token password plum7 fig", "token *** *** fig"),
            ("bearer token plum7 fig", "bearer *** *** fig"),
            ("bearer token password plum7 fig", "bearer *** password *** fig"),
            ("token bearer plum7 fig", "token *** *** fig"),
            ("token: password: plum7 fig", "token: *** *** fig"),
            ("token db_password: plum7 fig", "token *** *** fig"),
            ("export AUTH=token plum7 fig", "export AUTH=*** *** fig"),
            ("PASSWORD token='plum 7' fig", "PASSWORD *** fig"),
        ):
            with self.subTest(text=text):
                self.assertEqual(masked(text), shown)
                self.assertEqual(masked_lines(text), shown)

    def test_words_and_value_on_different_lines(self):
        for text in ("token password\nplum7\nfig", "token\npassword\nplum7\nfig", "bearer \\\ntoken \\\nplum7\nfig"):
            with self.subTest(text=text):
                shown = masked_lines(text)
                self.assertNotIn("plum7", shown)
                self.assertEqual(shown.count("\n"), text.count("\n"))
                self.assertTrue(shown.endswith("fig"))

    def test_a_second_secret_after_a_value_that_looks_like_a_name_stays_hidden(self):
        for text in (
            "mytool --token token7 --password {value}",
            "mytool --password secret7 --api-key {value} fig",
            "curl --oauth2-bearer token7 --proxy-password {value}",
            "password: password1\ndb_password: {value}",
            "password: password\ndb_password: {value}",
            "password = secret7\nclient_secret = {value}",
            "password token --password {value}",
            'DB_PASSWORD secret7\nDB_TOKEN "pear {value}"',
            'password token key="pear {value}"',
            'basic "fig1":"{value}"',
            'bearer ""{value}',
            "token password mysql -p {value}",
        ):
            with self.subTest(text=text):
                for mask in (masked, masked_lines):
                    self.assertNotIn("plum8", mask(text.replace("{value}", "plum8")))

    def test_nothing_that_the_other_rules_hide_shows_again(self):
        chosen = random.Random(11)
        parts = ("token", "password", "--password", "secret=", "token:", "bearer", "basic", "key=", "db_password:", "api_key", "-u", "mysql", "-p", "https://", '"', "'", "\\\n", "\n", " ", " ", " ", " ", "=", ":")
        for _ in range(4000):
            values = [f"v{number}{end}" for number, end in enumerate(chosen.choices(("alue", "alue7", "-token", ":x@"), k=6))]
            text = "".join(piece for value in values for piece in (*chosen.choices(parts, k=3), value))
            for mask in (masked, masked_lines):
                with mock.patch.object(masking, "IN_A_ROW", NEVER):
                    before = mask(text)
                after = mask(text)
                for value in values:
                    self.assertTrue(value in before or value not in after, (text, before, after))
                self.assertEqual(before.count("\n"), after.count("\n"))


class NamedInASentence(unittest.TestCase):
    def test_the_value_that_a_sentence_names_is_hidden_and_the_rest_stays(self):
        for text in (
            "The password is: {value} fig",
            "The password is {value} fig",
            "The password is '{value}' fig",
            "The password is:\n{value} fig",
            "The password is:\n\n{value} fig",
            "The password is:\r\n{value} fig",
            "The password is\n{value} fig",
            "The password\nis {value} fig",
            "The password is :\n{value} fig",
            "**The password is:**\n{value} fig",
            "**Password:** {value} fig",
            "The `password` is:\n- `{value}` fig",
            "The password is:\n```\n{value}\n```\nfig",
            "The password is:\n```text\n{value}\n```\nfig",
            "The password is:\n1. {value} fig",
            "The password is now {value} fig",
            "The password is set to {value} fig",
            "The password is as follows: {value} fig",
            "The password is as follows:\n{value} fig",
            "The password for the shed is:\n{value} fig",
            "Here is the password for the shed:\n{value} fig",
            "The password is in the next line:\n{value} fig",
            "The secret password is:\n{value} fig",
            "THE API KEY WAS {value} fig",
            "The passphrases are {value} fig",
        ):
            for value in ("plum7shed", "plum", "4711"):
                written = text.replace("{value}", value)
                for mask in (masked, masked_lines):
                    with self.subTest(text=written, mask=mask.__name__):
                        self.assertIn(value, written)
                        self.assertNotIn(value, mask(written))
                        self.assertTrue(mask(written).endswith("fig"))
                        self.assertEqual(masked_lines(written).count("\n"), written.count("\n"))

    def test_a_value_that_looks_like_the_number_of_a_list_is_hidden(self):
        for text in ("The password is 4711. Then go on", "The password is:\n4711.\nThen go on"):
            for mask in (masked, masked_lines):
                with self.subTest(text=text, mask=mask.__name__):
                    self.assertNotIn("4711", mask(text))

    def test_a_sentence_without_a_value_stays_as_readable_as_before(self):
        for text, shown in (
            ("The token is missing.", "The token *** missing."),
            ("The token is not set, so I stopped", "The token *** not set, so I stopped"),
            ("The password is still in the vault", "The password *** still in the vault"),
            ("The secret is that the shed is dry", "The secret *** that the shed is dry"),
            ("Is the shed dry? The hedge is:\ngreen", "Is the shed dry? The hedge is:\ngreen"),
        ):
            with self.subTest(text=text):
                self.assertEqual(masked_lines(text), shown)

    def test_the_rule_for_sentences_shows_nothing_that_was_hidden(self):
        chosen = random.Random(17)
        parts = ("token", "The password", "secret", "is", "is:", "are", "was", "now", "not", "missing", "set to", "here", ":", ":**", "**", "```", "- ", "1.", "bearer", "--password", "key=", '"', "'", "\n", "\n\n", " ", " ", " ", " ")
        more = 0
        for _ in range(4000):
            values = [f"v{number}{end}" for number, end in enumerate(chosen.choices(("alue", "alue7", "-token", ":x@"), k=6))]
            text = "".join(piece for value in values for piece in (*chosen.choices(parts, k=4), value))
            for mask in (masked, masked_lines):
                with mock.patch.object(masking, "NAMED", ()):
                    before = mask(text)
                after = mask(text)
                for value in values:
                    self.assertTrue(value in before or value not in after, (text, before, after))
                    more += value in before and value not in after
                self.assertEqual(before.count("\n"), after.count("\n"))
        self.assertGreater(more, 0)

    def test_a_long_text_is_masked_in_a_moment(self):
        for text in ("The password is " * 4000, "password" + " " * 60000, "is password " * 5000, "password is now " + "now " * 15000, "password:\n" + "- " * 30000):
            with self.subTest(text=text[:20]):
                began = time.monotonic()
                masked_lines(text)
                self.assertLess(time.monotonic() - began, 2)


if __name__ == "__main__":
    unittest.main()
