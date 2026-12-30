import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import threading
from unittest import mock

from steer_it import engine, home, kept_tabs, privacy, version
from tests.test_engine import Hosting, wait_until

PROGRAM = """\
#!/bin/sh
printf %s "${{STEER_IT_REPLACED-none}}" > "{root}/replaced"
exec sleep 600
"""
DEAF = "trap '' TERM; echo READY; while :; do sleep 0.1; done"


class HostVersion(Hosting):
    def setUp(self):
        super().setUp()
        program = self.root / "program"
        program.write_text(PROGRAM.format(root=self.root))
        program.chmod(0o755)
        for change in (
            mock.patch.object(sys, "executable", str(program)),
            mock.patch.object(home.version, "number", return_value="0.0.5"),
        ):
            change.start()
            self.addCleanup(change.stop)

    def _runs(self, version: str = "", program: str = "exec sleep 600") -> engine.Cockpit:
        self.hosting.start(["sh", "-c", program], version)
        return self.hosting.cockpit()

    def _host(self, answer: object = "") -> tuple[int, str, bool]:
        said = io.StringIO()
        with (
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0) as attach,
            mock.patch("builtins.input", side_effect=answer if callable(answer) else [answer]),
            contextlib.redirect_stderr(said),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = home.host()
        return code, said.getvalue(), attach.called

    def _pids(self) -> dict[str, int]:
        return {window.name: window.pane_pid for window in self.hosting.windows()}

    def _replaced(self) -> str:
        place = self.root / "replaced"
        wait_until(lambda: place.exists() and place.read_text(), "the new cockpit to start")
        return place.read_text()

    def test_an_older_cockpit_is_replaced_and_every_session_keeps_its_process(self):
        for version, named in (("", "0.0.4 or older"), ("0.0.4", "0.0.4"), ("0.0.5rc1", "0.0.5rc1")):
            with self.subTest(version):
                before = self._runs(version)
                self._hosted("plum", "exec sleep 600")
                docked = self._hosted("fig", "exec sleep 600")
                self.hosting.dock(docked)
                pids = self._pids()
                self.assertEqual(len(pids), 2)
                self.assertEqual(self._host(), (0, "", True))
                after = self.hosting.cockpit()
                self.assertNotEqual(after.pid, before.pid)
                self.assertEqual(after.version, "0.0.5")
                self.assertEqual(self._replaced(), named)
                self.assertEqual(self._pids(), pids)
                self.assertIsNone(self.hosting.docked())
                self.assertIsNone(self.hosting.shown())
                self.hosting.show(docked)
                self.assertEqual(self.hosting.shown(), docked)
                self.hosting.stop()
                (self.root / "replaced").unlink()

    def test_a_cockpit_of_the_same_version_keeps_its_process(self):
        self.assertEqual(self._host(), (0, "", True))
        self.assertEqual(self._replaced(), "none")
        before = self.hosting.cockpit()
        self.assertEqual(before.version, "0.0.5")
        self.assertEqual(self._host(), (0, "", True))
        self.assertEqual(self.hosting.cockpit(), before)

    def _crashed(self) -> engine.Handle:
        self._runs("0.0.5", "echo Traceback; echo 'ValueError: boom'; exit 3")
        wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to crash")
        return self._hosted("plum", "exec sleep 600")

    def test_a_crash_that_no_terminal_showed_is_shown_before_the_cockpit_starts_again(self):
        plum = self._crashed()
        for answer in (KeyboardInterrupt(), EOFError()):
            with self.subTest(answer=answer):
                code, said, attached = self._host(answer)
                self.assertEqual((code, attached), (0, False))
                self.assertIn("Traceback\nValueError: boom", said)
                self.assertIsNone(self.hosting.cockpit())
        code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        self.assertIn("Traceback\nValueError: boom", said)
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")
        self.assertEqual([window.handle for window in self.hosting.windows()], [plum])
        self.assertEqual(self._host(), (0, "", True))

    def test_a_crash_that_a_terminal_showed_is_not_shown_twice(self):
        self._crashed()
        with mock.patch.object(engine.TmuxEngine, "attach", return_value=0), contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(home.attach(self.hosting), 1)
        self.assertIn("ValueError: boom", said.getvalue())
        self.assertEqual(self._host(), (0, "", True))

    def _second_crash(self) -> None:
        cockpit = self.hosting.cockpit()
        wait_until(lambda: "boom two" in "\n".join(self.hosting.cockpit_tail()), "the second cockpit to write")
        os.kill(cockpit.pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.cockpit() is None, "the second cockpit to crash")

    def _writes_two(self) -> None:
        (self.root / "program").write_text("#!/bin/sh\necho 'ValueError: boom two'\nexec sleep 600\n")

    def test_a_late_answer_in_a_second_terminal_does_not_hide_the_next_crash(self):
        self._crashed()
        self._writes_two()

        def late(_question: str) -> str:
            self.assertEqual(self._host()[::2], (0, True))
            return ""

        code, said, attached = self._host(late)
        self.assertEqual((code, attached), (0, True))
        self.assertIn("ValueError: boom", said)
        self._second_crash()
        self.assertIn("ValueError: boom two", self._host()[1])

    def test_a_crash_during_the_question_about_the_last_one_is_shown_too(self):
        self._crashed()
        self._writes_two()
        asked = []

        def late(question: str) -> str:
            asked.append(question)
            if len(asked) == 1:
                self.assertEqual(self._host()[::2], (0, True))
                self._second_crash()
            return ""

        code, said, attached = self._host(late)
        self.assertEqual((code, attached, len(asked)), (0, True, 2))
        self.assertIn("ValueError: boom\n", said)
        self.assertIn("ValueError: boom two", said)

    def test_a_crash_during_the_question_about_another_version_is_shown_too(self):
        before = self._runs("0.0.10", "echo 'ValueError: boom ten'; exec sleep 600")
        wait_until(lambda: "ValueError: boom ten" in self.hosting.cockpit_tail(), "the cockpit to write")
        asked = []

        def answer(question: str) -> str:
            asked.append(question)
            if len(asked) == 1:
                os.kill(before.pid, signal.SIGKILL)
                wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to crash")
            return ""

        code, said, attached = self._host(answer)
        self.assertEqual((code, attached), (0, True))
        self.assertIn("ValueError: boom ten", said)
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")

    def test_no_start_clears_a_crash_that_nobody_saw(self):
        self._crashed()
        with self.assertRaises(engine.Crashed) as crashed:
            self._runs("0.0.5")
        self.assertIn("ValueError: boom", crashed.exception.trace)
        self.assertIsNone(self.hosting.cockpit())
        self.hosting.told_crash(crashed.exception.signed)
        self.assertEqual(self._runs("0.0.5").version, "0.0.5")

    def test_a_start_while_a_terminal_shows_a_crash_does_not_hide_the_next_one(self):
        self._crashed()
        self._writes_two()
        tail = self.hosting.cockpit_tail

        def slow(outside: bool = False) -> list[str]:
            shown = tail(outside=outside)
            with mock.patch.object(self.hosting, "cockpit_tail", tail):
                self.assertEqual(self._host()[::2], (0, True))
            return shown

        with (
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0),
            mock.patch.object(self.hosting, "cockpit_tail", slow),
            contextlib.redirect_stderr(io.StringIO()) as said,
        ):
            self.assertEqual(home.attach(self.hosting), 1)
        self.assertIn("ValueError: boom", said.getvalue())
        self._second_crash()
        self.assertIn("ValueError: boom two", self._host()[1])

    def _killed_with_text(self) -> None:
        self._runs("0.0.5", "echo 'orchard asks for the plan'; exec sleep 600")
        cockpit = self.hosting.cockpit()
        wait_until(lambda: "orchard asks for the plan" in self.hosting.cockpit_tail(outside=True), "the cockpit to write")
        self.hosting.tmux("set", "-g", engine.SHOWS, engine._process(cockpit.pid))
        os.kill(cockpit.pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to crash")

    def _in(self, **variables: str) -> contextlib.AbstractContextManager[object]:
        bare = {name: value for name, value in os.environ.items() if name not in privacy.MULTIPLEXER_VARIABLES} | {"TERM": "xterm-256color"}
        return mock.patch.dict(os.environ, bare | variables, clear=True)

    def test_a_crash_that_can_hold_text_of_codex_is_not_printed_inside_a_multiplexer(self):
        self._killed_with_text()
        with self._in(HERDR_ENV="1"):
            code, said, attached = self._host(KeyboardInterrupt())
            self.assertEqual((code, attached), (0, False))
            self.assertNotIn("orchard", said)
            self.assertIn(engine.HELD_BACK, said)
            with mock.patch.object(engine.TmuxEngine, "attach", return_value=0), contextlib.redirect_stderr(io.StringIO()) as ended:
                self.assertEqual(home.attach(self.hosting), 1)
            self.assertNotIn("orchard", ended.getvalue())
            self.assertIn(engine.HELD_BACK, ended.getvalue())
        with self._in():
            code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        self.assertIn("orchard asks for the plan", said)

    def _killed_on_its_own_screen(self, text: str) -> None:
        self._runs("0.0.5", f"printf '\\033[?1049h{text}'; touch {self.root}/drawn; exec sleep 600")
        cockpit = self.hosting.cockpit()
        wait_until(lambda: (self.root / "drawn").exists() and text in "\n".join(self.hosting.cockpit_tail(outside=True)), "the cockpit to draw")
        wait_until(lambda: self._engine("display-message", "-p", "-t", f"{self._engine('show-options', '-gqv', '@cockpit')}.0", "#{alternate_on}") == "1", "the screen of the cockpit")
        os.kill(cockpit.pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to crash")

    def test_the_last_picture_of_a_killed_cockpit_is_not_printed_inside_a_multiplexer(self):
        self._killed_on_its_own_screen("orchard asks for the plan")
        with self._in(HERDR_ENV="1"):
            code, said, attached = self._host(KeyboardInterrupt())
            self.assertEqual((code, attached), (0, False))
            self.assertNotIn("orchard", said)
            self.assertIn(engine.HELD_BACK, said)
            with mock.patch.object(engine.TmuxEngine, "attach", return_value=0), contextlib.redirect_stderr(io.StringIO()) as ended:
                self.assertEqual(home.attach(self.hosting), 1)
            self.assertNotIn("orchard", ended.getvalue())
            self.assertIn(engine.HELD_BACK, ended.getvalue())
        with self._in():
            code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        self.assertIn("orchard asks for the plan", said)

    def test_a_cockpit_that_was_killed_with_an_empty_screen_does_not_start_again_without_a_word(self):
        self._killed_on_its_own_screen("")
        with self._in(HERDR_ENV="1"):
            code, said, attached = self._host(KeyboardInterrupt())
        self.assertEqual((code, attached), (0, False))
        self.assertIn(engine.HELD_BACK, said)

    def test_a_crash_is_held_back_when_tmux_does_not_say_what_its_pane_shows(self):
        self._crashed()
        ask = engine.TmuxEngine.tmux
        for named, told in (("no state", lambda text: "\n" + text.partition("\n")[2]), ("no answer", lambda _text: "")):

            def silent(hosting: engine.TmuxEngine, *words: str, told=told, **options: object) -> subprocess.CompletedProcess[str]:
                said = ask(hosting, *words, **options)
                return subprocess.CompletedProcess(said.args, said.returncode, told(said.stdout), said.stderr) if "capture-pane" in words else said

            with self.subTest(named), self._in(HERDR_ENV="1"), mock.patch.object(engine.TmuxEngine, "tmux", silent):
                code, said, attached = self._host(KeyboardInterrupt())
                self.assertEqual((code, attached), (0, False))
                self.assertNotIn("boom", said)
                self.assertIn(engine.HELD_BACK, said)

    def test_the_mark_of_the_shown_text_ends_with_its_cockpit(self):
        self._killed_with_text()
        self._writes_two()
        with self._in(HERDR_ENV="1"):
            self.assertEqual(self._host()[::2], (0, True))
            self._second_crash()
            self.assertIn("ValueError: boom two", self._host()[1])

    def test_a_crash_of_a_cockpit_without_a_version_is_shown_until_it_is_answered(self):
        self._crashed()
        self.hosting.tmux("set", "-gu", engine.RUNS)
        code, said, attached = self._host(KeyboardInterrupt())
        self.assertEqual((code, attached), (0, False))
        self.assertIn("ValueError: boom", said)
        self._writes_two()
        self.assertIn("ValueError: boom", self._host()[1])
        self.assertEqual(self._host(), (0, "", True))

    def test_a_start_that_stops_before_it_writes_the_version_still_tells_the_next_crash(self):
        self._crashed()
        self._writes_two()
        with mock.patch.object(engine.TmuxEngine, "_sign", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self._host()
        self._second_crash()
        self.assertIn("ValueError: boom two", self._host()[1])

    def test_a_first_start_that_stops_before_it_marks_the_window_still_tells_the_crash(self):
        with mock.patch.object(engine.TmuxEngine, "_toggle", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.hosting.start(["sh", "-c", "echo 'ValueError: boom'; exec sleep 600"])
        cockpit = self.hosting.tmux("list-panes", "-a", "-F", "#{pane_pid}").stdout
        wait_until(lambda: "boom" in self.hosting.tmux("capture-pane", "-p").stdout, "the cockpit to write")
        os.kill(int(cockpit), signal.SIGKILL)
        wait_until(lambda: self.hosting.tmux("list-panes", "-a", "-F", "#{pane_dead}").stdout.strip() == "1", "the cockpit to crash")
        self.assertIn("ValueError: boom", self._host()[1])
        self.assertEqual(self._host(), (0, "", True))

    def test_an_answered_crash_is_not_asked_again(self):
        self._crashed()
        self.hosting.tmux("set", "-gu", engine.RUNS)
        name, trace, _ = self.hosting.crash()
        self.assertIn("ValueError: boom", trace)
        self.hosting.told_crash(name)
        self.assertEqual(self.hosting.crash()[1], [])
        self.assertEqual(self._host(), (0, "", True))

    def test_a_cockpit_that_was_ended_on_purpose_is_no_crash(self):
        self.assertTrue(self.hosting.end_cockpit(self._runs("0.0.5")))
        self.assertEqual(self.hosting.crash()[1], [])
        self.assertEqual(self._host(), (0, "", True))

    def test_a_cockpit_that_crashes_just_before_the_signal_to_end_is_told(self):
        self._runs("0.0.4", "echo 'ValueError: boom'; exec sleep 600")
        wait_until(lambda: "ValueError: boom" in self.hosting.cockpit_tail(), "the cockpit to write")
        send = os.kill

        def late(pid: int, number: int) -> None:
            send(pid, signal.SIGKILL)
            wait_until(lambda: self.hosting.cockpit() is None, "the cockpit to crash")
            send(pid, number)

        with mock.patch.object(engine.os, "kill", late):
            code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        self.assertIn("ValueError: boom", said)
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")

    def test_a_cockpit_that_stops_with_an_error_after_the_signal_to_end_is_told(self):
        self._runs("0.0.4", "trap 'echo ValueError: boom; exit 1' TERM; echo READY; while :; do sleep 0.1; done")
        wait_until(lambda: "READY" in self.hosting.cockpit_tail(), "the cockpit to write")
        code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        self.assertIn("ValueError: boom", said)
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")

    def test_a_start_that_stops_at_any_call_never_leaves_the_old_picture_without_its_mark(self):
        self._killed_with_text()
        self.hosting.told_crash(self.hosting.signed())
        ask, pictures = engine.TmuxEngine.tmux, 0
        for calls in range(60):
            left = iter(range(calls))

            def stops(hosting: engine.TmuxEngine, *words: str, left=left, **options: object) -> subprocess.CompletedProcess[str]:
                if next(left, None) is None:
                    raise KeyboardInterrupt
                return ask(hosting, *words, **options)

            with mock.patch.object(engine.TmuxEngine, "tmux", stops), contextlib.suppress(KeyboardInterrupt):
                self.hosting.start(["sh", "-c", "exec sleep 600"], "0.0.5")
                break
            lines, private = self.hosting._tail()
            if "orchard" in "\n".join(lines):
                pictures += 1
                self.assertTrue(private, f"stopped after {calls} calls")
        else:
            self.fail("the start never ended")
        self.assertGreater(pictures, 0)
        self.assertEqual(self.hosting._tail(), ([], False))
        self.assertIsNotNone(self.hosting.cockpit())

    def test_the_mark_of_a_cockpit_that_was_ended_goes_with_the_next_start(self):
        first = self._runs("0.0.4")
        self.assertTrue(self.hosting.end_cockpit(first))
        self.assertEqual(self._engine("show-options", "-gqv", engine.ENDS), str(first.pid))
        self._runs("0.0.5")
        self.assertEqual(self._engine("show-options", "-gqv", engine.ENDS), "")

    def test_the_end_of_the_engine_names_the_tabs_that_open_again(self):
        place = kept_tabs.place()
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps({"engine": "x 2 3", "tabs": [{"tool": "claude", "name": "plum", "id": "plum42"}]}))
        with mock.patch.object(engine.TmuxEngine, "attach", return_value=0), contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(home.attach(self.hosting), 1)
        self.assertIn("Its tabs open again then: plum.", said.getvalue())

    def test_a_cockpit_that_another_terminal_shows_stays_as_it_is(self):
        before = self._runs("0.0.4")
        docked = self._hosted("fig", "exec sleep 600")
        self.hosting.dock(docked)
        self._attach_client()
        for answer, opened in (("", True), (KeyboardInterrupt(), False), (EOFError(), False)):
            with self.subTest(answer=answer):
                code, said, attached = self._host(answer)
                self.assertEqual((code, attached), (0, opened))
                for words in ("runs is STEER-IT 0.0.4", "0.0.5 is installed", "nothing changed", "press q in that cockpit, then run steer again"):
                    self.assertIn(words, said)
                self.assertEqual(self.hosting.cockpit(), before)
                self.assertEqual(self.hosting.docked(), docked)

    def test_a_newer_cockpit_stays_as_it_is(self):
        before = self._runs("0.0.10")
        docked = self._hosted("fig", "exec sleep 600")
        self.hosting.dock(docked)
        code, said, attached = self._host()
        self.assertEqual((code, attached), (0, True))
        for words in ("runs is STEER-IT 0.0.10", "older 0.0.5", "Nothing changed"):
            self.assertIn(words, said)
        self.assertEqual(self.hosting.cockpit(), before)
        self.assertEqual(self.hosting.docked(), docked)

    def test_a_cockpit_that_does_not_end_is_left_alone_with_a_word(self):
        before = self._runs("0.0.4", DEAF)
        wait_until(lambda: "READY" in self.hosting.cockpit_tail(), "the cockpit to refuse the signal")
        with mock.patch.object(engine, "ENDS_WITHIN", 0.3):
            code, said, attached = self._host()
        self.assertEqual((code, attached), (1, False))
        self.assertIn(f"the cockpit of STEER-IT 0.0.4 (process {before.pid}) got the signal to end and still runs, so 0.0.5 did not start", said)
        self.assertEqual(self.hosting.cockpit(), before)

    def test_a_program_that_does_not_know_its_version_replaces_nothing(self):
        before = self._runs("0.0.4")
        home.version.number.return_value = None
        self.assertEqual(self._host(), (0, "", True))
        self.assertEqual(self.hosting.cockpit(), before)

    def test_the_mark_of_a_cockpit_that_ended_does_not_count_for_the_next_one(self):
        first = self._runs("0.0.5")
        self.assertTrue(self.hosting.end_cockpit(first))
        self.assertIsNone(self.hosting.cockpit())
        self.hosting.tmux("respawn-pane", "-t", f"{self._engine('show-options', '-gqv', '@cockpit')}.0", "--", "sleep", "600")
        self.assertEqual(self.hosting.cockpit().version, "")

    def test_the_end_of_a_cockpit_never_reaches_the_one_that_took_its_place(self):
        first = self._runs("0.0.4")
        self.assertTrue(self.hosting.end_cockpit(first))
        second = self._runs("0.0.5")
        self.assertTrue(self.hosting.end_cockpit(first))
        self.assertEqual(self.hosting.cockpit(), second)

    def test_no_thread_of_the_engine_outlives_its_test(self):
        before = set(threading.enumerate())
        self._runs()
        self.hosting.show(self._hosted("fig", "exec sleep 600"))
        self.assertTrue(set(threading.enumerate()) - before)
        self.doCleanups()
        self.assertEqual(set(threading.enumerate()) - before, set())

    def test_an_engine_folder_that_others_can_reach_gets_no_call(self):
        before = self._runs("0.0.4")
        self.hosting.folder.chmod(0o777)
        self.addCleanup(self.hosting.folder.chmod, 0o700)
        with (
            mock.patch.object(home, "run", return_value=5) as run,
            mock.patch.object(engine.TmuxEngine, "attach") as attach,
            mock.patch.object(engine.TmuxEngine, "tmux", autospec=True, side_effect=engine.TmuxEngine.tmux) as tmux,
        ):
            self.assertEqual(home.host(), 5)
        self.assertEqual([call.args[1:] for call in tmux.call_args_list], [("-V",)])
        self.assertIn("has mode 777, so other users can reach it", run.call_args.args[0])
        attach.assert_not_called()
        self.hosting.folder.chmod(0o700)
        self.assertEqual(self.hosting.cockpit(), before)

    def test_a_process_id_that_names_no_single_program_is_no_cockpit(self):
        for pid, found in (("0", None), ("1", None), ("-1", None), ("٣٣", None), ("9" * 5000, None), ("9999999999", None), ("2", 2), ("10", 10), ("4194304", 4194304), ("999999999", 999999999)):
            with self.subTest(pid[:10]):
                said = {"@cockpit": "@1\n", engine.RUNS: "\n"}
                run = lambda argv, **_: subprocess.CompletedProcess(argv, 0, f"0 {pid}\n" if "display-message" in argv else said.get(argv[-1], ""), "")
                cockpit = engine.TmuxEngine(self.hosting.folder, run=run).cockpit()
                self.assertEqual(cockpit and cockpit.pid, found)

    def test_a_version_mark_reaches_the_terminal_without_control_characters(self):
        before = self._runs("0.0.4")
        for mark, shown in (("9.9 \x1b]0;OWNED\x07\x1b[2J\nsteer: a line", "9.9 ]0;OWNED[2Jsteer: a line"), ("9" * 5000, "9" * engine.LONGEST_NAME)):
            with self.subTest(shown):
                self.hosting.tmux("set", "-g", engine.RUNS, f"{before.pid} {mark}")
                code, said, attached = self._host(KeyboardInterrupt())
                self.assertEqual((code, attached), (0, False))
                self.assertIn(f"runs is STEER-IT {shown}, and", said)
                self.assertEqual([letter for letter in said if not letter.isprintable() and letter != "\n"], [])

    def test_the_engine_learns_if_the_terminal_of_the_command_is_outside_every_multiplexer(self):
        self._runs("0.0.5")
        bare = {name: value for name, value in os.environ.items() if name not in privacy.MULTIPLEXER_VARIABLES} | {"TERM": "xterm-256color"}
        for changes, outside in (({}, True), ({"TMUX": "/tmp/other,1,0"}, False), ({"HERDR_ENV": "1"}, False), ({"TERM": "screen"}, False)):
            with self.subTest(changes), mock.patch.dict(os.environ, bare | changes, clear=True), mock.patch.object(engine.TmuxEngine, "attach", return_value=0) as attach:
                self.assertEqual(home.host(), 0)
                self.assertIs(attach.call_args.args[0], outside)

    def test_a_view_that_the_engine_refuses_ends_with_its_reason(self):
        self._runs("0.0.5")
        said = io.StringIO()
        with mock.patch.object(engine.TmuxEngine, "attach", side_effect=engine.EngineError(engine.STILL_SHOWS)), contextlib.redirect_stderr(said):
            self.assertEqual(home.host(), 1)
        self.assertEqual(said.getvalue(), f"steer: {engine.STILL_SHOWS}\n")

    def test_two_commands_at_the_same_time_change_the_cockpit_one_after_the_other(self):
        before = self._runs("0.0.4")
        other = engine.TmuxEngine(self.hosting.folder)
        said = []
        with mock.patch.object(engine.TmuxEngine, "attach", return_value=0):
            with other.turn():
                second = threading.Thread(target=lambda: said.append(home.host()))
                second.start()
                second.join(0.5)
                self.assertTrue(second.is_alive())
                self.assertEqual(self.hosting.cockpit(), before)
            second.join(20)
        self.assertEqual(said, [0])
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")

    def test_a_command_that_waits_too_long_for_another_one_says_so(self):
        before = self._runs("0.0.4")
        with (
            engine.TmuxEngine(self.hosting.folder).turn(),
            mock.patch.object(engine, "TURN_WITHIN", 0.1),
            mock.patch.object(home, "run", return_value=5) as run,
        ):
            self.assertEqual(home.host(), 5)
        self.assertIn("another steer starts the cockpit now", run.call_args.args[0])
        self.assertEqual(self.hosting.cockpit(), before)

    def test_a_cockpit_gets_the_signal_to_end_only_once(self):
        got = self.root / "got"
        before = self._runs("0.0.4", f"trap 'echo end >> {got}' TERM; echo READY; while :; do sleep 0.1; done")
        wait_until(lambda: "READY" in self.hosting.cockpit_tail(), "the cockpit to wait for the signal")
        with mock.patch.object(engine, "ENDS_WITHIN", 0.5):
            self.assertFalse(self.hosting.end_cockpit(before))
            self.assertFalse(self.hosting.end_cockpit(before))
        self.assertEqual(got.read_text(), "end\n")

    def test_a_cockpit_that_ends_during_the_question_starts_again(self):
        before = self._runs("0.0.10")

        def answer(_: str) -> str:
            self.assertTrue(self.hosting.end_cockpit(before))
            return ""

        self.assertEqual(self._host(answer)[::2], (0, True))
        self.assertEqual(self.hosting.cockpit().version, "0.0.5")

    def test_versions_have_the_order_of_their_releases(self):
        ordered = ["", "0.0.4", "0.0.5.dev1", "0.0.5.dev2", "0.0.5a1", "0.0.5rc1.dev1", "0.0.5rc1", "0.0.5rc2", "0.0.5", "0.0.5.post1", "0.0.10.dev1", "0.0.10", "0.1.0"]
        self.assertEqual(sorted(reversed(ordered), key=version.order), ordered)
        self.assertEqual(len({version.order(number) for number in ordered}), len(ordered))

    def test_the_new_cockpit_says_once_that_it_took_the_place_of_the_old_one(self):
        with (
            mock.patch.dict(os.environ, {home.REPLACED: "0.0.4"}),
            mock.patch.object(home, "_enter_workspace", return_value=""),
            mock.patch.object(home, "_start_server", return_value=""),
            mock.patch.object(home.watch, "run", return_value=2) as watch,
        ):
            home.run()
            home.run()
            self.assertNotIn(home.REPLACED, os.environ)
        first, second = (call.args[0] for call in watch.call_args_list)
        self.assertEqual(first, "the cockpit now runs STEER-IT 0.0.5, and before it ran 0.0.4. Your sessions kept running.\nText that was typed in the old cockpit and not sent is gone")
        self.assertEqual(second, "")


del Hosting
