import contextlib
import io
import itertools
import json
import os
import signal
import sys
import unittest
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import caller, engine, entries, herdr, host_tab, move, own_tab, restart, role, role_holder
from steer_it.session import state_folder
from tests.test_engine import wait_until
from tests.test_host_tab import OTHER_FRAMES, PROMPT, RULE, SLEEPS, STARTS_AN_EDITOR, Asking
from tests.test_killed_restart import dies
from tests.test_move import NAME
from tests.test_own_tab import STEER

CANNOT_BE_READ = f"exec {sys.executable} -c 'import ctypes, time; ctypes.CDLL(None).prctl(4, 0); time.sleep(63)'"
DRAWS = """    drawn, until = "", time.monotonic() + 60
    while time.monotonic() < until:
        now = (root / "screen").read_text()
        if now != drawn and sys.stdout.isatty():
            drawn = now
            print("\\033[2J\\033[H" + now, end="", flush=True)
        time.sleep(0.02)
"""
HIDES = """import os, pty, sys
print(open(sys.argv[1]).read(), flush=True)
pty.spawn(sys.argv[2:], lambda end: os.read(end, 1024) and b"\\0")
"""
GIVEN = ("PATH", "CLAUDE_CONFIG_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR")

ABOVE, BELOW = f"{RULE * 3} ↑ 16 more {RULE * 20}", f"{RULE * 3} ↓ 8 more {RULE * 20}"
LONGER = [(f"{ABOVE} {NAME} {RULE}", RULE * 40), (f"{ABOVE} {NAME} {RULE}", BELOW), (ABOVE, BELOW), (f"{RULE * 20} {NAME} {RULE}", BELOW), (f"{RULE * 3} History 96/100 {RULE * 20}", RULE * 40), (f"{RULE * 3} History 101/101 · ↑ 1 more line {RULE * 20}", RULE * 40), (f"{RULE * 20} {NAME} {RULE}", f"{RULE * 3} ↓ 1 more line {RULE * 20}")]


class InATerminalTab(Asking):
    def setUp(self):
        super().setUp()
        self.assertTrue(os.environ["XDG_RUNTIME_DIR"].startswith(str(self.root)))
        os.environ["HERDR_ENV"] = ""
        source = self.program.read_text()
        self.assertTrue(source.endswith(SLEEPS))
        self.program.write_text(source.removesuffix(SLEEPS) + STARTS_AN_EDITOR + DRAWS)
        steer = self.root / "bin" / "steer-it"
        steer.write_text(STEER % (sys.executable, str(Path(steer_it.__file__).parents[1])))
        steer.chmod(0o755)
        self.patched(own_tab.role, "_program", return_value="steer-it")
        self.patched(role.codex, "read", return_value=[])
        self.patched(role.needs.copilot, "read", return_value=[])
        self.patched(restart, "SEEN_WITHIN", new=10.0)
        self.screen.side_effect = restart.delivery.Refused("Herdr shows no pane")
        (self.root / ".git").mkdir()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        self.touch("in tab")
        self.draws()
        self.hosting = engine.TmuxEngine(engine.folder())
        self.hosting.start(["sleep", "600"])
        self.addCleanup(self.stop_the_engine)

    def stop_the_engine(self):
        self.hosting.stop()
        wait_until(lambda: not self.hosting.running(), "the engine to end")

    def draws(self, text="", rule=f"{RULE * 40} {NAME} {RULE}", line=None, end=RULE * 40, above="Ready."):
        cursor = f"\033[{3 + above.count('\n')};{3 + len(text)}H"
        line = f"{PROMPT}{text}" if line is None else line
        drawn = self.root / "drawn"
        drawn.write_text(f"{above}\r\n{rule}\r\n{line}\r\n{end}\r\n  manual mode on{cursor}")
        drawn.rename(self.root / "screen")

    def opens(self, *options, first="", then=""):
        self.handle = self.hosting.open("shell", ["bash", "--norc", "--noprofile"], {"PS1": "ready> "} | {name: os.environ[name] for name in GIVEN}, "terminal:1")
        self.pane, self.shell = self.asks_tmux("#{pane_id}"), self.asks_tmux("#{pane_pid}")
        self.types(f"cd {self.root / 'work'}; {first}claude {' '.join(options)}{then}")
        wait_until(lambda: self.started() and "manual mode on" in self.text(), "the session in the terminal tab")
        pid = self.started()
        self.saves(self.identity)
        (self.root / "listed" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": self.identity, "name": NAME, "kind": "interactive", "status": "idle", "cwd": str(self.root / "work")}))
        self.settles(pid)
        return pid

    def settles(self, pid):
        self.status(pid, move._began(pid))
        self.turn(mock.Mock(pid=pid))

    def types(self, words):
        self.hosting.tmux("send-keys", "-l", "-t", self.pane, "--", words)
        self.hosting.tmux("send-keys", "-t", self.pane, "Enter")

    def text(self):
        return self.hosting.tmux("capture-pane", "-p", "-J", "-t", self.pane).stdout

    def asks_tmux(self, form):
        return self.hosting.tmux("display-message", "-p", "-t", self.handle, form).stdout.strip()

    def tab_calls(self):
        with contextlib.suppress(FileNotFoundError):
            return [json.loads(line) for line in (self.root / "tab calls").read_text().splitlines()]
        return []

    def goes_on(self, old, count=1):
        wait_until(lambda: len(self.running()) == 1 and "manual mode on" in self.text(), "the session in its tab again")
        (now,) = self.running()
        self.assertNotEqual(now["pid"], old)
        self.assertEqual(move._terminal(now["pid"]), move._terminal(int(self.shell)))
        self.assertEqual(self.asks_tmux("#{pane_id} #{pane_pid} #{pane_input_off} #{@steer_key}."), f"{self.pane} {self.shell} 0 terminal:1.")
        self.assertEqual((len(self.tab_calls()), self.calls(), self.notes()), (count, [], []))
        self.assertEqual(list((state_folder() / restart.FOLDER).glob("*.pipe")), [])
        return now["pid"]

    def ends_nothing(self, pid, *parts, **options):
        began = move._began(pid)
        code, out, err = self.run_it("y", **options)
        self.assertEqual((code, self.tab_calls(), self.calls(), self.notes()), (1, [], [], []), out + err)
        self.assertEqual((move._began(pid), self.asks_tmux("#{pane_input_off}"), entries.read(NAME)), (began, "0", None))
        for part in parts:
            self.assertIn(part, err)

    def test_a_session_goes_on_in_its_terminal_tab_with_its_options(self):
        pid = self.opens("--model", "small", "--append-system-prompt", "'say sesame'")
        code, out, err = self.run_it("y", autocompact="300k")
        self.assertEqual((code, err), (0, ""), out + self.text())
        self.assertIn("goes on with the same conversation in manual mode, in its tab.", out)
        self.goes_on(pid)
        ((folder, *words),) = self.tab_calls()
        self.assertEqual((folder, words[:2]), (str(self.root / "work"), ["--resume", self.identity]))
        for part in (f"--name={NAME}", "--permission-mode=manual", "--autocompact=300k", "small", "say sesame"):
            self.assertIn(part, words)

    def test_a_restart_from_a_herdr_tab_finds_the_terminal_tab_too(self):
        os.environ["HERDR_ENV"] = "1"
        self.patched(herdr, "agents", return_value=[])
        pid = self.opens()
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out)
        self.goes_on(pid)

    def test_a_tab_that_a_person_scrolled_back_takes_the_command(self):
        pid = self.opens()
        self.hosting.tmux("copy-mode", "-t", self.pane)
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.asks_tmux("#{pane_in_mode}"), "0")
        self.goes_on(pid)

    def test_an_input_line_without_the_name_of_the_session_can_be_read_there(self):
        pid = self.opens()
        self.draws(rule=RULE * 50)
        wait_until(lambda: NAME not in self.text(), "the new screen")
        self.assertEqual(self.run_it("y")[0], 0)
        self.goes_on(pid)

    def test_text_ends_nothing_for_a_restart_and_for_a_takeover(self):
        pid = self.opens()
        self.draws(text="half a thought")
        wait_until(lambda: "half a thought" in self.text(), "the text")
        for options in ({}, {"hard": True}, {"role": "worker"}):
            with self.subTest(**options):
                self.ends_nothing(pid, "its input line in its tab of STEER-IT holds text", "Send or clear the text", **options)
                self.assertEqual(self.asked, [])

    def test_text_in_a_frame_with_another_name_or_none_ends_nothing(self):
        pid = self.opens()
        for rule in OTHER_FRAMES:
            self.draws(text="half a thought", rule=rule)
            wait_until(lambda rule=rule: f"{rule}\n" in self.text() and "half a thought" in self.text(), "the text")
            for options in ({}, {"hard": True}, {"role": "worker"}):
                with self.subTest(rule, **options):
                    self.ends_nothing(pid, "its input line in its tab of STEER-IT holds text", **options)
                    self.assertEqual(self.asked, [])
            self.assertIn("its input line in its tab of STEER-IT holds text", self.an_agent()[2])
            self.assertTrue(self.lives(pid)())

    def test_words_in_one_color_in_the_tab_of_the_session_itself_are_text(self):
        pid = self.opens()
        for color in ("38;5;248", "37", "90"):
            self.draws(line=f"\033[{color}m❯ half a thought in {color[-2:]}\033[39m", rule=RULE * 50)
            wait_until(lambda color=color: f"half a thought in {color[-2:]}" in self.text(), "the text")
            for options in ({}, {"hard": True}, {"role": "worker"}):
                with self.subTest(color, **options):
                    self.ends_nothing(pid, "its input line in its tab of STEER-IT holds text", **options)
                    self.assertEqual(self.asked, [])

    def moves(self, setting="ask"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch.dict(os.environ), mock.patch.object(move, "setting", return_value=setting), mock.patch("builtins.input", return_value="y"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for variable in move.tracker.AGENTS:
                os.environ.pop(variable, None)
            return move.run(NAME, None), out.getvalue(), err.getvalue()

    def test_text_ends_nothing_for_a_move_to_the_background(self):
        pid = self.opens()
        for rule in (f"{RULE * 40} {NAME} {RULE}", *OTHER_FRAMES):
            self.draws(text="half a thought", rule=rule)
            wait_until(lambda rule=rule: f"{rule}\n" in self.text() and "half a thought" in self.text(), "the text")
            for setting in ("ask", "always"):
                with self.subTest(rule, setting=setting):
                    code, out, err = self.moves(setting)
                    self.assertEqual((code, self.calls(), self.lives(pid)()), (1, [], True), out + err)
                    self.assertIn("its input line in its tab of STEER-IT holds text", out)
        self.draws()
        wait_until(lambda: "half a thought" not in self.text(), "the empty line")
        code, out, err = self.moves()
        self.assertEqual((code, len(self.calls())), (0, 1), out + err)

    def test_text_that_comes_after_the_last_look_ends_nothing_for_a_move(self):
        pid = self.opens()
        real = move._others

        def typed(*words):
            self.draws(text="late words")
            wait_until(lambda: "late words" in self.text(), "the late words")
            return real(*words)

        with mock.patch.object(move, "_others", typed):
            code, _, err = self.moves("always")
        self.assertEqual((code, self.lives(pid)(), self.asks_tmux("#{pane_input_off}")), (1, True, "0"), err)
        self.assertIn("did not move: its input line in its tab of STEER-IT holds text", err)

    def test_the_tab_takes_no_keys_while_a_move_ends_the_session(self):
        self.opens()
        locked, real = [], signal.pidfd_send_signal

        def ends(*words):
            locked.append(self.asks_tmux("#{pane_input_off}"))
            return real(*words)

        with mock.patch.object(move.signal, "pidfd_send_signal", ends):
            code, _, err = self.moves("always")
        self.assertEqual((code, locked, self.asks_tmux("#{pane_input_off}")), (0, ["1"], "0"), err)

    def test_a_stashed_draft_ends_nothing_for_a_restart_and_for_a_move(self):
        pid = self.opens()
        for at, (words, rule) in enumerate(itertools.product(("draft stashed", "ctrl+y to paste deleted text · draft stashed"), (f"{RULE * 40} {NAME} {RULE}", RULE * 50))):
            self.draws(rule=rule, above=f"look {at}\r\n{' ' * 20}{words}")
            wait_until(lambda at=at: f"look {at}" in self.text() and "draft stashed" in self.text(), "the draft")
            for setting in ("ask", "always"):
                with self.subTest(words, rule=rule, setting=setting):
                    code, out, err = self.moves(setting)
                    self.assertEqual((code, self.calls(), self.lives(pid)()), (1, [], True), out + err)
                    self.assertIn("shows a stashed draft above the input line. Bring the draft back with Ctrl+S", out)
            for options in ({}, {"hard": True}, {"role": "worker"}):
                with self.subTest(words, rule=rule, **options):
                    self.ends_nothing(pid, "shows a stashed draft above the input line", **options)
                    self.assertEqual(self.asked, [])

    def test_a_full_line_below_the_frame_hides_no_text_and_no_draft_from_a_restart_and_a_move(self):
        pid = self.opens()
        below = f"{RULE * 40}\r\n  status\r\n{RULE * 40}"
        for text, above, words in (("half a thought", "look 1", "its input line in its tab of STEER-IT holds text"), ("", f"look 2\r\n{' ' * 20}draft stashed", "shows a stashed draft above the input line")):
            self.draws(text, end=below, above=above)
            wait_until(lambda above=above: above[:6] in self.text() and "manual mode on" in self.text(), "the new screen")
            for setting in ("ask", "always"):
                with self.subTest(words, setting=setting):
                    code, out, err = self.moves(setting)
                    self.assertEqual((code, self.calls(), self.lives(pid)()), (1, [], True), out + err)
                    self.assertIn(words, out)
            for options in ({}, {"hard": True}):
                with self.subTest(words, **options):
                    self.ends_nothing(pid, words, **options)
                    self.assertEqual(self.asked, [])

    def test_a_program_that_would_keep_the_tab_of_a_session_with_a_role_is_named_before_the_end(self):
        pid = self.opens(first="sleep 62 < /dev/null > ../build.log 2>&1 & ")
        for hard in (False, True):
            with self.subTest(hard=hard):
                self.ends_nothing(pid, f"{NAME} was not taken over", "sleep (process ", "keeps the tab", "Nothing changed", role="worker", hard=hard)
                self.assertEqual(self.asked, [])
        code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), len(self.calls())), (0, "", [], 1))
        self.assertIn("in the background, because another program runs in its tab", out)

    def test_a_program_that_would_keep_the_tab_of_a_listed_session_is_named_before_the_end(self):
        pid = self.opens("--agent", "quince")
        (self.root / "editor").write_text("(sleep 63 < /dev/null > /dev/null 2>&1 &)")
        self.assertEqual(self.run_it("y", role="worker")[0], 0)
        now = self.goes_on(pid)
        self.settles(now)
        for hard in (False, True):
            code, out, err = self.run_it("y", hard=hard)
            self.assertEqual((code, self.asked, len(self.tab_calls()), move._began(now) != ""), (1, [], 1, True), out)
            for part in (f"{NAME} did not restart", "sleep (process ", "keeps the tab", "Nothing changed"):
                self.assertIn(part, err)

    def test_text_that_is_longer_than_its_frame_and_an_older_prompt_in_it_end_nothing(self):
        pid = self.opens()
        for rule, end in LONGER:
            line = f"{PROMPT}/resume" if "History" in rule else f"{PROMPT}line 1\r\n  line 2" if "more" not in rule else "  line 17\r\n  line 18"
            self.draws(rule=rule, line=line, end=end)
            wait_until(lambda rule=rule, end=end: f"{rule}\n" in self.text() and f"\n{end}\n" in self.text(), "the text")
            for options in ({}, {"hard": True}, {"role": "worker"}):
                with self.subTest(rule, end=end, **options):
                    self.ends_nothing(pid, "holds text", **options)
                    self.assertEqual(self.asked, [])

    def test_text_beside_a_command_in_the_background_of_the_shell_ends_nothing(self):
        pid = self.opens(first="sleep 62 & ")
        self.is_not_proven(self.lives(pid), "is also open in sleep (process ")
        self.draws(text="half a thought")
        wait_until(lambda: "half a thought" in self.text(), "the text")
        for options in ({}, {"hard": True}, {"role": "worker"}):
            with self.subTest(**options):
                self.ends_nothing(pid, "its input line in its tab of STEER-IT holds text", "Send or clear the text", **options)
                self.assertEqual(self.asked, [])

    def lives(self, pid):
        began = move._began(pid)
        return lambda: move._began(pid) == began and self.tab_calls() == [] and self.asks_tmux("#{pane_input_off}") == "0"

    def test_no_input_line_is_a_question_for_a_person_and_a_refusal_for_an_agent(self):
        pid = self.opens()
        self.draws(line="Do you want to go on?")
        wait_until(lambda: "Do you want" in self.text(), "the question")
        for options in ({}, {"hard": True}, {"role": "worker"}):
            with self.subTest(**options):
                self.is_not_proven(self.lives(pid), "shows no input line of the session", "Answer the question", **options)
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out)
        self.goes_on(pid)

    def edits(self, script):
        frame = self.root / "frame"
        frame.write_text(f"{RULE * 40} {NAME} {RULE}\n{PROMPT}\n{RULE * 50}\n  other mode on\033[2;3H")
        (self.root / "editor").write_text(f"sleep 0.3; printf '\\033[2J\\033[H'; cat {frame}; {script}")
        pid = self.opens()
        wait_until(lambda: "other mode on" in self.text(), "the editor")
        return pid

    def test_an_editor_that_the_session_opened_on_its_terminal_is_named(self):
        self.draws(text="half a thought")
        pid = self.edits("sleep 63")
        for options in ({}, {"hard": True}, {"role": "worker"}):
            with self.subTest(**options):
                self.is_not_proven(self.lives(pid), " (process ", "is also open in", "Close it, for example an editor", **options)

    def test_a_program_that_cannot_be_read_on_its_terminal_is_named(self):
        pid = self.edits(CANNOT_BE_READ)
        self.is_not_proven(self.lives(pid), " (process ", "Close it")

    def test_an_editor_that_opens_after_the_last_look_ends_nothing(self):
        pid = self.opens()
        real = restart.host_tab.read
        looks = []

        def later(*given):
            looks.append(given)
            shown = real(*given)
            return shown if len(looks) < 4 else restart.host_tab.Screen(shown.text, doubt="an editor is open")

        with mock.patch.object(restart.host_tab, "read", later):
            self.ends_nothing(pid, "an editor is open")
        self.assertEqual(len(looks), 4)

    def test_a_program_on_pipes_below_the_session_does_not_stand_in_the_way(self):
        (self.root / "editor").write_text("exec sleep 63 < /dev/null > /dev/null 2>&1")
        self.opens()
        self.is_proven()

    def goes_behind(self, pid, mode="other"):
        self.hosting.tmux("send-keys", "-t", self.pane, "C-z")
        wait_until(lambda: move._stat(pid)[:1] == ["T"], "the session to stop")
        other = self.root / "other"
        other.write_text(f"{RULE * 50}\n{PROMPT}\n{RULE * 50}\n  {mode} mode on\n")
        self.types(f"clear; cat {other}; sleep 61")
        wait_until(lambda: f"{mode} mode on" in self.text(), "the other program")

    def test_the_input_line_of_another_program_in_front_ends_nothing(self):
        pid = self.opens()
        self.draws(text="half a thought")
        wait_until(lambda: "half a thought" in self.text(), "the text")
        self.goes_behind(pid)
        self.is_not_proven(self.lives(pid), " (process ", "is in front in its terminal", "fg", f"{NAME} is stopped. With a yes it ends, and unsent text in it is lost.", hard=True)
        self.does_not_end_it(pid)

    def does_not_end_it(self, pid):
        for options in ({}, {"role": "worker"}):
            with self.subTest(**options):
                self.ends_nothing(pid, "it is stopped, and a stopped session cannot end", "fg", **options)
                self.assertEqual(self.asked, [])
        code, out, err = self.an_agent()
        self.assertEqual((code, self.lives(pid)()), (1, True), out)
        self.assertIn("it is stopped, and a stopped session cannot end", err)
        self.goes_on_after_fg(pid)

    def goes_on_after_fg(self, pid):
        self.hosting.tmux("send-keys", "-t", self.pane, "C-c")
        self.types("fg")
        wait_until(lambda: move._stat(pid)[:1] == ["S"], "the session to go on")
        self.assertTrue(self.lives(pid)())

    def test_a_session_with_a_role_that_has_no_free_tab_names_the_program_in_the_way(self):
        old = self.taken()["process"]["pid"]
        self.goes_behind(old)
        code, out, err = self.run_it("y", hard=True)
        self.assertEqual((code, self.asked, len(self.tab_calls())), (1, [], 1), out)
        for part in ("finds no tab in which it could open it again", host_tab.UNSEEN, " (process ", "is in front in its terminal", "fg", f"close the tab of {NAME}. That ends the session too, and unsent text in it is lost", f"claude --resume {self.identity} --name {NAME}", f"steer move {NAME} --role worker"):
            self.assertIn(part, err)
        self.assertTrue(self.running())
        code, out, err = self.an_agent()
        self.assertEqual((code, len(self.tab_calls())), (1, 1), out)
        self.assertNotIn("close the tab of", err)

    def test_the_mode_of_another_program_in_front_is_not_the_mode_of_the_session(self):
        pid = self.opens("--permission-mode", "auto")
        self.turn(mock.Mock(pid=pid), "auto")
        self.goes_behind(pid, "auto")
        offer = restart.look(NAME, person=True)
        self.assertEqual((offer.session.mode, offer.session.mode_known), ("manual", False))
        self.assertIn("cannot read its screen", offer.why)

    def test_another_program_that_comes_in_front_after_the_last_look_ends_nothing(self):
        pid = self.opens()

        def behind(*_):
            self.goes_behind(pid)
            return ""

        for reason, options in (("it is stopped, and a stopped session cannot end", {}), ("is in front in its terminal", {"hard": True})):
            with self.subTest(**options), mock.patch.object(restart, "_changed", behind):
                self.ends_nothing(pid, reason, "fg", **options)
            self.goes_on_after_fg(pid)

    def test_a_session_in_the_terminal_of_another_program_ends_nothing(self):
        pid = self.opens(first=f"{sys.executable} -c 'import pty, sys; pty.spawn(sys.argv[1:])' ")
        self.assertNotEqual(move._terminal(pid), move._terminal(int(self.shell)))
        self.is_inside(pid)

    def is_inside(self, pid):
        for options in ({}, {"hard": True}):
            with self.subTest(**options):
                self.is_not_proven(self.lives(pid), "the session runs in a terminal inside python", "/exit", **options)
        self.ends_nothing(pid, "the session runs in a terminal inside python", "/exit", role="worker")
        self.assertEqual(self.asked, [])

    def test_a_session_that_another_program_hides_ends_nothing(self):
        self.draws(text="half a thought")
        hides, other = self.root / "hides.py", self.root / "other"
        hides.write_text(HIDES)
        other.write_text(f"{RULE * 40} {NAME} {RULE}\n{PROMPT}\n{RULE * 50}\n  manual mode on\n")
        pid = self.opens(first=f"{sys.executable} {hides} {other} ")
        self.assertNotIn("half a thought", self.text())
        self.is_inside(pid)

    def test_text_in_a_tab_that_stays_busy_after_the_session_ends_nothing_too(self):
        pid = self.opens(then="; sleep 61")
        self.draws(text="half a thought")
        wait_until(lambda: "half a thought" in self.text(), "the text")
        self.ends_nothing(pid, "holds text")

    def test_text_that_comes_after_the_last_look_ends_nothing(self):
        pid = self.opens()

        def typed(*_):
            self.draws(text="late words")
            wait_until(lambda: "late words" in self.text(), "the late words")
            return ""

        with mock.patch.object(restart, "_changed", typed):
            for options in ({}, {"role": "worker"}):
                self.draws()
                wait_until(lambda: "late words" not in self.text(), "the empty line")
                with self.subTest(**options):
                    self.ends_nothing(pid, "holds text", **options)

    def test_an_engine_that_does_not_answer_ends_nothing(self):
        pid = self.opens()
        with mock.patch.object(engine.TmuxEngine, "panes", side_effect=engine.EngineError("tmux list-panes failed")):
            self.ends_nothing(pid, "cannot see if a tab of STEER-IT shows it")

    def test_the_tab_takes_no_keys_between_the_end_and_the_new_start(self):
        pid = self.opens()
        locked, real = [], restart._still_ended

        def looks(*words):
            locked.append(self.asks_tmux("#{pane_input_off}"))
            return real(*words)

        with mock.patch.object(restart, "_still_ended", looks):
            self.assertEqual(self.run_it("y")[0], 0)
        self.assertEqual(locked, ["1"])
        self.goes_on(pid)

    def test_a_tab_that_is_not_free_leaves_the_session_in_the_background(self):
        self.opens(then="; sleep 61")
        self.patched(own_tab, "FREE_WITHIN", new=0.3)
        code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), len(self.calls())), (0, "", [], 1))
        self.assertIn(f"in the background, because another program runs in its tab. Open it: steer attach {NAME}", out)
        self.assertEqual(self.asks_tmux("#{pane_input_off}"), "0")

    def test_a_tab_that_closed_leaves_the_session_in_the_background(self):
        self.opens(then="; exit")
        code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), len(self.calls())), (0, "", [], 1))
        self.assertIn("in the background, because its tab closed", out)

    def test_an_engine_that_stops_to_answer_after_the_end_leaves_the_session_in_the_background(self):
        pid = self.opens()
        real = engine.TmuxEngine.panes

        def silent(hosting):
            if move._began(pid):
                return real(hosting)
            raise engine.EngineError("no answer")

        self.patched(own_tab, "FREE_WITHIN", new=0.3)
        with mock.patch.object(engine.TmuxEngine, "panes", silent):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, self.tab_calls(), len(self.calls())), (0, "", [], 1))
        self.assertIn("in the background, because the engine of STEER-IT did not answer", out)

    def taken(self):
        pid = self.opens("--agent", "quince")
        code, out, err = self.run_it("y", role="worker")
        self.assertEqual((code, err), (0, ""), out + self.text())
        now = self.goes_on(pid)
        self.settles(now)
        return entries.read(NAME)

    def is_the_worker(self, count):
        entry = entries.read(NAME)
        self.assertEqual((entry["role"], entry["conversation"], entries.state(entry), len(self.tab_calls())), ("worker", self.identity, entries.RUNS, count))
        self.assertEqual(role_holder.who((entry["process"]["pid"], entry["process"]["began"]))["name"], NAME)
        return entry

    def test_a_takeover_gives_the_role_and_keeps_the_agent_the_names_and_the_tab(self):
        self.taken()
        entry = self.is_the_worker(1)
        self.assertEqual((entry["tab"]["pane"], entry["tab"]["shell"], entry["tab"]["hosted"]), (self.pane, int(self.shell), True))
        ((_, *words),) = self.tab_calls()
        self.assertEqual(words[words.index("--agent") + 1], "quince")
        self.assertIn(f"--name={NAME}", words)
        self.assertEqual(json.loads(words[words.index("--settings") + 1])["env"]["BASICLY_TRACKER_SESSION"], NAME)

    def test_a_session_with_a_role_restarts_in_its_terminal_tab_and_keeps_the_role(self):
        old = self.taken()["process"]["pid"]
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""), out + self.text())
        self.goes_on(old, count=2)
        self.is_the_worker(2)
        self.assertIn("--agent", self.tab_calls()[1])

    def dies_in_a_restart(self, owner, name, step):
        child = os.fork()
        if not child:
            try:
                with mock.patch.object(owner, name, step):
                    self.run_it("y")
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), -signal.SIGKILL)

    def test_a_restart_that_was_killed_before_the_start_opens_once_in_that_tab(self):
        old = self.taken()["process"]["pid"]
        self.dies_in_a_restart(restart, "_still_ended", dies)
        self.assertEqual((self.running(), len(self.tab_calls()), self.asks_tmux("#{pane_input_off}")), ([], 1, "1"))
        code, out, err = self.run_it()
        self.assertEqual((code, err, self.asked), (0, "", []), out + self.text())
        self.goes_on(old, count=2)
        self.is_the_worker(2)

    def test_a_restart_that_was_killed_after_the_start_opens_nothing_twice(self):
        old = self.taken()["process"]["pid"]
        self.dies_in_a_restart(restart, "_seen_there", dies)
        wait_until(lambda: len(self.running()) == 1, "the session of the killed restart")
        code, out, _ = self.run_it("n")
        self.assertEqual((code, len(self.tab_calls()), len(self.running()), self.calls()), (0, 2, 1, []), out)
        self.assertNotEqual(self.running()[0]["pid"], old)


if __name__ == "__main__":
    unittest.main()
