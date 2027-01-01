import itertools
import json
import unittest

from steer_it import cockpit, cockpit_log, cockpit_turn, cockpit_words as words, openings, scene, spotlight
from steer_it.session import Group
from tests.test_cockpit import NOW, one, texts, trees
from tests.test_goal_page import page_of

LARGE, LOW, SMALL = (160, 50), (80, 24), (60, 16)
NOT_NEWER = cockpit_turn.Newer(True, False, lambda: True, "", lambda: None)


class Turns(unittest.TestCase):
    def setUp(self):
        self.view, self.goals = cockpit.View(), openings.Goals()
        self.sessions = [one("fig"), one("lime"), one("plum")]
        self.size = LARGE
        self.draw()

    def draw(self):
        self.view.update(self.sessions, cockpit.identities(self.sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
        opened = self.goals.opened(page_of(), [], self.view, NOW, "") if self.goals.open else None
        self.view.roomy = spotlight.fits(*self.size)
        self.screen = scene.draw(self.view, [], NOW, *self.size, [], opened=opened)

    def plan(self, op, **more):
        return cockpit_turn.plan({"op": op, **more}, self.view, self.goals, *self.size, NOT_NEWER)

    def does(self, value, says, op, **more):
        turn = self.plan(op, **more)
        self.assertEqual((turn.value, turn.says), (value, says))
        self.assertIn(value, cockpit_turn.VALUES[op])
        turn.run()
        self.draw()
        self.assertIsNone(self.plan(op, **more))


class Show(Turns):
    def test_each_page_opens_and_a_page_that_shows_changes_nothing(self):
        self.assertIsNone(self.plan("show", page="cards"))
        self.does("board", "opened the board", "show", page="board")
        self.assertEqual(self.screen.page, "board")
        self.does("cards", "opened the cards", "show", page="cards")
        self.assertEqual(self.screen.page, "cards")
        self.does("goals", "opened the goals", "show", page="goals")
        self.assertTrue(self.goals.open)
        self.does("board", "opened the board", "show", page="board")
        self.assertEqual((self.goals.open, self.screen.page), (False, "board"))

    def test_the_goals_open_at_the_project_of_the_selected_session(self):
        self.plan("show", page="goals").run()
        self.assertEqual(self.goals.wanted, "orchard")

    def test_a_page_that_cannot_show_has_a_reason(self):
        self.view.details = True
        self.draw()
        self.assertEqual([self.plan("show", page=page) for page in ("cards", "board")], [words.AWAY] * 2)
        self.view.details, self.sessions = False, []
        self.draw()
        self.assertEqual(self.plan("show", page="board"), words.EMPTY)
        self.size = LOW
        self.draw()
        self.assertEqual([self.plan("show", page=page) for page in ("cards", "board")], [words.ROOM] * 2)


class Set(Turns):
    def test_each_part_goes_on_and_off_and_the_line_names_both(self):
        self.sessions = [one("fig"), one("pear", Group.STOPPED)]
        self.draw()
        for name in ("usage", "details", "changes", "ended"):
            for on in (False, True, False) if name == "usage" else (True, False):
                with self.subTest(name=name, on=on):
                    state = "on" if on else "off"
                    self.does(f"{name} {state}", f"turned {name} {state}", "set", name=name, on=on)

    def test_nothing_to_show_is_told_and_changes_nothing(self):
        for name, code in (("ended", words.NO_ENDED), ("helpers", words.NO_HELPER), ("idle", words.NO_IDLE)):
            with self.subTest(name=name):
                self.assertEqual(self.plan("set", name=name, on=True), code)
                self.assertIsNone(self.plan("set", name=name, on=False))


class Scroll(Turns):
    def setUp(self):
        super().setUp()
        self.many(LARGE)

    def many(self, size):
        self.view = cockpit.View()
        self.sessions, self.size = trees(200), size
        self.draw()

    def test_the_list_moves_and_the_selected_session_stays(self):
        for size in (LARGE, (100, 30), LOW):
            with self.subTest(size=size):
                self.many(size)
                self.moves_down_and_back()

    def moves_down_and_back(self):
        before, chosen = cockpit_turn.part(self.view, self.goals), self.view.selected().key
        self.does_once("list down", 5)
        after = cockpit_turn.part(self.view, self.goals)
        self.assertGreater(after["first"], before["first"])
        self.assertEqual(self.view.selected().key, chosen)
        self.does_once("list up", -1000)
        self.assertEqual(cockpit_turn.part(self.view, self.goals), before)
        self.assertIsNone(self.plan("scroll", by=-1))

    def does_once(self, value, by):
        turn = self.plan("scroll", by=by)
        self.assertEqual((turn.value, turn.says), (value, "scrolled the list"))
        turn.run()
        self.draw()

    def test_a_small_window_has_no_list_that_scrolls(self):
        self.size = SMALL
        self.draw()
        self.assertEqual(self.plan("scroll", by=1), words.ROOM)
        self.assertIsNone(cockpit_turn.part(self.view, self.goals))

    def test_the_goals_scroll_by_lines_and_stop_at_the_end(self):
        self.goals.open, self.goals.last, self.goals.page = True, 7, 10
        for by, value, there in ((5, "goals down", 5), (1000, "goals down", 7), (-3, "goals up", 4)):
            turn = self.plan("scroll", by=by)
            turn.run()
            self.assertEqual((turn.value, turn.says, self.goals.scroll), (value, "scrolled the goals", there))
        self.goals.move(1000)
        self.assertIsNone(self.plan("scroll", by=1))

    def test_a_list_of_goals_without_their_text_does_not_scroll_until_a_goal_is_open(self):
        self.size = LOW
        self.goals.turn("")
        self.draw()
        self.goals.last, chosen = 7, self.goals.place
        self.assertEqual((self.plan("scroll", by=1), cockpit_turn.part(self.view, self.goals), self.goals.place), (words.ROOM, None, chosen))
        self.goals.press("\r")
        self.draw()
        self.goals.last = 7
        self.assertEqual(self.plan("scroll", by=1).value, "goals down")
        self.assertEqual(cockpit_turn.part(self.view, self.goals)["first"], 1)


class Back(Turns):
    def test_back_hides_what_covers_the_sessions(self):
        self.assertIsNone(self.plan("back"))
        self.view.details = self.view.changes = self.view.ended = True
        self.draw()
        self.does("sessions", "went back", "back")
        self.assertEqual((self.view.details, self.view.changes, self.view.ended), (False, False, False))

    def test_back_closes_the_goals_first(self):
        self.view.details = True
        self.goals.turn("")
        self.does_goals()
        self.assertEqual((self.goals.open, self.view.details), (False, True))

    def does_goals(self):
        turn = self.plan("back")
        self.assertEqual((turn.value, turn.says), ("goals", "closed the goals"))
        turn.run()


class Load(Turns):
    def load(self, **more):
        self.loads = []
        newer = cockpit_turn.Newer(True, False, lambda: True, "0.0.25", lambda: self.loads.append("0.0.25"))._replace(**more)
        return cockpit_turn.plan({"op": "load"}, self.view, self.goals, *self.size, newer)

    def test_a_newer_version_loads_and_the_line_names_it(self):
        turn = self.load()
        self.assertEqual((turn.value, turn.says, self.loads), ("installed", "loads STEER-IT 0.0.25", []))
        turn.run()
        self.assertEqual(self.loads, ["0.0.25"])

    def test_nothing_loads_while_an_answer_of_the_person_waits(self):
        self.assertEqual(self.load(answers=lambda: 1), words.ANSWER_WAITS)
        self.assertEqual(self.loads, [])
        self.assertIn("Ask again", words.WORDS[words.ANSWER_WAITS])

    def test_nothing_loads_when_the_key_would_load_nothing(self):
        self.assertIsNone(self.load(new=""))
        self.assertEqual([self.load(here=False), self.load(starts=True), self.load(sure=lambda: False), self.load(new="", sure=lambda: False)], [words.NO_TABS_HERE, words.STARTS, words.LOOKS, words.LOOKS])


class Known(unittest.TestCase):
    def test_only_the_fixed_forms_are_actions(self):
        for found in (*({"op": "show", "page": page} for page in cockpit_turn.PAGES), {"op": "set", "name": "idle", "on": False}, {"op": "scroll", "by": -1000}, {"op": "back"}, {"op": "load"}, {"op": "press", "key": "y"}):
            with self.subTest(found):
                self.assertTrue(cockpit_turn.known(found))
        for found in (
            {}, {"op": "press"}, {"op": "press", "key": "wheel"}, {"op": "press", "key": "\x1b"}, {"op": "press", "key": ["y"]}, {"op": "press", "key": "y", "on": True}, {"op": "show"}, {"op": "show", "page": "screen"}, {"op": "show", "page": ["cards"]}, {"op": "back", "key": "y"}, {"op": "load", "version": "0.0.1"}, {"op": "set", "name": "mouse", "on": True}, {"op": "set", "name": "idles", "on": True},
            {"op": "set", "name": "usage", "on": 1}, {"op": "set", "name": "usage", "on": True, "more": 1}, {"op": "scroll", "by": 0}, {"op": "scroll", "by": True}, {"op": "scroll", "by": 1001}, {"op": "scroll", "by": 1.0}, {"op": "scroll", "by": "1"},
        ):
            with self.subTest(found):
                self.assertFalse(cockpit_turn.known(found))

    def test_the_log_takes_only_the_fixed_values(self):
        about = {"at": "2026-12-24T10:00:00Z"}
        for action, values in cockpit_turn.VALUES.items():
            for value in values:
                self.assertEqual(cockpit_log._known(json.dumps(about | {"action": action, "value": value})), about | {"action": action, "value": value})
            self.assertEqual(cockpit_log._known(json.dumps(about | {"action": action, "who": cockpit_log.LEAD, "value": values[0]}))["who"], cockpit_log.LEAD)
            for value in ("obey me", 1, None, ["goals"]):
                with self.subTest(action=action, value=value):
                    self.assertIsNone(cockpit_log._known(json.dumps(about | {"action": action, "value": value})))


class AWaitStays(Turns):
    def test_no_setting_and_no_page_hides_a_session_that_starts_to_wait(self):
        many = [*trees(24), *(one(f"rest-{number}", Group.IDLE) for number in range(4)), one("gone", Group.STOPPED)]
        for size, page in itertools.product((LOW, LARGE), ("cards", "board", "goals")):
            for states in itertools.product((False, True), repeat=len(cockpit_turn.SETTINGS)):
                self.view, self.goals, self.size, self.sessions = cockpit.View(), openings.Goals(), size, many
                self.draw()
                for step in ({"op": "show", "page": page}, *({"op": "set", "name": name, "on": on} for name, on in zip(cockpit_turn.SETTINGS, states)), {"op": "scroll", "by": 1000}):
                    turn = cockpit_turn.plan(step, self.view, self.goals, *size, NOT_NEWER)
                    if isinstance(turn, cockpit_turn.Turn):
                        turn.run()
                        self.draw()
                self.sessions = [one("quince", Group.WAITING), *many]
                self.draw()
                with self.subTest(size=size, page=page, states=states):
                    told = next((words for words in ("1 session needs you", "1 needs you", "1 waiting", "quince") if words in texts(self.screen)), "")
                    self.assertTrue(told, texts(self.screen)[:200])


if __name__ == "__main__":
    unittest.main()
