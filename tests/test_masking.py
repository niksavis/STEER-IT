import random
import re
import time
import unittest
from itertools import product
from unittest import mock

from steer_it import hook, masking, tab_screen, transcript
from steer_it.masking import masked, masked_lines

NEVER = re.compile(r"(?!)()")
FROM_EACH_NAME = (
    r"(?i)((?:password|passwd|passphrase|secret|token|api[_-]?key|credential|authorization)[\w-]*[\"']?(?:\s*[=:]\s*|\s+))(?:\"[^\"]*\"|'[^']*'|\S+)",
    r"\1***",
)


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


class NamesWithoutSpaces(unittest.TestCase):
    def test_a_long_text_that_repeats_a_name_is_masked_within_half_a_second(self):
        for name in ("token", "api-key-"):
            text = (name * 100_000)[:100_000]
            for mask in (masked, masked_lines):
                with self.subTest(name=name, mask=mask.__name__):
                    began = time.monotonic()
                    shown = mask(text)
                    self.assertLess(time.monotonic() - began, 0.5)
                    self.assertTrue(shown.startswith(name * 900) and shown.endswith("***"))

    def test_a_screen_of_60_full_rows_that_repeat_a_name_is_ready_within_a_second(self):
        for name in ("token", "api-key-"):
            with self.subTest(name=name):
                screen = "\n".join((name * 60 * 200)[row * 200 : (row + 1) * 200] for row in range(60))
                began = time.monotonic()
                self.assertEqual(len(tab_screen.safe(screen)), 60)
                self.assertLess(time.monotonic() - began, 1)

    def test_the_value_after_repeated_names_is_hidden(self):
        for text in ("tokentokentoken={value} fig", "my-token_secret-token: {value} fig", "x--api-key-password '{value}' fig", 'token="a"secrettoken="{value}" fig'):
            with self.subTest(text=text):
                shown = masked(text.replace("{value}", "plum7shed"))
                self.assertNotIn("plum7shed", shown)
                self.assertIn("fig", shown)

    def test_one_look_at_each_word_hides_the_same_as_a_look_from_each_name(self):
        chosen = random.Random(23)
        names = ("password", "passwd", "passphrase", "secret", "token", "api_key", "api-key", "apikey", "credential", "authorization", "Token", chr(0x17F) + "ecret", "to" + chr(0x212A) + "en")
        parts = (*names, *names, "bearer", "key=", "-u", '"', "'", "\\\n", "\n", " ", " ", " ", "  ", "=", ":", " = ", "-", "_", ".", ",", "/", "é", "x", "plum7shed", "a:b")
        earlier = tuple(FROM_EACH_NAME if "credential" in pattern else (pattern, shown) for pattern, shown in masking.SECRETS)
        self.assertEqual(sum(pattern == FROM_EACH_NAME for pattern in earlier), 1)
        hidden = 0
        for _ in range(4000):
            text = "".join(chosen.choices(parts, k=chosen.randint(2, 20)))
            for read in (masked, masked_lines, lambda text: list(masking.spans(text))):
                with mock.patch.object(masking, "SECRETS", earlier):
                    before = read(text)
                self.assertEqual(read(text), before, text)
                hidden += "***" in before
        self.assertGreater(hidden, 1000)


class NamedInASentence(unittest.TestCase):
    def test_the_value_that_a_sentence_names_is_hidden_and_the_rest_stays(self):
        for text in (
            "The password is {value} and fig",
            "The password is '{value}' fig",
            "The password is\n{value}\nfig",
            "The password is 👇\n{value}\nfig",
            "The password is\n~~~\n{value}\n~~~\nfig",
            "The password is\n```text title\n{value}\n```\nfig",
            "The password\nis {value}, fig",
            "The `password` is `{value}` fig",
            "The password is **{value}** fig",
            "The password **is** {value}, fig",
            "The password is now {value}! fig",
            "The password is set to {value} for fig",
            "The password is the {value} but fig",
            "The password for the shed is {value}, fig",
            "The password for the shed: {value}, fig",
            "Here is the password for the shed: {value}, fig",
            "The password is here: {value}, fig",
            "The password is probably {value}, fig",
            "The password for the shed is:{value}! fig",
            "The password in the test is {value}, fig",
            "The password is hardcoded as `{value}` in fig",
            "The password is hardcoded as {value} in fig",
            "The password is {value} as before, fig",
            "The passphrase is still {value} as usual. fig",
            "The secret key is {value}, fig",
            "The secret access key is {value}, fig",
            "The token value is {value}, fig",
            "The password (root) is {value}, fig",
            "The password is hardcoded as\n{value}, fig",
            "The password ***is*** {value}, fig",
            "The password is set as `{value}`, fig",
            "The password is still the default, `{value}`, fig",
            "THE API KEY WAS {value}, fig",
            "The tokens are {value}, fig",
        ):
            for value in ("plum7shed", "plum", "4711", "correct horse seven staple"):
                self.hidden(text.replace("{value}", value), value, "fig")
        for value in ("plum7shed", "plum", "4711"):
            self.hidden(f"**Password:** {value} fig", value, "fig")

    def test_the_whole_value_is_hidden_where_the_sentence_announces_it(self):
        for value in ("plum7shed", "plum", "4711.", "correct horse seven staple", "safe harbour 77", "A plum7", "plum. Shed", "missing"):
            for text in (
                "The password is:\n{value}\nfig",
                "The password is:\n\n{value}\nfig",
                "The password is:\r\n{value}\r\nfig",
                "The password is :\n{value}\nfig",
                "**The password is:**\n{value}\nfig",
                "The password is...\n{value}\nfig",
                "The password is below.\n\n{value}\nfig",
                "The password is: (copy it)\n{value}\nfig",
                "The password is:<br>\n{value}\nfig",
                "The password is: see below\n{value}\nfig",
                "The password is: [copy it]\n{value}\nfig",
                "The password is: ({value})\nplum7\nfig",
                "The password is as follows.\n{value}\nfig",
                "The password is::\n{value}\nfig",
                "The password is:\n👇\n{value}\nfig",
                "The password is：\n{value}\nfig",
                "The password is:\n<pre>\n{value}\n</pre>\nfig",
                "The password is:\n```\necho `date`\n{value}\n```\nfig",
                "The passwords are:\n- barn8\n\n- {value}\nfig",
                "The passwords are:\na) barn8\nb) {value}\nfig",
                "The password is:\n```\n# for the shed\n{value}\n```\nfig",
                "The passwords are:\n- barn8\n- {value}\nfig",
                "The password is as follows:\n{value}\nfig",
                "The password for the shed is:\n{value}\nfig",
                "Here is the password for the shed:\n{value}\nfig",
                "Here is the password for the\nshed:\n\n{value}\nfig",
                "The password is in the next line:\n{value}\nfig",
                "The password is:\n1. {value}\nfig",
                "The password is:\n(1) {value}\nfig",
                "The password is:\n- `{value}`\nfig",
                "The password is:\n• {value}\nfig",
                "The password is:\n→ {value}\nfig",
                "The password is: 👇\n{value}\nfig",
                "The password is:\\\n{value}\nfig",
                "The password is:\n┌─────┐\n│ {value} │\nfig",
                "The password is *{value}* fig",
                "The password is _{value}_ fig",
                "The password is ``{value}`` fig",
                "The password is “{value}” fig",
                "The password is:\n```\n{value}\n```\nfig",
                "The password is:\n```shell-session\n{value}\n```\nfig",
                "The password is:\n```text title\n{value}\n```\nfig",
                "The password is `{value}` fig",
                "The password is '{value}' fig",
                "The password is **{value}** fig",
                "The secret password is:\n{value}\nfig",
            ):
                self.hidden(text.replace("{value}", value), value, "fig")

    def test_marks_right_after_the_colon_hide_all_words_between_them(self):
        for value in ("correct horse seven staple", "safe harbour 77"):
            self.hidden(f"The password is:**{value}**\nfig", value, "fig")

    def test_a_value_that_starts_with_a_small_word_and_a_sign_is_hidden(self):
        for value in ("on.plum7", "in-plum7", "here/plum7"):
            for text in ("The password is hardcoded as {value} in fig", "The password is stored {value}, fig"):
                self.hidden(text.replace("{value}", value), "plum7", "fig")

    def test_letters_right_after_the_closing_mark_belong_to_the_value(self):
        for text in ("The password is *K9*plum7 fig", "The password is 'K9'plum7 fig"):
            self.hidden(text, "plum7", "fig")

    def test_all_words_after_a_colon_and_of_a_passphrase_are_hidden(self):
        story = ", and please write it down in the shed book before the evening, because I will not show it again" * 3
        for value in ("correct horse seven staple", "safe harbour 77", "safe with seven ferns", "A plum7", "plum7shed"):
            for text, end in (
                ("The password is: {value}", "***"),
                ("The password is as follows: {value}.", "***"),
                ("The password is: e.g. {value}", "***"),
                ("The password is: `barn8` for the shed and `{value}` for the barn. fig", "fig"),
                (f"The password is: {{value}}{story}", "again"),
                ("The passphrase is {value}", "***"),
                (f"The passphrase is {{value}}{story}", "again"),
                ("The passphrase is {value}. I am done", "I am done"),
                ("The passphrase is:\n{value}", "***"),
            ):
                self.hidden(text.replace("{value}", value), value, end)

    def hidden(self, text: str, value: str, end: str) -> None:
        self.assertIn(value, text)
        for mask in (masked, masked_lines):
            shown = mask(text)
            with self.subTest(text=text, mask=mask.__name__):
                self.assertNotRegex(shown.removesuffix(end), "|".join(rf"(?<![^\W_]){re.escape(word)}" for word in value.split()))
                self.assertTrue(shown.endswith(end), shown)
        self.assertEqual(masked_lines(text).count("\n"), text.count("\n"))

    def test_a_value_that_looks_like_the_number_of_a_list_is_hidden(self):
        for text in ("The password is 4711. Then go on", "The password is:\n4711.\nThen go on"):
            for mask in (masked, masked_lines):
                with self.subTest(text=text, mask=mask.__name__):
                    self.assertNotIn("4711", mask(text))

    def test_a_sentence_without_a_value_stays_as_readable_as_before(self):
        for text, shown in (
            ("The token is missing.", "The token *** missing."),
            ("The token is missing", "The token *** missing"),
            ("The token is not set, so I stopped", "The token *** not set, so I stopped"),
            ("The password is still in the vault", "The password *** still in the vault"),
            ("The token is generated by the server", "The token *** generated by the server"),
            ("The token is stored in `shed.py`", "The token *** stored in `shed.py`"),
            ("The api key is loaded from the vault", "The api key is loaded from the vault"),
            ("These are the changes in token.py:\n- Added a check", "These are the changes in token.py:\n- Added a check"),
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

    def test_a_line_that_the_cockpit_drops_stays_dropped(self):
        for text in ("The passwords are\n```plum7shed``` and ```barn8hay```", "The credentials are\n|root, barn8hay|", "The password is hardcoded as\n```plum7shed``` and ```barn8hay```"):
            with self.subTest(text=text):
                self.assertNotIn("barn8hay", transcript.shown_line(text))
        for end in map(chr, (11, 12, 13, 28, 29, 30, 133, 0x2028, 0x2029)):
            with self.subTest(end=ord(end)):
                self.assertNotIn("barn8hay", transcript.shown_line(f"The password is: abc{end}| root. barn8hay |"))

    def test_no_mark_combination_brings_a_dropped_line_back(self):
        links = (" are\n", " are:\n", " is\n", " are set as\n", " for the shed:\n")
        for link, lead, between, tail in product(links, ("", "- ", "`", "```", "|", "| "), (" and ", ", ", "\n", " | ", "``` and ```"), ("", "```", " |", "\n```")):
            text = f"The password{link}{lead}plum7shed{between}barn8hay{tail}"
            with self.subTest(text=text):
                with mock.patch.object(masking, "NAMED", ()):
                    before = "".join(transcript.last_lines(masked_lines(text), 3))
                after = "".join(transcript.last_lines(masked_lines(text), 3))
                self.assertEqual([value for value in ("plum7shed", "barn8hay") if value in after and value not in before], [])

    def test_a_cut_text_holds_nothing_from_behind_the_cut(self):
        command = "echo The password is correct horse battery staple and then " + "fern " * 28 + "login barn8hay now"
        self.assertIn("barn8hay", masked(command))
        self.assertNotIn("barn8hay", hook.summary({"command": command}))
        self.assertEqual(hook.summary({"command": "echo password plum7shed " + "x" * 400}), "echo password *** " + "x" * 182)

    def test_a_cut_text_ends_where_it_ends_without_the_rule_for_sentences(self):
        longer = "login -u a:b token a token b token c token d; echo The password is correct horse seven staple and then "
        for start, most, read in ((longer, 200, hook.summary), ("echo The password is plum7 and then ", 200, hook.summary), (longer, 16384, hook.full)):
            with self.subTest(start=start, most=most), mock.patch.object(hook, "READ_AT_MOST", most * 2):
                command = start + "f" * (most - len(start) - len(" login barn8hay")) + " login barn8hay"
                with mock.patch.object(masking, "NAMED", ()):
                    before = read({"command": command})[:most]
                after = read({"command": command})
                self.assertIn("barn8hay", masked(command))
                self.assertNotIn("barn8hay", before)
                self.assertNotIn("barn8hay", after)

    def test_a_text_with_very_many_names_is_hidden_from_there_on(self):
        text = "The password is missing. " * 1200 + "\nBuy plum7shed now."
        self.assertIn("The password *** missing. " * 900, masked_lines(text))
        self.assertNotIn("plum7shed", masked_lines(text))
        self.assertIn("plum7shed", masked_lines(text.replace("The password is missing. " * 300, "", 1)))

    def test_wide_spaces_hide_a_value_as_one_space_does(self):
        for text in ("The API  key is plum7shed, fig", "The password   is" + " " * 300 + "plum7shed, fig", "The password is:" + "\n" * 90 + "plum7shed\nfig"):
            self.hidden(text, "plum7shed", "fig")

    def test_a_long_text_is_masked_in_a_moment(self):
        for text in ("The password is " * 4000, ("passphrase of " * 4 + "is:\n" + " " * 21 + "```\n") * 1200, ("passphrase of " * 4 + " " * 400) * 200, "token is is " * 8300, "password" + " " * 60000, "is password " * 5000, "password is now " + "now " * 15000, "password for " * 5000, "here is the password " * 3000, "password is: " * 5000, "passphrase is x " * 4000, "password is: x\n" * 4000, "password for the shed is a " * 3000, "password is “x " * 6000, "passphrase is `x " * 5000, "passphrase is:\n```\n" + "\n" * 60000, "password is: " * 14 + "x" + " " * 60000 + "y", "password is:" + "\n" * 60000, "password:\n" + "- " * 30000):
            with self.subTest(text=text[:20]):
                began = time.monotonic()
                masked_lines(text)
                self.assertLess(time.monotonic() - began, 2)


if __name__ == "__main__":
    unittest.main()
