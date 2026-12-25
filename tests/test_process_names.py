import os
import pty
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import caller, engine, idle, lifecycle, move, processes, seat, seen


class ProcessNames(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        program = os.fsencode(folder.name) + b"/a\xff"
        os.symlink(sys.executable, program)
        self.pid, terminal = pty.fork()
        if not self.pid:
            os.execv(program, [program, "-c", "input()", b"\xff"])
        self.addCleanup(os.close, terminal)
        self.addCleanup(os.waitpid, self.pid, 0)
        self.addCleanup(os.kill, self.pid, 9)
        until = time.monotonic() + 10
        while b"(a\xff)" not in self.stat() or not Path(f"/proc/{self.pid}/cmdline").read_bytes():
            self.assertLess(time.monotonic(), until, "the process did not show its name")
            time.sleep(0.001)
        self.began = int(self.stat().rpartition(b")")[2].split()[19])

    def stat(self) -> bytes:
        return Path(f"/proc/{self.pid}/stat").read_bytes()

    def test_a_process_whose_name_is_no_text_is_known_like_each_other(self) -> None:
        self.enterContext(mock.patch.object(seat, "installed_as", return_value="claude"))
        self.enterContext(mock.patch.object(seen, "_vendor", return_value="claude"))
        for asked, answer in {
            "leader": (lambda: caller._leader_at_a_terminal(self.pid), self.pid),
            "ancestors": (lambda: lifecycle.ancestors(self.pid)[:1], [os.getpid()]),
            "booked": (lambda: lifecycle._started(self.pid) is not None, True),
            "start": (lambda: seat.started(self.pid), self.began),
            "claude": (lambda: seat.claude_process(self.pid), {"pid": self.pid, "pid_start": self.began}),
            "tool": (lambda: seen.vendor_process(self.pid), (self.pid, self.began, "claude")),
            "engine": (lambda: engine._process(self.pid), f"{self.pid}:{self.began}"),
            "words": (lambda: idle._words(self.pid)[1:], ["-c", "input()", os.fsdecode(b"\xff")]),
            "move": (lambda: move._began(self.pid), str(self.began)),
            "every": (lambda: processes.every()[self.pid].parent, os.getpid()),
        }.items():
            with self.subTest(asked):
                self.assertEqual(answer[0](), answer[1])


if __name__ == "__main__":
    unittest.main()
