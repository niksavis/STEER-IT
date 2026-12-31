import contextlib
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import asked, background_list, caller, claude, cli, control, delivery, herdr, hook, host_tab, idle, lifecycle, move, needs, processes, restart, role, role_holder, seat, seen, start_values, state, status, tracker, turn_end, watch
from steer_it.session import Group, SourceError, state_folder
from tests.test_move import ATTACH, COPIED, IDENTITY, Window

FOOT = "─────\n ❯ \n─────\n  ⏵⏵ {} on (shift+tab to cycle)"


GIVEN = restart.ready.given


class Restarting(Window):
    def setUp(self):
        super().setUp()
        for name in (*tracker.AGENTS, "CLAUDE_CODE_SESSION_ID"):
            os.environ.pop(name, None)
        self.above = self.patched(caller, "_above", return_value=[caller.FIRST])
        self.screen = self.patched(delivery, "shown", return_value=("", "w1:p1"))
        self.patched(restart, "STOPS_WITHIN", new=0.4)
        self.patched(restart, "SETTLES_WITHIN", new=0.1)

    def patched(self, owner, name, **more):
        patch = mock.patch.object(owner, name, **more)
        self.addCleanup(patch.stop)
        return patch.start()

    def refuses_to_end(self):
        self.touch("deaf")
        self.patched(restart.move, "ENDS_WITHIN", new=0.6)

    def in_an_empty_herdr_tab(self):
        self.patched(herdr, "agents", return_value=[{"agent": "claude", "pane_id": "w1:p1", "agent_session": {"value": IDENTITY}}])
        self.patched(herdr, "screen", return_value=f"Ready.\n{'─' * 40} {self.name} ─\n❯\xa0\n{'─' * 47}\n  manual mode on")

    def touch(self, *names):
        for name in names:
            (self.root / name).touch()

    def turn(self, window, mode="default", tasks=0, timers=0, single=()):
        store = next(store for store, tool in state.STORES.items() if tool == "claude")
        place = seen.path(store, "claude", IDENTITY)
        seen._replace(place, {"id": IDENTITY, "state": "idle"})
        seen._replace(state_folder() / store / turn_end.FOLDER / place.name, {"pid": window.pid, "pid_start": int(move._began(window.pid)), "at": time.time(), "mode": mode, "background": {"tasks": tasks, "timers": timers, "single": list(single)}, "ticks": {}})

    def watcher(self):
        program = self.root / "bin" / "steer"
        program.write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(idle.__file__).parents[1])!r})\nfrom steer_it import cli\nsys.exit(cli.main())\n")
        program.chmod(0o755)
        self.patched(restart.role, "_program", return_value=str(program))
        return idle.hook(str(program), f"--workspace={self.root}")

    def locked(self, window):
        place, until = idle._place(window.pid, move._began(window.pid)), time.monotonic() + 10
        while not any(idle._holds(each.pid, place) for each in self.below(window)) and time.monotonic() < until:
            time.sleep(0.02)

    def waits_for_messages(self, begin):
        watcher, program = self.watcher(), self.root / "bin" / "waits"
        wait = "import fcntl, sys, time; held = open(sys.argv[1], 'w'); fcntl.flock(held, fcntl.LOCK_EX); time.sleep(60)"
        program.write_text(f"#!/bin/sh\nwhile [ ! -e '{self.root}/place' ]; do sleep 0.02; done\nexec {sys.executable} -c \"{wait}\" \"$(cat '{self.root}/place')\"\n")
        program.chmod(0o755)
        self.patched(restart.role, "programs", return_value=[str(self.root / "bin" / "steer"), str(program)])
        (self.root / "hook").write_text(watcher)
        (self.root / "hook of messages").write_text(idle.bring.hook(str(program)))
        window = begin()
        self.turn(window)
        self.locked(window)
        place = idle._place(window.pid, move._began(window.pid), idle.BRING)
        place.parent.mkdir(parents=True, exist_ok=True)
        (self.root / "next").write_text(str(place))
        (self.root / "next").rename(self.root / "place")
        until = time.monotonic() + 10
        while not any(idle._holds(each.pid, place) for each in self.below(window)) and time.monotonic() < until:
            time.sleep(0.02)
        return window

    def run_it(self, *answers, person=True, **options):
        out, err = io.StringIO(), io.StringIO()
        self.asked = []

        def answer(text):
            self.asked.append(text)
            return answers[len(self.asked) - 1]

        with mock.patch("sys.stdin.isatty", return_value=person), mock.patch("builtins.input", answer), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = restart.run(self.name, **options)
        return code, out.getvalue(), err.getvalue()

    def below(self, window):
        return [each for each in processes.tree(window.pid, processes.every())[1:] if each.state not in restart.DEAD]

    def runs(self, found):
        now = processes.every()
        return [each for each in found if each.pid in now and now[each.pid].began == each.began and now[each.pid].state not in restart.DEAD]

    def notes(self):
        return sorted((state_folder() / restart.FOLDER).glob("*.json"))

    def in_seat(self, session="own", **more):
        seat._put({"session": session, "host": seat.here(), "lease_until": (seat._now() + seat.RENEW).isoformat(), "parent_session": "its-parent", "pid": os.getpid(), "pid_start": seat.started(os.getpid()), **more})

    def in_a_session(self, started_as="overseer"):
        vendor = seen.vendor
        self.above.return_value = [os.getpid(), caller.FIRST]
        self.patched(seen, "vendor", side_effect=lambda pid: "claude" if pid == os.getpid() else vendor(pid))
        role_holder.begins(started_as, "own", os.getpid())
        os.environ.update({"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "own"})

    def as_a_person(self):
        self.above.return_value = [caller.FIRST]
        for name in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
            del os.environ[name]

    def by_agent(self):
        real, self.own = restart.claude._entries, [{"sessionId": "own", "name": "Overseer", "pid": os.getpid()}]
        self.in_seat()
        self.patched(restart.claude, "_entries", side_effect=lambda *given, **more: [*real(*given, **more), *self.own])
        self.patched(restart.resolver, "workspace", return_value=self.root)
        self.ready = self.patched(restart.ready, "given", return_value=True)
        self.in_a_session()


class Restarts(Restarting):
    def test_an_idle_session_goes_on_with_the_same_conversation_and_a_size(self):
        window = self.session("--model", "small")
        self.turn(window)
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(window.wait(5), -signal.SIGTERM)
        self.assertFalse((self.root / "copy").exists())
        words = self.calls()[0]
        self.assertEqual(words[1:4], ["--bg", "--resume", IDENTITY])
        self.assertIn("--autocompact=200k", words)
        self.assertIn("--permission-mode=manual", words)
        self.assertIn("so it gets 200k", out)
        self.assertIn("Open it: steer attach plum", out)
        self.assertNotIn("This ends", out)
        self.assertNotIn("cannot see it", out)
        self.assertEqual(list((state_folder() / restart.FOLDER).glob("*.json")), [])

    def test_the_named_size_replaces_the_size_of_the_start(self):
        window = self.session("--autocompact", "150k", "--settings", json.dumps({"autoCompactWindow": 150000, "x": 1}))
        self.turn(window)
        code, out, _ = self.run_it("y", autocompact="300k")
        self.assertEqual(code, 0)
        words = self.calls()[0]
        self.assertEqual([word for word in words if "autocompact" in word.lower()], ["--autocompact=300k"])
        self.assertIn('"x": 1', " ".join(words))
        self.assertIn("It gets the autocompact size that you named, 300k", out)
        code, _, err = self.run_it(autocompact="5")
        self.assertEqual(code, 1)
        self.assertIn("no size for --autocompact", err)

    def test_the_tracker_session_name_comes_along(self):
        for has, first, passed, words in ((None, None, "plum", "does not know its tracker session name, so it gets plum"), ("", None, "", "It has no tracker session name and gets none"), ("fig", "fig", "fig", "It goes on with the tracker session name fig."), ("", "fig", "fig", "It goes on with the tracker session name fig."), ("other", "fig", "fig", "It goes on with the tracker session name fig."), ("plum", "plum", "plum", "")):
            with self.subTest(has=has, first=first):
                window = self.session()
                self.turn(window)
                process = [window.pid, move._began(window.pid)]
                start_values._keep(IDENTITY, {"id": IDENTITY, "process": process} | ({} if has is None else {"has": [*process, has]}) | ({"tracker": first} if first else {}))
                code, out, _ = self.run_it("y")
                self.assertEqual(code, 0)
                self.assertIn(words, out)
                self.assertEqual(bool(words), "tracker session name" in out)
                settings = next(word for word in self.calls()[-1] if word.startswith("--settings="))
                self.assertEqual(json.loads(settings.partition("=")[2])["env"], {"BASICLY_TRACKER_SESSION": passed} | ({} if passed else {"ORCH_SESSION_ID": ""}))
                self.end_all()

    def test_the_size_of_the_start_comes_back(self):
        window = self.session()
        self.turn(window)
        start_values._keep(IDENTITY, {"id": IDENTITY, "autocompact": 250000, "process": [window.pid, move._began(window.pid)]})
        code, out, _ = self.run_it("y")
        self.assertEqual(code, 0)
        self.assertIn("--autocompact=250k", self.calls()[0])
        self.assertIn("the autocompact size of its start, 250k", out)

    def test_each_loss_is_named_and_a_no_changes_nothing(self):
        self.touch("busy")
        window = self.session(status="busy")
        while len(self.below(window)) < 2:
            time.sleep(0.01)
        self.screen.return_value = ("", "")
        code, out, _ = self.run_it("n")
        self.assertEqual(code, 0)
        self.assertIn("This ends: the step that it works on now, sh (process", out)
        self.assertIn("sleep (process", out)
        self.assertIn("background tasks, subagents and timers", out)
        self.assertIn("text that was typed and not sent", out)
        self.assertIn("Nothing changed.", out)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_an_open_question_and_background_tasks_are_named(self):
        window = self.session()
        self.turn(window, tasks=2, timers=3, single=(time.time() + 60, time.time() + 9000))
        with mock.patch.object(asked, "open_ids", return_value={IDENTITY: ["one"]}):
            _, out, _ = self.run_it("n")
        self.assertIn("a question that waits for your answer, 2 background tasks that it had when its last turn ended, 1 one-time timer that is due now or in the next 2 minutes.", out)
        self.assertIn("Claude Code brings back the 2 timers that it had when its last turn ended.", out)
        self.assertIsNone(window.poll())

    def test_hard_stops_exactly_the_listed_command_that_ignores_a_normal_end(self):
        self.touch("stubborn")
        other = Bystander()
        self.addCleanup(other.close)
        window = self.session()
        self.turn(window)
        found = self.below(window)
        self.assertEqual(len(found), 2)
        code, out, err = self.run_it("y", hard=True)
        self.assertEqual((code, err), (0, ""))
        for each in found:
            self.assertIn(f"{each.name} (process {each.pid})", out)
        self.assertEqual(self.runs(found), [])
        self.assertTrue(other.lives())
        self.assertEqual(len(self.calls()), 1)

    def test_without_hard_a_command_that_lives_on_is_named_and_not_stopped(self):
        self.touch("stubborn")
        window = self.session()
        self.turn(window)
        found = self.below(window)
        code, out, _ = self.run_it("y")
        self.assertEqual(code, 0)
        self.assertEqual(self.runs(found), found)
        self.assertIn("This still runs after the end: sh (process", out)

    def test_a_command_that_cannot_be_stopped_opens_no_second_session(self):
        self.touch("stubborn")
        window = self.session()
        self.turn(window)
        found = self.below(window)
        with mock.patch.object(restart, "_tell"):
            code, _, err = self.run_it("y", hard=True)
        self.assertEqual(code, 1)
        self.assertEqual(self.calls(), [])
        self.assertIn(f"this still runs: {found[0].name} (process {found[0].pid})", err)
        self.assertIn("End it yourself: kill", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)
        code, _, err = self.run_it("y")
        self.assertEqual(code, 1)
        self.assertIn("a restart of plum stopped half way", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)
        self.assertEqual(self.asked, [])

    def test_a_command_that_begins_during_the_end_opens_no_second_session(self):
        self.touch("leaves")
        window = self.session()
        self.turn(window)
        code, _, err = self.run_it("y", hard=True)
        self.assertEqual(code, 1)
        self.assertEqual(self.calls(), [])
        self.assertIn("this still runs: sleep (process", err)

    def test_a_session_that_does_not_end_offers_hard_and_stays(self):
        self.refuses_to_end()
        window = self.session()
        self.turn(window)
        code, _, err = self.run_it("y")
        self.assertEqual(code, 1)
        self.assertIn("steer restart plum --hard", err)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])
        self.assertEqual(len(self.notes()), 1)
        code, _, _ = self.run_it("y", hard=True)
        self.assertEqual(code, 0)
        self.assertEqual(window.wait(5), -signal.SIGKILL)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.notes(), [])

    def test_a_session_that_ends_after_the_wait_leaves_the_way_back(self):
        self.refuses_to_end()
        window = self.session("--model", "small")
        self.turn(window)
        self.assertEqual(self.run_it("y")[0], 1)
        window.kill()
        window.wait()
        code, _, err = self.run_it("y")
        self.assertEqual(code, 1)
        self.assertIn("a restart of plum stopped half way", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)
        self.assertIn("--model small", err)
        self.assertEqual(self.asked, [])

    def test_a_note_holds_no_inline_credential_and_names_what_is_missing(self):
        window = self.session("--model", "small", "--allowedTools", "Bash(curl sesame)", "--mcp-config", '{"mcpServers": {"a": {"env": {"KEY": "sesame"}}}}', "tools.json", "--settings", json.dumps({"env": {"KEY": "sesame"}, "x": "sesame"}))
        self.turn(window)
        with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
            self.run_it("y")
        (note,) = self.notes()
        self.assertNotIn("sesame", note.read_text())
        window.wait(5)
        code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertNotIn("sesame", err)
        for part in ("--mcp-config tools.json", "--model small", "add --allowedTools and the inline part of --mcp-config and the env of --settings and the x of --settings yourself"):
            self.assertIn(part, err)

    def test_a_session_that_ends_at_the_question_names_its_mode_and_options(self):
        window = self.session("--model", "small", "--permission-mode", "plan")
        self.turn(window, "plan")
        with mock.patch.object(restart.os, "pidfd_open", side_effect=ProcessLookupError):
            code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls()), (1, []))
        for part in ("ended in the meantime", "--permission-mode=plan", "--model small", f"cd {self.root / 'work'}"):
            self.assertIn(part, err)

    def test_a_second_restart_during_the_first_reads_no_note_and_removes_none(self):
        window = self.session()
        self.turn(window)
        opens, tried = move._go_on, []

        def between(offer, *then):
            tried.extend([self.notes(), self.run_it("y"), self.notes()])
            return opens(offer, *then)

        with mock.patch.object(move, "_go_on", between):
            code, _, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        before, (second, _, said), after = tried
        self.assertEqual((second, len(before), after), (1, 1, before))
        self.assertIn("moves or restarts another session now", said)
        self.assertNotIn("claude --resume", said)
        self.assertEqual(len(self.calls()), 1)

    def test_an_old_note_does_not_stop_another_session_with_the_same_name(self):
        window = self.session()
        self.turn(window)
        place = state_folder() / restart.FOLDER / "old.json"
        seen._replace(place, {"id": "gone", "name": "plum", "at": 1.0, "process": [1, "1"], "command": "claude --resume gone"})
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("An earlier restart of another session with the name plum stopped half way", out)
        self.assertIn("claude --resume gone", out)
        self.assertIn(f"To forget it, delete {place}. Go on with it", out)
        self.assertEqual(self.notes(), [place])
        self.assertEqual(len(self.calls()), 1)

    def test_a_note_goes_when_its_conversation_runs_in_another_process(self):
        window = self.session()
        self.turn(window)
        seen._replace(state_folder() / restart.FOLDER / "old.json", {"id": IDENTITY, "name": "plum", "at": 1.0, "process": [1, "1"], "command": "claude"})
        code, out, _ = self.run_it("n")
        self.assertEqual((code, self.notes()), (0, []))
        self.assertNotIn("half way", out)

    def test_no_answer_at_the_question_changes_nothing(self):
        window = self.session()
        self.turn(window)
        with mock.patch.object(move, "input", create=True, side_effect=EOFError):
            code, out, err = self.run_it()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Nothing changed.", out)
        self.assertIsNone(window.poll())

    def test_a_session_list_that_fails_after_the_end_names_the_next_step(self):
        window = self.session()
        self.turn(window)
        real = restart.claude._entries

        def fails(*given):
            if window.poll() is None:
                return real(*given)
            raise SourceError("claude agents gave no answer.")

        with mock.patch.object(restart.claude, "_entries", side_effect=fails):
            code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls()), (1, []))
        self.assertIn("plum ended, and STEER-IT opened nothing, because it cannot see if the session runs again: claude agents gave no answer.", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)

    def test_what_cannot_be_compared_after_the_restart_is_said(self):
        for found, words in (({"side_effect": SourceError("no")}, "what it had at its start"), ({"return_value": ([], ["its agent keeper"])}, "its agent keeper")):
            window = self.session()
            self.turn(window)
            start_values._keep(IDENTITY, {"id": IDENTITY, "process": [window.pid, move._began(window.pid)]})
            with self.subTest(words), mock.patch.object(start_values, "compared", **found), mock.patch.object(restart.claude, "running", return_value={"pid": 1}):
                code, out, _ = self.run_it("y")
                self.assertEqual(code, 0)
                self.assertIn(f"STEER-IT cannot see if this came back: {words}", out)
            self.end_all()

    def test_a_command_with_the_number_of_a_listed_one_is_not_stopped(self):
        other = Bystander()
        self.addCleanup(other.close)
        now = processes.every()[other.process.pid]
        old = restart.Program(now.pid, now.began - 1, now.name)
        offer = mock.Mock(below=(old,), at=now.began, session=mock.Mock(pid=0))
        self.assertEqual(restart._clear(offer, set()), [])
        restart._tell(old, signal.SIGKILL)
        self.assertTrue(other.lives())

    def test_a_new_command_that_lost_its_parent_is_found_by_its_process_group(self):
        known = {each.pid: each for each in (processes.Process(1, 0, 1, "init", "S", 0, 1), processes.Process(50, 1, 5, "server", "S", 0, 42), processes.Process(51, 1, 11, "late", "S", 0, 42), processes.Process(52, 1, 11, "other", "S", 0, 52))}
        offer = mock.Mock(below=(restart.Program(42, 7, "sh"),), at=10, session=mock.Mock(pid=40))
        with mock.patch.object(processes, "every", return_value=known):
            self.assertEqual(restart._new(offer, set()), {restart.Program(51, 11, "late")})

    def test_a_background_session_ends_by_its_own_command_and_keeps_its_options(self):
        window = self.session(kind="background", id=ATTACH)
        self.status(window.pid, move._began(window.pid), jobId=ATTACH)
        self.job(ATTACH, "--model", "small", "--permission-mode", "plan")
        self.in_an_empty_herdr_tab()
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((self.root / "stopped").read_text(), ATTACH)
        self.assertEqual(self.calls()[0][1:], ["--bg", "--resume", IDENTITY])
        self.assertIn("It goes on in plan mode", out)
        self.assertIn("cannot see it: background tasks, subagents and timers, because steer hook --state kept no count of them at the end of a turn, its tracker session name", out)

    def test_a_background_session_that_takes_messages_restarts_as_before_and_takes_them_after_it(self):
        window = self.behind("--model", "small")
        background_list.begin("plum", IDENTITY)
        self.assertEqual(role_holder.who((window.pid, int(move._began(window.pid))))["name"], "plum")
        self.in_an_empty_herdr_tab()
        code, _, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        now = next(entry["pid"] for entry in move.claude._entries(5) if entry["sessionId"] == IDENTITY)
        self.assertNotEqual(now, window.pid)
        self.assertEqual(role_holder.who((now, int(move._began(now))))["name"], "plum")

    def behind(self, *flags, mode="default"):
        window = self.session(kind="background", id=ATTACH)
        self.status(window.pid, move._began(window.pid), jobId=ATTACH)
        self.job(ATTACH, *flags)
        self.turn(window, mode)
        return window

    def test_two_restarts_in_a_row_keep_the_id(self):
        self.turn(self.session("--model", "small"))
        for size in ("so it gets 200k", "It keeps the autocompact size that it has now", "It keeps the autocompact size that it has now"):
            code, out, err = self.run_it("y")
            self.assertEqual((code, err), (0, ""))
            self.assertIn(size, out)
            running = [entry for entry in move.claude._entries(5) if entry["sessionId"] == IDENTITY]
            self.assertEqual([entry["name"] for entry in running], ["plum"])
            self.turn(mock.Mock(pid=running[0]["pid"]))
        self.assertFalse((self.root / "copy").exists())
        self.assertEqual([call[1:] for call in self.calls()[1:]], [["--bg", "--resume", IDENTITY]] * 2)

    def test_another_size_for_a_background_session_ends_nothing_and_names_the_way(self):
        window = self.behind("--model", "small", "--autocompact=200k")
        code, _, err = self.run_it(autocompact="300k")
        self.assertEqual(code, 1)
        for part in ("with 300k it would open a copy under another id", f"claude stop {ATTACH} && cd {self.root / 'work'} && claude --resume {IDENTITY} --name=plum", "--model small", "--autocompact=300k"):
            self.assertIn(part, err)
        with self.assertRaises(SourceError) as refused:
            restart.look("plum", "300k", person=False)
        self.assertNotIn("small", str(refused.exception))
        self.assertIsNone(window.poll())
        self.assertEqual(self.run_it("y", autocompact="200000")[0], 0)

    def test_a_mode_that_changes_during_the_restart_opens_nothing(self):
        def default(mode):
            settings = self.root / "work" / ".claude" / "settings.json"
            settings.parent.mkdir(exist_ok=True)
            settings.write_text(json.dumps({"permissions": {"defaultMode": mode}}))

        def saved(*flags):
            self.job(ATTACH, *flags)

        def unreadable():
            (self.root / "home" / "jobs" / ATTACH / "state.json").write_text("{")

        plain, plan = ("--model", "small"), ("--model", "small", "--permission-mode=plan")
        for flags, change, given, now, before in (
            (plain, default, ("bypassPermissions",), "bypassPermissions", "manual"),
            (plain, default, ("acceptEdits",), "acceptEdits", "manual"),
            (plan, saved, ("--model", "small", "--permission-mode=auto"), "auto", "plan"),
            (plan, saved, ("--model", "small", "--dangerously-skip-permissions"), "bypassPermissions", "plan"),
            (plain, unreadable, (), "an unknown", "manual"),
        ):
            for person in (True, False):
                with self.subTest(now=now, before=before, person=person):
                    default("manual")
                    window = self.behind(*flags)
                    offer, ends = restart.look("plum", person=person), restart._end

                    def then_changes(*told, ends=ends, change=change, given=given):
                        late = ends(*told)
                        change(*given)
                        return late

                    with mock.patch.object(restart, "_end", then_changes), self.assertRaises(SourceError) as refused:
                        restart.again(offer, offer.session.mode, None, False, person)
                    self.assertIsNotNone(window.poll())
                    self.assertEqual(self.calls(), [])
                    said = str(refused.exception)
                    self.assertIn(f"plum ended, and STEER-IT opened nothing, because the mode in which Claude Code would open it changed during the end, from {before} mode to {now} mode", said)
                    self.assertEqual("--model small" in said, person)
                    code, _, err = self.run_it()
                    self.assertEqual(code, 1)
                    for text in (said, err) if person else (err,):
                        self.assertIn(f"claude --resume {IDENTITY} --name=plum --permission-mode={before}", text)
                        self.assertNotIn("--bg", text)
                    for note in self.notes():
                        note.unlink()
                    self.end_all()

    def test_a_mode_that_changes_while_the_session_opens_is_no_success(self):
        self.behind("--model", "small", "--permission-mode=plan")
        opens = move._go_on

        def changes_first(*given):
            self.job(ATTACH, "--model", "small", "--permission-mode=auto")
            return opens(*given)

        with mock.patch.object(move, "_go_on", changes_first):
            code, out, err = self.run_it("y")
        self.assertEqual(code, 1)
        self.assertNotIn("goes on with the same conversation in", out)
        self.assertIn("plum runs again, but the mode in which Claude Code opens it changed at the same time, from plan mode to auto mode. STEER-IT cannot see if this came back: what it had at its start. Look at its mode before you go on: steer attach plum", err)

    def test_a_mode_that_changes_while_the_running_sessions_are_listed_opens_nothing(self):
        window = self.behind("--model", "small", "--permission-mode=plan")
        listed = move._ids

        def changes_first():
            self.job(ATTACH, "--model", "small", "--permission-mode=auto")
            return listed()

        with mock.patch.object(move, "_ids", changes_first):
            code, _, err = self.run_it("y")
        self.assertIsNotNone(window.poll())
        self.assertEqual((code, self.calls()), (1, []))
        self.assertIn("changed during the end, from plan mode to auto mode", err)

    def test_a_default_mode_that_changes_when_the_mode_was_in_doubt_opens_nothing(self):
        settings = self.root / "work" / ".claude" / "settings.json"
        settings.parent.mkdir()

        def default(mode):
            settings.write_text(json.dumps({"permissions": {"defaultMode": mode}}))

        default("manual")
        window = self.behind("--model", "small", mode="acceptEdits")
        offer, ends = restart.look("plum"), restart._end
        self.assertEqual(offer.session.mode, restart.UNKNOWN)
        default("plan")
        with self.assertRaisesRegex(SourceError, "it changed since you read this"):
            restart.again(offer, offer.session.mode, None, False)
        self.assertIsNone(window.poll())
        default("manual")

        def then_changes(*told):
            late = ends(*told)
            default("plan")
            return late

        with mock.patch.object(restart, "_end", then_changes), self.assertRaises(SourceError) as refused:
            restart.again(offer, offer.session.mode, None, False)
        self.assertEqual(self.calls(), [])
        self.assertIn(f"claude --resume {IDENTITY} --name=plum --permission-mode=manual", str(refused.exception))
        (note,) = self.notes()
        self.assertIn("--permission-mode=manual", note.read_text())

    def test_a_session_without_a_message_ends_for_nobody(self):
        window = self.session()
        self.turn(window)
        self.saves(IDENTITY).unlink()
        for person, more in ((True, {}), (True, {"hard": True}), (False, {})):
            with self.subTest(person=person, **more), mock.patch.object(restart.entries, "used_by", return_value=True):
                with self.assertRaisesRegex(SourceError, "plum did not restart: it has no message yet, so Claude Code saved no conversation"):
                    restart.look("plum", None, person)
                if person:
                    code, _, err = self.run_it("y", **more)
                    self.assertEqual((code, self.asked, self.calls()), (1, [], []))
                    self.assertIn("it has no message yet", err)
                self.assertIsNone(window.poll())

    def test_a_conversation_that_goes_after_the_question_ends_nothing(self):
        window = self.session()
        self.turn(window)
        real = restart._asked

        def then_clears(offer):
            self.saves(IDENTITY).unlink()
            return real(offer)

        with mock.patch.object(restart, "_asked", side_effect=then_clears):
            code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls(), window.poll()), (1, [], None))
        self.assertIn("it has no message yet", err)

    def test_a_program_in_the_background_that_does_not_open_the_conversation_did_not_come_back(self):
        self.turn(self.session())
        self.touch("no conversation")
        with mock.patch.object(move, "OPENS_WITHIN", 1.5):
            code, out, err = self.run_it("y")
        self.assertEqual((code, len(self.calls())), (1, 1))
        self.assertNotIn("goes on with the same conversation in", out)
        self.assertIn("plum ended and did not come back: STEER-IT does not see it run again. claude agents does not show it as open.", err)

    def test_each_way_back_of_a_background_session_names_the_mode(self):
        def fails(*given, **more):
            raise SourceError("claude agents gave no answer.")

        stays = [restart.Program(4000000, 1, "sleep")]
        for owner, name, instead, hard, said in (
            (restart, "_clear", lambda *given: stays, True, "this still runs: sleep"),
            (restart.claude, "_entries", fails, False, "cannot see if the session runs again"),
            (move, "run_tool", fails, False, "does not see it run again"),
        ):
            with self.subTest(said):
                window = self.behind("--model", "small", "--permission-mode=plan")
                offer, ends = restart.look("plum"), restart._end
                with contextlib.ExitStack() as patches:

                    def then_fails(*told, patches=patches, owner=owner, name=name, instead=instead, ends=ends):
                        late = ends(*told)
                        patches.enter_context(mock.patch.object(owner, name, instead))
                        return late

                    patches.enter_context(mock.patch.object(restart, "_end", then_fails))
                    patches.enter_context(mock.patch.object(move, "OPENS_WITHIN", 0.1))
                    with self.assertRaises(SourceError) as refused:
                        restart.again(offer, offer.session.mode, None, hard)
                self.assertIsNotNone(window.poll())
                self.assertIn(said, str(refused.exception))
                self.assertIn(f"claude --resume {IDENTITY} --name=plum --permission-mode=plan", str(refused.exception))
                self.assertNotIn("--bg", str(refused.exception))
                self.assertEqual("When it shows up later, look at its mode before you go on" in str(refused.exception), owner is move)
                for note in self.notes():
                    note.unlink()
                self.end_all()

    def test_a_background_session_never_comes_back_in_a_wider_mode_unasked(self):
        for flags, last, shown, person, said in (
            (("--permission-mode=auto",), "default", None, True, "would open it in auto mode, not in manual mode"),
            (("--permission-mode=auto",), "auto", FOOT.format("manual mode"), True, "would open it in auto mode, not in manual mode"),
            (("--permission-mode=auto",), "auto", None, False, "would open it in auto mode, not in manual mode"),
            (("--permission-mode=bypassPermissions",), "bypassPermissions", None, True, "can skip the permission questions"),
            (("--dangerously-skip-permissions",), "default", None, True, "can skip the permission questions"),
            (("--permission-mode=auto",), "auto", None, True, "It goes on in auto mode, because Claude Code saved that mode for it"),
            (("--permission-mode=auto",), "auto", FOOT.format("auto mode"), False, "It goes on in auto mode."),
            (("--permission-mode=manual",), "acceptEdits", None, True, "It goes on in manual mode, because"),
            (("--permission-mode=plan",), "default", None, True, "It goes on in plan mode, because Claude Code saved that mode for it"),
            (("--permission-mode=plan",), "default", None, False, "It goes on in plan mode, because Claude Code saved that mode for it"),
            (("--permission-mode=auto",), "plan", None, True, "would open it in auto mode, not in plan mode"),
        ):
            with self.subTest(flags=flags, last=last, shown=shown, person=person):
                self.behind(*flags, mode=last)
                self.screen.return_value = (shown, "w1:p1")
                try:
                    text = "\n".join(restart.says(restart.look("plum", person=person), False))
                except SourceError as error:
                    text = str(error)
                self.assertIn(said, text)
                self.end_all()

    def test_the_default_mode_of_the_project_counts_for_a_background_session(self):
        settings = self.root / "work" / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}))
        self.behind("--model", "small")
        with self.assertRaisesRegex(SourceError, "can skip the permission questions"):
            restart.look("plum")

    def test_a_default_mode_of_the_project_that_the_last_turn_had_too_is_not_called_unknown_or_foreign(self):
        settings = self.root / "work" / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"permissions": {"defaultMode": "acceptEdits"}}))
        for shown, person, said in (
            (FOOT.format("accept edits"), True, "It goes on in acceptEdits mode."),
            (FOOT.format("accept edits"), False, "It goes on in acceptEdits mode."),
            (None, True, "It goes on in acceptEdits mode."),
            (None, False, "would open it in acceptEdits mode, not in manual mode"),
            (FOOT.format("manual mode"), True, "would open it in acceptEdits mode, not in manual mode"),
        ):
            with self.subTest(shown=shown, person=person):
                self.behind("--model", "small", mode="acceptEdits")
                self.screen.return_value = (shown, "w1:p1")
                try:
                    text = "\n".join(restart.says(restart.look("plum", person=person), False))
                except SourceError as error:
                    text = str(error)
                self.assertIn(said, text)
                self.assertNotIn("not the mode of its start", text)
                self.end_all()

    def test_a_mode_that_is_not_known_is_said_and_only_a_person_decides(self):
        in_settings = "--settings=" + json.dumps({"permissions": {"defaultMode": "acceptEdits"}})
        for flags, last, said in (
            ((in_settings,), "acceptEdits", "its start names a default mode in --settings"),
            ((in_settings,), "default", "its start names a default mode in --settings"),
            (("--model", "small"), "acceptEdits", "its last turn ran in acceptEdits mode, and the default mode that STEER-IT can read is manual"),
            (("--model", "small"), "", "STEER-IT does not know the mode of its last turn"),
        ):
            with self.subTest(flags=flags, last=last):
                window = self.behind(*flags, mode=last)
                with self.assertRaisesRegex(SourceError, "does not know in which mode it would go on") as refused:
                    restart.look("plum", person=False)
                self.assertIn(said, str(refused.exception))
                self.assertIsNone(window.poll())
                text = "\n".join(restart.says(restart.look("plum"), False))
                self.assertIn("It goes on in an unknown mode, because Claude Code saved no mode for it", text)
                self.assertIn(said, text)
                self.end_all()

    def test_a_wider_mode_that_only_the_settings_or_the_last_turn_show_is_refused(self):
        for flags, last in ((("--settings=" + json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}),), "default"), (("--model", "small"), "bypassPermissions")):
            for person in (True, False):
                with self.subTest(flags=flags, person=person):
                    self.behind(*flags, mode=last)
                    with self.assertRaisesRegex(SourceError, "can skip the permission questions"):
                        restart.look("plum", person=person)
                    self.end_all()

    def test_a_refusal_names_what_the_printed_command_ends_and_the_command_can_be_copied(self):
        window = self.behind("--model", "small", "--autocompact=200k")
        self.turn(window, tasks=1)
        _, _, err = self.run_it(autocompact="300k")
        self.assertLess(0, err.find("This ends: 1 background task that"))
        self.assertLess(err.find("This ends: "), err.find(f"claude stop {ATTACH} && "))
        self.assertTrue(err.endswith("--autocompact=300k\n"), err)

    def test_a_background_session_without_a_size_is_not_said_to_keep_one(self):
        self.behind("--model", "small")
        self.assertIn("It has no autocompact size, and a restart in the background cannot give it one.", "\n".join(restart.says(restart.look("plum"), False)))

    def test_a_window_that_was_in_the_background_ends_nothing_and_names_the_way(self):
        window = self.session("--model", "small")
        self.turn(window)
        self.job(ATTACH, "--model", "small")
        code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("would open a copy of it under another id. It keeps its id when you open it in a terminal. End it in its window, then run: cd ", err)
        self.assertIsNone(window.poll())

    def test_a_copy_under_another_id_is_no_success(self):
        self.behind("--model", "small")
        (self.root / "copies").touch()
        code, out, err = self.run_it("y")
        self.assertEqual(code, 1)
        self.assertIn(f"opened a copy of its conversation in place of it. The id of the session is {IDENTITY}, the id of the copy is copy.", err)
        self.assertIn(f"claude attach {COPIED}", err)
        self.assertNotIn("goes on with the same conversation", out)

    def test_the_role_is_free_again_when_the_new_start_fails(self):
        for kind in ("worker", "orchestrator"):
            with self.subTest(kind):
                work, _ = self.in_role(kind)
                with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
                    code, _, err = self.run_it("y")
                self.assertEqual(code, 1)
                self.assertIn("it did not open", err)
                self.assertEqual([*state_folder().glob("*-start*.json")], [])
                with contextlib.chdir(work), role.one_start(kind):
                    pass
                self.end_all()

    def test_a_caller_that_is_no_person_reads_no_start_options(self):
        window = self.session("--model", "small")
        self.turn(window)
        self.in_seat()
        own = [{"sessionId": "own", "name": "Overseer", "pid": os.getpid()}]
        real = restart.claude._entries
        self.patched(restart.claude, "_entries", side_effect=lambda *given: [*real(*given), *own])
        self.patched(restart.resolver, "workspace", return_value=self.root)
        self.patched(move, "OPENS_WITHIN", new=0)
        self.patched(move, "run_tool", side_effect=SourceError("no such option --model small"))
        self.patched(restart.ready, "given", return_value=True)
        self.in_a_session()
        said = [self.run_it()[2], self.run_it()[2]]
        self.assertIn("does not see it run again. The conversation is saved. A person can go on with it in a terminal: steer restart plum", said[0])
        self.assertIn("a restart of plum stopped half way", said[1])
        own[0]["sessionId"] = "a worker"
        said.append(self.run_it()[2])
        self.assertIn("only a person in a terminal, the Orchestrator or the Overseer", said[2])
        self.assertNotIn("half way", said[2])
        for each in said:
            self.assertNotIn("small", each)
            self.assertNotIn("--resume", each)

    def test_the_command_refuses_an_orchestrator_and_an_overseer_when_the_mode_is_not_known(self):
        in_settings = "--settings=" + json.dumps({"permissions": {"defaultMode": "acceptEdits"}, "model": "plum-secret"})
        window = self.behind(in_settings, mode="acceptEdits")
        process = [window.pid, move._began(window.pid)]
        start_values._keep(IDENTITY, {"id": IDENTITY, "process": process, "has": [*process, ""]})
        real = restart.claude._entries
        self.patched(restart.resolver, "workspace", return_value=self.root)
        for name, held in (("Orchestrator", {"session": "its-overseer", "parent_session": "own"}), ("Overseer", {})):
            self.in_seat(**held)
            for file in (role_holder.FILE, role_holder.OVERSEERS):
                (state_folder() / file).unlink(missing_ok=True)
            self.in_a_session(name)
            own = [{"sessionId": "own", "name": name, "pid": os.getpid()}]
            with self.subTest(name), mock.patch.object(restart.claude, "_entries", side_effect=lambda *given, own=own: [*real(*given), *own]), mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "own"}):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch("sys.argv", ["steer", "restart", "plum"]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main()
                self.assertEqual((code, out.getvalue(), self.calls()), (1, "", []))
                self.assertIn("STEER-IT does not know in which mode it would go on, because Claude Code saved no mode for it", err.getvalue())
                self.assertIn("A person can do it in a terminal: steer restart plum", err.getvalue())
                self.assertNotIn("plum-secret", err.getvalue())
                self.assertIsNone(window.poll())

    def in_role(self, kind):
        work = self.root / "work"
        (work / ".git").mkdir(exist_ok=True)
        with contextlib.chdir(work), control._event_log() as log:
            control._write(log, "start", "claude", IDENTITY, kind)
        window = self.session()
        self.turn(window)
        return work, window

    def test_no_other_start_takes_the_role_between_the_end_and_the_new_start(self):
        for kind in ("worker", "orchestrator"):
            with self.subTest(kind):
                work, window = self.in_role(kind)
                opens, tried = move._go_on, []

                def between(offer, *then, kind=kind, work=work, window=window, opens=opens, tried=tried):
                    self.assertIsNotNone(window.poll())
                    try:
                        with contextlib.chdir(work), role.one_start(kind):
                            tried.append("a second one started")
                    except SourceError as error:
                        tried.append(str(error))
                    return opens(offer, *then)

                with mock.patch.object(move, "_go_on", between):
                    code, _, err = self.run_it("y")
                self.assertEqual((code, err, len(tried)), (0, "", 1))
                self.assertIn("starts now", tried[0])
                self.assertEqual([*state_folder().glob("*-start*.json")], [])
                self.end_all()

    def test_a_session_whose_role_another_start_takes_now_stays(self):
        for kind in ("worker", "orchestrator"):
            with self.subTest(kind):
                work, window = self.in_role(kind)
                role._hold(role._place(work / ".git" if kind == "worker" else None))
                code, _, err = self.run_it("y")
                self.assertEqual(code, 1)
                self.assertIn("another session starts now in its role", err)
                self.assertIsNone(window.poll())
                self.assertEqual(self.calls(), [])
                window.kill()
                window.wait()

    def test_a_change_after_the_offer_ends_nothing(self):
        window = self.session()
        self.turn(window)
        offer = restart.look("plum")
        for change in ({"status": "busy"}, {"cwd": str(self.root)}):
            path = self.root / "listed" / f"{window.pid}.json"
            before = path.read_text()
            path.write_text(json.dumps(json.loads(before) | change))
            with self.subTest(change), self.assertRaisesRegex(SourceError, "since you read this"):
                restart.again(offer, "manual", None, False)
            path.write_text(before)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_only_a_person_the_orchestrator_or_the_overseer_restarts_a_session(self):
        window = self.session()
        self.turn(window)
        os.environ["CLAUDECODE"] = "1"
        self.assertIn("only a person in a terminal can use --hard", self.run_it(hard=True)[2])
        self.assertIn("only a person in a terminal, the Orchestrator or the Overseer", self.run_it()[2])
        self.in_seat()
        own = [{"sessionId": "own", "name": "Overseer", "pid": os.getpid()}]
        real = restart.claude._entries
        self.in_a_session()
        with mock.patch.object(restart.claude, "_entries", side_effect=lambda *given: [*real(*given), *own]):
            with mock.patch.object(restart.resolver, "workspace", return_value=self.root / "elsewhere"):
                self.assertIn("outside this workspace", self.run_it()[2])
            with mock.patch.object(restart.resolver, "workspace", return_value=self.root), mock.patch.object(restart.ready, "given", return_value=True):
                self.screen.return_value = ("", "")
                self.assertIn("plum did not restart: its input line holds text that was typed and not sent, or STEER-IT cannot read that line. A person", self.run_it()[2])
                self.screen.return_value = ("", "w1:p1")
                for held, words in (({"tasks": 1}, "it would end 1 background task that"), ({"timers": 1, "single": (time.time(),)}, "it would end 1 one-time timer that is due now")):
                    self.turn(window, **held)
                    self.assertIn(words, self.run_it()[2])
                self.assertIsNone(window.poll())
                self.turn(window, timers=2, single=(time.time() + 9000,))
                code, _, err = self.run_it()
        self.assertEqual((code, err, self.asked), (0, "", []))
        self.assertEqual(len(self.calls()), 1)

    def test_the_count_of_an_older_version_is_not_known(self):
        window = self.session()
        self.turn(window)
        place = next(state_folder().rglob(f"{turn_end.FOLDER}/*.json"))
        for held in (0, 2, None, {"tasks": 1}):
            with self.subTest(held):
                seen._replace(place, seen.read(place) | {"background": held})
                offer = restart.look("plum")
                self.assertEqual(offer.ends, ())
                self.assertTrue(any("kept no count" in each for each in offer.unknown))

    def test_the_lost_hooks_of_a_start_without_a_role_name_no_role(self):
        self.turn(self.session())
        for more, words in (({}, "the hooks of its first start"), ({"role": "worker"}, "the hooks of its role")):
            with self.subTest(words), mock.patch.object(start_values, "read", return_value={"hooks": ["Stop"], **more}):
                self.assertEqual(restart.look("plum").ends, (words,))

    def test_the_own_watcher_of_steer_it_is_no_loss_and_goes_on_after_the_restart(self):
        hook = self.watcher()
        (self.root / "hook").write_text(hook)
        window = self.session("--settings", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": hook}]}]}}))
        self.turn(window)
        self.locked(window)
        offer = restart.look("plum", person=False)
        self.assertGreaterEqual(len(offer.below), 2)
        self.assertEqual((offer.commands, offer.ends, offer.unknown), ((), (), ()))
        (self.root / "hook").unlink()
        code, out, _ = self.run_it("y")
        self.assertEqual(code, 0)
        self.assertNotIn("This ends", out)
        self.assertIn(json.dumps(hook), " ".join(self.calls()[0]))

    def test_the_shell_that_waits_for_messages_is_no_loss_beside_the_own_watcher(self):
        self.waits_for_messages(self.session)
        offer = restart.look("plum", person=False)
        self.assertGreaterEqual(len(offer.below), 4)
        self.assertEqual((offer.commands, offer.ends, offer.unknown), ((), (), ()))

    def test_a_command_that_only_looks_like_the_own_watcher_is_named(self):
        hook = self.watcher()
        lock = f"import fcntl, os, time; from pathlib import Path; pid = os.getppid(); up = int(Path(f'/proc/{{pid}}/stat').read_text().rpartition(')')[2].split()[1]); began = Path(f'/proc/{{up}}/stat').read_text().rpartition(')')[2].split()[19]; place = Path({str(state_folder().resolve() / idle.FOLDER)!r}, f'{{up}}-{{began}}.lock'); place.parent.mkdir(parents=True, exist_ok=True); held = open(place, 'w'); fcntl.flock(held, fcntl.LOCK_EX); time.sleep(60)"
        for line, holds in ((f"{sys.executable} -c {shlex.quote(lock)} orchestrator watch --workspace={self.root}; true", True), (hook.replace("orchestrator watch", "orchestrator  watch"), True), (hook, False)):
            with self.subTest(line):
                if not holds:
                    (self.root / "bin" / "steer").write_text("#!/bin/sh\nsleep 60\n")
                (self.root / "hook").write_text(line)
                window = self.session()
                self.turn(window)
                if holds:
                    self.locked(window)
                    self.assertTrue(any(idle._holds(each.pid, idle._place(window.pid, move._began(window.pid))) for each in self.below(window)))
                else:
                    while len(self.below(window)) < 2:
                        time.sleep(0.01)
                self.assertTrue(restart.look("plum").commands)
                self.end_all()

    def test_a_command_beside_the_own_watcher_is_named(self):
        (self.root / "hook").write_text(self.watcher())
        self.touch("busy")
        window = self.session()
        self.turn(window)
        self.locked(window)
        while not any(each.name == "sleep" for each in self.below(window)):
            time.sleep(0.01)
        self.assertEqual(sorted(each.name for each in restart.look("plum").commands), ["sh", "sleep"])

    def test_a_session_does_not_restart_itself(self):
        window = self.session()
        self.turn(window)
        os.environ["CLAUDE_CODE_SESSION_ID"] = IDENTITY
        self.assertIn("a session cannot restart itself", self.run_it()[2])
        self.assertIsNone(window.poll())

    def test_the_mode_of_the_last_turn_comes_along_only_when_a_person_chose_it(self):
        for started, last, default, shown, mode, why in (
            ("auto", "auto", "", FOOT.format("auto mode"), "auto", ""),
            ("", "auto", "auto", FOOT.format("auto mode"), "auto", ""),
            ("auto", "auto", "auto", None, "manual", "cannot read its screen"),
            ("acceptEdits", "acceptEdits", "", None, "manual", "cannot read its screen"),
            ("acceptEdits", "acceptEdits", "", FOOT.format("accept edits"), "acceptEdits", ""),
            ("", "plan", "", None, "plan", ""),
            ("", "auto", "", None, "manual", "not the mode of its start"),
            ("auto", "auto", "", FOOT.format("plan mode"), "manual", "does not show that mode"),
            ("auto", "auto", "", "─────\n ❯ \n─────\n  ? for shortcuts", "manual", "does not show that mode"),
            ("auto", "manual", "auto", None, "manual", ""),
            ("auto", "", "auto", None, "manual", "does not know the mode"),
            ("plan", "", "", None, "plan", ""),
            ("", "plan", "", FOOT.format("plan mode"), "plan", ""),
            ("", "plan", "", "─────\n ❯ \n─────\n  ? for shortcuts", "plan", ""),
            ("", "dontAsk", "", FOOT.format("auto mode"), "dontAsk", ""),
            ("bypassPermissions", "bypassPermissions", "bypassPermissions", None, "manual", "restarts no session in bypassPermissions"),
            ("", "new", "new", None, "manual", "restarts no session in new"),
        ):
            with self.subTest(started=started, last=last, default=default, shown=shown):
                (self.root / "home" / "settings.json").write_text(json.dumps({"permissions": {"defaultMode": default}}))
                found, reason = restart._mode(started, last, restart._on_screen(shown), restart._default())
                self.assertEqual(found, mode)
                self.assertIn(why, reason)
                self.assertEqual(bool(why), bool(reason))

    def test_a_person_can_choose_between_auto_and_manual(self):
        window = self.session("--permission-mode", "auto")
        self.turn(window, "auto")
        self.screen.return_value = (FOOT.format("auto mode"), "w1:p1")
        code, out, _ = self.run_it("m")
        self.assertEqual(code, 0)
        self.assertIn("[y] yes, in auto mode  [m] yes, in manual mode  [n] no", self.asked[0])
        self.assertIn("--permission-mode=manual", self.calls()[0])
        self.assertIn("goes on with the same conversation in manual mode", out)

    def test_a_person_can_take_the_mode_that_the_screen_could_not_prove(self):
        window = self.session("--permission-mode", "acceptEdits")
        self.turn(window, "acceptEdits")
        self.screen.side_effect = delivery.Refused("no pane")
        code, out, _ = self.run_it("a")
        self.assertEqual(code, 0)
        self.assertIn("It goes on in manual mode, because its last turn ran in acceptEdits mode, but STEER-IT cannot read its screen", out)
        self.assertIn("[y] yes, in manual mode  [a] yes, in acceptEdits mode  [n] no", self.asked[0])
        self.assertIn("--permission-mode=acceptEdits", self.calls()[0])

    def test_the_end_of_a_turn_keeps_the_mode_and_the_count_of_background_tasks(self):
        window = self.session()
        self.turn(window)
        began = int(move._began(window.pid))
        event = {"hook_event_name": "Stop", "session_id": IDENTITY, "permission_mode": "plan", "background_tasks": [{}], "session_crons": [{"recurring": True}, {"recurring": False, "next_fire_at": 5000}, {}]}
        for more, count in ((event, {"tasks": 1, "timers": 3, "single": [5, 0]}), *(({key: value for key, value in event.items() if key != gone}, None) for gone in ("background_tasks", "session_crons"))):
            with mock.patch.object(seen, "vendor_process", return_value=(window.pid, began, "claude")):
                turn_end.at_event(more)
            kept = turn_end.read("claude", IDENTITY)
            self.assertEqual((kept["mode"], kept["background"]), ("plan", count))

    def test_the_command_line_takes_the_name_the_size_and_hard(self):
        with mock.patch.object(restart, "run", return_value=0) as run:
            with mock.patch("sys.argv", ["steer", "restart", "plum", "--autocompact", "200k", "--hard"]), contextlib.suppress(SystemExit):
                cli.main()
        self.assertEqual((run.call_args.args, run.call_args.kwargs), ((), {"name": "plum", "autocompact": "200k", "hard": True}))


class ByAgents(Restarting):
    def setUp(self):
        super().setUp()
        self.by_agent()
        self.told = self.patched(herdr, "notify")
        self.patched(herdr, "find", return_value=None)
        self.patched(herdr, "inside", return_value=True)
        self.in_an_empty_herdr_tab()

    def background(self, mode="default", *flags, cwd=None, **held):
        window = self.session(f"--permission-mode={mode}", *flags, kind="background", id=ATTACH, **({"cwd": str(cwd)} if cwd else {}))
        self.job(ATTACH, f"--permission-mode={mode}", "--name=plum", *flags)
        self.status(window.pid, move._began(window.pid), jobId=ATTACH)
        self.turn(window, mode, **held)
        return window

    def stop(self, tool="claude", reason="its task is delivered"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = control.stop("plum", tool, reason)
        return code, err.getvalue()

    def stops(self):
        place = state_folder() / control.role.EVENTS
        return [one for one in map(json.loads, place.read_text().splitlines()) if one["event"] == "stop"] if place.exists() else []

    def git(self, *words, folder=None):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *words], cwd=folder or self.root, check=True, capture_output=True, env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")})

    def in_a_worktree(self):
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "first")
        self.git("worktree", "add", "-q", str(self.root / "lane"))
        return self.root / "lane"

    def test_the_log_and_the_list_name_who_closed_a_session_and_why(self):
        self.background()
        self.assertEqual(self.stop(reason="  delivered\x1b[31m\n"), (0, ""))
        (kept,) = self.stops()
        self.assertEqual((kept["name"], kept["by"], kept["by_session"]), ("plum", "Overseer", "own"))
        self.assertTrue(kept["reason"].startswith("delivered"))
        self.assertNotIn("\x1b", kept["reason"])
        with mock.patch.object(status.facts, "_codex_or_copilot", return_value=False):
            text = "".join(status._closed(time.time() + 60))
            self.assertIn("Closed by an agent in the last 24 hours:\nclaude plum: 1m ago by Overseer, because: delivered", text)
            self.assertEqual(status._closed(time.time() + status.CLOSED_FOR + 1), [])
        with mock.patch.object(status.facts, "_codex_or_copilot", return_value=True):
            self.assertEqual(status._closed(time.time()), [])

    def test_an_agent_that_gives_no_reason_stops_nothing(self):
        window = self.background()
        for reason in (None, "", " \n"):
            self.assertEqual(self.stop(reason=reason), (1, "steer: plum did not stop: an agent says why it closes a session. Run: steer stop plum --reason TEXT\n"))
        self.assertIsNone(window.poll())
        self.as_a_person()
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=True)):
            self.assertEqual(self.stop(reason=None), (0, ""))
        self.assertEqual([(one["by"], "by_session" in one, "reason" in one) for one in self.stops()], [("a person", False, False)])
        self.assertEqual(status._closed(time.time()), [])

    def test_changes_without_a_commit_in_a_worktree_stop_an_agent_and_not_a_person(self):
        lane = self.in_a_worktree()
        window = self.background(cwd=lane)
        (lane / "new.txt").write_text("work")
        code, err = self.stop()
        self.assertEqual(code, 1)
        self.assertIn(f"plum did not stop: its worktree {lane} holds 1 changed file that no commit has. Let the session save them first. A person can decide it in a terminal: steer stop plum", err)
        self.assertIsNone(window.poll())
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=True)):
            self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_the_changes_of_a_folder_are_judged_only_where_they_belong_to_the_session(self):
        lane = self.in_a_worktree()
        self.assertEqual(restart._unsaved(lane), "")
        self.assertEqual(restart._unsaved(self.root / "gone"), "")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(restart._unsaved(self.root), "")
        self.assertIn("is a main checkout with", err.getvalue())
        (lane / "new.txt").write_text("work")
        with mock.patch.object(restart.readers, "git", return_value=None):
            self.assertIn("does not tell if", restart._unsaved(lane))

    def test_a_refusal_names_the_one_step_that_gives_the_role(self):
        self.background()
        (state_folder() / role_holder.OVERSEERS).unlink()
        for own, step in (
            ("plum-2", "A person makes this session the Orchestrator once, in a terminal, and it goes on: steer move plum-2 --role orchestrator"),
            ("red plum", "in a terminal, after a new name for it with /rename in its window, because no command of STEER-IT takes the name red plum, and it goes on: steer move NAME --role orchestrator"),
        ):
            self.own[0]["name"] = own
            for refused in (self.run_it()[2], self.stop()[1]):
                self.assertIn(step, refused)

    def test_an_agent_names_a_size_only_from_150k_to_500k(self):
        window = self.session()
        self.turn(window)
        for size in ("149k", "501k", "100k", "10M"):
            code, _, err = self.run_it(autocompact=size)
            self.assertEqual(code, 1)
            self.assertIn(f"only a person in a terminal can use --autocompact {size}", err)
            self.assertIn("from 150k to 500k", err)
        self.assertIsNone(window.poll())
        self.assertEqual(self.run_it(autocompact="500k")[0], 0)
        self.assertIn("--autocompact=500k", self.calls()[0])

    def test_a_second_restart_by_an_agent_waits_30_minutes_but_not_for_a_person(self):
        self.turn(self.session())
        self.assertEqual(self.run_it()[0], 0)
        self.end_all()
        window = self.session()
        self.turn(window)
        code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("an agent restarted it less than 30 minutes ago", err)
        self.assertIsNone(window.poll())
        later = time.time() + restart.AGAIN_AFTER + 1
        with mock.patch.object(restart.time, "time", return_value=later):
            self.assertEqual(self.run_it()[0], 0)
        self.end_all()
        self.turn(self.session())
        self.as_a_person()
        self.assertEqual(self.run_it("y")[0], 0)

    def test_an_agent_ends_a_session_outside_the_list_only_after_its_answer(self):
        self.ready.side_effect = GIVEN
        window = self.session()
        self.turn(window)
        for _ in range(2):
            code, _, err = self.run_it()
            self.assertEqual((code, window.poll(), self.calls()), (1, None, []))
            self.assertIn("nothing ended yet. plum has to say first that it is ready", err)
        process = (window.pid, int(move._began(window.pid)))
        with mock.patch.object(restart.ready.caller, "find", return_value=restart.ready.caller.Caller(process=process)):
            self.assertEqual(restart.ready.answer(err.partition("steer ready ")[2][:8]), 0)
        self.assertEqual(self.run_it()[0], 0)
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_the_asked_session_and_the_asker_read_that_background_tasks_are_not_counted(self):
        self.ready.side_effect = GIVEN
        window = self.session()
        lost = "STEER-IT cannot count your background tasks, subagents and timers. Each one that still runs ends with the restart and is lost"
        self.turn(window)
        self.assertNotIn(lost, self.run_it()[2])
        place = next(state_folder().rglob(f"{turn_end.FOLDER}/*.json"))
        seen._replace(place, seen.read(place) | {"background": None})
        code, _, err = self.run_it()
        self.assertEqual((code, window.poll()), (1, None))
        self.assertIn(lost, err.partition("Send it this text: ")[2])
        self.assertIn("STEER-IT does not know how many background tasks, subagents and timers plum has", err)
        process = (window.pid, int(move._began(window.pid)))
        with mock.patch.object(restart.ready.caller, "find", return_value=restart.ready.caller.Caller(process=process)):
            self.assertEqual(restart.ready.answer(err.partition("steer ready ")[2][:8]), 0)
        code, out, _ = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("This can get lost, because STEER-IT cannot see it: background tasks, subagents and timers", out)

    def test_a_failed_start_does_not_count_as_a_restart(self):
        self.turn(self.session())
        with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
            self.assertEqual(self.run_it()[0], 1)
        self.assertEqual(restart._by_agents(), {})
        self.end_all()
        self.turn(self.session())
        self.assertEqual(self.run_it()[0], 0)

    def test_an_agent_restarts_nothing_into_a_mode_with_fewer_rights(self):
        window = self.session()
        self.turn(window, "acceptEdits")
        code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("its last turn ran in acceptEdits mode, and it would come back in manual mode, so it could stand still at its first question", err)
        self.assertIsNone(window.poll())
        window.kill()
        window.wait()
        self.end_all()
        window = self.session("--permission-mode=plan")
        self.turn(window, None)
        code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("STEER-IT does not know the mode of its last turn", err)
        self.assertIsNone(window.poll())

    def half_way_once(self):
        window = self.session()
        self.turn(window)
        with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
            self.assertEqual(self.run_it()[0], 1)
        window.wait(5)
        return window

    def seen_by_the_person(self):
        return [session for session in needs.collect((claude,), every=True)[0] if session.name == "plum"]

    def test_a_restart_that_stops_half_way_tells_the_person(self):
        window = self.half_way_once()
        ((title, text), _), = self.told.call_args_list
        self.assertEqual(title, "Session plum needs you")
        self.assertIn("steer restart plum in a terminal shows how to go on: a restart stopped half way, and the conversation is saved", text)
        self.assertEqual(self.seen_by_the_person(), [])
        (place,) = self.notes()
        note = seen.read(place)
        self.assertEqual(note["by"][0], os.getpid())
        seen._replace(place, note | {"by": [window.pid, 1]})
        (entry,) = self.seen_by_the_person()
        self.assertEqual((entry.group, entry.pid, entry.id, entry.text), (Group.WAITING, None, IDENTITY, text))
        row = needs._fields(entry, needs.Context({}, {}, None, []))
        self.assertEqual((row["state"], row["resume"], row["resume_with"]), ("waiting", "needs resume", "steer restart plum"))
        self.assertIn("steer restart plum", needs.report([entry], time.time(), 200).partition("ASKS YOU")[2])
        seen._replace(place, note | {"by": [window.pid, 1], "tab": True})
        self.assertIn("look at its tab first", self.seen_by_the_person()[0].text)
        self.assertEqual(len(self.notes()), 1)
        self.session()
        self.assertEqual([entry.group for entry in self.seen_by_the_person()], [Group.IDLE])
        self.assertEqual(self.notes(), [])

    def test_a_session_that_still_runs_or_a_person_who_reads_the_error_gets_no_notice(self):
        self.refuses_to_end()
        window = self.session()
        self.turn(window)
        self.assertEqual(self.run_it()[0], 1)
        self.assertIsNone(window.poll())
        (place,) = self.notes()
        seen._replace(place, seen.read(place) | {"by": [window.pid, 1]})
        self.assertEqual([entry.pid for entry in self.seen_by_the_person()], [window.pid])
        self.assertEqual(self.notes(), [place])
        self.as_a_person()
        window.kill()
        window.wait()
        (self.root / "deaf").unlink()
        self.end_all()
        place.unlink()
        self.turn(self.session())
        with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
            self.assertEqual(self.run_it("y")[0], 1)
        self.told.assert_not_called()

    def test_an_entry_goes_when_the_session_lived_on_and_a_damaged_note_harms_nothing(self):
        window = self.half_way_once()
        (place,) = self.notes()
        note = seen.read(place) | {"by": [window.pid, 1]}
        seen._replace(place, note)
        seen._replace(place.with_name("claude-damaged.json"), note | {"id": ["x"]})
        self.status(os.getpid(), "1")
        self.assertEqual(len(self.seen_by_the_person()), 1)
        window = self.session()
        with mock.patch.object(time, "time", return_value=note["at"] + 30):
            self.turn(window)
        window.kill()
        window.wait()
        (self.root / "home" / "sessions" / f"{window.pid}.json").unlink(missing_ok=True)
        self.end_all()
        self.assertEqual(len(self.seen_by_the_person()), 1)
        (turn,) = (state_folder() / turn_end.FOLDER).glob("*.json")
        seen._replace(turn, seen.read(turn) | {"at": note["at"] + 90})
        self.assertEqual(self.seen_by_the_person(), [])
        self.assertFalse(place.exists())

    def test_a_stop_on_purpose_ends_the_entry(self):
        window = self.half_way_once()
        (place,) = self.notes()
        seen._replace(place, seen.read(place) | {"by": [window.pid, 1]})
        self.assertEqual(len(self.seen_by_the_person()), 1)
        with mock.patch.dict(os.environ), mock.patch.dict(control.DRIVERS, {"claude": mock.Mock(stop=lambda name: IDENTITY)}), mock.patch.object(control.herdr, "find", return_value=None), mock.patch("sys.stdin.isatty", return_value=True):
            self.as_a_person()
            control._stop("plum", "claude")
        self.assertEqual((self.seen_by_the_person(), self.notes()), ([], []))

    def test_the_cockpit_shows_the_entry(self):
        window = self.half_way_once()
        (place,) = self.notes()
        seen._replace(place, seen.read(place) | {"by": [window.pid, 1]})
        sessions = watch.ClaudeSessions()
        self.assertEqual([(entry.group, entry.resume_with) for entry in sessions.read()[0] if entry.name == "plum"], [(Group.WAITING, "steer restart plum")])

    def test_a_notice_that_herdr_refuses_changes_no_error(self):
        self.told.side_effect = SourceError("herdr is not on PATH")
        self.turn(self.session())
        with mock.patch.object(move, "_go_on", side_effect=SourceError("it did not open")):
            code, _, err = self.run_it()
        self.assertEqual((code, err), (1, "steer: it did not open\n"))

    def test_the_orchestrator_and_the_overseer_stop_a_session_that_loses_nothing(self):
        window = self.background()
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_a_background_session_that_shows_up_late_after_a_restart_by_an_agent_names_the_look_at_its_mode(self):
        self.background("default", "--settings", '{"env": {"BASICLY_TRACKER_SESSION": "plum"}}')
        self.in_an_empty_herdr_tab()
        with mock.patch.object(move, "OPENS_WITHIN", 0), mock.patch.object(move, "run_tool", side_effect=SourceError("no answer")):
            code, _, err = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("does not see it run again. When it shows up later, look at its mode before you go on, because it can be another one than before. The conversation is saved. A person can go on with it in a terminal: steer restart plum", err)

    def test_a_name_gives_no_right_to_restart_or_stop(self):
        window = self.background()
        real = restart.claude._entries.side_effect
        for held in ({"session": "the-overseer", "parent_session": "the-orchestrator"}, {"lease_until": ""}, {"lease_until": seat._now().isoformat()}, {"host": "another"}, {"pid": os.getpid(), "pid_start": 1}):
            self.in_seat(**held)
            for name in ("Orchestrator", "orchestrator", " ORCHESTRATOR ", "Overseer", "overseer", " OVERSEER "):
                listed = [{"sessionId": "own", "name": name, "pid": os.getpid()}]
                with self.subTest(name=name, held=held), mock.patch.object(restart.claude, "_entries", side_effect=lambda *given, listed=listed, **more: [*(each for each in real(*given, **more) if each["sessionId"] != "own"), *listed]):
                    for refused, verb in ((self.run_it()[2], "restart"), (self.stop()[1], "stop")):
                        self.assertIn(f"only a person in a terminal, the Orchestrator or the Overseer can {verb} a session, and STEER-IT does not know this session as one of them", refused)
                        self.assertIn(f"Run it in a terminal yourself: steer {verb} plum", refused)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_only_the_session_that_steer_it_started_as_orchestrator_has_the_right(self):
        own, second = (os.getpid(), seat.started(os.getpid())), (os.getppid(), seat.started(os.getppid()))
        entries = [{"sessionId": "own", "pid": own[0]}, {"sessionId": "second", "pid": second[0]}]
        (state_folder() / role_holder.OVERSEERS).unlink()
        self.in_seat("its-overseer", parent_session="own")
        self.assertFalse(role_holder.holds(own, entries))
        role_holder.begins("orchestrator", "second", second[0])
        role_holder.begins("worker", "own", own[0])
        role_holder.begins(None, "own", own[0])
        self.assertTrue(role_holder.holds(second, entries))
        self.assertFalse(role_holder.holds(own, entries))
        self.assertFalse(role_holder.holds(second, entries[:1]))
        self.assertFalse(role_holder.holds(second, [{"sessionId": "second"}]))
        self.assertFalse(role_holder.holds(second, [*entries, {"sessionId": "third", "pid": second[0]}]))
        self.assertFalse(role_holder.holds(own, [{"sessionId": "second", "pid": own[0]}]))
        (state_folder() / seat.FILE).unlink()
        self.assertTrue(role_holder.holds(second, entries))
        self.assertFalse(role_holder.holds(own, entries))

    def test_an_overseer_needs_its_start_and_the_seat(self):
        own, second = (os.getpid(), seat.started(os.getpid())), (os.getppid(), seat.started(os.getppid()))
        entries = [{"sessionId": "own", "pid": own[0]}, {"sessionId": "second", "pid": second[0]}]
        self.assertTrue(role_holder.holds(own, entries))
        self.assertFalse(role_holder.holds(second, entries))
        role_holder.begins("Overseer", "second", second[0])
        self.assertTrue(role_holder.holds(own, entries))
        self.assertFalse(role_holder.holds(second, entries))
        self.in_seat("second", pid=second[0], pid_start=second[1])
        self.assertFalse(role_holder.holds(own, entries))
        self.assertTrue(role_holder.holds(second, entries))
        for ended in ({"lease_until": ""}, {"lease_until": seat._now().isoformat()}, {"host": "another"}, {"pid": second[0], "pid_start": 1}):
            with self.subTest(ended=ended):
                self.in_seat("second", **ended)
                self.assertFalse(role_holder.holds(second, entries))

    def test_the_start_of_another_overseer_takes_no_right_from_the_first(self):
        own = (os.getpid(), seat.started(os.getpid()))
        with mock.patch.object(claude, "_entries", return_value=[]):
            role_holder.begins("overseer", "first")
        role_holder.begins("overseer", "second", os.getppid())
        self.in_seat("first")
        self.assertTrue(role_holder.holds(own, [{"sessionId": "first", "pid": own[0]}]))
        ended = subprocess.Popen(["sleep", "63"])
        for session in ("first", "ended"):
            role_holder.begins("overseer", session, ended.pid)
        ended.kill()
        ended.wait()
        role_holder.begins("overseer", "third", os.getppid())
        for pid in (os.getpid(), os.getppid()):
            role_holder.begins("overseer", pid=pid)
        self.assertTrue(role_holder.holds(own, [{"sessionId": "first", "pid": own[0]}]))
        self.assertEqual(set(seen.read(state_folder() / role_holder.OVERSEERS)), {"own", "first", "second", "third", f"process {os.getpid()}", f"process {os.getppid()}"})

    def test_an_event_takes_no_role_from_a_session_that_starts_meanwhile(self):
        ended = subprocess.Popen(["sleep", "63"])
        for role_name in ("orchestrator", "overseer"):
            role_holder.begins(role_name, "first", ended.pid)
        ended.kill()
        ended.wait()

        def list_slowly(*_):
            for role_name in ("orchestrator", "overseer"):
                role_holder.begins(role_name, "second", os.getppid())
            return [{"sessionId": "first", "pid": os.getpid()}]

        with mock.patch.object(claude, "_entries", side_effect=list_slowly), mock.patch.object(seen, "vendor_process", return_value=(os.getpid(), seat.started(os.getpid()), "claude")):
            role_holder.at_event({"hook_event_name": "SessionStart", "session_id": "first"})
        self.assertEqual(role_holder.known(), "second")
        self.assertIn("second", seen.read(state_folder() / role_holder.OVERSEERS))

    def test_both_roles_keep_the_right_after_a_clear_and_a_restart(self):
        started, gone, own = seat.started, seat.gone, os.getpid()
        made_up = lambda pid: pid in (5, 6, 7, 8) and pid != own
        for now in (None, 1):
            with self.subTest(now=now), mock.patch.object(seat, "started", lambda pid, now=now: now if made_up(pid) else started(pid)), mock.patch.object(seat, "gone", lambda pid: made_up(pid) or gone(pid)):
                self.both_roles_keep_the_right()

    def unknown(self, hidden):
        started, gone = seat.started, seat.gone
        return mock.patch.multiple(seat, started=lambda pid: None if pid == hidden else started(pid), gone=lambda pid: pid != hidden and gone(pid))

    def both_roles_keep_the_right(self):
        own = (os.getpid(), seat.started(os.getpid()))

        def event(session, process, name="SessionStart", tool="claude", listed_as=None):
            listed = [{"sessionId": listed_as or session, "pid": process[0]}]
            with mock.patch.object(claude, "_entries", return_value=listed), mock.patch.object(seen, "vendor_process", return_value=(*process, tool)), mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(json.dumps({"hook_event_name": name, "session_id": session}).encode()))), mock.patch.object(signal, "signal"):
                self.assertEqual(hook.run(state=True), 0)
            if tool == "claude":
                self.in_seat(listed[0]["sessionId"])
                self.assertEqual(role_holder.holds(process, listed), kept() == record(session, process))
            return kept()

        for role_name, kept in (("Orchestrator", lambda: seen.read(state_folder() / role_holder.FILE)), ("Overseer", lambda: seen.read(state_folder() / role_holder.OVERSEERS))):
            record = lambda session, process, role_name=role_name: {"id": session, "process": [*process]} if role_name == "Orchestrator" else {session: [*process]}
            with self.subTest(role_name):
                for left in (role_holder.FILE, role_holder.OVERSEERS):
                    (state_folder() / left).unlink(missing_ok=True)
                self.assertEqual(event("other", (7, 70)), {})
                role_holder.begins(role_name, "first")
                self.assertEqual(event("other", (7, 70)), record("first", ()))
                self.assertEqual(event("first", (5, 50)), record("first", (5, 50)))
                self.assertEqual(event("other", (5, 50), tool="codex"), record("first", (5, 50)))
                self.assertEqual(event("other", (5, 51)), record("first", (5, 50)))
                self.assertEqual(event("second", (5, 50)), record("second", (5, 50)))
                with self.unknown(5):
                    self.assertEqual(event("second", (6, 60), "UserPromptSubmit"), record("second", (5, 50)))
                self.assertEqual(event("second", (6, 60), "UserPromptSubmit"), record("second", (6, 60)))
                self.assertEqual(event("other", (5, 50)), record("second", (6, 60)))
                self.assertEqual(event("second", (8, 80), listed_as="other"), record("second", (6, 60)))
                self.assertEqual(event("third", (6, 60)), record("third", (6, 60)))
                (state_folder() / role_holder.OVERSEERS).unlink(missing_ok=True)
                with mock.patch.object(claude, "_entries", return_value=[{"sessionId": "other", "pid": 1}, {"sessionId": "first", "pid": own[0]}]):
                    role_holder.begins(role_name, "first")
                self.assertEqual(event("second", own), record("second", own))
                self.assertEqual(event("second", (6, 60)), record("second", own))
                role_holder.begins(role_name, "", os.getpid())
                self.assertEqual(event("first", own), record("first", own))
                self.in_seat("first")
                self.assertTrue(role_holder.holds(own, [{"sessionId": "first", "pid": own[0]}]))
                self.assertFalse(role_holder.holds((6, 60), [{"sessionId": "first", "pid": 6}]))

    def test_the_orchestrator_stops_an_idle_session(self):
        self.background()
        self.in_seat("its-overseer", parent_session="own")
        (state_folder() / role_holder.OVERSEERS).unlink()
        self.assertEqual(self.stop()[0], 1)
        self.in_a_session("orchestrator")
        self.assertEqual(self.stop()[0], 0)

    def test_an_agent_stops_a_session_whose_own_programs_wait_for_messages(self):
        window = self.waits_for_messages(self.background)
        self.assertGreaterEqual(len(self.below(window)), 4)
        with mock.patch.object(restart.role, "programs", return_value=[str(self.root / "bin" / "steer")]):
            code, err = self.stop()
        self.assertEqual(code, 1)
        self.assertIn("it would end", err)
        self.assertIsNone(window.poll())
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_an_agent_stops_no_session_that_would_lose_work_or_that_it_cannot_see(self):
        window = self.background()
        for held, words in (({"tasks": 1}, "it would end 1 background task"), ({"timers": 1}, "it would end 1 timer"), ({"timers": 2}, "it would end 2 timers")):
            self.turn(window, **held)
            code, err = self.stop()
            self.assertEqual(code, 1)
            self.assertIn(words, err)
            self.assertIn("A person can decide it in a terminal: steer stop plum", err)
        self.turn(window)
        self.screen.return_value = (None, "")
        self.assertIn("plum did not stop: STEER-IT cannot see if there is unsent text: no tab shows its input line. Open one and run this command again: steer cockpit open; steer cockpit open plum. A person", self.stop()[1])
        self.screen.return_value = ("", "w1:p1")
        with mock.patch.object(restart.resolver, "workspace", return_value=self.root / "elsewhere"):
            self.assertIn("outside this workspace. Only a person in a terminal can stop it", self.stop()[1])
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": IDENTITY}), mock.patch.object(restart, "_caller"):
            self.assertIn("a session cannot stop itself", self.stop()[1])
        with mock.patch.dict(self.own[0], {"sessionId": "a worker"}):
            self.assertIn("only a person in a terminal, the Orchestrator or the Overseer can stop a session", self.stop()[1])
        for tool in ("codex", "copilot"):
            self.assertIn(f"cannot see what a session of this tool would lose. A person can decide it in a terminal: steer stop plum --tool {tool}", self.stop(tool)[1])
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.assertIn("steer stop does not run in a Codex or Copilot session", self.stop()[1])
        self.assertIsNone(window.poll())

    def counted(self, window, *kinds, began=None, session=None, job=None, **held):
        since = time.time()
        self.status(window.pid, began or move._began(window.pid), **{"jobId": ATTACH, "status": "idle", "statusUpdatedAt": since * 1000} | (session or {}))
        written = datetime.fromtimestamp(since - 0.1, UTC).isoformat().replace("+00:00", "Z")
        count = {"tasks": len(kinds), "queued": 0, "kinds": list(kinds)} | held
        self.job(ATTACH, "--permission-mode=default", "--name=plum", **{"tempo": "idle", "updatedAt": written, "inFlight": count} | (job or {}))

    def without_the_hook(self):
        window = self.background()
        for kept in state_folder().rglob(f"{turn_end.FOLDER}/*.json"):
            kept.unlink()
        return window

    def test_the_count_of_claude_code_lets_an_agent_stop_a_session_without_the_hook(self):
        window = self.without_the_hook()
        self.assertIn("steer hook --state kept no count", self.stop()[1])
        self.assertIsNone(window.poll())
        self.counted(window)
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_each_open_task_that_claude_code_counts_stops_an_agent_and_is_named(self):
        window = self.without_the_hook()
        for kinds, more, words in (
            (["local_bash"], {}, "it would end 1 open task (a command in the background)"),
            (["local_agent"], {}, "it would end 1 open task (a subagent)"),
            (["monitor", "session_cron"], {}, "it would end 2 open tasks (a monitor, a timer)"),
            (["new\x1b[31m_kind"], {}, "it would end 1 open task (new [31m_kind)"),
            ([], {"drainableMonitors": 1}, "it would end a monitor"),
            ([], {"job": {"selfWake": True}}, "it would end a timer"),
            ([], {"queued": 1}, "it would end 1 message that it has not read"),
            ([], {"wake": {"at": 1}}, "it would end a timer"),
        ):
            with self.subTest(kinds=kinds, more=more):
                self.counted(window, *kinds, **more)
                code, err = self.stop()
                self.assertEqual(code, 1)
                self.assertIn(words, err)
                self.assertNotIn("\x1b", err)
        self.turn(window)
        self.counted(window, "local_agent")
        self.assertIn("it would end 1 open task (a subagent)", self.stop()[1])
        self.turn(window, tasks=1)
        self.counted(window)
        self.assertIn("it would end 1 background task that it had when its last turn ended", self.stop()[1])
        self.assertIsNone(window.poll())

    def test_a_count_that_is_not_proven_stays_unknown(self):
        window = self.without_the_hook()
        old = datetime.fromtimestamp(time.time() - 60, UTC).isoformat()
        for case in (
            {"job": {"updatedAt": old}},
            {"job": {"updatedAt": None}},
            {"job": {"updatedAt": "yesterday"}},
            {"job": {"updatedAt": "2999-01-01T00:00:00"}},
            {"job": {"sessionId": "another"}},
            {"job": {"tempo": "active"}},
            {"job": {"inFlight": None}},
            {"session": {"jobId": "another"}},
            {"session": {"status": "busy"}},
            {"session": {"statusUpdatedAt": None}},
            {"session": {"statusUpdatedAt": 10**400}},
            {"drainableMonitors": "0"},
            {"drainableMonitors": -1},
            {"began": "1"},
            {"tasks": None},
            {"tasks": False},
            {"tasks": -1},
            {"tasks": 1},
            {"queued": "0"},
            {"kinds": None},
            {"kinds": [1], "tasks": 1},
            {"kinds": ["monitor"]},
        ):
            with self.subTest(case=case):
                self.counted(window, **case)
                code, err = self.stop()
                self.assertEqual(code, 1)
                self.assertIn("STEER-IT cannot see background tasks, subagents and timers" if "began" not in case else "did not stop", err)
        self.assertIsNone(window.poll())

    def test_an_input_line_that_a_tab_of_steer_it_shows_decides_the_stop(self):
        window = self.background()
        self.screen.return_value = (None, "")
        tab = replace(host_tab.IN_HERDR, pane="%7", in_shell=True)
        for shown, tab_of, words in (
            (host_tab.Screen("x", typed="it holds unsent text"), tab, "plum did not stop: it holds unsent text. A person"),
            (host_tab.Screen(None, doubt="a menu is open"), tab, "STEER-IT cannot see if there is unsent text: a menu is open. A person"),
            (host_tab.Screen("x"), replace(tab, unclear="another view"), "STEER-IT cannot see if there is unsent text: another view"),
        ):
            with self.subTest(words=words), mock.patch.object(host_tab, "of", return_value=tab_of), mock.patch.object(host_tab, "read", return_value=shown):
                code, err = self.stop()
                self.assertEqual(code, 1)
                self.assertIn(words, err)
        with mock.patch.object(host_tab, "of", return_value=tab), mock.patch.object(host_tab, "read", return_value=host_tab.Screen("x")):
            for place in ("unsent", "unsent_in_herdr"):
                with self.subTest(place=place), mock.patch.object(host_tab, place, return_value="another tab holds text" if place == "unsent" else ("another tab holds text", False)):
                    self.assertIn("plum did not stop: another tab holds text. A person", self.stop()[1])
            with mock.patch.object(host_tab, "unsent", side_effect=SourceError("the tabs do not answer")):
                self.assertIn("STEER-IT cannot see if there is unsent text: the tabs do not answer", self.stop()[1])
            self.assertIsNone(window.poll())
            self.assertEqual(self.stop(), (0, ""))

    def panes(self, **shown):
        words = {pid: runs for pid, (_, _, runs) in enumerate(shown.values(), 4_000_000)}
        self.patched(herdr, "agents", return_value=[{"agent": "claude", "pane_id": pane, "agent_session": {"value": session}} for pane, (session, _, _) in shown.items()])
        self.patched(herdr, "screen", side_effect=lambda pane, *_: shown[pane][1])
        self.patched(herdr, "processes", side_effect=lambda pane: {"shell_pid": 1, "foreground_processes": [{"pid": 4_000_000 + [*shown].index(pane)}]})
        read = host_tab._words
        self.patched(host_tab, "_words", side_effect=lambda pid: words.get(pid) or read(pid))

    def test_an_empty_line_in_herdr_hides_no_draft_and_no_text_in_another_view(self):
        window = self.background()
        real = lambda name: (Path(__file__).parent / "fixtures" / "herdr" / f"{name}.ansi").read_bytes().decode()
        empty, attached, list_of_all = real("claude-empty-named").replace(" pear ", " plum "), ["claude", "attach", ATTACH], ["claude", "agents"]
        self.screen.return_value = ("", "one")
        draft, text = "plum did not stop: its Herdr tab shows a stashed draft", "plum did not stop: its input line in its Herdr tab holds text"
        for panes, words in (
            ({"one": (IDENTITY, real("claude-stashed-named"), attached)}, draft),
            ({"one": (IDENTITY, real("claude-stashed"), attached)}, draft),
            ({"one": ("", empty, list_of_all), "two": (IDENTITY, real("claude-half-typed"), attached)}, text),
            ({"one": ("", empty, attached), "two": ("", real("claude-stashed-named"), list_of_all)}, draft),
            ({"one": ("", real("claude-empty"), list_of_all)}, "STEER-IT cannot see if there is unsent text: no tab shows its input line"),
        ):
            with self.subTest(words=words, panes=[*panes]):
                self.panes(**panes)
                code, err = self.stop()
                self.assertEqual(code, 1)
                self.assertIn(words, err)
        self.panes(one=("", empty, attached))
        tab = replace(host_tab.IN_HERDR, pane="%7", in_shell=True)
        with mock.patch.object(host_tab, "of", return_value=tab):
            for shown, words in ((host_tab.Screen("x", typed="its tab holds text"), "plum did not stop: its tab holds text"), (host_tab.Screen(None, doubt="a menu is open"), "unsent text: a menu is open")):
                with self.subTest(words=words), mock.patch.object(host_tab, "read", return_value=shown):
                    self.assertIn(words, self.stop()[1])
        self.assertIsNone(window.poll())
        self.assertEqual(self.stop(), (0, ""))

    def test_work_that_begins_during_the_check_is_seen(self):
        window, listed = self.background(), restart.claude._entries
        for of_the_check in ("_unsaved", "_line_unseen"):
            for change, words in (({"status": "busy"}, "it would end the step that it works on now"), ({"sessionId": "another"}, "another session has the name now")):
                with self.subTest(of_the_check=of_the_check, change=change):
                    begun, step = [], getattr(restart, of_the_check)
                    changed = lambda *given, begun=begun, change=change, **more: [each | change if begun and each.get("name") == "plum" else each for each in listed(*given, **more)]
                    begins = lambda *given, begun=begun, step=step: (step(*given), begun.append(True))[0]
                    with mock.patch.object(restart.claude, "_entries", side_effect=changed), mock.patch.object(restart, of_the_check, side_effect=begins):
                        code, err = self.stop()
                    self.assertEqual((code, begun), (1, [True]))
                    self.assertIn(words, err)
        self.assertIsNone(window.poll())
        self.assertEqual(self.stop(), (0, ""))

    def test_the_input_line_is_read_after_git(self):
        self.in_a_worktree()
        self.background(cwd=self.root / "lane")
        order = []
        unsaved, line = restart._unsaved, restart._line_unseen
        self.patched(restart, "_unsaved", side_effect=lambda *given: (order.append("git"), unsaved(*given))[1])
        self.patched(restart, "_line_unseen", side_effect=lambda *given: (order.append("line"), line(*given))[1])
        self.assertEqual(self.stop(), (0, ""))
        self.assertEqual(order, ["git", "line"])

    def test_an_agent_stops_no_session_whose_worktree_still_has_a_background_run(self):
        window = self.background()
        worktree, runs = self.root / "lane", state_folder().parent / "terminal" / "runs"
        for place in (worktree, runs):
            place.mkdir(parents=True)
        run = subprocess.Popen(["sleep", "600"], cwd=worktree, start_new_session=True)
        self.addCleanup(run.wait)
        self.addCleanup(run.kill)
        (runs / "plum-run.cmd").write_text(f"folder: {worktree}\npid: {run.pid}\ncommand: sleep 600\n")
        with lifecycle.book() as book:
            book.create("claude-plum")
            book.register("claude-plum", "worktree", str(worktree))
        self.assertIn("it would end the background run plum-run in its worktree", self.stop()[1])
        with lifecycle.book() as book:
            book._save({**book.read("claude-plum"), "session": "claude-pear", "conversation": IDENTITY})
            book.end("claude-plum", {"worktree": lambda target: None})
        self.assertIn("it would end the background run plum-run in its worktree", self.stop()[1])
        (lifecycle.folder() / "claude-pear.json").unlink()
        with lifecycle.book() as book:
            book.create("claude-plum")
            book.register("claude-plum", "worktree", str(worktree))
        place = lifecycle.folder() / "claude-plum.json"
        kept = place.read_text()
        for damaged in (lambda: place.write_text("{"), lambda: (place.unlink(), place.mkdir())):
            damaged()
            self.assertEqual(self.stop()[0], 1)
            self.assertIsNone(window.poll())
        place.rmdir()
        place.write_text(kept)
        self.assertIsNone(window.poll())
        self.assertIsNone(run.poll())

    def test_a_command_below_the_cockpit_needs_a_terminal_of_its_own_to_restart(self):
        window = self.session()
        self.turn(window)
        self.as_a_person()
        with mock.patch.object(caller, "is_cockpit", return_value=True):
            for hard, said in ((True, "only a person in a terminal can use --hard. Run it there yourself: steer restart plum --hard"), (False, "only a person in a terminal, the Orchestrator or the Overseer can restart a session")):
                with self.subTest(hard=hard):
                    code, _, err = self.run_it("y", person=False, hard=hard)
                    self.assertEqual((code, self.asked), (1, []))
                    self.assertIn(said, err)
                    self.assertIsNone(window.poll())
            with mock.patch("sys.stdin", None), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(restart.run("plum"), 1)
            self.assertIn("only a person in a terminal", err.getvalue())

    def test_a_person_and_the_cockpit_stop_a_session_as_before(self):
        self.as_a_person()
        for terminal, cockpit in ((True, False), (False, True)):
            with self.subTest(terminal=terminal, cockpit=cockpit), mock.patch("sys.stdin.isatty", return_value=terminal), mock.patch.object(caller, "is_cockpit", return_value=cockpit):
                window = self.background(tasks=1)
                self.screen.return_value = (None, "")
                self.assertEqual(self.stop(), (0, ""))
                self.assertEqual(window.wait(5), -signal.SIGTERM)
                self.end_all()


class Bystander:
    def __init__(self):
        self.process = subprocess.Popen(["sleep", "63"])

    def lives(self):
        return self.process.poll() is None and Path(f"/proc/{self.process.pid}").exists()

    def close(self):
        self.process.kill()
        self.process.wait()


if __name__ == "__main__":
    unittest.main()
