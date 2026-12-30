import contextlib
import functools
import io
import itertools
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import bring, bring_kept, bring_wait, engine, goal_yes, host_tab, idle, mail, person_answer, person_box, person_give, processes, role
from steer_it.session import SourceError, state_folder
from tests.test_mail import Boxes

OWNER = (4242, 7, "claude")
CLEAR = host_tab.Screen("❯ ")
TAB = host_tab.Tab("%1", engine.Handle("@1"), 10, False, program=11)


class Waits(Boxes):
    def setUp(self) -> None:
        super().setUp()
        self.now, self.screens, self.reads, self.lives, self.calls = 1000.0, [CLEAR], 0, 40, []
        self.who = {"name": "W1", "number": 1}
        self.about = {"sessionId": "plum", "name": "W1", "kind": "interactive", "status": "busy"}
        self.others: dict[int, list[str]] = {}
        self.beside: dict[int, int] = {}
        self.saved: dict[int, dict] = {}
        self.named = "claude"
        self.tab: host_tab.Tab | None = TAB
        for patch in (
            mock.patch.object(bring_wait.seen, "vendor_process", return_value=OWNER),
            mock.patch.object(bring_wait.seen, "started", side_effect=self.started),
            mock.patch.object(bring_wait.role_holder, "who", side_effect=lambda _: self.who),
            mock.patch.object(bring_wait.claude, "of_process", side_effect=lambda pid, _: self.about if pid == OWNER[0] else self.saved.get(pid, {})),
            mock.patch.object(bring_wait.processes, "every", side_effect=lambda: {pid: processes.Process(pid, 1, 1, self.named, "S", 0, 0) for pid in (OWNER[0], *self.others)}),
            mock.patch.object(bring_wait.host_tab, "_words", side_effect=lambda pid: self.others.get(pid, ["claude"])),
            mock.patch.object(bring_wait.host_tab, "of", side_effect=lambda *_: self.tab),
            mock.patch.object(bring_wait.host_tab, "read", side_effect=self.read_screen),
            mock.patch.object(bring_wait.time, "monotonic", side_effect=lambda: self.now),
            mock.patch.object(bring_wait.time, "sleep", side_effect=self.sleep),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def started(self, pid: int) -> int | None:
        if pid != OWNER[0]:
            return self.beside.get(pid)
        self.lives -= 1
        return OWNER[1] if self.lives > 0 else None

    def read_screen(self, *_: object) -> host_tab.Screen:
        self.reads += 1
        return self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.calls:
            self.calls.pop(0)()

    def event(self, name: str, lives: int = 40, **more: object) -> tuple[int, str]:
        self.lives, said = lives, io.StringIO()
        given = {"hook_event_name": name, "session_id": "plum", **more}
        with mock.patch.object(bring_wait.hook, "_input", return_value=given), contextlib.redirect_stderr(said):
            return bring_wait.run(), said.getvalue()

    @contextlib.contextmanager
    def process(self, owner: tuple[int, int, str]) -> Iterator[None]:
        with mock.patch.object(bring_wait.seen, "vendor_process", return_value=owner), mock.patch.object(sys.modules[__name__], "OWNER", owner):
            yield

    def turn(self, said: str) -> tuple[int, str]:
        prompt = f"<task-notification>\n<summary>x</summary>\n</task-notification>\n<system-reminder>\n{bring.LEAD} {said}\n</system-reminder>"
        self.event("UserPromptSubmit", lives=0, prompt=prompt)
        return self.event("Stop", lives=0)


class Wakes(Waits):
    def test_a_message_that_a_hook_would_cut_waits_and_the_sender_reads_why(self) -> None:
        long = self.send("O1", "W1", mail.NOTE, "x\n" * 4000 + "x")
        later = self.send("O1", "W1", mail.NOTE, "later")
        other = self.send("O2", "W1", mail.NOTE, "y" * 8192)
        code, said = self.event("SessionStart", source="startup")
        self.assertEqual(code, bring.WAKES)
        self.assertIn("y" * 8192, said)
        self.assertNotIn("later", said)
        self.assertLess(len(f"{bring.LEAD} {bring.ASKS} {said}"), 10_000)
        self.assertEqual(self.state(other), ("stored", ""))
        for key in (long, later):
            self.assertIn("steer mail read", self.state(key)[1])

    def test_a_stored_message_wakes_the_session_and_counts_as_read_when_the_turn_held_it(self) -> None:
        key = self.send("O1", "W1", mail.QUESTION, "which tree?")
        code, said = self.event("SessionStart", source="startup")
        self.assertEqual(code, bring.WAKES)
        self.assertIn("> which tree?", said.split("\n"))
        self.assertEqual(self.state(key), ("stored", ""))
        self.turn(said)
        self.event("Stop", lives=4)
        self.assertEqual(self.state(key), ("read", ""))

    def test_a_message_that_comes_later_wakes_it_within_two_seconds(self) -> None:
        self.calls = [lambda: None] * 5 + [lambda: self.send("O1", "W1", mail.NOTE, "rain")]
        code, _ = self.event("Stop")
        self.assertEqual(code, bring.WAKES)
        self.assertLess(self.now - 1000.0 - 6 * bring_wait.LOOKS, 1.0)

    def test_a_message_that_no_command_carried_yet_wakes_it_too(self) -> None:
        self.write_late = [lambda: mail.send("O2", "W1", mail.NOTE, "from the wall", last=0)]
        self.calls = list(self.write_late)
        self.assertEqual(self.event("Stop")[0], bring.WAKES)

    def test_a_working_session_is_woken_too(self) -> None:
        self.send("O1", "W1", mail.NOTE, "rain")
        self.assertEqual(self.event("UserPromptSubmit", prompt="go on")[0], bring.WAKES)

    def test_it_ends_in_silence_with_the_session(self) -> None:
        self.assertEqual(self.event("Stop", lives=3), (0, ""))

    def test_only_one_waits(self) -> None:
        self.send("O1", "W1", mail.NOTE, "rain")
        with idle._only(OWNER, bring_wait.FOLDER):
            self.assertEqual(self.event("Stop"), (0, ""))

    def test_the_state_of_an_ended_process_goes(self) -> None:
        old = state_folder() / bring_wait.FOLDER / "99-5.json"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text("{}")
        self.event("Stop", lives=2)
        self.assertFalse(old.exists())
        self.assertTrue(old.with_name("4242-7.json").exists())


class Proof(Waits):
    def refused(self, why: str) -> None:
        key = self.send("O1", "W1", mail.NOTE, "rain")
        self.assertEqual(self.event("Stop"), (0, ""))
        self.assertEqual(self.state(key), ("stored", why.format(name="W1")))
        mail.withdraw("O1", mail.code(key), self.rules)

    def test_typed_text_a_doubt_or_no_screen_means_no_wake(self) -> None:
        typed, unseen = bring_wait.TYPED, bring_wait.UNSEEN
        for screens, why in (([host_tab.Screen("❯ hel", "hel")], typed), ([host_tab.Screen(None, doubt="a menu")], unseen), ([host_tab.Screen(None)], unseen), ([CLEAR, host_tab.Screen("❯ h", "h")] * 40, typed)):
            with self.subTest(screens[0]):
                self.screens = [*screens]
                self.refused(why)

    def test_the_reason_goes_when_the_message_is_brought(self) -> None:
        key = self.send("O1", "W1", mail.NOTE, "rain")
        self.screens = [host_tab.Screen("❯ h", "h")]
        self.event("Stop")
        self.assertNotEqual(self.state(key), ("stored", ""))
        self.screens = [CLEAR]
        self.assertEqual(self.event("Stop")[0], bring.WAKES)
        self.assertEqual(self.state(key), ("stored", ""))

    def test_no_tab_an_unclear_tab_or_an_error_means_no_wake(self) -> None:
        for tab in (None, replace(TAB, unclear="claude agents"), replace(TAB, waits=True)):
            with self.subTest(tab):
                self.tab = tab
                self.refused(bring_wait.NO_VIEW)
        with mock.patch.object(bring_wait.host_tab, "of", side_effect=SourceError("gone")):
            self.refused(bring_wait.NO_VIEW)

    def test_another_conversation_or_an_unknown_kind_means_no_wake(self) -> None:
        for change in ({"sessionId": "fig"}, {"name": None}, {"kind": "print"}, {"kind": "bg"}):
            with self.subTest(change):
                self.about = {"sessionId": "plum", "name": "W1", "kind": "interactive", **change}
                self.refused(bring_wait.NO_VIEW)

    def test_a_second_view_of_a_background_session_means_no_wake(self) -> None:
        self.about |= {"kind": "bg", "jobId": "plum"}
        for words in (["claude", "attach", "plum"], ["claude", "agents"]):
            for tab in (TAB, None):
                with self.subTest(words, tab=tab):
                    self.tab, self.others = tab, ({11: ["claude", "attach", "plum"]} if tab else {}) | {12: words}
                    self.refused(bring_wait.VIEW.format(view=" ".join(words[:2]), pid=12, name="{name}"))
        self.tab = TAB
        self.others = {11: ["claude", "attach", "plum"], 12: ["claude", "agents", "--json"], 13: ["claude", "attach", "fig"], 14: ["claude bg-spare"]}
        self.saved = {14: {"sessionId": "fig"}}
        self.send("O1", "W1", mail.NOTE, "rain")
        self.assertEqual(self.event("Stop")[0], bring.WAKES)

    def test_a_program_of_claude_code_that_can_show_a_background_session_means_no_wake(self) -> None:
        jobs = {"sessionId": "plum", "jobId": "grape"}
        for words, view in (
            (["claude", "--dangerously-skip-permissions", "agents"], "claude agents"),
            (["claude", "--model", "opus", "attach", "plum"], "claude attach"),
            (["claude", "attach", "grape"], "claude attach"),
            (["claude", "attach"], "claude attach"),
            (["/opt/versions/2.1.358", "agents"], "claude agents"),
            (["claude", "--resume"], "claude --resume"),
            (["claude", "--resume=plum"], "claude --resume"),
            (["claude", "-r", "a title"], "claude -r"),
            (["claude", "--continue"], "claude --continue"),
            (["claude"], "claude"),
            (["claude", "unknown"], "claude"),
            (["claude", "attach", "old name"], "claude attach"),
            (["claude", "attach", "ki"], "claude attach"),
            (["claude", "--resume", "0b1f3c52-7d1e-4c55-9a55-1f7f3a0c9b11"], "claude --resume"),
            (["claude", "agents", "--settings", '{"allow": ["Bash(mkdir -p *)", "Bash(gh --json *)"]}'], "claude agents"),
            (["claude", "agents", '--settings={"allow": "Bash(mkdir -p *)"}'], "claude agents"),
            (["claude", "attach", "W1"], "claude attach"),
        ):
            for tab in (TAB, None):
                with self.subTest(words, tab=tab):
                    self.alone(**jobs)
                    self.tab, self.others = tab, ({11: ["claude", "attach", "grape"]} if tab else {}) | {12: words, **dict.fromkeys((13, 14, 15), ["claude bg-spare"])}
                    self.saved = {13: {"sessionId": "fig", "name": "Kiwi", "jobId": "date"}, 14: {"sessionId": "plum", "name": "W1", "jobId": "grape"}, 15: {"sessionId": "lime", "name": "W1"}}
                    self.refused(bring_wait.VIEW.format(view=view, pid=12, name="{name}"))

    def test_a_program_that_shows_no_background_session_or_another_one_stops_no_message(self) -> None:
        other = "0b1f3c52-7d1e-4c55-9a55-1f7f3a0c9b11"
        for words, saved in (
            (["claude bg-spare", "--bg-spare", "x.sock"], {}),
            (["claude bg-pty-host", "--bg-pty-host", "x.sock"], {}),
            (["/opt/bin/claude", "daemon", "run"], {}),
            (["claude", "mcp", "serve"], {}),
            (["claude", "agents", "--json"], {}),
            (["claude", "-p", "rain"], {}),
            (["claude", "--chrome-native-host"], {}),
            (["claude", "--claude-in-chrome-mcp"], {}),
            (["claude", "remote-control"], {}),
            (["claude", "--model", "opus", "attach", "kiwi"], {}),
            (["claude", "attach", "date"], {}),
            (["claude", "--resume", other], {}),
            (["claude", "tell me about agents"], {"sessionId": "fig"}),
            (["claude", "--continue"], {"sessionId": "fig"}),
        ):
            for tab in (TAB, None):
                with self.subTest(words, tab=tab):
                    self.alone()
                    self.tab, self.others, self.saved = tab, ({11: ["claude", "attach", "plum"]} if tab else {}) | {12: words, 13: ["claude bg-spare"]}, {12: saved, 13: {"sessionId": other, "name": "Kiwi", "jobId": "date"}}
                    self.send("O1" if tab else "O2", "W1", mail.NOTE, "rain")
                    self.assertIn("> rain", self.event("Stop")[1])
                    self.take("W1")

    def test_a_copy_of_a_session_that_does_not_run_in_the_background_stops_no_message(self) -> None:
        self.others = {12: ["claude", "--resume", "plum"], 13: ["claude"]}
        self.send("O1", "W1", mail.NOTE, "rain")
        self.assertEqual(self.event("Stop")[0], bring.WAKES)

    def alone(self, **about: object) -> None:
        self.tab, self.about = None, {"sessionId": "plum", "name": "W1", "kind": "bg", "jobId": "plum", "status": "idle", **about}

    def test_a_message_starts_a_turn_of_a_background_session_that_is_open_in_no_tab(self) -> None:
        for status in ("idle", "busy", "shell"):
            with self.subTest(status):
                self.alone(status=status)
                self.send("O1", "W1", mail.NOTE, "rain")
                self.assertIn("> rain", self.event("Stop")[1])
                self.assertEqual(self.reads, 0)
                self.take("W1")

    def test_a_session_in_no_tab_gets_no_message_when_claude_code_does_not_say_what_it_is(self) -> None:
        self.alone()
        full = self.about
        for about in ({}, *(full | change for change in ({"kind": "print"}, {"kind": None}, {"jobId": ""}, {"status": None}, {"status": "waiting"}, {"status": "idle", "waitingFor": "a dialog"}, {"sessionId": "fig"}))):
            with self.subTest(about):
                self.about = about
                key = self.send("O1", "W1", mail.NOTE, "rain")
                self.assertEqual(self.event("Stop"), (0, ""))
                self.assertEqual(self.state(key), ("stored", bring_wait.NO_VIEW.format(name="W1")))
                mail.withdraw("O1", mail.code(key), self.rules)

    def test_a_session_in_no_tab_gets_no_message_when_a_look_fails(self) -> None:
        self.alone()
        looks = {
            "a tab": ({}, mock.patch.object(bring_wait.host_tab, "of", side_effect=SourceError("gone"))),
            "the words of a claude program": ({12: []}, contextlib.nullcontext()),
            "every program": ({}, mock.patch.object(bring_wait.processes, "every", return_value={})),
        }
        for name, (others, look) in looks.items():
            with self.subTest(name), look:
                self.others = others
                self.refused(bring_wait.NO_VIEW)
        self.others = {12: []}
        self.named = "2.1.358"
        self.refused(bring_wait.NO_VIEW)
        self.named, key = "make", self.send("O1", "W1", mail.NOTE, "rain")
        with mock.patch.object(bring_wait.processes, "every", side_effect=OSError("gone")):
            self.assertEqual(self.event("Stop"), (0, ""))
        self.assertEqual(self.state(key)[0], "stored")
        self.assertEqual(self.event("Stop")[0], bring.WAKES)

    def test_the_screen_is_not_read_when_nothing_waits(self) -> None:
        self.event("Stop")
        self.assertEqual(self.reads, 0)

    def test_the_wake_comes_when_the_line_is_empty_again(self) -> None:
        self.send("O1", "W1", mail.NOTE, "rain")
        self.screens = [*[host_tab.Screen("❯ h", "h")] * 3, CLEAR]
        self.assertEqual(self.event("Stop")[0], bring.WAKES)

    def test_a_session_that_is_not_in_the_list_is_not_woken(self) -> None:
        self.send("O1", "W1", mail.NOTE, "rain")
        self.who = None
        self.assertEqual(self.event("Stop"), (0, ""))


class Rows(Waits):
    def wakes(self, count: int, receipt: bool = False) -> list[float]:
        waited = []
        for number in range(count):
            self.send("O1" if number % 2 else "O2", "W1", mail.NOTE, f"rain {number}")
            before = self.now
            code, said = self.event("Stop") if not number else self.last
            self.assertEqual(code, bring.WAKES)
            waited.append(self.now - before)
            self.asked = bring.RECEIPT in said
            if number + 1 == count:
                break
            self.send("O1", "W1", mail.NOTE, f"next {number}")
            self.turn(said)
            if receipt and self.asked:
                self.event("PostToolUse", tool_name="Bash", tool_input={"command": bring.RECEIPT})
            before = self.now
            self.last = self.event("Stop")
            waited[-1] = self.now - before
        return waited

    def test_the_eighth_wake_asks_for_the_receipt_and_without_it_the_ninth_waits(self) -> None:
        waited = self.wakes(9)
        self.assertLess(max(waited[:7]), 1.0)
        self.assertGreaterEqual(waited[7], bring.PAUSE)
        self.assertLess(waited[7], bring.PAUSE + 0.5)

    def test_a_receipt_that_ran_takes_the_pause_away(self) -> None:
        self.assertLess(max(self.wakes(10, receipt=True)), 1.0)

    def test_only_the_exact_command_of_the_session_itself_counts(self) -> None:
        for more, wakes in (
            ({"tool_input": {"command": f"{bring.RECEIPT}; ls"}}, 8),
            ({"tool_input": {"command": bring.RECEIPT}, "agent_id": "fig"}, 8),
            ({"tool_input": {"command": "ls"}}, 8),
            ({"tool_input": {"command": bring.RECEIPT}}, 0),
        ):
            with self.subTest(more):
                bring_wait._change(OWNER, lambda _: bring.Kept(wakes=8))
                self.assertEqual(self.event("PostToolUse", tool_name="Bash", **more), (0, ""))
                self.assertEqual(bring_kept.read(OWNER).wakes, wakes)

    def test_a_working_session_without_the_receipt_waits_and_the_sender_reads_why(self) -> None:
        bring_wait._change(OWNER, lambda _: bring.Kept(wakes=8, session="plum"))
        key = self.send("O1", "W1", mail.NOTE, "rain")
        self.assertEqual(self.event("UserPromptSubmit", lives=8, prompt="<x>"), (0, ""))
        self.assertIn(bring.RECEIPT, self.state(key)[1])
        code, said = self.event("Stop")
        self.assertEqual((code, "> rain" in said, self.state(key)), (bring.WAKES, True, ("stored", "")))

    def test_notices_with_a_rest_between_them_do_not_hold_the_first_message_back(self) -> None:
        notice = "<task-notification>\n<summary>Background command</summary>\n</task-notification>"
        for rest, brought in ((60.0, True), (0.0, False)):
            with self.subTest(rest):
                bring_wait._change(OWNER, lambda _: bring.Kept(session="plum"))
                for _ in range(bring.MOST_IN_A_ROW):
                    self.event("UserPromptSubmit", lives=0, prompt=notice)
                    self.event("Stop", lives=0)
                    self.now += rest
                self.event("UserPromptSubmit", lives=0, prompt=notice)
                key = self.send("O1", "W1", mail.NOTE, f"rain {rest}")
                code, _ = self.event("UserPromptSubmit", lives=8, prompt=notice)
                self.assertEqual(code, bring.WAKES if brought else 0)
                self.assertEqual("in a row" in self.state(key)[1], not brought)

    def test_a_permission_dialog_for_the_receipt_turns_it_off(self) -> None:
        self.assertEqual(self.event("PermissionRequest", tool_name="Bash", tool_input={"command": f"{bring.RECEIPT}"}), (0, ""))
        self.assertTrue(bring_kept.read(OWNER).asked)

    def test_a_state_that_cannot_be_read_waits_for_the_pause(self) -> None:
        self.event("Stop", lives=2)
        (state_folder() / bring_wait.FOLDER / "4242-7.json").write_text("{")
        self.assertEqual(bring_kept.read(OWNER).wakes, bring.MOST_IN_A_ROW)

    def test_a_turn_that_was_broken_off_counts_as_a_rest_by_the_state_of_the_session(self) -> None:
        bring_wait._change(OWNER, lambda _: bring.Kept(wakes=8, session="plum"))
        self.send("O1", "W1", mail.NOTE, "rain")
        with mock.patch.object(bring_wait.time, "time", side_effect=lambda: self.now):
            self.about |= {"status": "idle", "statusUpdatedAt": 997_000.0}
            text, _ = bring_wait._look(OWNER)
        self.assertIn("> rain", text)

    def test_two_sessions_that_always_answer_each_other_stop(self) -> None:
        key, count = self.send("O1", "W1", mail.NOTE, "0"), 0
        code, said = self.event("SessionStart", source="startup")
        while code == bring.WAKES:
            count += 1
            self.turn(said)
            self.now += 1800
            key = self.send("O1", "W1", mail.NOTE, str(count))
            code, said = self.event("Stop")
        self.assertEqual(count, bring.MOST_FROM_ONE)
        state, why = self.state(key)
        self.assertEqual(state, "stored")
        self.assertIn("W1 got 20 messages from O1", why)
        self.assertEqual(bring_kept.read(OWNER).waits, ("O1",))
        self.send("O2", "W1", mail.NOTE, "of another")
        self.assertEqual(self.event("Stop")[0], bring.WAKES)
        code, said = self.event("UserPromptSubmit", prompt="go on")
        self.assertEqual(code, bring.WAKES)
        self.assertEqual((self.state(key), bring_kept.read(OWNER).waits), (("stored", ""), ()))

    def ring(self, *names: str) -> tuple[int, str]:
        places = {name: {"name": name, "number": 1} for name in names}
        owners = {name: (5000 + number, len(names), "claude") for number, name in enumerate(names)}
        self.beside = {pid: began for pid, began, _ in owners.values()}
        for name in names:
            mail.make(name)
        count, key, at = 0, self.send(names[-1], names[0], mail.NOTE, "0"), 0
        while True:
            name = names[at % len(names)]
            self.who, self.about = places[name], self.about | {"name": name}
            with self.process(owners[name]):
                code, said = self.event("SessionStart" if at < len(names) else "Stop", source="startup")
                if code != bring.WAKES:
                    return count, self.state(key)[1]
                self.turn(said)
            count, at, self.now = count + 1, at + 1, self.now + 600
            key = self.send(name, names[at % len(names)], mail.NOTE, str(count))

    def test_a_pair_and_a_ring_of_three_end_after_a_fixed_number_of_messages(self) -> None:
        for names in (("A1", "B1"), ("A2", "B2", "C2")):
            with self.subTest(len(names)):
                count, why = self.ring(*names)
                self.assertEqual(count, bring.MOST_FROM_ONE * len(names))
                self.assertIn(f"{names[0]} got 20 messages from {names[-1]}", why)

    def stopped(self) -> str:
        bring_wait._change(OWNER, lambda kept: replace(kept, session="plum", rests_since=self.now, sent={"O1": bring.MOST_FROM_ONE}))
        return self.send("O1", "W1", mail.NOTE, "rain")

    def test_a_restart_goes_on_with_the_count_and_the_schedules_of_the_conversation(self) -> None:
        key = self.stopped()
        self.event("PostToolUse", tool_name="CronCreate", tool_input={"prompt": "look"})
        idle._only((4243, 8, "claude"), idle.BRING).close()
        for number, session, comes in ((300, "plum", False), (301, "pear", True)):
            with self.subTest(session), self.process((4242, number, "claude")):
                self.about |= {"sessionId": session}
                self.assertEqual(self.event("SessionStart", session_id=session, source="resume")[0] == bring.WAKES, comes)
                self.assertEqual("got 20 messages from O1" in self.state(key)[1], not comes)
                self.assertEqual(bring_kept.read(OWNER).scheduled_it("look"), not comes)

    def test_the_count_of_a_conversation_goes_with_a_word_of_the_person_and_after_a_month(self) -> None:
        self.stopped()
        place = bring_wait._of_conversation("plum")
        self.event("UserPromptSubmit", lives=0, prompt="go on")
        self.assertEqual(bring.Kept.of(json.loads(place.read_text())).sent, {})
        for age, stays in ((bring_wait.LASTS - 60, True), (bring_wait.LASTS + 60, False)):
            os.utime(place, (time.time() - age,) * 2)
            self.event("SessionStart", lives=0, session_id="pear", source="startup")
            self.assertEqual(place.exists(), stays)

    def test_a_schedule_of_the_session_does_not_lift_it_and_the_same_word_of_the_person_twice_does(self) -> None:
        self.stopped()
        for tool in bring.SCHEDULES:
            self.assertEqual(self.event("PostToolUse", tool_name=tool, tool_input={"prompt": f"look with {tool}"}), (0, ""))
            self.assertEqual(self.event("UserPromptSubmit", prompt=f"look with {tool}"), (0, ""))
        self.assertEqual(self.event("PostToolUse", tool_name="CronDelete", tool_input={"prompt": "go on"}), (0, ""))
        for _ in range(2):
            self.assertEqual(self.event("UserPromptSubmit", prompt="go on")[0], bring.WAKES)
            self.take("W1")
            self.stopped()

    def test_the_key_of_the_person_wakes_the_waiting_program(self) -> None:
        self.stopped()
        self.calls = [lambda: None] * 4 + [lambda: bring_wait._change(OWNER, bring.Kept.goes_on)]
        self.assertEqual(self.event("Stop")[0], bring.WAKES)
        self.assertLess(self.now - 1000.0, 5.0)

    def test_a_sender_stops_at_the_same_number_when_the_session_is_open_in_no_tab(self) -> None:
        self.tab, self.about = None, self.about | {"kind": "bg", "jobId": "plum"}
        self.test_a_sender_with_many_messages_for_each_wake_stops_at_twenty_messages()

    def test_two_sessions_in_no_tab_that_always_answer_each_other_stop(self) -> None:
        self.tab, self.about = None, self.about | {"kind": "bg", "jobId": "plum"}
        self.test_two_sessions_that_always_answer_each_other_stop()

    def test_a_session_in_no_tab_waits_after_the_eighth_wake_without_the_receipt_too(self) -> None:
        self.tab, self.about = None, self.about | {"kind": "bg", "jobId": "plum"}
        self.test_the_eighth_wake_asks_for_the_receipt_and_without_it_the_ninth_waits()

    def test_a_sender_with_many_messages_for_each_wake_stops_at_twenty_messages(self) -> None:
        brought, code, number = 0, bring.WAKES, 0
        while code == bring.WAKES:
            for _ in range(8):
                number += 1
                key = self.send("O1", "W1", mail.NOTE, f"rain {number}")
            code, said = self.event("Stop")
            brought += said.count("> rain")
            self.turn(said)
            self.now += 3
        self.assertEqual(brought, bring.MOST_FROM_ONE)
        self.assertIn("got 20 messages from O1", self.state(key)[1])
        code, said = self.event("UserPromptSubmit", prompt="go on")
        self.assertIn("> rain 21\n", said)


class Again(Waits):
    def test_a_new_message_does_not_take_the_place_of_one_that_comes_again(self) -> None:
        self.send("O1", "W1", mail.QUESTION, "which tree?")
        self.assertEqual(self.event("SessionStart", source="startup")[0], bring.WAKES)
        self.assertEqual(self.event("UserPromptSubmit", prompt="hello"), (0, ""))
        self.send("O2", "W1", mail.NOTE, "rain")
        code, said = self.event("Stop")
        self.assertEqual((code, "> rain" in said, "which tree?" in said), (bring.WAKES, True, False))
        self.turn(said)
        code, said = self.event("Stop")
        self.assertEqual((code, "> which tree?" in said), (bring.WAKES, True))
        self.assertEqual(self.event("Stop"), (0, ""))

    def test_each_of_more_messages_than_fit_comes_again_once(self) -> None:
        for each in "abc":
            self.send("O1", "W1", mail.NOTE, each * 4000)
        self.assertEqual([self.event("SessionStart", source="startup")[0], self.event("Stop")[0]], [bring.WAKES] * 2)
        self.event("UserPromptSubmit", prompt="hello")
        said = [self.event("Stop") for _ in range(3)]
        self.assertEqual([code for code, _ in said], [bring.WAKES, bring.WAKES, 0])
        self.assertEqual([sum(each * 4000 in text for _, text in said) for each in "abc"], [1, 1, 1])

    def test_a_message_near_the_limit_of_a_hook_comes_again_or_never_came(self) -> None:
        for number, size in enumerate(range(bring_wait.MOST_TEXT - 300, bring_wait.MOST_TEXT, 10)):
            with self.subTest(size), self.process((4242, 300 + number, "claude")):
                key = self.send("O1", "W1", mail.NOTE, "\n".join(["ab"] * (size // 5)) + "a" * (size % 5))
                code, _ = self.event("SessionStart", source="startup")
                self.event("UserPromptSubmit", lives=4, prompt="hello")
                self.assertEqual(self.event("Stop")[0], code)
                self.assertEqual("steer mail read" in self.state(key)[1], code == 0)
                self.take("W1")

    def test_a_message_that_comes_again_from_a_stopped_sender_says_why(self) -> None:
        key = self.send("O1", "W1", mail.QUESTION, "which tree?")
        self.assertEqual(self.event("SessionStart", source="startup")[0], bring.WAKES)
        bring_wait._change(OWNER, lambda kept: replace(kept, sent={"O1": bring.MOST_FROM_ONE}))
        self.assertEqual(self.event("SessionStart", source="clear"), (0, ""))
        self.assertIn("20 messages from O1", self.state(key)[1])

    def lost(self) -> str:
        key = self.send("O1", "W1", mail.QUESTION, "which tree?")
        self.assertEqual(self.event("SessionStart", source="startup")[0], bring.WAKES)
        return key

    def test_a_message_whose_wake_was_lost_says_why_it_waits(self) -> None:
        key, why = self.lost(), ("stored", bring_wait.NO_TURN.format(name="W1"))
        self.assertEqual(self.state(key), ("stored", ""))
        self.assertEqual((self.event("Stop"), self.state(key)), ((0, ""), why))
        self.assertEqual((self.event("UserPromptSubmit", prompt="hello"), self.state(key)), ((0, ""), why))
        self.assertEqual(self.event("Stop")[0], bring.WAKES)
        self.assertEqual((self.event("Stop"), self.state(key)), ((0, ""), why))

    def test_each_waiting_message_has_the_reason_of_the_last_look(self) -> None:
        old = self.lost()
        self.event("UserPromptSubmit", prompt="hello")
        new = self.send("O2", "W1", mail.NOTE, "rain")
        self.screens = [host_tab.Screen("❯ half", typed="half")]
        self.assertEqual(self.event("Stop"), (0, ""))
        for key in (old, new):
            self.assertEqual(self.state(key), ("stored", bring_wait.TYPED.format(name="W1")))
        self.screens = [CLEAR]
        code, said = self.event("UserPromptSubmit", prompt="half")
        self.assertEqual((code, "> rain" in said, self.state(new)), (bring.WAKES, True, ("stored", "")))
        self.assertEqual(self.state(old), ("stored", bring_wait.NO_TURN.format(name="W1")))

    def test_a_reason_changes_when_the_person_sends_the_typed_text(self) -> None:
        for screen, sent, reason in ((host_tab.Screen("❯ half", typed="half"), {}, "text that was not sent"), (CLEAR, {"O1": bring.MOST_FROM_ONE}, "20 messages from O1")):
            with self.subTest(reason), self.process((4242, 300 + len(sent), "claude")):
                key = self.lost()
                self.event("UserPromptSubmit", prompt="hello")
                bring_wait._change(OWNER, lambda kept, sent=sent: replace(kept, sent=sent))
                self.screens = [screen]
                self.assertEqual(self.event("Stop"), (0, ""))
                self.assertIn(reason, self.state(key)[1])
                self.screens = [CLEAR]
                self.assertEqual(self.event("UserPromptSubmit", prompt="half"), (0, ""))
                self.assertEqual(self.state(key), ("stored", bring_wait.NO_TURN.format(name="W1")))
                self.assertEqual(self.event("Stop")[0], bring.WAKES)
                mail.withdraw("O1", mail.code(key), self.rules)
                self.take("W1")

    def test_a_message_that_was_read_before_a_restart_waits_and_the_sender_reads_why(self) -> None:
        cases = (("O1", "y\n" * 4090, CLEAR, "steer mail read"), ("O2", "plant", host_tab.Screen("❯ half", typed="half"), "text that was not sent"))
        for number, (sender, text, screen, reason) in enumerate(cases, 2):
            with self.subTest(reason):
                key = self.send(sender, "W1", mail.QUESTION, text)
                self.assertIn(key, [one.message["id"] for one in mail.take("W1", number - 1, mail.NOBODY)[0]])
                mail.tell("W1", key, mail.READ)
                self.who, self.screens = {"name": "W1", "number": number}, [screen]
                self.assertEqual(self.event("SessionStart", source="resume"), (0, ""))
                self.assertEqual(self.state(key)[0], "read")
                self.assertIn(reason, self.state(key)[1])

    def test_an_open_order_that_was_read_before_a_restart_comes_again_when_its_wake_was_lost(self) -> None:
        self.send("O1", "W1", mail.ORDER, "plant", record="demo-1")
        _, said = self.event("SessionStart", source="startup")
        self.turn(said)
        self.who = {"name": "W1", "number": 2}
        self.assertEqual(self.event("SessionStart", source="resume")[0], bring.WAKES)
        self.event("UserPromptSubmit", prompt="hello")
        code, said = self.event("Stop")
        self.assertEqual((code, "> plant" in said), (bring.WAKES, True))
        self.turn(said)
        self.event("UserPromptSubmit", prompt="hello")
        self.assertEqual(self.event("Stop"), (0, ""))

    def test_a_wake_that_held_no_turn_is_offered_once_more_after_a_prompt_of_the_person(self) -> None:
        self.send("O1", "W1", mail.QUESTION, "which tree?")
        self.assertEqual(self.event("SessionStart", source="startup")[0], bring.WAKES)
        self.assertEqual(self.event("Stop"), (0, ""))
        self.assertEqual(self.event("UserPromptSubmit", prompt="hello"), (0, ""))
        code, said = self.event("Stop")
        self.assertEqual(code, bring.WAKES)
        self.assertIn("You may have seen this.", said)
        self.assertEqual(self.event("Stop"), (0, ""))

    def test_a_restart_at_any_step_of_a_wake_loses_no_message(self) -> None:
        real_give, real_change = mail._give, bring_wait._change

        def first_gives(*given: object) -> None:
            real_give(*given)
            raise KeyboardInterrupt

        def first_writes(*given: object) -> bring.Kept:
            real_change(*given)
            raise KeyboardInterrupt

        cuts = {
            "before the mark": (mail, "_give", KeyboardInterrupt),
            "after the mark": (mail, "_give", first_gives),
            "before the state": (bring_wait, "_change", KeyboardInterrupt),
            "after the state": (bring_wait, "_change", first_writes),
            "after the text": (bring_wait, "print", KeyboardInterrupt),
        }
        for number, (kind, (step, (module, name, cut))) in enumerate(itertools.product((mail.QUESTION, mail.NOTE), cuts.items()), 1):
            with self.subTest(step, kind=kind):
                key, old = self.send("O1", "W1", kind, f"which tree {number}?"), (4242, 100 + number, "claude")
                self.who = {"name": "W1", "number": 2 * number - 1}
                with self.process(old):
                    real_change(old, lambda kept: replace(kept, session="plum", rests_since=0.0))
                    with mock.patch.object(bring_wait, "_applies"), mock.patch.object(module, name, side_effect=cut, create=True) as cutter, self.assertRaises(KeyboardInterrupt):
                        self.event("Stop")
                    cutter.assert_called_once()
                self.assertEqual(self.state(key)[0], "stored")
                self.who = {"name": "W1", "number": 2 * number}
                with self.process((4242, 200 + number, "claude")):
                    code, said = self.event("SessionStart", source="resume")
                    self.assertEqual((code, said.count(f"> which tree {number}?")), (bring.WAKES, 1))
                    self.turn(said)
                    self.assertEqual(self.event("Stop"), (0, ""))
                self.assertEqual(self.state(key), ("read", ""))
                if kind == mail.QUESTION:
                    mail.withdraw("O1", mail.code(key), self.rules)
                    self.take("W1", 2 * number)

    def test_a_compaction_is_no_new_start(self) -> None:
        self.event("SessionStart", lives=2, source="compact")
        self.assertFalse(bring_kept.read(OWNER).again)


class Answered(Waits):
    def setUp(self) -> None:
        super().setUp()
        for patch in (
            mock.patch.dict(os.environ, dict.fromkeys(goal_yes.MARKERS, "")),
            mock.patch.object(person_answer.seen, "now", side_effect=lambda: datetime.fromtimestamp(self.now, UTC)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        person_box.make("claude-plum")
        self.task = self.asks()

    def asks(self, key: str = "claude-plum") -> person_box.Task:
        return person_box.add(key, person_box.Task(person_box.DECIDE, "Which tree?", options=("the fig", "the plum")))

    def answers(self, task: person_box.Task | None = None) -> None:
        person_give.give(task or self.task, person_answer.CHOSEN, 2)

    def notices(self, name: str = "Stop", **more: object) -> bool:
        code, said = self.event(name, **more)
        self.assertEqual(code == bring.WAKES, "steer ask --list" in said)
        self.assertNotIn("the plum", said)
        return code == bring.WAKES

    def reads_it(self) -> None:
        with person_answer.reading("claude-plum") as found:
            self.assertTrue(found)

    def test_an_answer_wakes_the_session_after_the_time_to_take_it_back_and_the_notice_does_not_hold_it(self) -> None:
        self.calls = [lambda: None, self.answers]
        self.assertTrue(self.notices())
        self.assertGreaterEqual(self.now - 1001.0, person_answer.CAN_TAKE_BACK)
        self.assertLess(self.now - 1001.0, person_answer.CAN_TAKE_BACK + bring_wait.GRACE + 1)

    def test_a_session_that_began_a_new_conversation_hears_it_as_soon(self) -> None:
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.about["sessionId"] = "fig"
                if listed:
                    self.who = {"name": "W1", "number": 1, "conversation": "plum"}
                else:
                    self.who = None
                    person_box.goes_on("claude-plum", "fig")
                began, task = self.now, self.asks()
                self.calls = [lambda: None, functools.partial(self.answers, task)]
                self.assertTrue(self.notices("SessionStart", session_id="fig", source="clear"))
                self.assertLess(self.now - began, person_answer.CAN_TAKE_BACK + bring_wait.GRACE + 2)
                self.reads_it()

    def test_a_wait_without_an_answer_does_not_look_for_the_session_at_each_look(self) -> None:
        self.assertFalse(self.notices("SessionStart", lives=100, source="startup"))
        self.assertGreater(self.now - 1000.0, 40 * bring_wait.LOOKS)
        self.assertLess(bring_wait.role_holder.who.call_count, 6)

    def test_a_working_and_a_started_session_hear_it_too(self) -> None:
        self.answers()
        self.now += 10
        for name, more in (("UserPromptSubmit", {"prompt": "go on"}), ("SessionStart", {"source": "resume"})):
            with self.subTest(name):
                bring_wait._change(OWNER, lambda _: bring.Kept())
                self.assertTrue(self.notices(name, **more))

    def test_a_session_that_is_in_no_list_hears_it(self) -> None:
        self.answers()
        self.now, self.who = self.now + 10, None
        self.assertTrue(self.notices("SessionStart", source="startup"))

    def test_a_message_starts_no_turn_of_a_session_that_is_in_no_list(self) -> None:
        key = self.send("O1", "W1", mail.NOTE, "rain")
        listed, self.who = self.who, None
        self.assertFalse(self.notices())
        for name, more in (("SessionStart", {"source": "startup"}), ("UserPromptSubmit", {"prompt": "go on"}), ("Stop", {})):
            with self.subTest(name):
                self.assertEqual(self.event(name, **more), (0, ""))
                self.assertEqual(self.state(key)[0], "stored")
        self.answers()
        self.now += 10
        self.assertTrue(self.notices())
        self.who = listed
        self.assertIn("> rain", self.event("Stop")[1])

    def test_a_message_starts_no_turn_of_a_session_that_is_in_no_list_and_in_no_tab(self) -> None:
        self.tab, self.about = None, self.about | {"kind": "bg", "jobId": "plum"}
        self.test_a_message_starts_no_turn_of_a_session_that_is_in_no_list()

    def test_a_message_starts_no_turn_in_the_conversation_that_a_guest_went_back_to(self) -> None:
        key = self.send("O1", "W1", mail.NOTE, "rain")
        self.who |= {"guest": True, "conversation": "plum"}
        for source in ("resume", "startup"):
            with self.subTest(source=source):
                self.assertEqual(self.event("SessionStart", source=source, session_id="fig"), (0, ""))
                self.assertEqual(self.state(key)[0], "stored")
        self.assertIn("> rain", self.event("SessionStart", source="resume")[1])

    def test_the_conversation_of_the_list_wins_over_the_one_of_the_hook(self) -> None:
        person_box.make("claude-fig")
        self.who |= {"conversation": "fig"}
        self.answers()
        self.now += 10
        self.assertFalse(self.notices("SessionStart", source="startup"))
        self.answers(self.asks("claude-fig"))
        self.now += 10
        self.assertTrue(self.notices())

    def test_an_answer_that_was_taken_back_or_read_wakes_nobody(self) -> None:
        self.answers()
        person_give.take_back(self.task)
        self.assertFalse(self.notices())
        self.answers()
        self.now += 10
        self.reads_it()
        self.assertFalse(self.notices())

    def test_it_comes_again_after_a_growing_time_until_it_is_read(self) -> None:
        self.answers()
        self.now += 10
        self.assertTrue(self.notices())
        waited = []
        for _ in range(8):
            before = self.now
            while not self.notices(lives=400):
                self.assertLess(self.now - before, 4000)
            waited.append(self.now - before)
        for time_waited, meant in zip(waited, (60, 120, 240, 480, 960, 1920, 3600, 3600), strict=True):
            self.assertAlmostEqual(time_waited, meant, delta=2)
        self.reads_it()
        self.assertFalse(self.notices(lives=400))

    def test_a_second_answer_does_not_wait_for_the_time_of_the_first(self) -> None:
        self.answers()
        self.now += 10
        self.assertTrue(self.notices())
        self.assertFalse(self.notices(lives=10))
        self.answers(self.asks())
        before = self.now
        self.assertTrue(self.notices())
        self.assertLess(self.now - before, 9)

    def test_typed_text_a_question_or_no_tab_holds_it_back(self) -> None:
        self.answers()
        self.now += 10
        for screen, tab in ((host_tab.Screen("❯ hel", "hel"), TAB), (host_tab.Screen(None, doubt="a menu"), TAB), (CLEAR, None), (CLEAR, replace(TAB, waits=True))):
            with self.subTest(screen=screen, tab=tab):
                self.screens, self.tab = [screen], tab
                self.assertFalse(self.notices(lives=8))
        self.screens, self.tab = [CLEAR], TAB
        self.assertTrue(self.notices())

    def test_a_background_session_without_a_tab_is_woken_only_when_no_view_is_open_and_no_question_waits(self) -> None:
        self.answers()
        self.now, self.tab = self.now + 10, None
        for about, others, wakes in (
            ({"status": "waiting"}, {}, False), ({}, {12: ["claude", "attach", "plum"]}, False), ({"kind": "interactive"}, {}, False), ({"sessionId": "fig"}, {}, False),
            ({"status": "busy"}, {}, True), ({"status": "idle"}, {OWNER[0]: ["claude", "attach", "plum"]}, True),
        ):
            with self.subTest(about=about, others=others):
                bring_wait._change(OWNER, lambda _: bring.Kept())
                self.about, self.others = {"sessionId": "plum", "name": "W1", "kind": "bg", "jobId": "plum", "status": "idle", **about}, others
                self.assertEqual(self.notices(lives=8), wakes)

    def test_it_takes_nothing_from_the_messages(self) -> None:
        self.answers()
        self.now += 10
        key = self.send("O1", "W1", mail.NOTE, "rain")
        self.assertTrue(self.notices())
        self.assertEqual((bring_kept.read(OWNER).wakes, bring_kept.read(OWNER).sent, self.state(key)[0]), (0, {}, "stored"))
        self.assertIn("> rain", self.event("Stop")[1])

    def test_an_error_in_the_box_does_not_stop_the_messages(self) -> None:
        self.send("O1", "W1", mail.NOTE, "rain")
        with mock.patch.object(person_answer, "unread", side_effect=OSError("gone")):
            self.assertIn("> rain", self.event("Stop")[1])

    def test_a_state_of_the_version_before_is_read(self) -> None:
        old = {name: value for name, value in asdict(bring.Kept(wakes=3, session="plum")).items() if not name.startswith("tel") and name not in ("told", "told_at")}
        self.assertEqual(bring.Kept.of(old), bring.Kept(wakes=3, session="plum"))


class Hooks(Boxes):
    def test_only_the_code_of_a_wake_wakes_the_session(self) -> None:
        program = Path(os.environ["XDG_STATE_HOME"]) / "steer"
        with mock.patch.object(role, "_program", return_value=str(program)):
            hooks = role.with_messages(role.state_hooks())
        line = hooks["Stop"][-1]["hooks"][0]
        self.assertEqual((line["asyncRewake"], line["rewakeMessage"]), (True, bring.LEAD))
        for code, wakes in ((bring.WAKES, 2), (0, 0), (1, 0), (2, 0)):
            with self.subTest(code):
                program.write_text(f"#!/bin/sh\necho $1 $2 >&2\nexit {code}\n")
                program.chmod(0o755)
                done = subprocess.run(["sh", "-c", line["command"]], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stderr), (wakes, "mail wait\n"))

    def test_only_the_same_hook_of_another_program_name_is_replaced(self) -> None:
        state = role.state_hooks()["Stop"][0]
        commands = ("steer-my-boat mail wait", "/opt/steer hook --state && notify", "/opt/steer hook --state; notify", "/opt/steer mail wait")
        own = [*({"hooks": [{**state["hooks"][0], "command": each}]} for each in commands), {**state, "matcher": "*"}]
        with mock.patch.object(role, "_program", return_value="/a b/steerly"):
            old = role.with_messages(role.state_hooks())
        old["Stop"][1:1] = own
        with mock.patch.object(role, "_program", return_value="/c/steer"):
            new = role.with_messages(role.state_hooks())
            both = role.joined(old, new)
        self.assertEqual(both, new | {"Stop": [*own, *new["Stop"]]})
        self.assertEqual(role.joined(both, new), both)

    def test_no_hook_waits_in_front_of_a_tool_or_answers_a_dialog(self) -> None:
        added = role.with_messages({})
        self.assertEqual(set(added), {"SessionStart", "UserPromptSubmit", "Stop", "PostToolUse", "PermissionRequest"})
        for name in ("PostToolUse", "PermissionRequest"):
            each = added[name][0]["hooks"][0]
            self.assertEqual((added[name][0]["matcher"], each["if"]), ("Bash", f"Bash({bring.RECEIPT})"))
            self.assertNotIn("asyncRewake", each)
        scheduled = added["PostToolUse"][1]
        self.assertEqual((scheduled["matcher"], sorted(scheduled["hooks"][0])), ("CronCreate|ScheduleWakeup", ["command", "timeout", "type"]))
        self.assertNotIn("permissions", json.dumps(added))
