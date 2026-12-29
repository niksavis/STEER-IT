import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import other_list
from tests.test_engine import wait_until

IDENTITY = "4d3c2b1a-0000-4000-8000-000000000000"
SERVICE = """
import json, os, socket, sys, time
from pathlib import Path
folder = Path(sys.argv[1])
log = (folder / "daemon.log").open("a")
(folder / "daemon.lock").write_text(json.dumps({"pid": os.getpid() + int(sys.argv[3])}))
listens = socket.socket(socket.AF_UNIX)
listens.bind(sys.argv[2])
listens.listen()
held = []
while True:
    held.append(listens.accept())
"""
ASKS = """
import socket
asks = socket.socket(socket.AF_UNIX)
asks.connect({place!r})
"""


@contextlib.contextmanager
def program(*words, **options):
    with subprocess.Popen(words, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, **options) as running:
        try:
            yield running
        finally:
            running.kill()


@contextlib.contextmanager
def service(folder, place, wrong=0, walls=()):
    place.parent.mkdir(parents=True)
    with program(*walls, sys.executable, "-c", SERVICE, str(folder), str(place), str(wrong)) as running:
        wait_until(place.exists, "the service")
        yield running


def connects(pid):
    try:
        return other_list._service(pid)
    except ValueError:
        return 0


class OtherList(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.root = Path(made.name).resolve()
        self.ours, self.other = self.root / "ours", self.root / "other"
        for folder in (self.ours, self.other):
            for part in ("jobs", "sessions", "projects/work"):
                (folder / part).mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.ours)})
        patch.start()
        self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def window(self, *places):
        ready = self.root / "ready"
        ready.unlink(missing_ok=True)
        code = "held = []\n" + "".join(ASKS.format(place=str(place)) + "held.append(asks)\n" for place in places)
        with program(sys.executable, "-c", f"{code}open({str(ready)!r}, 'w').close()\nimport time\ntime.sleep(60)") as running:
            wait_until(ready.exists, "the window")
            yield running.pid

    def answer(self, folder, **options):
        place = Path(tempfile.mkdtemp(dir=self.root), "run", "control.sock")
        with service(folder, place, **options), self.window(place) as window:
            return other_list.proven(window, IDENTITY)

    def test_a_window_at_the_service_of_another_folder_has_another_list(self):
        self.assertTrue(self.answer(self.other))

    def test_a_window_at_our_service_has_our_list_also_by_another_path(self):
        link = self.root / "link"
        link.symlink_to(self.ours)
        for folder in (self.ours, link):
            with self.subTest(folder.name):
                self.assertFalse(self.answer(folder))

    def test_a_folder_that_shares_a_part_of_our_list_is_not_another_list(self):
        for part in ("jobs", "sessions", "projects"):
            with self.subTest(part):
                shutil.rmtree(self.other / part)
                (self.other / part).symlink_to(self.ours / part)
                self.assertFalse(self.answer(self.other))
                (self.other / part).unlink()
                (self.other / part).mkdir()

    def test_a_folder_that_holds_the_session_is_not_another_list(self):
        job, conversation = self.other / "jobs" / IDENTITY[:8], self.other / "projects" / "work" / f"{IDENTITY}.jsonl"
        job.mkdir()
        self.assertFalse(self.answer(self.other))
        job.rmdir()
        conversation.touch()
        self.assertFalse(self.answer(self.other))
        conversation.unlink()
        self.assertTrue(self.answer(self.other))

    def test_a_service_that_its_lock_does_not_name_proves_nothing(self):
        self.assertFalse(self.answer(self.other, wrong=1))

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_service_that_sees_other_folders_than_steer_it_proves_nothing(self):
        self.assertFalse(self.answer(self.other, walls=("bwrap", "--die-with-parent", "--bind", "/", "/", "--dev-bind", "/dev", "/dev")))

    def test_a_window_with_no_service_or_with_two_proves_nothing(self):
        third = self.root / "third"
        third.mkdir()
        first, second = self.root / "1" / "control.sock", self.root / "2" / "control.sock"
        with service(self.other, first), service(third, second):
            for places, proven in (((), False), ((first,), True), ((first, second), False)):
                with self.subTest(count=len(places)), self.window(*places) as window:
                    self.assertEqual(other_list.proven(window, IDENTITY), proven)
        self.assertFalse(other_list.proven(window, IDENTITY))

    def test_a_computer_without_ss_or_with_an_error_of_it_proves_nothing(self):
        with service(self.other, self.root / "1" / "control.sock"), self.window(self.root / "1" / "control.sock") as window:
            self.assertTrue(other_list.proven(window, IDENTITY))
            for words in (("no-such-program",), ("false",), ("echo", "u_str"), ("sleep", "5")):
                with self.subTest(words), mock.patch.object(other_list, "CONNECTED", words), mock.patch.object(other_list, "WAITS", 0.2):
                    self.assertFalse(other_list.proven(window, IDENTITY))

    def test_a_folder_that_steer_it_cannot_list_proves_nothing(self):
        for part in ("jobs", "projects", "projects/work"):
            with self.subTest(part=part):
                place = self.other / part
                place.chmod(0)
                self.assertFalse(self.answer(self.other))
                place.chmod(0o700)
                self.assertTrue(self.answer(self.other))

    def test_it_reads_no_environment_and_no_settings_file(self):
        moves = json.dumps({"env": {"CLAUDE_CONFIG_DIR": str(self.ours)}})
        for name in ("settings.json", ".claude.json"):
            (self.other / name).write_text(moves)
            (self.other / name).chmod(0)
        self.assertTrue(self.answer(self.other))
