import contextlib
import json
import os
import pty
import shlex
import shutil
import signal
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

from steer_it import engine, half_way, host_tab, kept_tabs, move, own_tab, processes, restart, seen
from tests import test_move, test_restart
from tests.test_engine import wait_until
from tests.test_killed_restart import Killing, dies
from tests.test_move import ATTACH, NAME

RULE = "\N{BOX DRAWINGS LIGHT HORIZONTAL}"
PROMPT = "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT}\N{NO-BREAK SPACE}"
OTHER_FRAMES = (f"{RULE * 40} pear {RULE}", RULE * 50, f"{RULE * 3} History 96/100 {RULE * 20}")
SECOND_VIEWS = ((["attach", NAME], OTHER_FRAMES[2]), (["attach", "pear"], f"{RULE * 3} \N{UPWARDS ARROW} 16 more {RULE * 20}"), (["agents"], RULE * 50))
PART = NAME[1:].upper()
FIRST_LOOK = "Look for unsent text or a stashed draft in each tab before you close one. Then close all but one of the tabs that show it"
FIRST_IDENTITY = test_move.IDENTITY
SECOND_SHELL = '"shell" (number 2 of 2 with this title, from the left)'
FIRST = f'"{NAME}" (number 1 of 2 with this title, from the left)'
SECOND = f'"{NAME}" (number 2 of 2 with this title, from the left)'
BOTH = f"{FIRST} and {SECOND}"
SLEEPS = "    time.sleep(60)\n"
OLD_ATTACH = """        (root / "attached").write_text(words[1])
        first = [entry["pid"] for entry in saved() if entry.get("id") == words[1]][-1]
        while alive(first):
            time.sleep(0.02)
"""
NEW_ATTACH = """        first, drawn = next((entry["pid"] for entry in saved() if entry.get("id") == words[1] and alive(entry["pid"])), 0), ""
        if not first:
            (root / "started by attach").touch()
        while alive(first) or (root / "clings").exists():
            now = (root / os.environ.get("ITS_SCREEN", "screen")).read_text()
            if now != drawn:
                drawn = now
                print("\\033[2J\\033[H" + now, end="", flush=True)
            time.sleep(0.02)
"""

STARTS_AN_EDITOR = """    if (root / "editor").exists():
        subprocess.Popen(["sh", "-c", (root / "editor").read_text()])
"""
ON_ITS_OWN_TERMINAL = "import os, sys; end = os.open(sys.argv[1], os.O_RDWR); [os.dup2(end, each) for each in range(3)]; os.execv(sys.argv[2], sys.argv[2:])"

VIEW = """#!{python}
import sys, time
from pathlib import Path

root = Path({root!r})
while True:
    print("\\033[2J\\033[H" + (root / "screen").read_text(), end="", flush=True)
    time.sleep(0.05)
"""


class Asking(Killing):
    name = NAME

    def an_agent(self):
        with mock.patch.object(restart, "_caller"), mock.patch.object(restart.entries, "used_by", return_value=True), mock.patch.object(restart.resolver, "workspace", return_value=self.root):
            return self.run_it(person=False)

    def is_not_proven(self, lives, *parts, **options):
        code, out, err = self.run_it("n", **options)
        self.assertEqual((code, err, len(self.asked), self.calls(), self.notes(), lives()), (0, "", 1, [], [], True), out)
        for part in (host_tab.UNSEEN, *parts, "Nothing changed."):
            self.assertIn(part, out)
        if options:
            return
        code, out, err = self.an_agent()
        self.assertEqual((code, self.asked, self.calls(), self.notes(), lives()), (1, [], [], [], True), out)
        for part in (f"{NAME} did not restart", host_tab.UNSEEN, *parts, f"A person can decide it in a terminal: steer restart {NAME}"):
            self.assertIn(part, err)

    def is_proven(self):
        code, _, err = self.an_agent()
        self.assertEqual(code, 1)
        self.assertIn(f"nothing ended yet. {NAME} has to say first that it is ready", err)


class InATab(Asking):
    def setUp(self):
        super().setUp()
        self.kept = []
        self.assertTrue(os.environ["XDG_RUNTIME_DIR"].startswith(str(self.root)))
        os.environ["HERDR_ENV"] = ""
        self.identity = ATTACH + str(uuid.uuid4())[8:]
        for owner in (test_move, test_restart):
            self.patched(owner, "IDENTITY", new=self.identity)
        self.saves(self.identity)
        source = self.program.read_text()
        self.assertIn(OLD_ATTACH, source)
        self.assertTrue(source.endswith(SLEEPS))
        self.program.write_text(source.replace(OLD_ATTACH, NEW_ATTACH).removesuffix(SLEEPS) + STARTS_AN_EDITOR + SLEEPS)
        self.screen.side_effect = restart.delivery.Refused("Herdr shows no pane")
        self.hosting = engine.TmuxEngine(engine.folder())
        self.hosting.start(["sleep", "600"])
        self.addCleanup(self.stop_the_engine)
        self.draws()

    def stop_the_engine(self):
        (self.root / "clings").unlink(missing_ok=True)
        self.hosting.stop()
        wait_until(lambda: not self.hosting.running(), "the engine to end")

    def session(self, *options, **about):
        ours, its = pty.openpty()
        self.its = os.ttyname(its)
        self.addCleanup(lambda: [os.close(each) for each in (ours, *self.kept)])
        window = super().session(*options, before=[sys.executable, "-c", ON_ITS_OWN_TERMINAL, self.its], **about)
        os.close(its)
        return window

    def draws(self, text="", name=NAME, above="Ready.", line=None, cursor=None, before=RULE * 40, rule=None, screen="screen"):
        across, down = cursor or (3 + len(text), 3 + above.count("\n"))
        line = f"{PROMPT}{text}" if line is None else line
        drawn = self.root / "drawn"
        rule = f"{before} {name} {RULE}" if rule is None else rule
        drawn.write_text(f"{above}\r\n{rule}\r\n{line}\r\n{RULE * 40}\r\n  manual mode on\033[{down};{across}H")
        drawn.rename(self.root / screen)

    def background(self, mode="default"):
        window = super().background(mode)
        self.handle = self.opens_a_tab()
        self.pane = self.asks_tmux("#{pane_id}")
        return window

    def opens_a_tab(self, title=NAME, screen="screen"):
        handle = self.hosting.open(title, ["claude", "attach", ATTACH], {"ITS_SCREEN": screen}, f"claude:name:{NAME}")
        wait_until(lambda: "manual mode on" in self.text(handle), "the tab to show the session")
        return handle

    def text(self, handle=None):
        return self.hosting.tmux("capture-pane", "-p", "-J", "-t", handle or self.pane).stdout

    def asks_tmux(self, form, target=None):
        return self.hosting.tmux("display-message", "-p", "-t", target or self.handle, form).stdout.strip()

    def shows_it(self):
        wait_until(lambda: "manual mode on" in self.text(), "the tab to show the session again")
        self.assertEqual(self.asks_tmux("#{pane_id} #{pane_input_off} #{@steer_key} #{@steer_restarts}."), f"{self.pane} 0 claude:{ATTACH} .")
        self.assertFalse((self.root / "started by attach").exists())
        self.assertEqual((len(self.calls()), len(self.running()), self.notes()), (1, 1, []))
        self.assertFalse((self.root / "copy").exists())

    def ends_nothing(self, window, *parts, **options):
        attached = self.asks_tmux("#{pane_pid}")
        code, out, err = self.run_it("y", **options)
        self.assertEqual((code, self.calls(), window.poll(), self.notes()), (1, [], None, []), err)
        self.assertEqual(self.asks_tmux("#{pane_pid} #{pane_input_off} #{@steer_restarts}."), f"{attached} 0 .")
        for part in (f"{NAME} did not restart", *parts):
            self.assertIn(part, err)
        return out

    def test_a_background_session_comes_back_in_the_same_tab(self):
        self.background()
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("in the background, and its tab shows it again", out)
        self.assertNotIn("Open it", out)
        self.assertEqual([call[1:] for call in self.calls()], [["--bg", "--resume", self.identity]])
        self.shows_it()

    def test_a_docked_tab_comes_back_below_the_cockpit(self):
        self.background()
        self.hosting.dock(self.handle)
        self.assertEqual(self.run_it("y")[0], 0)
        self.assertEqual(self.hosting.docked(), self.handle)
        self.hosting.undock()
        self.shows_it()

    def test_text_ends_nothing_also_for_a_person_and_with_hard(self):
        window = self.background()
        self.sees("half a thought", text="half a thought")
        for hard in (False, True):
            with self.subTest(hard=hard):
                self.ends_nothing(window, "its input line in its tab of STEER-IT holds text", "Send or clear the text", hard=hard)
                self.assertEqual(self.asked, [])

    def test_text_ends_nothing_also_when_another_program_has_the_terminal_open(self):
        (self.root / "editor").write_text("sleep 63")
        window = self.background()
        self.sees("half a thought", text="half a thought")
        for hard in (False, True):
            with self.subTest(hard=hard):
                self.ends_nothing(window, "its input line in its tab of STEER-IT holds text", hard=hard)
                self.assertEqual(self.asked, [])

    def test_no_input_line_is_a_question_for_a_person_and_a_refusal_for_an_agent(self):
        window = self.background()
        for drawn in ({"line": "Do you want to go on?"}, {"name": "pear"}):
            self.sees(next(iter(drawn.values())), **drawn)
            for options in ({}, {"hard": True}):
                with self.subTest(drawn, **options):
                    self.is_not_proven(lambda: window.poll() is None, "shows no input line of the session", "Answer the question", **options)
        self.assertEqual(self.run_it("y")[0], 0)
        self.shows_it_after("pear")

    def shows_it_after(self, name):
        self.sees(name, name=name)
        self.assertEqual((len(self.calls()), len(self.running()), self.notes()), (1, 1, []))

    def test_a_program_on_the_terminal_of_the_session_is_named_though_its_tab_shows_an_empty_line(self):
        (self.root / "editor").write_text("sleep 63")
        window = self.background()
        self.is_not_proven(lambda: window.poll() is None, " (process ", "is also open in", "Close it")

    def test_the_program_that_gives_a_background_session_its_terminal_does_not_stand_in_the_way(self):
        self.background()
        self.kept.append(os.open(self.its, os.O_RDWR | os.O_NOCTTY))
        self.is_proven()
        with mock.patch.object(host_tab.processes, "gives", return_value=False):
            self.assertIn("is also open in", restart.look(NAME, person=True).doubt)

    def test_an_empty_line_with_the_cursor_elsewhere_is_not_proven(self):
        window = self.background()
        for cursor in ((1, 5), (9, 3)):
            self.draws(cursor=cursor)
            wait_until(lambda cursor=cursor: self.asks_tmux("#{cursor_x} #{cursor_y}") == f"{cursor[0] - 1} {cursor[1] - 1}", "the cursor to move")
            with self.subTest(cursor):
                self.is_not_proven(lambda: window.poll() is None, "with the cursor in it")
        self.draws()
        wait_until(lambda: self.asks_tmux("#{cursor_x} #{cursor_y}") == "2 2", "the cursor to come back")
        self.is_proven()

    def test_the_line_of_a_busy_session_is_empty_and_a_queue_is_named(self):
        window = self.background()
        self.sees("busy", above="busy", line="\033[38;5;248m❯ \033[39m")
        self.is_proven()
        self.sees("a hint", line="\033[38;5;248m❯ \033[2m\033[39ma hint\033[0m", cursor=(3, 3))
        self.is_proven()
        self.sees("queued", line="\033[38;5;248m❯ \033[2m\033[39mPress up to edit queued messages\033[0m", cursor=(3, 3))
        self.is_not_proven(lambda: window.poll() is None, "messages wait in the queue")
        for typed in ("! ls", "\033[38;5;248m❯ \033[39mhalf a thought"):
            self.sees(typed[-3:], line=typed, cursor=(3, 3))
            self.ends_nothing(window, "holds text")

    def test_a_stashed_draft_above_an_empty_line_counts_as_text(self):
        window = self.background()
        self.sees("stashed", above=f"Ready.\r\n{' ' * 30}draft stashed")
        for hard in (False, True):
            self.ends_nothing(window, "a stashed draft", "Ctrl+S", hard=hard)
            self.assertEqual(self.asked, [])
        for above in ("2 drafts stashed".rjust(46), "ctrl+y to paste deleted… · draft stashed"):
            self.sees(above, above=f"Ready.\r\n{above}")
            self.ends_nothing(window, "a stashed draft", "Ctrl+S")
        self.sees("stashed drafts: 2", above=f"Ready.\r\n{' ' * 30}stashed drafts: 2")
        self.is_not_proven(lambda: window.poll() is None, 'the word "stashed"')

    def test_numbered_answers_above_an_empty_line_are_an_open_question(self):
        window = self.background()
        beside = f"{' ' * 60}medium"
        for shown in ("  1: Bad    2: Fine   3: Good   0: Dismiss", "  1: Learn more   2: Know this already   0: Dismiss"):
            self.sees(shown.split()[1], above=f"Ready.\r\nA question (optional)\r\n{shown}\r\n{beside}")
            for options in ({}, {"hard": True}):
                with self.subTest(shown, **options):
                    self.is_not_proven(lambda: window.poll() is None, "a question with numbered answers", "Answer it", **options)
        self.sees("one answer", above="one answer\r\n  1: Bad\r\nat 10: 30")
        self.is_proven()

    def background_in_a_terminal_tab(self, first="", then=""):
        window = super().background()
        self.handle = self.hosting.open("shell", ["bash", "--norc", "--noprofile"], {"PS1": "ready> ", "PATH": os.environ["PATH"]}, "terminal:1")
        self.pane = self.asks_tmux("#{pane_id}")
        self.shell = self.asks_tmux("#{pane_pid}")
        self.types(f"{first}{self.program} attach {ATTACH}{then}")
        wait_until(lambda: "manual mode on" in self.text(), "the terminal tab to show the session")
        return window

    def types(self, words):
        self.hosting.tmux("send-keys", "-l", "-t", self.pane, "--", words)
        self.hosting.tmux("send-keys", "-t", self.pane, "Enter")

    def test_text_below_the_shell_of_a_terminal_tab_ends_nothing(self):
        window = self.background_in_a_terminal_tab()
        self.draws(text="half a thought")
        wait_until(lambda: "half a thought" in self.text(), "the text")
        for hard in (False, True):
            with self.subTest(hard=hard):
                self.ends_nothing(window, "its input line in its tab of STEER-IT holds text", hard=hard)
        self.assertEqual(self.asked, [])

    def test_late_text_below_the_shell_of_a_terminal_tab_ends_nothing(self):
        window = self.background_in_a_terminal_tab()

        def typed(*_):
            self.draws(text="late words")
            wait_until(lambda: "late words" in self.text(), "the late words")
            return ""

        with mock.patch.object(restart, "_changed", typed):
            self.ends_nothing(window, "holds text")

    def test_a_terminal_tab_keeps_its_shell_and_shows_the_session_again(self):
        self.background_in_a_terminal_tab(first="alias claude='claude --model other'; ")
        locked, real = [], move._go_on

        def opens(*words):
            locked.append(self.asks_tmux("#{pane_input_off}"))
            return real(*words)

        with mock.patch.object(move, "_go_on", opens):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, locked), (0, "", ["1"]))
        self.assertIn("in the background, and its tab shows it again", out)
        self.assertNotIn("Open it", out)
        wait_until(lambda: "manual mode on" in self.text(), "the tab to show the session again")
        self.assertEqual(self.asks_tmux("#{pane_pid} #{pane_input_off} #{@steer_key}."), f"{self.shell} 0 terminal:1.")
        self.assertEqual((len(self.calls()), len(self.running()), self.notes()), (1, 1, []))
        self.assertFalse((self.root / "started by attach").exists())

    def test_a_terminal_tab_that_is_not_free_keeps_its_shell_and_takes_keys(self):
        self.background_in_a_terminal_tab(then="; cat")
        self.patched(own_tab, "FREE_WITHIN", new=0.3)
        code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"in the background, but its tab does not show it: another program runs in its tab. Open it: steer attach {NAME}", out)
        self.assertEqual(self.asks_tmux("#{pane_pid} #{pane_input_off} #{@steer_key}."), f"{self.shell} 0 terminal:1.")
        self.types("still here")
        wait_until(lambda: self.text().count("still here") == 2, "the program to answer")

    @contextlib.contextmanager
    def viewed(self, *words, shell=True, first=""):
        view = self.root / "view" / "claude"
        view.parent.mkdir(exist_ok=True)
        view.write_text(VIEW.format(python=sys.executable, root=str(self.root)))
        view.chmod(0o755)
        words = [str(view), *words]
        handle = self.handle = self.hosting.open("shell", ["bash", "--norc", "--noprofile", "-c", f"{first}{shlex.join(words)}; exit"] if shell else words, {}, "terminal:1")
        self.pane = self.asks_tmux("#{pane_id}")
        wait_until(lambda: "manual mode on" in self.text(), "the tab to show the session")
        yield
        self.hosting.close(handle)

    def sees(self, word, **drawn):
        self.draws(**drawn)
        wait_until(lambda: word in self.text(), word)

    def found(self):
        return host_tab.of(self.identity, ATTACH, NAME)

    def test_text_ends_nothing_however_the_person_opened_the_session(self):
        window = super().background()
        for words in (["attach", PART], ["agents", "--cwd", "work"], ["attach", "d0000000"], ["--model", "haiku"]):
            for shell in (True, False):
                self.draws()
                with self.subTest(words, shell=shell), self.viewed(*words, shell=shell):
                    self.sees("half a thought", text="half a thought")
                    for hard in (False, True):
                        self.ends_nothing(window, "its input line in its tab of STEER-IT holds text", *(['The tab is "shell" and runs claude agents'] if words[0] == "agents" else []), hard=hard)
                    self.assertEqual(self.asked, [])

    def is_text(self, window, *parts):
        for hard in (False, True):
            self.ends_nothing(window, "its input line in its tab of STEER-IT holds text", *parts, hard=hard)
            self.assertEqual(self.asked, [])
        code, out, err = self.an_agent()
        self.assertEqual((code, self.calls(), window.poll(), self.notes()), (1, [], None, []), out)
        self.assertIn("its input line in its tab of STEER-IT holds text", err)

    def test_text_in_a_frame_with_another_name_or_none_ends_nothing(self):
        window = self.background()
        for rule in OTHER_FRAMES:
            with self.subTest(rule):
                self.sees("half a thought", text="half a thought", rule=rule)
                self.is_text(window)
                self.sees("Empty now.", above="Empty now.", rule=rule)
                if "History" not in rule:
                    self.is_not_proven(lambda: window.poll() is None, "shows no input line of the session")

    def test_a_question_below_the_heading_of_an_old_prompt_is_not_text(self):
        window = self.background()
        heading = f"{RULE * 2} you \N{MIDDLE DOT} 1 \N{MIDDLE DOT} 22:08 {RULE * 30}"
        for shown in (f"{PROMPT}Say pear.\r\n{NAME} calls a tool\r\n", f"{PROMPT}Say pear."):
            self.sees("Say pear.", line=shown, rule=heading, cursor=(1, 8))
            for options in ({}, {"hard": True}):
                with self.subTest(shown, **options):
                    self.is_not_proven(lambda: window.poll() is None, "shows no input line of the session", "Answer the question", **options)
        self.sees("half a thought", text="half a thought", above=f"{heading}\r\n{PROMPT}Say pear.\r\n{NAME}")
        self.is_text(window)
        self.sees("a second thought", text="a second thought", rule=f"{RULE * 2} {NAME} {RULE * 30}")
        self.is_text(window)

    def test_text_in_a_view_with_another_name_or_none_ends_nothing(self):
        window = super().background()
        for words in (["attach", PART], ["agents"]):
            for rule in OTHER_FRAMES:
                self.draws()
                with self.subTest(words, rule=rule), self.viewed(*words):
                    self.sees("half a thought", text="half a thought", rule=rule)
                    self.is_text(window, f'The tab is "shell" and runs claude {words[0]}')

    def test_an_empty_line_in_a_view_with_another_name_or_none_is_a_question(self):
        window = super().background()
        for rule in OTHER_FRAMES[:2]:
            self.draws()
            with self.subTest(rule), self.viewed("agents"):
                self.sees("Empty now.", above="Empty now.", rule=rule)
                code, out, _ = self.run_it("n")
                self.assertEqual((code, len(self.asked), self.calls(), window.poll()), (0, 1, [], None), out)
                self.assertIn("text that was typed and not sent", out)
                self.assertEqual((self.an_agent()[0], self.calls(), window.poll()), (1, [], None))

    def test_grey_words_in_the_empty_line_of_the_list_are_not_text(self):
        window = super().background()
        grey = "\033[38;5;248m❯ describe a task\033[39m"
        ansi = [(f"\033[{color}m❯ describe a task\033[0m", cursor, text) for color in (37, 90) for cursor, text in (((3, 3), False), ((18, 3), True))]
        wrapped = [(f"\033[{color}m❯ describe a\033[0m\r\n{dim}\033[{color}mtask\033[0m", cursor, text) for color, dim in (("37", "\033[2m"), ("90", ""), ("38;5;248", "")) for cursor, text in (((3, 3), False), ((5, 4), True))]
        for line, cursor, text in (*ansi, *wrapped, ("\033[37m❯ describe a\033[0m\r\ntask", (3, 3), True), ("\033[37m❯ describe a\033[0m\r\n\033[90mtask\033[0m", (3, 3), True), (grey, (3, 3), False), (grey, (18, 3), True), ("\033[37m❯ \033[39mdescribe a task", (3, 3), True), ("\033[1m❯ describe a task\033[0m", (3, 3), True), ("❯ describe a task", (3, 3), True), ("\033[38;5;248m❯ \033[39mdescribe a task", (3, 3), True)):
            self.draws()
            with self.subTest(line, cursor=cursor), self.viewed("agents"):
                self.sees("describe", line=line, cursor=cursor, rule=RULE * 50)
                if text:
                    self.is_text(window, 'The tab is "shell" and runs claude agents')
                    continue
                self.assertEqual((self.run_it("n")[0], len(self.asked), self.calls(), window.poll()), (0, 1, [], None))
                self.assertEqual((self.an_agent()[0], self.calls(), window.poll()), (1, [], None))

    def lists(self, pid, name="pear"):
        path = self.root / "listed" / f"{pid}.json"
        path.write_text(json.dumps({"pid": pid, "sessionId": "other", "name": name, "kind": "interactive", "status": "idle", "cwd": str(self.root / "work")}))
        return path

    def goes_on_to_the_question(self, window):
        self.assertEqual((self.run_it("n")[0], len(self.asked), self.calls(), window.poll()), (0, 1, [], None))

    def test_text_in_a_frame_without_a_name_ends_nothing_in_each_view(self):
        window = super().background()
        for words, runs in ((["attach", "pear"], "claude attach"), (["attach", "d0000000"], "claude attach"), (["--model", "haiku"], "claude")):
            for rule in (f"{RULE * 3} History 96/100 {RULE * 20}", f"{RULE * 3} \N{UPWARDS ARROW} 16 more {RULE * 20}", RULE * 50):
                self.draws()
                with self.subTest(words, rule=rule), self.viewed(*words):
                    self.sees("half a thought", text="half a thought", rule=rule)
                    self.is_text(window, f'The tab is "shell" and runs {runs}.')
                    for name in ("pear", "pear-2"):
                        other = self.lists(os.getpid(), name)
                        self.is_text(window)
                        other.unlink()
                    self.sees("Empty now.", above="Empty now.", rule=RULE * 50)
                    self.goes_on_to_the_question(window)

    def test_text_in_the_tab_of_another_listed_session_does_not_count(self):
        window = super().background()
        self.draws()
        with self.viewed("--model", "haiku", shell=False):
            self.sees("half a thought", text="half a thought", rule=RULE * 50)
            self.is_text(window)
            other = self.lists(int(self.asks_tmux("#{pane_pid}")))
            self.goes_on_to_the_question(window)
            self.sees("a second thought", text="a second thought")
            self.is_text(window)
            other.unlink()

    def test_text_in_a_view_beside_another_listed_session_in_the_same_shell_ends_nothing(self):
        window = super().background()
        self.draws()
        with self.viewed("attach", "pear", first=f"{shlex.quote(str(self.root / 'view' / 'claude'))} --name apple & "):
            pane = next(each for each in self.hosting.panes() if each.id == self.pane)
            beside = [pid for pid, words in host_tab._views(pane, processes.every()).items() if "apple" in words]
            self.assertEqual(len(beside), 1)
            other = self.lists(beside[0], "apple")
            self.sees("half a thought", text="half a thought", rule=f"{RULE * 3} History 96/100 {RULE * 20}")
            self.is_text(window)
            other.unlink()

    def test_a_shell_command_and_a_cut_name_in_a_view_opened_with_an_older_name_end_nothing(self):
        window = super().background()
        for drawn in ({"line": "! make deploy"}, {"text": "make deploy", "name": "pl\N{HORIZONTAL ELLIPSIS}"}, {"text": "make deploy", "rule": f"{RULE * 3} Search 3/9 {RULE * 20}"}):
            self.draws()
            with self.subTest(drawn), self.viewed("attach", "pear"):
                self.sees("make deploy", **drawn)
                self.is_text(window)

    def test_only_the_heading_of_an_old_prompt_is_no_input_line(self):
        window = self.background()
        self.sees("half a thought", text="half a thought", rule=f"{RULE * 3} Search 3/9 {RULE * 20}")
        self.is_text(window)

    def test_text_in_a_view_of_a_session_with_no_part_of_its_name_does_not_count(self):
        window = super().background()
        self.draws()
        with self.viewed("attach", "pear"):
            self.sees("half a thought", text="half a thought", name="pear")
            self.is_text(window)
            other = self.lists(os.getpid())
            self.assertEqual(self.run_it("y")[0], 0)
            self.assertEqual(len(self.calls()), 1)
            other.unlink()

    def test_text_that_is_longer_than_its_frame_ends_nothing_in_a_view_too(self):
        window = super().background()
        for words in (["attach", ATTACH], ["attach", PART], ["agents"]):
            self.draws()
            with self.subTest(words), self.viewed(*words):
                self.sees("16 more", before=f"{RULE * 3} ↑ 16 more {RULE * 20}", line="  line 17\r\n  line 18")
                self.ends_nothing(window, "its input line in its tab of STEER-IT holds text")
                self.assertEqual(self.asked, [])

    def test_a_view_that_can_show_it_and_has_no_input_line_ends_nothing(self):
        window = super().background()
        for words, counts in ((["attach", PART], True), (["attach", ATTACH.upper()], True), (["attach", ATTACH[:7]], True), (["agents"], True), (["attach", "pear"], False), (["attach", "d0000000"], False), (["agents", "--json"], False)):
            self.draws()
            with self.subTest(words), self.viewed(*words):
                self.sees("Do you want", line="Do you want to go on?")
                if counts:
                    self.is_not_proven(lambda: window.poll() is None, f'the tab "shell" of STEER-IT runs claude {words[0]} and can show the session', "Answer the question that is open in that tab")
                else:
                    self.assertIsNone(self.found())

    def test_a_view_that_can_show_it_is_named_also_when_another_program_has_its_terminal_open(self):
        window = super().background()
        for words in (["agents"], ["attach", PART]):
            self.draws()
            with self.subTest(words), self.viewed(*words, first="sleep 62 & "):
                self.sees("Do you want", line="Do you want to go on?")
                self.is_not_proven(lambda: window.poll() is None, "is also open in sleep (process ", f'The tab is "shell" and runs claude {words[0]}')

    def test_a_view_of_another_session_or_of_the_list_is_not_its_tab(self):
        super().background()
        for name in ("pear", f"{NAME}-2"):
            self.draws()
            with self.subTest(name), self.viewed("agents"):
                self.assertEqual(self.found().pane, self.pane)
                self.sees(f" {name} ", name=name, text="half a thought", above=f"{RULE * 40} {NAME} {RULE}")
                self.assertIsNone(self.found())
        with self.viewed("agents"):
            drawn = self.root / "drawn"
            drawn.write_text(f"{NAME} Ready.\r\n{RULE * 40}\r\n{PROMPT}describe a task\r\n{RULE * 40}\r\n enter to open")
            drawn.rename(self.root / "screen")
            wait_until(lambda: "describe a task" in self.text(), "the list")
            self.assertIsNone(self.found())

    def test_a_view_that_is_not_clear_does_not_hide_the_tab_that_shows_it(self):
        self.background()
        shown = self.pane
        with self.viewed("agents"), mock.patch.object(host_tab, "_framed", return_value=None):
            self.assertEqual(self.found().pane, shown)
        with self.viewed("agents"), self.assertRaisesRegex(restart.SourceError, "2 tabs of STEER-IT show it"):
            self.found()

    def test_a_view_stays_open_and_takes_keys_after_the_restart(self):
        super().background()
        with self.viewed("agents"):
            shell = self.asks_tmux("#{pane_pid}")
            code, out, err = self.run_it("y")
            self.assertEqual((code, err), (0, ""))
            self.assertIn(f"in the background, and its tab stays open without it. Open it: steer attach {NAME}", out)
            self.assertEqual(self.asks_tmux("#{pane_pid} #{pane_input_off} #{@steer_key}."), f"{shell} 0 terminal:1.")
            self.assertEqual((len(self.calls()), len(self.running()), self.notes()), (1, 1, []))

    def test_no_command_goes_into_the_list_of_a_shell_that_can_take_one(self):
        super().background()
        with self.viewed("agents"), mock.patch.object(own_tab, "within", side_effect=AssertionError("typed into the list")):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("its tab stays open without it", out)

    def test_a_server_that_only_began_with_the_attach_does_not_stop_the_new_start(self):
        super().background()
        other = ["tmux", "-S", str(self.root / "other"), "-f", os.devnull]
        subprocess.run([*other, "new-session", "-d", str(self.program), "attach", ATTACH], check=True, timeout=10)
        self.addCleanup(subprocess.run, [*other, "kill-server"], timeout=10, check=False)
        subprocess.run([*other, "new-window", "-d", "sleep", "60"], check=True, timeout=10)
        self.patched(restart, "DETACHES_WITHIN", new=2.0)
        code, _, err = self.run_it("y")
        self.assertEqual((code, err, len(self.calls()), len(self.running())), (0, "", 1, 1))

    def test_only_a_program_that_is_the_attach_counts_as_one(self):
        shows = ["attach", ATTACH]
        for words in (["claude", *shows], ["/opt/bin/claude", *shows], ["/usr/bin/node", "/opt/bin/claude", *shows], ["node", "--title=x", "/opt/bin/claude", *shows]):
            self.assertTrue(host_tab.attaches(words, self.identity), words)
        for words in (["tmux", "new-session", "claude", *shows], ["SCREEN", "claude", *shows], ["node", "other.js", "claude", *shows], ["claude", "attach", "d0000000"], shows, []):
            self.assertFalse(host_tab.attaches(words, self.identity), words)

    def test_text_that_comes_after_the_last_look_ends_nothing(self):
        window = self.background()

        def typed(*_):
            self.draws(text="late words")
            wait_until(lambda: "late words" in self.text(), "the late words")
            return ""

        with mock.patch.object(restart, "_changed", typed):
            self.ends_nothing(window, "holds text")

    def test_a_question_word_at_the_input_line_is_named_and_one_in_the_conversation_is_not(self):
        window = self.background()
        self.sees("trust", above="I trust this plan. Do you want to go on?")
        self.assertNotIn(restart.UNSENT, restart.look(NAME).unknown)
        self.is_proven()
        self.draws()
        drawn = (self.root / "screen").read_text()
        (self.root / "screen").write_text(drawn.replace("manual mode on", "Esc to cancel"))
        wait_until(lambda: "Esc to cancel" in self.text(), "the new screen")
        self.is_not_proven(lambda: window.poll() is None, "words that Claude Code uses in a question")

    def text_in_a_second_view(self, window, title='"shell"'):
        for words, rule in SECOND_VIEWS:
            self.draws()
            with self.subTest(words), self.viewed(*words):
                self.sees("Empty now.", above="Empty now.", rule=RULE * 50)
                self.goes_on_to_the_question(window)
                self.sees("draft stashed", above=f"Ready.\r\n{' ' * 30}draft stashed", rule=RULE * 50)
                self.ends_nothing(window, "shows a stashed draft above the input line", "Ctrl+S", f'The tab is {title} and runs claude {words[0]}')
                self.assertEqual(self.asked, [])
                self.sees("half a thought", text="half a thought", rule=rule)
                self.is_text(window, f'The tab is {title} and runs claude {words[0]}')
                self.assertIn("in the background already", move.look(self.identity).why_not)

    def test_text_in_a_second_view_ends_nothing_when_the_first_was_stopped(self):
        window = self.background_in_a_terminal_tab()
        self.hosting.tmux("send-keys", "-t", self.pane, "C-z")
        wait_until(lambda: "Stopped" in self.text(), "the first view to stop")
        self.assertIn("waits behind", host_tab.read(self.found(), NAME).doubt)
        self.text_in_a_second_view(window, SECOND_SHELL)

    def test_text_in_a_second_view_ends_nothing_when_the_first_holds_the_note_of_a_restart(self):
        window = self.background()
        self.assertEqual(host_tab.hold(self.found(), NAME, ATTACH), "")
        self.assertEqual(host_tab.read(self.found(), NAME).doubt, host_tab.HALF_WAY)
        self.text_in_a_second_view(window)

    def test_text_in_a_second_view_ends_nothing_when_the_tab_in_herdr_cannot_be_read(self):
        window = super().background()
        self.patched(own_tab, "of", return_value=own_tab.Tab("w1:p1", os.getpid(), move._began(os.getpid())))
        self.text_in_a_second_view(window)

    def test_an_empty_line_in_herdr_counts_only_for_the_tab_in_herdr_that_shows_the_session(self):
        window = super().background()
        self.patched(own_tab, "of", return_value=own_tab.Tab("w1:p1", os.getpid(), move._began(os.getpid())))
        self.screen.side_effect = None
        with self.viewed("agents"):
            self.sees("half a thought", text="half a thought", rule=RULE * 50)
            self.screen.return_value = ("", "w1:p2")
            self.is_text(window, 'The tab is "shell" and runs claude agents')
            self.screen.return_value = ("", "w1:p1")
            self.goes_on_to_the_question(window)

    def test_an_empty_line_in_the_first_tab_is_enough(self):
        window = self.background()
        with self.viewed("attach", "pear"), mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")):
            self.sees("half a thought", text="half a thought", rule=OTHER_FRAMES[2])
            self.goes_on_to_the_question(window)

    def a_draft_ends_nothing(self, window, in_two_tabs=()):
        above, queued = f"Ready.\r\n{' ' * 30}draft stashed", "\033[38;5;248m❯ \033[2m\033[39mPress up to edit queued messages\033[0m"
        for rule in (None, *OTHER_FRAMES[:2], f"{RULE * 40} pl\N{HORIZONTAL ELLIPSIS} {RULE}"):
            says = in_two_tabs if in_two_tabs and rule is None else ("shows a stashed draft above the input line. Bring the draft back with Ctrl+S",)
            for drawn in ({}, {"cursor": (9, 4)}, {"line": queued, "cursor": (3, 4)}):
                with self.subTest(rule=rule, drawn=drawn):
                    self.sees("draft stashed", above=above, rule=rule, **drawn)
                    for hard in (False, True):
                        self.ends_nothing(window, *says, hard=hard)
                        self.assertEqual(self.asked, [])
                    code, _, err = self.an_agent()
                    self.assertEqual((code, self.calls(), window.poll(), self.notes()), (1, [], None, []), err)
                    for each in says:
                        self.assertIn(each, err)
                    self.sees("Empty now.", above="Empty now.", rule=rule)

    def test_a_draft_in_a_frame_with_any_name_ends_nothing(self):
        self.a_draft_ends_nothing(self.background())

    def test_a_draft_in_a_second_view_with_any_name_ends_nothing_when_the_first_was_stopped(self):
        window = self.background_in_a_terminal_tab()
        self.hosting.tmux("send-keys", "-t", self.pane, "C-z")
        wait_until(lambda: "Stopped" in self.text(), "the first view to stop")
        with self.viewed("attach", "pear"):
            self.a_draft_ends_nothing(window, (f"The tab {SECOND_SHELL} shows a stashed draft above its input line: bring it back with Ctrl+S there", f"STEER-IT cannot see if there is unsent text in the tab {SECOND_SHELL.replace('number 2', 'number 1')}.", FIRST_LOOK))

    def types_late(self, **drawn):
        def typed(*_):
            self.sees("late words", text="late words", **drawn)
            return ""

        return mock.patch.object(restart, "_changed", typed)

    def late_text_in_a_second_view(self, window):
        for words in (["attach", PART], ["agents"], ["attach", "pear"]):
            for rule in (RULE * 50, OTHER_FRAMES[2]):
                self.draws(rule=rule)
                with self.subTest(words, rule=rule), self.viewed(*words), self.types_late(rule=rule):
                    self.ends_nothing(window, "holds text")
                    self.assertEqual(self.asks_tmux("#{pane_input_off}"), "0")

    def test_late_text_in_a_second_view_ends_nothing_when_the_first_was_stopped(self):
        window = self.background_in_a_terminal_tab()
        self.hosting.tmux("send-keys", "-t", self.pane, "C-z")
        wait_until(lambda: "Stopped" in self.text(), "the first view to stop")
        self.late_text_in_a_second_view(window)

    def test_late_text_in_a_second_view_ends_nothing_when_herdr_shows_the_session(self):
        window = super().background()
        self.patched(own_tab, "of", return_value=own_tab.Tab("w1:p1", os.getpid(), move._began(os.getpid())))
        self.late_text_in_a_second_view(window)

    def test_late_text_in_a_second_view_ends_nothing_when_the_first_shows_an_empty_line(self):
        window = self.background()
        with mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")):
            self.late_text_in_a_second_view(window)

    def test_a_late_draft_in_a_second_view_ends_nothing(self):
        window = self.background()

        def stashed(*_):
            self.sees("draft stashed", above=f"Ready.\r\n{' ' * 30}draft stashed", rule=RULE * 50)
            return ""

        self.draws(rule=RULE * 50)
        with mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")), self.viewed("attach", PART), mock.patch.object(restart, "_changed", stashed):
            self.ends_nothing(window, "shows a stashed draft above the input line")

    def test_one_more_late_draft_in_a_second_view_ends_nothing(self):
        window = self.background()
        above = f"Ready.\r\n{' ' * 30}"

        def stashed(*_):
            self.sees("2 drafts stashed", above=f"{above}2 drafts stashed", rule=RULE * 50)
            return ""

        self.draws(rule=RULE * 50)
        with mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")), self.viewed("attach", PART), mock.patch.object(restart, "_changed", stashed):
            self.sees("draft stashed", above=f"{above}draft stashed", rule=RULE * 50)
            self.ends_nothing(window, "shows a stashed draft above the input line")
            self.assertEqual(self.asks_tmux("#{pane_input_off}"), "0")

    def test_a_tab_that_begins_to_show_the_session_after_the_keys_are_off_ends_nothing(self):
        window = self.background()
        self.draws(rule=RULE * 50)
        with mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")), self.viewed("attach", PART):
            first, real = (self.handle, self.pane), host_tab.lock

            def locks(views):
                why = real(views)
                self.enterContext(self.viewed("agents"))
                self.handle, self.pane = first
                return why

            with mock.patch.object(host_tab, "lock", locks):
                self.ends_nothing(window, "began to show it in this moment", "Run the command again")

    def goes_on_beside_a_view(self, text):
        self.background()
        locked, real = [], restart._end

        def ends(*words):
            locked.append(self.asks_tmux("#{pane_input_off}"))
            return real(*words)

        with mock.patch.object(host_tab, "read", return_value=host_tab.Screen("Ready.")), self.viewed("agents"), mock.patch.object(restart, "_end", ends):
            self.sees(text or RULE * 50, text=text, rule=RULE * 50)
            code, _, err = self.run_it("y")
            self.assertEqual((code, locked, self.asks_tmux("#{pane_input_off}")), (0, ["1"], "0"), err)

    def test_a_second_view_takes_no_keys_until_the_session_goes_on(self):
        self.goes_on_beside_a_view("")

    def test_older_text_in_a_view_beside_the_tab_with_the_empty_line_stops_nothing(self):
        self.goes_on_beside_a_view("older words")

    def test_an_engine_that_does_not_answer_at_the_last_look_opens_each_view_again(self):
        window = super().background()
        self.draws(rule=RULE * 50)
        with self.viewed("attach", PART), mock.patch.object(restart, "_changed", lambda *_: self.patched(engine.TmuxEngine, "drawn", side_effect=engine.EngineError("tmux capture-pane failed")) and ""):
            self.ends_nothing(window, "cannot see if")
            self.assertEqual(self.asks_tmux("#{pane_input_off}"), "0")

    def test_an_empty_name_in_the_list_is_not_the_name_of_a_frame(self):
        window = super().background()
        self.draws()
        with self.viewed("attach", "pear"):
            self.sees("half a thought", text="half a thought", rule=RULE * 50)
            self.addCleanup(self.lists(os.getpid(), "").unlink)
            self.is_text(window)

    def test_two_tabs_with_the_session_end_nothing(self):
        window = self.background()
        self.opens_a_tab()
        self.ends_nothing(window, f"2 tabs of STEER-IT show it. {FIRST_LOOK}: {BOTH}, and run the command again")

    def in_two_tabs(self, title, *said, **drawn):
        window = self.background()
        self.draws(**drawn, screen="second")
        second = self.opens_a_tab(title, "second")
        self.assertNotEqual(self.text(), self.text(second))
        for hard in (False, True):
            self.ends_nothing(window, f"2 tabs of STEER-IT show it. {' '.join(said)} {FIRST_LOOK}", hard=hard)
            self.assertEqual(self.asked, [])

    def test_text_only_in_the_second_of_two_tabs_with_one_title_is_found_there(self):
        self.in_two_tabs(NAME, f"The tab {SECOND} holds text in its input line: send or clear it there.", text="half a thought")

    def test_a_stashed_draft_only_in_the_second_of_two_tabs_with_one_title_is_found_there(self):
        self.in_two_tabs(NAME, f"The tab {SECOND} shows a stashed draft above its input line: bring it back with Ctrl+S there, then send or clear it.", above=f"Ready.\r\n{' ' * 30}draft stashed")

    def test_two_stashed_drafts_in_the_second_of_two_tabs_are_counted(self):
        self.in_two_tabs(NAME, f"The tab {SECOND} shows 2 stashed drafts above its input line: bring each one back with Ctrl+S there, then send or clear it.", above=f"Ready.\r\n{' ' * 28}2 drafts stashed")

    def test_text_and_a_stashed_draft_in_the_second_of_two_tabs_are_both_named(self):
        self.in_two_tabs(NAME, f"The tab {SECOND} holds text in its input line: send or clear it there. The tab {SECOND} shows a stashed draft above its input line: bring it back with Ctrl+S there, then send or clear it.", text="half a thought", above=f"Ready.\r\n{' ' * 30}draft stashed")

    def test_a_third_tab_that_can_show_the_session_is_named_with_its_text_or_as_not_seen(self):
        window = super().background()
        self.draws(screen="second")
        self.opens_a_tab(screen="second")
        self.opens_a_tab(screen="second")
        third = 'the tab "shell", which runs claude agents and can show this session or another one'
        with self.viewed("agents"):
            self.sees("half a thought", text="half a thought", rule=RULE * 50)
            self.ends_nothing(window, f"2 tabs of STEER-IT show it. T{third[1:]}, holds text in its input line: send or clear it there. {FIRST_LOOK}")
            self.sees("Do you want to go on?", line="Do you want to go on?", rule="")
            self.ends_nothing(window, f"2 tabs of STEER-IT show it. STEER-IT cannot see if there is unsent text in {third}. {FIRST_LOOK}")
            self.sees("something stashed", above="Ready.\r\nsomething stashed", rule=RULE * 50)
            self.ends_nothing(window, f"2 tabs of STEER-IT show it. STEER-IT cannot see if there is unsent text in {third}. {FIRST_LOOK}: {BOTH}, and run the command again")
            with mock.patch.object(host_tab, "every_view", side_effect=restart.SourceError("a tab closed")):
                self.ends_nothing(window, f"STEER-IT cannot see if there is unsent text in the other tabs. {FIRST_LOOK}")

    def test_a_third_tab_with_an_old_name_at_a_menu_is_named_as_not_seen(self):
        window = super().background()
        self.draws(screen="second")
        self.opens_a_tab(screen="second")
        self.opens_a_tab(screen="second")
        with self.viewed("attach", "pear"):
            self.sees("Do you want to go on?", line="Do you want to go on?", rule="")
            self.ends_nothing(window, 'cannot see if there is unsent text in the tab "shell", which runs claude attach and can show this session or another one.')

    def test_a_third_tab_with_an_empty_line_and_a_doubt_is_named_as_not_seen(self):
        window = super().background()
        self.draws(screen="second")
        self.opens_a_tab(screen="second")
        self.opens_a_tab(screen="second")
        third = 'cannot see if there is unsent text in the tab "shell"'
        with self.viewed("agents"):
            self.sees("edit queued", line=f"{PROMPT}\033[2mPress up to edit queued messages\033[0m", rule=RULE * 50)
            self.ends_nothing(window, third)
            self.sees("1: Bad", above="How is it?\r\n  1: Bad    2: Fine   3: Good   0: Dismiss", rule=RULE * 50)
            self.ends_nothing(window, third)
            self.sees("Nothing here", above="Nothing here", rule=RULE * 50)
            self.assertNotIn('"shell"', self.refused(window))

    def test_a_third_tab_with_the_id_of_another_session_at_a_menu_is_not_named(self):
        window = super().background()
        self.draws(screen="second")
        self.opens_a_tab(screen="second")
        self.opens_a_tab(screen="second")
        other = self.lists(os.getpid(), "pear")
        self.addCleanup(other.unlink)
        other.write_text(json.dumps(json.loads(other.read_text()) | {"sessionId": "0a1b2c3d-other"}))
        with self.viewed("attach", "0a1b2c3d"):
            self.sees("Do you want to go on?", line="Do you want to go on?", rule="")
            self.assertNotIn('"shell"', self.refused(window))

    def refused(self, window):
        code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls(), window.poll()), (1, [], None), err)
        self.assertIn("2 tabs of STEER-IT show it.", err)
        return err

    def test_text_in_a_list_that_shows_the_session_says_what_runs_there(self):
        window = super().background()
        self.draws(screen="second")
        self.opens_a_tab(screen="second")
        with self.viewed("agents"):
            self.sees("half a thought", text="half a thought")
            self.ends_nothing(window, f'2 tabs of STEER-IT show it. The tab "shell", which runs claude agents and can show this session or another one, holds text in its input line: send or clear it there. {FIRST_LOOK}')

    def test_text_in_a_view_is_named_when_one_look_at_the_tabs_failed(self):
        window = super().background()
        with self.viewed("agents"):
            self.sees("half a thought", text="half a thought", rule=RULE * 50)
            with mock.patch.object(host_tab, "of", side_effect=restart.SourceError("a tab closed")):
                self.ends_nothing(window, "holds text", 'The tab is "shell" and runs claude agents')

    def test_a_second_tab_with_a_title_of_its_own_is_named_by_the_title(self):
        self.in_two_tabs("pear", 'The tab "pear" holds text in its input line: send or clear it there.', text="half a thought")

    def test_a_menu_in_the_second_of_two_tabs_is_never_called_empty(self):
        self.in_two_tabs(NAME, f"STEER-IT cannot see if there is unsent text in the tab {SECOND}.", line="Do you want to go on?")

    def test_two_tabs_stop_a_half_finished_restart_with_the_same_advice(self):
        self.killed_before_the_start()
        self.touch("clings")
        self.draws(text="half a thought", screen="second")
        second = self.opens_a_tab(screen="second")
        code, _, err = self.run_it()
        self.assertEqual((code, self.calls(), len(self.notes())), (1, [], 1))
        self.assertIn(f"STEER-IT did not open {NAME} again: 2 tabs of STEER-IT show it. The tab {SECOND} holds text in its input line: the session ended, so copy the text before you close that tab. The tab {SECOND.replace('number 2', 'number 1')} shows the note of a restart that did not come to its end. Keep that tab, because STEER-IT opens the session there. {FIRST_LOOK}: {BOTH}. Unsent text in a tab is not saved. The conversation is saved.", err)
        self.assertNotIn("send or clear", err)
        self.draws(text="half a thought", above=f"Ready.\r\n{' ' * 30}draft stashed", screen="second")
        wait_until(lambda: "stashed" in self.text(second), "the draft")
        code, _, err = self.run_it()
        self.assertEqual((code, self.calls(), len(self.notes())), (1, [], 1))
        self.assertIn(f"The tab {SECOND} shows a stashed draft above its input line: the session ended, so copy the text and clear the line, then try Ctrl+S there to bring it back, and copy it before you close that tab.", err)

    def test_text_in_both_tabs_with_the_session_is_named_for_each(self):
        window = self.background()
        self.opens_a_tab()
        self.sees("half a thought", text="half a thought")
        self.ends_nothing(window, *(f'The tab "{NAME}" (number {number} of 2 with this title, from the left) holds text in its input line' for number in (1, 2)), FIRST_LOOK)

    def test_an_engine_that_does_not_answer_ends_nothing(self):
        window = self.background()
        with mock.patch.object(engine.TmuxEngine, "panes", side_effect=engine.EngineError("tmux list-panes failed")):
            self.ends_nothing(window, "cannot see if a tab of STEER-IT shows it", "tmux list-panes failed")

    def test_a_killed_restart_leaves_a_text_and_the_next_one_opens_it_once_in_that_tab(self):
        self.killed(restart, "_still_ended", dies).wait(5)
        wait_until(lambda: f"steer restart {NAME}" in self.text(), "the text in the tab")
        self.assertEqual(self.calls(), [])
        self.assertNotIn(self.identity, self.asks_tmux("#{pane_start_command}"))
        self.hosting.tmux("send-keys", "-t", self.pane, "C-c", "C-\\", "C-z", "x", "Enter")
        code, out, err = self.run_it()
        self.assertEqual((code, err, self.asked), (0, "", []))
        self.assertIn("in the background, and its tab shows it again", out)
        self.shows_it()

    def test_a_tab_that_closed_in_the_meantime_is_named(self):
        self.background()
        real = move._go_on

        def closes(*words):
            self.hosting.close(self.handle)
            return real(*words)

        with mock.patch.object(move, "_go_on", closes):
            code, out, err = self.run_it("y")
        self.assertEqual((code, err, len(self.running())), (0, "", 1))
        self.assertIn(f"but its tab does not show it: its tab closed. Open it: steer attach {NAME}", out)

    def test_a_session_that_did_not_end_keeps_the_text_and_hard_goes_on_there(self):
        self.touch("deaf")
        self.background()
        code, _, err = self.run_it("y")
        self.assertEqual((code, self.calls()), (1, []))
        self.assertIn(f"steer restart {NAME} --hard", err)
        self.assertIn(f"steer restart {NAME}", self.text())
        code, _, err = self.run_it("y", hard=True)
        self.assertEqual((code, err), (0, ""))
        self.shows_it()

    def test_a_program_that_still_shows_the_session_stops_the_new_start(self):
        window = self.background()
        self.touch("clings")
        self.patched(restart, "DETACHES_WITHIN", new=0.3)
        with subprocess.Popen([str(self.program), "attach", ATTACH], stdout=subprocess.DEVNULL) as other:
            code, _, err = self.run_it("y")
            self.assertEqual((code, self.calls(), len(self.notes())), (1, [], 1))
            self.assertIn(f"the process {other.pid} can still show it", err)
            other.kill()
        window.wait(5)
        (self.root / "clings").unlink()
        self.assertEqual(self.run_it()[0], 0)
        self.shows_it()

    def test_a_window_that_opened_it_by_another_word_stops_the_new_start_too(self):
        super().background()
        view = self.root / "view" / "claude"
        view.parent.mkdir()
        view.write_text(VIEW.format(python=sys.executable, root=str(self.root)))
        view.chmod(0o755)
        self.draws()
        self.patched(restart, "DETACHES_WITHIN", new=0.3)
        for sessions, stopped, opens in ((), False, False), ((f"{NAME}-1",), False, True), ((f"{NAME}-1",), True, False):
            with self.subTest(sessions=sessions, stopped=stopped), mock.patch.object(restart, "_others", return_value=[{"name": name, "sessionId": name} for name in sessions]):
                before = len(self.calls())
                with subprocess.Popen([str(view), "attach", PART], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as other:
                    wait_until(lambda other=other: PART in Path(f"/proc/{other.pid}/cmdline").read_text(), "the other window")
                    if stopped:
                        other.send_signal(signal.SIGSTOP)
                        wait_until(lambda other=other: processes.every()[other.pid].state in processes.STOPPED, "the other window to stop")
                    code, _, err = self.run_it("y")
                    other.kill()
                if opens:
                    self.assertEqual((code, err, len(self.calls()), self.notes()), (0, "", before + 1, []))
                    continue
                self.assertEqual((code, len(self.calls()), len(self.notes())), (1, before, 1), err)
                self.assertIn(f"the process {other.pid} can still show it", err)
                code, _, err = self.run_it()
                self.assertEqual((code, err, len(self.calls()), len(self.running()), self.notes()), (0, "", before + 1, 1, []))

    def test_a_window_of_another_run_of_these_tests_does_not_stop_the_new_start(self):
        look = "from tests import test_host_tab as run; print(run.ATTACH, run.PART, run.NAME, run.test_move.IDENTITY)"
        attach, part, name, identity = subprocess.run([sys.executable, "-c", look], env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, capture_output=True, text=True, timeout=30, check=True).stdout.split()
        self.assertNotEqual(identity, FIRST_IDENTITY)
        self.killed_before_the_start()
        view = self.root / "view" / "claude"
        view.parent.mkdir()
        view.write_text(VIEW.format(python=sys.executable, root=str(self.root)))
        view.chmod(0o755)
        for words in (("attach", attach), ("attach", part), ("attach", name), ("stop", attach)):
            other = subprocess.Popen([str(view), *words], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            self.addCleanup(other.wait)
            self.addCleanup(other.kill)
            wait_until(lambda other=other, words=words: words[1] in Path(f"/proc/{other.pid}/cmdline").read_text(), "the other window")
        self.patched(restart, "DETACHES_WITHIN", new=0.3)
        code, _, err = self.run_it()
        self.assertEqual((code, err), (0, ""))
        self.shows_it()
        code, _, err = self.run_it("y")
        self.assertEqual((code, err, len(self.calls()), len(self.running()), self.notes()), (0, "", 2, 1, []))

    @contextlib.contextmanager
    def window(self, words, settings):
        with subprocess.Popen(words, env={**os.environ, "CLAUDE_CONFIG_DIR": str(settings)}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as running:
            try:
                yield running
            finally:
                running.kill()

    def test_a_window_with_another_list_of_sessions_does_not_stop_the_new_start(self):
        self.killed_before_the_start()
        view = self.root / "view" / "claude"
        view.parent.mkdir()
        view.write_text(VIEW.format(python=sys.executable, root=str(self.root)))
        view.chmod(0o755)
        other, link, shares = self.root / "other", self.root / "link", self.root / "shares"
        other.mkdir()
        shares.mkdir()
        (shares / "jobs").symlink_to(Path(os.environ["CLAUDE_CONFIG_DIR"], "jobs"))
        link.symlink_to(os.environ["CLAUDE_CONFIG_DIR"])
        self.patched(restart, "DETACHES_WITHIN", new=0.3)
        for place, opens in ((link, False), (shares, False), (self.root / "missing", False), (Path("other"), False), (other, True)):
            with self.subTest(place.name), self.window([str(view), "attach", NAME], place) as window:
                wait_until(lambda window=window: NAME in Path(f"/proc/{window.pid}/cmdline").read_text(), "the other window")
                code, _, err = self.run_it()
                window.kill()
                if opens:
                    self.assertEqual((code, err, len(self.calls()), self.notes()), (0, "", 1, []))
                else:
                    self.assertEqual((code, self.calls(), len(self.notes())), (1, [], 1))
                    self.assertIn(f"the process {window.pid} can still show it", err)
        self.assertFalse(host_tab.has_another_list(window.pid))

    def sleeping(self, pid):
        return [each.pid for each in processes.tree(pid, processes.every()) if Path(f"/proc/{each.pid}/comm").read_text() == "sleep\n"]

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_window_that_sees_other_folders_than_steer_it_proves_no_other_list(self):
        other = self.root / "other"
        other.mkdir()
        for walls, proven in (([], True), (["bwrap", "--die-with-parent", "--bind", "/", "/", "--dev-bind", "/dev", "/dev"], False)):
            with self.subTest(walls=walls), self.window([*walls, "sleep", "60"], other) as window:
                wait_until(lambda window=window: self.sleeping(window.pid), "the program")
                self.assertEqual(host_tab.has_another_list(self.sleeping(window.pid)[0]), proven)

    def test_an_environment_or_a_folder_that_can_mean_the_same_list_proves_no_other_list(self):
        ours, shares = Path(os.environ["CLAUDE_CONFIG_DIR"]), self.root / "shares"
        process = self.root / "processes" / "7"
        (process / "ns").mkdir(parents=True)
        (process / "ns" / "mnt").symlink_to(os.readlink("/proc/self/ns/mnt"))
        (process / "root").symlink_to("/")
        (process / "cwd").symlink_to(self.root)
        shares.mkdir()
        (self.root / "other").mkdir()
        (ours / "projects").mkdir(exist_ok=True)
        (shares / "projects").symlink_to(ours / "projects")
        self.patched(processes, "PROCESSES", new=process.parent)
        for places, proven in (((self.root / "other",), True), ((ours, self.root / "other"), False), ((shares,), False)):
            with self.subTest(places=places):
                (process / "environ").write_text("".join(f"CLAUDE_CONFIG_DIR={place}\0" for place in places))
                self.assertEqual(host_tab.has_another_list(7), proven)
        (process / "root").unlink()
        (process / "root").symlink_to(self.root)
        (process / "environ").write_text(f"CLAUDE_CONFIG_DIR={self.root / 'other'}\0")
        self.assertFalse(host_tab.has_another_list(7))

    def test_settings_that_can_name_another_folder_prove_no_other_list(self):
        ours, other, work, managed = Path(os.environ["CLAUDE_CONFIG_DIR"]), self.root / "other", self.root / "work", self.root / "managed"
        (work / "below").mkdir(parents=True)
        self.patched(host_tab, "MANAGED", new=managed)
        moves, fine = json.dumps({"env": {"CLAUDE_CONFIG_DIR": str(ours)}}), json.dumps({"env": {"LANG": "C"}})
        cases = (
            (other / "settings.json", fine, True),
            (other / "settings.json", moves, False),
            (other / "settings.json", json.dumps({"env": {"HOME": str(self.root)}}), False),
            (other / "settings.json", "{", False),
            (other / "settings.json", "[]", False),
            (other / "settings.json", json.dumps({"env": None}), False),
            (other / "settings.local.json", moves, False),
            (other / "remote-settings.json", "{}", False),
            (ours / "settings.json", moves, False),
            (work / ".claude" / "settings.json", moves, False),
            (work / "below" / ".claude" / "settings.local.json", moves, False),
            (managed / "managed-settings.json", "{}", False),
        )
        with subprocess.Popen(["sleep", "60"], env={**os.environ, "CLAUDE_CONFIG_DIR": str(other)}, cwd=work / "below") as window:
            self.addCleanup(window.kill)
            for path, text, proven in cases:
                with self.subTest(file=str(path.relative_to(self.root)), text=text):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    before = path.read_text() if path.exists() else None
                    path.write_text(text)
                    self.assertEqual(host_tab.has_another_list(window.pid), proven)
                    path.unlink()
                    if before is not None:
                        path.write_text(before)
                    if path.parent == managed:
                        managed.rmdir()
            self.assertTrue(host_tab.has_another_list(window.pid))
            window.kill()
        with self.window([sys.executable, "-c", "import time; time.sleep(60)", "--settings=x"], other) as window:
            wait_until(lambda: b"--settings" in Path(f"/proc/{window.pid}/cmdline").read_bytes(), "the program")
            self.assertFalse(host_tab.has_another_list(window.pid))

    def test_a_tab_with_another_list_of_sessions_is_not_its_tab(self):
        self.background()
        self.draws(text="half a thought", screen="second")
        view = self.root / "view" / "claude"
        view.parent.mkdir()
        view.write_text(VIEW.format(python=sys.executable, root=str(self.root)).replace('"screen"', '"second"'))
        view.chmod(0o755)
        (self.root / "other").mkdir()
        other = self.hosting.open(NAME, [str(view), "attach", NAME], {"CLAUDE_CONFIG_DIR": str(self.root / "other")}, "terminal:2")
        wait_until(lambda: "half a thought" in self.text(other), "the other tab")
        self.assertEqual(self.run_it("y")[::2], (0, ""))
        self.shows_it()
        self.assertIn("half a thought", self.text(other))

    def test_each_word_that_can_open_it_counts_and_no_word_of_another_session(self):
        others = [{"name": "pear"}, {"name": "plum"}, {"name": "lum-7"}, {"name": None}, {}, {"name": "kiwi", "sessionId": "2f00"}, {"name": "plum-2", "sessionId": self.identity}]
        yes, no, only_stopped = (True, True), (False, False), (False, True)
        for word, counts in (("plum-2", yes), ("PLUM", no), ("lu", only_stopped), ("M-2", yes), ("2", only_stopped), ("lum-7", no), (ATTACH, yes), (ATTACH.upper(), yes), (ATTACH[:5], yes), ("pear", no), ("d0000000", no), ("plum-22", no)):
            for stopped in (False, True):
                with self.subTest(word, stopped=stopped):
                    self.assertEqual(host_tab.can_open(["/opt/bin/claude", "attach", word], self.identity, "plum-2", lambda: others, stopped), counts[stopped])
        self.assertTrue(host_tab.can_open(["claude", "attach", "--debug", "lu"], self.identity, "plum-2", list))
        self.assertTrue(host_tab.can_open(["claude", "attach", "plum"], self.identity, "plum", lambda: others))
        for words in (["claude", "attach"], ["claude", "agents"], ["claude", "stop", "plum-2"], ["tmux", "new", "claude", "attach", "plum-2"], []):
            self.assertFalse(host_tab.can_open(words, self.identity, "plum-2", list), words)

    def test_a_tab_that_comes_back_does_not_start_a_session_that_waits_for_a_restart(self):
        tab = kept_tabs.Tab("claude", NAME, f"claude:{ATTACH}", str(self.root / "work"), ATTACH)
        self.assertEqual(kept_tabs._again(tab)[0], ["claude", "attach", ATTACH])
        self.killed(restart, "_still_ended", dies).wait(5)
        words = kept_tabs._again(tab)[0]
        self.assertNotIn("attach", words)
        self.assertIn(f"steer restart {NAME}", words[-1])
        (place,) = self.notes()
        with mock.patch.object(half_way.turn_end, "read", return_value={"at": seen.read(place)["at"] + half_way.LIVES_ON + 1}):
            self.assertEqual(kept_tabs._again(tab)[0], ["claude", "attach", ATTACH])
        self.assertEqual(self.run_it()[0], 0)
        self.assertEqual(kept_tabs._again(tab)[0], ["claude", "attach", ATTACH])

    def test_a_role_of_the_list_in_the_background_says_why_nothing_ends(self):
        window = self.background()
        with mock.patch.object(restart, "_entry", return_value={"name": NAME, "role": "worker"}):
            self.ends_nothing(window, "it runs in the background, and there STEER-IT cannot keep the role that the list has for it")

    def test_the_lock_takes_no_key_and_ends_by_itself(self):
        self.background()
        self.hosting.lock(self.pane, 1)
        self.assertEqual(self.asks_tmux("#{pane_input_off}"), "1")
        wait_until(lambda: self.asks_tmux("#{pane_input_off}") == "0", "the lock to end")

    def test_the_timer_of_an_older_lock_does_not_open_a_newer_one(self):
        self.background()
        self.hosting.lock(self.pane, 1)
        self.hosting.lock(self.pane, 60)
        self.hosting.tmux("run-shell", "-b", "-d", "2", "-C", f"set -p -t {self.pane} @later 1")
        wait_until(lambda: self.asks_tmux("#{@later}") == "1", "the time of the older lock to be over")
        self.assertEqual(self.asks_tmux("#{pane_input_off}"), "1")
        self.hosting.unlock(self.pane)
        self.assertEqual(self.asks_tmux("#{pane_input_off}"), "0")


class WithoutAnEngine(Killing):
    def test_no_engine_means_no_tab(self):
        os.environ["HERDR_ENV"] = ""
        self.assertFalse((engine.folder() / "engine").exists())
        self.assertIsNone(host_tab.of(test_move.IDENTITY, ATTACH, NAME))
        with mock.patch.dict(os.environ, {"PATH": str(self.root)}):
            self.assertIsNone(host_tab.of(test_move.IDENTITY, ATTACH, NAME))


if __name__ == "__main__":
    unittest.main()
