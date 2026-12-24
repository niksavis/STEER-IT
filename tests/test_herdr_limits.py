import itertools
import json
import os
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import herdr, opening, tab_screen
from steer_it.session import Group, Session, SourceError
from tests import test_needs
from tests.test_cockpit import one

READS = "#!/bin/sh\nread -r told < \"${0%/*}/$1\" && echo \"$told\"\n"
NO_PROGRAM = "no first line of a program\n"
TOO_LONG = "9" * 200_000


class Limits(unittest.TestCase):
    def setUp(self):
        for kept in (herdr.SILENT_UNTIL, herdr.LAST):
            self.addCleanup(kept.clear)
            kept.clear()
        inside = mock.patch.object(herdr, "inside", return_value=True)
        inside.start()
        self.addCleanup(inside.stop)

    def silent(self):
        return mock.patch.object(herdr.subprocess, "run", side_effect=subprocess.TimeoutExpired("herdr", 1))

    def answers(self, text):
        return mock.patch.object(herdr.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, text, ""))

    def test_a_notice_asks_for_attention_and_waits_only_a_short_time(self):
        with self.answers("{}") as run:
            herdr.notify("Session plum needs you", "-- steer restart plum")
        self.assertEqual(run.call_args.args[0][1:], ["notification", "show", "Session plum needs you", "--body=-- steer restart plum", "--sound=request"])
        self.assertEqual(run.call_args.kwargs["timeout"], herdr.QUICK_SECONDS)

    def test_each_call_that_the_cockpit_repeats_has_the_short_limit(self):
        pane = '{"result": {"agents": [{"pane_id": "w1:p1", "agent": "claude", "tab_id": "w1:t1", "agent_session": {"value": "pear"}}], "tabs": []}}'
        with self.answers(pane):
            herdr.with_waiting([one("pear")], "claude")
        for name, call in (
            ("screen", lambda: tab_screen.read_claude("w1:p1", "pear")),
            ("states", lambda: herdr.with_waiting([one("pear")], "claude")),
            ("places", opening.Opener()._read_herdr),
        ):
            with self.subTest(name=name), self.answers(pane) as run:
                call()
                self.assertGreaterEqual(run.call_count, 2)
                self.assertLessEqual({asked.kwargs["timeout"] for asked in run.call_args_list}, {herdr.QUICK_SECONDS})

    def test_a_silent_herdr_is_not_asked_again_at_once(self):
        with self.answers('{"result": {"agents": [], "tabs": []}}'):
            herdr.with_waiting([one("pear")], "codex")
        with self.silent() as run:
            for _ in range(3):
                self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
                herdr.with_waiting([one("pear")], "codex")
            self.assertEqual(run.call_count, 1)
            with mock.patch.object(herdr.time, "monotonic", return_value=time.monotonic() + herdr.SILENT_FOR):
                self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
            self.assertEqual(run.call_count, 2)

    def test_one_silent_pane_does_not_stop_the_read_of_another(self):
        with self.silent():
            self.assertRaises(SourceError, herdr.screen, "w1:p2", "ansi", herdr.QUICK_SECONDS)
        with self.answers("text"):
            self.assertRaises(SourceError, herdr.screen, "w1:p2", "ansi", herdr.QUICK_SECONDS)
            self.assertEqual(herdr.screen("w1:p3", "ansi", herdr.QUICK_SECONDS), "text")

    def test_a_silent_herdr_does_not_hide_that_a_session_waits(self):
        blocked = '{"result": {"agents": [{"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": "id-pear"}}], "tabs": []}}'
        pear, fig = (Session(Group.IDLE, "codex", name, "orchard", "", None, id=f"id-{name}") for name in ("pear", "fig"))
        groups = lambda: [session.group for session in herdr.with_waiting([pear, fig], "codex")]
        with self.answers(blocked) as run:
            self.assertEqual(groups(), [Group.WAITING, Group.IDLE])
            self.assertEqual({asked.kwargs["timeout"] for asked in run.call_args_list}, {herdr.TIMEOUT_SECONDS})
        with self.silent():
            self.assertEqual(groups(), [Group.WAITING, Group.IDLE])
            with mock.patch.object(herdr.time, "monotonic", return_value=time.monotonic() + herdr.KNOWN_FOR):
                self.assertEqual(groups(), [Group.UNKNOWN, Group.IDLE])
                pear = replace(pear, group=Group.WAITING)
                self.assertEqual(groups(), [Group.WAITING, Group.IDLE])

    def test_a_wait_counts_when_only_the_tab_names_do_not_arrive(self):
        pear = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear")
        blocked = {"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": "id-pear"}}
        with mock.patch.object(herdr, "agents", return_value=[blocked]), mock.patch.object(herdr, "tab_labels", side_effect=SourceError("no answer")):
            self.assertEqual(herdr.with_waiting([pear], "codex")[0].group, Group.WAITING)

    def test_a_person_who_presses_enter_is_not_held_by_the_pause(self):
        with self.silent() as run:
            for go in (herdr.focus_pane, herdr.focus_pane, herdr.focus):
                self.assertRaises(SourceError, go, "w1:1")
        self.assertEqual([asked.kwargs["timeout"] for asked in run.call_args_list], [herdr.FOCUS_SECONDS] * 3)

    def test_a_broken_answer_counts_as_no_answer_and_the_last_known_states_stay(self):
        blocked = '{"result": {"agents": [{"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": "id-pear"}}], "tabs": []}}'
        pear = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear")
        broken = ("[" * 300_000, "", "[]", "3", '{"result": []}', '{"result": {}}', '{"result": {"agents": 3, "tabs": 3, "pane": 3}}', '{"result": {"agents": ["x"], "tabs": ["x"], "pane": "x"}}')
        opener = opening.Opener()
        with self.answers(blocked):
            opener._read_herdr()
            herdr.with_waiting([pear], "codex")
        for text in broken:
            with self.subTest(text=text[:60]), self.answers(text):
                opener._read_herdr()
                self.assertEqual(opener.places, {"id-pear": ("w1:t1", "w1:p1")})
                self.assertEqual([session.group for session in herdr.with_waiting([pear], "codex")], [Group.WAITING])
                self.assertEqual(herdr.unlisted(herdr.with_waiting([pear], "codex"), "codex", set()), [])
                self.assertEqual([(session.group, session.tab_name) for session in herdr.unlisted([], "codex", set())], [(Group.WAITING, "tab w1:t1")])
                self.assertRaises(SourceError, herdr.focused, "w1:p1")
                self.assertRaises(SourceError, herdr.tab_labels)

    def test_a_list_with_one_broken_entry_is_no_answer_and_a_known_wait_stays(self):
        entry = lambda name, **more: {"pane_id": f"w1:p-{name}", "agent": "codex", "agent_status": "idle", "tab_id": f"w1:t-{name}", "agent_session": {"value": f"id-{name}"}} | more
        good = lambda *agents: json.dumps({"result": {"agents": agents, "tabs": []}})
        pear, fig = (Session(Group.IDLE, "codex", name, "orchard", "", None, id=f"id-{name}") for name in ("pear", "fig"))
        groups = lambda: [session.group for session in herdr.with_waiting([pear, fig], "codex")]
        blocked = entry("pear", agent_status="blocked")
        cases = {
            "null beside a good one": (None, entry("fig")),
            "a session of a strange shape": (entry("pear", agent_status="blocked", agent_session={"value": ["x"]}), entry("fig")),
            "a session that is a text": (entry("pear", agent_status="blocked", agent_session="id-pear"), entry("fig")),
            "a state that is no text": (entry("pear", agent_status=["blocked"]), entry("fig")),
            "a tab that is no text": (entry("pear", tab_id=["x"]), entry("fig")),
            "a folder that is no text": (entry("pear", cwd=["x"]), entry("fig")),
        }
        for name, agents in cases.items():
            with self.subTest(name=name):
                herdr.LAST.clear()
                opener = opening.Opener()
                with self.answers(good(blocked)):
                    opener._read_herdr()
                    self.assertEqual(groups(), [Group.WAITING, Group.IDLE])
                with self.answers(good(*agents)):
                    opener._read_herdr()
                    self.assertEqual(groups(), [Group.WAITING, Group.IDLE])
                    self.assertEqual(opener.places, {"id-pear": ("w1:t-pear", "w1:p-pear")})
                    self.assertRaises(SourceError, herdr.session_places)
                with self.answers(good(entry("pear"), entry("fig", agent_status="blocked"))):
                    self.assertEqual(groups(), [Group.IDLE, Group.WAITING])

    def test_a_session_in_two_panes_waits_when_one_is_blocked_and_hides_no_wait_of_another(self):
        entry = lambda name, pane, status, **more: {"pane_id": pane, "agent": "codex", "agent_status": status, "tab_id": f"t-{pane}", "agent_session": {"value": f"id-{name}"}} | more
        names = ("pear", "fig", "plum")
        sessions = [Session(Group.IDLE, "codex", name, "orchard", "", None, id=f"id-{name}") for name in names]
        clock = [1000.0]
        self.enterContext(mock.patch.object(herdr.time, "monotonic", side_effect=lambda: clock[0]))

        def waiting(*agents):
            with self.answers(json.dumps({"result": {"agents": agents, "tabs": []}})):
                shown = herdr.with_waiting(sessions, "codex")
                self.assertNotIn(Group.UNKNOWN, [session.group for session in shown])
                return {session.name: session.pane for session in shown if session.group is Group.WAITING}, herdr.session_places()

        idle, second, fig = entry("pear", "p1", "idle"), entry("pear", "p3", "idle"), entry("fig", "p2", "blocked")
        self.assertEqual(waiting(idle, fig)[0], {"fig": "p2"})
        for later in (5, 45):
            clock[0] += later
            self.assertEqual(waiting(idle, second, fig)[0], {"fig": "p2"})
        self.assertEqual(waiting(idle, second, fig, entry("plum", "p4", "blocked"))[0], {"fig": "p2", "plum": "p4"})
        blocked = entry("pear", "p1", "blocked")
        for agents in ((blocked, second), (second, blocked)):
            with self.subTest(agents=agents):
                shown, places = waiting(*agents)
                self.assertEqual((shown, places["id-pear"]), ({"pear": "p1"}, ("t-p1", "p1")))
        without_a_tab = {"agent": "codex", "agent_session": {"value": "id-pear"}}
        for agents in ((blocked, without_a_tab), (without_a_tab, blocked)):
            with self.subTest(agents=agents):
                self.assertEqual(waiting(*agents)[0], {"pear": "p1"})

    def test_a_tab_list_with_a_broken_entry_is_no_answer(self):
        for tabs in ('[null, {"tab_id": "w1:t1", "label": "pear"}]', '[{"label": "x"}]', '[{"tab_id": "w1:t1", "label": ["x"]}]'):
            with self.subTest(tabs=tabs), self.answers(f'{{"result": {{"tabs": {tabs}}}}}'):
                self.assertRaisesRegex(SourceError, "no usable answer", herdr.tab_labels)

    def test_an_agent_without_a_tab_does_not_stop_the_reading_of_the_others(self):
        listed = '{"result": {"agents": [{"agent": "codex"}, {"agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": "id-pear"}}], "tabs": [{"tab_id": "w1:t1", "label": "pear"}]}}'
        pear = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear")
        with self.answers(listed):
            self.assertEqual([session.group for session in herdr.with_waiting([pear], "codex")], [Group.WAITING])
            self.assertEqual(herdr.session_places(), {"id-pear": ("w1:t1", "")})
            with mock.patch.object(herdr, "_tabs", return_value=[herdr.Tab("w1:t1", "pear", "codex")]):
                self.assertEqual(herdr.find("pear", "codex", {}), (herdr.Tab("w1:t1", "pear", "codex"), "id-pear"))

    def test_a_process_that_cannot_be_read_does_not_stop_the_reading_of_a_pane(self):
        class Deep:
            def __str__(self):
                raise RecursionError

        agent = {"agent": "codex", "pane_id": "w1:p1", "tab_id": "w1:t1", "cwd": "/orchard"}
        self.addCleanup(herdr.PROGRAMS.clear)
        for process, found in (({"pid": float("inf"), "name": "codex"}, []), ({"pid": 7, "name": Deep()}, []), ({"pid": 7, "name": "codex"}, [(7, "/orchard")])):
            herdr.PROGRAMS.clear()
            told = {"agents": [agent], "tabs": [], "process_info": {"foreground_processes": [process]}}
            with self.subTest(process=process["pid"]), mock.patch.object(herdr, "_ask", return_value=told):
                self.assertEqual([(session.pid, session.place) for session in herdr.unlisted([], "codex", set())], found)

    def test_a_new_tab_without_a_usable_answer_is_an_error_with_a_text_and_is_not_kept(self):
        with mock.patch.object(herdr, "_saved", side_effect=AssertionError("kept")):
            for said in ("{}", "3", '{"tab": {"tab_id": "w1:t1"}}', '{"tab": {"tab_id": 3}, "root_pane": {"pane_id": "w1:p1"}}', '{"tab": {"tab_id": "w1:t1"}, "root_pane": {"pane_id": 3}}'):
                with self.subTest(said=said), self.answers(f'{{"result": {said}}}') as run:
                    self.assertRaisesRegex(SourceError, "no usable answer", herdr.open_tab, "pear", "codex", "codex")
                    self.assertEqual(run.call_count, 1)

    def test_an_answer_that_is_not_utf_8_is_no_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / "herdr"
            program.write_text("#!/bin/sh\nprintf 'plum \\377'\n")
            program.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{folder}:{os.environ['PATH']}"}):
                self.assertRaises(SourceError, herdr.screen, "w1:p1", "text")
                self.assertRaises(SourceError, herdr.agents)

    def test_one_silent_herdr_does_not_stop_the_question_to_another_with_the_same_pane(self):
        first, second = ({"HERDR_SOCKET_PATH": f"/none/{name}.sock"} for name in ("first", "second"))
        with self.silent():
            self.assertRaises(SourceError, herdr.focused, "w1:p1", first)
        with self.answers('{"result": {"pane": {"focused": true}}}') as run:
            self.assertRaises(SourceError, herdr.focused, "w1:p1", first)
            self.assertTrue(herdr.focused("w1:p1", second))
            with mock.patch.dict(os.environ, first):
                self.assertRaises(SourceError, herdr.focused, "w1:p1")
            self.assertEqual(run.call_count, 1)

    def herdr_is(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        program = Path(folder.name) / "herdr"
        program.write_text(text)
        program.chmod(0o755)
        self.enterContext(mock.patch.dict(os.environ, {"PATH": folder.name}))

    def no_command_takes(self, pane):
        self.herdr_is("#!/bin/sh\necho started\n")
        self.assertEqual(herdr.screen("w1:p1", "text"), "started\n")
        for call in (herdr.focus_pane, lambda given: herdr.screen(given, "text"), herdr.commands):
            self.assertRaisesRegex(SourceError, "could not start", call, pane)
        herdr.LAST["states"] = [{"agent": "codex", "agent_status": "idle", "tab_id": "w1:t1", "pane_id": pane}], {}, time.monotonic()
        self.assertEqual(herdr.unlisted([one("pear")], "codex", set()), [])
        herdr.LAST["states"][0][0]["agent_status"] = "blocked"
        self.assertEqual([(row.group, row.tab_name) for row in herdr.unlisted([one("pear")], "codex", set())], [(Group.WAITING, "tab w1:t1")])

    def test_a_herdr_that_cannot_start_is_no_answer_and_hides_no_wait(self):
        pear = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear")
        with self.answers('{"result": {"agents": [{"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "agent_session": {"value": "id-pear"}}], "tabs": []}}'):
            opener = opening.Opener()
            opener._read_herdr()
            self.assertEqual(herdr.with_waiting([pear], "codex")[0].group, Group.WAITING)
        self.herdr_is(NO_PROGRAM)
        self.assertRaisesRegex(SourceError, "could not start", herdr.agents)
        self.assertEqual(herdr.with_waiting([pear], "codex")[0].group, Group.WAITING)
        opener._read_herdr()
        self.assertEqual(opener.places, {"id-pear": ("w1:t1", "w1:p1")})

    def test_a_pane_id_that_is_too_long_for_a_command_is_no_answer(self):
        self.no_command_takes(TOO_LONG)

    def test_a_pane_id_with_characters_that_no_command_takes_is_no_answer(self):
        for code in (0xD800, 0):
            with self.subTest(code=code):
                self.no_command_takes(f"w1:p{chr(code)}")

    def test_the_cockpit_shows_who_waits_and_goes_on_with_each_of_them(self):
        for name, program, pane in (("program", NO_PROGRAM, ""), ("length", READS, TOO_LONG), ("characters", READS, f"w1:p{chr(0xD800)}")):
            with self.subTest(name=name):
                desk = test_needs.NeedsCommand()
                self.addCleanup(desk.doCleanups)
                desk.setUp()
                (desk.root / ".codex").mkdir()
                desk.fake_claude(json.dumps([test_needs.session(1, "lime", status="waiting", waitingFor="permission prompt")]))
                place = desk.root / "bin"
                (place / "agent").write_text(json.dumps({"result": {"agents": [{"agent": "codex", "tab_id": "w1:t1", "pane_id": pane}, {"agent": "claude", "tab_id": "w1:t2", "pane_id": pane, "agent_session": {"value": "id-1"}}]}}) + "\n")
                (place / "tab").write_text('{"result": {"tabs": []}}\n')
                (place / "herdr").write_text(program)
                (place / "herdr").chmod(0o755)
                process, reader, _, _ = desk.watch(columns=160, HERDR_ENV="1", HERDR_TAB_ID="w1:t9")
                desk.screen_until(reader, "lime", "permission prompt", "[?] all keys")
                if pane:
                    os.write(reader, b"\r")
                    desk.screen_until(reader, "Herdr did not go there")
                    os.write(reader, b" ")
                    desk.screen_until(reader, "lime", "permission prompt", "[?] all keys")
                desk.quit(process, reader)

    def test_the_cockpit_shows_a_blocked_pane_that_no_command_can_reach(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                desk = test_needs.NeedsCommand()
                self.addCleanup(desk.doCleanups)
                desk.setUp()
                (desk.root / f".{tool}").mkdir()
                place = desk.root / "bin"
                (place / "agent").write_text(json.dumps({"result": {"agents": [{"agent": tool, "agent_status": "blocked", "tab_id": "w1:t1", "pane_id": TOO_LONG}]}}) + "\n")
                (place / "tab").write_text('{"result": {"tabs": []}}\n')
                (place / "herdr").write_text(READS)
                (place / "herdr").chmod(0o755)
                process, reader, _, _ = desk.watch(columns=80, HERDR_ENV="1", HERDR_TAB_ID="w1:t9")
                desk.screen_until(reader, "is waiting", "1 session", "tab w1:t1", tool)
                desk.quit(process, reader)

    def test_the_cockpit_draws_no_control_character_of_a_tab_and_stays_open(self):
        for ends, where in itertools.product(("\x1b]0;OWNED\x07", chr(0xD800)), ("id", "label")):
            tab, label = (f"w1:t1{ends}", None) if where == "id" else ("w1:t1", f"plum{ends}")
            with self.subTest(where=where, ends=ascii(ends)):
                desk = test_needs.NeedsCommand()
                self.addCleanup(desk.doCleanups)
                desk.setUp()
                (desk.root / ".codex").mkdir()
                place = desk.root / "bin"
                (place / "agent").write_text(json.dumps({"result": {"agents": [{"agent": "codex", "agent_status": "blocked", "tab_id": tab, "pane_id": "w1:p1", "cwd": f"/work/orchard{ends}"}]}}) + "\n")
                (place / "tab").write_text(json.dumps({"result": {"tabs": [{"tab_id": tab, "label": label}]}}) + "\n")
                (place / "herdr").write_text(READS)
                (place / "herdr").chmod(0o755)
                process, reader, _, _ = desk.watch(columns=160, HERDR_ENV="1", HERDR_TAB_ID="w1:t9")
                drawn = desk.screen_until(reader, "is waiting", "tab w1:t1", "the tab plum" if label else "the tab w1:t1", "[?] all keys")
                self.assertNotIn("\x1b]0;OWNED", drawn)
                desk.quit(process, reader)

    def test_an_answer_ends_the_pause(self):
        with self.silent():
            self.assertRaises(SourceError, herdr.agents, herdr.QUICK_SECONDS)
        with self.answers('{"result": {"agents": []}}'):
            herdr.agents()
            self.assertEqual(herdr.agents(herdr.QUICK_SECONDS), [])


if __name__ == "__main__":
    unittest.main()
