import contextlib
import io
import json
import os
import subprocess
import unittest
from unittest import mock

from steer_it import caller, claude, cockpit_log, cockpit_tab, cockpit_words, engine, home, host_tab, kept_tabs
from tests import test_cockpit_state, test_host_tab, test_killed_restart
from tests.test_caller import STEER
from tests.test_cockpit_state import Agent
from tests.test_engine import wait_until
from tests.test_host_tab import NEW_ATTACH, PROMPT, RULE
from tests.test_move import ATTACH, NAME

COCKPIT = (*STEER, "cockpit")
KEY = f"claude:{ATTACH}"
READS = """        import threading
        again = []
        def takes():
            for line in sys.stdin:
                with (root / "taken").open("a") as taken:
                    taken.write(line)
                again.append(line)
        threading.Thread(target=takes, daemon=True).start()
"""
PERSON = caller.Caller(True, None, False)


class TabOfASession(test_host_tab.InATab):
    vars().update(dict.fromkeys(name for name in dir(test_host_tab.InATab) if name.startswith("test_")))

    def setUp(self):
        super().setUp()
        source = self.program.read_text()
        attach = (READS + NEW_ATTACH).replace("if now != drawn:", "if now != drawn or again:\n                again.clear()")
        self.assertIn(NEW_ATTACH, source)
        self.program.write_text(source.replace(NEW_ATTACH, attach))
        self.who = PERSON
        self.patched(caller, "find", side_effect=lambda: self.who)

    def begins(self, status="idle"):
        window = test_killed_restart.Killing.background(self)
        if status != "idle":
            self.now(status)
        return window

    def now(self, status):
        for place in (self.root / "listed").glob("*.json"):
            place.write_text(json.dumps(json.loads(place.read_text()) | {"status": status}))

    def told(self, run, *words):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = run(*words)
        lines = said.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        answer = json.loads(lines[0])
        self.assertEqual((answer["version"], answer["done"], code), (1, answer["code"] is None, 1 if answer["code"] else 0))
        self.assertEqual(bool(answer["reason"]), bool(answer["code"]))
        return answer

    def opens(self):
        self.begins()
        self.assertEqual((self.told(cockpit_tab.open_, NAME)["changed"], self.keys()), (True, [KEY]))
        self.handle = self.hosting.windows()[0].handle
        wait_until(lambda: "manual mode on" in self.text(self.handle), "the tab to show the session")

    def keys(self):
        return [window.key for window in self.hosting.windows()]

    def taken(self):
        place = self.root / "taken"
        return place.read_text() if place.exists() else ""

    def refused(self, code, run, *words):
        before = self.keys()
        self.assertEqual(self.told(run, *words)["code"], code)
        self.assertEqual((self.keys(), self.taken()), (before, ""))

    def test_a_session_opens_once_behind_the_page_and_its_tab_closes_without_an_end_of_the_session(self):
        self.opens()
        self.assertIsNone(self.hosting.shown())
        self.assertEqual((self.told(cockpit_tab.open_, NAME)["changed"], self.keys()), (False, [KEY]))
        self.assertEqual(cockpit_tab.tabs(), [{"name": NAME}])
        self.told(cockpit_tab.close, NAME)
        self.assertEqual((self.keys(), cockpit_tab.tabs()), ([], []))
        self.assertEqual(len(self.running()), 1)
        self.assertEqual([(each["action"], each["name"], each["who"]) for each in cockpit_log.last()], [("open", NAME, "A person"), ("close", NAME, "A person")])
        self.refused(cockpit_words.NO_TAB, cockpit_tab.read, NAME)

    def test_a_reader_gets_the_lines_without_colours_and_without_a_secret(self):
        self.draws(above="\033[31mReady.\033[0m password=hunter2hunter2hunter2")
        self.opens()
        answer = self.told(cockpit_tab.read, NAME)
        text = "\n".join(answer["lines"])
        self.assertIn("Ready.", text)
        self.assertNotIn("\033", text)
        self.assertNotIn("hunter2hunter2hunter2", text)
        self.assertEqual((answer["input_free"], answer["input_missing"]), (True, None))
        self.draws("half a thought")
        wait_until(lambda: "half a thought" in self.text(self.handle), "the text")
        self.assertFalse(self.told(cockpit_tab.read, NAME)["input_free"])

    def test_a_text_goes_in_with_one_enter_and_says_who_wrote_it_when_no_person_did(self):
        self.opens()
        self.told(cockpit_tab.send, NAME, "say $(date) 'x';")
        wait_until(lambda: self.taken().count("\n") == 1, "the first text")
        self.who = caller.Caller(False, object(), False)
        with mock.patch.object(cockpit_tab.role_holder, "leads", return_value=True):
            self.told(cockpit_tab.send, NAME, "second")
        wait_until(lambda: self.taken().count("\n") == 2, "the second text")
        self.assertEqual([each["who"] for each in cockpit_log.last()], ["A person", "A person", "Orchestrator"])
        self.assertEqual([line.rstrip() for line in self.taken().splitlines()], ["say $(date) 'x';", cockpit_tab.FROM.format(text="second")])
        self.assertNotIn("date", (cockpit_log.state_folder() / cockpit_log.FILE).read_text())

    def test_a_text_that_is_a_command_or_more_than_one_line_is_refused(self):
        self.opens()
        for text in ("", "  ", "/clear", "!ls", "#x", "@x", "&x", "a\nb", "a\x1bb", "a\tb", "x" * (cockpit_tab.LONGEST + 1)):
            with self.subTest(text[:9]):
                self.refused(cockpit_words.TEXT, cockpit_tab.send, NAME, text)

    def test_a_question_a_half_typed_text_and_a_busy_session_get_no_text_and_keep_their_tab(self):
        self.opens()
        for options in ({"text": "half"}, {"line": "Do you want to proceed? 1. Yes 2. No"}):
            with self.subTest(options):
                self.draws(**options)
                wait_until(lambda: next(iter(options.values())).split("\r")[0] in self.text(self.handle), "the screen")
                self.refused(cockpit_words.NOT_FREE, cockpit_tab.send, NAME, "yes")
                self.refused(cockpit_words.NOT_FREE, cockpit_tab.close, NAME)
        self.draws()
        wait_until(lambda: "Do you" not in self.text(self.handle), "the empty input")
        for status in ("busy", "waiting"):
            self.now(status)
            self.refused(cockpit_words.BUSY, cockpit_tab.send, NAME, "yes")

    def test_no_enter_follows_when_a_question_comes_after_the_text(self):
        self.opens()
        real = engine.TmuxEngine.type_text

        def then_busy(hosting, *words):
            done = real(hosting, *words)
            self.now("waiting")
            return done

        with mock.patch.object(engine.TmuxEngine, "type_text", then_busy):
            self.refused(cockpit_words.TYPED, cockpit_tab.send, NAME, "yes")

    def in_the_gap(self, move):
        real, moves = cockpit_tab._is_idle, [move]

        def idle(name):
            if moves:
                moves.pop()()
            return real(name)

        return mock.patch.object(cockpit_tab, "_is_idle", idle)

    def types(self, words):
        self.hosting.tmux("send-keys", "-l", "-t", self.handle, "--", words)
        wait_until(lambda: words in self.text(self.handle), "the words of the person")

    def test_words_that_came_after_the_first_look_get_no_text_behind_them_and_no_enter(self):
        self.opens()
        for text in ("pear", "a long line " * 20):
            with self.subTest(text[:9]), self.in_the_gap(lambda: self.types("half a thought")):
                self.refused(cockpit_words.NOT_FREE, cockpit_tab.send, NAME, text)
                self.assertNotIn(text[:4], self.text(self.handle).split("half a thought")[1])
            self.empties()

    def empties(self):
        self.hosting.tmux("send-keys", "-t", self.handle, "C-u")
        wait_until(lambda: "half a thought" not in self.text(self.handle), "the empty input")

    def then_drawn(self, **screen):
        real = engine.TmuxEngine.type_text

        def typed(hosting, *words):
            done = real(hosting, *words)
            wait_until(lambda: "pear" in self.text(self.handle), "the text")
            self.draws(**screen)
            wait_until(lambda: screen["line"].split("\r\n")[-1].strip() in self.text(self.handle), "the new screen")
            return done

        return mock.patch.object(engine.TmuxEngine, "type_text", typed)

    def test_enter_follows_only_when_the_line_shows_the_whole_text_and_nothing_else(self):
        self.opens()
        text = "pear plum fig quince"
        for screen in (
            {"line": f"{PROMPT}half a thought {text}"},
            {"line": f"{PROMPT}{text} half a thought"},
            {"line": f"{PROMPT}fig\r\n  quince", "rule": f"{RULE * 9} \u2191 3 more {RULE * 9} {NAME} {RULE}"},
            {"line": f"{PROMPT}{text}", "name": "orchard"},
            {"line": f"{PROMPT}[Pasted text #1]"},
        ):
            with self.subTest(screen), self.then_drawn(**screen), mock.patch.object(cockpit_tab, "DRAWN_WITHIN", 0.3):
                answer = self.told(cockpit_tab.send, NAME, text)
                self.assertEqual((answer["code"], self.taken()), (cockpit_words.TYPED, ""))
                self.assertIn(cockpit_tab.NOT_ALONE, answer["reason"])
            self.hosting.tmux("send-keys", "-t", self.handle, "C-u")
            wait_until(lambda: "❯" not in self.text(self.handle), "the taken line")
            self.draws()
            wait_until(lambda: "\u2191" not in self.text(self.handle) and self.told(cockpit_tab.read, NAME)["input_free"], "the empty input")
        press = engine.TmuxEngine.press_enter

        def pressed(hosting, *words):
            done = press(hosting, *words)
            self.draws()
            return done

        with self.then_drawn(line=f"{PROMPT}pear plum\r\n  fig quince"), mock.patch.object(engine.TmuxEngine, "press_enter", pressed):
            self.assertIsNone(self.told(cockpit_tab.send, NAME, text)["code"])
        wait_until(lambda: self.taken().split() == text.split(), "the text")

    def test_no_enter_follows_when_a_word_comes_after_the_last_look(self):
        self.opens()
        press = engine.TmuxEngine.press_enter

        def pressed(hosting, *words):
            self.types("half a thought")
            return press(hosting, *words)

        with mock.patch.object(engine.TmuxEngine, "press_enter", pressed):
            self.refused(cockpit_words.TYPED, cockpit_tab.send, NAME, "pear")
        self.assertIn("pear half a thought", self.text(self.handle))

    def test_a_text_that_the_input_line_cannot_show_whole_is_refused_before_it_is_typed(self):
        self.opens()
        self.hosting.tmux("resize-window", "-t", self.handle, "-x", "80", "-y", "22")
        for text in ("pear " * 200, "\u68a8" * 300, "x" * 500, f"pear{' ' * 600}plum", " ".join("pear"[each] * long for each, long in enumerate((20, 140, 100, 140)))):
            with self.subTest(text[:5]):
                self.refused(cockpit_words.LONG, cockpit_tab.send, NAME, text)
                self.assertNotIn(text[:4], self.text(self.handle))

    def test_a_low_tab_takes_only_as_many_rows_as_it_shows(self):
        self.opens()
        self.hosting.tmux("resize-window", "-t", self.handle, "-x", "80", "-y", "13")
        self.refused(cockpit_words.LONG, cockpit_tab.send, NAME, "pear " * 46)
        self.assertNotIn("pear", self.text(self.handle))
        self.assertEqual(self.told(cockpit_tab.send, NAME, "pear " * 44)["code"], cockpit_words.TYPED)
        self.assertIn("pear", self.text(self.handle))

    def test_a_tab_that_ends_after_the_text_was_typed_is_told_as_typed(self):
        self.opens()
        real = engine.TmuxEngine.type_text

        def then_gone(hosting, *words):
            done = real(hosting, *words)
            hosting.tmux("kill-window", "-t", self.handle)
            return done

        with mock.patch.object(engine.TmuxEngine, "type_text", then_gone):
            answer = self.told(cockpit_tab.send, NAME, "pear")
        self.assertEqual((answer["code"], answer["reason"].endswith(cockpit_tab.GONE)), (cockpit_words.TYPED, True))

    def test_a_tab_that_a_person_has_in_front_is_left_alone(self):
        self.opens()
        for shown, docked in ((self.handle, None), (None, self.handle)):
            with self.subTest(shown), mock.patch.multiple(engine.TmuxEngine, attached=lambda _: True, shown=lambda _: shown, docked=lambda _: docked):
                self.refused(cockpit_words.IN_FRONT, cockpit_tab.send, NAME, "yes")
                self.refused(cockpit_words.IN_FRONT, cockpit_tab.close, NAME)
                self.assertTrue(self.told(cockpit_tab.read, NAME)["done"])

    def test_no_session_no_cockpit_and_other_folders_are_refused_with_their_reason(self):
        self.begins()
        self.refused(cockpit_words.NO_SESSION, cockpit_tab.open_, "pear")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root / "other")}):
            self.refused(cockpit_words.OTHER_FOLDERS, cockpit_tab.open_, NAME)
        with mock.patch.object(cockpit_log, "keep", side_effect=OSError):
            self.refused(cockpit_words.LOG, cockpit_tab.open_, NAME)
        with mock.patch.object(claude, "_named", side_effect=claude.SourceError("no list")), contextlib.redirect_stderr(io.StringIO()):
            self.refused(cockpit_words.NO_LIST, cockpit_tab.open_, NAME)
        self.stop_the_engine()
        for run, words in ((cockpit_tab.open_, (NAME,)), (cockpit_tab.read, (NAME,)), (cockpit_tab.close, ())):
            self.assertEqual(self.told(run, *words)["code"], cockpit_words.NOT_OPEN)
        self.assertFalse(self.hosting.running())

    def test_a_cockpit_closes_only_when_an_agent_opened_it_and_nothing_is_open_in_it(self):
        lead = caller.Caller(False, object(), False)
        with mock.patch.object(self, "who", lead), mock.patch.object(cockpit_tab.role_holder, "leads", return_value=True):
            self.refused(cockpit_words.OF_A_PERSON, cockpit_tab.close)
        with mock.patch.object(home, "of_an_agent", return_value=True):
            with mock.patch.object(engine.TmuxEngine, "attached", return_value=True):
                self.refused(cockpit_words.SEEN, cockpit_tab.close)
            self.opens()
            self.refused(cockpit_words.HAS_TABS, cockpit_tab.close)
            self.told(cockpit_tab.close, NAME)
            with mock.patch.object(kept_tabs, "read", return_value=("", [])):
                with mock.patch.object(engine.TmuxEngine, "attached", side_effect=[False, True]):
                    self.refused(cockpit_words.SEEN, cockpit_tab.close)
                self.assertTrue(self.hosting.running())
            with mock.patch.object(kept_tabs, "read", return_value=("", [kept_tabs.Tab("codex", "orchard", id="pear")])):
                self.told(cockpit_tab.close)
        wait_until(lambda: not self.hosting.running(), "the end of the engine")
        self.assertEqual(len(self.running()), 1)


class WithoutAPerson(test_cockpit_state.InAWorkspace):
    def setUp(self):
        super().setUp()
        self.env["PATH"] += ":/usr/bin:/bin"
        self.addCleanup(self.tmux, "kill-server")

    def tmux(self, *words):
        return subprocess.run(["tmux", "-S", str(self.root / "run/steer-it/host/engine"), *words], capture_output=True, text=True, check=False)

    def answer(self, agent, *words):
        text, code = agent.run(*COCKPIT, *words)
        answer = json.loads(text)
        self.assertEqual(code, 1 if answer.get("code") else 0, text)
        return answer

    def test_the_leader_opens_reads_and_closes_a_cockpit_that_no_terminal_shows(self):
        lead = Agent(self, "lead")
        lead.begins("orchestrator", "lead")
        self.assertTrue(self.answer(lead, "open")["changed"])
        listed = self.answer(lead, "state")
        self.assertEqual((listed["screen"]["tabs"], [each["action"] for each in listed["screen"]["actions"]]), ([], ["open"]))
        self.assertFalse(self.answer(lead, "open")["changed"])
        self.assertIsNone(self.answer(lead, "close")["code"])
        self.assertNotEqual(self.tmux("list-sessions").returncode, 0)
        self.assertEqual(self.answer(lead, "close")["code"], cockpit_words.NOT_OPEN)

    def test_a_worker_a_codex_session_and_the_overseer_cannot_act(self):
        worker, overseer = Agent(self, "worker"), Agent(self, "watcher")
        overseer.begins("overseer", "watcher")
        for words in (("open",), ("open", "plum"), ("send", "plum", "yes"), ("close",), ("close", "plum")):
            with self.subTest(words):
                self.assertEqual(self.answer(worker, *words)["code"], cockpit_words.ONLY_LEAD)
                self.assertEqual(self.answer(overseer, *words)["code"], cockpit_words.ONLY_LEAD)
        self.assertEqual(self.answer(worker, "read", "plum")["code"], cockpit_words.ONLY)
        self.assertEqual(self.answer(Agent(self, "pear", tool="codex", CODEX_THREAD_ID="x"), "read", "plum")["code"], cockpit_words.CODEX)
        self.assertNotEqual(self.tmux("list-sessions").returncode, 0)


class PersonAfterAnAgent(unittest.TestCase):
    def engine(self, given="1", windows=(), attached=False):
        return mock.Mock(**{"running.return_value": True, "given.return_value": given, "windows.return_value": list(windows), "attached.return_value": attached, "end_cockpit.return_value": True})

    def test_the_cockpit_of_an_agent_ends_for_the_person_only_when_nothing_is_open_in_it(self):
        tab = engine.Window("@2", "plum", False, None, None, "claude:0a1b", 1)
        for hosting, ends, part in ((self.engine(), True, ""), (self.engine(given=""), False, ""), (self.engine(windows=[tab]), False, "plum"), (self.engine(attached=True), False, "an agent opened")):
            with self.subTest(part):
                told = home._of_an_agent(hosting)
                self.assertEqual((bool(told), hosting.stop.called), (bool(part), ends))
                self.assertIn(part, told)


if __name__ == "__main__":
    unittest.main()
