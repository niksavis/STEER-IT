import contextlib
import io
import json
import os
import time
import unittest
from dataclasses import replace
from unittest import mock

from steer_it import caller, claude, cockpit_log, control, engine, kept_tabs, person_box, processes, restart, rests, role, role_holder, session, up_tab
from steer_it.session import Group, Session
from tests.test_engine import wait_until
from tests.test_host_start import Started

OWN, OTHER = "aaaaaaaa-1111-4222-8333-444444444444", "bbbbbbbb-1111-4222-8333-444444444444"
TALK = "cccccccc-1111-4222-8333-444444444444"
LINE = "─" * 60
CODEX = f"\x1b[38;5;128m{LINE}\x1b[0m\r\n\x1b[1m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\r\n{LINE}\r\n  gpt-5 · Ready · 100% left\x1b[2A\r\x1b[2C"
CODEX_HOME = CODEX.replace("\x1b[2mAsk Codex to do anything", "prune the tree")
COPILOT = f"\x1b[2m{LINE}\x1b[0m\r\n❯\r\n\x1b[2m{LINE}\x1b[0m\r\n ← open sidebar · Interactive · Manual Approval\x1b[2A\r\x1b[2C"
HOOKS = "  Hooks need review\r\n  2 hooks are new or changed.\r\n\r\n› 1. Review hooks\r\n  2. Trust all and continue\r\n\r\n  Press enter to confirm or esc to go back"
ME = caller.Caller(process=(4242, 7))


class Lines(unittest.TestCase):
    def drawing(self, text, across=2, down=1, types=True):
        return engine.Drawing("", across, down, types, text.partition("\x1b[2A")[0].split("\r\n"))

    def test_only_an_empty_input_line_is_empty(self):
        self.assertTrue(rests.is_empty("codex", self.drawing(CODEX)))
        self.assertTrue(rests.is_empty("copilot", self.drawing(COPILOT)))
        for tool, text, place in (
            ("codex", CODEX_HOME, {}), ("codex", CODEX, {"across": 5}), ("codex", CODEX, {"types": False}), ("codex", CODEX, {"down": 2}),
            ("codex", CODEX, {"down": 3}), ("codex", CODEX.replace("Ask Codex to do anything", ""), {}),
            ("codex", CODEX.replace("Ask", "\x1b[0mAsk"), {}), ("codex", CODEX.replace("\x1b[2mAsk", "\x1b[38;5;2mAsk"), {}),
            ("codex", CODEX.replace(f"{LINE}\r\n  gpt", f"  more\r\n{LINE}\r\n  gpt"), {}), ("codex", HOOKS, {"down": 3}), ("codex", COPILOT, {}),
            ("copilot", COPILOT.replace("❯", "❯ prune"), {}), ("copilot", COPILOT.replace("❯", "❯\r\n  more"), {}), ("copilot", COPILOT, {"across": 7}), ("copilot", CODEX, {}),
        ):
            with self.subTest(tool=tool, text=text[-90:], place=place):
                self.assertFalse(rests.is_empty(tool, self.drawing(text, **place)))


class Closing(Started):
    def setUp(self):
        super().setUp()
        self.hosting.start(["/bin/sleep", "600"])
        self.sessions: list[Session] = []
        self.holds = False
        self.who = ME
        for patch in (
            mock.patch.dict(rests.READERS, {tool: lambda tool=tool: [one for one in self.sessions if one.tool == tool] for tool in rests.READERS}),
            mock.patch.object(caller, "find", side_effect=lambda: self.who),
            mock.patch.object(claude, "_entries", side_effect=lambda *_: [{"pid": 4242, "sessionId": OWN, "name": "plum"}]),
            mock.patch.object(role_holder, "holds", side_effect=lambda *_: self.holds),
            mock.patch.object(control, "reap"),
            mock.patch.object(engine, "folder", return_value=self.hosting.folder),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.enterContext(contextlib.chdir(self.workspace))

    def written(self):
        place = session.state_folder() / role.EVENTS
        return place.read_text().splitlines() if place.exists() else []

    def tab(self, tool="codex", text=CODEX, by=OWN, name="pear", group=Group.IDLE, talk=TALK, then="exec sleep 600"):
        handle = self.hosting.open(name, ["/bin/sh", "-c", f'printf %s "$1"; {then}', "sh", text], {}, place=self.workspace)
        if by:
            self.hosting.opened_by(handle, by)
        window = next(each for each in self.hosting.windows() if each.handle == handle)
        self.sessions.append(Session(group, tool, name, "", "", None, id=talk, pid=window.pane_pid, place=str(self.workspace)))
        pane = next(each.id for each in self.hosting.panes() if each.window == handle)
        wait_until(lambda: any(line.strip() for line in self.hosting.drawing(pane).lines), "the stand-in drew nothing")
        return handle

    def stop(self, name="pear", tool="codex", reason="its work is merged", tab=None):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            code = control.stop(name, tool, reason, tab)
        return code, said.getvalue()

    def open_tabs(self):
        return [window.handle for window in self.hosting.windows() if not window.ended]

    def refused(self, *words, **given):
        before = self.open_tabs(), self.written()
        code, said = self.stop(**given)
        self.assertEqual(code, 1, said)
        for word in words:
            self.assertIn(word, said)
        self.assertEqual((self.open_tabs(), self.written()), before)
        return said

    def test_a_session_closes_the_tab_that_it_opened_and_says_why(self):
        for tool, text in (("codex", CODEX), ("copilot", COPILOT)):
            with self.subTest(tool=tool):
                handle = self.tab(tool, text)
                pid = self.sessions[-1].pid
                code, said = self.stop(tool=tool)
                self.assertEqual(code, 0, said)
                self.assertNotIn(handle, self.open_tabs())
                self.assertNotIn(pid, processes.every())
                self.assertIn("It had no turn", said)
                record = json.loads(self.written()[-1])
                self.assertEqual([record[key] for key in ("event", "tool", "id", "reason", "by", "by_session")], ["stop", tool, TALK, "its work is merged", "plum", OWN])
                shown = cockpit_log.last()[-1]
                self.assertEqual([shown[key] for key in ("action", "who", "name", "reason")], ["close", "An agent", f"{tool} {handle.removeprefix('@')}", "its work is merged"])
                self.sessions.clear()

    def test_the_name_of_the_tab_finds_a_session_that_has_only_an_id(self):
        first = self.tab(name="codex")
        self.sessions[-1] = replace(self.sessions[-1], name=TALK)
        second = self.tab(name="codex", talk=OTHER)
        self.sessions[-1] = replace(self.sessions[-1], name=OTHER)
        ways = [f"--tab {handle.removeprefix('@')}" for handle in (first, second)]
        self.refused("2 open codex sessions have this name", *ways, name="codex")
        code, said = self.stop(name="codex", tab=int(second.removeprefix("@")))
        self.assertEqual(code, 0, said)
        self.assertEqual([first in self.open_tabs(), second in self.open_tabs()], [True, False])

    def test_a_tab_without_a_session_stays_open_and_counts_as_one_with_the_name(self):
        asks = self.tab(name="codex", text=HOOKS)
        self.sessions.clear()
        self.refused("a question of the tool is open in its tab", name="codex")
        rests_there = self.tab(name="codex")
        self.sessions[-1] = replace(self.sessions[-1], name=TALK)
        self.refused("2 open codex sessions have this name", name="codex")
        self.refused("a question of the tool is open in its tab", name="codex", tab=int(asks.removeprefix("@")))
        code, said = self.stop(name="codex", tab=int(rests_there.removeprefix("@")))
        self.assertEqual(code, 0, said)
        self.assertEqual(self.open_tabs(), [asks])

    def test_a_tab_without_a_session_and_without_a_question_is_named_as_not_proven(self):
        self.tab(name="codex")
        self.sessions.clear()
        self.refused("STEER-IT sees no session in its tab", name="codex")

    def test_with_activity_on_the_refusal_says_that_it_works_or_waits(self):
        self.tab(group=Group.UNKNOWN)
        with mock.patch.object(rests.consent, "read_sessions", return_value=True):
            self.assertNotIn("steer activity on", self.refused("it works on a turn now, or it waits for a person"))

    def test_only_the_opener_and_the_orchestrator_close_a_tab(self):
        for by in ("", OTHER):
            self.tab(by=by)
            generic = self.refused("only a person in a terminal, the Orchestrator or the Overseer can stop a session")
            self.assertEqual(generic, self.refused(name="pear"))
            self.holds = True
            self.assertEqual(self.stop()[0], 0)
            self.holds = False
            self.sessions.clear()
        self.assertEqual(self.refused(name="pear"), generic)
        self.tab()
        for who in (caller.Caller(), caller.Caller(codex_or_copilot=True), caller.Caller(process=(4243, 7))):
            self.who = who
            self.refused("steer stop" if who.codex_or_copilot else "only a person")

    def test_a_session_that_does_not_rest_stays(self):
        self.holds = True
        for number, (words, given) in enumerate((
            ("its input line holds text", {"text": CODEX_HOME}),
            ("a question of the tool is open", {"text": HOOKS}),
            ("a question of the tool is open", {"group": Group.WAITING}),
            ("it works on a turn now", {"group": Group.WORKING}),
            ("steer activity on", {"group": Group.UNKNOWN}),
            ("a command (", {"then": "sh -c 'sleep 600; :' & exec sleep 600"}),
        )):
            with self.subTest(words=words, given=given):
                self.tab(name=f"pear-{number}", **given)
                self.refused(words, name=f"pear-{number}")
                self.sessions.clear()

    def test_a_turn_that_begins_between_the_two_looks_keeps_the_tab(self):
        self.tab()
        looks = iter([Group.IDLE, Group.IDLE, Group.WORKING])
        one = self.sessions[0]
        with mock.patch.dict(rests.READERS, {"codex": lambda: [replace(one, group=next(looks))]}):
            self.refused("it works on a turn now")

    def test_two_sessions_with_one_name_close_only_by_their_tab_or_id(self):
        first, second = self.tab(), self.tab(talk=OTHER)
        numbers = [handle.removeprefix("@") for handle in (first, second)]
        self.refused("2 open codex sessions", *(f"--tab {number}" for number in numbers))
        self.holds = True
        self.refused("runs in tab 999", tab=999)
        self.assertEqual(self.stop(tab=int(numbers[1]))[0], 0)
        self.assertEqual((first in self.open_tabs(), second in self.open_tabs()), (True, False))

    def test_the_close_takes_back_a_question_without_an_answer_and_names_files_without_a_commit(self):
        self.tab()
        asked = person_box.begin("codex", TALK).name
        person_box.add(asked, person_box.Task("answer", "Which colour?", opened_at=person_box.stamp_now()))
        (self.workspace / "new.txt").write_text("work")
        with mock.patch.object(restart.readers, "git", return_value="?? new.txt\n"):
            code, said = self.stop()
        self.assertEqual(code, 0, said)
        self.assertIn("1 question to the person that had no answer is taken back", said)
        self.assertIn(f"1 changed file that no commit has stays in {self.workspace}", said)
        self.assertEqual([each.is_open for each in person_box.tasks(asked)], [False])

    def test_an_agent_has_to_say_why_and_stays_in_the_workspace(self):
        self.tab()
        self.refused("--reason TEXT", reason=None)
        with mock.patch.object(rests, "process_folder", return_value="/"):
            self.refused("runs outside this workspace")

    def test_a_tab_keeps_its_opener_over_a_new_start(self):
        self.assertTrue(up_tab.Tabs(self.hosting).start("fig", "copilot", ["/bin/sleep", "600"]))
        (window,) = self.hosting.windows()
        self.assertEqual(window.by, OWN)
        kept = kept_tabs._found(window, [])
        self.assertEqual(kept_tabs._sound(kept_tabs._entry(kept)).by, OWN)
        self.who = caller.Caller(person=True)
        self.assertTrue(up_tab.Tabs(self.hosting).start("lime", "copilot", ["/bin/sleep", "600"]))
        self.assertEqual([each.by for each in self.hosting.windows()], [OWN, ""])
