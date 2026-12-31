import contextlib
import io
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from steer_it import cli, engine, home, privacy, tracker, version

NO_TMUX = "tmux is not on PATH"
COCKPIT_LINE = "COCKPIT-LINE-7f3a"
LIMIT = 15
ATTACH = "import sys; from pathlib import Path; from steer_it import engine\ntry: sys.exit(engine.TmuxEngine(Path(sys.argv[1])).attach(sys.argv[2] == 'outside'))\nexcept engine.EngineError as error: print('REFUSED', error, flush=True); import time; time.sleep(600)"


def wait_until(check, what: str):
    deadline = time.monotonic() + LIMIT
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError(f"waited {LIMIT} s for {what}")


def _left_behind(sessions: set[int], root: bytes) -> set[int]:
    found = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            fields = (entry / "stat").read_bytes().rsplit(b")", 1)[1].split()
            if fields[0] == b"Z":
                continue
            if int(fields[3]) in sessions or root in (entry / "environ").read_bytes():
                found.add(int(entry.name))
        except OSError:
            continue
    return found


def stop_and_wait(hosting: engine.TmuxEngine, root: Path) -> None:
    listed = hosting.tmux("list-panes", "-a", "-F", "#{pane_pid}").stdout.split()
    sessions = {int(pid) for pid in listed if pid.isdigit()}
    hosting.stop()
    deadline = time.monotonic() + LIMIT
    while left := _left_behind(sessions, os.fsencode(root)):
        if time.monotonic() > deadline:
            raise AssertionError(f"processes {sorted(left)} still run {LIMIT} s after the engine stopped")
        time.sleep(0.05)


class Folder(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory(prefix="eng-")
        self.addCleanup(made.cleanup)
        self.root = Path(made.name).resolve()
        self.runtime = self.root / "run"
        self.runtime.mkdir(mode=0o700)
        self.tmux_folder = self.root / "tmux"
        self.tmux_folder.mkdir(mode=0o700)
        environment = mock.patch.dict(
            os.environ,
            {"XDG_RUNTIME_DIR": str(self.runtime), "XDG_STATE_HOME": str(self.root / "state"), "TMUX_TMPDIR": str(self.tmux_folder), "TMUX": "/not/the/engine,1,0", "TMUX_PANE": "%99"},
        )
        environment.start()
        self.addCleanup(environment.stop)
        for name in tracker.AGENTS:
            os.environ.pop(name, None)

    def _stop_and_wait(self) -> None:
        stop_and_wait(self.hosting, self.root)


class LeftBehind(Folder):
    def test_a_process_whose_name_is_no_text_is_read_like_each_other(self):
        program = os.fsencode(self.root) + b"/a\xff"
        os.symlink(sys.executable, program)
        with subprocess.Popen([program, "-c", "input()"], stdin=subprocess.PIPE, env=os.environ | {"PLACE": str(self.root)}) as child:
            wait_until(lambda: os.fsencode(self.root) in Path(f"/proc/{child.pid}/environ").read_bytes(), "the environment of the process")
            self.assertIn(b"(a\xff)", Path(f"/proc/{child.pid}/stat").read_bytes())
            self.assertEqual(_left_behind(set(), os.fsencode(self.root)), {child.pid})


class Recorded:
    def __init__(self):
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, argv: list[str], env: dict[str, str], **_options) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, env))
        args = argv[5:]
        if args[0] == "has-session":
            return subprocess.CompletedProcess(argv, 1, "", "")
        if args[0] in ("show-options",):
            return subprocess.CompletedProcess(argv, 0, "@0\n", "")
        if args[0] == "new-window":
            return subprocess.CompletedProcess(argv, 0, "@1 %1\n", "")
        if args[0] == "display-message":
            return subprocess.CompletedProcess(argv, 0, "@1\n", "")
        if args[0] == "list-windows":
            return subprocess.CompletedProcess(argv, 0, "@0\t0\t\t\t\t101\tcockpit\n@1\t0\t\t\t\t102\tone\n", "")
        if args[0] == "-V":
            return subprocess.CompletedProcess(argv, 0, "tmux 3.6\n", "")
        return subprocess.CompletedProcess(argv, 0, "@0\n", "")


class Runner(Folder):
    def test_every_engine_call_names_its_own_socket_and_config_and_drops_tmux(self):
        recorded = Recorded()
        hosting = engine.TmuxEngine(engine.folder(), run=recorded)
        hosting.version()
        hosting.start(["cockpit"])
        handle = hosting.open("one", ["program"], {"NAME": "value"})
        hosting.show(handle)
        hosting.show_cockpit()
        hosting.shown()
        hosting.windows()
        list(hosting.events())
        hosting.close(handle)
        hosting.detach()
        hosting.attach()
        hosting.stop()
        verbs = {argv[5] for argv, _ in recorded.calls}
        self.assertTrue({"-V", "new-session", "new-window", "attach-session", "detach-client", "kill-server", "kill-window"} <= verbs)
        for argv, env in recorded.calls:
            with self.subTest(argv=argv):
                self.assertEqual(argv[:5], ["tmux", "-S", str(hosting.socket), "-f", str(hosting.config)])
                self.assertNotIn("-L", argv)
                self.assertNotIn("TMUX", env)
                self.assertNotIn("TMUX_PANE", env)
                self.assertEqual(env["XDG_RUNTIME_DIR"], str(self.runtime))

    def test_a_hosted_program_starts_behind_the_launcher_that_removes_tmux(self):
        recorded = Recorded()
        engine.TmuxEngine(engine.folder(), run=recorded).open("one", ["program", "--flag"], {})
        argv = next(argv for argv, _ in recorded.calls if argv[5] == "new-window")
        self.assertEqual(argv[argv.index("--") + 1 :], ["env", "-u", "TMUX", "-u", "TMUX_PANE", "program", "--flag"])

    def test_only_a_client_that_started_outside_a_multiplexer_carries_the_mark(self):
        for outside in (True, False):
            with self.subTest(outside=outside), mock.patch.dict(os.environ, {engine.OUTSIDE: "1"}):
                recorded = Recorded()
                engine.TmuxEngine(engine.folder(), run=recorded).attach(outside)
                argv, env = recorded.calls[-1]
                self.assertEqual((argv[5], env.get(engine.OUTSIDE)), ("attach-session", "1" if outside else None))

    def test_the_version_is_read_from_each_tmux_release_name(self):
        for text, version in (("tmux 3.2", (3, 2)), ("tmux 3.2a", (3, 2)), ("tmux 3.1c", (3, 1)), ("tmux next-3.4", (3, 4)), ("tmux master", None)):
            with self.subTest(text=text):
                self.assertEqual(engine.parse_version(text), version)

    def test_a_new_engine_folder_is_made_private_and_a_link_is_refused(self):
        place = engine.folder()
        hosting = engine.TmuxEngine(place, run=Recorded())
        hosting.start(["cockpit"])
        for folder in (place, place.parent):
            with self.subTest(folder=folder):
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertTrue(place.is_relative_to(self.runtime))
        other = self.root / "other"
        other.mkdir()
        linked = self.root / "linked"
        linked.symlink_to(other)
        with self.assertRaises(engine.EngineError):
            engine.TmuxEngine(linked / "host", run=Recorded()).start(["cockpit"])


    def test_an_engine_folder_of_this_user_with_another_mode_is_refused_and_kept(self):
        place = engine.folder()
        place.parent.mkdir(mode=0o700)
        place.parent.chmod(0o755)
        kept = place.parent / "kept"
        kept.write_text("mine")
        with self.assertRaises(engine.EngineError) as refused:
            engine.TmuxEngine(place, run=Recorded()).start(["cockpit"])
        self.assertIn(str(place.parent), str(refused.exception))
        self.assertIn("chmod 700", str(refused.exception))
        self.assertEqual(stat.S_IMODE(place.parent.stat().st_mode), 0o755)
        self.assertEqual(kept.read_text(), "mine")
        self.assertFalse(place.exists())


class Host(Folder):
    def setUp(self):
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("env", "sh"):
            (self.bin / name).symlink_to(shutil.which(name) or f"/usr/bin/{name}")
        path = mock.patch.dict(os.environ, {"PATH": str(self.bin)})
        path.start()
        self.addCleanup(path.stop)

    def _host(self) -> mock.MagicMock:
        with mock.patch.object(home, "run", return_value=0) as cockpit, mock.patch.object(engine.TmuxEngine, "attach") as attach:
            self.assertEqual(home.host(), 0)
        attach.assert_not_called()
        self.assertFalse(engine.folder().exists())
        return cockpit

    def test_without_tmux_the_cockpit_runs_as_before_and_says_once_which_tmux_to_install(self):
        cockpit = self._host()
        cockpit.assert_called_once()
        note = cockpit.call_args.args[0]
        self.assertIn(NO_TMUX, note)
        self.assertEqual(note.count("Install tmux 3.2 or later"), 1)

    def test_an_agent_session_neither_starts_nor_opens_the_shared_cockpit(self):
        self._tmux_3_2()
        for name in tracker.AGENTS:
            for typed, told in (([], ""), (["--host"], home.FOR_AN_AGENT)):
                with self.subTest(name=name, typed=typed), mock.patch.dict(os.environ, {name: "1"}), mock.patch.object(sys, "argv", ["steer", *typed]), mock.patch.object(engine.TmuxEngine, "start") as start:
                    self.assertEqual(self._host().call_args.args, (told,))
                    start.assert_not_called()
        self.assertLessEqual(len(home.FOR_AN_AGENT), 78)

    def test_the_shared_cockpit_gets_no_variable_of_an_agent(self):
        self._tmux_3_2()
        with (
            mock.patch.object(home, "run", return_value=0),
            mock.patch.object(engine.TmuxEngine, "attach") as attach,
            mock.patch.object(engine.TmuxEngine, "start", side_effect=engine.EngineError("stop here")) as start,
        ):
            self.assertEqual(home.host(), 0)
        attach.assert_not_called()
        self.assertEqual([(left.name, stat.S_IMODE(left.lstat().st_mode)) for left in engine.folder().iterdir()], [("turn", 0o600)])
        given = {name: "1" for name in tracker.AGENTS} | {"PATH": os.environ["PATH"]}
        words = start.call_args.args[0]
        seen = subprocess.run([*words[: words.index(sys.executable)], sys.executable, "-c", "import os; print(*os.environ)"], env=given, capture_output=True, text=True, check=True, timeout=engine.WAIT).stdout.split()
        self.assertIn(engine.MARK, seen)
        self.assertEqual([name for name in tracker.AGENTS if name in seen], [])

    def test_the_install_line_fits_one_line_of_an_80_column_cockpit(self):
        for answer in ("", "tmux 3.1c", "tmux master"):
            with self.subTest(answer=answer):
                fake = self.bin / "tmux"
                fake.unlink(missing_ok=True)
                if answer:
                    fake.write_text(f"#!/bin/sh\necho '{answer}'\n")
                    fake.chmod(0o755)
                note = self._host().call_args.args[0]
                self.assertTrue(note.startswith("Install tmux 3.2 or later"))
                self.assertLessEqual(len(note), 78)

    def test_a_tmux_that_does_not_answer_runs_the_cockpit_and_says_so(self):
        self._tmux_3_2()
        with mock.patch.object(home, "run", return_value=0) as cockpit, mock.patch.object(engine.TmuxEngine, "start", side_effect=subprocess.TimeoutExpired(["tmux"], engine.WAIT)):
            self.assertEqual(home.host(), 0)
        self.assertTrue(cockpit.call_args.args[0].startswith("the cockpit runs without tabs: "))

    def test_with_tmux_older_than_3_2_the_cockpit_runs_as_before_and_names_the_version(self):
        fake = self.bin / "tmux"
        fake.write_text("#!/bin/sh\necho 'tmux 3.1c'\n")
        fake.chmod(0o755)
        cockpit = self._host()
        cockpit.assert_called_once()
        note = cockpit.call_args.args[0]
        self.assertIn("tmux 3.1 is on PATH", note)
        self.assertEqual(note.count("Install tmux 3.2 or later"), 1)

    def _tmux_3_2(self) -> None:
        fake = self.bin / "tmux"
        fake.write_text("#!/bin/sh\necho 'tmux 3.2'\n")
        fake.chmod(0o755)

    def test_with_tmux_3_2_the_engine_starts_this_program_as_the_cockpit_and_attaches(self):
        self._tmux_3_2()
        with (
            mock.patch.object(home, "run") as cockpit,
            mock.patch.object(engine.TmuxEngine, "start") as start,
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0) as attach,
            mock.patch.object(engine.TmuxEngine, "running", return_value=True),
            mock.patch.object(engine.TmuxEngine, "cockpit_alive", return_value=True),
        ):
            self.assertEqual(home.host(), 0)
        cockpit.assert_not_called()
        socket = engine.folder() / "engine"
        start.assert_called_once_with(["env", *(word for name in tracker.AGENTS for word in ("-u", name)), f"{engine.MARK}={socket}", sys.executable, "-P", "-m", "steer_it"], version.number() or "")
        attach.assert_called_once()

    def test_an_attach_that_ends_because_the_cockpit_stopped_says_how_to_start_it_again(self):
        self._tmux_3_2()
        said = io.StringIO()
        with (
            mock.patch.object(engine.TmuxEngine, "start"),
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0),
            mock.patch.object(engine.TmuxEngine, "running", return_value=True),
            mock.patch.object(engine.TmuxEngine, "cockpit_alive", return_value=False),
            mock.patch.object(engine.TmuxEngine, "cockpit_tail", return_value=[]),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(home.host(), 1)
        self.assertEqual(said.getvalue().strip(), home.COCKPIT_STOPPED.format(command="steer"))

    def test_a_stopped_cockpit_shows_its_last_lines(self):
        self._tmux_3_2()
        said = io.StringIO()
        with (
            mock.patch.object(engine.TmuxEngine, "start"),
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0),
            mock.patch.object(engine.TmuxEngine, "running", return_value=True),
            mock.patch.object(engine.TmuxEngine, "cockpit_alive", return_value=False),
            mock.patch.object(engine.TmuxEngine, "cockpit_tail", return_value=["Traceback", "ValueError: boom"]),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(home.host(), 1)
        self.assertEqual(said.getvalue().splitlines(), [home.COCKPIT_STOPPED.format(command="steer"), "Traceback", "ValueError: boom"])

    def test_an_attach_that_ends_with_the_engine_is_not_a_detach(self):
        self._tmux_3_2()
        said = io.StringIO()
        with (
            mock.patch.object(engine.TmuxEngine, "start"),
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0),
            mock.patch.object(engine.TmuxEngine, "running", return_value=False),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(home.host(), 1)
        self.assertEqual(said.getvalue().strip(), home.ENDED.format(command="steer"))

    def test_steer_in_a_terminal_opens_with_tabs_and_plain_without_the_engine(self):
        terminal = mock.Mock(isatty=mock.Mock(return_value=True))
        for typed, codes in (([], (7, [1, 0])), (["--host"], (7, [1, 0])), (["--plain"], (8, [0, 1]))):
            with (
                self.subTest(typed),
                mock.patch.object(sys, "argv", ["steer", *typed]),
                mock.patch.object(sys, "stdin", terminal),
                mock.patch.object(sys, "stdout", terminal),
                mock.patch.object(home, "host", return_value=7) as host,
                mock.patch.object(home, "run", return_value=8) as run,
            ):
                self.assertEqual((cli.main(), [host.call_count, run.call_count]), codes)

    def test_q_in_the_hosted_cockpit_detaches_and_the_cockpit_keeps_running(self):
        with (
            mock.patch.dict(os.environ, {engine.MARK: str(engine.folder() / "engine")}),
            mock.patch.object(home, "_enter_workspace", return_value=""),
            mock.patch.object(home, "_start_server", return_value=""),
            mock.patch.object(home.watch, "run", side_effect=[0, 0, 2]) as cockpit,
            mock.patch.object(engine.TmuxEngine, "detach") as detach,
        ):
            self.assertEqual(home.run(), 2)
        self.assertEqual(cockpit.call_count, 3)
        self.assertEqual(detach.call_count, 2)


@unittest.skipUnless(shutil.which("tmux"), "tmux is not on PATH, so no throwaway tmux engine can start")
class Hosting(Folder):
    def setUp(self):
        super().setUp()
        self.awake = threading.Event()
        clock = mock.patch.object(engine, "time", SimpleNamespace(monotonic=time.monotonic, sleep=self.awake.wait))
        clock.start()
        self.addCleanup(clock.stop)
        self.hosting = engine.TmuxEngine(engine.folder())
        self.addCleanup(self._stop_and_wait)
        self.addCleanup(self._let_the_keys_go)
        self.outer = self.root / "outer"
        self.addCleanup(self._outer, "kill-server")

    def _let_the_keys_go(self) -> None:
        self.hosting.holds += 1
        self.awake.set()
        wait_until(lambda: not any(engine.TmuxEngine._release_keys.__name__ in thread.name for thread in threading.enumerate()), "each key release to end")

    def _engine(self, *args: str) -> str:
        return self.hosting.tmux(*args).stdout.strip()

    @contextlib.contextmanager
    def _states_when_it_fails(self, ended: list[engine.Ended]):
        try:
            yield
        except Exception as error:
            error.add_note(f"ends that the test read: {ended}")
            readings = {
                "@panes": lambda: self._engine("show-options", "-gqv", "@panes"),
                "@ended": lambda: self._engine("show-options", "-gqv", "@ended"),
                "panes": lambda: self._engine("list-panes", "-a", "-F", "#{window_id} #{pane_id} dead=#{pane_dead} code=#{pane_dead_status} signal=#{pane_dead_signal}"),
                "windows": self.hosting.windows,
            }
            for name, read in readings.items():
                try:
                    error.add_note(f"{name}: {read()!r}")
                except Exception as unread:
                    error.add_note(f"{name}: not read, {unread!r}")
            raise

    def _outer(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["tmux", "-S", str(self.outer), "-f", os.devnull, *args], env=engine.bare_environment(), capture_output=True, text=True, timeout=engine.WAIT, check=False)

    def _cockpit(self, program: str = f"echo {COCKPIT_LINE}; exec sleep 600") -> engine.Handle:
        self.hosting.told_crash(self.hosting.crash()[0])
        self.hosting.start(["sh", "-c", program])
        return engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))

    def _attach_client(self) -> None:
        argv = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "-f", str(self.hosting.config), "attach-session", "-t", "=steer-it"]
        self.assertEqual(self._outer("new-session", "-d", "-s", "outer", "-x", "100", "-y", "30", "--", *argv).returncode, 0)
        wait_until(lambda: self._engine("list-clients", "-F", "#{client_name}"), "the client to attach")

    def _released(self) -> None:
        wait_until(lambda: self._engine("list-clients", "-F", "#{client_key_table}") == "root", "the session to take every key")

    def _press(self, *keys: str) -> None:
        self.assertEqual(self._outer("send-keys", "-t", "outer", *keys).returncode, 0)

    def _hosted(self, name: str, program: str) -> engine.Handle:
        return self.hosting.open(name, ["sh", "-c", program, name, str(self.root)], {})

    def _client(self, name: str, place: str, size: tuple[str, ...] = ("-x", "100", "-y", "30")) -> None:
        source = str(Path(engine.__file__).resolve().parents[1])
        argv = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", f"PYTHONPATH={source}", sys.executable, "-B", "-c", ATTACH, str(self.hosting.folder), place]
        self.assertEqual(self._outer("new-session", "-d", "-s", name, *size, "--", *argv).returncode, 0)

    def _clients(self) -> int:
        return len(self._engine("list-clients", "-F", "#{client_pid}").splitlines())

    def _joined(self, name: str, place: str, *size: str) -> None:
        before = self._clients()
        self._client(name, place, size or ("-x", "100", "-y", "30"))
        wait_until(lambda: self._clients() == before + 1, f"the client {name}")


class Live(Hosting):
    def test_a_variable_that_the_engine_does_not_pass_on_is_not_given(self):
        self.hosting.start(["sleep", "60"])
        self._engine("set-environment", "-g", "GIVEN", "a=b")
        self._engine("set-environment", "-g", "-r", "REMOVED")
        self.assertEqual([self.hosting.given(name) for name in ("GIVEN", "REMOVED", "UNKNOWN")], ["a=b", "", ""])

    def test_the_engine_socket_sits_in_a_private_folder_under_the_runtime_folder(self):
        self._cockpit()
        self.assertTrue(stat.S_ISSOCK(self.hosting.socket.stat().st_mode))
        self.assertTrue(self.hosting.socket.is_relative_to(self.runtime))
        for folder in (self.hosting.socket.parent, self.hosting.socket.parent.parent):
            with self.subTest(folder=folder):
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_steer_typed_in_a_tab_shows_the_cockpit_and_opens_no_second_one_in_it(self):
        self._cockpit()
        handle = self._hosted("one", "exec sleep 600")
        self.hosting.show(handle)
        [window] = self.hosting.windows()
        said = io.StringIO()
        with (
            mock.patch.object(home.lifecycle, "ancestors", return_value=[window.pane_pid, 1]),
            mock.patch.object(home, "run") as cockpit,
            mock.patch.object(engine.TmuxEngine, "attach") as attach,
            contextlib.redirect_stdout(said),
        ):
            self.assertEqual(home.host(), 0)
        cockpit.assert_not_called()
        attach.assert_not_called()
        self.assertNotEqual(self.hosting.shown(), handle)
        self.assertIn("F12", said.getvalue())

    def test_the_engine_owns_no_key_but_f6_f7_f8_f12_alt_and_a_number_the_tab_keys_the_click_and_the_wheel(self):
        self._cockpit()
        root = sorted(line.split()[3] for line in self._engine("list-keys", "-T", "root").splitlines())
        self.assertEqual(root, ["DoubleClick1Pane", "DoubleClick1Status", "F10", "F12", "F6", "F7", "F8", "F9", "M-0", "M-1", "M-2", "M-3", "M-4", "MouseDown1Pane", "MouseDown1Status", "MouseUp1Pane", "SecondClick1Pane", "TripleClick1Pane", "TripleClick1Status", "WheelDownPane", "WheelUpPane"])
        self.assertEqual(self._engine("show-options", "-gv", "prefix"), "None")
        self.assertEqual(self._engine("show-options", "-gv", "prefix2"), "None")
        for table in ("prefix", "copy-mode"):
            with self.subTest(table=table):
                self.assertEqual(self._engine("list-keys", "-T", table), "")
        earlier = sorted(line.split()[3] for line in self._engine("list-keys", "-T", "copy-mode-vi").splitlines())
        self.assertEqual(earlier, ["C-c", "Down", "End", "Enter", "Escape", "Home", "Left", "NPage", "PPage", "Right", "Space", "Up"])

    def test_a_second_start_reuses_the_engine_and_its_one_cockpit(self):
        first = self._cockpit()
        second = self._cockpit()
        self.assertEqual(first, second)
        self.assertEqual(self._engine("list-windows", "-t", "=steer-it", "-F", "#{window_id}").splitlines(), [first])

    def test_f12_shows_the_cockpit_and_returns_and_the_key_never_reaches_the_program(self):
        self._cockpit()
        keys = self.root / "keys"
        hosted = self._hosted("typing", 'cat -v > "$1/keys"')
        self._attach_client()
        self.hosting.show(hosted)
        wait_until(lambda: self.hosting.shown() == hosted, "the hosted window to show")
        self._released()
        self._press("a")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() == hosted, "F12 to return to the hosted window")
        self._press("b", "Enter")
        wait_until(lambda: keys.exists() and keys.read_text().endswith("\n"), "the program to read the line")
        self.assertEqual(keys.read_text(), "ab\n")

    def test_f12_in_the_cockpit_without_a_last_window_stays_and_says_nothing(self):
        self._cockpit()
        self._attach_client()
        self._press("F12")
        time.sleep(0.5)
        self.assertIsNone(self.hosting.shown())
        self.assertNotIn("last window", self._outer("capture-pane", "-p", "-t", "outer").stdout.lower())

    def test_f12_follows_the_cockpit_by_its_id_after_its_window_was_killed_and_another_window_took_index_0(self):
        first = self._cockpit()
        hosted = self._hosted("first", "exec sleep 600")
        self.assertEqual(self.hosting.tmux("kill-window", "-t", first).returncode, 0)
        taker = self._hosted("taker", "exec sleep 600")
        self.assertEqual(self._engine("display-message", "-p", "-t", "=steer-it:0", "#{window_id}"), hosted)
        self._attach_client()
        self.hosting.show(hosted)
        wait_until(lambda: self.hosting.shown() == hosted, "the hosted window to show")
        self._press("F12")
        time.sleep(0.5)
        self.assertEqual(self._engine("display-message", "-p", "-t", "=steer-it:", "#{window_id}"), hosted)
        revived = self._cockpit()
        self.assertNotEqual(revived, first)
        self.assertIsNone(self.hosting.shown())
        self._press("F12")
        wait_until(lambda: self.hosting.shown() == hosted, "F12 to return to the hosted window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the started cockpit")
        wait_until(lambda: COCKPIT_LINE in self._engine("capture-pane", "-p", "-t", revived), "the cockpit line")

    def test_a_key_moves_the_time_of_the_last_key_and_the_output_of_a_session_does_not(self):
        self.hosting.start(["sleep", "600"], "0")
        tab = self._hosted("fig", 'while sleep 0.2; do printf "pear "; done')
        self._attach_client()
        self.hosting.show(tab)
        time.sleep(1.2)
        before = self.hosting.last_key()
        time.sleep(2.2)
        self.assertEqual((self.hosting.last_key(), "pear" in self._engine("capture-pane", "-p", "-t", tab)), (before, True))
        self._press("x")
        wait_until(lambda: self.hosting.last_key() > before, "the key to count")
        self.assertAlmostEqual(self.hosting.last_key(), time.time(), delta=3)

    def test_a_cockpit_that_dies_with_a_client_attached_lets_the_client_go(self):
        stop = self.root / "stop"
        cockpit = self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done; exit 1')
        self._attach_client()
        self.assertTrue(self.hosting.cockpit_alive())
        stop.touch()
        wait_until(lambda: not self._engine("list-clients", "-F", "#{client_name}"), "the client to be let go")
        self.assertFalse(self.hosting.cockpit_alive())
        self.assertTrue(self.hosting.running())
        self.assertEqual(self._cockpit(), cockpit)
        self.assertTrue(self.hosting.cockpit_alive())

    def _dead_cockpit(self) -> engine.Handle:
        stop = self.root / "stop"
        cockpit = self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done; exit 1')
        stop.touch()
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the cockpit to die")
        return cockpit

    def test_a_cockpit_that_died_with_no_client_starts_again_and_takes_keys(self):
        cockpit = self._dead_cockpit()
        keys = self.root / "keys"
        detach = f'tmux -S "{self.hosting.socket}" -f "{self.hosting.config}" detach-client -s =steer-it'
        restarted = f'stty raw -echo; key=$(dd bs=1 count=1 2>/dev/null); printf %s "$key" > "{keys}"; [ "$key" = q ] && {detach}; exec sleep 600'
        self.assertEqual(self._cockpit(restarted), cockpit)
        self._attach_client()
        self._press("q")
        wait_until(lambda: keys.exists() and keys.read_text() == "q", "the key to reach the restarted cockpit")
        wait_until(lambda: not self._engine("list-clients", "-F", "#{client_name}"), "q to detach the client")
        self.assertEqual(self._engine("display-message", "-p", "-t", cockpit, "#{pane_in_mode}"), "0")

    def test_a_cockpit_that_died_with_no_client_leaves_no_error_for_the_next_client(self):
        cockpit = self._dead_cockpit()
        self._attach_client()
        time.sleep(0.5)
        self.assertEqual(self._engine("display-message", "-p", "-t", cockpit, "#{pane_mode}"), "")
        self.assertNotIn("no current client", self._outer("capture-pane", "-p", "-t", "outer").stdout)

    def test_a_start_takes_a_dead_cockpit_out_of_its_mode_before_it_starts_again(self):
        cockpit = self._dead_cockpit()
        self.assertEqual(self.hosting.tmux("run-shell", "-t", cockpit, "echo shown in view mode").returncode, 0)
        self.assertEqual(self._engine("display-message", "-p", "-t", cockpit, "#{pane_mode}"), "view-mode")
        self.assertEqual(self._cockpit(), cockpit)
        self.assertEqual(self._engine("display-message", "-p", "-t", cockpit, "#{pane_in_mode}"), "0")

    def test_a_start_that_failed_halfway_is_finished_by_the_next_start(self):
        def setup_fails(argv: list[str], **options) -> subprocess.CompletedProcess[str]:
            if "source-file" in argv:
                return subprocess.CompletedProcess(argv, 1, "", "injected failure")
            return subprocess.run(argv, **options)

        with self.assertRaises(engine.EngineError):
            engine.TmuxEngine(engine.folder(), run=setup_fails).start(["sh", "-c", f"echo {COCKPIT_LINE}; exec sleep 600"])
        self.assertTrue(self.hosting.running())
        self.assertEqual(self._engine("show-options", "-gqv", "@cockpit"), "")
        cockpit = self._cockpit()
        self.assertEqual(self._engine("list-windows", "-t", "=steer-it", "-F", "#{window_id}").splitlines(), [cockpit])
        hosted = self._hosted("hosted", "exec sleep 600")
        self.hosting.show(hosted)
        self._attach_client()
        wait_until(lambda: self.hosting.shown() == hosted, "the hosted window to show")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")

    def test_the_last_lines_of_a_dead_cockpit_can_be_read(self):
        cockpit = self._cockpit("for n in $(seq 1 30); do echo BOOM-$n; done; exit 1")
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the cockpit to die")
        tail = self.hosting.cockpit_tail()
        self.assertEqual(len(tail), 20)
        self.assertIn("BOOM-30", tail)
        self.assertNotIn("BOOM-5", tail)

    def test_a_short_crash_at_the_top_of_a_tall_cockpit_is_shown_without_the_dead_line(self):
        cockpit = self._cockpit("exec sleep 600")
        self.assertEqual(self.hosting.tmux("resize-window", "-t", cockpit, "-x", "100", "-y", "39").returncode, 0)
        wait_until(lambda: self._engine("display-message", "-p", "-t", cockpit, "#{pane_height}") == "39", "the cockpit to be 39 rows high")
        self.assertEqual(self.hosting.tmux("respawn-pane", "-k", "-t", cockpit, "sh", "-c", "clear; echo Traceback; echo 'ValueError: boom'; exit 3").returncode, 0)
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the cockpit to die")
        self.assertEqual(self.hosting.cockpit_tail(), ["Traceback", "ValueError: boom"])

    def test_a_cockpit_that_starts_again_forgets_the_lines_of_its_last_crash(self):
        cockpit = self._cockpit("echo Traceback; echo 'ValueError: boom'; exit 3")
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the first crash")
        self.assertEqual(self.hosting.cockpit_tail(), ["Traceback", "ValueError: boom"])
        self.assertEqual(self._cockpit("exit 1"), cockpit)
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the silent crash")
        self.assertEqual(self.hosting.cockpit_tail(), [])

    def test_a_start_that_starts_the_cockpit_again_shows_it(self):
        stop = self.root / "stop"
        cockpit = self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done; exit 1')
        hosted = self._hosted("hosted", "exec sleep 600")
        self.hosting.show(hosted)
        stop.touch()
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the cockpit to die")
        self.assertEqual(self.hosting.shown(), hosted)
        self.assertEqual(self._cockpit(), cockpit)
        self.assertIsNone(self.hosting.shown())

    def test_a_hosted_window_named_cockpit_is_never_taken_for_the_cockpit(self):
        first = self._cockpit()
        hosted = self._hosted(engine.COCKPIT, "exec sleep 600")
        self.assertEqual(self.hosting.tmux("kill-window", "-t", first).returncode, 0)
        self.assertEqual(self.hosting.tmux("set-option", "-gu", "@cockpit").returncode, 0)
        cockpit = self._cockpit()
        self.assertNotEqual(cockpit, hosted)
        pid = int(self._engine("display-message", "-p", "-t", hosted, "#{pane_pid}"))
        self.assertEqual(self.hosting.windows(), [engine.Window(hosted, engine.COCKPIT, False, None, None, pane_pid=pid)])

    def test_a_window_name_is_shown_as_written_and_never_run_as_a_format(self):
        self._cockpit()
        ran = self.root / "ran"
        names = {
            f"#(touch {ran})": f"#(touch {ran})",
            "#{pane_id}x": "#{pane_id}x",
            "one\ntwo": "onetwo",
            "#(true)": "#(true)",
            "tab\there\x1b[31m": "tabhere[31m",
            "x" * 60: "x" * engine.LONGEST_NAME,
            "": "session",
            "\n": "session",
        }
        opened = {self.hosting.open(name, ["sleep", "600"], {}): shown for name, shown in names.items()}
        self.assertEqual({window.handle: window.name for window in self.hosting.windows()}, opened)
        stored = self._engine("list-windows", "-t", f"={engine.SESSION}", "-F", "#{window_id}=#{window_name}").splitlines()
        self.assertLessEqual({f"{handle}={shown}" for handle, shown in opened.items()}, set(stored))
        self.assertFalse(ran.exists())

    def test_a_failed_a_finished_and_a_killed_window_each_end_with_their_code_or_signal(self):
        self._cockpit()
        failed = self._hosted("failed", "exit 3")
        finished = self._hosted("finished", "exit 0")
        killed = self._hosted("killed", "kill -9 $$")
        ended: list[engine.Ended] = []
        with self._states_when_it_fails(ended):
            wait_until(lambda: ended.extend(self.hosting.events()) or len(ended) >= 3, "the end of all three windows")
            expected = [engine.Ended(failed, 3, None), engine.Ended(finished, 0, None), engine.Ended(killed, None, 9)]
            self.assertEqual(sorted(ended, key=lambda one: one.handle), sorted(expected, key=lambda one: one.handle))
            self.assertEqual(list(self.hosting.events()), [])
            self.assertEqual(sorted(self.hosting.windows(), key=lambda one: one.handle), sorted([engine.Window(failed, "failed", True, 3, None), engine.Window(killed, "killed", True, None, 9)], key=lambda one: one.handle))
            self.hosting.close(failed)
            self.hosting.close(killed)
            self.assertEqual(self.hosting.windows(), [])

    def test_a_hosted_window_has_no_tmux_and_cannot_read_the_cockpit_through_the_default_socket(self):
        cockpit = self._cockpit()
        wait_until(lambda: COCKPIT_LINE in self._engine("capture-pane", "-p", "-t", cockpit), "the cockpit line through the engine socket")
        probe = 'env -0 > "$1/env"; printf %s "$TMUX_TMPDIR" > "$1/tmpdir"; tmux capture-pane -p -t :0 > "$1/capture" 2>&1; echo $? > "$1/code"'
        self.hosting.open("probe", ["sh", "-c", probe, "probe", str(self.root)], {"TMUX_TMPDIR": str(self.tmux_folder)})
        code = self.root / "code"
        wait_until(lambda: code.exists() and code.read_text().strip(), "the probe to finish")
        names = {entry.split("=", 1)[0] for entry in (self.root / "env").read_text().split("\0") if entry}
        self.assertIn("TERM", names)
        self.assertNotIn("TMUX", names)
        self.assertNotIn("TMUX_PANE", names)
        self.assertEqual((self.root / "tmpdir").read_text(), str(self.tmux_folder))
        self.assertNotIn(COCKPIT_LINE, (self.root / "capture").read_text())
        self.assertNotEqual(code.read_text().strip(), "0")

    def _cockpit_states(self) -> list[str]:
        return self._engine("list-windows", "-t", "=steer-it", "-F", "#{window_id} #{pane_dead} #{window_name}").splitlines()

    def test_a_cockpit_that_exits_0_alone_keeps_its_window_and_the_engine_runs(self):
        stop = self.root / "stop"
        cockpit = self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done')
        stop.touch()
        wait_until(lambda: self._cockpit_states() == [f"{cockpit} 1 cockpit"], "the cockpit pane to end")
        self.assertEqual(self.hosting.tmux("has-session", "-t", "=steer-it").returncode, 0)
        self.assertEqual(self._cockpit(), cockpit)
        wait_until(lambda: COCKPIT_LINE in self._engine("capture-pane", "-p", "-t", cockpit), "the started cockpit line")
        self.assertEqual(self._cockpit_states(), [f"{cockpit} 0 cockpit"])

    def test_a_crashed_cockpit_starts_again_in_its_own_window_and_f12_still_reaches_it(self):
        stop = self.root / "stop"
        cockpit = self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done; exit 1')
        hosted = self._hosted("hosted", "exec sleep 600")
        stop.touch()
        wait_until(lambda: f"{cockpit} 1 cockpit" in self._cockpit_states(), "the cockpit to crash")
        self.assertEqual(self._cockpit(), cockpit)
        wait_until(lambda: COCKPIT_LINE in self._engine("capture-pane", "-p", "-t", cockpit), "the started cockpit line")
        self.hosting.show(hosted)
        self._attach_client()
        wait_until(lambda: self.hosting.shown() == hosted, "the hosted window to show")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the started cockpit")
        self.assertEqual([line for line in self._cockpit_states() if line.endswith(" cockpit")], [f"{cockpit} 0 cockpit"])


INPUT = r"""
import os, sys, tty
tty.setraw(0)
os.write(1, b"\x1b[2J\x1b[3;1H> ")
while True:
    read = os.read(0, 4096)
    with open(sys.argv[1], "ab") as file:
        file.write(read)
    os.write(1, read.replace(b"\r", b""))
"""


class OnlyWhereItStood(Hosting):
    def setUp(self):
        super().setUp()
        self._cockpit()
        self.took = self.root / "took"
        self.took.touch()
        handle = self.hosting.open("input", [sys.executable, "-B", "-c", INPUT, str(self.took)], {})
        self.pane = self._engine("display-message", "-p", "-t", handle, "#{pane_id}")
        wait_until(lambda: self.hosting.drawn(self.pane)[1:] == (2, 2), "the input line")

    def _took(self, text: str) -> None:
        wait_until(lambda: self.took.read_bytes().decode() == text, f"{text!r}, it took {self.took.read_bytes().decode()!r}")

    def test_text_goes_in_letter_by_letter_only_at_the_place_that_was_read(self):
        text = "\u2811\u2822 a;b \\; #{pane_id} $HOME 'x' \"y\" -l ;"
        for across, down, seen in ((3, 2, ""), (2, 1, ""), (2, 2, "\u28ff")):
            with self.subTest(across=across, down=down, seen=seen):
                self.assertFalse(self.hosting.type_at(self.pane, text, across, down, seen))
        self.assertTrue(self.hosting.type_at(self.pane, text, 2, 2))
        self._took(text)
        self.assertEqual(self._engine("list-buffers"), "")

    def test_enter_goes_in_only_while_the_mark_and_the_cursor_stand_there(self):
        self.hosting.type_at(self.pane, "\u2811\u2822", 2, 2)
        self._took("\u2811\u2822")
        wait_until(lambda: self.hosting.drawn(self.pane)[1] == 4, "the mark")
        self.assertEqual([self.hosting.enter_at(self.pane, *at) for at in ((3, 2, "\u2811\u2822"), (4, 2, "\u2811\u2833"))], [False, False])
        self._engine("copy-mode", "-t", self.pane)
        self.assertFalse(self.hosting.enter_at(self.pane, 4, 2, "\u2811\u2822"))
        self._engine("send-keys", "-t", self.pane, "-X", "cancel")
        self.assertTrue(self.hosting.enter_at(self.pane, 4, 2, "\u2811\u2822"))
        self._took("\u2811\u2822\r")

    def test_a_mark_or_a_pane_that_is_not_one_reaches_no_command_of_the_engine(self):
        for pane, seen in ((self.pane, "}},1}"), (self.pane, "a"), ("%0 ; kill-server", "\u2811")):
            with self.subTest(pane=pane, seen=seen), self.assertRaises(engine.EngineError):
                self.hosting.enter_at(pane, 2, 2, seen)


class Viewers(Hosting):
    def setUp(self):
        super().setUp()
        self._cockpit()
        environment = mock.patch.dict(os.environ, {"TMUX": f"{self.hosting.socket},1,0"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_text_shows_only_when_each_client_started_outside_every_multiplexer(self):
        self.assertFalse(self.hosting.shows_text())
        self._joined("first", "outside")
        self.assertTrue(self.hosting.shows_text())
        self._joined("second", "outside")
        self.assertTrue(self.hosting.shows_text())

    def test_a_client_that_started_inside_a_multiplexer_hides_the_text_until_it_leaves(self):
        self._joined("first", "outside")
        self._joined("second", "inside")
        self.assertFalse(self.hosting.shows_text())
        self._outer("kill-session", "-t", "=second")
        wait_until(lambda: self._clients() == 1, "the client to leave")
        wait_until(self.hosting.shows_text, "the text again")

    def test_a_client_that_steer_did_not_start_hides_the_text(self):
        self._joined("first", "outside")
        self._attach_client()
        wait_until(lambda: self._clients() == 2, "the other client")
        self.assertFalse(self.hosting.shows_text())

    def test_a_program_in_another_tmux_never_shows_the_text(self):
        self._joined("first", "outside")
        for value in ("", "/another/socket,1,0", f"{self.hosting.socket}-other,1,0"):
            with self.subTest(value), mock.patch.dict(os.environ, {"TMUX": value}):
                self.assertFalse(self.hosting.shows_text())

    def test_a_multiplexer_of_the_first_terminal_hides_nothing_after_that_terminal_left(self):
        self._engine("set-environment", "-g", "HERDR_ENV", "1")
        self._joined("first", "outside")
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}):
            self.assertTrue(self.hosting.shows_text())

    def test_a_multiplexer_that_runs_inside_a_window_of_the_engine_hides_the_text(self):
        self._joined("first", "outside")
        for name in privacy.MULTIPLEXER_VARIABLES:
            if name not in ("TMUX", "TMUX_PANE"):
                with self.subTest(name), mock.patch.dict(os.environ, {name: "nested"}):
                    self.assertFalse(self.hosting.shows_text())
        self.assertTrue(self.hosting.shows_text())

    def test_a_client_of_a_second_session_of_the_engine_hides_the_text(self):
        self._joined("first", "outside")
        self.assertTrue(self.hosting.shows_text())
        argv = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "new-session", "-t", "=steer-it"]
        self.assertEqual(self._outer("new-session", "-d", "-s", "grouped", "--", *argv).returncode, 0)
        wait_until(lambda: self._clients() == 2, "the client of the second session")
        self.assertFalse(self.hosting.shows_text())

    def test_a_client_inside_a_multiplexer_comes_in_only_after_the_text_is_gone(self):
        self._joined("first", "outside")
        self.assertTrue(self.hosting.shows_text())
        self._client("second", "inside")
        wait_until(lambda: not self.hosting.shows_text(), "the cockpit to learn of the client")
        time.sleep(0.5)
        self.assertEqual(self._clients(), 1)
        self.hosting.text_gone()
        wait_until(lambda: self._clients() == 2, "the client to come in")
        self.assertFalse(self.hosting.shows_text())

    def test_a_cockpit_that_never_hides_the_text_keeps_the_client_out(self):
        self._joined("first", "outside")
        self.assertTrue(self.hosting.shows_text())
        with mock.patch.object(engine, "HIDES_WITHIN", 0.3), self.assertRaisesRegex(engine.EngineError, "did not hide the text"):
            self.hosting.attach()
        self.assertEqual(self._clients(), 1)

    def test_a_cockpit_that_died_with_the_text_shown_keeps_nobody_out(self):
        gone = subprocess.Popen(["sleep", "600"])
        mark = engine._process(gone.pid)
        gone.kill()
        gone.wait()
        for value in (mark, f"{os.getpid()}:1", "no process"):
            with self.subTest(value):
                self._engine("set", "-g", engine.SHOWS, value)
                self.hosting._wait_until_hidden()

    def test_a_cockpit_that_ends_while_a_client_waits_is_not_attached(self):
        pid = self.hosting.cockpit().pid
        self._engine("set", "-g", engine.SHOWS, engine._process(pid))
        waits = lambda: f" {engine._process(os.getpid())}" in f" {self._engine('show-options', '-gqv', engine.INSIDE)}"
        ends = threading.Thread(target=lambda: (wait_until(waits, "the client to wait"), os.kill(pid, signal.SIGKILL)))
        ends.start()
        self.addCleanup(ends.join)
        with self.assertRaisesRegex(engine.EngineError, "ended while this command waited"):
            self.hosting.attach()

    def test_a_cockpit_that_hid_the_text_and_then_ended_is_not_attached(self):
        os.kill(self.hosting.cockpit().pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to end")
        with self.assertRaisesRegex(engine.EngineError, "ended while this command waited"):
            self.hosting.attach()

    def test_a_title_and_a_screen_are_read_from_a_window_also_when_it_is_docked(self):
        hosted = self._hosted("orchard", "printf '\\033]2;[ . ] Action Required | orchard\\007'; echo ASKED; exec sleep 600")
        def read() -> bool:
            title, lines = self.hosting.look(hosted)
            return title == "[ . ] Action Required | orchard" and lines[0] == "ASKED"
        wait_until(read, "the title and the screen")
        self._attach_client()
        self.hosting.dock(hosted)
        self.assertEqual(self.hosting.docked(), hosted)
        wait_until(read, "the same from the docked pane")
        self.hosting.close(hosted)
        for handle in (hosted, engine.Handle("=steer-it")):
            with self.subTest(handle), self.assertRaises(engine.EngineError):
                self.hosting.look(handle)


if __name__ == "__main__":
    unittest.main()
