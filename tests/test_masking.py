import random
import re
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


if __name__ == "__main__":
    unittest.main()
