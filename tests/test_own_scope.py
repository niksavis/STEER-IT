import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import doctor, engine, own_scope, session
from tests.test_engine import NO_TMUX, Folder, stop_and_wait, wait_until

HARD_WORDS = ["a b", "$HOME", "$$", "${HOME}", "%n", "", "'", '"', "--", "\\", "new\nline"]
SAYS = "import json, os, sys; print(json.dumps([sys.argv[1:], os.getpid(), 'INVOCATION_ID' in os.environ]))"
PASSES_ON = '#!/usr/bin/bash -p\nprintf "%s\\n" "$*" >>"$SEEN"\nwhile [ "$1" != -- ]; do shift; done\nshift\nINVOCATION_ID=made-up exec "$@"\n'
REFUSES = "#!/bin/sh\necho 'Failed to connect to user scope bus: No medium found' >&2\nexit 1\n"
NEVER_ANSWERS = "#!/bin/sh\nexec sleep 60\n"


def link_the_bus(runtime: Path) -> None:
    for name in ("bus", "systemd"):
        (runtime / name).symlink_to(f"/run/user/{os.getuid()}/{name}")


def real_scopes() -> bool:
    with tempfile.TemporaryDirectory() as made, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": made}):
        link_the_bus(Path(made))
        own_scope.CHECKED.clear()
        try:
            return not own_scope.why_not()
        finally:
            own_scope.CHECKED.clear()


class Programs(Folder):
    def setUp(self):
        super().setUp()
        self.seen = self.root / "seen"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.program("loginctl", "#!/bin/sh\necho yes\n")
        self.outside = self.root / "cgroup"
        self.outside.write_text("0::/user.slice/user-1.slice/session-1.scope\n")
        changed = mock.patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}", "SEEN": str(self.seen)})
        changed.start()
        self.addCleanup(changed.stop)
        own_scope.CHECKED.clear()
        self.addCleanup(own_scope.CHECKED.clear)

    def program(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def calls(self) -> list[str]:
        return self.seen.read_text().splitlines() if self.seen.exists() else []

    def ran(self, argv: list[str]) -> list:
        done = subprocess.run(argv, capture_output=True, text=True, check=True, timeout=20)
        return json.loads(done.stdout)


class OwnScopeTest(Programs):
    def test_a_tab_runs_in_a_scope_that_goes_on_when_one_process_is_ended(self):
        self.program("systemd-run", PASSES_ON)
        said, _, marked = self.ran(own_scope.start([sys.executable, "-c", SAYS, *HARD_WORDS]))
        self.assertEqual((said, marked), (HARD_WORDS, False))
        self.assertEqual(len(self.calls()), 3 + HARD_WORDS[-1].count("\n"))
        for call in self.calls()[:3]:
            self.assertTrue(call.startswith("--user --scope --quiet --collect --expand-environment=no -p OOMPolicy=continue -- "), call)

    def test_the_check_runs_once_for_each_start_of_steer_it(self):
        self.program("systemd-run", PASSES_ON)
        for _ in range(3):
            own_scope.start(["true"])
        self.assertEqual(len(self.calls()), 1)

    def test_without_systemd_everything_starts_as_before(self):
        self.program("systemd-run", REFUSES)
        self.assertEqual(own_scope.start(["claude", "$HOME"]), ["claude", "$HOME"])
        for absent in ("bash", "systemd-run"):
            with self.subTest(absent=absent), mock.patch.dict(os.environ, {"PATH": str(self.bin)}):
                own_scope.CHECKED.clear()
                self.assertEqual(own_scope.start(["claude", "$HOME"]), ["claude", "$HOME"])
                self.assertEqual(own_scope.why_not(), f"{absent} is not on PATH")
                (self.bin / "systemd-run").unlink(missing_ok=True)

    def test_a_failed_check_is_repeated_after_a_minute(self):
        self.program("systemd-run", REFUSES)
        self.assertEqual(own_scope.start(["claude"]), ["claude"])
        self.program("systemd-run", PASSES_ON)
        self.assertEqual(own_scope.start(["claude"]), ["claude"])
        with mock.patch.object(own_scope, "AGAIN", 0):
            self.assertNotEqual(own_scope.start(["claude"]), ["claude"])

    def test_nothing_moves_to_a_place_that_a_logout_ends(self):
        self.program("systemd-run", PASSES_ON)
        with mock.patch.object(own_scope, "CGROUP", str(self.outside)):
            words = own_scope.start([sys.executable, "-c", SAYS])
            self.assertEqual(self.ran(words)[0], [])
            self.assertEqual(len(self.calls()), 3)
            self.program("loginctl", "#!/bin/sh\necho no\n")
            self.ran(words)
            self.assertEqual(len(self.calls()), 3)
            own_scope.CHECKED.clear()
            self.assertEqual(own_scope.start(["claude"]), ["claude"])
            self.assertIn("did not say that lingering is on", own_scope.told()[0])
            own_scope.CHECKED.clear()
            self.outside.write_text(f"0::/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/app.slice/x.scope\n")
            self.assertNotEqual(own_scope.start(["claude"]), ["claude"])

    def test_a_program_gets_each_variable(self):
        self.program("systemd-run", PASSES_ON)
        given = {"BASH_FUNC_plum%%": "() {  echo plum\n}", "A-B": "1", "a.b": "2", "BASH_ENV": str(self.root / "absent")}
        with mock.patch.dict(os.environ, given):
            got = self.ran(own_scope.start([sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"]))
        self.assertEqual({name: got.get(name) for name in given}, given)

    def test_the_engine_starts_a_tab_through_the_scope(self):
        self.program("systemd-run", PASSES_ON)
        hosting = engine.TmuxEngine(engine.folder())
        try:
            self.assertIsNotNone(hosting.version())
        except (engine.EngineError, OSError):
            self.skipTest(NO_TMUX)
        hosting.start(["sleep", "600"])
        self.addCleanup(stop_and_wait, hosting, self.root)
        hosting.open("plum", ["sleep", "601"], {}, place=self.root)
        wait_until(lambda: any(call.endswith(" sleep 601") for call in self.calls()), "the start through the scope")

    def test_a_systemd_that_does_not_answer_holds_no_tab(self):
        self.program("systemd-run", NEVER_ANSWERS)
        with mock.patch.object(own_scope, "SECONDS", 0.2):
            before = time.monotonic()
            self.assertEqual(own_scope.start(["claude"]), ["claude"])
        self.assertLess(time.monotonic() - before, 5)
        self.assertIn("gave no answer", own_scope.why_not())

    def test_a_tab_whose_own_check_fails_starts_as_before(self):
        self.program("systemd-run", PASSES_ON)
        words = own_scope.start([sys.executable, "-c", SAYS, *HARD_WORDS])
        for text in (REFUSES, NEVER_ANSWERS):
            with self.subTest(text=text):
                self.program("systemd-run", text)
                self.assertEqual(self.ran(words)[0], HARD_WORDS)

    def test_doctor_says_which_way_is_used_and_why(self):
        self.program("systemd-run", PASSES_ON)
        self.assertEqual(own_scope.told(), [own_scope.APART])
        own_scope.CHECKED.clear()
        self.program("systemd-run", REFUSES)
        [line] = own_scope.told()
        self.assertIn("because this check failed: Failed to connect to user scope bus: No medium found. When", line)
        with mock.patch.object(doctor, "_passkeys", return_value=[]), contextlib.redirect_stdout(io.StringIO()) as printed:
            doctor.run([str(self.root)])
        self.assertIn(line, printed.getvalue().splitlines())

    def test_a_background_start_uses_a_scope_and_keeps_its_errors(self):
        self.program("systemd-run", PASSES_ON)
        self.program("claude", '#!/bin/sh\necho "claude $*" >>"$SEEN"\n')
        session.run_tool("claude", "--bg", "$HOME")
        self.assertEqual([call.rpartition(" -- ")[2] for call in self.calls()], ["true", "true", "env -u INVOCATION_ID claude --bg $HOME", "claude --bg $HOME"])
        self.program("systemd-run", REFUSES)
        session.run_tool("claude", "--bg", "again")
        self.assertEqual(self.calls()[4:], ["claude --bg again"])
        self.program("systemd-run", PASSES_ON)
        self.program("claude", "#!/bin/sh\necho 'claude says no' >&2\nexit 3\n")
        with self.assertRaisesRegex(session.SourceError, "^claude says no$"):
            session.run_tool("claude", "--bg")
        self.program("claude", "#!/bin/sh\nexit 3\n")
        with self.assertRaisesRegex(session.SourceError, "^claude --bg failed.$"):
            session.run_tool("claude", "--bg")
        (self.bin / "claude").unlink()
        for name in ("bash", "env", "timeout"):
            (self.bin / name).symlink_to(shutil.which(name))
        with mock.patch.dict(os.environ, {"PATH": str(self.bin)}), self.assertRaisesRegex(session.SourceError, "^claude is not on PATH. Install it or add it to PATH.$"):
            session.run_tool("claude", "--bg")

    def test_another_tool_call_uses_no_scope(self):
        self.program("systemd-run", PASSES_ON)
        self.program("claude", "#!/bin/sh\n")
        session.run_tool("claude", "stop")
        self.assertEqual(self.calls(), [])


@unittest.skipUnless(real_scopes(), "systemd starts no scope here")
class RealScopeTest(Folder):
    def setUp(self):
        super().setUp()
        link_the_bus(self.runtime)
        own_scope.CHECKED.clear()
        self.addCleanup(own_scope.CHECKED.clear)
        self.hosting = engine.TmuxEngine(engine.folder())
        try:
            self.assertIsNotNone(self.hosting.version())
        except (engine.EngineError, OSError):
            self.skipTest(NO_TMUX)
        self.hosting.start(["sleep", "600"])
        self.addCleanup(stop_and_wait, self.hosting, self.root)

    def opened(self, *argv: str) -> engine.Handle:
        return self.hosting.open("plum", [*argv], {}, place=self.root)

    def asked(self, handle: engine.Handle, words: str) -> str:
        return self.hosting.tmux("display-message", "-p", "-t", handle, words).stdout.strip()

    def scope(self, pid: str) -> str:
        return Path(f"/proc/{pid}/cgroup").read_text().strip().rpartition("/")[2]

    def shown(self, scope: str, name: str) -> str:
        return subprocess.run(["systemctl", "--user", "show", "-P", name, scope], capture_output=True, text=True, check=True, timeout=10).stdout.strip()

    def wait_for_program(self, handle: engine.Handle, name: str) -> str:
        wait_until(lambda: self.asked(handle, "#{pane_current_command}") == name, f"{name} in the tab")
        return self.asked(handle, "#{pane_pid}")

    def test_each_tab_has_its_own_scope_and_none_stays_behind(self):
        handles = [self.opened("sleep", "600"), self.opened("sleep", "601")]
        pids = [self.wait_for_program(handle, "sleep") for handle in handles]
        scopes = [self.scope(pid) for pid in pids]
        self.assertEqual(len({*scopes, self.scope(str(self.hosting.server()))}), 3)
        self.assertEqual([self.shown(scope, "OOMPolicy") for scope in scopes], ["continue"] * 2)
        for handle in handles:
            self.hosting.close(handle)
        wait_until(lambda: all(self.shown(scope, "LoadState") == "not-found" for scope in scopes), "the scopes to go")

    def test_the_end_of_a_tab_keeps_its_exit_code(self):
        handle = self.opened("sh", "-c", "exit 7")
        wait_until(lambda: self.asked(handle, "#{pane_dead}") == "1", "the end of the tab")
        self.assertEqual(self.asked(handle, "#{pane_dead_status}"), "7")

    def test_ctrl_c_and_job_control_work_in_a_tab(self):
        handle = self.opened("bash", "--norc", "--noprofile", "-i")
        self.wait_for_program(handle, "bash")
        pane = self.asked(handle, "#{pane_id}")
        self.hosting.type_command(pane, ["sleep", "600"])
        self.wait_for_program(handle, "sleep")
        self.hosting.tmux("send-keys", "-t", pane, "C-z")
        self.wait_for_program(handle, "bash")
        self.hosting.type_command(pane, ["fg"])
        self.wait_for_program(handle, "sleep")
        self.hosting.interrupt(pane)
        self.wait_for_program(handle, "bash")

    def test_a_closed_terminal_ends_no_tab(self):
        handle = self.opened("sleep", "600")
        pid = self.wait_for_program(handle, "sleep")
        ours, theirs = os.openpty()
        shown = subprocess.Popen(
            [sys.executable, "-c", "import sys; from pathlib import Path; from steer_it import engine; engine.TmuxEngine(Path(sys.argv[1])).attach()", str(engine.folder())],
            stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True, env={**os.environ, "TERM": "xterm", "PYTHONPATH": os.pathsep.join(sys.path)},
        )
        os.close(theirs)
        wait_until(lambda: self.hosting.tmux("list-clients").stdout, "the terminal")
        os.close(ours)
        shown.wait(timeout=20)
        self.assertEqual(self.hosting.tmux("list-clients").stdout, "")
        self.assertEqual((self.asked(handle, "#{pane_pid} #{pane_dead}"), Path(f"/proc/{pid}/comm").read_text()), (f"{pid} 0", "sleep\n"))
