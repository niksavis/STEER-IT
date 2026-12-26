import json
import os
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from steer_it import claude, entries, half_way, kept_tabs, role, role_holder, seat, seen
from steer_it.session import SourceError, state_folder


def hidden(pid: int) -> mock._patch:
    place = Path(f"/proc/{pid}/stat")

    def closed(real):
        def read(path: Path, *given, **named):
            if path == place:
                raise FileNotFoundError(2, "no")
            return real(path, *given, **named)

        return read

    return mock.patch.multiple(Path, read_bytes=closed(Path.read_bytes), read_text=closed(Path.read_text))


class UnknownProcess(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}))
        state_folder().mkdir(parents=True)
        self.child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.child.wait)
        self.addCleanup(self.child.kill)
        self.process = [self.child.pid, seat.started(self.child.pid)]
        self.own = (os.getpid(), seat.started(os.getpid()))
        self.listed = [{"sessionId": "c-1", "pid": os.getpid()}]

    def ends(self) -> None:
        self.child.kill()
        self.child.wait()

    def keep(self, name: str, content: dict) -> Path:
        place = state_folder() / name
        place.parent.mkdir(exist_ok=True)
        place.write_text(json.dumps(content), encoding="utf-8")
        return place

    def in_seat(self, **noted) -> None:
        self.keep(seat.FILE, {"session": "c-1", "parent_session": "c-0", "host": seat.here(), "pid": self.process[0], "pid_start": self.process[1], "lease_until": (seat._now() + timedelta(minutes=9)).isoformat()} | noted)

    def test_one_question_has_three_answers(self) -> None:
        pid, began = self.process
        self.assertEqual((seat.runs(pid, began), seat.runs(pid, began + 1), seat.runs(pid, None)), (seat.RUNS, seat.ENDED, seat.UNKNOWN))
        with hidden(pid):
            self.assertEqual(seat.runs(pid, began), seat.UNKNOWN)
        self.child.kill()
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
        self.assertEqual(seat.runs(pid, began), seat.ENDED)
        self.child.wait()
        self.assertEqual((seat.runs(pid, began), seat.runs(pid, None), seat.runs(1 << 70, 1)), (seat.ENDED, seat.ENDED, seat.ENDED))

    def test_the_seat_stays_taken_and_gives_no_role(self) -> None:
        self.in_seat()
        self.keep(role_holder.OVERSEERS, {"c-1": [*self.own]})
        self.assertTrue(role_holder.holds(self.own, self.listed))
        with hidden(self.process[0]):
            self.assertTrue(seat.live(seat.read(), seat._now()))
            self.assertFalse(role_holder.holds(self.own, self.listed))
        for noted in ({"pid": None}, {"host": "another"}):
            self.in_seat(**noted)
            with self.subTest(noted):
                self.assertEqual(seat.holder(seat.read(), seat._now()), seat.UNKNOWN)
                self.assertFalse(role_holder.holds(self.own, self.listed))
        self.in_seat()
        self.ends()
        self.assertFalse(seat.live(seat.read(), seat._now()))

    def test_the_line_does_not_stop_for_a_parent_that_cannot_be_read(self) -> None:
        self.in_seat()
        parent = subprocess.Popen(["sleep", "60"])
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)
        with mock.patch.object(claude, "_entries", return_value=[{"sessionId": "c-0", "name": seat.PARENT, "pid": parent.pid}]):
            with hidden(parent.pid):
                self.assertEqual(seat.enforce(), "")
            parent.kill()
            parent.wait()
            self.assertIn("is not live", seat.enforce())

    def test_a_role_goes_to_no_other_process_of_the_conversation(self) -> None:
        self.keep(role_holder.FILE, {"id": "c-1", "process": self.process})
        with hidden(self.process[0]):
            self.assertFalse(role_holder.leads(self.own, self.listed))
        self.ends()
        self.assertTrue(role_holder.leads(self.own, self.listed))

    def test_a_new_overseer_removes_no_other_one(self) -> None:
        place = self.keep(role_holder.OVERSEERS, {"c-2": self.process})
        with hidden(self.process[0]):
            role_holder.begins("overseer", "c-1", os.getpid())
        self.assertEqual(seen.read(place), {"c-1": [*self.own], "c-2": self.process})
        self.ends()
        role_holder.begins("overseer", "c-1", os.getpid())
        self.assertEqual(seen.read(place), {"c-1": [*self.own]})

    def test_a_role_starts_nothing_while_its_last_start_cannot_be_read(self) -> None:
        for began in (self.process[1], None):
            place = self.keep(role.STARTING, {"pid": self.process[0], "pid_start": began})
            content = place.read_bytes()
            with self.subTest(began), hidden(self.process[0]), mock.patch.object(role, "_live", return_value=[]):
                with self.assertRaisesRegex(SourceError, "cannot tell if the last start in this role still goes on"), role.one_start("orchestrator"):
                    self.fail("a second Orchestrator started")
                with mock.patch.object(role, "_place_of", return_value=place), self.assertRaisesRegex(SourceError, "cannot tell"), role.kept(mock.Mock(pid=1)):
                    self.fail("the session restarted")
            self.assertEqual(place.read_bytes(), content)
        self.ends()
        with mock.patch.object(role, "_live", return_value=[]), role.one_start("orchestrator"):
            pass

    def test_the_note_of_a_restart_stays(self) -> None:
        place = self.keep(f"{half_way.FOLDER}/plum.json", half_way.note("c-1", "plum", "/work", [1, "1"]) | {"by": self.process})
        with hidden(self.process[0]):
            half_way.forget("c-1")
            self.assertEqual(half_way.waiting([]), [])
        self.assertTrue(place.exists())
        self.ends()
        half_way.forget("c-1")
        self.assertFalse(place.exists())

    def test_the_tabs_of_another_engine_are_left_alone(self) -> None:
        known = f"{entries.BOOT.read_text().strip()} {self.process[0]} {self.process[1]}"
        with hidden(self.process[0]):
            self.assertTrue(kept_tabs.lives(known))
        self.assertTrue(kept_tabs.lives(known))
        self.ends()
        self.assertFalse(kept_tabs.lives(known))


if __name__ == "__main__":
    unittest.main()
