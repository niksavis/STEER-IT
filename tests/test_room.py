import contextlib
import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

from steer_it import boxes, bring, bring_wait, control, entries, mail, pace, room, room_notice
from steer_it.session import SourceError
from tests.test_bring_wait import OWNER, Waits


class Held(Waits):
    def setUp(self) -> None:
        super().setUp()
        clean = mock.patch.dict(os.environ, {"BASICLY_USAGE_SNAPSHOT_DIR": ""})
        clean.start()
        self.addCleanup(clean.stop)
        for name, conversation in (("CHIEF", "oak"), ("W3", "elm")):
            self.listed(name, conversation)
        self.chief = "CHIEF"

    def listed(self, name: str, conversation: str, pid: int = 0) -> None:
        with mock.patch.object(entries, "process", return_value={"pid": pid or 9000 + len(name), "began": 1, "boot": "b"}):
            entries.enter(*entries.add(name, tool="claude", folder="/", conversation=conversation))

    def usage(self, percent: float, resets_in: float = 3600, read_ago: float = 0) -> None:
        now = time.time()
        window = {"used_percentage": percent, "resets_at": now + resets_in, "read_at": now - read_ago, "readings": [[now - read_ago, percent]]}
        pace.folder().mkdir(parents=True, exist_ok=True)
        (pace.folder() / "statusline.json").write_text(json.dumps({"format": pace.FORMAT, "version": pace.VERSION, "writer": "statusline", "windows": {"five_hour": window}}))

    def brought(self, sender: str = "CHIEF", receiver: str = "W3", most: int = 60) -> int:
        self.who, count = {"name": receiver, "number": 1}, 0
        while count < most:
            self.send(sender, receiver, mail.NOTE, f"rain {count}")
            code, said = self.event("Stop")
            if code != bring.WAKES:
                break
            self.turn(said)
            self.now += 1800
            count += 1
        return count

    @contextlib.contextmanager
    def later(self, seconds: float) -> Iterator[None]:
        at = time.time() + seconds
        with mock.patch.object(room.time, "time", return_value=at):
            yield


class Limit(Held):
    def test_messages_of_the_holder_arrive_until_the_number_and_then_the_normal_limit_holds(self) -> None:
        room.give("CHIEF", 8, 25)
        self.assertEqual(self.brought(), 25 + bring.MOST_FROM_ONE)
        self.assertEqual((room.read().used, room.read().ended(time.time())), (25, True))

    def test_messages_to_the_holder_use_the_same_room(self) -> None:
        room.give("CHIEF", 8, 25)
        self.assertEqual(self.brought("W3", "CHIEF"), 25 + bring.MOST_FROM_ONE)
        self.assertEqual(room.read().used, 25)

    def test_after_its_time_only_the_normal_limit_holds(self) -> None:
        room.give("CHIEF", 1, 200)
        with self.later(3601):
            self.assertEqual(self.brought(), bring.MOST_FROM_ONE)
        self.assertEqual(room.read().used, 0)

    def test_two_other_sessions_stop_at_the_normal_limit(self) -> None:
        self.listed("W4", "ash", 77)
        room.give("CHIEF", 8, 200)
        self.assertEqual(self.brought("W4"), bring.MOST_FROM_ONE)
        self.assertEqual(room.read().used, 0)

    def test_the_room_rests_from_98_percent_until_the_window_of_the_usage_ends(self) -> None:
        room.give("CHIEF", 8, 200)
        for percent, resets_in, read_ago, count in ((97.9, 3600, 0, 30), (98.0, 3600, 0, 0), (98.0, 3600, 3000, 0), (100.0, -1, 3000, 30)):
            with self.subTest(percent=percent, resets_in=resets_in, read_ago=read_ago):
                bring_wait._change(OWNER, lambda kept: kept.goes_on())
                self.take("W3")
                self.usage(percent, resets_in, read_ago)
                self.assertEqual(self.brought(most=30), count or bring.MOST_FROM_ONE)

    def test_without_a_reading_the_room_works_up_to_its_number(self) -> None:
        self.assertEqual(pace.five_hour(time.time()), (None, False))
        room.give("CHIEF", 8, 3)
        self.assertEqual(self.brought(), 3 + bring.MOST_FROM_ONE)

    def test_a_wake_that_brings_nothing_uses_nothing(self) -> None:
        room.give("CHIEF", 8, 200)
        self.send("CHIEF", "W3", mail.NOTE, "rain")
        self.who = {"name": "W3", "number": 1}
        with mock.patch.object(bring_wait.mail, "bring", return_value=([], [], [])):
            self.assertEqual(self.event("Stop")[0], 0)
        self.assertEqual(room.read().used, 0)

    def test_room_that_comes_later_wakes_the_waiting_program(self) -> None:
        self.assertEqual(self.brought(), bring.MOST_FROM_ONE)
        self.calls = [lambda: None] * 4 + [lambda: room.give("CHIEF", 8, 200)]
        before = self.now
        self.assertEqual(self.event("Stop")[0], bring.WAKES)
        self.assertLess(self.now - before, 5.0)


class File(Held):
    def test_only_a_listed_session_gets_a_room_of_a_known_size(self) -> None:
        for name, hours, messages in (("NOBODY", 8, 200), ("CHIEF", 0, 200), ("CHIEF", 25, 200), ("CHIEF", 8, 0), ("CHIEF", 8, 401)):
            with self.subTest(name=name, hours=hours, messages=messages), self.assertRaises(SourceError):
                room.give(name, hours, messages)
        self.assertIsNone(room.read())

    def test_a_new_room_takes_the_place_of_the_old_one(self) -> None:
        room.give("W3", 8, 200)
        room.give("CHIEF", 4, 100)
        self.assertEqual((room.read().holder, room.read().most), ("CHIEF", 100))
        self.assertFalse(room.end("W3"))
        self.assertTrue(room.end("CHIEF"))
        self.assertIsNone(room.read())

    def test_a_damaged_file_gives_no_room(self) -> None:
        room.give("CHIEF", 8, 200)
        good = json.loads(room.place().read_text())
        for text in ("", "[]", "{", json.dumps(good | {"most": 100000}), json.dumps(good | {"until": good["until"] + 10**6}), json.dumps(good | {"used": -5}), json.dumps(good | {"more": 1})):
            with self.subTest(text[:20]):
                room.place().write_text(text)
                self.assertIsNone(room.read())
                self.assertEqual(room.left("W3", "CHIEF"), 0)

    def test_the_room_goes_on_after_a_restart_and_not_with_another_session_of_the_name(self) -> None:
        room.give("CHIEF", 8, 200)
        with mock.patch.object(entries, "busy", return_value=""):
            entries.talks(entries.read("CHIEF"), "fir")
            self.assertEqual(room.left("W3", "CHIEF"), 200)
            entries.again("CHIEF", conversation="fir")
            self.assertEqual(room.left("W3", "CHIEF"), 200)
            entries.close("CHIEF", 2)
            self.assertEqual(room.left("W3", "CHIEF"), 0)
            self.listed("CHIEF", "ash")
        self.assertEqual(room.left("W3", "CHIEF"), 0)

    def test_an_entry_of_an_older_version_keeps_its_room_over_a_restart(self) -> None:
        old = entries.read("CHIEF")
        del old["line"]
        entries._write(old)
        room.give("CHIEF", 8, 200)
        with mock.patch.object(entries, "busy", return_value=""):
            entries.put_back(entries.again("CHIEF"), old)
            entries.again("CHIEF", conversation="fir")
        self.assertEqual((entries.read("CHIEF")["number"], room.left("W3", "CHIEF")), (3, 200))

    def test_a_name_that_was_set_aside_gives_its_room_to_no_new_session(self) -> None:
        room.give("CHIEF", 8, 200)
        entries.place("CHIEF").unlink()
        with mock.patch.object(boxes, "refusal"):
            self.listed("CHIEF", "ash")
        self.assertEqual((entries.read("CHIEF")["number"], room.left("W3", "CHIEF")), (1, 0))

    def test_steer_stop_ends_the_room_by_name_by_id_and_by_a_new_name(self) -> None:
        for tool, typed in (("claude", "CHIEF"), ("copilot", "CHIEF"), ("copilot", "oak"), ("claude", "BOSS")):
            with self.subTest(tool=tool, typed=typed):
                self.uses(tool)
                room.give("CHIEF", 8, 200)
                self.stop(typed, tool, lambda _: "oak")
                self.assertEqual((room.left("W3", "CHIEF"), room.why_over(room.read(), time.time())), (0, room.CLOSED))

    def test_the_stop_of_another_session_leaves_the_room(self) -> None:
        room.give("CHIEF", 8, 200)
        self.stop("W3", "claude", lambda _: "elm")
        self.assertEqual(room.left("W3", "CHIEF"), 200)

    def test_a_stop_by_the_id_of_a_second_conversation_ends_the_room_when_the_process_ended(self) -> None:
        for late in (False, True):
            with self.subTest(late=late):
                running = self.runs_in_copilot()
                room.give("CHIEF", 8, 200)
                self.calls = [lambda: None, lambda running=running: self.kill(running)] if late else []
                self.stop("fir", "copilot", lambda _, now=None if late else running: self.kill(now) or "fir")
                self.assertEqual((room.left("W3", "CHIEF"), room.why_over(room.read(), time.time())), (0, room.CLOSED))

    def test_the_room_stays_while_the_process_of_its_holder_still_runs(self) -> None:
        self.runs_in_copilot()
        room.give("CHIEF", 8, 200)
        with mock.patch.object(room, "ENDS_WITHIN", 0.1):
            self.stop("fir", "copilot", lambda _: "fir")
        self.assertEqual(room.left("W3", "CHIEF"), 200)

    def test_a_stop_of_the_same_name_in_another_tool_leaves_the_room(self) -> None:
        self.runs_in_copilot()
        room.give("CHIEF", 8, 200)
        self.stop("CHIEF", "claude", lambda _: "fir")
        self.assertEqual(room.left("W3", "CHIEF"), 200)

    def uses(self, tool: str, **changes: object) -> None:
        entries._write(entries.read("CHIEF") | {"tool": tool, **changes})

    def runs_in_copilot(self) -> subprocess.Popen:
        running = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.kill, running)
        self.uses("copilot", process=entries.process(running.pid))
        return running

    def kill(self, running: subprocess.Popen | None) -> None:
        if running:
            running.kill()
            running.wait()

    def stop(self, typed: str, tool: str, end: Callable[[str], str]) -> None:
        with (
            mock.patch.object(control.caller, "find", return_value=mock.Mock(person=True)),
            mock.patch.object(control, "_action", return_value=end),
            mock.patch.object(control.herdr, "find", return_value=None),
            mock.patch.object(control, "_end_record"),
        ):
            control._stop(typed, tool)

    def test_a_start_that_takes_the_place_of_an_unused_conversation_gets_no_room(self) -> None:
        room.give("CHIEF", 8, 200)
        with mock.patch.object(entries, "busy", return_value=""), mock.patch.object(entries, "process", return_value={"pid": 9100, "began": 1, "boot": "b"}):
            entries.close("CHIEF", 1)
            entries.enter(*entries.add("CHIEF", tool="claude", folder="/", instead="oak", conversation="ash"))
        self.assertEqual(room.left("W3", "CHIEF"), 0)

    def test_a_number_that_no_clock_has_is_no_room(self) -> None:
        room.give("CHIEF", 8, 200)
        kept = json.loads(room.place().read_text())
        for given, until in ((10**400, kept["until"]), (kept["given"], -1e300), (1e300, 1e300), (-1e300, -1e300), (float("nan"), kept["until"])):
            with self.subTest(given=str(given)[:9], until=until):
                room.place().write_text(json.dumps(kept | {"given": given, "until": until}))
                self.assertEqual((room.read(), room_notice.told({})), (None, ("", None)))

    def test_the_file_lies_beside_the_list_and_only_the_person_reads_it(self) -> None:
        room.give("CHIEF", 8, 200)
        self.assertEqual(room.place().parent, entries.folder().parent)
        self.assertEqual(Path(room.place()).stat().st_mode & 0o077, 0)
