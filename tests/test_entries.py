import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, entries, role_holder, seat
from steer_it.session import SourceError

GIVEN = {"tool": "claude", "role": "worker", "folder": "/work", "conversation": "c-1", "start": {"model": "m"}}
ENTER = "import sys; from steer_it import entries; entries.enter(sys.argv[1], int(sys.argv[2]), sys.stdin.readline().strip()); print('in', flush=True); sys.stdin.read()"
KILLED = "import os, sys; from steer_it import entries; step, after = sys.argv[1], sys.argv[2] == 'after'; real = getattr(os, step); setattr(os, step, lambda *given: (after and real(*given), os.kill(os.getpid(), 9))); entries.again('W2')"
ASKED = "import sys; from steer_it import role_holder; print(role_holder.who((int(sys.argv[1]), int(sys.argv[2]))))"
THREAD_STAYS = "import ctypes, sys, threading; from steer_it import entries; entries.enter(sys.argv[1], int(sys.argv[2]), sys.argv[3]); threading.Thread(target=lambda: (print('in', flush=True), sys.stdin.read())).start(); ctypes.CDLL(None).pthread_exit(None)"
FIRST_FORM = b'{"conversation": "c-1", "folder": "/work", "key": null, "name": "W2", "number": 3, "open": true, "parent": null, "process": null, "role": "worker", "start": {"model": "m"}, "starter": null, "tab": null, "tool": "claude"}'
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
        said = child.stdout.readline().strip()
        if said:
            entries.saw(ticket)
        return child, said

    def left(self) -> entries.Ticket:
        name, number, key = subprocess.run([sys.executable, "-c", LEAVE], capture_output=True, text=True, check=True).stdout.split()
        return entries.Ticket(name, int(number), key)

    def kept(self, name: str = "W2") -> dict:
        found = entries.read(name)
        assert found is not None
        return found

    def sealed(self, text: bytes, name: str = "W2") -> bytes:
        content = hashlib.sha256(text).hexdigest().encode() + b"\n" + text
        entries.place(name).write_bytes(content)
        return content

    def refused(self, content: bytes | None = None) -> None:
        place = entries.place("W2")
        for start in (lambda: entries.again("W2"), lambda: entries.add("W2", **GIVEN), lambda: entries.enter("W2", 1, "k"), lambda: entries.close("W2", 1), lambda: entries.give_up(entries.Ticket("W2", 1, "k"))):
            with self.assertRaises(SourceError) as wrong:
                start()
            self.assertIn(str(place), str(wrong.exception))
        if content is not None:
            self.assertEqual(content, place.read_bytes())
        self.assertEqual([str(place) in str(error) for error in entries.every()[1]], [True])
        self.assertNotIn("W2", [entry["name"] for entry in entries.every()[0]])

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
        self.sealed(json.dumps(filled).encode())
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
        self.sealed(json.dumps(entry).encode())
        self.assertEqual(entries.ENDED, entries.state(self.kept()))
        self.assertIsNone(role_holder.who((child.pid, entry["process"]["began"])))

    def test_who_asks_changes_no_answer(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        entry = self.kept()
        program = os.fsencode(os.environ["XDG_STATE_HOME"]) + b"/a\xff"
        os.symlink(sys.executable, program)
        asked = [program, "-c", ASKED, str(child.pid), str(entry["process"]["began"])]
        sound = subprocess.run(asked, capture_output=True, text=True)
        self.assertIn("'name': 'W2'", sound.stdout, sound.stderr)
        for other in ({"boot": "earlier"}, {"began": 1}):
            with self.subTest(other):
                self.sealed(json.dumps({**entry, "process": entry["process"] | other}).encode())
                self.assertEqual("None", subprocess.run(asked, capture_output=True, text=True).stdout.strip())

    def test_a_process_holds_its_role_only_when_its_conversation_was_seen(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        entry = self.kept()
        process = (child.pid, entry["process"]["began"])
        without = {name: value for name, value in entry.items() if name != "unseen"}
        shown = lambda session: mock.patch.object(claude, "_entries", return_value=[{"pid": child.pid, "sessionId": session}])
        self.assertIs(entry["unseen"], False)
        with shown("c-2"):
            self.assertIsNotNone(role_holder.who(process))
        for kept in ({**entry, "unseen": True}, without):
            self.sealed(json.dumps(kept).encode())
            for found, held in ((shown("c-1"), True), (shown("c-2"), False), (mock.patch.object(claude, "_entries", return_value=[]), False), (mock.patch.object(claude, "_entries", side_effect=SourceError("no")), False), (mock.patch.object(claude, "_entries", side_effect=PermissionError()), False)):
                with self.subTest(unseen=kept.get("unseen"), held=held), found:
                    self.assertEqual(role_holder.who(process) is not None, held)
        for conversation in (None, ""):
            self.sealed(json.dumps({**without, "conversation": conversation}).encode())
            with mock.patch.object(claude, "_entries", return_value=[{"pid": child.pid}, {"pid": child.pid, "sessionId": ""}]):
                self.assertIsNone(role_holder.who(process))

    def test_two_entries_for_one_process_answer_nobody(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        entry = self.kept()
        self.sealed(json.dumps({**entry, "name": "W3", "role": "orchestrator"}).encode(), "W3")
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

    def test_each_changed_byte_is_damage(self) -> None:
        self.left()
        place = entries.place("W2")
        good = place.read_bytes()
        for at in range(len(good)):
            for content in (good[:at], good[:at] + bytes([good[at] ^ 1]) + good[at + 1 :]):
                place.write_bytes(content)
                with self.assertRaisesRegex(SourceError, "W2.json"):
                    entries.read("W2")
        for content in (b"", good + b" ", good + b"\n", good.replace(b'"open": true', b'"open": false'), good.partition(b"\n")[2]):
            with self.subTest(content=content[:80]):
                place.write_bytes(content)
                self.refused(content)
        place.write_bytes(good)
        self.assertEqual(2, entries.again("W2").number)

    def test_a_sealed_entry_that_cannot_be_used_is_damage(self) -> None:
        self.left()
        entry = self.kept()
        missing = [{name: value for name, value in entry.items() if name != gone} for gone in entry if gone != "unseen"]
        wrong = [{**entry, **change} for change in ({"number": True}, {"number": 0}, {"open": 1}, {"unseen": 0}, {"unseen": None}, {"process": {}}, {"process": {"pid": 7}}, {"starter": 3}, {"name": "W9"}, {"role": 4}, {"key": chr(233)})]
        deep = [json.dumps(entry)[:-1].encode() + b', "more": ' + b"[" * depth + b"]" * depth + b"}" for depth in (200_000,)]
        texts = [b"", b"[]", b"{", b"\xff", json.dumps(entry)[:-1].encode() + b', "more": ' + b"9" * 5000 + b"}", *deep, *(json.dumps(each).encode() for each in (*missing, *wrong))]
        for text in texts:
            with self.subTest(text=text[-80:]):
                self.refused(self.sealed(text))

    def test_a_deep_or_long_value_ends_in_a_message_at_each_depth(self) -> None:
        self.left()
        entry = json.dumps(self.kept())[:-1].encode()
        for depth in (500, 1000, 3000, 8000, 50_000, 100_000):
            self.sealed(entry + b', "more": ' + b"[" * depth + b"]" * depth + b"}")
            with self.subTest(depth=depth):
                try:
                    entries.again("W2")
                except SourceError as error:
                    self.assertIn(str(entries.place("W2")), str(error))

    def test_what_is_no_file_is_damage_and_nothing_waits_for_it(self) -> None:
        entries.add("W3", **GIVEN)
        place = entries.place("W2")
        for make, away in ((lambda: place.symlink_to(place.with_name("away")), place.unlink), (lambda: os.mkfifo(place), place.unlink), (place.mkdir, place.rmdir), (lambda: place.write_bytes(b"0" * 2_000_000), place.unlink), (lambda: place.touch(0), place.unlink)):
            make()
            self.refused()
            self.assertEqual(["W3"], [entry["name"] for entry in entries.every()[0]])
            away()

    def test_a_list_that_cannot_be_read_is_not_an_empty_list(self) -> None:
        self.assertEqual(([], []), entries.every())
        entries.add("W2", **GIVEN)
        folder = entries.folder()
        folder.chmod(0)
        try:
            unread = entries.every()
        finally:
            folder.chmod(0o700)
        self.assertEqual([], unread[0])
        self.assertIn(str(folder), str(unread[1][0]))
        folder.rename(folder.with_name("before"))
        for link in (folder, folder.parent):
            link.symlink_to(folder.with_name("away"))
            with self.subTest(link=link.name):
                self.assertIn(str(folder), str(entries.every()[1][0]))
                for start in (lambda: entries.add("W2", **GIVEN), lambda: entries.again("W2")):
                    with self.assertRaisesRegex(SourceError, "network"):
                        start()
            link.unlink()
            if link == folder:
                folder.parent.rename(folder.parent.with_name("elsewhere"))

    def test_a_file_that_is_no_entry_is_named(self) -> None:
        entries.add("W2", **GIVEN)
        for name in ("two words.json", "a\x1bb.json"):
            (entries.folder() / name).write_text("{}", encoding="utf-8")
        found, wrong = entries.every()
        self.assertEqual(["W2"], [entry["name"] for entry in found])
        self.assertEqual(2, len(wrong))
        self.assertTrue(all(str(error).isprintable() for error in wrong))
        self.assertIn("two words.json", str(wrong[1]))

    def test_an_entry_of_the_first_form_stays_readable(self) -> None:
        entries.add("W3", **GIVEN)
        self.sealed(FIRST_FORM)
        self.assertEqual(json.loads(FIRST_FORM), self.kept())
        self.assertEqual(4, entries.again("W2").number)

    def test_a_kill_at_each_step_of_a_write_leaves_a_whole_entry(self) -> None:
        for step, after, number in (("fsync", "before", 1), ("fsync", "after", 1), ("replace", "before", 1), ("replace", "after", 2)):
            with self.subTest(step=step, after=after):
                entries.place("W2").unlink(missing_ok=True)
                self.left()
                killed = subprocess.run([sys.executable, "-c", KILLED, step, after], capture_output=True, timeout=30, check=False)
                self.assertEqual(-signal.SIGKILL, killed.returncode)
                self.assertEqual(number, self.kept()["number"])
                self.assertEqual([], entries.every()[1])
                self.assertEqual(number + 1, entries.again("W2").number)

    def test_a_value_that_cannot_be_kept_ends_in_a_message_and_the_entry_stays(self) -> None:
        self.left()
        content = entries.place("W2").read_bytes()
        deep: list = []
        for _ in range(200_000):
            deep = [deep]
        for value in (deep, {1, 2}, 10**5000, "x" * 2_000_000):
            with self.subTest(kind=type(value).__name__), self.assertRaisesRegex(SourceError, "W2"):
                entries.again("W2", start=value)
            self.assertEqual(content, entries.place("W2").read_bytes())

    def test_a_closed_entry_with_a_running_process_starts_nothing(self) -> None:
        self.entered(entries.add("W2", **GIVEN))
        content = self.sealed(json.dumps({**self.kept(), "open": False}).encode())
        with self.assertRaisesRegex(SourceError, "W2 runs already"):
            entries.add("W2", **GIVEN)
        self.assertEqual(content, entries.place("W2").read_bytes())

    def test_a_process_that_cannot_be_read_is_not_proved_gone(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        real = Path.read_bytes

        def closed(path: Path) -> bytes:
            if path == Path(f"/proc/{child.pid}/stat"):
                raise PermissionError(13, "no")
            return real(path)

        with mock.patch.object(Path, "read_bytes", closed):
            for start in (lambda: entries.close("W2", 1), lambda: entries.again("W2"), lambda: entries.add("W2", **GIVEN)):
                with self.assertRaisesRegex(SourceError, "cannot tell if W2 still runs"):
                    start()
            self.assertEqual(entries.UNKNOWN, entries.state(self.kept()))
        with mock.patch.object(seat, "started", return_value=None):
            with self.assertRaisesRegex(SourceError, "cannot tell if W2 still runs"):
                entries.close("W2", 1)
            self.assertIsNone(role_holder.who((child.pid, self.kept()["process"]["began"])))
        self.assertTrue(self.kept()["open"])
        self.ends(child)
        entries.close("W2", 1)
        self.assertEqual(entries.CLOSED, entries.state(self.kept()))

    def test_a_starter_that_cannot_be_read_is_not_proved_gone(self) -> None:
        self.left()
        with mock.patch.object(seat, "started", return_value=None), mock.patch.object(seat, "gone", return_value=False):
            self.assertEqual(entries.UNKNOWN, entries.state(self.kept()))
            with self.assertRaisesRegex(SourceError, "cannot tell if W2 still runs"):
                entries.again("W2")
        self.assertEqual(2, entries.again("W2").number)

    def test_a_start_of_the_computer_that_cannot_be_read_proves_no_end(self) -> None:
        child, _ = self.entered(entries.add("W2", **GIVEN))
        file = Path(os.environ["XDG_STATE_HOME"]) / "boot"
        for content in (b"", b"\xff\xfe", None):
            with self.subTest(content), mock.patch.object(entries, "BOOT", file):
                file.unlink(missing_ok=True) if content is None else file.write_bytes(content)
                self.assertEqual(entries.UNKNOWN, entries.state(self.kept()))
                with self.assertRaisesRegex(SourceError, "cannot tell if W2 still runs"):
                    entries.again("W2")
                with self.assertRaisesRegex(SourceError, "cannot tell this start of the computer from an earlier one"):
                    role_holder.who((child.pid, self.kept()["process"]["began"]))
        self.assertEqual(entries.RUNS, entries.state(self.kept()))

    def test_a_starter_that_cannot_read_itself_starts_nothing(self) -> None:
        entries.close("W2", self.left().number)
        content = entries.place("W2").read_bytes()
        with mock.patch.object(seat, "started", return_value=None), self.assertRaisesRegex(SourceError, "nothing starts here"):
            entries.add("W2", **GIVEN)
        self.assertEqual(content, entries.place("W2").read_bytes())

    def test_a_process_whose_first_thread_ended_still_runs(self) -> None:
        ticket = entries.add("W2", **GIVEN)
        child = subprocess.Popen([sys.executable, "-c", THREAD_STAYS, ticket.name, str(ticket.number), ticket.key], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        self.assertEqual("in", child.stdout.readline().strip())
        until = time.monotonic() + 20
        while (ended := Path(f"/proc/{child.pid}/stat").read_bytes().rpartition(b")")[2].split()[0]) != b"Z" and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(b"Z", ended)
        with self.assertRaisesRegex(SourceError, "W2 runs already"):
            entries.close("W2", 1)
        child.stdin.close()
        while entries.state(self.kept()) == entries.RUNS and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(entries.ENDED, entries.state(self.kept()))

    def test_a_save_that_fails_leaves_no_new_entry(self) -> None:
        entries.close("W2", self.left().number)
        content = entries.place("W2").read_bytes()
        entries.folder().chmod(0o300)
        try:
            with self.assertRaisesRegex(SourceError, "cannot save"):
                entries.add("W2", **GIVEN)
        finally:
            entries.folder().chmod(0o700)
        self.assertEqual(content, entries.place("W2").read_bytes())
        self.assertEqual(["W2.json"], [each.name for each in entries.folder().iterdir()])

    def test_a_folder_in_the_place_of_an_entry_keeps_no_handle_open(self) -> None:
        entries.add("W2", **GIVEN)
        (entries.folder() / "W3.json").mkdir()
        before = len(os.listdir("/proc/self/fd"))
        for _ in range(5):
            self.assertEqual((["W2"], 1), ([entry["name"] for entry in entries.every()[0]], len(entries.every()[1])))
        self.assertEqual(before, len(os.listdir("/proc/self/fd")))

    def test_a_key_that_is_no_text_is_a_wrong_key(self) -> None:
        name, number, _ = entries.add("W2", **GIVEN)
        with self.assertRaisesRegex(SourceError, "nothing starts here"):
            entries.enter(name, number, chr(0xD800))

    def test_a_process_is_in_one_entry_only(self) -> None:
        entries.enter(*entries.add("W2", **GIVEN))
        with self.assertRaisesRegex(SourceError, "W2"):
            entries.enter(*entries.add("W3", **GIVEN))
        self.assertIsNone(self.kept("W3")["process"])

    def test_each_new_folder_is_closed_to_others(self) -> None:
        before = os.umask(0o002)
        self.addCleanup(os.umask, before)
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": f"{os.environ['XDG_STATE_HOME']}/new/state"}):
            entries.add("W2", **GIVEN)
            made = [entries.folder(), *list(entries.folder().parents)[:4]]
            self.assertEqual([0o700] * 5, [each.stat().st_mode & 0o777 for each in made])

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
        self.sealed(json.dumps({**self.kept(), "goals": [1]}).encode())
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
