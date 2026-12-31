import contextlib
import io
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import (
    aside,
    beside,
    boxes,
    caller,
    claude,
    cli,
    cockpit_reach,
    cockpit_state,
    cockpit_words,
    delivery,
    entries,
    guard,
    half_way,
    herdr,
    mail,
    move,
    own_tab,
    ready,
    restart,
    role,
    role_holder,
    seat,
    seen,
    start_values,
    state,
    status,
    take_over,
    turn_end,
)
from steer_it.session import Group, Session, SourceError, state_folder
from tests import tool_settings
from tests.test_move import ATTACH, IDENTITY
from tests.test_own_tab import OwnTab
from tests.test_unknown_process import hidden

USED_BY = entries.used_by


class TakeOver(OwnTab):
    def setUp(self):
        super().setUp()
        (self.root / ".git").mkdir()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        self.codex = self.patched(role.codex, "read", return_value=[])
        self.copilot = self.patched(role.needs.copilot, "read", return_value=[])

    def take(self, *answers, role="worker", person=True, name="plum"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(restart.sys, "stdin", mock.Mock(isatty=lambda: person)), mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = restart.take(name, role=role)
        return code, out.getvalue(), err.getvalue()

    def as_agent(self, role):
        own, session = [os.getpid(), seat.started(os.getpid())], f"caller-{role}"
        if role == "worker" and not entries.read(session):
            entries.enter(*entries.add(session, tool="claude", folder=str(self.root), role=role, conversation=session))
        if role != "worker":
            self.known_as(role, session, own)
        self.patched(claude, "_entries", side_effect=lambda *given, real=claude._entries, **more: [*real(*given, **more), {"pid": own[0], "sessionId": session, "name": session}])
        self.patched(caller, "find", return_value=caller.Caller(process=(own[0], own[1])))
        self.patched(restart.resolver, "workspace", return_value=self.root)
        self.patched(entries, "used_by", side_effect=lambda pid: pid == os.getpid() or USED_BY(pid))

    def known_as(self, role, session, process):
        if role == "orchestrator":
            self.older(role_holder.FILE, {"id": session, "process": process})
            return
        self.older(role_holder.OVERSEERS, {session: process})
        self.in_the_seat(session, process)

    def in_the_seat(self, session, process):
        seat._put({"session": session, "host": seat.here(), "lease_until": (seat._now() + seat.RENEW).isoformat(), "pid": process[0], "pid_start": process[1]})

    def started_as(self, role, *options):
        self.pid = self.window_in_tab(*options)
        start_values.taken(IDENTITY, [self.pid, move._began(self.pid)], role, start_values.words(self.pid))
        self.known_as(role, IDENTITY, [self.pid, seat.started(self.pid)])

    def answers(self, err):
        code = err.partition("steer ready ")[2][:8]
        pid = entries.read("plum")["process"]["pid"] if entries.read("plum") else self.pid
        with mock.patch.object(caller, "find", return_value=caller.Caller(process=(pid, seat.started(pid)))), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return ready.answer(code)

    def taken(self, role="worker"):
        self.pid = self.window_in_tab()
        code, out, err = self.take("y", role=role)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertNotIn("came back without", out)
        self.assertNotIn("cannot see if this came back", out)
        entry = entries.read("plum")
        self.settles(entry["process"]["pid"])
        return entry

    def settles(self, pid):
        self.status(pid, move._began(pid))
        self.turn(mock.Mock(pid=pid))

    def test_a_person_takes_over_a_session_and_its_process_holds_the_role(self):
        entry = self.taken()
        process = (entry["process"]["pid"], entry["process"]["began"])
        self.assertEqual((entries.state(entry), entry["role"], entry["conversation"], entry["number"]), (entries.RUNS, "worker", IDENTITY, 1))
        self.assertEqual(role_holder.who(process)["name"], "plum")
        ((_, *words),) = self.tab_calls()
        settings = json.loads(words[words.index("--settings") + 1])
        self.assertEqual(words[:2], ["--resume", IDENTITY])
        self.assertIn("--name=plum", words)
        self.assertEqual(settings["env"]["BASICLY_TRACKER_SESSION"], "plum")
        self.assertTrue({"SessionStart", "UserPromptSubmit", "Stop"} <= settings["hooks"].keys())
        self.assertNotIn(entry["key"] or "no key", " ".join(words))

    def cockpit(self):
        run = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run}))
        listener = cockpit_state.Listener()
        self.addCleanup(listener.close)
        self.enterContext(mock.patch.object(listener.actions, "ask", return_value={"chosen": "plum"}))
        return listener

    def asks_the_cockpit(self, listener):
        pid = next(each["pid"] for each in claude._entries() if each["sessionId"] == IDENTITY)
        began = seat.started(pid)
        listener.publish({"page": "list"}, [Session(Group.IDLE, "claude", "plum", "", "", None, id=IDENTITY, pid=pid)])
        told = []
        for line in (cockpit_state.LINE, b'{"op": "choose", "name": "plum"}\n'):
            with mock.patch.object(caller, "of", return_value=caller.Caller(process=(pid, began))), socket.socket(socket.AF_UNIX) as own:
                own.settimeout(10)
                own.connect(str(cockpit_reach.place() / "socket"))
                own.sendall(line)
                told.append(json.loads(own.makefile("rb").readline()))
        return told

    def test_an_orchestrator_reads_the_screen_and_chooses_a_row_after_a_restart(self):
        self.started_as("orchestrator")
        listener = self.cockpit()
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"chosen": "plum"}])
        code, out, err = self.run_it("y")
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 1), out + self.tab.text)
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"chosen": "plum"}])

    def test_an_overseer_reads_the_screen_only_while_it_has_the_seat(self):
        self.started_as("overseer")
        listener = self.cockpit()
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"code": cockpit_words.ONLY_LEAD}])
        self.in_the_seat("another", [self.pid, seat.started(self.pid)])
        self.assertEqual(self.asks_the_cockpit(listener), [{"code": cockpit_words.ONLY}, {"code": cockpit_words.ONLY_LEAD}])

    def test_a_worker_reads_no_screen_and_chooses_no_row_after_a_takeover(self):
        pid = self.taken()["process"]["pid"]
        self.in_the_seat(IDENTITY, [pid, seat.started(pid)])
        self.assertEqual(self.asks_the_cockpit(self.cockpit()), [{"code": cockpit_words.ONLY}, {"code": cockpit_words.ONLY_LEAD}])

    def test_only_the_orchestrator_that_steer_it_started_takes_over_a_session(self):
        self.pid = self.window_in_tab()
        only = "only a person in a terminal, or the Orchestrator that STEER-IT knows, can take over a session"
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.assertIn(only, self.take(person=False)[2])
        self.as_agent("worker")
        for listed in ("worker", "orchestrator", "overseer"):
            entries._write(entries.read("caller-worker") | {"role": listed})
            with self.subTest(listed=listed):
                self.assertIn(only, self.take(person=False)[2])
        entries.place("caller-worker").unlink()
        self.as_agent("overseer")
        self.assertIn(only, self.take(person=False)[2])
        self.assertTrue(move._began(self.pid))
        self.assertIsNone(entries.read("plum"))

    def test_nobody_makes_a_running_session_the_overseer_and_the_output_names_the_way(self):
        self.pid = self.window_in_tab()
        for who in ("a person", "orchestrator", "overseer"):
            if who != "a person":
                self.as_agent(who)
            for lead in ("overseer", "Orchestrator"):
                code, out, err = self.take("y", role=lead, person=who == "a person")
                with self.subTest(who=who, lead=lead):
                    self.assertEqual((code, out, entries.read("plum"), self.tab_calls()), (1, "", None, []))
                    self.assertIn(f"nothing changed. A session that runs already can only get the role worker or orchestrator. For the role {lead}, end this session and start a new one: steer start plum --role {lead}", err)
                    self.assertEqual(entries.now(entries.process(self.pid)), entries.RUNS)

    def leads(self):
        return role_holder.leads((self.pid, seat.started(self.pid)), claude._entries())

    def appoint(self, *answers, **how):
        return self.take(*answers, role="orchestrator", **how)

    def test_a_person_makes_a_running_session_the_orchestrator_and_nothing_ends_or_opens(self):
        self.pid = self.window_in_tab()
        self.assertFalse(self.leads())
        code, out, err = self.appoint("y")
        self.assertEqual((code, err, self.tab_calls()), (0, "", []))
        self.assertIn("plum is the Orchestrator now.", out)
        self.assertTrue(self.leads())
        self.assertEqual(entries.now(entries.process(self.pid)), entries.RUNS)
        code, out, err = self.appoint()
        self.assertEqual((code, out, err), (0, "plum is the Orchestrator already. Nothing changed.\n", ""))

    def test_the_role_stays_with_the_conversation_when_its_process_ended_and_a_new_one_runs(self):
        self.pid = self.window_in_tab()
        self.assertEqual(self.appoint("y")[0], 0)
        os.kill(self.pid, signal.SIGTERM)
        self.pid = self.window_in_tab()
        self.assertTrue(self.leads())

    def test_a_person_who_says_no_changes_nothing(self):
        self.pid = self.window_in_tab()
        code, out, err = self.appoint("n")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Nothing changed.", out)
        self.assertFalse((state_folder() / role_holder.FILE).exists())

    def test_no_agent_and_no_script_makes_a_session_the_orchestrator(self):
        self.pid = self.window_in_tab()
        for who in ("no terminal", "worker", "overseer", "orchestrator"):
            if who != "no terminal":
                self.as_agent(who)
            before = (state_folder() / role_holder.FILE).read_text() if who == "orchestrator" else None
            for person in (False, True) if who != "no terminal" else (False,):
                code, out, err = self.appoint("y", person=person)
                with self.subTest(who=who, terminal=person):
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("Only a person in a terminal gives the role orchestrator. Run it in a terminal yourself: steer move plum --role orchestrator", err)
            self.assertEqual((state_folder() / role_holder.FILE).read_text() if before else None, before)
        self.assertFalse(self.leads())

    def test_a_second_orchestrator_is_refused(self):
        self.pid = self.window_in_tab()
        self.older(role_holder.FILE, {"id": "another", "process": [os.getpid(), seat.started(os.getpid())]})
        code, out, err = self.appoint("y")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("The process of the last Orchestrator still runs", err)
        self.older(role_holder.FILE, {"id": "another", "process": [self.pid, 1]})
        with mock.patch.object(role, "_live", return_value=[Session(Group.IDLE, "claude", "Orchestrator", "orchard", "text", 1, id="another")]):
            code, out, err = self.appoint("y")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Another session is the Orchestrator: Orchestrator. One runs at a time. End that one first: steer stop Orchestrator", err)
        self.assertFalse(self.leads())

    def test_a_session_that_changed_while_the_question_was_open_does_not_get_the_role(self):
        self.pid = self.window_in_tab()
        with mock.patch.object(move, "_proven", side_effect=[move._began(self.pid), "1"]):
            code, _, err = self.appoint("y")
        self.assertEqual(code, 1)
        self.assertIn("plum is another session now than before the question", err)
        self.assertFalse(self.leads())

    def test_a_session_with_another_role_or_another_state_folder_does_not_get_the_role(self):
        self.pid = self.window_in_tab()
        with mock.patch.object(entries, "used_by", return_value=False):
            self.assertIn("uses another STEER-IT state folder", self.appoint("y")[2])
        with mock.patch.object(role_holder, "known_roles", return_value={"overseer": "overseers.json"}):
            self.assertIn("overseers.json knows plum as overseer, and a session keeps its role", self.appoint("y")[2])
        self.assertIn("0 running Claude Code sessions have the name pear", self.appoint("y", name="pear")[2])
        self.assertFalse(self.leads())

    def test_the_command_line_names_the_way_to_a_lead_role(self):
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["steer", "move", "plum", "--role", "overseer"]), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(), 1)
        self.assertIn("steer start plum --role overseer", err.getvalue())

    def test_the_orchestrator_takes_over_a_worker_after_its_answer(self):
        self.pid = self.window_in_tab()
        self.screen.return_value = ("─────\n ❯ \n─────\n  ", "w1:p1")
        self.as_agent("orchestrator")
        code, _, err = self.take(person=False)
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.take(person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertEqual((entries.read("plum")["role"], entries.state(entries.read("plum"))), ("worker", entries.RUNS))

    def test_a_session_that_was_in_the_background_goes_on_in_its_tab_under_its_id(self):
        self.job(ATTACH, "--model", "small")
        self.pid = self.window_in_tab()
        self.screen.return_value = ("─────\n ❯ \n─────\n  ", "w1:p1")
        self.assertIn("would open a copy of it under another id", self.run_it()[2])
        self.as_agent("orchestrator")
        _, _, err = self.take(person=False)
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.take(person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        entry = entries.read("plum")
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry), len(self.tab_calls())), ("worker", IDENTITY, entries.RUNS, 1))
        self.settles(entry["process"]["pid"])
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=True)):
            code, _, err = self.run_it("y")
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2))

    def test_a_copy_after_a_takeover_gets_no_role_and_the_conversation_keeps_its_way_back(self):
        self.pid = self.window_in_tab()
        self.copied(lambda: self.take("y"), "worker", 1)

    def test_a_copy_after_a_restart_gets_no_role_and_the_conversation_keeps_its_way_back(self):
        self.taken()
        self.copied(lambda: self.run_it("y"), "worker", 2)

    def copied(self, starts, role, calls):
        self.touch("copies")
        with self.seen_within(1.0, after=lambda: any((each["pid"], each["sessionId"]) == (self.entered()["process"]["pid"], "copy") for each in claude._entries())):
            code, out, err = starts()
        self.assertEqual((code, len(self.tab_calls())), (1, calls), out + self.tab.text)
        self.assertNotIn("goes on with the same conversation", out)
        copy, entry = self.started(), entries.read("plum")
        self.assertIsNone(role_holder.who((copy, seat.started(copy))))
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry)), (role, IDENTITY, entries.ENDED))
        self.assertIn(f"opened a copy of its conversation in place of it. The id of the session is {IDENTITY}, the id of the copy is copy.", err)
        self.assertIn("End the copy in its tab first. The conversation is saved. Try again with: steer restart plum", err)
        os.kill(copy, signal.SIGKILL)
        (self.root / "copies").unlink()
        self.until(lambda: not own_tab._holds(own_tab.Tab(**entry["tab"])))
        code, out, err = self.run_it()
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", calls + 1), out + self.tab.text)
        entry = entries.read("plum")
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry)), (role, IDENTITY, entries.RUNS))

    def test_a_process_whose_conversation_nobody_saw_holds_no_role(self):
        self.pid = self.window_in_tab()
        with mock.patch.object(role_holder, "shows", side_effect=SourceError("the list of Claude Code is not readable")), self.seen_within(0.5, after=self.entered):
            code, out, err = self.take("y")
            self.assertEqual(code, 1, out)
            self.assertIn("the list of Claude Code is not readable", err)
            entry = self.entered()
            process = (entry["process"]["pid"], entry["process"]["began"])
            self.assertIsNone(role_holder.who(process))
        self.until(lambda: role_holder.who(process))
        self.assertEqual(role_holder.who(process)["role"], "worker")

    def test_a_copy_that_nobody_looked_at_holds_no_role_and_steer_ends_nothing(self):
        self.touch("copies")
        self.pid = self.window_in_tab()
        with mock.patch.object(restart, "_seen_there", side_effect=lambda *_: self.entered() and os.kill(os.getpid(), signal.SIGINT)), self.assertRaises(KeyboardInterrupt):
            self.take("y")
        entry = self.entered()
        copy = entry["process"]["pid"]
        self.assertEqual(entries.state(entry), entries.RUNS)
        self.until(lambda: any((each["pid"], each["sessionId"]) == (copy, "copy") for each in claude._entries()))
        self.assertIsNone(role_holder.who((copy, seat.started(copy))))
        code, out, err = self.run_it("y")
        self.assertEqual((code, len(self.tab_calls())), (1, 1), out)
        self.assertIn(f"its process {copy} does not show the conversation {IDENTITY}, so it holds no role", err)
        self.assertIn("End it in its tab first, then run: steer restart plum", err)
        os.kill(copy, signal.SIGKILL)
        (self.root / "copies").unlink()
        self.until(lambda: not own_tab._holds(own_tab.Tab(**entry["tab"])))
        code, out, err = self.run_it()
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2), out + self.tab.text)
        process = entries.read("plum")["process"]
        self.assertEqual(role_holder.who((process["pid"], process["began"]))["role"], "worker")

    def test_a_seen_process_keeps_its_role_under_a_new_conversation(self):
        entry = self.taken()
        process = entry["process"]["pid"]
        with mock.patch.object(claude, "_entries", return_value=[{"pid": process, "sessionId": "after-a-clear", "name": "plum"}]):
            self.assertEqual(role_holder.who((process, entry["process"]["began"]))["role"], "worker")

    def test_the_conversation_in_another_process_is_no_success(self):
        self.touch("copies")
        self.pid = self.window_in_tab()
        with mock.patch.object(own_tab, "runs", side_effect=[False, *[True] * 99]), mock.patch.object(restart, "SEEN_WITHIN", 1.0):
            code, out, _ = self.take("y")
        self.assertEqual(code, 1, out)

    def entered(self):
        self.until(lambda: (entries.read("plum") or {}).get("process"))
        return entries.read("plum")

    def test_the_overseer_restarts_the_orchestrator_after_its_answer(self):
        tracked = "'" + json.dumps({"env": {"BASICLY_TRACKER_SESSION": "plum"}}) + "'"
        self.started_as("orchestrator", "--agents", """'{"lead": {}}'""", "--agent", "lead", "--autocompact", "300k", "--name", "plum", "--settings", tracked)
        self.as_agent("overseer")
        code, _, err = self.run_it(person=False)
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.run_it(person=False)[0], 1)
        self.assertEqual(self.answers(err), 1)
        code, _, err = self.run_it(person=False)
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.run_it(person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        ((_, *words),) = self.tab_calls()
        self.assertEqual((words[:2], words[words.index("--agent") + 1], json.loads(words[words.index("--settings") + 1])["env"]["BASICLY_TRACKER_SESSION"]), (["--resume", IDENTITY], "lead", "plum"))
        self.assertIn("--name=plum", words)
        self.assertIn("300k", " ".join(words))
        self.assertNotIn("came back without", out)
        self.assertNotIn("cannot see", out)
        now = next(each["pid"] for each in claude._entries() if each["sessionId"] == IDENTITY)
        self.assertNotEqual(now, self.pid)
        self.assertTrue(role_holder.leads((now, seat.started(now)), claude._entries()))
        self.assertIsNone(entries.read("plum"))

    def test_a_session_that_came_back_without_steer_it_is_named_with_the_repair_that_works(self):
        entry = self.taken()
        process = entry["process"]
        entries._write(entry | {"process": process | {"began": process["began"] - 1}})
        repair = "its role worker is not proven, because STEER-IT did not open this process. A person repairs it in a terminal: steer move plum --role worker"
        running = Session(Group.IDLE, "claude", "plum", "", "", None, id=IDENTITY, pid=process["pid"])
        with mock.patch.object(status.start_values, "compare", return_value=None):
            self.assertIn(repair, status.report([(running, running)], {}, time.time()))
            self.assertNotIn("plum", status.report([(running, replace(running, name=""))], {}, time.time()))
        with mock.patch.object(claude, "saved", return_value={"name": "pear"}):
            self.assertIn("give it the name plum again with /rename plum in its tab, then run in another terminal: steer move plum --role worker", role_holder.not_proven(IDENTITY, process["pid"]))
        self.assertEqual(role_holder.not_proven("another conversation", process["pid"]), "")
        code, out, err = self.take("y")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        now = entries.read("plum")
        self.assertEqual((now["number"], entries.state(now), role_holder.not_proven(IDENTITY, now["process"]["pid"])), (2, entries.RUNS, ""))

    def test_a_damaged_entry_stops_only_its_own_session(self):
        damaged = entries.place("other")
        damaged.parent.mkdir(parents=True, exist_ok=True)
        damaged.write_text("{")
        entry = self.taken()
        code, out, err = self.run_it("y")
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2), out + self.tab.text)
        running = entries.read("plum")["process"]
        self.assertNotEqual(running, entry["process"])
        self.settles(running["pid"])
        entries.place("plum").write_text("{")
        for command in (lambda: self.run_it("y"), lambda: self.take("y")):
            code, _, err = command()
            self.assertEqual((code, len(self.tab_calls()), entries.now(running)), (1, 2, entries.RUNS))
            self.assertIn("A person moves it aside in a terminal, and it is kept: steer set-aside plum", err)

    def test_a_file_damaged_after_the_question_ends_nothing(self):
        process = self.taken()["process"]
        real = restart._asked

        def damages(offer):
            entries.place("plum").write_text("{")
            return real(offer)

        with mock.patch.object(restart, "_asked", side_effect=damages):
            code, _, err = self.run_it("y")
        self.assertEqual((code, len(self.tab_calls()), entries.now(process)), (1, 1, entries.RUNS))
        self.assertIn("steer set-aside plum", err)

    def test_a_listed_session_with_a_new_name_is_restarted_only_under_the_name_of_the_list(self):
        entry = self.taken()
        path = self.root / "listed" / f"{entry['process']['pid']}.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"name": "peach"}))
        for given in ("", "worker"):
            err = io.StringIO()
            with self.subTest(given), mock.patch.object(restart.sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch("builtins.input", return_value="y"), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(restart.run("peach", role=given), 1)
                self.assertIn("has this session under the name plum. Give it that name again with /rename plum in its tab, then run: steer restart plum", err.getvalue())
        self.assertEqual((entries.read("plum"), entries.read("peach"), len(self.tab_calls()), entries.state(entry)), (entry, None, 1, entries.RUNS))

    def put_aside(self, person=True):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=person)), mock.patch.object(aside.sys, "stdin", mock.Mock(isatty=lambda: person)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return aside.run("other"), out.getvalue(), err.getvalue()

    def other(self, damaged=False):
        place = entries.place("other")
        place.unlink(missing_ok=True)
        entries.give_up(entries.add("other", tool="claude", folder=str(self.root), role="worker", conversation="other-one"))
        if damaged:
            place.write_text("{")
        return place.read_bytes()

    def test_only_a_person_takes_a_session_off_the_list(self):
        for damaged in (False, True):
            before = self.other(damaged)
            for who in (None, "orchestrator", "overseer"):
                if who:
                    self.as_agent(who)
                out, err = io.StringIO(), io.StringIO()
                with self.subTest(damaged=damaged, who=who), mock.patch.object(caller, "find", caller.find if who else mock.Mock(return_value=caller.Caller())), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual((aside.run("other"), out.getvalue(), entries.place("other").read_bytes()), (1, "", before))
                    self.assertIn("Run it in a terminal yourself: steer set-aside other", err.getvalue())
            code, out, err = self.put_aside()
            self.assertEqual((code, err), (0, ""))
            if damaged:
                self.assertFalse(entries.place("other").exists())
                self.assertEqual([each.read_bytes() for each in entries.folder().parent.glob("set-aside/other.*")], [before])
                self.assertIn("that session may still run under another name", out)
            else:
                self.assertEqual(entries.state(entries.read("other")), entries.CLOSED)
                self.assertIn("claude --resume other-one", out)

    def test_an_entry_stays_while_claude_code_shows_its_session(self):
        same, name = {"sessionId": "other-one", "name": "other"}, {"sessionId": "new-one", "name": "other"}
        for damaged, shown, words in (
            (False, same, "steer move other --role worker"),
            (False, same | {"name": "new"}, "with the conversation of other (new, process"),
            (False, name, "with the name of other (other, process"),
            (True, same, "with the name of other (other, process"),
        ):
            before = self.other(damaged)
            with self.subTest(damaged=damaged, shown=shown):
                with mock.patch.object(claude, "_entries", return_value=[shown | {"pid": os.getpid()}]):
                    code, out, err = self.put_aside()
                self.assertEqual((code, out, entries.place("other").read_bytes()), (1, "", before))
                self.assertIn(words, err)
                self.assertIn("then run: steer set-aside other", err)
                self.assertEqual(self.put_aside()[0], 0)

    def test_an_entry_stays_when_claude_code_does_not_answer(self):
        for damaged in (False, True):
            for wrong in (SourceError("no answer"), claude.NotInstalled("not there"), PermissionError("not yours")):
                before = self.other(damaged)
                with self.subTest(damaged=damaged, wrong=wrong), mock.patch.object(claude, "_entries", side_effect=wrong):
                    code, out, err = self.put_aside()
                    self.assertEqual((code, out, entries.place("other").read_bytes()), (1, "", before))
                    self.assertIn("steer set-aside other", err)

    def test_a_taken_session_has_an_open_box_and_keeps_it_over_a_restart(self):
        self.taken()
        mail.make("O1")
        key, _ = mail.send("O1", "plum", mail.QUESTION, "which tree?")
        mail.carry({})
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertEqual((mail._box("plum")["closed"], boxes.waiting("plum"), mail.is_over("O1", key)), (None, 1, False))

    def test_a_takeover_says_what_the_box_of_an_ended_session_with_that_name_holds(self):
        self.pid = self.window_in_tab()
        entries.give_up(entries.add("plum", tool="claude", folder=str(self.root), role="worker", conversation="other-one"))
        mail.make("O1")
        before = entries.place("plum").read_bytes()
        for number, words in ((0, "which ended. End this session"), (1, "which ended, and its box holds 1 open message that steer set-aside ends. End this session"), (2, "its box holds 2 open messages that"), (None, "cannot read how many open messages its box holds. End this session")):
            if number:
                mail.send("O1", "plum", mail.NOTE, f"note {number}")
                mail.carry({})
            with self.subTest(number), mock.patch.object(boxes, "waiting", boxes.waiting if number is not None else mock.Mock(return_value=None)):
                code, _, err = self.take("y")
                self.assertEqual((code, len(self.tab_calls()), entries.place("plum").read_bytes()), (1, 0, before))
                self.assertIn(words, err)
                self.assertIn("then run: steer set-aside plum", err)

    def test_nobody_takes_a_session_off_the_list_that_runs_or_may_run(self):
        entries.enter(*entries.add("other", tool="claude", folder=str(self.root), role="worker", conversation="other-one"))
        before = entries.read("other")
        self.assertEqual(self.put_aside()[0], 1)
        with mock.patch.object(entries, "now", return_value=entries.UNKNOWN):
            self.assertEqual(self.put_aside()[0], 1)
        self.assertEqual(entries.read("other"), before)

    def test_an_answer_counts_only_from_the_asked_process_with_its_code_and_for_15_minutes(self):
        own, other = (os.getpid(), seat.started(os.getpid())), (os.getppid(), seat.started(os.getppid()))
        first = ready.ask("plum", IDENTITY, own)
        code = ready.ask("plum", IDENTITY, own)

        start = time.time()

        def answered(process, words, later=0):
            with mock.patch.object(caller, "find", return_value=caller.Caller(process=process)), mock.patch.object(ready.time, "time", return_value=start + later), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return ready.answer(words) == 0, bool(ready.use("plum"))

        for process, words, later in ((other, code, 0), (None, code, 0), (own, first, 0), (own, "", 0), (own, code, 901)):
            with self.subTest(process=process, words=words, later=later):
                self.assertEqual(answered(process, words, later), (False, False))
        self.assertEqual(answered(own, code), (True, True))
        self.assertEqual((ready.use("plum"), answered(own, code)), ({}, (False, False)))

    def test_a_second_answer_does_not_renew_the_15_minutes(self):
        own, other = (os.getpid(), seat.started(os.getpid())), (os.getppid(), seat.started(os.getppid()))
        code, start = ready.ask("plum", IDENTITY, own), time.time()
        for later, taken in ((60, 0), (800, 0), (950, 0), (961, 1)):
            with self.subTest(later=later), mock.patch.object(caller, "find", return_value=caller.Caller(process=own)), mock.patch.object(ready.time, "time", return_value=start + later), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ready.answer(code), taken)
        answer = ready.use("plum")
        for later, conversation, process, holds in ((950, IDENTITY, own, True), (961, IDENTITY, own, False), (950, "another", own, False), (950, IDENTITY, other, False)):
            with self.subTest(later=later, conversation=conversation, process=process), mock.patch.object(ready.time, "time", return_value=start + later):
                self.assertEqual(ready.given(answer, conversation, process), holds)

    def test_an_answer_counts_for_one_attempt_of_a_session_with_the_right(self):
        entry = self.taken()
        self.as_agent("overseer")
        self.assertEqual(self.answers(self.run_it(person=False)[2]), 0)
        with mock.patch.object(caller, "find", return_value=caller.Caller(process=(os.getppid(), seat.started(os.getppid())))):
            self.assertIn("only a person in a terminal, the Orchestrator or the Overseer can restart", self.run_it(person=False)[2])
        with mock.patch.object(restart, "look", side_effect=SourceError("a refusal")):
            self.assertIn("steer: a refusal\nsteer: the answer of plum counted for this one attempt", self.run_it(person=False)[2])
        code, _, err = self.run_it(person=False)
        self.assertEqual((code, entries.read("plum"), len(self.tab_calls())), (1, entry, 1))
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.answers(err), 0)
        self.assertEqual(self.run_it(person=False)[0], 0)

    def test_a_list_in_another_state_folder_gives_no_right_over_a_session(self):
        first = self.taken()
        for variables in ({"XDG_STATE_HOME": str(self.root / "forged")}, {"XDG_STATE_HOME": "", "HOME": str(self.root / "home")}):
            with self.subTest(variables=variables), mock.patch.dict(os.environ, variables):
                self.as_agent("orchestrator")
                self.assertTrue(role_holder.leads((os.getpid(), seat.started(os.getpid())), claude._entries()))
                for command in (lambda: self.run_it(person=False), lambda: self.take(person=False)):
                    code, _, err = command()
                    self.assertEqual(code, 1)
                    self.assertIn("this command reads another STEER-IT state folder than that session, or cannot see which one that session uses, so its list proves no role", err)
        self.assertEqual((entries.read("plum"), len(self.tab_calls())), (first, 1))
        self.assertEqual(entries.now(first["process"]), entries.RUNS)

    def test_a_list_in_another_state_folder_stops_no_session(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")})
        first = self.taken()["process"]
        self.as_agent("orchestrator")
        self.patched(restart.claude, "_background", return_value={"sessionId": IDENTITY, "pid": first["pid"], "cwd": str(self.root), "status": "idle", "name": "plum"})
        who = caller.find()
        restart.may_stop("plum", "claude", who)
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "forged")}):
            self.as_agent("orchestrator")
            with self.assertRaisesRegex(SourceError, "plum did not stop: this command reads another STEER-IT state folder than that session"):
                restart.may_stop("plum", "claude", who)

    def test_a_process_holds_no_role_in_a_list_that_it_does_not_use_itself(self):
        for name, variables, holds in (("same", {}, True), ("other", {"XDG_STATE_HOME": str(self.root / "own")}, False), ("home", {"XDG_STATE_HOME": "", "HOME": str(self.root / "own")}, False), ("beside", {beside.VARIABLE: "trial"}, False), ("relative", {"XDG_STATE_HOME": "own"}, False)):
            child = subprocess.Popen(["sh", "-c", "echo in; read line"], env=os.environ | variables, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            self.addCleanup(child.communicate)
            self.addCleanup(child.kill)
            self.assertEqual(child.stdout.readline(), "in\n")
            entries.add(name, tool="claude", folder=str(self.root), role="worker")
            entries._write(entries.read(name) | {"process": entries.process(child.pid)})
            with self.subTest(name):
                self.assertEqual(bool(role_holder.who((child.pid, seat.started(child.pid)))), holds)

    def test_a_worker_restarts_nothing(self):
        self.taken()
        self.as_agent("worker")
        self.assertIn("only a person in a terminal, the Orchestrator or the Overseer can restart", self.run_it(person=False)[2])

    def test_typed_text_or_an_unreadable_line_ends_nothing(self):
        entry = self.taken()
        self.as_agent("overseer")
        for screen in (("", ""), delivery.Refused("no screen")):
            self.screen.side_effect = None
            self.assertEqual(self.answers(self.run_it(person=False)[2]), 0)
            self.screen.side_effect = [screen] * 9 if isinstance(screen, tuple) else screen
            code, _, err = self.run_it(person=False)
            with self.subTest(screen=screen):
                self.assertEqual(code, 1)
                self.assertIn("text that was typed and not sent", err)
                self.assertIn("the answer of plum counted for this one attempt", err)
        self.assertEqual(entries.state(entries.read("plum")), entries.RUNS)
        self.assertEqual(entries.read("plum"), entry)

    def test_a_kill_between_the_end_and_the_new_start_opens_it_once(self):
        self.taken()
        with mock.patch.object(own_tab, "not_free", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_it("y")
        self.assertEqual(entries.state(entries.read("plum")), "ended, not opened again")
        self.assertEqual(len(self.tab_calls()), 1)
        code, out, err = self.run_it()
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertIn(f"It opens in manual mode. It goes on now in its tab with the conversation that the list of STEER-IT has: {IDENTITY}. When it had begun a later one with /clear, that one is saved too", out)
        self.assertEqual((entries.state(entries.read("plum")), entries.read("plum")["number"], len(self.tab_calls())), (entries.RUNS, 2, 2))
        self.settles(entries.read("plum")["process"]["pid"])
        self.run_it("n")
        self.assertEqual((len(self.tab_calls()), self.notes()), (2, []))

    def ends(self, mode, started="auto"):
        entry = entries.read("plum")
        self.settles(pid := entry["process"]["pid"])
        self.turn(mock.Mock(pid=pid), mode=mode)
        os.kill(pid, signal.SIGTERM)
        self.until(lambda: entries.state(entry) == entries.ENDED)
        entries._write(entry | {"start": [f"--permission-mode={started}" if word.startswith("--permission-mode=") else word for word in entry["start"]]})

    def opened_in(self):
        return next(word for word in self.tab_calls()[-1] if word.startswith("--permission-mode="))

    def test_an_ended_session_comes_back_in_no_wider_mode_than_its_last_turn(self):
        self.taken()
        for mode, started, opens, why in (
            ("auto", "auto", "manual", "It opens in manual mode, because its last turn ran in auto mode"),
            ("default", "auto", "manual", "It opens in manual mode."),
            ("plan", "auto", "plan", "It opens in plan mode."),
            (None, "auto", "manual", "It opens in manual mode, because STEER-IT does not know the mode of its last turn"),
        ):
            with self.subTest(mode=mode, started=started):
                self.ends(mode, started)
                code, out, err = self.run_it()
                self.assertEqual((code, err, self.opened_in()), (0, "", f"--permission-mode={opens}"), out + self.tab.text)
                self.assertIn(why, out)
                self.assertIn(f"--permission-mode={opens}", entries.read("plum")["start"])

    def test_an_ended_session_without_a_saved_conversation_opens_nothing_and_names_the_new_start(self):
        self.taken()
        self.ends("default")
        before = entries.read("plum")
        place = next((self.root / "home" / "projects").glob(f"*/{IDENTITY}.jsonl"))
        kept = place.rename(place.with_suffix(".away"))
        for person in (True, False):
            if not person:
                self.as_agent("overseer")
            for count in (0, 2, None):
                with self.subTest(person=person, count=count), mock.patch.object(restart.boxes, "waiting", return_value=count):
                    code, _, err = self.run_it(person=person)
                    self.assertEqual((code, len(self.tab_calls()), entries.read("plum")), (1, 1, before))
                    self.assertIn(f"plum ended, and STEER-IT finds no saved conversation {IDENTITY} of it, so nothing opened and nothing changed", err)
                    self.assertIn(f"When it had begun a later one with /clear, that one can still be saved. Find it with: cd {shlex.quote(before['folder'])} && claude --resume. Else start a new session in two steps", err)
                    self.assertTrue(err.endswith("A person takes the ended one off the list in a terminal: steer set-aside plum. Then: steer start plum --role worker\n"), err)
                    self.assertEqual("its box holds 2 open messages that steer set-aside ends" in err, count == 2)
                    self.assertNotIn("steer restart plum", err)
        for role, start in (("overseer", "steer start plum --role overseer\n"), ("", "steer start plum\n")):
            with self.subTest(role=role):
                entries._write(before | {"role": role})
                self.assertTrue(self.run_it()[2].endswith(f"Then: {start}"))
        entries._write(before)
        kept.rename(place)
        code, out, err = self.run_it()
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2), out + self.tab.text)

    def test_an_agent_opens_an_ended_session_only_in_the_mode_of_its_last_turn(self):
        self.taken()
        self.as_agent("overseer")
        self.ends("auto")
        for mode, why in (("auto", "its last turn ran in auto mode, and it would come back in manual mode"), (None, "STEER-IT does not know the mode of its last turn")):
            with self.subTest(mode=mode):
                stamp = turn_end.read("claude", IDENTITY)
                seen._replace(state_folder() / next(store for store, tool in state.STORES.items() if tool == "claude") / turn_end.FOLDER / seen.path("", "claude", IDENTITY).name, stamp | {"mode": mode})
                code, _, err = self.run_it(person=False)
                self.assertEqual((code, len(self.tab_calls())), (1, 1))
                self.assertIn(why, err)
                self.assertIn("A person can decide it in a terminal: steer restart plum", err)

    def test_an_agent_opens_an_ended_session_once_in_30_minutes(self):
        self.taken()
        self.as_agent("overseer")
        self.ends("default")
        code, out, err = self.run_it(person=False)
        self.assertEqual((code, err, self.opened_in()), (0, "", "--permission-mode=manual"), out + self.tab.text)
        self.ends("default")
        code, _, err = self.run_it(person=False)
        self.assertEqual((code, len(self.tab_calls())), (1, 2))
        self.assertIn("an agent restarted it less than 30 minutes ago", err)

    def test_a_stopped_restart_of_another_conversation_with_the_name_comes_first(self):
        self.taken()
        self.ends("default")
        other = "11111111-1111-4111-8111-111111111111"
        note = state_folder() / restart.FOLDER / seen.path("", "claude", other).name
        seen._replace(note, half_way.note(other, "plum", str(self.root / "work"), [1, "1"]) | {"command": f"claude --resume {other}"})
        code, _, err = self.run_it()
        self.assertEqual((code, len(self.tab_calls())), (1, 1))
        self.assertIn("a restart of plum stopped half way", err)
        self.assertIn(f"claude --resume {other}", err)
        note.unlink()
        self.assertEqual((self.run_it()[0], len(self.tab_calls())), (0, 2))

    def test_an_ended_session_without_its_tab_names_the_commands_that_bring_it_back(self):
        self.taken()
        with mock.patch.object(own_tab, "not_free", return_value="its tab closed"):
            for answers in (("y",), ()):
                code, _, err = self.run_it(*answers)
                with self.subTest(answers=answers):
                    self.assertEqual(code, 1)
                    self.assertIn("its tab closed", err)
                    self.assertIn(f"cd {self.root / 'work'} && claude --resume {IDENTITY} --name plum. Then run in another terminal: steer move plum --role worker", err)
        self.assertEqual((entries.state(entries.read("plum")), len(self.tab_calls())), (entries.ENDED, 1))
        self.pid = self.window_in_tab()
        code, out, err = self.take("y")
        self.assertEqual((code, err, entries.state(entries.read("plum"))), (0, "", entries.RUNS), out + self.tab.text)

    def test_no_settings_hook_or_config_file_of_a_tool_changes(self):
        home = mock.patch.dict(os.environ, {"HOME": str(self.root / "home")})
        home.start()
        self.addCleanup(home.stop)
        places = (Path.home(), self.root / "work")
        self.assertTrue(Path.home().is_relative_to(self.root))
        tool_settings.put(*places)
        before = tool_settings.held(*places)
        self.taken()
        self.assertEqual(self.run_it("y")[0], 0)
        self.assertEqual((tool_settings.held(*places), len(self.tab_calls())), (before, 2))

    def test_a_command_that_the_shell_lost_is_typed_once_more(self):
        self.pid = self.window_in_tab()
        lost = []

        def loses_the_first(pane, words):
            if lost:
                self.tab.run(pane, words)
            lost.append(words)

        with mock.patch.object(herdr, "type_command", side_effect=loses_the_first), mock.patch.object(own_tab, "TYPED_AGAIN_AFTER", 0.3):
            code, out, err = self.take("y")
        self.assertEqual((code, err, len(lost), len(self.tab_calls())), (0, "", 2, 1), out + self.tab.text)

    def test_a_late_command_of_a_killed_start_opens_nothing(self):
        ticket = entries.add("plum", tool="claude", folder=str(self.root))
        entries.give_up(ticket)
        given, err = json.dumps({"id": "x", "folder": str(self.root), "options": [], "ticket": ticket}).encode(), io.StringIO()
        with mock.patch.object(own_tab, "_taken", return_value=given), mock.patch.object(os, "chdir"), mock.patch.object(os, "execvp") as runs, contextlib.redirect_stderr(err):
            self.assertEqual(own_tab.go_on(self.root / "pipe"), 1)
        runs.assert_not_called()

    def test_a_takeover_that_ends_nothing_leaves_no_open_entry(self):
        self.window_in_tab()
        with mock.patch.object(restart, "_end", side_effect=SourceError("it still runs")):
            self.assertEqual(self.take("y")[0], 1)
        self.assertEqual(entries.state(entries.read("plum")), entries.CLOSED)

    def test_a_takeover_that_ends_nothing_keeps_an_entry_that_was_open_before(self):
        entry = self.taken()
        entries._write(entry | {"process": entry["process"] | {"began": entry["process"]["began"] - 1}, "start": ["--model", "before"]})
        before = entries.read("plum")
        with mock.patch.object(restart, "_end", side_effect=SourceError("it still runs")):
            self.assertEqual(self.take("y")[0], 1)
        kept = entries.read("plum")
        self.assertEqual((kept | {"number": 0}, entries.state(kept)), (before | {"number": 0}, entries.ENDED))
        self.assertEqual(entries.now(entry["process"]), entries.RUNS)

    def test_a_session_that_cannot_be_read_is_not_restarted_and_not_opened_again(self):
        entry = self.taken()
        for shown in (claude._entries, lambda *_: []):
            with self.subTest(shown=shown), hidden(entry["process"]["pid"]), mock.patch.object(claude, "_entries", side_effect=shown):
                code, _, err = self.run_it("y")
                self.assertEqual((code, len(self.tab_calls())), (1, 1))
                self.assertIn("STEER-IT cannot tell if plum still runs, so it ends and opens nothing", err)
        self.assertEqual((entries.read("plum"), entries.state(entry)), (entry, entries.RUNS))

    def test_a_takeover_does_not_begin_while_the_last_process_of_the_name_cannot_be_read(self):
        pid = self.window_in_tab()
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        entries.add("plum", tool="claude", folder=str(self.root), role="worker", conversation=IDENTITY)
        entries._write(entries.read("plum") | {"process": entries.process(other.pid)})
        entry = entries.read("plum")
        with hidden(other.pid):
            code, _, err = self.take("y")
        self.assertEqual((code, entries.read("plum"), move._began(pid) != ""), (1, entry, True))
        self.assertIn("STEER-IT cannot tell if plum still runs, so it ends and opens nothing", err)

    def test_a_takeover_that_failed_with_an_unread_process_leaves_no_entry_to_open(self):
        pid = self.window_in_tab()

        def fails(*_):
            self.enterContext(hidden(pid))
            raise SourceError("it still runs")

        with mock.patch.object(restart, "_end", side_effect=fails):
            self.assertEqual(self.take("y")[0], 1)
        self.assertEqual(entries.state(entries.read("plum")), entries.CLOSED)

    def test_a_listed_session_without_a_tab_does_not_end(self):
        entry = self.taken()
        with mock.patch.object(own_tab, "of", return_value=None):
            code, _, err = self.run_it("y")
        self.assertEqual((code, entries.read("plum")), (1, entry))
        self.assertIn("finds no tab in which it could open it again. Nothing changed", err)

    def test_a_session_whose_tab_is_lost_after_the_question_does_not_end(self):
        self.pid = self.window_in_tab()
        find = own_tab.of
        for asks in (self.take, self.run_it):
            looks = iter((find, lambda *_: None))
            with self.subTest(asks=asks.__name__), mock.patch.object(own_tab, "of", side_effect=lambda *given, looks=looks: next(looks)(*given)):
                code, _, err = asks("y")
                self.assertEqual((code, bool(move._began(self.pid))), (1, True))
                self.assertIn("its tab changed since you read this", err)
            if asks == self.take:
                self.assertEqual(self.take("y")[0], 0)
                self.pid = entries.read("plum")["process"]["pid"]
                self.settles(self.pid)

    def test_a_takeover_that_ends_nothing_keeps_the_start_values(self):
        pid = self.window_in_tab()
        for before in ({}, {"role": "reviewer"}):
            if before:
                start_values.taken(IDENTITY, [pid, move._began(pid)], before["role"], ["--model", "small"])
            before = start_values.read(IDENTITY)
            with self.subTest(before=before), mock.patch.object(restart, "_end", side_effect=SourceError("it still runs")):
                self.assertEqual(self.take("y")[0], 1)
                self.assertEqual(start_values.read(IDENTITY), before)

    def test_a_process_without_a_start_time_is_not_proved_gone(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        own = (os.getpid(), seat.started(os.getpid()))
        for kept, leads in (([gone.pid, None], False), ([gone.pid, 1], True), ([], True)):
            self.older(role_holder.FILE, {"id": "own", "process": kept})
            with self.subTest(kept=kept):
                self.assertEqual(role_holder.leads(own, [{"sessionId": "own", "pid": own[0]}]), leads)

    def test_the_options_keep_what_the_session_had(self):
        given = ["--model", "small", "--settings", json.dumps({"env": {"A": "b"}, "hooks": {"Stop": [{"own": 1}]}}), "--append-system-prompt", "say sesame", "--strict-mcp-config"]
        with mock.patch.object(take_over.role, "task", return_value={"agent": "overseer"}):
            words = take_over.options(given, "worker", str(self.root))
            again = take_over.options(words, "worker", str(self.root))
        self.assertEqual(sorted(words), sorted(again))
        settings = json.loads(words[1])
        self.assertEqual((settings["env"], settings["hooks"]["Stop"][0], len(settings["hooks"]["Stop"])), ({"A": "b"}, {"own": 1}, 3))
        for part in ("small", "--strict-mcp-config", "overseer"):
            self.assertIn(part, words)
        self.assertEqual(words[words.index("--append-system-prompt") + 1], f"say sesame\n{take_over.bring.TOLD}")

    def test_every_role_gets_the_hooks_that_bring_messages_and_no_permission(self):
        for role in ("worker", "orchestrator", "overseer"):
            with self.subTest(role), mock.patch.object(take_over.role, "task", return_value={"agent": role}):
                words = take_over.options([], role, str(self.root))
                settings = json.loads(words[words.index("--settings") + 1])
                self.assertNotIn("permissions", settings)
                self.assertIn(take_over.bring.TOLD, words)
                for event in ("SessionStart", "UserPromptSubmit", "Stop"):
                    found = [hook for each in settings["hooks"][event] for hook in each["hooks"] if hook["command"].endswith("|| exit 2") and "mail wait" in hook["command"]]
                    self.assertEqual([(hook["asyncRewake"], hook["rewakeMessage"]) for hook in found], [(True, take_over.bring.LEAD)])
                for event in ("PostToolUse", "PermissionRequest"):
                    self.assertEqual([hook.get("if") for each in settings["hooks"][event] for hook in each["hooks"]], [f"Bash({take_over.bring.RECEIPT})", None])
                (asks,) = [(each["matcher"], [hook["command"].split(" ", 1)[1] for hook in each["hooks"]]) for each in settings["hooks"]["PermissionRequest"] if each["matcher"] != "Bash"]
                self.assertEqual(asks, ("AskUserQuestion", ["hook --question || exit 0"]))

    def test_a_worker_keeps_its_own_agent(self):
        given = ["--agents", '{"reviewer": {}}', "--agent=reviewer", "--model", "small"]
        for task in ({"system": "the text of a worker"}, {"agent": "worker"}):
            with self.subTest(task), mock.patch.object(take_over.role, "task", return_value=task):
                words = take_over.options(given, "worker", str(self.root))
                now = restart.start_values.options(words)
                self.assertEqual((now["agent"], now["agents"], now["model"], words.count("--agent")), ("reviewer", ["reviewer"], "small", 1))
        with mock.patch.object(take_over.role, "task", return_value={"agent": "worker"}):
            for none in ([], ["--agent", "claude"]):
                self.assertEqual(restart.start_values.options(take_over.options(none, "worker", str(self.root)))["agent"], "worker")

    def test_a_session_with_an_agent_has_it_after_a_takeover(self):
        self.pid = self.window_in_tab("--agents", """'{"reviewer": {}}'""", "--agent", "reviewer")
        code, out, err = self.take("y")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        ((_, *words),) = self.tab_calls()
        self.assertEqual(words[words.index("--agent") + 1], "reviewer")

    def test_a_session_that_herdr_opened_again_keeps_or_names_its_agent(self):
        self.pid = self.window_in_tab()
        agents = self.root / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "reviewer.md").write_text("---\nname: reviewer\n---\n")
        shown = claude.saved
        for first, live, given, task, comes, said in (
            ("reviewer", None, ["--resume", IDENTITY], {}, "reviewer", ""),
            ("reviewer", None, ["--resume", IDENTITY], {"agent": "worker"}, "reviewer", ""),
            (None, "reviewer", ["--resume", IDENTITY], {"agent": "worker"}, "reviewer", ""),
            ("lost", None, ["--resume", IDENTITY], {"agent": "worker"}, "worker", "its agent lost (STEER-IT finds no file of it)"),
            (None, None, ["--resume", IDENTITY], {"agent": "worker"}, "worker", "its agent, which Claude Code does not show after claude --resume"),
            (None, None, ["--resume", IDENTITY], {}, None, ""),
            (None, None, [], {"agent": "worker"}, "worker", ""),
        ):
            with self.subTest(first=first, live=live, task=task):
                start_values._keep(IDENTITY, {"id": IDENTITY, "process": [1, "1"]} | ({"agent": first} if first else {}))
                with mock.patch.object(start_values, "given", return_value=given), mock.patch.object(claude, "saved", side_effect=lambda pid, name, live=live: shown(pid, name) | {"agent": live}), mock.patch.object(take_over.role, "task", return_value=task):
                    offer = restart.look("plum", kind="worker")
                self.assertEqual(start_values.options(list(offer.session.options)).get("agent"), comes)
                self.assertEqual([each for each in offer.unknown if "agent" in each], [said] if said else [])

    def test_a_takeover_keeps_the_first_values_that_it_does_not_bring_back(self):
        start_values._keep(IDENTITY, {"id": IDENTITY, "process": [1, "1"], "agent": "reviewer", "model": "small", "late": True})
        start_values.taken(IDENTITY, [2, "2"], "worker", ["--model", "large"])
        kept = start_values.read(IDENTITY)
        self.assertEqual((kept["agent"], kept["model"], kept["process"], "late" in kept), ("reviewer", "large", [2, "2"], False))

    def test_a_refused_takeover_names_the_command_of_the_takeover(self):
        self.pid = self.window_in_tab()
        offer = restart.look("plum", kind="worker")
        for change in ({"ends": ("a step",)}, {"unknown": (restart.UNSENT,)}, {"last": ""}, {"last": "plan"}):
            with self.subTest(change), mock.patch.object(restart.resolver, "workspace", return_value=self.root), self.assertRaises(SourceError) as refused:
                restart._may(replace(offer, **({"ends": (), "unknown": (), "last": offer.session.mode} | change)))
            self.assertIn("plum was not taken over", str(refused.exception))
            self.assertIn("steer move plum --role worker", str(refused.exception))
            self.assertNotIn("steer restart", str(refused.exception))

    def test_a_takeover_of_a_session_without_a_message_ends_nothing(self):
        self.pid = self.window_in_tab()
        self.saves(IDENTITY).unlink()
        code, out, err = self.take("y")
        self.assertEqual((code, out, self.tab_calls(), entries.read("plum")), (1, "", [], None))
        self.assertIn("it has no message yet, so Claude Code saved no conversation", err)
        self.assertTrue(move._began(self.pid))

    def test_a_takeover_whose_program_does_not_open_the_conversation_did_not_come_back(self):
        self.pid = self.window_in_tab()
        self.touch("no conversation")
        with self.seen_within(1.5, after=self.tab_calls):
            code, out, err = self.take("y")
        self.assertEqual((code, len(self.tab_calls())), (1, 1))
        self.assertNotIn("goes on with the same conversation", out)
        self.assertIn("plum ended and did not come back", err)

    def test_a_first_takeover_that_finds_the_session_ended_names_a_way_that_works(self):
        self.pid = self.window_in_tab()
        with mock.patch.object(restart.os, "pidfd_open", side_effect=ProcessLookupError):
            code, _, err = self.take("y")
        self.assertEqual(code, 1)
        self.assertIn(f"claude --resume {IDENTITY} --name plum", err)
        self.assertNotIn("steer restart", err)

    def test_a_session_in_the_background_is_refused_with_the_way_into_a_tab(self):
        self.pid = self.window_in_tab()
        listed = claude._entries
        with mock.patch.object(claude, "_entries", side_effect=lambda *given, **more: [each | {"kind": "background", "id": "0a1b2c3d"} for each in listed(*given, **more)]), mock.patch.object(claude, "saved", side_effect=lambda pid, name, real=claude.saved: real(pid, name) | {"jobId": "0a1b2c3d"}), mock.patch.object(start_values, "given", return_value=[]):
            code, _, err = self.take("y")
        self.assertEqual((code, entries.read("plum")), (1, None))
        self.assertIn(f"claude stop 0a1b2c3d && cd {self.root / 'work'} && claude --resume {IDENTITY} --name plum", err)
        self.assertIn("steer move plum --role worker", err)
        session = mock.Mock(id=IDENTITY, folder="work")
        session.name = "plum"
        for person in (True, False):
            refused = str(restart._into_a_tab(session, "it is so", "claude stop 0a1b2c3d && ", person, (), ()))
            self.assertEqual("claude stop" in refused, person)

    def test_an_ended_session_with_a_lead_role_in_the_older_files_does_not_open(self):
        self.taken()
        self.ends("plan")
        calls = len(self.tab_calls())
        self.older(role_holder.FILE, {"id": IDENTITY, "process": [1, 1]})
        code, _, err = self.run_it()
        self.assertEqual((code, len(self.tab_calls())), (1, calls))
        self.assertIn("knows it as orchestrator", err)

    def test_an_ended_session_does_not_drop_a_named_size_in_silence(self):
        self.taken()
        self.ends("plan")
        err = io.StringIO()
        with mock.patch.object(restart.sys, "stdin", mock.Mock(isatty=lambda: True)), contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(restart.run("plum", "300k"), 1)
        self.assertIn("steer restart plum", err.getvalue())
        self.assertIn("without --autocompact", err.getvalue())
        self.assertEqual(entries.state(entries.read("plum")), entries.ENDED)

    def test_the_guard_of_the_overseer_lets_it_answer_and_nothing_more(self):
        self.assertTrue(guard._steer_it(["ready", "0a1b2c3d"], self.root))
        for words in (["set-aside", "plum"], ["ready"], ["ready", "--help"], ["ready", "0a1b2c3d", "x"], ["move", "plum", "--role", "overseer"]):
            with self.subTest(words):
                self.assertFalse(guard._steer_it(words, self.root))

    def older(self, file, held):
        role_holder._place().parent.mkdir(parents=True, exist_ok=True)
        place = role_holder._place().parent / file
        place.write_text(held if isinstance(held, str) else json.dumps(held))
        self.addCleanup(place.unlink, missing_ok=True)
        return place

    def moves_only_with(self, known, source, person=True):
        before = entries.read("plum")
        code, out, err = self.take("n", person=person)
        with self.subTest(known=known, source=source):
            self.assertEqual((entries.read("plum"), entries.now(entries.process(self.pid))), (before, entries.RUNS))
            if known in (None, "worker"):
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Nothing changed.", out)
            else:
                self.assertEqual((code, out), (1, ""))
                self.assertIn(f"{source} knows it as {known}, and a session keeps its role. For the role worker, end it and start a new session, also with the same name: steer start plum --role worker", err)

    def test_a_session_keeps_the_role_that_the_list_knows(self):
        entry = self.taken()
        self.pid = entry["process"]["pid"]
        for name, change in {
            "runs": {},
            "opened again by hand": {"process": entry["process"] | {"began": entry["process"]["began"] - 1}},
            "another conversation": {"conversation": "11111111-1111-4111-8111-111111111111"},
        }.items():
            for known in ("orchestrator", "overseer", "worker"):
                entries._write(entry | change | {"role": known})
                with self.subTest(name):
                    self.moves_only_with(known, "the list of STEER-IT")
        entries.place("plum").unlink()
        self.moves_only_with(None, "")

    def test_a_session_keeps_the_role_that_only_an_older_file_knows(self):
        self.pid = self.window_in_tab()
        process = [self.pid, seat.started(self.pid)]
        for file, known, held in (
            (role_holder.FILE, "orchestrator", {"id": IDENTITY, "process": []}),
            (role_holder.FILE, "orchestrator", {"id": "", "process": process}),
            (role_holder.FILE, "orchestrator", {"id": "", "process": [self.pid, None]}),
            (role_holder.FILE, None, {"id": "another", "process": [self.pid, process[1] - 1]}),
            (role_holder.OVERSEERS, "overseer", {IDENTITY: []}),
            (role_holder.OVERSEERS, "overseer", {f"process {self.pid}": process}),
            (role_holder.OVERSEERS, None, {"another": [self.pid, process[1] - 1]}),
        ):
            place = self.older(file, held)
            with self.subTest(held):
                self.moves_only_with(known, f"the file {place}")
            place.unlink()

    def test_a_file_of_the_roles_that_cannot_be_read_is_no_missing_role(self):
        self.pid = self.window_in_tab()
        for file in (role_holder.FILE, role_holder.OVERSEERS):
            for held in ("{", "[]", '{"id": 5}', '{"id": "another", "process": 7}', "[" * 100_000):
                place = self.older(file, held)
                code, out, err = self.take("y")
                with self.subTest(file=file, held=held[:40]):
                    self.assertEqual((code, out, self.tab_calls(), entries.read("plum")), (1, "", [], None))
                    self.assertIn(f"STEER-IT cannot read {place}, so it does not know who has which role", err)
                place.unlink()
        self.assertTrue(move._began(self.pid))

    def test_the_orchestrator_changes_no_role_either(self):
        self.pid = self.window_in_tab()
        self.as_agent("orchestrator")
        self.older(role_holder.OVERSEERS, {IDENTITY: []})
        code, _, err = self.take(person=False)
        self.assertEqual((code, entries.read("plum"), self.tab_calls()), (1, None, []))
        self.assertIn("knows it as overseer, and a session keeps its role", err)
        self.assertNotIn("nothing ended yet", err)

    def test_a_takeover_does_not_replace_another_conversation_with_the_same_name(self):
        self.pid = self.window_in_tab()
        entries.give_up(entries.add("plum", tool="claude", folder=str(self.root), role="worker", conversation="old-one"))
        before = entries.read("plum")
        code, out, err = self.take("y")
        self.assertEqual((code, out, entries.read("plum"), self.tab_calls()), (1, "", before, []))
        self.assertIn("steer set-aside plum", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)
        self.assertEqual(entries.now(entries.process(self.pid)), entries.RUNS)


for name in [each for each in dir(OwnTab) if each.startswith("test_")]:
    setattr(TakeOver, name, None)
del OwnTab


if __name__ == "__main__":
    import unittest

    unittest.main()
