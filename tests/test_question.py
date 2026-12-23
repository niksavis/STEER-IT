import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import cli, question, status

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
OPTIONS = "keep the lane|remove the lane|ship 0.70.1"


class Ask(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "CLAUDE_CODE_SESSION_ID")}
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name}, clear=True),
            mock.patch.object(status.needs, "collect", return_value=([], [])),
            mock.patch.object(status.deferred, "lines", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_ask(self, *flags, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["steer-it", "ask", *flags]), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), code, errors.getvalue())
        return errors.getvalue() if code else output.getvalue()

    def open(self, *extra, record="ws-1", options=OPTIONS):
        return self.run_ask("--record", record, "--question", "Which lane?", "--options", options, *extra)

    def files(self):
        return sorted(self.root.rglob("asks/*.json"))

    def saved(self):
        return json.loads(self.files()[0].read_text())

    def status(self):
        return status.lines()[0]


class Open(Ask):
    def test_status_counts_each_open_question_and_names_its_record(self):
        self.assertNotIn("for you", self.status())
        self.assertEqual(self.open(), "question for ws-1 opened\n")
        self.assertEqual(self.status().splitlines()[0], "1 decision waits for you: ws-1")
        self.open(record="ws-2.14")
        self.assertEqual(self.status().splitlines()[0], "2 decisions wait for you: ws-1, ws-2.14")

    def test_a_new_question_for_a_record_replaces_the_one_before(self):
        self.open()
        self.run_ask("--resolve", "ws-1", "--words", "2")
        self.open(options="a|b")
        self.assertEqual([choice["text"] for choice in self.saved()["choices"]], ["a", "b"])
        self.assertIn("1 decision waits for you: ws-1", self.status())

    def test_an_open_question_belongs_to_the_session_that_asked_until_it_is_closed(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "fig-1"}):
            for record, hour in (("ws-1", 2), ("ws-2", 1)):
                with mock.patch.object(question.seen, "now", return_value=NOW - timedelta(hours=hour)):
                    self.open(record=record)
        asked = (NOW - timedelta(hours=2)).timestamp()
        self.assertEqual(question.open_by(), {"fig-1": ("Which lane? (+1 more)", asked)})
        self.run_ask("--withdraw", "ws-2")
        self.assertEqual(question.open_by(), {"fig-1": ("Which lane?", asked)})
        self.run_ask("--resolve", "ws-1", "--words", "2")
        self.assertEqual(question.open_by(), {})

    def test_a_question_without_a_session_or_with_damaged_parts_marks_no_row(self):
        self.open()
        self.assertEqual(question.open_by(), {})
        place, saved = self.files()[0], self.saved()
        for damaged, marked in (({"session": 7}, {}), ({"session": "fig-1", "question": 7}, {}), ({"session": "fig-1", "opened_at": "noon"}, {"fig-1": ("Which lane?", None)})):
            place.write_text(json.dumps({**saved, **damaged}))
            self.assertEqual(question.open_by(), marked)

    def test_a_question_without_options_counts_too(self):
        self.run_ask("--record", "ws-1", "--question", "Ship it?")
        self.assertIn("1 decision waits for you: ws-1", self.status())

    def test_a_question_of_a_day_or_more_has_its_own_line(self):
        for age, expected in ((timedelta(hours=23, minutes=59), "1 decision waits for you: ws-1"), (timedelta(hours=24), "1 decision waits for you for 24 hours or more: ws-1")):
            with mock.patch.object(question.seen, "now", return_value=NOW - age):
                self.open()
            self.assertEqual(question.lines(NOW), [expected])

    def test_a_damaged_file_does_not_stop_the_status_and_a_damaged_time_still_counts(self):
        self.open()
        place = self.files()[0]
        for value in ("soon", 5, None, "2026-12-16T09:00:00"):
            place.write_text(json.dumps({"record": "ws-1", "question": "x", "opened_at": value}))
            self.assertEqual(question.lines(NOW), ["1 decision waits for you: ws-1"])
        for text in ("{", "[]", "{}", '{"record": 5}', json.dumps({"record": chr(27) + "[2J"})):
            place.write_text(text)
            self.assertEqual(question.lines(NOW), [])

    def test_only_this_user_can_read_the_file(self):
        self.open()
        self.assertEqual(stat.S_IMODE(self.files()[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.files()[0].parent.stat().st_mode), 0o700)

    def test_wrong_input_is_refused_and_stores_nothing(self):
        for flags, said in (
            (("--record", "ws-1"), "--question"),
            (("--record", "ws-1", "--question", "  "), "--question"),
            (("--record", "../x", "--question", "Ship it?"), "PREFIX-ID"),
            (("--record", "ws-" + "1" * 198, "--question", "Ship it?"), "PREFIX-ID"),
            (("--record", "ws-1", "--question", "Ship it?", "--words", "2"), "--record does not take --words"),
            (("--withdraw", "ws-1", "--words", "2"), "--withdraw does not take --words"),
            (("--resolve", "ws-1", "--words", "2", "--question", "New?", "--options", "x|y"), "--resolve does not take --question, --options"),
            (("--record", "ws-1", "--question", "x" * 201), "200 characters"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", "a|" + "x" * 201), "200 characters"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", " | "), "--options"),
            (("--record", "ws-1", "--question", "Ship it?", "--recommend", "1"), "--recommend needs --options"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", "a|b", "--recommend", "3"), "the ids are 1, 2"),
        ):
            with self.subTest(flags=flags):
                self.assertIn(said, self.run_ask(*flags, code=1))
        self.assertEqual(self.files(), [])

    def test_a_codex_or_copilot_session_gets_no_question(self):
        self.open()
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with mock.patch.dict(os.environ, {variable: "t1"}):
                self.assertIn("private", self.run_ask("--resolve", "ws-1", "--words", "x", code=1))
                self.assertNotIn("ws-1", self.status())


class Resolve(Ask):
    def test_a_clear_reply_prints_and_stores_one_option(self):
        for words, extra, chosen, text in (
            ("2", (), "2", "remove the lane"),
            ("option 2, please.", (), "2", "remove the lane"),
            ("Remove the lane", (), "2", "remove the lane"),
            ("go", ("--recommend", "3"), "3", "ship 0.70.1"),
            ("yes, at 100%", ("--recommend", "1"), "1", "keep the lane"),
            ("OK, let" + chr(0x2019) + "s go ahead with it. Thanks!", ("--recommend", "1"), "1", "keep the lane"),
            ("Yes, I choose option 3", ("--recommend", "1"), "3", "ship 0.70.1"),
            ("please ship 0.70.1.", (), "3", "ship 0.70.1"),
        ):
            with self.subTest(words=words):
                self.open(*extra)
                self.assertEqual(self.run_ask("--resolve", "ws-1", "--words", words), f"ws-1: option {chosen} ({text})\n")
                self.assertEqual((self.saved()["resolved"]["id"], self.saved()["resolved"]["words"]), (chosen, words))
                self.assertNotIn("for you", self.status())

    def test_a_reply_that_names_no_option_or_more_than_one_is_refused_and_still_waits(self):
        for words, said in (("1 or 2", "it names options 1, 2"), ("not sure", "it names no option"), ("go", "it names no option"), ("ship at 100% from v0.70.1", "it names no option")):
            with self.subTest(words=words):
                self.open()
                refused = self.run_ask("--resolve", "ws-1", "--words", words, code=1)
                self.assertIn(said, refused)
                self.assertIn("1: keep the lane; 2: remove the lane; 3: ship 0.70.1", refused)
                self.assertNotIn("resolved", self.saved())
                self.assertIn("1 decision waits", self.status())

    def test_the_refusal_marks_the_recommended_option(self):
        self.open("--recommend", "2")
        self.assertIn("2: remove the lane (recommended)", self.run_ask("--resolve", "ws-1", "--words", "1 or 3", code=1))

    def test_only_a_reply_that_starts_with_go_or_yes_means_the_recommended_option(self):
        for words in ("no go", "don't go yet", "go, but don" + chr(0x2019) + "t hurry", "let me go and think", "yes, but not now", "go? no.", "go? no...", "yes, but no" + chr(0x2026), "yes? nope", "yes, but it isn't ready", "yes, shouldn" + chr(0x2019) + "t we wait", "..."):
            with self.subTest(words=words):
                self.open("--recommend", "2")
                self.assertIn("it names no option", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        for words in ("Yes.", "go!", "yes...", "go" + chr(0x2026)):
            self.open("--recommend", "2")
            self.assertIn("option 2", self.run_ask("--resolve", "ws-1", "--words", words))

    def test_an_option_text_matches_as_whole_words_with_any_white_space(self):
        for words, options, said in (
            ("1 or remove  the\nlane", OPTIONS, "it names options 1, 2"),
            ("remove\nthe lane", OPTIONS, "option 2"),
            ("2.", OPTIONS, "option 2"),
            ("unship", "ship|wait", "it names no option"),
            ("shipping", "ship|wait", "it names no option"),
            ("v1x0", "v1.0|wait", "it names no option"),
        ):
            with self.subTest(words=words):
                self.open(options=options)
                self.assertIn(said, self.run_ask("--resolve", "ws-1", "--words", words, code=0 if said.startswith("option") else 1))

    def test_a_resolved_question_can_be_resolved_again_and_withdrawn(self):
        self.open()
        self.run_ask("--resolve", "ws-1", "--words", "1")
        self.assertIn("option 2", self.run_ask("--resolve", "ws-1", "--words", "2"))
        self.assertEqual(self.saved()["resolved"]["id"], "2")
        self.run_ask("--withdraw", "ws-1")

    def test_control_characters_are_not_stored_or_printed(self):
        self.run_ask("--record", "ws-1", "--question", chr(27) + "[31mWhich?", "--options", "a" + chr(7) + " b|c")
        self.assertIn("option 1 (a b)", self.run_ask("--resolve", "ws-1", "--words", "1" + chr(7) + " a b"))
        saved = self.saved()
        for text in (saved["question"], saved["choices"][0]["text"], saved["resolved"]["words"]):
            self.assertTrue(text.isprintable(), repr(text))

    def test_a_damaged_question_gives_no_traceback_and_no_escape_code(self):
        self.open()
        damaged = {"record": "ws-1", "opened_at": "x", "choices": [{"id": "1", "text": chr(27) + "[2Ja" + chr(0xD800)}, {"id": "2", "text": "b"}]}
        for good in ([], {}, 5, "9"):
            self.files()[0].write_text(json.dumps({**damaged, "recommended": good}))
            refused = self.run_ask("--resolve", "ws-1", "--words", "yes", code=1)
            self.assertIn("it names no option", refused)
            self.assertTrue(refused.strip().isprintable(), repr(refused))

    def test_a_damaged_question_that_cannot_be_saved_again_gives_one_line(self):
        self.open()
        self.files()[0].write_text(json.dumps({"record": "ws-1", "question": chr(0xD800), "choices": [{"id": "1", "text": "a"}]}))
        for flags in (("--resolve", "ws-1", "--words", "1"), ("--withdraw", "ws-1")):
            self.assertIn("the saved question is damaged", self.run_ask(*flags, code=1))

    def test_a_question_without_options_cannot_be_resolved(self):
        self.run_ask("--record", "ws-1", "--question", "Ship it?")
        self.assertIn("steer ask --record ws-1 --question TEXT --options 'A|B'", self.run_ask("--resolve", "ws-1", "--words", "go", code=1))

    def test_a_resolve_needs_the_words_and_an_open_question(self):
        self.assertIn("no open question for ws-1", self.run_ask("--resolve", "ws-1", "--words", "1", code=1))
        self.open()
        self.assertIn("--words", self.run_ask("--resolve", "ws-1", code=1))


class Beyond(Ask):
    def test_a_reply_with_any_word_beyond_a_plain_choice_is_refused_names_it_and_still_waits(self):
        for words, named in (
            ("not 2", "not"),
            ("yes ...no", "no"),
            ("go " + chr(0x2026) + "not yet", "not yet"),
            ("yes " + chr(0x201C) + "no" + chr(0x201D), "no"),
            ("yes if CI is green", "if ci is green"),
            ("2 when CI is green", "when ci is green"),
            ("yes, but later", "but later"),
            ("don" + chr(0x2019) + "t remove the lane", "don't"),
            ("yes, option 4", "4"),
            ("yes, one", "one"),
            ("yes?", "yes?"),
            ("2?", "2?"),
            ("1/2", "1/2"),
            ("no go", "no"),
        ):
            with self.subTest(words=words):
                self.open("--recommend", "2")
                refused = self.run_ask("--resolve", "ws-1", "--words", words, code=1)
                self.assertIn("words beyond a plain choice", refused)
                self.assertIn(named, refused.split("plain choice (")[1].split("). Ask again")[0])
                self.assertNotIn("resolved", self.saved())
                self.assertIn("1 decision waits", self.status())

    def test_a_longer_word_does_not_name_a_shorter_option(self):
        for options, words in (("5|10", "5.2"), ("5|10", "5.5"), ("ship 0.70|ship 0.71", "ship 0.70.1"), ("v1|v2", "v1.2"), (OPTIONS, "keep the lane;2"), ("a|b", ".2"), ("a|b", "!2"), ("a|b", "!b"), ("a|b", "! 2"), ("5|10", "5,5"), ("5|10", "5,1"), ("a|b", "1,2")):
            with self.subTest(words=words):
                self.open(options=options)
                self.assertIn("words beyond a plain choice", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        for options, words, chosen in (("5|10", "5.", "option 1 (5)"), (OPTIONS, "(keep the lane).", "option 1"), ("a|b", "2!", "option 2"), ("a|b", "ok, please ,2, thanks", "option 2")):
            self.open(options=options)
            self.assertIn(chosen, self.run_ask("--resolve", "ws-1", "--words", words))

    def test_a_question_or_a_time_without_a_question_mark_is_no_choice(self):
        for words in ("do i go", "do i go with the recommendation", "ok do i go ahead with that", "do i take 2", "do you go", "go at 2", "do ship 0.70.1 it"):
            with self.subTest(words=words):
                self.open("--recommend", "1")
                self.assertIn("words beyond a plain choice", self.run_ask("--resolve", "ws-1", "--words", words, code=1))

    def test_plain_words_without_go_or_yes_name_no_option(self):
        for words in ("thanks", "ok", "take the recommended option"):
            self.open("--recommend", "1")
            self.assertIn("it names no option", self.run_ask("--resolve", "ws-1", "--words", words, code=1))

    def test_an_option_text_that_is_go_or_yes_does_not_hide_the_recommended_option(self):
        for options, words in (("Go|Wait", "go with the recommendation"), ("Yes|No", "yes, take the recommended option")):
            self.open("--recommend", "2", options=options)
            self.assertIn("it names options 1, 2", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        self.assertIn("option 1 (Yes)", self.run_ask("--resolve", "ws-1", "--words", "yes"))

    def test_the_words_in_the_refusal_are_short_and_printable(self):
        self.open()
        refused = self.run_ask("--resolve", "ws-1", "--words", chr(27) + "[2J " + "x" * 5000, code=1).strip()
        self.assertLess(len(refused), 600)
        self.assertTrue(refused.isprintable())


class Withdraw(Ask):
    def test_a_withdrawn_question_no_longer_counts(self):
        self.open()
        self.open(record="ws-2")
        self.assertEqual(self.run_ask("--withdraw", "ws-1"), "question for ws-1 withdrawn\n")
        self.assertEqual(self.status().splitlines()[0], "1 decision waits for you: ws-2")

    def test_a_question_that_is_not_open_is_refused(self):
        self.open()
        self.run_ask("--withdraw", "ws-1")
        for flags in (("--withdraw", "ws-1"), ("--withdraw", "ws-9"), ("--resolve", "ws-1", "--words", "1")):
            self.assertIn("no open question", self.run_ask(*flags, code=1))


if __name__ == "__main__":
    unittest.main()
