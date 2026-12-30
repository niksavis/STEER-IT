import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import version, version_notice


class Installs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bin = Path(temp.name) / "bin"
        self.bin.mkdir()
        self.asked = Path(temp.name) / "asked"
        for change in (mock.patch.dict(os.environ, {"PATH": str(self.bin)}), mock.patch.object(version, "running", return_value="0.0.24")):
            change.start()
            self.addCleanup(change.stop)
        os.environ.pop("VIRTUAL_ENV", None)
        os.environ.pop("STEER_IT_BESIDE", None)
        self.notice = version_notice.Notice()

    def installs(self, says: str, code: int = 0) -> None:
        python = self.bin / "python"
        python.write_text(f'#!/bin/sh\necho "$*" >> "{self.asked}"\necho "{says}"\nexit {code}\n')
        python.chmod(0o755)
        script = self.bin / "steer.new"
        script.write_text(f"#!{python}\n")
        script.chmod(0o755)
        script.replace(self.bin / "steer")

    def line(self, loads: bool = True) -> str:
        self.notice.refresh(0)
        if self.notice._looks:
            self.notice._looks.join(10)
        return self.notice.shown(loads)

    def times_asked(self) -> int:
        return len(self.asked.read_text().splitlines()) if self.asked.exists() else 0


class TheLine(Installs):
    def test_a_newer_installed_version_is_named_with_the_running_one(self):
        self.installs("STEER-IT 0.0.24")
        self.assertEqual(self.line(), "")
        self.installs("STEER-IT 0.0.25")
        self.assertEqual(self.line(), "STEER-IT 0.0.25 is installed, and this cockpit runs 0.0.24")
        self.assertEqual(self.line(False), "STEER-IT 0.0.25 is installed, this cockpit runs 0.0.24: press q, then run steer")

    def test_the_program_to_load_is_the_one_in_the_folder_of_its_version_and_not_behind_the_link_that_the_next_update_moves(self):
        self.installs("STEER-IT 0.0.25")
        versions = self.bin.parent / "versions"
        real = versions / "new" / "bin"
        real.mkdir(parents=True)
        (real.parent / "pyvenv.cfg").touch()
        for name in ("python", "steer"):
            (self.bin / name).replace(real / name)
        (self.bin.parent / "tool").symlink_to(real.parent)
        (self.bin / "steer").symlink_to(self.bin.parent / "tool" / "bin" / "steer")
        self.assertEqual(version_notice.newer(), version_notice.Installed(str(real.resolve() / "python"), "0.0.25"))

    def test_an_install_that_the_line_does_not_know_yet_is_not_sure_and_is_read_at_once(self):
        self.installs("STEER-IT 0.0.24")
        self.assertFalse(self.notice.sure())
        self.line()
        self.assertTrue(self.notice.sure())
        self.installs("STEER-IT 0.0.25")
        self.assertFalse(self.notice.sure())
        self.notice.refresh()
        self.notice._looks.join(10)
        self.assertEqual((self.notice.sure(), self.notice.new), (True, "0.0.25"))

    def test_no_line_without_a_version_that_is_newer(self):
        for says, code in (("STEER-IT 0.0.23", 0), ("STEER-IT 0.0.25rc1 x", 0), ("STEER-IT, run from its source folder, without a version", 0), ("STEER-IT 0.0.25", 1), ("", 0)):
            with self.subTest(says=says, code=code):
                self.installs(says, code)
                self.assertEqual(self.line(), "")

    def test_no_line_when_no_program_is_installed_or_the_own_version_is_not_known(self):
        self.assertEqual(self.line(), "")
        self.installs("STEER-IT 0.0.25")
        with mock.patch.object(version, "running", return_value=None):
            self.assertEqual(self.line(), "")
        self.assertEqual(self.times_asked(), 0)

    def test_an_answer_of_the_old_version_in_the_middle_of_an_install_is_asked_again(self):
        self.installs("STEER-IT 0.0.24")
        self.assertEqual(self.line(), "")
        python = self.bin / "python"
        python.write_text(python.read_text().replace("0.0.24", "0.0.25"))
        self.assertIn("0.0.25 is installed", self.line())

    def test_the_same_program_is_asked_a_few_times_and_not_for_ever(self):
        self.installs("STEER-IT 0.0.24")
        for _ in range(version_notice.ASKS_AT_MOST + 3):
            self.line()
        self.assertEqual(self.times_asked(), version_notice.ASKS_AT_MOST)

    def test_the_line_goes_when_the_older_version_is_installed_again(self):
        self.installs("STEER-IT 0.0.25")
        self.assertIn("0.0.25", self.line())
        self.installs("STEER-IT 0.0.24")
        self.assertEqual(self.line(), "")

    def test_a_program_that_does_not_answer_gives_no_line(self):
        self.installs("STEER-IT 0.0.25")
        with mock.patch.object(version_notice.subprocess, "run", side_effect=subprocess.TimeoutExpired("steer", 1)):
            self.assertEqual(self.line(), "")


if __name__ == "__main__":
    unittest.main()
