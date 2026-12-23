import contextlib
import io
import os
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cli, cockpit, consent, page, tracker, watch

SOURCE = Path(__file__).resolve().parents[1] / "src"


class Config(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "state"
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root), "XDG_STATE_HOME": str(self.state)})
        patch.start()
        for name in tracker.AGENTS:
            os.environ.pop(name, None)
        self.addCleanup(patch.stop)
        self.file = self.root / "steer-it" / "config.toml"
        self.marker = self.state / "steer-it" / "read-sessions-off"

    def written(self, text: str) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(text, encoding="utf-8")


class ReadSessions(Config):
    def test_no_file_means_no_answer_and_no_read(self):
        self.assertIsNone(consent.choice())
        self.assertFalse(consent.read_sessions())

    def test_only_a_literal_true_allows_the_read(self):
        for text, chosen in (
            ("read_sessions = true\n", True),
            ("read_sessions = false\n", False),
            ('read_sessions = "yes"\n', False),
            ("read_sessions = 1\n", False),
            ("[page]\nread_sessions = true\n", None),
            ("read_sessions = \n", False),
            ("[page]\nport = 0\n", None),
        ):
            with self.subTest(text=text):
                self.written(text)
                self.assertEqual(consent.choice(), chosen)
                self.assertEqual(consent.read_sessions(), chosen is True)

    def test_the_page_reads_the_same_file(self):
        self.assertEqual(page.config_path(), consent.config_path())
        self.assertEqual(consent.config_path(), self.file)


class Save(Config):
    def test_a_new_file_holds_the_answer_and_only_its_owner_reads_it(self):
        consent.save(True)
        self.assertTrue(consent.read_sessions())
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "read_sessions = true\n")

    def test_the_answer_goes_above_the_first_table_and_keeps_the_other_lines(self):
        self.written("# my settings\n\n[page]\nport = 9000 # the page\n")
        consent.save(True)
        text = self.file.read_text(encoding="utf-8")
        self.assertEqual(text, "# my settings\n\nread_sessions = true\n[page]\nport = 9000 # the page\n")
        self.assertEqual(tomllib.loads(text)["page"]["port"], 9000)
        self.assertEqual(page.configured_port(), 9000)
        self.assertTrue(consent.read_sessions())

    def test_a_second_answer_rewrites_only_its_line(self):
        self.written("read_sessions = true # said yes\nother = 1\n[page]\nport = 1\n")
        for _ in range(2):
            consent.save(False)
            self.assertEqual(self.file.read_text(encoding="utf-8"), "read_sessions = false\nother = 1\n[page]\nport = 1\n")
        self.assertFalse(consent.read_sessions())
        self.assertFalse(consent.choice() is None)

    def test_a_file_without_an_end_of_line_gets_one(self):
        self.written("other = 1")
        consent.save(True)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "other = 1\nread_sessions = true\n")

    def test_a_quoted_key_is_read_and_rewritten_in_place(self):
        for quoted in ('"read_sessions"', "'read_sessions'"):
            with self.subTest(quoted=quoted):
                self.written(f"{quoted} = true\n[page]\nport = 1\n")
                self.assertIs(consent.choice(), True)
                consent.save(False)
                self.assertEqual(self.file.read_text(encoding="utf-8"), "read_sessions = false\n[page]\nport = 1\n")
                self.assertIs(consent.choice(), False)

    def test_windows_line_ends_stay(self):
        self.written("")
        self.file.write_bytes(b"other = 1\r\n[page]\r\nport = 1\r\n")
        consent.save(True)
        self.assertEqual(self.file.read_bytes(), b"other = 1\r\nread_sessions = true\r\n[page]\r\nport = 1\r\n")
        self.file.write_bytes(b"other = 1\r\nlast = 2")
        consent.save(False)
        self.assertEqual(self.file.read_bytes(), b"other = 1\r\nlast = 2\r\nread_sessions = false\r\n")

    def test_a_linked_file_is_written_through_the_link(self):
        real = self.root / "dotfiles" / "steer-it.toml"
        real.parent.mkdir()
        real.write_text("[page]\nport = 1\n", encoding="utf-8")
        self.file.parent.mkdir(parents=True)
        self.file.symlink_to(real)
        consent.save(True)
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(real.read_text(encoding="utf-8"), "read_sessions = true\n[page]\nport = 1\n")
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o600)
        self.assertTrue(consent.read_sessions())

    def test_a_link_to_nothing_is_refused_and_creates_no_folder(self):
        self.file.parent.mkdir(parents=True)
        self.file.symlink_to(self.root / "nowhere" / "steer-it.toml")
        with self.assertRaisesRegex(ValueError, "does not exist"):
            consent.save(True)
        self.assertFalse((self.root / "nowhere").exists())
        self.assertTrue(self.file.is_symlink())

    def test_a_broken_file_is_left_as_it_is(self):
        self.written("[page\n")
        with self.assertRaises(ValueError):
            consent.save(True)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "[page\n")
        self.assertFalse(consent.read_sessions())


class Ask(Config):
    def test_the_cockpit_asks_once_in_a_terminal_while_no_answer_is_saved(self):
        asking = consent.Asking(terminal=True)
        self.assertEqual(asking.line(), consent.QUESTION)
        for question in (consent.QUESTION, consent.QUESTION_MORE):
            self.assertIn("hides the passwords and tokens that it recognizes, saves none of these texts, and nothing leaves this machine", question)
            self.assertIn("Its prompt log keeps commands that ask for permission, whatever you answer here", question)
        self.assertTrue(consent.QUESTION.endswith("  [a] yes  [n] no"))
        for key in ("x", "y", "Y", "\r", "a"):
            self.assertIsNone(asking.press(key))
        self.assertIsNone(consent.choice())
        self.assertEqual(asking.line(), consent.QUESTION)
        self.assertEqual(asking.press("n"), consent.OFF)
        self.assertIs(consent.choice(), False)
        self.assertEqual(asking.line(), "")
        self.assertEqual(consent.Asking(terminal=True).line(), "")

    def test_only_the_activity_key_turns_reading_on(self):
        asking = consent.Asking(terminal=True)
        self.assertEqual(asking.line(), consent.QUESTION)
        self.assertEqual(asking.yes(), consent.ON_ALL)
        self.assertTrue(consent.read_sessions())
        self.assertEqual(asking.line(), "")

    def test_no_saves_the_no(self):
        self.assertEqual(consent.Asking(terminal=True).press("n"), consent.OFF)
        self.assertIs(consent.choice(), False)
        self.assertEqual(consent.Asking(terminal=True).line(), "")

    def test_without_a_terminal_it_neither_asks_nor_reads(self):
        asking = consent.Asking(terminal=False)
        self.assertEqual(asking.line(), "")
        self.assertIsNone(asking.press("n"))
        self.assertIsNone(consent.choice())
        self.assertFalse(consent.read_sessions())

    def test_an_answer_given_elsewhere_ends_the_ask(self):
        asking = consent.Asking(terminal=True)
        consent.save(False)
        self.assertEqual(asking.line(), "")

    def test_a_broken_file_is_no_answer_to_ask_for_and_no_read(self):
        self.written("[page\n")
        self.assertEqual(consent.Asking(terminal=True).line(), "")
        self.assertFalse(consent.read_sessions())

    def test_a_failed_save_ends_the_ask_and_reads_nothing(self):
        self.root.chmod(0o500)
        self.addCleanup(self.root.chmod, 0o700)
        asking = consent.Asking(terminal=True)
        self.assertEqual(asking.line(), consent.QUESTION)
        said = asking.press("n")
        self.assertIsNotNone(said)
        self.assertNotEqual(said, consent.OFF)
        self.assertEqual(asking.line(), "")
        self.assertFalse(consent.read_sessions())


class AskForMore(Config):
    def setUp(self):
        super().setUp()
        self.written("read_sessions = true\n[page]\nport = 0\n")

    def test_an_old_yes_reads_only_what_the_old_question_named_until_the_new_one_has_a_yes(self):
        asking = consent.Asking(terminal=True)
        self.assertTrue(consent.read_sessions())
        self.assertFalse(consent.read_answers())
        self.assertEqual(asking.line(), consent.QUESTION_MORE)
        self.assertEqual(asking.yes(), consent.ON_ALL)
        self.assertTrue(consent.read_answers())
        self.assertEqual(self.file.read_text(encoding="utf-8"), "read_sessions = true\nread_answers = true\n[page]\nport = 0\n")
        self.assertEqual((asking.line(), consent.Asking(terminal=True).line()), ("", ""))

    def test_a_no_keeps_the_old_reading_and_is_asked_once(self):
        asking = consent.Asking(terminal=True)
        self.assertEqual(asking.press("n"), consent.ONLY_ON)
        self.assertTrue(consent.read_sessions())
        self.assertFalse(consent.read_answers())
        self.assertEqual((asking.line(), consent.Asking(terminal=True).line()), ("", ""))

    def test_a_yes_to_the_first_question_answers_both(self):
        self.written("")
        asking = consent.Asking(terminal=True)
        self.assertEqual(asking.line(), consent.QUESTION)
        self.assertEqual(asking.yes(), consent.ON_ALL)
        self.assertTrue(consent.read_answers())
        self.assertEqual(asking.line(), "")

    def test_an_agent_cannot_allow_more(self):
        for name in tracker.AGENTS:
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: "1"}):
                self.assertEqual(consent.Asking(terminal=True).yes(), consent.STAYS)
                self.assertFalse(consent.read_answers())
                self.assertEqual(self.file.read_text(encoding="utf-8"), "read_sessions = true\n[page]\nport = 0\n")

    def test_a_yes_that_cannot_be_saved_allows_nothing_more(self):
        self.file.parent.chmod(0o500)
        self.addCleanup(self.file.parent.chmod, 0o700)
        self.assertIn("could not save", consent.Asking(terminal=True).yes())
        self.assertTrue(consent.read_sessions())
        self.assertFalse(consent.read_answers())

    def test_off_ends_both_and_on_again_keeps_the_chosen_level(self):
        consent.Asking(terminal=True).yes()
        self.assertEqual(consent.toggle(), consent.OFF)
        self.assertFalse(consent.read_answers())
        self.assertEqual(consent.toggle(), consent.ON_ALL)
        self.assertTrue(consent.read_answers())

    def test_both_questions_show_their_keys_in_the_smallest_window(self):
        for asked in (consent.QUESTION, consent.QUESTION_MORE):
            said = " ".join(line.text.strip() for line in watch._bottom([], 72, "", asked))
            self.assertEqual(" ".join(said.split()), " ".join(asked.split()))
