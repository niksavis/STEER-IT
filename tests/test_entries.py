import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from steer_it import entries, role_holder, seat
from steer_it.session import SourceError

GIVEN = {"tool": "claude", "role": "worker", "folder": "/work", "conversation": "c-1", "start": {"model": "m"}}
ENTER = "import sys; from steer_it import entries; entries.enter(sys.argv[1], int(sys.argv[2]), sys.stdin.readline().strip()); print('in', flush=True); sys.stdin.read()"
CUT = """
import os, signal, sys
from steer_it import entries
module, name, late = {"write": (entries.json, "dump", 0), "file": (entries.os, "fsync", 0), "before": (entries.os, "replace", 0), "after": (entries.os, "replace", 1)}[sys.argv[1]]
real = getattr(module, name)
def cut(*given, **more):
    if sys.argv[1] == "write":
        given[1].write('{"name": "W2", "num')
        given[1].flush()
    if late:
        real(*given, **more)
    os.kill(os.getpid(), signal.SIGKILL)
setattr(module, name, cut)
entries.again("W2")
"""
LEAVE = "from steer_it import entries; print(*entries.add('W2', tool='claude', role='worker', folder='/work', conversation='c-1'))"


class Entries(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        change = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        change.start()
        self.addCleanup(change.stop)

    def entered(self, ticket: entries.Ticket) -> tuple[subprocess.Popen, str]:
        child = subprocess.Popen([sys.executable, "-c", ENTER, ticket.name, str(ticket.number)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        child.stdin.write(f"{ticket.key}\n")
        child.stdin.flush()
        return child, child.stdout.readline().strip()

    def left(self) -> entries.Ticket:
        name, number, key = subprocess.run([sys.executable, "-c", LEAVE], capture_output=True, text=True, check=True).stdout.split()
        return entries.Ticket(name, int(number), key)

    def kept(self, name: str = "W2") -> dict:
        found = entries.read(name)
        assert found is not None
        return found

    def ends(self, child: subprocess.Popen) -> None:
        child.kill()
        child.wait()

    def test_the_entry_stands_before_the_start_and_holds_no_process(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        entry = self.kept()
        self.assertEqual({**GIVEN, "name": "W2", "number": 1, "open": True, "process": None}, {name: entry[name] for name in (*GIVEN, "name", "number", "open", "process")})
        self.assertEqual(entries.STARTS, entries.state(entry))
        self.assertNotIn(ticket.key, entries.place("W2").read_text(encoding="utf-8"))
        self.assertEqual(0o600, entries.place("W2").stat().st_mode & 0o777)

    def test_the_started_process_enters_itself_and_is_then_known(self) -> None:
        child, said = self.entered(entries.add("W2", **GIVEN))
        self.assertEqual("in", said)
        began = seat.started(child.pid)
        assert began is not None
        entry = role_holder.who((child.pid, began))
        assert entry is not None
        self.assertEqual(("W2", "worker"), (entry["name"], entry["role"]))
        self.assertEqual(entries.RUNS, entries.state(entry))
        self.ends(child)
        self.assertIsNone(role_holder.who((child.pid, began)))
        self.assertEqual(entries.ENDED, entries.state(self.kept()))

    def test_a_process_enters_only_once_and_only_with_its_own_ticket(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        for wrong in (ticket._replace(key="0" * 32), ticket._replace(number=2), ticket._replace(name="W3")):
            with self.subTest(wrong=wrong), self.assertRaises(SourceError):
                entries.enter(*wrong)
        self.assertEqual(entries.STARTS, entries.state(self.kept()))
        child, _ = self.entered(ticket)
        with self.assertRaises(SourceError):
            entries.enter(*ticket)
        self.assertEqual(child.pid, self.kept()["process"]["pid"])

    def test_an_entry_with_a_process_lets_nobody_in_whatever_key_it_holds(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        filled = {**self.kept(), "process": {"pid": os.getpid(), "began": 1, "boot": "earlier"}}
        entries.place("W2").write_text(json.dumps(filled), encoding="utf-8")
        with self.assertRaises(SourceError):
            entries.enter(*ticket)
        self.assertEqual(filled, self.kept())

    def test_a_closed_entry_lets_nobody_in(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        entries.give_up(ticket)
        entries.close("W2", 1)
        with self.assertRaises(SourceError):
            entries.enter(*ticket)
        self.assertEqual(entries.CLOSED, entries.state(self.kept()))

    def test_a_name_a_variable_and_a_stranger_prove_nothing(self) -> None:
        child, _ = self.entered(entries.add("Orchestrator", **{**GIVEN, "role": "orchestrator"}))
        own = seat.started(os.getpid())
        assert own is not None
        with mock.patch.dict(os.environ, {"BASICLY_TRACKER_SESSION": "Orchestrator"}):
            self.assertIsNone(role_holder.who((os.getpid(), own)))
        self.assertIsNone(role_holder.who((child.pid, own)))

    def test_a_process_of_an_earlier_boot_is_not_the_same(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        entry = self.kept()
        entry["process"]["boot"] = "earlier"
        entries.place("W2").write_text(json.dumps(entry), encoding="utf-8")
        self.assertEqual(entries.ENDED, entries.state(self.kept()))
        self.assertIsNone(role_holder.who((child.pid, entry["process"]["began"])))

    def test_two_entries_for_one_process_answer_nobody(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        entry = self.kept()
        entries.place("W3").write_text(json.dumps({**entry, "name": "W3", "role": "orchestrator"}), encoding="utf-8")
        self.assertIsNone(role_holder.who((child.pid, entry["process"]["began"])))

    def test_a_killed_starter_leaves_an_entry_that_opens_once(self) -> None:
        first = self.left()
        self.assertEqual(entries.ENDED, entries.state(self.kept()))
        second = entries.again("W2")
        self.assertEqual(2, second.number)
        self.assertEqual("c-1", self.kept()["conversation"])
        with self.assertRaises(SourceError):
            entries.enter(*first)
        with self.assertRaises(SourceError):
            entries.again("W2")
        self.assertEqual("in", self.entered(second)[1])

    def test_a_late_process_and_a_new_start_do_not_both_win(self) -> None:
        child, said = self.entered(self.left())
        self.assertEqual("in", said)
        with self.assertRaises(SourceError):
            entries.again("W2")
        self.ends(child)
        self.assertEqual(2, entries.again("W2").number)

    def test_an_open_name_is_not_given_to_another_session(self) -> None:
        self.left()
        with self.assertRaises(SourceError):
            entries.add("W2", **GIVEN)
        with self.assertRaises(SourceError):
            entries.again("W3")

    def test_a_running_session_is_not_closed(self) -> None:
        self.entered(entries.add("W2", **GIVEN))
        with self.assertRaises(SourceError):
            entries.close("W2", 1)
        self.assertTrue(self.kept()["open"])

    def test_a_new_session_takes_a_closed_name_without_its_old_values(self) -> None:
        self.left()
        entries.close("W2", 1)
        self.assertEqual(2, entries.add("W2", tool="codex", role=None, folder="/other").number)
        entry = self.kept()
        self.assertEqual(("codex", None, None, None), (entry["tool"], entry["role"], entry["conversation"], entry["start"]))

    def test_a_damaged_entry_starts_nothing_and_is_named(self) -> None:
        self.left()
        place = entries.place("W2")
        good = json.loads(place.read_text(encoding="utf-8"))
        damaged = ["", "[]", "{", *(json.dumps({**good, **wrong}) for wrong in ({"number": True}, {"number": 0}, {"open": 1}, {"process": {}}, {"process": {"pid": 7}}, {"starter": 3}, {"name": "W9"}, {"role": 4}))]
        for text in (*damaged, json.dumps({name: value for name, value in good.items() if name != "process"})):
            with self.subTest(text=text[:40]):
                place.write_text(text, encoding="utf-8")
                for start in (lambda: entries.again("W2"), lambda: entries.add("W2", **GIVEN), lambda: entries.enter("W2", 1, "k")):
                    with self.assertRaises(SourceError) as refused:
                        start()
                    self.assertIn(str(place), str(refused.exception))
                self.assertEqual(text, place.read_text(encoding="utf-8"))
                found, wrong = entries.every()
                self.assertEqual(([], 1), (found, len(wrong)))

    def test_a_broken_link_and_deep_nesting_start_nothing_and_are_named(self) -> None:
        entries.add("W3", **GIVEN)
        file = entries.place("W2")
        kept = json.dumps({**self.kept("W3"), "name": "W2", "key": chr(233) * 64})
        for number, damage in enumerate((lambda: file.symlink_to(file.with_name("away")), lambda: file.write_text("[" * 200_000), lambda: file.write_text(kept))):
            damage()
            with self.subTest(number=number):
                with self.assertRaisesRegex(SourceError, "W2.json"):
                    entries.add("W2", **GIVEN)
                with self.assertRaisesRegex(SourceError, "W2.json"):
                    entries.enter("W2", 1, "0" * 32)
                found, wrong = entries.every()
                self.assertEqual((["W3"], 1), ([entry["name"] for entry in found], len(wrong)))
            file.unlink()

    def test_a_kill_in_the_middle_of_a_write_damages_no_entry(self) -> None:
        self.left()
        number = 1
        for moment in ("write", "file", "before", "after"):
            with self.subTest(moment):
                ended = subprocess.run([sys.executable, "-c", CUT, moment], capture_output=True, text=True)
                self.assertEqual(-signal.SIGKILL, ended.returncode, ended.stderr)
                number += moment == "after"
                found, wrong = entries.every()
                self.assertEqual(([("W2", number)], []), ([(entry["name"], entry["number"]) for entry in found], wrong))
        self.assertEqual(number + 1, entries.again("W2").number)

    def test_the_data_is_on_the_disk_before_the_name_and_the_name_before_the_answer(self) -> None:
        self.left()
        steps, synced, moved = [], os.fsync, os.replace
        with (
            mock.patch.object(entries.os, "fsync", side_effect=lambda handle: (steps.append("folder" if stat.S_ISDIR(os.fstat(handle).st_mode) else "file"), synced(handle))),
            mock.patch.object(entries.os, "replace", side_effect=lambda *given: (steps.append("name"), moved(*given))),
        ):
            entries.again("W2")
        self.assertEqual(["file", "name", "folder"], steps)

    def test_only_a_damaged_file_goes_aside_and_it_is_kept(self) -> None:
        entries.add("W3", **GIVEN)
        for name in ("W2", "odd name"):
            file = entries.folder() / f"{name}.json"
            file.write_text("{", encoding="utf-8")
            with self.subTest(name):
                with self.assertRaisesRegex(SourceError, f"steer set-aside '?{name}'?$"):
                    entries.sound_for("overseer")
                entries.sound_for("worker")
                self.assertEqual("{", entries.set_aside(name).read_text(encoding="utf-8"))
                self.assertFalse(file.exists())
                entries.sound_for("overseer")
        for name in ("W3", "W2", "../sessions/W3"):
            with self.subTest(name), self.assertRaises((SourceError, ValueError)):
                entries.set_aside(name)
        self.assertEqual(["W3"], [entry["name"] for entry in entries.every()[0]])

    def test_a_process_that_cannot_read_itself_does_not_enter(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        with mock.patch.object(seat, "started", return_value=None), self.assertRaisesRegex(SourceError, "nothing starts here"):
            entries.enter(*ticket)
        self.assertIsNone(self.kept()["process"])
        self.assertIsNotNone(entries.enter(*ticket)["process"])

    def test_a_folder_with_a_name_that_is_no_text_is_kept(self) -> None:
        folder = os.fsdecode(bytes([47, 119, 255]))
        entries.add("W2", **{**GIVEN, "folder": folder})
        self.assertEqual(folder, self.kept()["folder"])

    def test_unknown_fields_stay(self) -> None:
        self.left()
        place = entries.place("W2")
        place.write_text(json.dumps({**json.loads(place.read_text(encoding="utf-8")), "goals": [1]}), encoding="utf-8")
        ticket = entries.again("W2", tab="t-1")
        self.entered(ticket)
        entry = self.kept()
        self.assertEqual(([1], "t-1"), (entry["goals"], entry["tab"]))

    def test_a_name_cannot_leave_the_folder(self) -> None:
        for name in ("../seat", "a/b", ".hidden", ""):
            with self.subTest(name=name), self.assertRaises(SourceError):
                entries.add(name, **GIVEN)


if __name__ == "__main__":
    unittest.main()
