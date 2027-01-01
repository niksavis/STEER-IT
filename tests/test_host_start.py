import contextlib
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import bundle, claude, consent, engine, opening, privacy, state, watch
from steer_it.session import Group, Session
from tests.test_engine import LIMIT, Hosting, wait_until

SESSION_ID = "9d0c2a1e-7b7d-4c55-9d1e-0a6c2b9e1f31"
BACKGROUND_ID = "bg42"
OWN_SESSION_VARIABLES = ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "BASICLY_TRACKER_SESSION", "ORCH_SESSION_ID", "HERDR_ENV")
STATE_LIMIT = 60
SHOWN_WITHIN = 3
ORCHESTRATOR = ("s", "\x12", "\t", "\t", "\t", "\t", "\x1b[D", "\r")
ORCHESTRATOR_PRESSED = ("C-r", "Tab", "Tab", "Tab", "Tab", "Left", "Enter")
COCKPIT = "import sys; from pathlib import Path; from steer_it import engine, watch; sys.exit(watch.run('', engine.TmuxEngine(Path(sys.argv[1]))))"


def write_role(repository: Path, kind: str) -> None:
    place = repository / ".agents" / "roles" / f"{kind}.md"
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(f"You are the {kind}.\n")


def no_aside(command: tuple[str, ...]) -> int:
    raise AssertionError(f"host mode ran {command} in the cockpit terminal")


class Started(Hosting):
    def setUp(self):
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state_home = self.root / "state"
        self.claude_home = self.root / "claude"
        (self.claude_home / "sessions").mkdir(parents=True)
        self.workspace = self.root / "work"
        (self.workspace / ".steer-it").mkdir(parents=True)
        (self.workspace / ".git").mkdir()
        for kind in ("orchestrator", "overseer"):
            write_role(self.workspace, kind)
        (self.workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        (self.workspace / "orchard").mkdir()
        (self.root / "agents.json").write_text("[]")
        source = str(Path(steer_it.__file__).resolve().parent.parent)
        environment = {name: value for name, value in os.environ.items() if name not in OWN_SESSION_VARIABLES}
        environment |= {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "XDG_STATE_HOME": str(self.state_home),
            "PYTHONPATH": f"{source}{os.pathsep}{Path(__file__).with_name('bundle_fake')}",
            "HOME": str(self.root),
            "CLAUDE_CONFIG_DIR": str(self.claude_home),
        }
        patched = mock.patch.dict(os.environ, environment, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        self.stand_in = subprocess.Popen(["/bin/sleep", "600"])
        self.addCleanup(self.stand_in.wait, LIMIT)
        self.addCleanup(self.stand_in.kill)
        for name, value in (("inside", mock.Mock(return_value=True)), ("focus", mock.Mock(side_effect=AssertionError("host mode used Herdr"))), ("open_tab", mock.Mock(side_effect=AssertionError("host mode used Herdr")))):
            herdr = mock.patch.object(opening.herdr, name, value)
            herdr.start()
            self.addCleanup(herdr.stop)
        fake = mock.patch.object(bundle, "tracker", lambda verb, *rest: ["basicly", "tracker", verb, *rest])
        fake.start()
        self.addCleanup(fake.stop)
        self._program("basicly", 'echo \'{"records": []}\'')
        self._program(
            "claude",
            f'case "$1" in\nagents) /bin/cat {shlex.quote(str(self.root / "agents.json"))} ;;\nattach) echo "ATTACHED $2"; exec sleep 600 ;;\n--bg) {self._listed()} ;;\nesac',
        )
        self._steer("")

    def _program(self, name: str, body: str) -> None:
        program = self.bin / name
        program.write_text(f"#!/bin/sh\n{body}\n")
        program.chmod(0o755)

    def _steer(self, then: str) -> None:
        log = shlex.quote(str(self.root / "started"))
        self._program("steer", f'echo "$*|$PWD|$STEER_IT_HOSTED" >> {log}\n{then}\necho "STARTED $*"\n[ "$STEER_IT_HOSTED" = 1 ] && exec sleep 600\nexit 0')

    def _listed(self) -> str:
        name = 'n=""; for a in "$@"; do case "$a" in --name=*) n="${a#--name=}" ;; esac; done'
        entry = '[{"pid": %s, "sessionId": "%s", "name": "%s", "cwd": "%s", "status": "idle", "kind": "background", "id": "%s"}]'
        status = json.dumps({"pid": self.stand_in.pid, "sessionId": SESSION_ID, "status": "idle"})
        agents = shlex.quote(str(self.root / "agents.json"))
        saved = shlex.quote(str(self.claude_home / "sessions" / f"{self.stand_in.pid}.json"))
        mark = shlex.quote(str(self.root / "mark"))
        return f'{name}; echo "${{STEER_IT_HOSTED-unset}}" > {mark}; printf {shlex.quote(entry)} {self.stand_in.pid} {SESSION_ID} "$n" "$PWD" {BACKGROUND_ID} > {agents}; echo {shlex.quote(status)} > {saved}'

    def _list_the_new_session(self, name: str) -> None:
        subprocess.run([str(self.bin / "claude"), "--bg", f"--name={name}"], cwd=self.workspace, check=True, timeout=engine.WAIT)

    def _starter(self, opener: opening.Opener) -> watch.Starter:
        return watch.Starter(self.workspace, opener)

    def _type(self, starter: watch.Starter, *keys: str) -> None:
        for key in keys:
            starter.press(key, [])
            if (panel := starter.panel) is not None:
                panel.plan(starter.taken())
                for thread in list(panel.checks.running.values()):
                    thread.join(LIMIT)
            starter.poll()

    def _started(self) -> list[str]:
        place = self.root / "started"
        return place.read_text().splitlines() if place.exists() else []

    def _shows(self, handle: engine.Handle, text: str) -> bool:
        return text in self._engine("capture-pane", "-p", "-t", handle)

    def _matches(self, handle: engine.Handle, pattern: str) -> bool:
        return re.search(pattern, self._engine("capture-pane", "-p", "-t", handle)) is not None

    def _cockpit_program(self) -> engine.Handle:
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", COCKPIT, str(self.hosting.folder)])
        return engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))

    def _row(self, name: str) -> Session:
        return next(row for row in claude.read() if row.name == name)


class StartInHost(Started):
    def test_a_short_note_goes_by_itself_while_the_cockpit_reads_the_sessions(self):
        program = COCKPIT.replace("sys.exit", "watch.TOLD_FOR = 1.5; sys.exit")
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", program, str(self.hosting.folder)])
        cockpit = engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        self._press("m")
        wait_until(lambda: self._shows(cockpit, "the mouse marks text now"), "the note")
        wait_until(lambda: not self._shows(cockpit, "the mouse marks text now"), "the note to go")

    def test_a_state_that_a_session_reports_shows_in_the_cockpit_before_its_next_regular_look(self):
        self._list_the_new_session("fig")
        program = COCKPIT.replace("sys.exit", "watch.CHECK_EVERY = 600; sys.exit")
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", program, str(self.hosting.folder)])
        cockpit = engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "fig"), "the row of the session")
        for answer in ("which pear?", "which plum?"):
            self.assertFalse(self._shows(cockpit, answer))
            subprocess.run([sys.executable, "-m", "steer_it", "state", "set", "--session", SESSION_ID, "--state", "needs-you", "--waiting", answer], check=True, capture_output=True, timeout=engine.WAIT)
            wait_until(lambda: self._shows(cockpit, answer), f"the cockpit to show {answer}")

    def _codex_pair(self, look=True):
        locks = self.root / ".codex" / "thread-writer-locks"
        locks.mkdir(parents=True)
        cockpit = self._cockpit_program()
        self._attach_client()
        self._outer("resize-window", "-t", "outer", "-x", "140", "-y", "52")
        other = self._hosted("orchard", "exec sleep 600")
        program = "import fcntl, sys, time; lock = open(sys.argv[1], 'w'); fcntl.flock(lock, fcntl.LOCK_EX); print('CODEX-PREVIEW', flush=True); time.sleep(600)"
        hosted = self.hosting.open("orchard-2", [sys.executable, "-c", program, str(locks / "private-thread.lock")], {})
        wait_until(lambda: self._shows(cockpit, " orchard-2 "), "the row of the Codex tab")
        if look:
            self._press("Space")
        return cockpit, hosted, other

    def _three_wait(self) -> None:
        waits = [{"pid": self.stand_in.pid, "sessionId": f"{SESSION_ID}{place}", "name": f"wait{place}", "cwd": str(self.workspace), "status": "waiting", "waitingFor": "permission prompt", "kind": "interactive"} for place in range(3)]
        (self.root / "agents.json").write_text(json.dumps(waits))
        (self.claude_home / "sessions" / f"{self.stand_in.pid}.json").write_text("{}")

    def _chosen(self, handle: engine.Handle, name: str) -> bool:
        return re.search(rf"^(?: ?[►▶]|│?▌).*[ ▌]{name}\b", self._engine("capture-pane", "-p", "-t", handle), re.MULTILINE) is not None

    def test_the_key_line_names_the_way_back_as_long_as_the_keys_go_to_the_session_below(self):
        cockpit, _, _ = self._codex_pair()
        wait_until(lambda: self._shows(cockpit, "CODEX-PREVIEW"), "the live screen")
        self._press("Tab")
        wait_until(lambda: self.hosting.docked() is not None and self._shows(f"{cockpit}.0", "[Alt+H] back to the lanes"), "the way back")
        until = time.monotonic() + 3
        while time.monotonic() < until:
            self.assertTrue(self._shows(f"{cockpit}.0", "[Alt+H] back to the lanes"))
            time.sleep(0.1)
        self.hosting.focus_cockpit()
        wait_until(lambda: self._shows(f"{cockpit}.0", "[Tab]"), "the keys of the lanes")

    def test_no_box_covers_the_waiting_sessions_while_the_person_types_and_one_f12_closes_the_panel(self):
        cockpit, hosted, _ = self._codex_pair(look=False)
        self._three_wait()
        self._outer("resize-window", "-t", "outer", "-x", "80", "-y", "24")
        wait_until(lambda: self._shows(cockpit, "3 waiting") and self._matches(cockpit, r"\borchard-2 +(?:· )?no signal\b") and self._shows(cockpit, "Show what each agent is doing?"), "all four sessions and the question")
        self._press("Home")
        wait_until(lambda: self._chosen(cockpit, "orchard-2"), "the first row")
        self._press("Down")
        wait_until(lambda: self._chosen(cockpit, "wait0"), "the row of wait0")
        for boxed in (False, True):
            with self.subTest(boxed=boxed):
                for key, place in (("Down", "wait1"), ("Down", "wait2"), ("Up", "wait1"), ("Up", "wait0"), ("Up", "orchard-2")):
                    self._press(key)
                    wait_until(lambda place=place: self._chosen(cockpit, place), f"the row of {place}")
                self._press("Tab")
                wait_until(lambda: self.hosting.docked() == hosted and self._shows(f"{cockpit}.0", "[Alt+H] back"), "the panel")
                wait_until(lambda: all(self._shows(f"{cockpit}.0", f"wait{place}") for place in range(3)), "every waiting session above the panel")
                self._released()
                self.assertTrue(all(self._shows(f"{cockpit}.0", f"wait{place}") for place in range(3)))
                self.assertFalse(self._shows(f"{cockpit}.0", "ALL KEYS"))
                if boxed:
                    self._released()
                    self.hosting.focus_cockpit()
                    self._press("?")
                    wait_until(lambda: self._shows(f"{cockpit}.0", "ALL KEYS"), "the list of the keys")
                self._press("F12")
                wait_until(lambda: self.hosting.docked() is None, "one F12 to close the panel")
                wait_until(lambda: self._chosen(cockpit, "orchard-2") and self._shows(cockpit, "  orchard-2 ──"), "the whole cockpit")
                self.assertFalse(self._shows(cockpit, "ALL KEYS"))
                self._press("Down")
                wait_until(lambda: self._chosen(cockpit, "wait0"), "the row of wait0")

    def test_a_window_that_shrinks_with_an_open_panel_keeps_every_waiting_session_above_it(self):
        cockpit, hosted, _ = self._codex_pair(look=False)
        self._three_wait()
        wait_until(lambda: self._shows(cockpit, "3 waiting"), "the waiting sessions")
        self._press("Home")
        wait_until(lambda: self._chosen(cockpit, "orchard"), "the row of orchard")
        self._press("Tab")
        wait_until(lambda: self.hosting.docked() == hosted and self._shows(f"{cockpit}.0", "[Alt+H] back"), "the panel")
        self._outer("resize-window", "-t", "outer", "-x", "80", "-y", "24")
        wait_until(lambda: self._engine("display-message", "-p", "-t", cockpit, "#{window_height}").strip() == "22", "the small window")
        wait_until(lambda: all(self._shows(f"{cockpit}.0", f"wait{place}") for place in range(3)), "every waiting session above the panel")
        self._engine("resize-pane", "-t", f"{cockpit}.0", "-y", "14")
        wait_until(lambda: "[Alt+H] back" in self._engine("capture-pane", "-p", "-S", "13", "-E", "13", "-t", f"{cockpit}.0"), "the cockpit to draw in the height that the person chose")
        self.assertEqual(self._engine("display-message", "-p", "-t", f"{cockpit}.0", "#{pane_height}").strip(), "14")

    def test_delete_closes_only_the_confirmed_codex_tab(self):
        cockpit, hosted, other = self._codex_pair()
        wait_until(lambda: self._shows(cockpit, "orchard-2  you only read here"), "the Codex tab")
        self._press("x")
        wait_until(lambda: self._shows(cockpit, "Close Codex tab orchard-2?"), "confirmation for x")
        self.assertNotIn("private-thread", self._engine("capture-pane", "-p", "-t", cockpit))
        self._press("n")
        wait_until(lambda: not self._shows(cockpit, "Close Codex tab orchard-2?"), "cancel")
        self.assertEqual([window.handle for window in self.hosting.windows()], [other, hosted])
        self._press("DC")
        wait_until(lambda: self._shows(cockpit, "Close Codex tab orchard-2?"), "confirmation for Delete")
        time.sleep(watch.SEEN_FOR + 0.1)
        self._press("y")
        wait_until(lambda: [window.handle for window in self.hosting.windows()] == [other], "only the selected tab to close")
        self.assertTrue(self.hosting.cockpit_alive())
        self.assertEqual(self._started(), [])

    def test_codex_uses_its_own_tab_for_preview_docking_and_enter(self):
        cockpit, hosted, _ = self._codex_pair()
        wait_until(lambda: self._shows(cockpit, "orchard-2  you only read here") and self._shows(cockpit, "CODEX-PREVIEW"), "the screen of the Codex tab under its name")
        screen = self._engine("capture-pane", "-p", "-t", cockpit)
        self.assertIn("CODEX-PREVIEW", screen)
        self.assertNotIn("private-thread", screen)
        self._press("Tab")
        wait_until(lambda: self.hosting.docked() == hosted and self._shows(f"{cockpit}.0", "[Alt+H] back to the lanes"), "the Codex tab to dock")
        self._press("F12")
        wait_until(lambda: self.hosting.docked() is None, "the Codex tab to undock")
        self._released()
        self._press("Enter")
        wait_until(lambda: self.hosting.shown() == hosted, "the original Codex tab")

    def test_s_opens_one_window_that_runs_the_start_command_and_shows_it(self):
        self._cockpit()
        starter = self._starter(opening.Opener(self.hosting))
        self._type(starter, *ORCHESTRATOR)
        windows = self.hosting.windows()
        self.assertEqual(len(windows), 1)
        self.assertEqual(self.hosting.shown(), windows[0].handle)
        wait_until(lambda: self._shows(windows[0].handle, "STARTED start Orchestrator --tool claude --role orchestrator --save"), "the start command in the hosted window")
        self.assertEqual(self._started(), [f"start Orchestrator --tool claude --role orchestrator --save|{self.workspace}|1"])
        self.assertIn("Alt+H", starter.told)
        self.hosting.show_cockpit()
        self._type(starter, *ORCHESTRATOR)
        self.assertEqual(starter.panel.plan(starter.taken()).said() if starter.panel else "", "cannot start: an Orchestrator is live, so the cockpit starts no second one")
        self._type(starter, "\x1b")
        self.assertEqual(self.hosting.windows(), windows)
        self.assertIsNone(self.hosting.shown())
        self.assertEqual(len(self._started()), 1)

    def test_a_worker_starts_in_its_project_and_its_prompt_lives_until_its_row_appears(self):
        self._cockpit()
        reader = shlex.quote(str(self.root / "prompt"))
        self._steer(f'p=""; for a in "$@"; do [ "$p" = --prompt ] && /bin/cat "$a" > {reader}; p="$a"; done')
        starter = self._starter(opening.Opener(self.hosting))
        self._type(starter, "s", "\x12", "\t", "\t", "\x15", *"orchard-kiwi", "\t", "\t", "\t", *"orchard-12", "\r")
        wait_until(self._started, "the worker start")
        line = self._started()[0]
        self.assertTrue(line.startswith("start orchard-kiwi --tool claude --role worker --prompt "), line)
        self.assertTrue(line.endswith(f"|{self.workspace / 'orchard'}|1"), line)
        text = wait_until(lambda: (self.root / "prompt").exists() and (self.root / "prompt").read_text(), "the text of the prompt")
        self.assertIn("claim tracker record orchard-12", text)
        prompt = Path(line.split("|")[0].split()[-1])
        starter.tidy([])
        self.assertTrue(prompt.exists())
        starter.tidy([Session(Group.IDLE, "claude", "orchard-kiwi", "orchard", "", None, id=SESSION_ID)])
        self.assertFalse(prompt.exists())

    def test_f12_returns_to_the_cockpit_and_back_to_the_started_session(self):
        self._cockpit()
        self._attach_client()
        self._type(self._starter(opening.Opener(self.hosting)), *ORCHESTRATOR)
        hosted = self.hosting.windows()[0].handle
        wait_until(lambda: self.hosting.shown() == hosted, "s to show the started window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() == hosted, "F12 to return to the started window")

    def test_enter_on_the_row_of_the_started_session_shows_its_window_and_opens_no_second(self):
        self._cockpit()
        opener = opening.Opener(self.hosting)
        self._type(self._starter(opener), *ORCHESTRATOR)
        first = self.hosting.windows()
        self._list_the_new_session("Orchestrator")
        row = self._row("Orchestrator")
        self.assertEqual(row.attach_id, BACKGROUND_ID)
        self.hosting.show_cockpit()
        opener.read_at = None
        opener.refresh()
        opener.know([row])
        self.assertTrue((way := opener.way(row)) and way.hosted)
        self.assertIn("Alt+H", opener.open(row, no_aside))
        self.assertEqual(self.hosting.windows(), first)
        self.assertEqual(self.hosting.shown(), first[0].handle)
        self.hosting.show_cockpit()
        restarted = opening.Opener(engine.TmuxEngine(engine.folder()))
        restarted.know([row])
        restarted.open(row, no_aside)
        self.assertEqual(self.hosting.windows(), first)
        self.assertEqual(self.hosting.shown(), first[0].handle)

    def test_enter_on_a_stopped_row_with_the_same_name_does_not_show_the_started_window(self):
        self._cockpit()
        opener = opening.Opener(self.hosting)
        self._type(self._starter(opener), *ORCHESTRATOR)
        started = self.hosting.windows()[0].handle
        self.hosting.show_cockpit()
        old = Session(Group.STOPPED, "claude", "Orchestrator", "work", "", None, id="old1", attach_id="old1")
        opener.open(old, no_aside)
        self.assertEqual(len(self.hosting.windows()), 2)
        self.assertNotEqual(self.hosting.shown(), started)

    def test_a_name_that_tmux_would_expand_runs_no_command(self):
        self._cockpit()
        made = self.root / "pwned"
        project = f"#(touch {made})"
        (self.workspace / ".steer-it" / "workspace.toml").write_text(f"[[project]]\npath = {json.dumps(project)}\n")
        (self.workspace / project).mkdir(parents=True)
        starter = self._starter(opening.Opener(self.hosting))
        self._type(starter, "s", "\r")
        wait_until(self._started, "the start with the odd name")
        wait_until(lambda: len(self.hosting.windows()) == 1, "the window list")
        self.assertFalse(made.exists())

    def test_an_engine_error_leaves_the_cockpit_running_with_a_short_message(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = []
        hosting.open.side_effect = engine.EngineError("tmux new-window failed: no server")
        starter = self._starter(opening.Opener(hosting))
        self._type(starter, *ORCHESTRATOR)
        self.assertEqual(starter.told, "Orchestrator did not start: tmux new-window failed: no server")
        self.assertEqual(starter.mode, "")
        hosting.show.assert_not_called()

    def test_the_state_that_the_started_session_sets_reaches_the_cockpit(self):
        report = shlex.join([sys.executable, "-m", "steer_it", "state", "set", "--session", SESSION_ID, "--state", "needs-you", "--waiting", "started and waiting"])
        self._steer(f"claude --bg --name=\"$2\"; {report}")
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit, "NEW SESSION"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        hosted = wait_until(lambda: self.hosting.shown(), "the started window")
        wait_until(lambda: self._shows(hosted, "STARTED start Orchestrator"), "the start command")
        told = wait_until(lambda: state.reported().get(("claude", SESSION_ID)), "the state to reach the state folder")
        self.assertEqual((told["state"], told["waiting"]), ("needs-you", "started and waiting"))
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._wait_long(lambda: self._shows(cockpit, "Orchestrator") and self._shows(cockpit, "started and waiting"), "the row with its state in the cockpit")
        self._press("Enter")
        wait_until(lambda: self.hosting.shown() == hosted, "Enter to show the started window")
        self.assertEqual([window.handle for window in self.hosting.windows()], [hosted])

    def _wait_long(self, check, what: str) -> None:
        deadline = time.monotonic() + STATE_LIMIT
        while not check():
            self.assertLess(time.monotonic(), deadline, f"waited {STATE_LIMIT} s for {what}")
            time.sleep(0.2)


class EnterStarts(Started):
    def test_s_then_enter_shows_a_new_hosted_tab_within_three_seconds_and_runs_claude_there(self):
        self._program("steer", f'exec {shlex.quote(sys.executable)} -B -m steer_it "$@"')
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", str(self.workspace / "orchard")], check=True, env=environment, timeout=engine.WAIT)
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit, "will run: claude in orchard as orchard"), "the start panel")
        self._press("Enter")
        pressed = time.monotonic()
        hosted = wait_until(lambda: self.hosting.shown(), "the new tab")
        self.assertLessEqual(time.monotonic() - pressed, SHOWN_WITHIN)
        self.assertEqual([window.handle for window in self.hosting.windows()], [hosted])
        self.assertEqual(self.hosting.windows()[0].name, "orchard")
        wait_until(lambda: self._shows(hosted, f"ATTACHED {BACKGROUND_ID}"), "claude to run in the new tab")
        self.assertEqual(self._row("orchard").place, str(self.workspace / "orchard"))

    def test_a_start_that_fails_shows_its_reason_in_the_tab_and_a_row_in_the_list_until_the_next_start_works(self):
        reason = "claude does not trust this folder yet: run claude once in it"
        self._program("steer", f'if [ -e {shlex.quote(str(self.root / "trusted"))} ]; then exec {shlex.quote(sys.executable)} -B -m steer_it "$@"; fi; echo "{reason}"; exit 1')
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", str(self.workspace / "orchard")], check=True, env=environment, timeout=engine.WAIT)
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")

        def start() -> engine.Handle:
            self._press("s")
            wait_until(lambda: self._shows(cockpit, "will run: claude in orchard as orchard"), "the start panel")
            self._press("Enter")
            return wait_until(lambda: self.hosting.shown(), "the new tab")

        def back() -> None:
            self._released()
            self._press("F12")
            wait_until(lambda: self.hosting.shown() is None, "the cockpit")

        hosted = start()
        wait_until(lambda: self.hosting.windows()[0].ended, "the end of the start")
        self.assertTrue(self._shows(hosted, reason))
        back()
        wait_until(lambda: self._shows(cockpit, "ASKS YOU") and self._shows(cockpit, "did not start"), "the row of the failed start")
        self.assertFalse(self._shows(cockpit, reason))
        self._press("l")
        wait_until(lambda: self._shows(cockpit, reason), "l to show the reason beside the list")
        self._press("l")
        wait_until(lambda: not self._shows(cockpit, reason), "l to hide it again")
        self._press("Enter")
        wait_until(lambda: self.hosting.shown() == hosted, "Enter to show the tab with the reason")
        self.assertTrue(self._shows(hosted, reason))
        back()
        self._press("x")
        wait_until(lambda: self.hosting.windows() == [] and not self._shows(cockpit, "its tab shows why"), "x to close the tab and its row")
        start()
        wait_until(lambda: self.hosting.windows()[0].ended, "the end of the second start")
        back()
        wait_until(lambda: self._shows(cockpit, "its tab shows why"), "the second row")
        (self.root / "trusted").touch()
        again = start()
        wait_until(lambda: self._shows(again, f"ATTACHED {BACKGROUND_ID}"), "claude to run in the new tab")
        self.assertEqual([window.handle for window in self.hosting.windows()], [again])
        back()
        wait_until(lambda: self._shows(cockpit, "orchard") and not self._shows(cockpit, "did not start"), "the running session alone")

    def test_a_session_that_ran_and_ended_with_an_error_is_no_failed_start(self):
        opener = opening.Opener(self.hosting)
        self._cockpit()
        opener.start("claude", "plum", ["sh", "-c", f'while [ ! -e "{self.root}/end" ]; do sleep 0.05; done; exit 1'], self.workspace)
        running = Session(Group.WORKING, "claude", "plum", str(self.workspace), "", None, id=SESSION_ID)
        self.assertEqual(opener.failed_starts([running]), [])
        (self.root / "end").touch()
        wait_until(lambda: self.hosting.windows()[0].ended, "the end")
        opener._read_windows()
        self.assertEqual(opener.failed_starts([]), [])

    def _ended(self, command: str, seen: list[Session], before: list[Session] | None = None, later: float = 0.0) -> list[Session]:
        self.opener = opener = opening.Opener(self.hosting)
        self._cockpit()
        opener.failed_starts(before or [])
        opener.know([replace(one, name="") for one in before or []])
        opener.start("copilot", "plum", ["sh", "-c", f'while [ ! -e "{self.root}/end" ]; do sleep 0.05; done; {command}'], self.workspace)
        self.assertEqual(opener.failed_starts(seen), [])
        (self.root / "end").touch()
        wait_until(lambda: self.hosting.windows()[0].ended, "the end")
        opener._read_windows()
        with mock.patch.object(opening.time, "time", return_value=time.time() + later):
            return opener.failed_starts(seen)

    def _running(self, session_id: str = SESSION_ID) -> Session:
        return Session(Group.WORKING, "copilot", "plum", str(self.workspace), "", None, id=session_id)

    def test_a_session_that_the_list_never_named_and_that_ran_for_a_while_is_no_failed_start(self):
        self.assertEqual(self._ended("echo broken; exit 1", [], later=31), [])

    def test_a_start_that_ends_at_once_is_a_failed_start_also_when_the_list_never_names_it(self):
        found = self._ended("echo broken; exit 1", [])
        self.assertEqual([one.text for one in found], ["did not start; its tab shows why"])

    def test_a_start_that_ends_without_a_word_says_so_with_its_exit_code(self):
        found = self._ended("exit 3", [])
        self.assertEqual([one.text for one in found], ["did not start; it ended with code 3 and wrote nothing"])

    def test_a_running_session_whose_tab_ends_with_an_error_is_no_failed_start(self):
        self.assertEqual(self._ended("echo no attach; exit 1", [self._running()]), [])

    def test_a_session_that_the_list_names_only_after_its_tab_ended_is_no_failed_start(self):
        self.assertEqual(len(self._ended("echo no attach; exit 1", [])), 1)
        self.assertEqual(self.opener.failed_starts([self._running()]), [])

    def test_a_start_that_is_refused_because_its_name_is_in_use_is_a_failed_start(self):
        self.assertEqual(len(self._ended("echo the name is in use; exit 1", [self._running()], [self._running()])), 1)

    def test_a_second_session_with_a_name_in_use_that_ran_is_no_failed_start(self):
        self.assertEqual(self._ended("echo broken; exit 1", [self._running(), self._running("other")], [self._running()]), [])

    def test_a_failed_start_keeps_its_row_when_the_tabs_cannot_be_read_for_a_moment(self):
        found = self._ended("echo broken; exit 1", [])
        for error in (engine.EngineError("no answer"), None):
            self.opener.read_at = None
            with mock.patch.object(self.hosting, "windows", side_effect=error, wraps=self.hosting.windows), mock.patch.object(self.opener, "_read_herdr"):
                self.opener.refresh()
            self.assertEqual(self.opener.failed_starts([]), found)

    def test_a_second_s_then_enter_in_a_folder_with_a_live_worker_shows_its_tab_and_starts_nothing(self):
        log = shlex.quote(str(self.root / "started"))
        self._program("steer", f'echo "$*" >> {log}\nexec {shlex.quote(sys.executable)} -B -m steer_it "$@"')
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", str(self.workspace / "orchard")], check=True, env=environment, timeout=engine.WAIT)
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit, "will run: claude in orchard as orchard"), "the start panel")
        self._press("Enter")
        first = wait_until(lambda: self.hosting.shown(), "the first tab")
        wait_until(lambda: self._shows(first, f"ATTACHED {BACKGROUND_ID}"), "claude to run in the first tab")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        StartInHost._wait_long(self, lambda: self._shows(cockpit, "1  orchard "), "the row of the first session")
        self._press("s")
        wait_until(lambda: self._shows(cockpit, "Enter opens orchard, the worker of orchard."), "the panel to name the worker")
        self._press("Enter")
        wait_until(lambda: self.hosting.shown() == first, "Enter to show the tab of the worker")
        self.assertEqual([window.handle for window in self.hosting.windows()], [first])
        self.assertEqual([line for line in self._started() if line.startswith("start")], ["start orchard --tool claude --role worker"])


class DetachedInHost(Started):
    def test_a_closed_tab_of_a_running_session_says_that_it_runs_on_and_x_stops_it(self):
        self._steer('claude --bg --name="$2"')
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit, "NEW SESSION"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        hosted = wait_until(lambda: self.hosting.shown(), "the started window")
        StartInHost._wait_long(self, lambda: self._shows(cockpit, "1  Orchestrator "), "the row of the started session")
        self._engine("kill-window", "-t", hosted)
        wait_until(lambda: self._shows(cockpit, "Orchestrator still runs in the background; x stops it"), "the line that says the session runs on")
        self._press("x")
        wait_until(lambda: self._shows(cockpit, "Stop the Orchestrator, the session that directs the projects?"), "the stop question")
        time.sleep(watch.SEEN_FOR + 0.1)
        self._press("y")
        wait_until(lambda: any(line.startswith("stop Orchestrator --tool claude|") for line in self._started()), "the stop command")


    def test_a_session_that_ended_with_its_tab_leaves_the_list_and_nothing_says_that_it_runs_on(self):
        pid, agents = self.stand_in.pid, shlex.quote(str(self.root / "agents.json"))
        self._program(
            "claude",
            f'case "$1" in\nagents) if kill -0 {pid} 2>/dev/null; then /bin/cat {agents}; else echo "[]"; fi ;;\nattach) echo "ATTACHED $2"; while kill -0 {pid} 2>/dev/null; do /bin/sleep 0.1; done ;;\nstop) kill {pid} ;;\n--bg) {self._listed()} ;;\nesac',
        )
        said = self.root / "said"
        slow = f"watch.CLAUDE_AT_LEAST_EVERY = 600; found = watch.opening.Opener.detached; watch.opening.Opener.detached = lambda *given: [open({str(said)!r}, 'a').write(one.name) and one for one in found(*given)]; sys.exit"
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", COCKPIT.replace("sys.exit", slow), str(self.hosting.folder)])
        cockpit = engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))
        self._attach_client()
        self._list_the_new_session("plum")
        wait_until(lambda: self._shows(cockpit, "1  plum "), "the row of the session")
        hosted = self.hosting.open("plum", [str(self.bin / "claude"), "attach", BACKGROUND_ID], {}, f"claude:{BACKGROUND_ID}", self.workspace)
        wait_until(lambda: self._shows(hosted, f"ATTACHED {BACKGROUND_ID}"), "the tab of the session")
        self.hosting.show_cockpit()
        subprocess.run([str(self.bin / "claude"), "stop", BACKGROUND_ID], check=True, timeout=engine.WAIT)
        self.stand_in.wait(LIMIT)
        wait_until(lambda: not self.hosting.windows(), "the tab to end")
        wait_until(lambda: not self._shows(cockpit, "plum"), "the row to go")
        self.assertFalse(said.exists())


class StartedInPlace(Started):
    def test_steer_start_in_a_started_window_attaches_there_also_inside_herdr(self):
        self._cockpit()
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}):
            handle = self.hosting.open("plum", [sys.executable, "-B", "-m", "steer_it", "start", "plum"], {engine.HOSTED: "1"}, "", self.workspace)
        wait_until(lambda: self._shows(handle, f"ATTACHED {BACKGROUND_ID}"), "the attach after the start")
        self.assertEqual([window.ended for window in self.hosting.windows()], [False])
        self.assertEqual((self.root / "mark").read_text(), "unset\n")

    def test_steer_start_in_a_window_without_the_mark_ends_after_the_start(self):
        self._cockpit()
        self.hosting.open("plum", [sys.executable, "-B", "-m", "steer_it", "start", "plum"], {}, "", self.workspace)
        wait_until(lambda: self.hosting.windows() == [], "the window to end after the start")
        self.assertEqual(self._row("plum").attach_id, BACKGROUND_ID)


class FolderNames(Started):
    def test_tmux_runs_no_command_from_a_folder_name_and_starts_programs_in_that_exact_folder(self):
        made = self.root / "made"
        names = (f'#(touch "{made}")', "#{session_name}", "#[fg=red]", "c#[x]", "a##[b", f'x#[#(touch "{made}")]', f'#(touch "{made}")#[', "#{pane_id}", "semi;", "semi\\;")
        for name in names:
            with self.subTest(name=name):
                self.hosting.stop()
                folder = self.root / "places" / name
                folder.mkdir(parents=True)
                seen = self.root / "seen"
                seen.unlink(missing_ok=True)
                record = f"/bin/pwd -P >> {shlex.quote(str(seen))}"
                with contextlib.chdir(folder):
                    self.hosting.start(["sh", "-c", f"{record}; exit 3"])
                    wait_until(lambda: not self.hosting.cockpit_alive(), "the first cockpit to end")
                    self.hosting.start(["sh", "-c", f"{record}; exec sleep 600"])
                    self.hosting.open("here", ["sh", "-c", f"{record}; exec sleep 600"], {}, "", folder)
                    wait_until(lambda: seen.exists() and len(seen.read_text().splitlines()) == 3, "three programs to say their folder")
                    self._engine("kill-window", "-t", self._engine("show-options", "-gqv", "@cockpit"))
                    self.hosting.start(["sh", "-c", f"{record}; exec sleep 600"])
                lines = wait_until(lambda: seen.exists() and len(seen.read_text().splitlines()) == 4 and seen.read_text().splitlines(), "four programs to say their folder")
                self.assertEqual(lines, [str(folder.resolve())] * 4)
                self.assertFalse(made.exists())


class SameName(Started):
    def test_enter_uses_the_started_window_only_when_one_live_row_has_its_name(self):
        self._cockpit()
        opener = opening.Opener(self.hosting)
        self.assertIn("Alt+H", opener.start("claude", "foo", ["sh", "-c", "echo STARTED-FOO; exec sleep 600"], self.workspace))
        started = self.hosting.windows()[0].handle
        first = Session(Group.IDLE, "claude", "foo", "work", "", None, id="s-one", attach_id="one1")
        second = Session(Group.IDLE, "claude", "foo", "work", "", None, id="s-two", attach_id="two2")
        self.hosting.show_cockpit()
        opener.know([first, second])
        opener.open(second, no_aside)
        self.assertEqual(len(self.hosting.windows()), 2)
        self.assertNotEqual(self.hosting.shown(), started)
        wait_until(lambda: self._shows(self.hosting.shown() or started, "ATTACHED two2"), "the attach of the second foo")
        self.hosting.show_cockpit()
        opener.know([first])
        opener.open(first, no_aside)
        self.assertEqual(self.hosting.shown(), started)
        self.assertEqual(len(self.hosting.windows()), 2)


class PromptAtExit(Started):
    def test_the_cockpit_removes_a_waiting_prompt_file_when_it_quits(self):
        paths = shlex.quote(str(self.root / "prompt-path"))
        self._steer(f'p=""; for a in "$@"; do [ "$p" = --prompt ] && echo "$a" > {paths}; p="$a"; done')
        cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit, "[s] new"), "the cockpit")
        for keys, shown in ((("s",), "NEW SESSION"), (("C-r", "Tab", "Tab", "C-u", "orchard-kiwi"), "as orchard-kiwi"), (("Tab", "Tab", "Tab", "orchard-12"), "orchard-12")):
            self._press(*keys)
            wait_until(lambda: self._shows(cockpit, shown), shown)
        self._press("Enter")
        hosted = wait_until(lambda: self.hosting.shown(), "the started window")
        prompt = Path(wait_until(lambda: (self.root / "prompt-path").exists() and (self.root / "prompt-path").read_text().strip(), "the prompt path"))
        self.assertTrue(prompt.exists())
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._press("q")
        wait_until(lambda: not self.hosting.cockpit_alive(), "q to end the cockpit")
        self.assertFalse(prompt.exists())
        self.assertEqual([window.handle for window in self.hosting.windows()], [hosted])


class PlainStart(Started):
    def test_outside_host_mode_s_runs_the_start_command_and_opens_no_window(self):
        starter = self._starter(opening.Opener())
        self._type(starter, *ORCHESTRATOR)
        self.assertIsNotNone(starter.running)
        wait_until(lambda: starter.running is not None and not starter.running.is_alive(), "the start to end")
        self.assertEqual(self._started(), [f"start Orchestrator --tool claude --role orchestrator --save|{self.workspace}|"])
        self.assertEqual(starter.told, "STARTED start Orchestrator --tool claude --role orchestrator --save")
        self.assertFalse(self.hosting.running())


QUESTIONS = Path(__file__).parent / "fixtures" / "herdr"
ASKING = 'cat "$1"; while :; do sleep 600; done'


class Waits(Started):
    def setUp(self):
        super().setUp()
        self._cockpit()
        self.opener = opening.Opener(self.hosting)

    def _asks(self, tool: str, name: str, question: str, key: str = "") -> engine.Window:
        handle = self.hosting.open(name, ["sh", "-c", ASKING, tool, str(QUESTIONS / f"{question}.txt")], {}, key)
        last = (QUESTIONS / f"{question}.txt").read_text(encoding="utf-8").strip("─│╭╮╰╯ \n").splitlines()[-1].strip("│╰╯─ ")[:30]
        wait_until(lambda: self._shows(handle, last), f"the screen of {question}")
        self.opener._read_windows()
        return next(window for window in self.hosting.windows() if window.handle == handle)

    def _session(self, tool: str, name: str = "plum", **given) -> Session:
        return Session(Group.WORKING, tool, name, "orchard", "waters the trees", 7.0, id=given.pop("id", SESSION_ID), **given)

    def test_a_codex_session_waits_when_its_tab_shows_a_question(self):
        window = self._asks("codex", "orchard", "codex-approval")
        others = [self._session("codex", pid=window.pane_pid), self._session("codex", "fig", id="fig", pid=os.getpid())]
        found = self.opener.with_waits(self.opener.link_codex(others))
        self.assertEqual([(one.name, one.group, one.tab) for one in found], [("plum", Group.WAITING, window.handle), ("fig", Group.WORKING, "")])
        self.assertEqual(found[0].text, opening.ASKS)

    def test_a_codex_tab_that_waits_before_its_first_message_has_a_row_of_its_own(self):
        window = self._asks("codex", "orchard", "codex-approval")
        found = self.opener.with_waits([])
        self.assertEqual([(one.group, one.tool, one.tab, one.tab_name, one.text) for one in found], [(Group.WAITING, "codex", window.handle, "orchard", opening.ASKS)])
        self.assertIn("showing orchard", self.opener.open(found[0], no_aside))
        self.assertEqual(self.hosting.shown(), window.handle)

    def test_a_copilot_session_waits_by_its_name_or_by_its_process(self):
        window = self._asks("copilot", "plum", "copilot-permission", opening.started_key("copilot", "plum"))
        named = self.opener.with_waits([self._session("copilot")])
        self.assertEqual([(one.group, one.tab) for one in named], [(Group.WAITING, window.handle)])
        lock = self.root / ".copilot" / "session-state" / SESSION_ID / f"inuse.{window.pane_pid}.lock"
        lock.parent.mkdir(parents=True)
        lock.touch()
        without_a_name = self.opener.with_waits([self._session("copilot", SESSION_ID), self._session("copilot", "fig", id="fig")])
        self.assertEqual([(one.group, one.tab) for one in without_a_name], [(Group.WAITING, window.handle), (Group.WORKING, "")])

    def test_a_question_belongs_to_the_session_that_runs_in_the_tab_and_not_to_its_namesake(self):
        window = self._asks("copilot", "plum", "copilot-permission", opening.started_key("copilot", "plum"))
        elsewhere = self.hosting.open("fig", ["sh", "-c", "while :; do sleep 600; done", "copilot"], {})
        processes = {one.handle: one.pane_pid for one in self.hosting.windows()}
        wait_until(lambda: b"copilot" in Path(f"/proc/{processes[elsewhere]}/cmdline").read_bytes(), "the program of the second tab")
        for session, process in (("renamed", window.pane_pid), ("namesake", processes[elsewhere])):
            lock = self.root / ".copilot" / "session-state" / session / f"inuse.{process}.lock"
            lock.parent.mkdir(parents=True)
            lock.touch()
        renamed, namesake = self._session("copilot", "water", id="renamed"), self._session("copilot", id="namesake")
        for listed, wanted in (([renamed, namesake], [(Group.WAITING, window.handle, True), (Group.WORKING, "", False)]), ([namesake], [(Group.WORKING, "", False), (Group.WAITING, window.handle, True)])):
            with self.subTest(len(listed)):
                found = self.opener.with_waits(listed)
                self.assertEqual([(one.group, one.tab, one.name_of_tab_only) for one in found], wanted)

    def test_a_question_that_fits_two_sessions_marks_neither_and_has_its_own_row(self):
        window = self._asks("copilot", "plum", "copilot-permission", opening.started_key("copilot", "plum"))
        two = [self._session("copilot"), self._session("copilot", id="other")]
        found = self.opener.with_waits(two)
        self.assertEqual(found[:2], two)
        self.assertEqual([(one.group, one.tab) for one in found[2:]], [(Group.WAITING, window.handle)])

    def test_two_codex_threads_of_one_tab_are_both_left_as_they_are(self):
        window = self._asks("codex", "orchard", "codex-approval")
        two = [self._session("codex", name, id=name, pid=window.pane_pid) for name in ("plum", "fig")]
        found = self.opener.with_waits(self.opener.link_codex(two))
        self.assertEqual(found[:2], two)
        self.assertEqual([(one.group, one.tab) for one in found[2:]], [(Group.WAITING, window.handle)])

    def test_only_an_open_question_of_codex_or_copilot_changes_the_list(self):
        self._asks("codex", "orchard", "codex-empty")
        self._asks("copilot", "plum", "copilot-half-typed", opening.started_key("copilot", "plum"))
        self._asks("claude", "fig", "copilot-permission", opening.started_key("claude", "fig"))
        others = [self._session("copilot"), self._session("claude", "fig", id="fig")]
        self.assertEqual(self.opener.with_waits(others), others)
        with mock.patch.object(self.hosting, "look", side_effect=engine.EngineError("no answer")):
            self.assertEqual(self.opener.with_waits(others), others)

    def test_a_start_that_waits_for_trust_is_no_failed_start(self):
        self.opener.start("copilot", "plum", ["sh", "-c", ASKING, "copilot", str(QUESTIONS / "copilot-trust.txt")], self.workspace)
        handle = self.hosting.windows()[0].handle
        wait_until(lambda: self._shows(handle, "enter to select"), "the trust question")
        self.opener._read_windows()
        self.assertEqual(self.opener.failed_starts([]), [])
        (row,) = self.opener.with_waits([])
        self.assertEqual((row.group, row.tab), (Group.WAITING, handle))
        self.assertFalse(self.opener.failed(row))
        self.assertFalse(self.opener.way(row).failed)


class OwnView(Started):
    TEXT = "Pruned nine trees."
    NAME = "Pay the pear bill"

    def setUp(self):
        super().setUp()
        outside = {name: value for name, value in os.environ.items() if name not in privacy.MULTIPLEXER_VARIABLES}
        own = mock.patch.dict(os.environ, outside | {"XDG_CONFIG_HOME": str(self.root / "config")}, clear=True)
        own.start()
        self.addCleanup(own.stop)
        consent.config_path().parent.mkdir(parents=True)
        consent.config_path().write_text("read_sessions = true\nread_answers = false\n")
        codex = self.root / ".codex"
        for name in ("sessions", "thread-writer-locks"):
            (codex / name).mkdir(parents=True)
        records = [{"type": "session_meta", "payload": {"cwd": "/work/orchard"}}, {"type": "event_msg", "timestamp": "2030-01-01T00:00:00Z", "payload": {"type": "task_complete", "last_agent_message": self.TEXT}}]
        (codex / "sessions" / "rollout-2030-lime.jsonl").write_text("\n".join(map(json.dumps, records)))
        (codex / "session_index.jsonl").write_text(json.dumps({"id": "lime", "thread_name": self.NAME}))
        self.lock = (codex / "thread-writer-locks" / "lime.lock").open("w")
        self.addCleanup(self.lock.close)
        fcntl.flock(self.lock, fcntl.LOCK_EX)

    def test_the_cockpit_shows_the_text_of_codex_until_a_client_inside_a_multiplexer_comes_in(self):
        cockpit = self._cockpit_program()
        self._joined("outer", "outside", "-x", "140", "-y", "40")
        wait_until(lambda: self._shows(cockpit, self.TEXT), "the text of Codex")
        self._joined("second", "inside", "-x", "140", "-y", "40")
        self.assertFalse(self._shows(cockpit, self.TEXT))
        self.assertNotIn(self.TEXT, self._outer("capture-pane", "-p", "-t", "=second:").stdout)
        self._outer("kill-session", "-t", "=second")
        wait_until(lambda: self._shows(cockpit, self.TEXT), "the text of Codex again")

    def test_a_client_inside_a_multiplexer_never_sees_the_name_of_a_codex_session_that_ended(self):
        cockpit = self._cockpit_program()
        self._joined("outer", "outside", "-x", "140", "-y", "50")
        wait_until(lambda: self._shows(cockpit, self.NAME), "the name of the Codex session")
        self.lock.close()
        wait_until(lambda: self._shows(cockpit, "1 ended"), "the end of the session")
        self._press("t")
        wait_until(lambda: self._shows(cockpit, f"{self.NAME}  session ended"), "the name in the list of changes")
        self._press("e")
        wait_until(lambda: self._shows(cockpit, f"{self.NAME}  ended"), "the name in the ended list")
        self._joined("second", "inside", "-x", "140", "-y", "50")
        self.assertNotIn(self.NAME, self._outer("capture-pane", "-p", "-t", "=second:").stdout)
        wait_until(lambda: self._shows(cockpit, "-  ended"), "the ended list without the name")
        if not self._shows(cockpit, "session ended"):
            self._press("t")
        wait_until(lambda: self._shows(cockpit, "session ended"), "the list of changes")
        self.assertFalse(self._shows(cockpit, self.NAME))

    def test_the_cockpit_hides_the_text_of_codex_from_a_client_that_came_from_a_multiplexer(self):
        cockpit = self._cockpit_program()
        self._joined("outer", "inside", "-x", "140", "-y", "40")
        wait_until(lambda: self._shows(cockpit, "1 idle"), "the row of Codex")
        self.assertFalse(self._shows(cockpit, self.TEXT))

    def test_a_codex_tab_that_asks_before_its_first_message_is_among_the_waiting_sessions(self):
        cockpit = self._cockpit_program()
        self._attach_client()
        hosted = self.hosting.open("kiwi", ["sh", "-c", ASKING, "codex", str(QUESTIONS / "codex-approval.txt")], {})
        wait_until(lambda: self._shows(cockpit, "1 waiting") and self._shows(cockpit, "kiwi"), "the waiting row")
        self._press("Home")
        self._press("Enter")
        wait_until(lambda: self.hosting.shown() == hosted, "Enter to show the tab with the question")

    def _hooks_question(self, *size: str) -> engine.Handle:
        (self.workspace / "orchard" / ".git").mkdir()
        cockpit = self._cockpit_program()
        self._joined("outer", "outside", *size)
        self.hosting.open("codex", ["sh", "-c", ASKING, "codex", str(QUESTIONS / "codex-hooks.txt")], {}, "", self.workspace / "orchard")
        wait_until(lambda: self._shows(cockpit, "codex asks you"), "the waiting row")
        return cockpit

    def test_the_front_page_shows_the_words_of_a_question_of_codex(self):
        cockpit = self._hooks_question("-x", "80", "-y", "24")
        for words in ("Hooks need review", "2 hooks are new or changed.", "Hooks can run outside the sandbox after you trust them."):
            wait_until(lambda words=words: self._shows(cockpit, words), words)
        self.assertFalse(self._shows(cockpit, opening.ASKS))

    def test_the_front_page_shows_each_option_of_a_question_of_codex(self):
        cockpit = self._hooks_question("-x", "80", "-y", "24")
        for option in (r"1  Review hooks", r"2  Trust all and continue", r"3  Continue without trusting \(hooks won't run\)"):
            wait_until(lambda option=option: self._matches(cockpit, option), option)

    def test_a_question_of_codex_stands_under_the_project_of_its_tab(self):
        cockpit = self._hooks_question("-x", "140", "-y", "50")
        wait_until(lambda: self._shows(cockpit, "codex in orchard"), "the project of the tab")
        self.assertFalse(self._shows(cockpit, "codex in codex"))

    def _needs(self) -> str:
        done = subprocess.run([sys.executable, "-B", "-m", "steer_it", "needs", "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=LIMIT, check=False)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_needs_names_a_waiting_codex_tab_and_hides_its_words_folder_and_name(self):
        self._hooks_question("-x", "80", "-y", "24")
        answer = self._needs()
        asks = [row for row in json.loads(answer)["sessions"] if row["tool"] == "codex" and row["asks"] == "asks you"]
        self.assertEqual(len(asks), 1)
        for hidden in ("Hooks", "hooks", "Trust all", "orchard", self.NAME):
            self.assertNotIn(hidden, answer)

    def test_no_file_of_steer_it_holds_the_words_of_a_question_of_codex(self):
        cockpit = self._hooks_question("-x", "80", "-y", "24")
        wait_until(lambda: self._shows(cockpit, "Hooks need review"), "the words")
        self._needs()
        files = [path for path in self.root.rglob("*") if path.is_file() and not path.is_symlink()]
        self.assertTrue(any(self.state_home in path.parents for path in files))
        self.assertEqual([path.name for path in files if b"Hooks need review" in path.read_bytes() or b"Trust all" in path.read_bytes()], [])

    def test_a_hosted_codex_session_stands_under_its_folder_when_its_text_is_shown(self):
        self.lock.close()
        lock = self.root / ".codex" / "thread-writer-locks" / "lime.lock"
        program = f"import fcntl, time; held = open({str(lock)!r}, 'w'); fcntl.flock(held, fcntl.LOCK_EX); time.sleep(600)"
        cockpit = self._cockpit_program()
        self.hosting.open("kiwi", [sys.executable, "-c", program], {})
        self._joined("outer", "outside", "-x", "140", "-y", "50")
        wait_until(lambda: self._shows(cockpit, "session, in orchard"), "the folder of the hosted session")
        self._joined("second", "inside", "-x", "140", "-y", "50")
        wait_until(lambda: self._shows(cockpit, "session, in kiwi"), "the tab name in the place of the folder")
        self.assertFalse(self._shows(cockpit, "orchard"))

    def test_a_codex_tab_whose_first_question_is_answered_is_not_said_to_have_ended(self):
        cockpit = self._cockpit_program()
        self._joined("outer", "outside", "-x", "140", "-y", "50")
        wait_until(lambda: self._shows(cockpit, self.NAME), "the row of the other session")
        answered = self.root / "answered"
        program = 'cat "$1"; until test -e "$2"; do sleep 0.1; done; clear; while :; do sleep 600; done'
        hosted = self.hosting.open("kiwi", ["sh", "-c", program, "codex", str(QUESTIONS / "codex-approval.txt"), str(answered)], {})
        wait_until(lambda: self._shows(cockpit, "kiwi asks you"), "the waiting row")
        answered.touch()
        wait_until(lambda: not self._shows(cockpit, "kiwi asks you"), "the end of the question")
        self.assertIn(hosted, [window.handle for window in self.hosting.windows() if not window.ended])
        self.assertFalse(self._shows(cockpit, "1 ended"))


if __name__ == "__main__":
    unittest.main()
