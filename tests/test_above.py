import os
import time
from dataclasses import replace
from unittest import mock

from steer_it import above, cockpit, engine, goal_yes, opening, person_answer, person_box, person_page
from steer_it.person_box import DECIDE, DO
from tests.test_cockpit import one
from tests.test_engine import Hosting, wait_until

FIRST, SECOND = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
WHY = "The old names break the export"
OPTIONS = ("Keep both names for a month", "Rename all files now", "Do nothing")
TYPED = 'cat -v > "$1/$0"'


class Tabs(Hosting):
    def setUp(self):
        super().setUp()
        saved = {name: value for name, value in os.environ.items() if name not in goal_yes.MARKERS} | {"XDG_STATE_HOME": str(self.root / "state")}
        clean = mock.patch.dict(os.environ, saved, clear=True)
        clean.start()
        self.addCleanup(clean.stop)
        self.cockpit = self._cockpit()
        self.tabs = {name: self._hosted(name, TYPED) for name in ("atlas", "birch")}
        self.sessions = [replace(one("atlas"), id=FIRST), replace(one("birch"), id=SECOND)]
        self.opener = opening.Opener(self.hosting)
        patched = mock.patch.object(self.opener, "_window", lambda session: next((window for window in self.hosting.windows() if window.name == session.name), None))
        patched.start()
        self.addCleanup(patched.stop)
        self.view = cockpit.View()
        self.view.update(self.sessions, cockpit.identities(self.sessions), lambda _: "orchard", lambda _: {}, lambda _: [])
        self.tasks = person_page.Tasks()
        self.above = above.Above(self.opener, self.tasks)
        self._attach_client()

    def asks(self, conversation: str = FIRST, kind: str = DECIDE, options: tuple[str, ...] = OPTIONS, text: str = "Which names do we use?") -> person_box.Task:
        box = person_box.key("claude", conversation)
        person_box.make(box)
        return person_box.add(box, person_box.Task(kind, text, why=WHY, options=options, recommended=2 if options else None))

    def look(self) -> bool:
        self.tasks.refresh()
        return self.above.look(self.view, 100)

    def drawn(self) -> str:
        return "\n".join(line.text for line in self.above.screen(self.view, time.time(), 100, 30).lines)

    def where(self) -> tuple[bool, str]:
        return self.hosting.shown() is None, self._engine("display-message", "-p", "-t", "=steer-it:", "#{pane_id}")

    def goes(self, *names: str) -> None:
        for name in names:
            self.hosting.show(self.tabs[name])
            self.look()


class Stands(Tabs):
    def test_the_whole_question_stands_above_the_session_each_time_its_tab_opens(self):
        self.asks()
        pane = self._engine("display-message", "-p", "-t", self.tabs["atlas"], "#{pane_id}")
        for round_ in (1, 2):
            with self.subTest(round=round_):
                self.hosting.show(self.tabs["atlas"])
                self.assertTrue(self.look())
                self.assertTrue(self.above.on)
                self.assertEqual(self.where(), (True, pane))
                for words in ("atlas", "Which names do we use?", WHY, *OPTIONS, "recommended", "[Alt+1-3] or click: answer"):
                    self.assertIn(words, self.drawn())
                self.assertGreaterEqual(int(self._engine("display-message", "-p", "-t", pane, "#{pane_height}")), above.LEAST_SESSION)
                self.hosting.show(self.tabs["birch"])
                self.look()
                self.assertFalse(self.above.on)
                self.assertEqual(self.hosting.shown(), self.tabs["birch"])
                self.assertIsNone(self.hosting.docked())

    def test_the_session_has_the_keyboard_again_before_the_words_about_an_open_form(self):
        self.asks()
        self.goes("atlas")
        self.hosting.focus_cockpit()
        self.assertFalse(self.hosting.place().typing)
        typing = []
        with mock.patch.object(self.hosting, "tell", lambda words: typing.append((words, self.hosting.place().typing))):
            self.above.stay()
        self.assertEqual(typing, [(above.CLOSE_FIRST, True)])

    def test_the_recommended_option_has_a_colour_of_its_own_and_none_looks_chosen(self):
        self.asks()
        self.goes("atlas")
        lines = self.above.screen(self.view, time.time(), 100, 30).lines
        options = {number: next(line for line in lines if line.text.strip().startswith(f"[{number}]")) for number in (1, 2, 3)}
        for number, line in options.items():
            with self.subTest(option=number):
                green = [line.text[start:end].strip() for start, end, style in line.marks if style == cockpit.RUNS]
                self.assertEqual(green, [f"{OPTIONS[1]}   recommended"] if number == 2 else [])
                self.assertNotIn(cockpit.SELECTED_LINE, [line.style, *(style for _, _, style in line.marks)])
                self.assertNotIn(">", line.text)

    def test_the_key_row_names_the_click_until_another_key_needs_the_room(self):
        self.asks()
        self.goes("atlas")
        for columns, words in ((80, "[Alt+1-3] or click: answer"), (56, "[Alt+1-3] answer")):
            with self.subTest(columns=columns):
                last = self.above.screen(self.view, time.time(), columns, 30).lines
                row = next(line.text for line in last if "[Alt+0]" in line.text)
                for wanted in (words, "[F8] own words", "[Alt+0] hide it"):
                    self.assertIn(wanted, row)

    def test_the_longest_question_is_whole_at_80_columns_and_the_session_keeps_its_rows(self):
        long = {name: (f"{name} " + "word " * 60)[: 194 - len(name)] + f" end-{name}" for name in ("ask", "one", "two", "three", "four")}
        self.asks(options=tuple(list(long.values())[1:]), text=long["ask"])
        self.assertEqual(self._outer("resize-window", "-t", "outer", "-x", "80", "-y", "24").returncode, 0)
        wait_until(lambda: self.hosting.height() < 26, "the window to be 24 rows high")
        self.hosting.show(self.tabs["atlas"])
        self.tasks.refresh()
        self.above.look(self.view, 80)
        self.assertTrue(self.above.on)
        height = int(self._engine("display-message", "-p", "-t", f"{self.cockpit}.0", "#{pane_height}"))
        session = int(self._engine("display-message", "-p", "-t", self.where()[1], "#{pane_height}"))
        self.assertGreaterEqual(session, above.LEAST_SESSION)
        seen = []
        for _ in range(30):
            seen += [line.text for line in self.above.screen(self.view, time.time(), 80, height).lines if line.text not in seen]
            self.tasks.wheel(1)
        self.assertEqual([name for name in long if f"end-{name}" not in "\n".join(seen)], [])
        self.assertEqual({len(text) for text in long.values()}, {199})
        self.assertIn("recommended", "\n".join(seen))

    def test_an_answer_takes_the_question_away_and_types_nothing_into_the_session(self):
        task = self.asks()
        self.hosting.show(self.tabs["atlas"])
        self._released()
        self.look()
        self.drawn()
        self.above.press(engine.alt(3), self.view)
        self.assertIsNone(person_answer.of(task))
        time.sleep(person_page.SEEN_FOR)
        self.above.press(engine.alt(3), self.view)
        answer = person_answer.of(task)
        self.assertEqual((answer.option, answer.text), (3, OPTIONS[2]))
        self.look()
        self.assertFalse(self.above.on)
        self.assertEqual(self.hosting.shown(), self.tabs["atlas"])
        self._released()
        self._press("o", "k", "Enter")
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "ok\n")

    def test_alt_and_a_number_go_to_the_cockpit_only_while_a_question_stands_above(self):
        keys = self.root / "keys"
        self._engine("respawn-pane", "-k", "-t", f"{self.cockpit}.0", "--", "sh", "-c", 'stty raw -echo; cat -v > "$0"', str(keys))
        self.asks()
        self.hosting.show(self.tabs["atlas"])
        self._released()
        self._press("M-1")
        self.look()
        wait_until(keys.exists, "the cockpit to read")
        self._press("M-2", "M-0")
        wait_until(lambda: len(keys.read_text()) >= 14, "both keys in the cockpit")
        self.assertEqual(keys.read_text(), "^[[50;3u^[[48;3u")
        self._press("Enter")
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "^[1\n")

    def test_alt_0_shows_the_session_whole_until_the_tab_changes(self):
        self.asks()
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.above.press(engine.alt(0), self.view)
        self.look()
        self.assertFalse(self.above.on)
        self.assertEqual((self.hosting.shown(), self.hosting.docked()), (self.tabs["atlas"], None))
        self.hosting.show(self.tabs["birch"])
        self.look()
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.assertTrue(self.above.on)

    def test_f9_and_f10_count_from_the_tab_under_the_question(self):
        self.asks()
        order = [self.cockpit, self.tabs["atlas"], self.tabs["birch"]]
        for key, wanted in (("F10", order[2]), ("F9", order[0])):
            with self.subTest(key=key):
                self.hosting.show(self.tabs["atlas"])
                self.look()
                self._released()
                self._press(key)
                wait_until(lambda: self._engine("display-message", "-p", "-t", "=steer-it:", "#{window_id}") == wanted, "the next tab")
                self.look()
                self.assertEqual((self.above.on, self.hosting.docked()), (False, None))

    def test_a_docked_session_gets_its_question_and_stays_docked_after_the_answer(self):
        self.hosting.dock(self.tabs["atlas"])
        self.look()
        self.assertFalse(self.above.on)
        self.asks()
        self.look()
        self.drawn()
        self.assertTrue(self.above.on)
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        self.look()
        self.assertEqual((self.above.on, self.hosting.docked(), self.hosting.place().above), (False, self.tabs["atlas"], False))

    def test_a_task_of_the_kind_do_and_the_question_of_another_session_stand_above_nothing(self):
        self.asks(kind=DO, options=())
        self.asks(SECOND)
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.assertEqual((self.above.on, self.hosting.shown()), (False, self.tabs["atlas"]))

    def test_a_question_that_does_not_fit_takes_no_answer_before_its_end_was_shown(self):
        task = self.asks(options=tuple(f"{number} " + ("a long option " * 13).strip() for number in range(1, 5)))
        self.assertEqual(self._outer("resize-window", "-t", "outer", "-x", "100", "-y", "17").returncode, 0)
        wait_until(lambda: self.hosting.height() < 17, "the window to be low")
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.assertNotIn("[4]", self.drawn())
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        self.assertIsNone(person_answer.of(task))
        self.assertIn(person_page.READ_FIRST, self.drawn())
        for _ in range(12):
            self.tasks.wheel(1)
            self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        self.assertEqual(person_answer.of(task).option, 1)

    def test_a_held_key_answers_one_question_and_not_the_next_one(self):
        tasks = [self.asks(), self.asks(text="Delete the old backups?")]
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.above.press(engine.alt(1), self.view)
        with mock.patch.object(person_page, "SEEN_FOR", 0.0):
            for _ in range(3):
                self.look()
                self.assertIn("Delete the old backups?", self.drawn())
                time.sleep(above.LET_GO_FOR * 0.4)
                self.above.press(engine.alt(1), self.view)
            self.assertIn(above.LET_GO, self.drawn())
            self.assertEqual([person_answer.of(task) is None for task in tasks], [False, True])
            time.sleep(above.LET_GO_FOR)
            self.above.press(engine.alt(1), self.view)
        self.assertEqual(person_answer.of(tasks[1]).option, 1)

    def test_a_key_held_down_after_the_answer_reaches_no_session(self):
        for name, comes in (("a tab", self.hosting.show), ("a docked session", self.hosting.dock)):
            with self.subTest(session=name):
                wait_until(lambda: not self.hosting.just_pressed(), "the time after the last press")
                self.asks()
                comes(self.tabs["atlas"])
                self._released()
                self.look()
                self.drawn()
                time.sleep(person_page.SEEN_FOR)
                self.above.answer(1, self.view)
                self.look()
                self.assertFalse(self.above.on)
                for _ in range(8):
                    self._press("M-1")
                    time.sleep(0.1)
                self._press("o", "k", "Enter")
                typed = self.root / "atlas"
                wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
                self.assertEqual(typed.read_text().lstrip("\0"), "ok\n")
                typed.write_text("")
                self.hosting.undock()

    def on_the_bar(self, name: str) -> tuple[str, str]:
        rows = self._outer("capture-pane", "-p", "-t", "outer").stdout.split("\n")
        row = next(number for number, line in enumerate(rows) if "atlas" in line and "birch" in line)
        at = f"0;{rows[row].index(name) + 1};{row + 1}"
        return "-l", f"\x1b[<{at}M\x1b[<{at}m"

    def test_a_key_held_down_while_the_tab_changes_reaches_no_session(self):
        typed = self.root / "birch"
        self.asks()
        for name, keys in (("F10", lambda: ("F10",)), ("a click", lambda: self.on_the_bar("birch"))):
            with self.subTest(way=name):
                self.goes("birch", "atlas")
                self._released()
                self._engine("set", "-gu", engine.LET_GO)
                self.assertTrue(self.above.on)
                self._press("M-1")
                self._press(*keys())
                wait_until(lambda: self.hosting.shown() == self.tabs["birch"], "the tab birch")
                for _ in range(8):
                    self._press("M-1")
                    time.sleep(0.1)
                self._press("o", "k", "Enter")
                wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
                self.assertEqual(typed.read_text().lstrip("\0"), "ok\n")
                typed.write_text("")

    def test_the_second_click_of_a_double_click_reaches_no_program_and_a_later_click_does(self):
        clicks = self.root / "clicks"
        program = 'stty raw -echo; printf "\\033[?1000h\\033[?1006hready"; exec cat -v > "$0"'
        self._engine("respawn-pane", "-k", "-t", self.tabs["atlas"], "--", "sh", "-c", program, str(clicks))
        self.asks()
        self.hosting.show(self.tabs["atlas"])
        self._released()
        self.look()
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        self.look()
        self.assertFalse(self.above.on)
        click = ("-l", "\x1b[<0;5;5M\x1b[<0;5;5m")
        self._press(*click)
        self._press("a")
        wait_until(lambda: clicks.exists() and clicks.read_text(), "the session to read")
        self.assertEqual(clicks.read_text(), "a")
        time.sleep(engine.LET_GO_FOR)
        self._press(*click)
        wait_until(lambda: "<0;5;5m" in clicks.read_text(), "the click")

    def test_no_key_of_a_tab_shows_a_message_that_stops_the_drawing(self):
        self.assertNotIn("display-message", (self.hosting.folder / "tabs.conf").read_text() + (self.hosting.folder / "toggle.conf").read_text())

    def test_the_note_after_an_answer_stands_in_the_bar_and_goes_away(self):
        self.hosting.show(self.tabs["atlas"])
        bar = ("display-message", "-p", "-t", self.tabs["atlas"], "#{T:status-right}")
        with mock.patch.object(engine, "TOLD_FOR", 1):
            self.hosting.tell("You answered #{pid}#(id) 100%")
            self.assertEqual(self._engine(*bar).strip(), "You answered {pid}(id) 100%")
            wait_until(lambda: "Alt+H: cockpit" in self._engine(*bar), "the note to go away")

    def test_a_note_keeps_its_whole_time_also_right_after_another_note(self):
        self.hosting.show(self.tabs["atlas"])
        bar = ("display-message", "-p", "-t", self.tabs["atlas"], "#{T:status-right}")
        for name, first in (("of the cockpit", lambda: self.hosting.tell("You answered atlas")), ("of a key", lambda: self._press("F7"))):
            with self.subTest(before=name), mock.patch.object(engine, "TOLD_FOR", 2 if name == "of the cockpit" else engine.TOLD_FOR):
                begun = time.monotonic()
                first()
                wait_until(lambda: "Alt+H: cockpit" not in self._engine(*bar), "the first note")
                time.sleep(engine.TOLD_FOR - 0.5)
                self.hosting.tell("Close the form first")
                time.sleep(1)
                self.assertGreater(time.monotonic() - begun, engine.TOLD_FOR)
                self.assertEqual(self._engine(*bar).strip(), "Close the form first")
                wait_until(lambda: "Alt+H: cockpit" in self._engine(*bar), "the note to go away")

    def test_a_note_stays_when_the_time_of_the_one_before_ends_while_it_is_told(self):
        self.hosting.show(self.tabs["atlas"])
        must = self.hosting._must

        def slowly(*words):
            said = must(*words)
            time.sleep(0.5)
            return said

        with mock.patch.object(engine, "TOLD_FOR", 2):
            self.hosting.tell("You answered atlas")
            time.sleep(1.75)
            with mock.patch.object(self.hosting, "_must", slowly):
                self.hosting.tell("Close the form first")
            self.assertEqual(self._engine("display-message", "-p", "-t", self.tabs["atlas"], "#{T:status-right}").strip(), "Close the form first")

    def test_f8_right_after_an_answer_stays_in_the_cockpit_when_the_question_goes_away(self):
        self.asks()
        self.hosting.show(self.tabs["atlas"])
        self._released()
        self.look()
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        first = self._engine("display-message", "-p", "-t", f"{self.cockpit}.0", "#{pane_id}")
        self._press("F8")
        wait_until(lambda: self.where() == (True, first), "the cockpit to take the keys")
        self.look()
        self.assertEqual((self.above.on, self.where()), (False, (True, first)))

    def test_the_keyboard_stays_in_the_cockpit_while_a_key_waits_there(self):
        self.asks()
        self.hosting.show(self.tabs["atlas"])
        self.look()
        session, first = self.where()[1], self._engine("display-message", "-p", "-t", f"{self.cockpit}.0", "#{pane_id}")
        self.assertNotEqual(session, first)
        for waits, wanted in ((True, first), (False, session)):
            with self.subTest(waits=waits):
                self.above.key_waits = lambda waits=waits: waits
                self._engine("select-pane", "-t", first)
                self.look()
                self.assertEqual((self.above.on, self.where()), (True, (True, wanted)))

    def test_a_question_that_ended_while_no_cockpit_ran_leaves_the_alt_keys_to_the_session(self):
        self._engine("set", "-g", engine.ABOVE, self.tabs["atlas"])
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.assertFalse(self.hosting.place().above)

    def test_the_bar_names_f6_above_a_session_only_when_another_one_waits(self):
        self._engine("set", "-g", engine.ABOVE, self.tabs["atlas"])
        self.hosting.show(self.cockpit)
        for waits, named in ((1, False), (2, True)):
            with self.subTest(waits=waits):
                self._engine("set", "-g", engine.WAITS, str(waits))
                self.assertEqual("Alt+I: next waiting" in self._engine("display-message", "-p", "-t", self.cockpit, "#{T:status-right}"), named)

    def test_after_an_answer_f8_opens_it_and_says_how_the_session_hears_it(self):
        task = self.asks()
        self.hosting.show(self.tabs["atlas"])
        self.look()
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        with mock.patch.object(self.hosting, "tell") as told:
            self.above.answer(1, self.view)
        told.assert_called_once_with(above.SENT.format(name="atlas"))
        self.look()
        self.tasks.turn(self.view, self.above.just_answered())
        self.assertEqual((self.tasks.chosen, self.tasks.entered), ((task.key, task.number), True))
        shown = "\n".join(line.text for line in self.tasks.opened(self.view, time.time()).fill(110, 40))
        self.assertIn(person_page.NO_HOOK[:60], shown)
        self.assertIn("option 1 | To take it over", shown)
        self.tasks.leave()
        self.assertIsNone(self.above.just_answered())

    def low(self, rows: int) -> None:
        self.assertEqual(self._outer("resize-window", "-t", "outer", "-x", "100", "-y", str(rows)).returncode, 0)
        wait_until(lambda: self.hosting.height() == rows - 2, f"the window to be {rows} rows high with the bar")
        self.look()

    def round_the_tabs(self) -> None:
        self._released()
        for key, wanted in (("F10", "birch"), ("F9", "atlas")):
            self._press(key)
            wait_until(lambda wanted=wanted: self.hosting.shown() == self.tabs[wanted], f"the tab {wanted}")
        self.look()

    def over_the_page(self) -> None:
        self.above.leave()
        self.tasks.turn(self.view, None)
        self.tasks.opened(self.view, time.time()).fill(110, 40)
        self.tasks.leave()
        self.goes("atlas")

    def without_an_engine(self) -> None:
        with mock.patch.object(self.hosting, "place", side_effect=engine.EngineError("gone")):
            self.look()
        self.assertFalse(self.above.on)
        self.look()

    def below_the_list(self) -> None:
        self.above.back()
        self.hosting.dock(self.tabs["atlas"])
        self.look()
        self.assertTrue(self.above.on)
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.hosting.undock()
        self.look()
        self.assertFalse(self.above.on)
        self.hosting.dock(self.tabs["atlas"])
        self.look()

    def test_a_question_that_was_away_is_read_again_before_a_key_answers_it(self):
        ways = {
            "another tab": lambda: self.goes("birch", "atlas"),
            "F10 and F9 before the cockpit looks": self.round_the_tabs,
            "F12": lambda: (self.above.leave(), self.look(), self.goes("atlas")),
            "F6": lambda: (self.above.back(), self.goes("birch", "atlas")),
            "Alt+0": lambda: (self.above.press(engine.alt(0), self.view), self.look(), self.goes("birch", "atlas")),
            "F8 and Esc": self.over_the_page,
            "a low window": lambda: (self.low(9), self.low(30)),
            "a failure of the engine": self.without_an_engine,
            "the session below the list": self.below_the_list,
        }
        for name, away in ways.items():
            with self.subTest(way=name):
                task, self.above.held_at = self.asks(), None
                self.goes("birch", "atlas")
                self.assertTrue(self.above.on)
                self.drawn()
                time.sleep(person_page.SEEN_FOR)
                away()
                self.assertTrue(self.above.on)
                self.assertIn("[Alt+1-3] or click: answer", self.drawn())
                self.above.press(engine.alt(1), self.view)
                self.assertIsNone(person_answer.of(task))
                self.assertIn(person_page.AGAIN, self.drawn())
                time.sleep(person_page.SEEN_FOR)
                self.above.press(engine.alt(1), self.view)
                self.assertEqual(person_answer.of(task).option, 1)

    def test_enter_at_once_on_the_page_of_f8_answers_nothing(self):
        task = self.asks()
        self.goes("atlas")
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.tasks.turn(self.view, self.above.leave())
        for sent in (False, True):
            with self.subTest(sent=sent):
                self.assertIn("ATLAS ASKS YOU", self.tasks.opened(self.view, time.time()).title.upper())
                self.tasks.opened(self.view, time.time()).fill(110, 40)
                self.tasks.press("\r")
                self.assertEqual(person_answer.of(task) is not None, sent)
                time.sleep(max(person_page.SEEN_FOR, person_page.HELD_FOR))

    def test_a_page_that_another_tab_covered_is_read_again(self):
        task = self.asks()
        self.look()
        self.tasks.turn(self.view, self.tasks.asked[0])
        fill = self.tasks.opened(self.view, time.time()).fill
        fill(110, 40)
        time.sleep(person_page.SEEN_FOR)
        self.tasks.covered()
        fill(110, 40)
        self.tasks.press("1")
        self.assertIsNone(person_answer.of(task))
        time.sleep(person_page.SEEN_FOR)
        self.tasks.press("1")
        self.assertEqual(person_answer.of(task).option, 1)

    def test_a_key_right_after_f8_reaches_the_page_although_the_answer_took_the_question_away(self):
        keys = self.root / "keys"
        self._engine("respawn-pane", "-k", "-t", f"{self.cockpit}.0", "--", "sh", "-c", 'stty raw -echo; cat -v > "$0"', str(keys))
        self.asks()
        self.goes("atlas")
        self._released()
        self.drawn()
        time.sleep(person_page.SEEN_FOR)
        self.above.answer(1, self.view)
        wait_until(keys.exists, "the cockpit to read")
        self._press("F8")
        wait_until(lambda: keys.read_text().endswith("~"), "F8 in the cockpit")
        self.look()
        self.tasks.turn(self.view, self.above.to_the_page())
        self._press("u")
        wait_until(lambda: keys.read_text().endswith("~u"), "the next key in the cockpit")
        time.sleep(engine.ALL_KEYS_FOR + 0.2)
        self.assertEqual(self._engine("list-clients", "-F", "#{client_key_table}"), "root")
