import os
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from steer_it import overload

Size = namedtuple("Size", "total used free")
CALM = {"load": (3.0, 3.0, 3.0), "available": 60, "disk": 40, "temporary": 10, "kind": "tmpfs"}


class Computer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.temporary = self.root / "a tmp"
        self.temporary.mkdir()
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state"), "TMPDIR": str(self.temporary)}),
            mock.patch.object(overload, "MEMORY", self.root / "meminfo"),
            mock.patch.object(overload, "MOUNTS", self.root / "mounts"),
            mock.patch.object(overload.os, "cpu_count", side_effect=lambda: self.cores),
            mock.patch.object(overload.os, "getloadavg", side_effect=lambda: self.load),
            mock.patch.object(overload.shutil, "disk_usage", side_effect=lambda place: self.sizes[Path(place)]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.set()

    def set(self, **changed):
        values = {**CALM, **changed}
        self.cores = 32
        self.load = values["load"]
        overload.MEMORY.write_text(f"MemTotal: 100 kB\nMemFree: 1 kB\nMemAvailable: {values['available']} kB\nHugePages_Total: 0\n")
        overload.MOUNTS.write_text(f"/dev/sda / ext4 rw 0 0\nx {str(self.temporary).replace(' ', chr(92) + '040')} {values['kind']} rw 0 0\ny {self.root}/other tmpfs rw 0 0\n")
        self.sizes = {Path("/work"): Size(100, 100 - values["disk"], values["disk"]), self.temporary: Size(100, values["temporary"], 100 - values["temporary"])}

    def line(self):
        return overload.line(Path("/work"))

    def test_a_calm_computer_gives_no_line(self):
        self.assertEqual(self.line(), "")
        self.assertEqual(overload.at_prompt("o1", Path("/work")), "")

    def test_a_load_needs_both_averages_over_their_limit(self):
        for load, seen in (((41.6, 24.1, 9.0), True), ((41.6, 24.0, 9.0), False), ((32.0, 30.0, 9.0), False), ((90.0, 10.0, 3.0), False), ((20.0, 40.0, 40.0), False)):
            with self.subTest(load):
                self.set(load=load)
                self.assertEqual("load" in self.line(), seen)
        self.set(load=(41.6, 24.1, 9.0))
        self.assertEqual(self.line(), "Computer: load 41.6 on 32 cores (limit 32), 24.1 over 5 minutes (limit 24)")

    def test_scarce_memory_and_disk_and_a_full_folder_in_memory_are_named_with_value_and_limit(self):
        self.set(available=9, disk=8, temporary=57)
        self.assertEqual(self.line(), "Computer: memory 9.0% free (limit 10%); disk 8.0% free (limit 10%); temporary folder in memory 57.0% full (limit 50%)")
        self.set(available=10, disk=10, temporary=50)
        self.assertEqual(self.line(), "")

    def test_a_temporary_folder_without_any_room_is_still_the_one_that_is_read(self):
        self.set(temporary=100)
        with mock.patch("tempfile._get_default_tempdir", return_value=str(self.root)), mock.patch("tempfile.tempdir", None):
            self.assertEqual(self.line(), "Computer: temporary folder in memory 100.0% full (limit 50%)")

    def test_a_variable_that_names_no_folder_is_skipped(self):
        self.set(temporary=98)
        with mock.patch.dict(os.environ, {"TMPDIR": str(self.root / "gone"), "TEMP": str(self.temporary)}):
            self.assertEqual(self.line(), "Computer: temporary folder in memory 98.0% full (limit 50%)")

    def test_a_full_temporary_folder_on_a_disk_is_no_finding(self):
        self.set(temporary=57, kind="ext4")
        self.assertEqual(self.line(), "")

    def test_a_value_that_cannot_be_read_is_not_known_and_hides_no_other_finding(self):
        self.set(disk=8)
        overload.MEMORY.write_text("nothing here")
        overload.MOUNTS.unlink()
        self.assertEqual(self.line(), "Computer: disk 8.0% free (limit 10%); not known: memory, temporary folder")
        self.cores = None
        self.sizes[Path("/work")] = Size(0, 0, 0)
        self.assertEqual(self.line(), "Computer: not known: load, memory, disk, temporary folder")

    def test_a_session_hears_once_what_is_not_known_and_each_time_what_is_over(self):
        self.set(disk=8)
        overload.MEMORY.unlink()
        folder = Path("/work")
        self.assertEqual(overload.at_prompt("o1", folder), "Computer: disk 8.0% free (limit 10%); not known: memory")
        self.assertEqual(overload.at_prompt("o1", folder), "Computer: disk 8.0% free (limit 10%)")
        self.assertIn("not known: memory", overload.at_prompt("o2", folder))

    def test_a_state_folder_that_cannot_be_written_hides_no_finding(self):
        self.set(disk=2)
        overload.MEMORY.unlink()
        (self.root / "state").write_text("a file")
        for _ in range(2):
            self.assertEqual(overload.at_prompt("o1", Path("/work")), "Computer: disk 2.0% free (limit 10%); not known: memory")


if __name__ == "__main__":
    unittest.main()
