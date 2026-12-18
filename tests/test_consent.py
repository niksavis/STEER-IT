import contextlib
import io
import os
import stat
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from steerly import cli, cockpit, consent, page, watch


class Config(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)})
        patch.start()
        self.addCleanup(patch.stop)
        self.file = self.root / "steerly" / "config.toml"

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
        self.assertIn("nothing leaves it", consent.QUESTION)
        self.assertIsNone(asking.press("x"))
        self.assertIsNone(consent.choice())
        self.assertEqual(asking.press("y"), consent.ON)
        self.assertTrue(consent.read_sessions())
        self.assertEqual(asking.line(), "")
        self.assertIsNone(asking.press("n"))
        self.assertTrue(consent.read_sessions())
        self.assertEqual(consent.Asking(terminal=True).line(), "")

    def test_no_saves_the_no(self):
        self.assertEqual(consent.Asking(terminal=True).press("n"), consent.OFF)
        self.assertIs(consent.choice(), False)
        self.assertEqual(consent.Asking(terminal=True).line(), "")

    def test_without_a_terminal_it_neither_asks_nor_reads(self):
        asking = consent.Asking(terminal=False)
        self.assertEqual(asking.line(), "")
        self.assertIsNone(asking.press("y"))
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
        said = asking.press("y")
        self.assertIsNotNone(said)
        self.assertNotEqual(said, consent.ON)
        self.assertEqual(asking.line(), "")
        self.assertFalse(consent.read_sessions())


class Shown(Config):
    def test_the_question_waits_while_a_call_needs_the_approval_key(self):
        asking = consent.Asking(terminal=True)
        self.assertEqual(watch.question(asking, "call-1"), "")
        self.assertEqual(watch.question(asking, ""), consent.QUESTION)

    def test_the_question_shows_above_the_keys_with_the_activity_key(self):
        starter = watch.Starter(self.root)
        lines = watch._bottom(starter, [consent.key(), *watch.COMMON_KEYS], 120, 24, "", consent.QUESTION)
        said = " ".join(line.text.strip() for line in lines)
        self.assertTrue(lines[0].text.strip().startswith("Show what each agent is doing?"))
        self.assertEqual(lines[0].style, cockpit.NEEDS_YOU)
        self.assertIn("nothing leaves it", said)
        self.assertIn("activity on", said)


class Switch(Config):
    def test_the_cockpit_key_turns_the_read_off_and_on(self):
        self.assertEqual(consent.key(), (consent.KEY, "activity on"))
        self.assertEqual(consent.toggle(), consent.ON)
        self.assertTrue(consent.read_sessions())
        self.assertEqual(consent.key(), (consent.KEY, "activity off"))
        self.assertEqual(consent.toggle(), consent.OFF)
        self.assertFalse(consent.read_sessions())

    def run_cli(self, *words: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["steerly", *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    def test_steer_activity_off_and_on(self):
        self.written("[page]\nport = 0\n")
        self.assertEqual(self.run_cli("activity", "on")[:2], (0, consent.ON + "\n"))
        self.assertTrue(consent.read_sessions())
        self.assertEqual(self.run_cli("activity", "off")[:2], (0, consent.OFF + "\n"))
        self.assertIs(consent.choice(), False)
        self.assertEqual(page.configured_port(), 0)

    def test_steer_activity_names_a_broken_file(self):
        self.written("[page\n")
        code, _, err = self.run_cli("activity", "on")
        self.assertEqual(code, 1)
        self.assertIn(str(self.file), err)
        self.assertFalse(consent.read_sessions())


if __name__ == "__main__":
    unittest.main()
