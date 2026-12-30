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


class Stands(Hosting):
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

    def test_the_whole_question_stands_above_the_session_each_time_its_tab_opens(self):
        self.asks()
        pane = self._engine("display-message", "-p", "-t", self.tabs["atlas"], "#{pane_id}")
        for round_ in (1, 2):
            with self.subTest(round=round_):
                self.hosting.show(self.tabs["atlas"])
                self.assertTrue(self.look())
                self.assertTrue(self.above.on)
                self.assertEqual(self.where(), (True, pane))
                for words in ("atlas", "Which names do we use?", WHY, *OPTIONS, "recommended", "[Alt+1-3] answer"):
                    self.assertIn(words, self.drawn())
                self.assertGreaterEqual(int(self._engine("display-message", "-p", "-t", pane, "#{pane_height}")), above.LEAST_SESSION)
                self.hosting.show(self.tabs["birch"])
                self.look()
                self.assertFalse(self.above.on)
                self.assertEqual(self.hosting.shown(), self.tabs["birch"])
                self.assertIsNone(self.hosting.docked())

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

    def test_an_answer_that_the_session_does_not_hear_opens_with_f8_and_goes_over_with_enter(self):
        for hears, says in ((True, above.SENT), (False, above.BY_YOU)):
            with self.subTest(hears=hears), mock.patch.object(self.opener, "hears", return_value=hears), mock.patch.object(self.hosting, "tell") as told:
                task = self.asks(text=f"Which names do we use, {hears}?")
                self.hosting.show(self.tabs["atlas"])
                self.look()
                self.drawn()
                time.sleep(person_page.SEEN_FOR)
                self.above.answer(1, self.view)
                told.assert_called_once_with(says.format(name="atlas"))
                self.look()
                self.tasks.turn(self.view, self.above.just_answered())
                self.assertEqual((self.tasks.chosen, self.tasks.entered), ((task.key, task.number), True))
                self.assertIsNone(self.tasks.take_over(self.view))
                time.sleep(person_page.HELD_FOR)
                self.tasks.press("\r")
                session, line = self.tasks.take_over(self.view)
                self.assertEqual(session.name, "atlas")
                self.assertIn(OPTIONS[0], line)
                self.tasks.leave()
                self.assertIsNone(self.above.just_answered())
