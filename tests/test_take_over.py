import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import aside, beside, caller, claude, cockpit_reach, cockpit_state, cockpit_words, delivery, entries, guard, herdr, move, own_tab, ready, restart, role, role_holder, seat, status, take_over
from steer_it.session import Group, Session, SourceError
from tests import tool_settings
from tests.test_move import IDENTITY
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

    def take(self, *answers, role="orchestrator", person=True, name="plum"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(restart.sys, "stdin", mock.Mock(isatty=lambda: person)), mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = restart.take(name, role=role)
        return code, out.getvalue(), err.getvalue()

    def as_agent(self, role):
        name = f"caller-{role}"
        old = entries.read(name)
        ticket = entries.again(name) if old and entries.state(old) == entries.ENDED else None
        if not old:
            ticket = entries.add(name, tool="claude", folder=str(self.root), role=role)
        if ticket:
            entries.enter(*ticket)
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.patched(restart.resolver, "workspace", return_value=self.root)
        self.patched(entries, "used_by", side_effect=lambda pid: pid == os.getpid() or USED_BY(pid))

    def answers(self, err):
        code = err.partition("steer ready ")[2][:8]
        pid = entries.read("plum")["process"]["pid"] if entries.read("plum") else self.pid
        with mock.patch.object(caller, "find", return_value=caller.Caller(process=(pid, seat.started(pid)))), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return ready.answer(code)

    def taken(self, role="orchestrator"):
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
        self.assertEqual((entries.state(entry), entry["role"], entry["conversation"], entry["number"]), (entries.RUNS, "orchestrator", IDENTITY, 1))
        self.assertEqual(role_holder.who(process)["name"], "plum")
        ((_, *words),) = self.tab_calls()
        settings = json.loads(words[words.index("--settings") + 1])
        self.assertEqual(words[:2], ["--resume", IDENTITY])
        self.assertIn("--name=plum", words)
        self.assertEqual(settings["env"]["BASICLY_TRACKER_SESSION"], "plum")
        self.assertTrue({"SessionStart", "UserPromptSubmit", "Stop", "PreToolUse"} <= settings["hooks"].keys())
        self.assertNotIn(entry["key"] or "no key", " ".join(words))

    def cockpit(self):
        run = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run}))
        listener = cockpit_state.Listener()
        self.addCleanup(listener.close)
        self.enterContext(mock.patch.object(listener.actions, "ask", return_value={"chosen": "plum"}))
        return listener

    def asks_the_cockpit(self, listener):
        pid, began = (entries.read("plum")["process"][field] for field in ("pid", "began"))
        listener.publish({"page": "list"}, [Session(Group.IDLE, "claude", "plum", "", "", None, id=IDENTITY, pid=pid)])
        told = []
        for line in (cockpit_state.LINE, b'{"op": "choose", "name": "plum"}\n'):
            with mock.patch.object(caller, "of", return_value=caller.Caller(process=(pid, began))), socket.socket(socket.AF_UNIX) as own:
                own.settimeout(10)
                own.connect(str(cockpit_reach.place() / "socket"))
                own.sendall(line)
                told.append(json.loads(own.makefile("rb").readline()))
        return told

    def test_an_orchestrator_reads_the_screen_and_chooses_a_row_after_a_takeover_and_a_restart(self):
        self.taken()
        listener = self.cockpit()
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"chosen": "plum"}])
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"chosen": "plum"}])

    def test_an_overseer_reads_the_screen_after_a_takeover_only_while_it_has_the_seat(self):
        self.pid = self.window_in_tab()
        code, out, err = self.take("y", role="overseer")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        pid = entries.read("plum")["process"]["pid"]
        listener = self.cockpit()
        refused = [{"code": cockpit_words.ONLY}, {"code": cockpit_words.ONLY_LEAD}]
        self.assertEqual(self.asks_the_cockpit(listener), refused)
        held = {"session": IDENTITY, "host": seat.here(), "lease_until": (seat._now() + seat.RENEW).isoformat(), "pid": pid, "pid_start": seat.started(pid)}
        seat._put(held)
        self.assertEqual(self.asks_the_cockpit(listener), [{"screen": {"page": "list"}}, {"code": cockpit_words.ONLY_LEAD}])
        seat._put(held | {"session": "another"})
        self.assertEqual(self.asks_the_cockpit(listener), refused)

    def test_a_worker_reads_no_screen_and_chooses_no_row_after_a_takeover(self):
        pid = self.taken(role="worker")["process"]["pid"]
        seat._put({"session": IDENTITY, "host": seat.here(), "lease_until": (seat._now() + seat.RENEW).isoformat(), "pid": pid, "pid_start": seat.started(pid)})
        self.assertEqual(self.asks_the_cockpit(self.cockpit()), [{"code": cockpit_words.ONLY}, {"code": cockpit_words.ONLY_LEAD}])

    def test_only_the_proven_orchestrator_takes_over_and_never_another_orchestrator(self):
        self.pid = self.window_in_tab()
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.assertIn("only a person in a terminal, or the Orchestrator", self.take(role="worker", person=False)[2])
        for role in ("worker", "overseer"):
            self.as_agent(role)
            with self.subTest(role):
                self.assertIn("only a person in a terminal, or the Orchestrator", self.take(role="worker", person=False)[2])
            entries.place(f"caller-{role}").unlink()
        self.as_agent("orchestrator")
        self.assertIn("cannot take over another Orchestrator", self.take(role="orchestrator", person=False)[2])
        self.assertIsNotNone(move._began(self.pid) or None)
        self.assertIsNone(entries.read("plum"))

    def test_the_orchestrator_takes_over_a_worker_after_its_answer(self):
        self.pid = self.window_in_tab()
        self.screen.return_value = ("─────\n ❯ \n─────\n  ", True)
        self.as_agent("orchestrator")
        code, _, err = self.take(role="worker", person=False)
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.take(role="worker", person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        self.assertEqual((entries.read("plum")["role"], entries.state(entries.read("plum"))), ("worker", entries.RUNS))

    def test_a_session_that_was_in_the_background_goes_on_in_its_tab_under_its_id(self):
        self.job("beef1234", "--model", "small")
        self.pid = self.window_in_tab()
        self.screen.return_value = ("─────\n ❯ \n─────\n  ", True)
        self.assertIn("would open a copy of it under another id", self.run_it()[2])
        self.as_agent("orchestrator")
        _, _, err = self.take(role="overseer", person=False)
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.take(role="overseer", person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        entry = entries.read("plum")
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry), len(self.tab_calls())), ("overseer", IDENTITY, entries.RUNS, 1))
        self.settles(entry["process"]["pid"])
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=True)):
            code, _, err = self.run_it("y")
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2))

    def test_a_copy_after_a_takeover_gets_no_role_and_the_conversation_keeps_its_way_back(self):
        self.pid = self.window_in_tab()
        self.copied(lambda: self.take("y", role="overseer"), "overseer", 1)

    def test_a_copy_after_a_restart_gets_no_role_and_the_conversation_keeps_its_way_back(self):
        self.taken()
        self.copied(lambda: self.run_it("y"), "orchestrator", 2)

    def copied(self, starts, role, calls):
        self.touch("copies")
        with mock.patch.object(restart, "SEEN_WITHIN", 1.0):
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
        with mock.patch.object(role_holder, "shows", side_effect=SourceError("the list of Claude Code is not readable")), mock.patch.object(restart, "SEEN_WITHIN", 0.5):
            code, out, err = self.take("y", role="overseer")
            self.assertEqual(code, 1, out)
            self.assertIn("the list of Claude Code is not readable", err)
            entry = self.entered()
            process = (entry["process"]["pid"], entry["process"]["began"])
            self.assertIsNone(role_holder.who(process))
        self.until(lambda: role_holder.who(process))
        self.assertEqual(role_holder.who(process)["role"], "overseer")

    def test_a_copy_that_nobody_looked_at_holds_no_role_and_steer_ends_nothing(self):
        self.touch("copies")
        self.pid = self.window_in_tab()
        with mock.patch.object(restart, "_seen_there", side_effect=lambda *_: self.entered() and os.kill(os.getpid(), signal.SIGINT)), self.assertRaises(KeyboardInterrupt):
            self.take("y", role="overseer")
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
        self.assertEqual(role_holder.who((process["pid"], process["began"]))["role"], "overseer")

    def test_a_seen_process_keeps_its_role_under_a_new_conversation(self):
        entry = self.taken()
        process = entry["process"]["pid"]
        with mock.patch.object(claude, "_entries", return_value=[{"pid": process, "sessionId": "after-a-clear", "name": "plum"}]):
            self.assertEqual(role_holder.who((process, entry["process"]["began"]))["role"], "orchestrator")

    def test_the_conversation_in_another_process_is_no_success(self):
        self.touch("copies")
        self.pid = self.window_in_tab()
        with mock.patch.object(own_tab, "runs", side_effect=[False, *[True] * 99]), mock.patch.object(restart, "SEEN_WITHIN", 1.0):
            code, out, _ = self.take("y", role="overseer")
        self.assertEqual(code, 1, out)

    def entered(self):
        self.until(lambda: (entries.read("plum") or {}).get("process"))
        return entries.read("plum")

    def test_the_overseer_restarts_the_orchestrator_after_its_answer(self):
        first = self.taken()
        self.as_agent("overseer")
        code, _, err = self.run_it(person=False)
        self.assertEqual((code, len(self.tab_calls())), (1, 1))
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.run_it(person=False)[0], 1)
        self.assertEqual(self.answers(err), 1)
        code, _, err = self.run_it(person=False)
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.run_it(person=False)
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        now = entries.read("plum")
        self.assertEqual((now["number"], now["role"], entries.state(now)), (2, "orchestrator", entries.RUNS))
        self.assertNotEqual(now["process"], first["process"])
        self.assertEqual(self.tab_calls()[0][1:], self.tab_calls()[1][1:])
        self.assertNotIn("came back without", out)
        self.assertNotIn("cannot see", out)

    def test_a_session_that_came_back_without_steer_it_is_named_with_the_repair_that_works(self):
        entry = self.taken(role="orchestrator")
        process = entry["process"]
        entries._write(entry | {"process": process | {"began": process["began"] - 1}})
        repair = "its role orchestrator is not proven, because STEER-IT did not open this process. A person repairs it in a terminal: steer move plum --role orchestrator"
        running = Session(Group.IDLE, "claude", "plum", "", "", None, id=IDENTITY, pid=process["pid"])
        with mock.patch.object(status.start_values, "compare", return_value=None):
            self.assertIn(repair, status.report([(running, running)], {}, time.time()))
            self.assertNotIn("plum", status.report([(running, replace(running, name=""))], {}, time.time()))
        self.assertEqual(role_holder.not_proven("another conversation", process["pid"]), "")
        self.patched(restart.resolver, "workspace", return_value=self.root)
        with mock.patch.object(caller, "find", return_value=caller.Caller(process=(process["pid"], process["began"]))):
            self.assertIn(repair, self.run_it(person=False)[2])
        code, out, err = self.take("y", role="orchestrator")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        now = entries.read("plum")
        self.assertEqual((now["number"], entries.state(now), role_holder.not_proven(IDENTITY, now["process"]["pid"])), (2, entries.RUNS, ""))

    def test_a_damaged_foreign_entry_stops_the_restart_before_anything_ends_and_one_command_repairs_it(self):
        first = self.taken()
        damaged = entries.place("other")
        damaged.write_text("{")
        for person in (True, False):
            if not person:
                self.with_role("overseer")
            code, _, err = self.run_it("y", person=person)
            with self.subTest(person=person):
                self.assertEqual((code, entries.read("plum"), len(self.tab_calls())), (1, first, 1))
                self.assertEqual(entries.now(first["process"]), entries.RUNS)
                self.assertIn(f"{damaged}. This moves it aside and keeps it: steer set-aside other", err)
                self.assertNotIn("nothing ended yet", err)
        self.assertEqual(self.put_aside("worker")[0], 1)
        self.assertTrue(damaged.exists())
        code, out = self.put_aside("overseer")
        self.assertEqual((code, damaged.exists()), (0, False))
        self.assertIn("STEER-IT does not know which session it belonged to, and that session may still run", out)
        self.assertEqual(self.answers(self.run_it(person=False)[2]), 0)
        code, out, err = self.run_it(person=False)
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 2), out + self.tab.text)

    def test_a_file_damaged_after_the_question_ends_nothing(self):
        first = self.taken()
        real = restart._asked

        def damages(offer):
            entries.place("other").write_text("{")
            return real(offer)

        with mock.patch.object(restart, "_asked", side_effect=damages):
            code, _, err = self.run_it("y")
        self.assertEqual((code, entries.read("plum"), len(self.tab_calls())), (1, first, 1))
        self.assertEqual(entries.now(first["process"]), entries.RUNS)
        self.assertIn("steer set-aside other", err)

    def with_role(self, role):
        name = f"caller-{role}"
        held = {"name": name, "role": role}
        self.patched(role_holder, "who", side_effect=lambda process, real=role_holder.who: held if process[0] == os.getpid() else real(process))
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.patched(restart.resolver, "workspace", return_value=self.root)

    def put_aside(self, role):
        out = io.StringIO()
        with mock.patch.object(role_holder, "who", return_value={"role": role}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return aside.run("other"), out.getvalue()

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
                self.assertEqual(role_holder.who((os.getpid(), seat.started(os.getpid())))["role"], "orchestrator")
                for command in (lambda: self.run_it(person=False), lambda: self.take(role="worker", person=False)):
                    code, _, err = command()
                    self.assertEqual(code, 1)
                    self.assertIn("this command reads another STEER-IT state folder than that session, or cannot see which one that session uses, so its list proves no role", err)
        self.assertEqual((entries.read("plum"), len(self.tab_calls())), (first, 1))
        self.assertEqual(entries.now(first["process"]), entries.RUNS)

    def test_a_list_in_another_state_folder_stops_no_session(self):
        first = self.taken(role="worker")["process"]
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
        for screen in (("", False), delivery.Refused("no screen")):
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
        self.assertIn("It goes on now with the same conversation in its tab", out)
        self.assertEqual((entries.state(entries.read("plum")), entries.read("plum")["number"], len(self.tab_calls())), (entries.RUNS, 2, 2))
        self.settles(entries.read("plum")["process"]["pid"])
        self.run_it("n")
        self.assertEqual((len(self.tab_calls()), self.notes()), (2, []))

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

    def test_a_second_orchestrator_is_refused(self):
        self.window_in_tab()
        entries.add("other", tool="claude", folder=str(self.root), role="orchestrator")
        code, _, err = self.take("y")
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertIn("other holds the role orchestrator already", err)

    def test_a_takeover_by_a_person_replaces_nobody(self):
        self.pid = self.window_in_tab()
        for lead in entries.LEADS:
            with self.subTest(lead):
                entries.place("other").unlink(missing_ok=True)
                entries.give_up(entries.add("other", tool="claude", folder=str(self.root), role=lead, conversation="old-one"))
                before = entries.read("other")
                code, out, err = self.take("y", role=lead)
                self.assertEqual((code, out, entries.read("other"), entries.read("plum"), self.tab_calls()), (1, "", before, None, []))
                self.assertIn("steer set-aside other", err)
                self.assertEqual(entries.now(entries.process(self.pid)), entries.RUNS)

    def test_a_session_with_the_name_orchestrator_is_taken_over_and_does_not_stop_itself(self):
        self.pid = self.window_in_tab()
        path = self.root / "listed" / f"{self.pid}.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"name": "Orchestrator"}))
        code, out, err = self.take("y", name="Orchestrator")
        self.assertEqual((code, err), (0, ""), out + self.tab.text)
        entry = entries.read("Orchestrator")
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry)), ("orchestrator", IDENTITY, entries.RUNS))

    def test_an_agent_does_not_take_a_role_from_a_session_that_ended(self):
        self.pid = self.window_in_tab()
        entries.give_up(entries.add("other", tool="claude", folder=str(self.root), role="overseer"))
        self.as_agent("orchestrator")
        self.answers(self.take(role="overseer", person=False)[2])
        self.assertIn("other holds the role overseer already", self.take(role="overseer", person=False)[2])
        self.assertEqual((entries.state(entries.read("other")), self.tab_calls(), self.notes()), (entries.ENDED, [], []))
        self.assertTrue(move._began(self.pid))

    def test_a_listed_session_without_a_tab_does_not_end(self):
        entry = self.taken()
        with mock.patch.object(own_tab, "of", return_value=None):
            code, _, err = self.run_it("y")
        self.assertEqual((code, entries.read("plum")), (1, entry))
        self.assertIn("finds no tab in which it could open it again. Nothing changed", err)

    def test_the_options_keep_what_the_session_had(self):
        given = ["--model", "small", "--settings", json.dumps({"env": {"A": "b"}, "hooks": {"Stop": [{"own": 1}]}}), "--append-system-prompt", "say sesame", "--strict-mcp-config"]
        with mock.patch.object(take_over.role, "task", return_value={"agent": "overseer"}):
            words = take_over.options(given, "overseer", str(self.root))
            again = take_over.options(words, "overseer", str(self.root))
        self.assertEqual(sorted(words), sorted(again))
        settings = json.loads(words[1])
        self.assertEqual((settings["env"], settings["hooks"]["Stop"][0], len(settings["hooks"]["Stop"])), ({"A": "b"}, {"own": 1}, 2))
        for part in ("small", "say sesame", "--strict-mcp-config", "overseer"):
            self.assertIn(part, words)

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
        for given in take_over.ROLES:
            code, out, err = self.take("n", role=given, person=person)
            with self.subTest(known=known, source=source, given=given):
                self.assertEqual((entries.read("plum"), entries.now(entries.process(self.pid))), (before, entries.RUNS))
                if known in (None, given):
                    self.assertEqual((code, err), (0, ""))
                    self.assertIn("Nothing changed.", out)
                else:
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn(f"{source} knows it as {known}, and a session keeps its role. For the role {given}, end it and start a new session, also with the same name: steer start plum --role {given}", err)

    def test_a_session_keeps_the_role_that_the_list_knows(self):
        entry = self.taken(role="worker")
        self.pid = entry["process"]["pid"]
        for name, change in {
            "runs": {},
            "opened again by hand": {"process": entry["process"] | {"began": entry["process"]["began"] - 1}},
            "another conversation": {"conversation": "11111111-1111-4111-8111-111111111111"},
        }.items():
            for known in take_over.ROLES:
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

    def test_a_role_that_the_older_files_know_moves_into_the_list(self):
        for file, held, role in ((role_holder.FILE, {"id": IDENTITY, "process": []}, "orchestrator"), (role_holder.OVERSEERS, {IDENTITY: []}, "overseer")):
            with self.subTest(role):
                place = self.older(file, held)
                self.pid = self.window_in_tab()
                code, out, err = self.take("y", role=role)
                self.assertEqual((code, err), (0, ""), out + self.tab.text)
                entry = entries.read("plum")
                process = (entry["process"]["pid"], entry["process"]["began"])
                self.settles(process[0])
                self.assertEqual((entry["role"], role_holder.who(process)["role"]), (role, role))
                os.kill(process[0], signal.SIGTERM)
                self.until(lambda entry=entry: entries.state(entry) == entries.ENDED)
                entries.place("plum").unlink()
                place.unlink()

    def test_a_file_of_the_roles_that_cannot_be_read_is_no_missing_role(self):
        self.pid = self.window_in_tab()
        for file in (role_holder.FILE, role_holder.OVERSEERS):
            for held in ("{", "[]", '{"id": 5}', '{"id": "another", "process": 7}', "[" * 100_000):
                place = self.older(file, held)
                for given in take_over.ROLES:
                    code, out, err = self.take("y", role=given)
                    with self.subTest(file=file, held=held[:40], given=given):
                        self.assertEqual((code, out, self.tab_calls(), entries.read("plum")), (1, "", [], None))
                        self.assertIn(f"STEER-IT cannot read {place}, so it does not know who has which role", err)
                place.unlink()
        damaged = entries.place("other")
        damaged.parent.mkdir(parents=True, exist_ok=True)
        damaged.write_text("{")
        self.assertIn("steer set-aside other", self.take("y", role="worker")[2])
        self.assertTrue(move._began(self.pid))

    def test_the_orchestrator_changes_no_role_either(self):
        self.pid = self.window_in_tab()
        self.as_agent("orchestrator")
        self.older(role_holder.OVERSEERS, {IDENTITY: []})
        code, _, err = self.take(role="worker", person=False)
        self.assertEqual((code, entries.read("plum"), self.tab_calls()), (1, None, []))
        self.assertIn("knows it as overseer, and a session keeps its role", err)
        self.assertNotIn("nothing ended yet", err)

    def test_a_takeover_does_not_replace_another_conversation_with_the_same_name(self):
        self.pid = self.window_in_tab()
        entries.give_up(entries.add("plum", tool="claude", folder=str(self.root), role="overseer", conversation="old-one"))
        before = entries.read("plum")
        for given in ("overseer", "worker"):
            code, out, err = self.take("y", role=given)
            with self.subTest(given):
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
