import contextlib
import io
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from steer_it import asked, beside, beside_build, beside_run, claude, cli, control, engine, facts, herdr, home, kept_tabs, migration, page, pane, resolver, tracker, update, verifier, wake, wall
from steer_it.session import SourceError, installed_program, run_tool, state_folder
from tests.test_engine import Folder, Recorded, wait_until
from tests.test_repository import clean, git

SOURCE = Path(beside.__file__).resolve().parents[1]
ONE, TWO = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


class Second(Folder):
    def setUp(self):
        super().setUp()
        self.workspace = self.root / "work"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.released = self.root / "state" / "steer-it"
        self.released.mkdir(parents=True)
        self.program("claude", "echo '[]'")
        kept = {name: value for name, value in os.environ.items() if not name.startswith(("GIT_", "HERDR_", "STEER", "UV_"))}
        own = {
            "HOME": str(self.root / "home"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "PYTHONPATH": str(SOURCE),
            "SHELL": "/bin/sh",
        }
        environment = mock.patch.dict(os.environ, kept | own, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        for folder in ("home", "config"):
            (self.root / folder).mkdir()
        self.make_workspace(self.workspace)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.workspace)

    def make_workspace(self, folder: Path) -> None:
        (folder / ".steer-it").mkdir(parents=True)
        (folder / ".steer-it" / "workspace.toml").touch()

    def program(self, name: str, text: str) -> None:
        (self.bin / name).write_text(f"#!/bin/sh\n{text}\n")
        (self.bin / name).chmod(0o755)

    def said(self, *arguments: str) -> tuple[int, str, str]:
        out, wrong = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["/venv/bin/steer", *arguments]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(wrong):
            code = cli.main()
        return code, out.getvalue(), wrong.getvalue()

    def inside(self, name: str = "trial"):
        return mock.patch.dict(os.environ, {beside.VARIABLE: name})


class Own(Second):
    def test_each_folder_is_its_own_and_only_its_user_can_open_it(self):
        found = {}
        for name in ("", "trial"):
            with self.inside(name):
                with mock.patch.object(asked, "_in_memory", return_value=True):
                    found[name] = [state_folder(), migration.config_folder(), engine.folder(), asked.folder(), verifier.folder()]
        self.assertEqual(set(found[""]) & set(found["trial"]), set())
        for place in found["trial"]:
            self.assertIn("/beside/trial", str(place))
        for place in found["trial"][3:]:
            for each in (place, *place.parents[: len(place.relative_to(self.runtime).parts) - 1]):
                self.assertEqual(each.stat().st_mode & 0o777, 0o700, each)

    def test_a_wrong_name_opens_nothing_and_never_falls_back_to_the_first_one(self):
        for given in ("Trial", "a/b", "..", "-a", "a" * 21, "a b", "steerly"):
            with self.subTest(given):
                self.assertRaises(ValueError, beside.checked, given)
                with self.inside(given):
                    code, out, wrong = self.said("needs")
                self.assertEqual((code, out), (2, ""))
                self.assertIn("is no name for a second STEER-IT", wrong)
        self.assertEqual(self.said("beside", "Trial")[0], 1)
        self.assertEqual(list(self.released.iterdir()), [])

    def test_it_leaves_what_belongs_to_the_first_one(self):
        with self.inside(), mock.patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "p1", "STEER_IT_VERIFIER_DIR": str(self.root / "real")}):
            self.assertFalse(herdr.inside())
            self.assertRaises(SourceError, herdr.agents)
            self.assertIn("leaves the timer", wake._cannot_arm())
            self.assertRaisesRegex(SourceError, "not trial", update._update, "new.whl")
            with mock.patch.object(pane.subprocess, "run") as labelled:
                pane.label({"hook_event_name": "SessionStart"}, dict(os.environ) | {"HERDR_PANE_ID": "w1:p1", "HERDR_BIN_PATH": "/bin/true"})
                labelled.assert_not_called()
            self.assertEqual(page.configured_port(), 0)
            self.assertNotEqual(verifier.folder(), self.root / "real")
        self.assertEqual(page.configured_port(), page.DEFAULT_PORT)

    def test_a_claude_session_of_it_gets_the_variable_and_its_program_first_on_the_path(self):
        def env() -> dict[str, str]:
            return json.loads(claude._settings("plum")[0].partition("=")[2])["env"]

        self.assertEqual(env(), {claude.TRACKER_SESSION: "plum"})
        with self.inside():
            beside_build.write(beside_build.this())
            given = env()
            self.assertEqual(given[beside.VARIABLE], "trial")
            self.assertEqual(shutil.which("steer", path=given["PATH"]), str(state_folder() / "program" / "steer"))
            with mock.patch.dict(os.environ, given):
                self.assertEqual(installed_program(), "steer")
                self.assertEqual(env()["PATH"], given["PATH"])

    def test_the_background_service_of_claude_code_gets_nothing_of_it(self):
        seen = self.root / "seen"
        self.program("claude", f'echo "$1 ${{STEER_IT_BESIDE-none}} $PATH" >> {seen}; echo "[]"')
        with self.inside():
            with mock.patch.dict(os.environ, beside_build.given()):
                claude._entries()
                run_tool("claude", "--bg")
                with mock.patch.object(os, "execvpe") as opened, mock.patch.object(claude, "_background", return_value={"id": "a1"}):
                    claude.attach("plum", None)
                given = opened.call_args.args[2]
                prompt = self.root / "prompt"
                prompt.write_text("go on\n")
                with mock.patch.object(facts, "before", side_effect=lambda text, *_: f"{state_folder()} {text}"), mock.patch.object(claude, "run_as_itself") as here:
                    claude.open_here("plum", str(prompt))
                    self.assertNotIn(beside.VARIABLE, os.environ)
                said = " ".join(here.call_args.args)
                self.assertIn(beside.VARIABLE, said)
                self.assertIn("/beside/trial go on", said)
        self.assertEqual([line.split()[:2] for line in seen.read_text().splitlines()], [["agents", "none"], ["--bg", "none"]])
        self.assertNotIn("beside/trial", seen.read_text())
        self.assertNotIn(beside.VARIABLE, given)
        self.assertNotIn("beside/trial", given["PATH"])
        for argv, first in ((["claude", "attach", "a1"], True), (["codex"], False)):
            recorded = Recorded()
            with self.inside():
                engine.TmuxEngine(engine.folder(), run=recorded).open("plum", argv, {})
            opened = next(given for given, _ in recorded.calls if "new-window" in given)
            self.assertEqual(beside.VARIABLE in opened, first)

    def test_another_build_hands_a_command_over_to_the_build_of_the_second_one(self):
        with self.inside():
            beside_build.write(beside_build.this())
            with mock.patch.object(os, "execv") as handed:
                beside_build.hand_over(["needs"])
                handed.assert_not_called()
                with mock.patch.object(beside_build, "PACKAGE", self.root / "other"):
                    beside_build.hand_over(["needs"])
                program = beside_build.program()
                handed.assert_called_once_with(program, [str(program), "needs"])
        with mock.patch.object(os, "execv") as handed, mock.patch.object(beside_build, "PACKAGE", self.root / "other"):
            beside_build.hand_over(["needs"])
            handed.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_the_build_names_the_commit_and_its_changes_and_leaves_the_clone_alone(self):
        package = self.root / "clone" / "src" / "steer_it"
        package.mkdir(parents=True)
        (package / "one.py").write_text("one = 1\n")
        clone = package.parents[1]
        for words in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "one")):
            git(clone, *words)
        commit = subprocess.run(["git", "-C", str(clone), "rev-parse", "--short=7", "HEAD"], env=clean(), capture_output=True, text=True, check=True).stdout.strip()
        os.utime(package / "one.py", (1_700_000_000, 1_700_000_000))
        index = (clone / ".git" / "index").read_bytes()
        with mock.patch.object(beside_build, "PACKAGE", package):
            same = beside_build.this()
            (package / "one.py").write_text("one = 2\n")
            changed = beside_build.this()
        self.assertEqual((clone / ".git" / "index").read_bytes(), index)
        self.assertEqual(same.build, f"{commit} of 2023-11-14 22:13 UTC")
        self.assertTrue(changed.build.startswith(f"{commit}+changes of "))
        self.assertNotEqual(same.code, changed.code)

    def test_its_program_runs_this_build_for_this_name(self):
        with self.inside():
            beside_build.write(beside_build.this())
            program = beside_build.program()
        clean = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
        done = subprocess.run([program, "activity", "off"], capture_output=True, text=True, env=clean)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertTrue((self.root / "config" / "steer-it" / "beside" / "trial" / "config.toml").is_file())
        self.assertFalse((self.root / "config" / "steer-it" / "config.toml").exists())

    @unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
    def test_a_walled_session_finds_its_program_and_no_state_of_either(self):
        for place in (self.released / "secret", self.root / "config" / "steer-it" / "passkeys" / "key"):
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text("private\n")
        with self.inside():
            beside_build.write(beside_build.this())
            (state_folder() / "secret").write_text("private\n")
            os.environ.update(beside_build.given())
            second, program = state_folder(), beside_build.program()
            read = f"cat {self.released}/secret {second}/secret {self.root}/config/steer-it/passkeys/key 2>/dev/null"
            told = self.walled(f"command -v steer; steer --version; {read}; (echo x > {program}) 2>/dev/null; true")
            self.assertEqual(told.splitlines()[0], str(program))
            self.assertRegex(told.splitlines()[1], "^STEER-IT")
            self.assertEqual(len(told.splitlines()), 2, told)
            self.assertIn("exec", program.read_text())
        self.assertEqual(self.walled(f"{read}; true"), "")

    def walled(self, script: str) -> str:
        with mock.patch.object(wall, "LOGIN", self.runtime):
            command = wall.around("sh", "dash", facts.FROM_CODEX)
        handles = [int(value) for option, value in zip(command, command[1:]) if option == "--file"]
        try:
            done = subprocess.run([*command, "-c", script], capture_output=True, text=True, pass_fds=handles)
            self.assertEqual(done.stderr, "")
            return done.stdout
        finally:
            for handle in handles:
                os.close(handle)


class Opening(Second):
    def refused(self, *arguments: str) -> str:
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch.object(beside_run.sys, "stdout", mock.Mock(isatty=lambda: True, write=lambda text: None)):
            wrong = io.StringIO()
            with contextlib.redirect_stderr(wrong):
                self.assertEqual(beside_run.run(*arguments), 1)
        return wrong.getvalue()

    def test_a_workspace_of_the_first_one_is_refused(self):
        (self.released / resolver.SAVED).write_text(f"{self.workspace}\n")
        inner = self.workspace / "inner"
        inner.mkdir()
        for place in (self.workspace, inner):
            with self.subTest(place.name):
                os.chdir(place)
                self.assertIn("is the workspace that your released STEER-IT uses", self.refused("trial"))
        self.assertFalse((self.released / "beside").exists())
        own = self.released / "beside" / "trial" / resolver.SAVED
        own.parent.mkdir(parents=True)
        own.write_text(f"{self.workspace}\n")
        os.chdir(self.root / "home")
        self.assertIn("is the workspace that your released STEER-IT uses", self.refused("trial"))

    def test_without_a_terminal_it_opens_nothing(self):
        code, _, wrong = self.said("beside", "trial")
        self.assertEqual(code, 1)
        self.assertIn("needs a terminal", wrong)
        self.assertFalse((self.released / "beside").exists())

    def test_a_cockpit_without_the_test_line_is_refused(self):
        terminal = mock.Mock(isatty=lambda: True)
        with self.inside(), mock.patch.object(sys, "stdin", terminal), mock.patch.object(home, "opens", return_value=True), mock.patch.object(home, "run") as opened:
            code, _, wrong = self.said()
            opened.assert_not_called()
        self.assertEqual(code, 2)
        self.assertIn("steer beside trial", wrong)

    def test_an_unknown_name_has_nothing_to_end_and_the_known_ones_are_named(self):
        (self.released / "beside" / "plum").mkdir(parents=True)
        code, out, wrong = self.said("beside", "trial", "--end")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no second STEER-IT has the name trial. On this computer: plum", wrong)


class Ending(Second):
    def setUp(self):
        super().setUp()
        with self.inside():
            state_folder().mkdir(parents=True)
            with control._event_log() as log:
                control._write(log, "start", "claude", ONE, name="apple")
            self.own = claude._settings("apple")
        self.entries, self.stopped = [], []
        self.runs(ONE, "apple", os.getpid(), self.own)
        self.runs(TWO, "pear", os.getppid(), claude._settings("pear"))

    def runs(self, session: str, name: str, pid: int, flags: list[str] | None) -> None:
        config = self.root / "home" / ".claude"
        self.entries = [entry for entry in self.entries if entry["pid"] != pid]
        self.entries.append({"sessionId": session, "name": name, "kind": "background", "pid": pid})
        for place, text in ((config / "sessions" / f"{pid}.json", {"sessionId": session, "pid": pid, "jobId": f"job{pid}"}), (config / "jobs" / f"job{pid}" / "state.json", {"respawnFlags": flags})):
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(json.dumps(text))

    def end(self, code: int = 0, running: bool = False) -> tuple[str, str]:
        def stop(name: str, tool: str, reason: str) -> int:
            self.assertEqual(reason, "the second STEER-IT trial ends")
            self.stopped.append((name, tool))
            return code

        with (
            mock.patch.object(claude, "_entries", side_effect=lambda *_, **__: self.entries),
            mock.patch.object(control, "stop", side_effect=stop),
            mock.patch.object(engine.TmuxEngine, "running", return_value=running),
            mock.patch.object(engine.TmuxEngine, "windows", return_value=[]),
            mock.patch.object(engine.TmuxEngine, "stop") as closed,
        ):
            done, out, wrong = self.said("beside", "trial", "--end")
        self.assertEqual(done, code)
        self.assertEqual(closed.called, running and not code)
        return out, wrong

    def test_it_ends_its_own_sessions_and_no_other_one(self):
        out, _ = self.end()
        self.assertEqual(self.stopped, [("apple", "claude")])
        self.assertIn("Ended apple", out)
        self.assertIn("trial has ended.", out)
        self.assertIn(str(self.released / "beside" / "trial"), out)
        self.assertIn("conversations in Claude Code, Codex and Copilot stay too", out)
        self.assertTrue((self.released / "beside" / "trial").is_dir())

    def test_its_tabs_do_not_come_back_after_the_end(self):
        with self.inside():
            place = kept_tabs.place()
        for running in (True, False):
            with self.subTest(running=running):
                place.write_text("{}")
                self.end(running=running)
                self.assertFalse(place.exists())

    def test_a_session_that_does_not_end_is_named_and_the_rest_stays_open(self):
        with self.inside():
            place = kept_tabs.place()
        place.write_text("{}")
        out, wrong = self.end(1, running=True)
        self.assertTrue(place.exists())
        self.assertNotIn("has ended", out)
        self.assertIn("trial still runs, because these sessions did not end: apple", wrong)

    def test_a_conversation_that_goes_on_outside_it_is_not_its_session(self):
        self.runs(ONE, "my-work", os.getpid(), ["--resume", ONE])
        out, _ = self.end()
        self.assertEqual(self.stopped, [])
        self.assertIn("trial has ended.", out)

    def test_its_session_with_a_new_conversation_and_process_still_ends(self):
        self.entries.clear()
        self.runs("33333333-3333-4333-8333-333333333333", "apple", os.getppid(), ["--resume", "x", *self.own])
        self.end()
        self.assertEqual(self.stopped, [("apple", "claude")])

    def test_a_session_of_it_with_start_options_that_cannot_be_read_is_named_and_not_stopped(self):
        self.runs(ONE, "apple", os.getpid(), None)
        self.runs(TWO, "pear", os.getppid(), None)
        _, wrong = self.end(1, running=True)
        self.assertEqual(self.stopped, [])
        self.assertIn("did not end: apple.", wrong)

    def test_an_agent_cannot_close_tabs_that_it_cannot_judge_and_no_tab_closes_itself(self):
        def end(pid: int) -> str:
            tab = engine.Window(engine.Handle("@1"), "plum", False, None, None, "codex:plum", pid)
            with mock.patch.object(engine.TmuxEngine, "running", return_value=True), mock.patch.object(engine.TmuxEngine, "windows", return_value=[tab]), mock.patch.object(engine.TmuxEngine, "stop") as closed, mock.patch.object(control, "stop") as stop:
                code, _, wrong = self.said("beside", "trial", "--end")
                closed.assert_not_called()
                stop.assert_not_called()
            self.assertEqual(code, 1)
            return wrong

        self.assertIn("runs inside trial", end(os.getppid()))
        with mock.patch.dict(os.environ, {tracker.AGENTS[0]: "1"}):
            self.assertIn("A person can end them", end(2**30))

    def test_a_name_that_two_sessions_share_ends_neither(self):
        self.entries[1]["name"] = "apple"
        with mock.patch.object(claude, "_entries", side_effect=lambda *_, **__: self.entries), mock.patch.object(control, "stop") as stop:
            self.assertEqual(self.said("beside", "trial", "--end")[0], 1)
            stop.assert_not_called()


@unittest.skipUnless(shutil.which("tmux"), "tmux is not on PATH, so no throwaway tmux engine can start")
class Running(Second):
    def setUp(self):
        super().setUp()
        self.outer = self.root / "outer"
        with self.inside():
            self.hosting = engine.TmuxEngine(engine.folder())
        self.addCleanup(self._stop_and_wait)
        self.addCleanup(self.terminal, "kill-server")

    def terminal(self, *arguments: str) -> str:
        return subprocess.run(["tmux", "-S", str(self.outer), "-f", os.devnull, *arguments], env=engine.bare_environment(), capture_output=True, text=True, timeout=engine.WAIT, check=False).stdout

    def open(self, window: str, *given: str) -> None:
        command = f"{shlex.join([*given, sys.executable, '-m', 'steer_it', 'beside', 'trial'])}; echo \"CODE $?\"; exec sleep 600"
        verb = ("new-session", "-d", "-s", "x", "-x", "110", "-y", "30", "-n", window) if not self.outer.exists() else ("new-window", "-n", window)
        self.terminal(*verb, "-c", str(self.workspace), command)

    def screen(self, window: str) -> list[str]:
        return self.terminal("capture-pane", "-p", "-t", f"x:{window}").splitlines() or [""]

    def test_only_a_terminal_outside_every_multiplexer_may_show_the_text_of_codex(self):
        bare = ("env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color")
        seen: set[str] = set()
        for window, given, outside in (("bare", bare, True), ("tmux", (), False), ("herdr", (*bare, "HERDR_ENV=1"), False)):
            with self.subTest(window):
                self.open(window, *given)
                (client,) = wait_until(lambda: {*self.hosting.tmux("list-clients", "-F", "#{client_pid}").stdout.split()} - seen, "the client")
                seen.add(client)
                self.assertIs(engine._started_outside(client), outside)

    def test_its_folder_stays_until_a_slow_cockpit_has_ended(self):
        slow = "import signal, sys, time\ndef end(*_):\n    signal.signal(signal.SIGHUP, signal.SIG_IGN)\n    time.sleep(1)\n    sys.exit()\nsignal.signal(signal.SIGHUP, end)\nprint('READY', flush=True)\nwhile True: signal.pause()"
        with self.inside():
            self.hosting.start([sys.executable, "-c", slow])
        wait_until(lambda: "READY" in self.hosting.tmux("capture-pane", "-p").stdout, "the cockpit to be ready")
        cockpit = Path("/proc") / self.hosting.tmux("list-panes", "-a", "-F", "#{pane_pid}").stdout.strip()
        self.assertTrue(cockpit.is_dir())
        self.doCleanups()
        self.assertFalse(cockpit.exists())
        self.assertFalse(self.root.exists())

    def test_the_crash_of_a_first_start_that_stopped_halfway_is_shown(self):
        with self.inside(), mock.patch.object(engine.TmuxEngine, "_toggle", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.hosting.start(["sh", "-c", "echo 'ValueError: boom'; exec sleep 600"])
        wait_until(lambda: "boom" in self.hosting.tmux("capture-pane", "-p").stdout, "the cockpit to write")
        os.kill(int(self.hosting.tmux("list-panes", "-a", "-F", "#{pane_pid}").stdout), signal.SIGKILL)
        wait_until(lambda: self.hosting.tmux("list-panes", "-a", "-F", "#{pane_dead}").stdout.strip() == "1", "the cockpit to crash")
        self.open("one")
        shown = wait_until(lambda: (rows := " ".join(self.screen("one"))) and ("Press Enter" in rows or "CODE" in rows) and rows, "the crash")
        self.assertIn("ValueError: boom", shown)

    def test_it_opens_shows_its_line_on_each_tab_refuses_another_build_and_ends(self):
        self.open("one")
        line = wait_until(lambda: next((row for row in self.screen("one")[:1] if "TEST  trial" in row), None), "the first line")
        self.assertIn(beside_build.this().shown, line)
        self.assertNotIn(tracker.AGENTS[0], self.hosting.tmux("show-environment", "-g").stdout)
        wait_until((self.released / "beside" / "trial" / resolver.SAVED).is_file, "its own workspace")
        self.assertFalse((self.released / resolver.SAVED).exists())

        with self.inside(), mock.patch.dict(os.environ, {}):
            os.environ.update(beside_build.given())
            handle = self.hosting.open("plum", ["sh", "-c", "command -v steer; echo $STEER_IT_BESIDE; exec sleep 600"], {})
        self.hosting.show(handle)
        shown = wait_until(lambda: (rows := self.screen("one")) and "trial" in rows[1:3] and rows, "the tab")
        self.assertIn("TEST  trial", shown[0])
        self.assertIn("/beside/trial/program/steer", shown[1])

        about = self.released / "beside" / "trial" / "program" / beside_build.FILE
        held = about.read_text()
        about.write_text(json.dumps(json.loads(held) | {"code": "other", "version": "0.0.1"}))
        self.open("two")
        told = wait_until(lambda: (rows := " ".join(self.screen("two"))) and "CODE 1" in rows and rows, "the refusal")
        self.assertIn("trial runs already as STEER-IT 0.0.1", told)
        cockpit = self.hosting.tmux("list-panes", "-t", self.hosting.tmux("show-options", "-gqv", "@cockpit").stdout.strip(), "-F", "#{pane_pid}").stdout.split()[0]
        os.kill(int(cockpit), signal.SIGKILL)
        wait_until(lambda: not self.hosting.cockpit_alive(), "the end of the cockpit")
        self.open("late")
        told = wait_until(lambda: (rows := " ".join(self.screen("late"))) and "CODE 1" in rows and rows, "the refusal while a tab runs")
        self.assertIn("trial runs already as STEER-IT 0.0.1", told)
        about.write_text(held)

        code, out, wrong = self.said("beside", "trial", "--end")
        self.assertEqual((code, wrong), (0, ""))
        self.assertIn("Closed the cockpit of trial and its tabs: plum", out)
        self.assertFalse(self.hosting.running())

        self.open("three")
        wait_until(lambda: "TEST  trial" in self.screen("three")[0], "the same name again")
        with self.inside():
            self.assertIn("trial was here before", beside_build.told())


if __name__ == "__main__":
    unittest.main()
