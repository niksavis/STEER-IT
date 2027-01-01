import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from steer_it import above, consent, engine, entries, home, kept_tabs, person_answer, person_page, watch
from tests import test_cockpit_state
from tests.test_above import OPTIONS, WHY
from tests.test_caller import STEER
from tests.test_cockpit_state import Agent
from tests.test_open_question import CALL, NOT_THE_PERSON, prompt, says

ASK = (*STEER, "ask", "--json", "--question", "Which names do we use?", "--options", "|".join(OPTIONS), "--recommend", "2", "--why", WHY)
SHOW = os.environ.get("STEER_SHOW")
TOLD = ("I compared two ways to keep the drafts.", "One shared file stays small")
ASKED = "Do you want one file for each session, or the shared one?"
GUESSED = f"{TOLD[0]} One file for each session\nsurvives a crash. {TOLD[1]}.\n\n{ASKED}"
LIST = "[Enter] open  [Tab]"
YES = (
    ("stop", ("x",), "Stop atlas?", "Press y again to stop atlas."),
    ("room", ("r",), "Give atlas room for", "Give atlas room for"),
    ("goal", ("b", "a", "t", "Tab", "g", "Enter"), "yes, store it", "yes, store it"),
)
LEFT, CAME = "\x1b[O", "\x1b[I"
AT_WORK = "the work of the person"
UNDER = (
    ("the list", (), LIST, False),
    ("a typed number", ("1",), "Number: 1_", False),
    ("the picture of the session", ("Space",), "SCREEN OF 1", False),
    ("the help", ("?",), "ALL KEYS", False),
    ("a note", ("a",), "[any key] close", False),
    ("the page of a task", ("f",), "ATLAS ASKS YOU", False),
    ("the goals", ("b",), "GOALS AND TASKS", False),
    ("the question for room", ("r",), "Give atlas room for", False),
    ("the form of a new session", ("s",), "NEW SESSION", True),
    ("its choice of a role", ("s", "C-r"), "hide role and record", True),
    ("the question before a stop", ("x",), "Stop atlas?", True),
    ("the form of a goal", ("b", "a"), "NEW GOAL", True),
    ("the session below the list", ("Tab",), "atlas is at work", False),
)
SHOWS = """#!{python}
import os, runpy, sys
if sys.argv[1:2] == ["attach"]:
    print("atlas is at work", flush=True)
    with open({root!r} + "/typed", "w", encoding="utf-8") as typed:
        for line in sys.stdin:
            print(repr(line)[1:-1].removesuffix("\\\\n"), file=typed, flush=True)
    sys.exit()
sys.argv[0] = {other!r}
runpy.run_path({other!r}, run_name="__main__")
"""
WITH_TIMES = """import runpy
from steer_it import above, watch
above.LET_GO_FOR, above.CLICKS_AGAIN, watch.SEEN_FOR = {let_go}, {clicks}, {seen}
runpy.run_module("steer_it", run_name="__main__", alter_sys=True)"""


class InTheCockpit(test_cockpit_state.InAWorkspace):
    def setUp(self):
        super().setUp()
        self.env |= {"PATH": f"{self.root / 'bin'}:/usr/bin:/bin", "LANG": "C.UTF-8", "SHELL": "/bin/sh"}
        clean = mock.patch.dict(os.environ, self.env, clear=True)
        clean.start()
        self.addCleanup(clean.stop)
        taken = self.enterContext(socket.create_server(("127.0.0.1", 0)))
        settings = consent.config_path()
        self.assertTrue(settings.is_relative_to(self.root))
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(f"[page]\nport = {taken.getsockname()[1]}\n")
        self.agent = Agent(self, "atlas")
        [listed] = self.until(lambda: list((self.root / "listed").glob("*.json")), "the session")
        beside = self.root / "beside"
        beside.write_text(json.dumps(json.loads(listed.read_text()) | {"kind": "background", "id": "0a1b2c3d"}))
        beside.replace(listed)
        program = self.root / "bin/claude"
        other = program.rename(self.root / "listing.py")
        program.write_text(SHOWS.format(python=sys.executable, root=str(self.root), other=str(other)))
        program.chmod(0o755)
        self.hosting = engine.TmuxEngine(engine.folder())
        self.outer = self.root / "outer"

    def begins(self, columns, rows, told="is taken. Stop that program", ready="[Enter] open"):
        here = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        program = ("-P", "-c", WITH_TIMES.format(let_go=above.LET_GO_FOR, clicks=above.CLICKS_AGAIN, seen=watch.SEEN_FOR))
        self.hosting.start(home.cockpit(self.hosting, sys.executable, *program))
        self.addCleanup(self.ends)
        self.addCleanup(self.on_the_outer, "kill-server")
        client = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "-f", str(self.hosting.config), "attach-session", "-t", "=steer-it"]
        self.assertEqual(self.on_the_outer("new-session", "-d", "-s", "outer", "-x", str(columns), "-y", str(rows), "--", *client).returncode, 0)
        self.sees(told)
        self.press("Escape")
        self.sees("atlas", ready, without=(told,))

    def ends(self):
        ran = self.hosting.tmux("list-panes", "-a", "-F", "#{pane_pid}").stdout.split() if self.hosting.running() else []
        self.hosting.stop()
        self.until(lambda: not any(Path("/proc", each).exists() for each in ran), "a program of the cockpit still runs")

    def kept_conversations(self):
        kept = [json.loads(place.read_text(encoding="utf-8")) for place in self.root.rglob(kept_tabs.FILE)]
        return [tab["id"] for each in kept for tab in each["tabs"] if tab["id"]]

    def on_the_outer(self, *words):
        return subprocess.run(["tmux", "-S", str(self.outer), "-f", os.devnull, *words], env=engine.bare_environment(), capture_output=True, text=True, timeout=engine.WAIT, check=False)

    def screen(self):
        return self.on_the_outer("capture-pane", "-p", "-t", "outer").stdout

    def sees(self, *words, without=()):
        def fits():
            shown = self.screen()
            return shown if all(word in shown for word in words) and not any(word in shown for word in without) else ""

        try:
            return self.until(fits, "")
        except AssertionError:
            self.fail(f"{words} without {without} is not on the screen:\n{self.screen()}")

    def press(self, *keys):
        self.assertEqual(self.on_the_outer("send-keys", "-t", "outer", *keys).returncode, 0)

    def ask(self, *words):
        said, code = self.agent.run(*words)
        self.assertEqual(code, 0, said)
        return said

    def answers_above(self, columns, rows):
        self.begins(columns, rows)
        self.ask(*ASK)
        self.sees("Which names do we use?")
        self.press("Enter")
        self.shows(self.sees("Which names do we use?", WHY, *OPTIONS, "recommended", "atlas is at work"))
        self.until(lambda: self.hosting.tmux("list-clients", "-F", "#{client_key_table}").stdout.strip() == "root", "the session does not take the keys")
        self.press("h", "i")
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("M-3")
        self.shows(self.sees("atlas is at work", without=("Which names do we use?",)))
        self.takes_keys()
        self.press("Enter")
        self.until(lambda: (self.root / "typed").read_text(), "the session read no line")
        self.assertEqual((self.root / "typed").read_text(), "hi\n")
        self.answered(person_answer.CHOSEN, option=3)

    def shows(self, text):
        if SHOW:
            print(text, flush=True)

    def test_one_key_answers_above_the_session_in_a_small_window(self):
        self.answers_above(80, 24)

    def test_one_key_answers_above_the_session_in_a_large_window(self):
        self.answers_above(160, 50)

    def in_the_tab(self, columns=100, rows=30):
        self.begins(columns, rows)
        self.ask(*ASK)
        self.sees("Which names do we use?")
        self.press("Enter")
        self.sees(*OPTIONS, "atlas is at work")
        time.sleep(person_page.SEEN_FOR + 0.2)

    def click(self, words, times=1):
        shown = self.screen().splitlines()
        row = next(number for number, line in enumerate(shown, 1) if words in line)
        for end in "Mm" * times:
            self.press("-l", f"\x1b[<0;{shown[row - 1].index(words) + 1};{row}{end}")

    def answered(self, how, task=1, **more):
        [place] = self.until(lambda: [place for place in self.given() if place.name.startswith(f"{task}-")], "no answer is saved", 12)
        saved = json.loads(place.read_text())
        self.assertEqual({key: saved.get(key) for key in ("how", *more)}, {"how": how, **more})
        if how == person_answer.DONE:
            said = self.until(lambda: next((said for said in [self.ask(*STEER, "ask", "--list")] if "Answer: done." in said), ""), "the session does not hear that the task is done", 12)
            self.shows(said)
            self.assertNotIn(person_answer.COMES.format(number=task), said)
            self.assertEqual((self.root / "typed").read_text(), "")
            return
        said = self.ask(*STEER, "ask", "--list")
        self.shows(said)
        self.assertIn(person_answer.COMES.format(number=task), said)
        self.assertNotIn("Answer:", said)

    def test_a_click_on_an_option_answers_and_the_keyboard_stays_in_the_session(self):
        self.in_the_tab()
        self.click(OPTIONS[0])
        self.sees("atlas is at work", without=("Which names do we use?",))
        self.until(lambda: self.hosting.tmux("list-clients", "-F", "#{client_key_table}").stdout.strip() == "root", "the session does not take the keys")
        self.press("o", "k", "Enter")
        self.until(lambda: (self.root / "typed").read_text(), "the session read no line")
        self.assertEqual((self.root / "typed").read_text(), "ok\n")
        self.answered(person_answer.CHOSEN, option=1)

    def test_the_next_question_is_on_the_screen_before_a_key_answers_it(self):
        self.begins(100, 30)
        self.ask(*ASK)
        self.ask(*STEER, "ask", "--json", "--question", "Delete the old backups?", "--options", "Delete all of them|Keep them|Ask me in May", "--why", WHY)
        self.sees("(+1 more)")
        self.press("Enter")
        self.sees("Which names do we use?", "atlas is at work")
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("M-1")
        begun = time.monotonic()
        self.shows(self.sees("Delete the old backups?", "Delete all of them", "You answered atlas", without=("Which names do we use?",)))
        self.assertLess(time.monotonic() - begun, engine.TOLD_FOR / 2)
        for _ in range(12):
            self.press("M-1")
            time.sleep(0.1)
        self.shows(self.sees("Delete the old backups?", above.LET_GO))
        time.sleep(above.LET_GO_FOR + 0.2)
        self.press("M-3")
        self.sees("atlas is at work", without=("Delete the old backups?",))
        self.answered(person_answer.CHOSEN, option=1)
        self.answered(person_answer.CHOSEN, task=2, option=3)

    def test_f_on_the_front_page_opens_the_question_of_the_box_right_after_an_answer_above_the_tab(self):
        self.in_the_tab()
        self.press("M-1")
        self.sees("You answered atlas")
        self.press("F12")
        self.sees(LIST, without=("atlas is at work",))
        self.ask(*STEER, "ask", "--json", "--question", "Delete the old backups?", "--options", "Delete all of them|Keep them", "--why", WHY)
        self.sees("Delete the old backups?", "[f] answer here")
        self.press("f")
        self.shows(self.sees("Delete the old backups?", "Keep them", "[c]", without=("[f] answer here", "[u] takes it back")))

    def test_a_first_answer_can_be_taken_back_and_own_words_go_over_f8_after_the_tab_was_closed(self):
        self.in_the_tab()
        self.press("M-1")
        self.sees("You answered atlas")
        self.press("F8")
        self.shows(self.sees("Which names do we use?", OPTIONS[0], "[u] takes it back"))
        self.press("u")
        self.sees("Your answer is taken back")
        [tab] = [window for window in self.hosting.windows() if window.name == "atlas"]
        self.hosting.tmux("kill-window", "-t", tab.handle)
        self.press("Escape", "Escape", "F12")
        self.sees("Which names do we use?", "[Enter] open  [Tab]", without=("! atlas",))
        self.press("Enter")
        self.sees(*OPTIONS, "atlas is at work")
        self.press("F8")
        self.sees("Which names do we use?", without=("atlas is at work",))
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("c")
        self.press("-l", "both, but ask me in May")
        self.shows(self.sees("both, but ask me in May"))
        self.press("Enter")
        self.answered(person_answer.WORDS, text="both, but ask me in May")

    def test_f12_goes_back_and_an_open_question_outlives_a_restart_of_the_cockpit(self):
        self.in_the_tab()
        self.press("F12")
        self.sees("atlas asks you", "[f] answer here", without=("atlas is at work", "1 task for you"))
        self.until(self.kept_conversations, "the conversation of the tab to be saved")
        self.ends()
        self.on_the_outer("kill-server")
        self.begins(100, 30, told="1 tab of the last time is open again")
        self.sees("Which names do we use?", "[Enter] open  [Tab]")
        self.press("Enter")
        self.sees(*OPTIONS, "atlas is at work")
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("M-2")
        self.answered(person_answer.CHOSEN, option=2)

    def test_a_task_to_do_stands_above_nothing_and_one_key_marks_it_done(self):
        self.begins(100, 30)
        self.ask(*STEER, "ask", "--json", "--do", "Start the export again", "--command", "make export", "--why", WHY)
        shown = self.sees("Start the export again")
        self.shows(shown)
        self.assertNotIn("asks you", shown)
        self.press("Enter")
        self.sees("atlas is at work", without=("Start the export again",))
        self.until(lambda: self.hosting.tmux("list-clients", "-F", "#{client_key_table}").stdout.strip() == "root", "the session does not take the keys")
        self.press("F12")
        self.sees("Start the export again")
        self.press("f")
        self.shows(self.sees("ATLAS ASKS YOU TO DO", "Start the export again", "make export", WHY))
        time.sleep(person_page.HELD_FOR + 0.2)
        self.press("Enter")
        self.answered(person_answer.DONE)

    def test_no_command_of_an_agent_answers_the_question_on_the_screen(self):
        self.in_the_tab()
        [box] = [Path(place) for place, _, files in os.walk(self.root) if Path(place).name == "tasks" and "1.json" in files]
        for words in (
            ("ask", "--resolve", "ws-1", "--words", "2"), ("ask", "--close", "1", "--note", "the person said yes"), ("ask", "--keep", "1", "--note", "again"),
            ("cockpit", "choose", "atlas"), ("cockpit", "open", "atlas"), ("cockpit", "send", "atlas", "2"), ("cockpit", "close", "atlas"),
        ):
            with self.subTest(words=words):
                said, code = self.agent.run(*STEER, *words)
                self.shows(f"{words} {code} {said}")
                self.assertNotIn("The person answered", said)
                self.assertNotIn("The person answered", self.ask(*STEER, "ask", "--list"))
                self.assertEqual(list((box.parent / "given").glob("*")), [])
        self.sees(*OPTIONS, "atlas is at work")
        self.assertEqual((self.root / "typed").read_text(), "")
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("M-2")
        self.answered(person_answer.CHOSEN, option=2)

    def says(self, *records):
        place = self.root / "home/projects/orchard/id-atlas.jsonl"
        place.parent.mkdir(parents=True, exist_ok=True)
        with place.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(record) + "\n" for record in records)

    def is_now(self, status, **more):
        [listed] = (self.root / "listed").glob("*.json")
        beside = self.root / "beside"
        entry = json.loads(listed.read_text()) | {"status": status} | more
        beside.write_text(json.dumps(entry))
        beside.replace(listed)
        changed = self.root / "home/sessions" / listed.name
        changed.parent.mkdir(exist_ok=True)
        beside.write_text(json.dumps({"sessionId": entry["sessionId"], "statusUpdatedAt": time.time() * 1000}))
        beside.replace(changed)

    def guesses(self, columns, rows):
        with consent.config_path().open("r+", encoding="utf-8") as settings:
            kept = settings.read()
            settings.seek(0)
            settings.write(f"{consent.NAME} = true\n{consent.MORE} = true\n{kept}")
        self.says(prompt(), says(GUESSED, int(time.time()) - 120))
        self.is_now("idle")
        self.begins(columns, rows)
        self.sees("may ask")
        self.press("Enter")
        self.shows(self.sees("atlas may ask you", *TOLD, ASKED, "Type your answer below", "[Alt+0]", "atlas is at work"))

    def answers_below(self, columns, rows):
        self.guesses(columns, rows)
        self.takes_keys()
        self.press("o", "n", "e", "M-1", "Enter")
        self.until(lambda: (self.root / "typed").read_text(), "the session read no line")
        self.assertEqual((self.root / "typed").read_text(), "one\\x1b1\n")
        self.says(prompt("one"))
        begun = time.monotonic()
        self.is_now("busy")
        self.shows(self.sees("atlas is at work", without=("atlas may ask you", ASKED)))
        self.shows(f"the block stayed {time.monotonic() - begun:.2f} s")
        kept = [place for place in self.root.rglob("*") if place.is_file() and "/home/projects/" not in str(place) and TOLD[0].encode() in place.read_bytes()]
        self.assertEqual(kept, [])

    def test_an_answer_goes_into_the_session_below_its_question_in_a_small_window(self):
        self.answers_below(80, 24)

    def test_an_answer_goes_into_the_session_below_its_question_in_a_large_window(self):
        self.answers_below(160, 45)

    def test_a_permission_prompt_takes_the_place_of_the_question_and_alt_0_hides_it(self):
        self.guesses(80, 24)
        self.is_now("waiting", waitingFor="permission prompt")
        self.shows(self.sees("atlas is at work", without=("atlas may ask you", ASKED)))
        self.is_now("idle", waitingFor=None)
        self.sees("atlas may ask you", ASKED, "atlas is at work")
        self.press("M-0")
        self.shows(self.sees("atlas is at work", without=("atlas may ask you", ASKED)))
        self.press("o", "k", "Enter")
        self.until(lambda: (self.root / "typed").read_text(), "the session read no line")
        self.assertEqual((self.root / "typed").read_text(), "ok\n")

    def test_enter_on_the_page_shows_a_hidden_text_again_and_enter_in_the_list_does_not(self):
        self.guesses(80, 24)
        self.takes_keys()
        self.press("M-0")
        self.sees("atlas is at work", without=("atlas may ask you", ASKED))
        self.press("F12")
        self.sees("SESSION", "may ask", without=("atlas is at work",))
        self.press("Enter")
        self.sees("atlas is at work", without=("atlas may ask you", ASKED))
        self.press("F12")
        self.sees("SESSION", "may ask", without=("atlas is at work",))
        self.press("d")
        self.sees("┃", ASKED)
        self.press("Enter")
        self.shows(self.sees("atlas may ask you", ASKED, "atlas is at work"))

    def test_a_question_stays_after_its_tab_was_open_while_the_session_works_on_and_after_a_new_start(self):
        self.guesses(120, 30)
        self.press("F12")
        self.shows(self.sees("SESSION", "may ask", without=("atlas is at work",)))
        self.says(NOT_THE_PERSON["a scheduled prompt"], CALL)
        self.is_now("busy")
        self.shows(self.sees("SESSION", "may ask", "works on", ASKED))
        self.ends()
        self.begins(120, 30)
        self.sees("SESSION", "may ask", "works on", ASKED, "[n] not a question")
        self.press("n")
        self.shows(self.sees("taken away as not a question", without=("may ask",)))
        time.sleep(1.2)
        self.press("n")
        self.sees("the question is back", "may ask")
        self.press("Enter")
        self.sees("atlas may ask you and works on", ASKED, "[Alt+5] not a question", "atlas is at work")
        self.takes_keys()
        self.press("M-5")
        self.shows(self.sees("atlas is at work", without=("atlas may ask you", ASKED)))
        self.press("o", "k", "Enter")
        self.until(lambda: (self.root / "typed").read_text(), "the session read no line")
        self.assertEqual((self.root / "typed").read_text(), "ok\n")
        self.press("F12")
        self.sees("SESSION", without=("may ask", "atlas is at work"))

    def given(self):
        return sorted(place for place in self.root.rglob("given/*") if place.is_file())

    def takes_keys(self):
        self.until(lambda: self.hosting.tmux("list-clients", "-F", "#{client_key_table}").stdout.strip() == "root", "the session does not take the keys")

    def reads(self, line, *keys):
        self.takes_keys()
        self.press(*keys, "Enter")
        self.until(lambda: len(self.lines()) > self.read, f"the session did not read {line!r}")
        self.assertEqual(self.lines()[self.read:], [line])
        self.read += 1

    def lines(self):
        return (self.root / "typed").read_text().splitlines()

    def questions(self, rows=40):
        self.read, self.asked = 0, 0
        (self.root / ".basicly/ledger").mkdir(parents=True)
        (self.root / ".basicly/ledger/events-1.jsonl").touch()
        self.begins(120, rows)
        self.press("n")
        self.sees(LIST)
        self.press("Enter")
        self.sees("atlas is at work")
        self.takes_keys()
        self.press("F12")
        self.sees(LIST, without=("atlas is at work",))

    def let_go(self):
        self.until(lambda: not self.hosting.just_pressed(), "the time after the last press")

    def asks(self, seen=""):
        self.asked += 1
        question = f"Question {self.asked} for you?"
        self.ask(*ASK[:-7], question, *ASK[-6:])
        self.sees(seen or question)
        return question

    def test_a_stop_question_that_another_question_covered_is_read_again_before_a_yes(self):
        self.enterContext(mock.patch.object(watch, "SEEN_FOR", 3.0))
        self.questions(rows=56)
        question = self.asks()
        self.press("x")
        self.sees("Stop atlas?")
        time.sleep(watch.SEEN_FOR + 0.2)
        self.press("F12")
        self.sees(question, *OPTIONS, "atlas is at work", without=("Stop atlas?",))
        self.press("F12")
        self.sees("Stop atlas?", without=("atlas is at work",))
        self.press("y")
        self.shows(self.sees("Press y again to stop atlas."))
        time.sleep(watch.SEEN_FOR + 0.2)
        self.press("y")
        self.sees("steer exited 0", without=("Stop atlas?", "to stop atlas."))

    def test_a_number_key_that_comes_after_its_question_went_leaves_a_stop_question_open(self):
        self.enterContext(mock.patch.object(watch, "SEEN_FOR", 3.0))
        self.questions(rows=56)
        for key in (*map(engine.alt, range(5)), *(f"\x1b{number}" for number in range(5))):
            with self.subTest(key=key):
                self.press("x")
                self.sees("Stop atlas?")
                self.reads_late(key)
                self.reads_late("y")
                self.sees("Press y again to stop atlas.")
                self.press("n")
                self.sees(LIST, "the stop question was cancelled; nothing changed", without=("Stop atlas?", "to stop atlas."))

    def reads_late(self, keys):
        cockpit = self.hosting.tmux("show-options", "-gqv", "@cockpit").stdout.strip()
        self.assertEqual(self.hosting.tmux("send-keys", "-t", f"{cockpit}.0", "-H", *keys.encode().hex(" ").split()).returncode, 0)

    def test_a_yes_counts_only_after_the_cockpit_was_on_the_screen_again(self):
        self.enterContext(mock.patch.object(watch, "SEEN_FOR", 3.0))
        self.questions(rows=56)
        self.press("Enter")
        self.sees("atlas is at work")
        self.press("F12")
        self.sees(LIST)
        ways = {
            "answered": lambda: self.press("M-3"),
            "withdrawn": lambda: self.ask(*STEER, "ask", "--close", str(self.asked), "--note", "done"),
        }
        for name, keys, words, held in YES:
            for way in ways if name == "stop" else ("no question",):
                with self.subTest(name, way=way):
                    question = self.asks() if way in ways else ""
                    if name == "room":
                        entries.enter(*entries.add("atlas", tool="claude", folder=str(self.root)))
                    for key in keys:
                        self.press(key)
                    self.sees(words)
                    self.press("F12")
                    self.sees("atlas is at work", question, without=(words,))
                    if way in ways:
                        time.sleep(person_page.SEEN_FOR + 0.2)
                        ways[way]()
                        self.sees("atlas is at work", without=(question,))
                    time.sleep(watch.SEEN_FOR + 0.2)
                    self.press("F12")
                    self.sees(words, without=("atlas is at work",))
                    self.press("y")
                    time.sleep(0.5)
                    self.shows(self.sees(held))
                    self.press("n")
                    self.sees("NEW GOAL" if name == "goal" else LIST, without=(held,))
                    self.let_go()

    def on_the_view(self, *words):
        return subprocess.run(["tmux", "-S", str(self.view), "-f", os.devnull, *words], env=engine.bare_environment(), capture_output=True, text=True, timeout=engine.WAIT, check=False)

    def looks_on(self):
        words = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.outer), "attach-session", "-t", "outer"]
        self.assertEqual(self.on_the_view("new-session", "-d", "-s", "view", "-x", "120", "-y", "56", "--", *words).returncode, 0)
        self.until(lambda: self.on_the_outer("list-clients").stdout.strip(), "nobody looks at the tmux of the person")

    def in_a_terminal(self):
        client = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "attach-session", "-t", "=steer-it"]
        self.assertEqual(self.on_the_outer("new-session", "-d", "-s", "outer", "-x", "120", "-y", "56", "--", "sh", "-c", f"{shlex.join(client)}; :").returncode, 0)

    def closes_the_terminal(self):
        self.on_the_outer("kill-server")
        self.until(lambda: not self.hosting.viewers(), "the terminal is still open")

    def opens_a_terminal(self):
        self.in_a_terminal()
        self.looks_on()
        self.until(self.hosting.viewers, "no terminal is open")

    def detaches(self):
        self.on_the_outer("detach-client", "-s", "outer")
        self.until(lambda: not self.on_the_outer("list-clients").stdout.strip(), "somebody looks at the tmux of the person")

    def suspends(self):
        self.on_the_outer("suspend-client", "-t", self.on_the_outer("list-clients", "-F", "#{client_tty}").stdout.strip())
        self.until(lambda: "suspended" in self.on_the_outer("list-clients", "-F", "#{client_flags}").stdout, "the tmux of the person is not suspended")

    def continues(self):
        os.kill(int(self.on_the_outer("list-clients", "-F", "#{client_pid}").stdout), signal.SIGCONT)
        self.until(lambda: "suspended" not in self.on_the_outer("list-clients", "-F", "#{client_flags}").stdout, "the tmux of the person is still suspended")

    def ways(self):
        return {
            "another tab of Herdr": (lambda: self.press("-l", LEFT), lambda: self.press("-l", CAME)),
            "the terminal closed": (self.closes_the_terminal, self.opens_a_terminal),
            "the tmux of the person detached": (self.detaches, self.looks_on),
            "the tmux of the person suspended": (self.suspends, self.continues),
            "another window in the tmux of the person": (lambda: self.on_the_outer("new-window", "-t", "outer", f"echo {AT_WORK}; sleep 60"), lambda: self.on_the_outer("last-window", "-t", "outer")),
        }

    def opens(self, name, keys, words):
        if name == "room":
            entries.enter(*entries.add("atlas", tool="claude", folder=str(self.root)))
        for key in keys:
            self.press(key)
        self.sees(words)

    def nobody_reads_before_the_yes(self, way):
        self.enterContext(mock.patch.object(watch, "SEEN_FOR", 3.0))
        self.view = self.root / "view"
        self.addCleanup(self.on_the_view, "kill-server")
        self.questions(rows=56)
        self.closes_the_terminal()
        self.opens_a_terminal()
        self.sees(LIST)
        leaves, returns = self.ways()[way]
        for name, keys, words, held in YES:
            with self.subTest(name):
                self.opens(name, keys, words)
                time.sleep(watch.SEEN_FOR + 0.3)
                leaves()
                time.sleep(0.6)
                returns()
                self.sees(words)
                self.press("y")
                time.sleep(0.5)
                self.shows(self.sees(held))
                self.press("n")
                self.sees("NEW GOAL" if name == "goal" else LIST, without=(held,))
                for _ in range(3 if name == "goal" else 0):
                    self.press("Escape")
                    time.sleep(0.3)
                self.let_go()
        self.opens(*YES[0][:3])
        leaves()
        time.sleep(0.6)
        returns()
        self.sees(YES[0][2])
        time.sleep(watch.SEEN_FOR + 0.6)
        self.press("y")
        self.sees("steer exited 0", without=(YES[0][2],))

    def opens_without_tabs(self, program):
        self.view = self.root / "view"
        self.addCleanup(self.on_the_view, "kill-server")
        self.addCleanup(self.on_the_outer, "kill-server")
        self.assertEqual(self.on_the_outer("new-session", "-d", "-s", "outer", "-x", "120", "-y", "56", "-c", str(self.root), "--", sys.executable, "-P", "-c", program, "--plain").returncode, 0)
        self.looks_on()
        self.sees("is taken. Stop that program")
        self.press("Escape")
        self.sees("atlas", "[Enter] go to it", without=("is taken. Stop that program",))

    def test_a_yes_does_not_count_the_time_in_which_a_slow_tmux_answers(self):
        slow, slower = self.root / "slow", self.root / "bin/tmux"
        slower.write_text(f"""#!/bin/sh
case "$*" in *pane_tty*) [ ! -e {slow} ] || sleep 2.5;; esac
exec {shutil.which("tmux", path=os.defpath)} "$@"
""")
        slower.chmod(0o755)
        times = WITH_TIMES.format(let_go=above.LET_GO_FOR, clicks=above.CLICKS_AGAIN, seen=2.0)
        self.opens_without_tabs(times.replace("runpy.run_module", "from steer_it import outer_tmux\nouter_tmux.QUICK = 9.0\nrunpy.run_module"))
        slow.touch()
        self.press("x")
        self.sees("Stop atlas?")
        self.press("y")
        self.sees("Press y again to stop atlas.")
        slow.unlink()
        time.sleep(5)
        self.press("y")
        self.sees("steer exited 0", without=("Stop atlas?", "to stop atlas."))

    def test_a_yes_in_a_cockpit_without_tabs_waits_for_the_time_of_reading(self):
        self.enterContext(mock.patch.object(watch, "SEEN_FOR", 3.0))
        self.opens_without_tabs(WITH_TIMES.format(let_go=above.LET_GO_FOR, clicks=above.CLICKS_AGAIN, seen=watch.SEEN_FOR))
        self.press("x")
        self.sees("Stop atlas?")
        time.sleep(watch.SEEN_FOR + 0.3)
        for way, (leaves, returns) in self.ways().items():
            if way != "the terminal closed":
                with self.subTest(way):
                    leaves()
                    time.sleep(0.6)
                    returns()
                    self.sees("top atlas")
                    self.press("y")
                    self.sees("Press y again to stop atlas.")
                    time.sleep(watch.SEEN_FOR + 0.6)
        for way, keys in {"away and back in one read": LEFT + CAME + "y", "a yes while away": LEFT + "y"}.items():
            with self.subTest(way):
                self.press("-l", keys)
                time.sleep(0.5)
                self.sees("Press y again to stop atlas.")
                time.sleep(watch.SEEN_FOR + 0.6)
        self.press("y")
        self.sees("steer exited 0", without=("Stop atlas?", "to stop atlas."))

    def test_a_yes_after_another_tab_of_herdr_waits_for_the_time_of_reading(self):
        self.nobody_reads_before_the_yes("another tab of Herdr")

    def test_a_yes_after_the_terminal_was_closed_waits_for_the_time_of_reading(self):
        self.nobody_reads_before_the_yes("the terminal closed")

    def test_a_yes_after_the_tmux_of_the_person_was_detached_waits_for_the_time_of_reading(self):
        self.nobody_reads_before_the_yes("the tmux of the person detached")

    def test_a_yes_after_the_tmux_of_the_person_was_suspended_waits_for_the_time_of_reading(self):
        self.nobody_reads_before_the_yes("the tmux of the person suspended")

    def test_a_yes_after_another_window_in_the_tmux_of_the_person_waits_for_the_time_of_reading(self):
        self.nobody_reads_before_the_yes("another window in the tmux of the person")

    def test_whatever_is_open_in_the_cockpit_each_key_goes_where_the_person_looks(self):
        self.questions(rows=56)
        for name, keys, words, form in UNDER:
            with self.subTest(open=name):
                self.let_go()
                question = self.asks()
                if name == "the question for room":
                    entries.enter(*entries.add("atlas", tool="claude", folder=str(self.root)))
                for key in keys:
                    self.press(key)
                    time.sleep(0.3)
                self.sees(words)
                if name != "the session below the list":
                    self.press("F12")
                self.sees(question, *OPTIONS, "atlas is at work", without=() if words == "atlas is at work" else (words,))
                self.reads("\\x1bon", "Escape", "o", "n")
                self.press("F8", "Enter")
                if form:
                    self.shows(self.sees(question, above.CLOSE_FIRST, "atlas is at work"))
                    self.reads("on", "o", "n")
                else:
                    self.shows(self.sees(question, "ATLAS ASKS YOU: DECIDE", without=("atlas is at work",)))
                    self.press("Escape", "Escape")
                    self.sees(LIST, without=("ATLAS ASKS YOU", "FOR YOU: 1"))
                    self.press("Enter")
                    self.sees(question, *OPTIONS, "atlas is at work")
                self.assertEqual(len(self.given()), self.asked - 1)
                time.sleep(person_page.SEEN_FOR + 0.2)
                for _ in range(12):
                    self.press("M-1")
                    time.sleep(0.1)
                self.shows(self.sees("atlas is at work", without=(question,)))
                self.assertEqual(len(self.given()), self.asked)
                self.reads("ok", "o", "k")
                self.press("F12")
                self.sees(words if form else LIST, without=("atlas is at work",))
                for _ in range(2 if form else 0):
                    self.press("n" if "stop" in words else "Escape")
                    time.sleep(0.3)
                self.sees(LIST)

    def test_whatever_happens_beside_the_question_only_a_key_for_what_is_shown_answers_it(self):
        self.questions()
        question = self.asks()
        self.press("F12")
        self.sees(question, *OPTIONS, "atlas is at work")
        time.sleep(person_page.SEEN_FOR + 0.2)
        beside = (
            ("a paste", ("-l", "\x1b[200~\x1b1\x1b[201~"), "", "\\x1b1"),
            ("the wheel", ("-l", "\x1b[<65;20;5M"), "", ""),
            ("the right button", ("-l", "\x1b[<2;20;5M\x1b[<2;20;5m"), "", ""),
            ("a click on the reason", None, "", ""),
            ("F7", ("F7",), "This tab has no earlier output", ""),
        )
        for name, keys, words, line in beside:
            with self.subTest(beside=name):
                self.press(*keys) if keys else self.click(WHY)
                self.sees(question, *OPTIONS, "atlas is at work", words)
                self.reads(f"{line}ok", "o", "k")
                self.assertEqual(self.given(), [])
        for name in ("the session whole", "a small screen"):
            with self.subTest(beside=name):
                small = name == "a small screen"
                self.on_the_outer("resize-window", "-t", "outer", "-x", "120", "-y", "10") if small else self.press("M-0")
                self.sees("atlas is at work", without=(question,))
                time.sleep(engine.LET_GO_FOR)
                self.reads("\\x1b1ok", "M-1", "o", "k")
                self.assertEqual(self.given(), [])
                self.on_the_outer("resize-window", "-t", "outer", "-x", "120", "-y", "40")
                if not small:
                    self.press("F12")
                    self.sees(LIST, without=("atlas is at work",))
                    time.sleep(0.5)
                    self.press("F12")
                self.sees(question, *OPTIONS, "atlas is at work")
        with self.subTest(beside="another tab"):
            self.takes_keys()
            self.press("F10")
            self.sees(LIST, without=("atlas is at work",))
            self.press("M-1")
            time.sleep(0.5)
            self.assertEqual(self.given(), [])
            self.let_go()
            self.press("F10")
            self.sees(question, *OPTIONS, "atlas is at work")
        with self.subTest(beside="Alt+5, which answers no task"):
            self.reads("\\x1b5ok", "M-5", "o", "k")
            self.sees(question, *OPTIONS, "atlas is at work")
            self.assertEqual(self.given(), [])
        with self.subTest(beside="a double click"):
            time.sleep(person_page.SEEN_FOR + 0.2)
            self.click(OPTIONS[0], times=2)
            self.sees("atlas is at work", without=(question,))
            self.reads("ok", "o", "k")
            time.sleep(engine.LET_GO_FOR)
            self.reads("\\x1b5ok", "M-5", "o", "k")
            self.assertEqual(len(self.given()), 1)
        with self.subTest(beside="the earlier output of the session"):
            self.press(*["Enter"] * 60)
            self.read += 60
            self.until(lambda: len(self.lines()) == self.read, "sixty rows of output")
            question = self.returns_to_a_new_question()
            self.press("F7")
            self.until(lambda: "1" in self.hosting.tmux("list-panes", "-a", "-F", "#{pane_in_mode}").stdout, "the earlier output")
            self.sees(question, *OPTIONS)
            self.assertEqual(len(self.given()), 1)
            time.sleep(above.LET_GO_FOR)
            self.press("M-1")
            self.until(lambda: len(self.given()) == 2, "the answer")
            self.sees("You answered atlas", without=(question,))
            self.takes_keys()
            self.press("Escape")
            self.until(lambda: "1" not in self.hosting.tmux("list-panes", "-a", "-F", "#{pane_in_mode}").stdout, "the end of the earlier output")
            self.reads("ok", "o", "k")
        with self.subTest(beside="the end of the session"):
            question = self.returns_to_a_new_question()
            self.press("C-d")
            for _ in range(12):
                self.press("q", "Enter")
                time.sleep(0.02)
            self.sees(LIST)
            self.assertEqual(len(self.given()), 2)

    def returns_to_a_new_question(self):
        self.press("F12")
        self.sees(LIST)
        question = self.asks()
        self.press("F12")
        self.sees(question, *OPTIONS, "[Alt+0] hide it")
        self.takes_keys()
        time.sleep(person_page.SEEN_FOR + 0.2)
        return question

    def cockpit_process(self):
        return int(self.hosting.tmux("display-message", "-p", "-t", f"{self.hosting.tmux('show-options', '-gqv', '@cockpit').stdout.strip()}.0", "#{pane_pid}").stdout)

    def held_down(self, repeats):
        self.enterContext(mock.patch.object(above, "LET_GO_FOR", 5.0))
        self.questions()
        first, second = self.asks(), self.asks(seen="(+1 more)")
        self.press("Enter")
        self.sees(first, "atlas is at work")
        self.takes_keys()
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.press("M-1")
        self.sees(second, "atlas is at work", without=(first,))
        repeats()
        self.sees(second, above.LET_GO)
        self.assertEqual(len(self.given()), 1)
        time.sleep(above.LET_GO_FOR + 0.2)
        self.press("M-1")
        self.sees("atlas is at work", without=(second,))
        self.assertEqual(len(self.given()), 2)

    def test_a_held_key_whose_first_repeat_comes_late_answers_one_question(self):
        self.held_down(lambda: (time.sleep(person_page.HELD_FOR + 0.1), self.press("M-1")))

    def test_a_held_key_answers_one_question_while_the_cockpit_stalls(self):
        def stalls():
            process = self.cockpit_process()
            time.sleep(person_page.SEEN_FOR)
            os.kill(process, signal.SIGSTOP)
            try:
                for _ in range(4):
                    self.press("M-1")
                    time.sleep(0.1)
                time.sleep(above.LET_GO_FOR)
            finally:
                os.kill(process, signal.SIGCONT)

        self.held_down(stalls)

    def test_a_key_pressed_again_and_again_answers_no_later_question(self):
        self.questions()
        self.press("F12")
        self.sees("atlas is at work")
        for name, last in (("after an answer", True), ("while the session has the keys", False)):
            with self.subTest(name):
                if last:
                    self.returns_to_a_new_question()
                else:
                    time.sleep(engine.LET_GO_FOR + 1)
                sent, ends = len(self.given()) + last, threading.Event()
                again = threading.Thread(target=lambda: [self.press("M-1") for _ in iter(lambda: ends.wait(0.8), True)])
                again.start()
                try:
                    time.sleep(engine.LET_GO_FOR + 0.5)
                    self.assertEqual(len(self.given()), sent)
                    question = self.asks()
                    time.sleep(2.5)
                    self.assertEqual(len(self.given()), sent)
                finally:
                    ends.set()
                    again.join()
                self.sees(question, above.LET_GO)
                time.sleep(above.LET_GO_FOR + 0.2)
                self.press("M-1")
                self.until(lambda: len(self.given()) == sent + 1, "the answer")
                self.sees("atlas is at work", without=(question,))

    def test_the_second_click_of_a_slow_double_click_chooses_nothing_in_the_list(self):
        self.enterContext(mock.patch.object(above, "CLICKS_AGAIN", 6.0))
        for name in ("birch", "cedar", "daisy", "elder", "fir"):
            Agent(self, name)
        self.read = self.asked = 0
        self.begins(120, 50, ready="[1-6] choose")
        self.press("n")
        self.sees("birch", "fir", "[1-6] choose", without=("STEER-IT asks",))
        number = next(line.split("atlas")[0].split()[-1] for line in self.screen().splitlines() if "atlas" in line and "claude" in line)
        self.press(number, "Tab")
        self.sees("atlas is at work", "your keys go here")
        question = self.asks()
        self.takes_keys()
        time.sleep(person_page.SEEN_FOR + 0.2)
        self.click(OPTIONS[0])
        time.sleep(0.4)
        listed = self.sees("atlas is at work", without=(question,)).splitlines()
        self.click(next(name for name in ("birch", "cedar", "daisy", "elder", "fir") if any(name in line for line in listed)))
        time.sleep(0.6)
        self.assertIsNotNone(self.hosting.place().docked, self.screen())
        self.reads("hi", "h", "i")
        self.assertEqual(len(self.given()), 1)

    def types(self, words, goes):
        begun = threading.Thread(target=goes)
        begun.start()
        for letter in words:
            self.press(letter)
            time.sleep(0.02)
        begun.join()
        self.press("Enter")
        self.until(lambda: len(self.lines()) > self.read, "the session read no line")
        before, self.read = self.read, self.read + 1
        self.assertEqual(self.lines()[before:], [words])

    def test_no_typed_letter_is_lost_when_the_question_goes_away(self):
        self.questions()
        self.press("F12")
        self.sees("atlas is at work")
        words = "do-not-delete-the-old-backups-0123456789-and-keep-1-of-2-names-for-me"
        ways = {
            "the session closes it": lambda: self.ask(*STEER, "ask", "--close", str(self.asked), "--note", "done"),
            "the person answers it": lambda: self.press("M-1"),
            "the window gets low": lambda: self.on_the_outer("resize-window", "-t", "outer", "-x", "120", "-y", "9"),
        }
        for name, goes in ways.items():
            with self.subTest(way=name):
                question = self.returns_to_a_new_question()
                self.types(words, goes)
                self.sees("atlas is at work", without=(question,))
