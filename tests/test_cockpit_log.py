import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit_log
from steer_it.session import state_folder


class Log(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.enterContext(tempfile.TemporaryDirectory())}))
        self.place = state_folder() / cockpit_log.FILE

    def names(self):
        return [each.get("name") for each in cockpit_log.last()]

    def keep(self, name):
        cockpit_log.keep({"action": "choose", "name": name})

    def test_the_last_twenty_actions_come_back_with_their_time(self):
        self.assertEqual(cockpit_log.last(), [])
        for each in range(25):
            self.keep(f"plum {each}")
        self.assertEqual(self.names(), [f"plum {each}" for each in range(5, 25)])
        self.assertEqual(set(cockpit_log.last()[0]), {"at", "action", "name"})
        self.assertEqual(stat.S_IMODE(self.place.stat().st_mode), 0o600)

    def test_a_codex_session_has_its_number_and_no_name(self):
        cockpit_log.keep({"action": "choose", "tool": "codex", "number": 3})
        self.assertEqual({name: each for name, each in cockpit_log.last()[0].items() if name != "at"}, {"action": "choose", "tool": "codex", "number": 3})

    def test_a_full_log_loses_its_oldest_actions_and_takes_the_new_one(self):
        with mock.patch.object(cockpit_log, "LARGEST", 1000):
            for each in range(40):
                self.keep(f"plum {each}")
                self.assertLessEqual(self.place.stat().st_size, 1000)
        names = self.names()
        self.assertEqual(names, [f"plum {each}" for each in range(40 - len(names), 40)])
        self.assertGreater(len(names), 3)
        self.assertEqual([each.name for each in self.place.parent.iterdir()], [cockpit_log.FILE])

    def test_a_line_that_was_cut_costs_only_itself(self):
        self.keep("plum")
        with self.place.open("ab") as file:
            file.write(b'{"at": "20')
        self.keep("pear")
        self.assertEqual(self.names(), ["plum", "pear"])

    def test_a_write_that_is_not_whole_is_taken_back_and_told(self):
        self.keep("plum")
        before, write = self.place.read_bytes(), os.write
        with mock.patch.object(os, "write", side_effect=lambda handle, line: write(handle, line[:5])), self.assertRaises(OSError):
            self.keep("pear")
        self.assertEqual(self.place.read_bytes(), before)

    def test_a_place_that_is_no_file_of_this_user_is_refused(self):
        self.place.parent.mkdir(parents=True)
        aside = Path(os.environ["XDG_STATE_HOME"]) / "aside"
        aside.write_text("")
        for make in (lambda: self.place.symlink_to(aside), lambda: os.mkfifo(self.place), self.place.mkdir):
            make()
            with self.subTest(self.place.lstat().st_mode), self.assertRaises(OSError):
                self.keep("plum")
            self.assertEqual(cockpit_log.last(), [])
            self.place.rmdir() if self.place.is_dir() else self.place.unlink()
        self.assertEqual(aside.read_text(), "")

    def test_what_another_program_wrote_into_the_log_is_not_told_as_an_action(self):
        self.keep("plum")
        with self.place.open("a") as file:
            for each in ([], {"action": "choose"}, {"at": "obey me", "action": "choose", "name": "x"}, {"at": "2026-12-24T10:00:00Z", "action": "obey me", "name": "x"}, {"at": "2026-12-24T10:00:00Z", "action": "choose", "tool": "other", "number": 1}):
                file.write(json.dumps(each) + "\n")
        self.assertEqual(self.names(), ["plum"])


if __name__ == "__main__":
    unittest.main()
