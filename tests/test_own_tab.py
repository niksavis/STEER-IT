import contextlib
import dataclasses
import fcntl
import io
import json
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import delivery, herdr, move, own_tab, processes, restart
from steer_it.session import SourceError, state_folder
from tests import test_move
from tests.test_move import IDENTITY
from tests.test_restart import Restarting

PANE = "w1:p1"
STEER = """#!%s
import sys
sys.path.insert(0, %r)
from steer_it import cli
sys.exit(cli.main())
"""


EMPTY_LINE = f"Ready.\n{'─' * 40} plum ─\n❯\xa0\n{'─' * 47}\n  manual mode on"


class Terminal:
    def __init__(self, *command, folder, env):
        self.master, side = pty.openpty()

        def own():
            os.setsid()
            fcntl.ioctl(side, termios.TIOCSCTTY, 0)

        self.shell = subprocess.Popen(command, stdin=side, stdout=side, stderr=side, cwd=folder, env=env, preexec_fn=own)
        os.close(side)
        self.text, self.typed, self.over = "", [], False
        self.reader = threading.Thread(target=self.read)
        self.reader.start()

    def read(self):
        while not self.over:
            if select.select([self.master], [], [], 0.05)[0]:
                try:
                    self.text += os.read(self.master, 65536).decode("utf-8", "replace")
                except OSError:
                    return

    def type(self, text):
        os.write(self.master, text.encode())

    def info(self, pane):
        if self.shell.poll() is not None:
            raise SourceError("pane not found")
        front = int(move._stat(self.shell.pid)[5])
        return {"shell_pid": self.shell.pid, "foreground_process_group_id": front, "foreground_processes": [{"pid": each.pid, "name": each.name} for each in processes.every().values() if each.group == front]}

    def interrupt(self, pane):
        self.typed.append("ctrl+c")
        self.type("\x03")

    def run(self, pane, words):
        self.typed.append(words)
        self.type(" ".join(words) + "\r")

    def close(self):
        for each in processes.tree(self.shell.pid, processes.every())[::-1]:
            with contextlib.suppress(OSError):
                os.kill(each.pid, signal.SIGKILL)
        self.shell.wait()
        self.over = True
        self.reader.join()
        os.close(self.master)


class OwnTab(Restarting):
    def setUp(self):
        super().setUp()
        identity = str(uuid.uuid4())
        for owner in {test_move, *(sys.modules[kind.__module__] for kind in type(self).__mro__)}:
            if hasattr(owner, "IDENTITY"):
                self.patched(owner, "IDENTITY", new=identity)
        self.saves(identity)
        self.touch("in tab")
        steer = self.root / "bin" / "steer-it"
        steer.write_text(STEER % (sys.executable, str(Path(steer_it.__file__).parents[1])))
        steer.chmod(0o755)
        self.patched(own_tab.role, "_program", return_value="steer-it")
        self.patched(restart, "SEEN_WITHIN", new=5.0)
        os.environ["HERDR_ENV"] = "1"
        self.tab = None

    def open(self, *command):
        self.tab = Terminal(*(command or ("sh", "-i")), folder=self.root, env={**os.environ, "PS1": "$ "})
        self.addCleanup(self.tab.close)
        self.agent = {"agent": "claude", "agent_session": {"value": IDENTITY}, "pane_id": PANE, "tab_id": "w1:t1"}
        self.patched(herdr, "agents", side_effect=lambda *_: [self.agent])
        self.patched(herdr, "processes", side_effect=self.tab.info)
        self.patched(herdr, "commands", side_effect=lambda pane: [Path(f"/proc/{each['pid']}/cmdline").read_bytes().decode().rstrip("\0").split("\0")[1:] for each in self.tab.info(pane)["foreground_processes"]])
        self.patched(herdr, "interrupt", side_effect=self.tab.interrupt)
        self.patched(herdr, "type_command", side_effect=self.tab.run)
        return self.tab

    def until(self, true, words="it did not come"):
        end = time.monotonic() + 10
        while not (found := true()):
            self.assertLess(time.monotonic(), end, words + (self.tab.text if self.tab else ""))
            time.sleep(0.02)
        return found

    def seen_within(self, seconds, *, after):
        seen_there = restart._seen_there
        return mock.patch.multiple(restart, SEEN_WITHIN=seconds, _seen_there=lambda *asked: self.until(after) and seen_there(*asked))

    def window_in_tab(self, *options, command=(), first="", then=""):
        (self.root / "ready").unlink(missing_ok=True)
        tab = self.open(*command)
        tab.type(f"cd {self.root / 'work'}; {first}claude {' '.join(options)}{then}\r")
        pid = self.until(self.started)
        (self.root / "listed" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": IDENTITY, "name": "plum", "kind": "interactive", "status": "idle", "cwd": str(self.root / "work")}))
        self.status(pid, move._began(pid))
        self.turn(mock.Mock(pid=pid))
        return pid

    def tab_calls(self):
        try:
            return [json.loads(line) for line in (self.root / "tab calls").read_text().splitlines()]
        except FileNotFoundError:
            return []

    def pipes(self):
        return list((state_folder() / restart.FOLDER).glob("*.pipe"))

    def test_a_session_in_a_window_goes_on_in_its_own_tab(self):
        pid = self.window_in_tab("--model", "small", "--append-system-prompt", "'say sesame'")
        code, out, err = self.run_it("y", autocompact="300k")
        self.assertEqual((code, err, self.calls()), (0, "", []))
        self.assertIn("opens the same conversation in its tab", out)
        self.assertIn("goes on with the same conversation in manual mode, in its tab.", out)
        self.assertNotIn("steer attach", out)
        ((folder, *words),) = self.tab_calls()
        self.assertEqual((folder, words[:2]), (str(self.root / "work"), ["--resume", IDENTITY]))
        for part in ("--name=plum", "--permission-mode=manual", "--autocompact=300k", "small", "say sesame"):
            self.assertIn(part, words)
        new = json.loads(next(path for path in (self.root / "listed").glob("*.json") if path.stem != str(pid)).read_text())["pid"]
        self.assertEqual(move._terminal(new), move._terminal(self.tab.shell.pid))
        self.assertNotIn("sesame", self.tab.text.partition("claude --model")[2].partition("\r")[2])
        self.assertEqual((self.pipes(), self.notes()), ([], []))

    def test_text_on_the_line_of_the_shell_does_not_join_the_command(self):
        self.window_in_tab()
        real = own_tab.not_free

        def typed_before(tab, *within):
            why = real(tab, *within)
            if not self.tab.typed:
                self.tab.type(f"touch {self.root / 'wrong'} ; ")
            return why

        with mock.patch.object(own_tab, "not_free", side_effect=typed_before):
            code, _, err = self.run_it("y")
        self.assertEqual((code, err, len(self.tab_calls())), (0, "", 1))
        self.assertFalse((self.root / "wrong").exists())

    def into_the_background(self, words, code, out, err):
        self.assertEqual((code, err, self.tab_calls(), self.tab.typed), (0, "", [], []))
        self.assertEqual(len(self.calls()), 1)
        self.assertIn(f"in the background, because {words}. Open it: steer attach plum", out)

    def test_nothing_is_typed_when_another_program_runs_in_the_tab(self):
        for name, first, then in (("after", "", "; sleep 61"), ("beside", "sleep 63 & ", "")):
            with self.subTest(name), mock.patch.object(own_tab, "FREE_WITHIN", 0.3):
                self.window_in_tab(first=first, then=then)
                self.into_the_background("another program runs in its tab", *self.run_it("y"))
                self.end_all()
                (self.root / "calls").unlink()

    def test_nothing_is_typed_when_the_tab_closed(self):
        self.window_in_tab(then="; exit")
        self.into_the_background("its tab closed", *self.run_it("y"))

    def test_nothing_is_typed_when_herdr_does_not_answer_after_the_end(self):
        pid = self.window_in_tab()
        real = self.tab.info

        def silent(pane):
            if move._began(pid):
                return real(pane)
            raise SourceError("no answer")

        with mock.patch.object(herdr, "processes", side_effect=silent), mock.patch.object(own_tab, "FREE_WITHIN", 0.3):
            self.into_the_background("Herdr did not answer", *self.run_it("y"))

    def test_a_tab_that_does_not_take_the_command_opens_no_second_session(self):
        self.window_in_tab()
        (self.root / "bin" / "steer-it").write_text("#!/bin/sh\necho old >&2\nexit 2\n")
        with mock.patch.object(own_tab, "TAKEN_WITHIN", 0.5):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), len(self.calls())), (0, "", [], 1))
        self.assertIn("in the background, because its tab did not take it. Open it: steer attach plum", out)
        self.assertEqual(self.pipes(), [])

    def test_a_command_that_arrives_after_an_error_of_herdr_opens_no_second_session(self):
        self.window_in_tab()

        def late(pane, words):
            self.tab.run(pane, words)
            raise SourceError("no answer")

        with mock.patch.object(herdr, "type_command", side_effect=late):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, len(self.calls())), (0, "", 1))
        self.assertIn("in the background, because Herdr did not answer. Open it: steer attach plum", out)
        self.until(lambda: "nothing started here" in self.tab.text)
        self.assertEqual((self.tab_calls(), self.pipes()), ([], []))

    def test_a_session_opens_in_the_background_when_no_pipe_can_be_made(self):
        self.window_in_tab()
        with mock.patch.object(os, "mkfifo", side_effect=PermissionError(1, "Operation not permitted")):
            self.into_the_background("STEER-IT cannot make a pipe for it (Operation not permitted)", *self.run_it("y"))
        self.assertEqual(self.notes(), [])

    def test_a_session_opens_in_the_background_when_the_note_cannot_be_written(self):
        self.window_in_tab()
        real = restart.seen._replace

        def full(place, note):
            if note.get("tab"):
                raise OSError(28, "No space left on device")
            real(place, note)

        with mock.patch.object(restart.seen, "_replace", side_effect=full):
            self.into_the_background("STEER-IT cannot write its note", *self.run_it("y"))

    def test_a_tab_that_only_the_second_look_finds_gets_no_text(self):
        pid = self.window_in_tab()
        with mock.patch.object(own_tab, "of", side_effect=[None, own_tab.of(IDENTITY, pid, "")]):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), self.tab.typed, len(self.calls())), (0, "", [], [], 1))
        self.assertIn("opens the same conversation in the background. ", out)
        self.assertIn("in the background. Open it: steer attach plum", out)

    def test_a_tab_that_the_second_look_finds_no_more_or_elsewhere_gets_no_text(self):
        for name in ("gone", "moved"):
            with self.subTest(name):
                pid = self.window_in_tab()
                tab = own_tab.of(IDENTITY, pid, "")
                second = None if name == "gone" else dataclasses.replace(tab, pane="w1:p2")
                with mock.patch.object(own_tab, "of", side_effect=[tab, second]):
                    self.into_the_background("STEER-IT does not find its tab any more", *self.run_it("y"))
                self.end_all()
                (self.root / "calls").unlink()

    def test_a_session_that_is_not_seen_in_its_tab_opens_nowhere_else(self):
        self.window_in_tab("--model", "small")
        self.touch("asks")
        with mock.patch.object(restart, "SEEN_WITHIN", 0.5):
            code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls()), (1, []))
        self.assertIn("its tab took the command that opens it again, but STEER-IT does not see it run yet. Look at its tab first", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)
        self.assertEqual(len(self.notes()), 1)
        code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls()), (1, []))
        self.assertIn(f"a restart of plum stopped half way. The conversation is saved. To forget it, delete {self.notes()[0]}. Look at its tab first: Claude Code can wait there with a question. Use the command only when it does not", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)

    def test_a_program_that_does_not_open_the_conversation_did_not_come_back(self):
        self.window_in_tab("--model", "small")
        self.touch("no conversation")
        with self.seen_within(1.5, after=self.tab_calls):
            code, out, err = self.run_it("y")
        self.until(lambda: "No conversation found" in self.tab.text)
        self.assertEqual((code, len(self.tab_calls()), self.calls()), (1, 1, []))
        self.assertIn(f"No conversation found with session ID: {IDENTITY}", self.tab.text)
        self.assertNotIn("goes on with the same conversation", out)
        self.assertIn("plum ended and did not come back", err)
        self.assertIn(f"claude --resume {IDENTITY}", err)

    def test_a_session_without_a_message_stays_in_its_tab(self):
        pid = self.window_in_tab()
        self.saves(IDENTITY).unlink()
        code, out, err = self.run_it("y")
        self.assertEqual((code, self.asked, self.tab_calls(), self.calls()), (1, [], [], []))
        self.assertTrue(move._began(pid))
        self.assertIn("plum did not restart: it has no message yet", err)

    def test_a_tab_is_known_only_with_one_pane_a_plain_shell_and_the_session_in_front(self):
        pid = self.window_in_tab()
        self.assertEqual(own_tab.of(IDENTITY, pid, "").shell, self.tab.shell.pid)
        self.assertIsNone(own_tab.of(IDENTITY, pid + 1, ""))
        self.assertIsNone(own_tab.of("other", pid, ""))
        for agents in ([self.agent, self.agent], [], [self.agent | {"agent": "codex"}]):
            with mock.patch.object(herdr, "agents", return_value=agents):
                self.assertIsNone(own_tab.of(IDENTITY, pid, ""))
        with mock.patch.object(herdr, "agents", side_effect=SourceError("no answer")):
            self.assertIsNone(own_tab.of(IDENTITY, pid, ""))
        with mock.patch.dict(os.environ, {"HERDR_ENV": ""}):
            self.assertIsNone(own_tab.of(IDENTITY, pid, ""))

    def test_a_shell_that_runs_a_script_or_a_command_gets_no_text(self):
        for words, prompts in ((["-zsh"], True), (["/bin/bash", "--norc", "-i"], True), (["zsh", "-il"], True), (["sh", "-c", "claude; sh"], False), (["bash", "run.sh"], False), (["python3"], False), (["ssh", "host"], False)):
            with self.subTest(words), mock.patch.object(own_tab.Path, "read_bytes", return_value="\0".join([*words, ""]).encode()):
                self.assertEqual(own_tab._prompts(1), prompts)

    def test_the_command_waits_until_the_shell_has_taken_the_interrupt(self):
        self.window_in_tab()
        shell = self.tab.shell.pid

        def while_it_stands_still(pane):
            os.kill(shell, signal.SIGSTOP)
            self.tab.interrupt(pane)
            threading.Timer(0.5, os.kill, (shell, signal.SIGCONT)).start()

        states = []

        def typed(pane, words):
            states.append(processes.every()[shell].state)
            self.tab.run(pane, words)

        with mock.patch.object(herdr, "interrupt", side_effect=while_it_stands_still), mock.patch.object(herdr, "type_command", side_effect=typed):
            code, _, err = self.run_it("y")
        self.assertEqual((code, err, states, len(self.tab_calls())), (0, "", ["S"], 1), self.tab.text)

    def shown_again(self):
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("in the background, and its tab shows it again", out)
        self.assertNotIn("Open it", out)
        self.assertEqual(self.tab.typed, ["ctrl+c", ["command", "claude", "attach", IDENTITY[:8]]])

    def test_a_background_session_shows_again_in_the_tab_that_showed_it(self):
        self.background()
        self.shown_again()

    def test_a_background_session_shows_again_when_herdr_names_it_for_its_tab(self):
        self.background()
        self.agent["agent_session"] = {"value": IDENTITY}
        self.shown_again()

    def test_a_background_session_names_the_way_when_its_tab_is_not_found_any_more(self):
        self.background()
        self.patched(herdr, "screen", return_value=EMPTY_LINE)
        with mock.patch.object(own_tab, "of", side_effect=[own_tab.of(IDENTITY, 0, IDENTITY[:8]), None]):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab.typed), (0, "", []))
        self.assertIn("in the background, but its tab does not show it: STEER-IT does not find its tab any more. Open it: steer attach plum", out)

    def test_a_background_session_ends_nothing_when_no_tab_shows_its_empty_line_any_more(self):
        self.background()
        found, screen = own_tab.of(IDENTITY, 0, IDENTITY[:8]), self.patched(herdr, "screen", return_value=EMPTY_LINE)
        agents = herdr.agents.side_effect
        for gone in ("the screen gives an error", "the tab closed"):
            screen.side_effect, herdr.agents.side_effect, self.screen.side_effect = None, agents, None

            def looks(*_, seen=[found]):
                if seen:
                    return seen.pop()
                screen.side_effect = SourceError("no screen")
                if gone == "the tab closed":
                    herdr.agents.side_effect, self.screen.side_effect = lambda *_: [], delivery.Refused("0 panes")
                return None

            with self.subTest(gone), mock.patch.object(own_tab, "of", side_effect=looks), mock.patch.object(restart, "_end") as ends:
                code, _, err = self.run_it("y")
                self.assertEqual((code, self.tab.typed), (1, []))
                self.assertIn("what would get lost changed since you read this", err)
                ends.assert_not_called()

    def test_a_background_session_names_the_way_when_its_tab_is_not_free(self):
        self.background("; sleep 61")
        with mock.patch.object(own_tab, "FREE_WITHIN", 0.3):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab.typed), (0, "", []))
        self.assertIn("in the background, but its tab does not show it: another program runs in its tab. Open it: steer attach plum", out)

    def test_an_alias_in_the_shell_of_the_tab_does_not_change_the_command(self):
        self.background(first="alias claude='claude --model other'; ")
        self.shown_again()

    def background(self, then="", first=""):
        self.job(IDENTITY[:8], "--name=plum", "--permission-mode=manual")
        window = self.session("--name=plum", "--permission-mode=manual", id=IDENTITY[:8], kind="background")
        self.status(window.pid, move._began(window.pid), jobId=IDENTITY[:8])
        self.turn(window)
        threading.Thread(target=window.wait).start()
        tab = self.open()
        self.agent.pop("agent_session")
        tab.type(f"{first}claude attach {IDENTITY[:8]}{then}\r")
        self.until((self.root / "attached").exists)

    def test_the_command_in_the_tab_says_why_claude_code_did_not_start(self):
        for name, folder in (("no claude", str(self.root)), ("no folder", str(self.root / "gone"))):
            given, err = json.dumps({"id": "x", "folder": folder, "options": []}).encode(), io.StringIO()
            with self.subTest(name), mock.patch.object(own_tab, "_taken", return_value=given), mock.patch.object(os, "chdir", side_effect=None if name == "no claude" else FileNotFoundError(2, "No such file or directory", folder)), mock.patch.object(os, "execvp", side_effect=FileNotFoundError(2, "No such file or directory")), contextlib.redirect_stderr(err):
                self.assertEqual(own_tab.go_on(self.root / "pipe"), 1)
            self.assertIn("this tab took the restart, but Claude Code did not start here: [Errno 2] No such file or directory", err.getvalue())
            self.assertNotIn("no restart waits", err.getvalue())

    def test_the_command_in_the_tab_starts_nothing_without_a_waiting_restart(self):
        plain, pipe, wide = self.root / "plain", self.root / "pipe", self.root / "wide"
        plain.write_text(json.dumps({"id": "x", "folder": "/", "options": []}))
        os.mkfifo(pipe, 0o600)
        os.mkfifo(wide, 0o600)
        wide.chmod(0o620)
        for place in (plain, pipe, wide, self.root / "gone"):
            err = io.StringIO()
            with self.subTest(place.name), mock.patch.object(own_tab, "GIVEN_WITHIN", 0.2), mock.patch.object(os, "execvp") as runs, contextlib.redirect_stderr(err):
                self.assertEqual(own_tab.go_on(place), 1)
            runs.assert_not_called()
            self.assertIn("nothing started here", err.getvalue())


if __name__ == "__main__":
    unittest.main()
