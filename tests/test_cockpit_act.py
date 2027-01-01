import os
import tempfile
import threading
import time
import unittest
from functools import partial
from unittest import mock

from steer_it import cockpit, cockpit_act, cockpit_log, cockpit_turn, cockpit_words as words, openings, scene
from steer_it.cockpit_rules import Asked, HandOver, Place
from steer_it.session import Group
from tests.test_cockpit import DOWN, one, shown


def codex(name, **more):
    return cockpit_act.Session(Group.WORKING, "codex", name, "orchard", "prunes", 0.0, id=f"id-{name}", tab_name="quince", **more)


class Choosing(unittest.TestCase):
    def setUp(self):
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}))
        self.typed = self.enterContext(mock.patch.object(cockpit_act.select, "select", return_value=([], [], [])))
        self.now = 0.0
        self.asked = threading.Event()
        self.actions = HandOver(self.asked.set)
        self.acting = cockpit_act.Acting(self.actions, lambda: self.now)
        self.view, self.goals, self.size = cockpit.View(), openings.Goals(), (160, 50)
        self.sessions = [one("fig"), one("lime"), one("plum")]
        self.loads = []
        self.newer = cockpit_turn.Newer(True, False, lambda: True, "0.0.25", lambda: self.loads.append("0.0.25"))
        self.draw()
        self.now = 100.0

    def draw(self, **more):
        shown(self.view, self.sessions, **more)

    def ask(self, action, place=None, still_waits=lambda: True, redraw=None):
        self.asked.clear()
        got = []
        asking = threading.Thread(target=lambda: got.append(self.actions.ask(Asked({"op": "choose"} | action, "Orchestrator", still_waits))))
        asking.start()
        self.assertTrue(self.asked.wait(10))
        self.acting.take(self.view, lambda: place or Place(), partial(cockpit_turn.plan, view=self.view, goals=self.goals, columns=self.size[0], rows=self.size[1], newer=self.newer))
        (redraw or self.draw)()
        self.acting.drawn(self.view, {"page": "cards"})
        asking.join(10)
        return got[0]

    def refused(self, code, action, **more):
        before = self.view.selected()
        reply = self.ask(action, **more)
        self.assertEqual(reply["code"], code)
        self.assertEqual(self.view.selected().key, before.key)
        self.assertEqual((self.acting.text(100), cockpit_log.last()), ("", []))
        return reply

    def test_the_page_says_which_agent_opened_or_closed_a_tab_until_a_key_comes_after_three_seconds(self):
        for action, words_ in (("open", "opened the tab"), ("send", "sent a text to"), ("close", "closed the tab")):
            with self.subTest(action):
                self.now += 100
                cockpit_log.keep({"action": action, "who": cockpit_log.LEAD, "name": "plum"})
                with mock.patch.object(cockpit_act.time, "strftime", return_value="12:40"):
                    self.acting.look()
                self.assertEqual(self.acting.text(100), f'Orchestrator {words_} "plum", 12:40')
                self.now += 1
                self.assertTrue(self.acting.key("j"))
                self.assertNotEqual(self.acting.text(100), "")
                self.now += 3
                self.assertTrue(self.acting.key("j"))
                self.acting.look()
                self.assertEqual(self.acting.text(100), "")

    def test_the_page_says_why_an_agent_closed_a_tab_when_there_is_room(self):
        for who in (cockpit_log.LEAD, cockpit_log.AGENT):
            self.now += 100
            cockpit_log.keep({"action": "close", "who": who, "name": "plum", "reason": "its work\x1b[2J is merged"})
            with mock.patch.object(cockpit_act.time, "strftime", return_value="12:40"):
                self.acting.look()
            told = f'{who} closed the tab "plum", 12:40'
            self.assertTrue(self.acting.text(120).startswith(f"{told}, because: its work"))
            self.assertNotIn("\x1b", self.acting.text(120))
            self.assertEqual(self.acting.text(50), told)

    def test_the_line_of_an_action_stays_when_a_tab_was_opened_right_before_it(self):
        for number, (action, said) in enumerate((({"op": "show", "page": "goals"}, "opened the goals"), ({"op": "back"}, "closed the goals"), ({"name": "lime"}, 'chose "lime"'))):
            with self.subTest(action):
                self.now += 100
                cockpit_log.keep({"action": "open", "who": cockpit_log.LEAD, "name": f"plum-{number}"})
                self.assertNotIn("code", self.ask(action, redraw=self.looks_and_draws))
                self.acting.look()
                self.assertRegex(self.acting.text(100), rf"^Orchestrator {said}, [0-9]{{2}}:[0-9]{{2}}$")

    def test_a_tab_that_opens_before_the_action_is_drawn_is_told_after_the_drawing(self):
        seen = []

        def redraw():
            cockpit_log.keep({"action": "open", "who": cockpit_log.LEAD, "name": "plum"})
            self.looks_and_draws()
            seen.append(self.acting.text(100))

        self.ask({"op": "show", "page": "goals"}, redraw=redraw)
        self.assertRegex(seen[0], "^Orchestrator opened the goals, ")
        self.acting.look()
        self.assertRegex(self.acting.text(100), '^Orchestrator opened the tab "plum", ')

    def looks_and_draws(self):
        self.acting.look()
        self.draw()

    def test_the_page_says_nothing_of_a_person_or_of_what_happened_before_it_opened(self):
        cockpit_log.keep({"action": "open", "who": cockpit_log.LEAD, "name": "plum"})
        acting = cockpit_act.Acting(self.actions, lambda: self.now)
        acting.look()
        self.assertEqual(acting.text(100), "")
        cockpit_log.keep({"action": "close", "who": cockpit_log.PERSON, "name": "plum"})
        acting.look()
        self.assertEqual(acting.text(100), "")

    def test_a_session_is_chosen_by_its_name_and_by_its_id(self):
        for name in ("plum", "id-lime"):
            with self.subTest(name=name):
                self.now += 100
                reply = self.ask({"name": name})
                chosen = self.view.selected().session
                self.assertIn(name, (chosen.name, chosen.id))
                self.assertEqual(reply["chosen"], {"tool": "claude", "number": self.view.selected().number, "id": chosen.id})
                self.assertRegex(self.acting.text(100), rf'^Orchestrator chose "{chosen.name}", [0-9]{{2}}:[0-9]{{2}}$')
        self.assertEqual([(each["action"], each["name"]) for each in cockpit_log.last()], [("choose", "plum"), ("choose", "lime")])

    def test_a_name_that_is_not_there_twice_there_or_not_on_the_screen_is_refused(self):
        self.refused(words.NOBODY, {"name": "pear"})
        self.view.folded = [one("pear")]
        self.refused(words.HIDDEN, {"name": "pear"})
        self.view.folded = []
        self.sessions.append(one("fig", folder="cellar"))
        self.draw()
        self.refused(words.TWO, {"name": "fig"})

    def test_a_session_on_the_screen_goes_before_an_ended_one_with_its_name(self):
        self.view.folded = [one("lime", folder="cellar")]
        self.assertEqual(self.ask({"name": "lime"})["chosen"]["id"], "id-lime")

    def test_a_session_that_the_list_hides_still_counts_as_the_second_one_with_a_name(self):
        self.view.hidden = [mock.Mock(session=one("lime", folder="cellar"))]
        self.refused(words.TWO, {"name": "lime"}, redraw=lambda: None)

    def test_codex_and_copilot_are_found_by_the_name_of_their_tab_and_stay_without_a_name(self):
        self.sessions.append(codex("secret words"))
        self.draw()
        self.refused(words.NOBODY, {"name": "secret words"})
        self.refused(words.NOBODY, {"name": "id-secret words"})
        reply = self.ask({"name": "quince"})
        number = self.view.selected().number
        self.assertEqual(reply["chosen"], {"tool": "codex", "number": number, "id": None})
        self.assertIn(f'chose "codex {number}"', self.acting.text(100))
        self.assertEqual([(each["tool"], each["number"], "name" in each) for each in cockpit_log.last()], [("codex", number, False)])

    def test_a_session_that_waits_for_the_person_is_not_left_for_one_that_does_not_wait(self):
        self.sessions[1:] = [one("lime", Group.WAITING), one("plum")]
        self.draw()
        self.refused(words.HELD, {"name": "plum"})
        self.assertEqual(self.ask({"name": "lime"})["chosen"]["id"], "id-lime")

    def test_the_next_session_that_waits_and_the_orchestrator_are_found(self):
        self.refused(words.NO_WAIT, {"next_waiting": True})
        self.refused(words.NO_LEAD, {"role": "orchestrator"})
        lead = {"lime": {"role": "orchestrator"}}
        self.draw(told=lead)
        self.assertEqual(self.ask({"role": "orchestrator"}, redraw=lambda: self.draw(told=lead))["chosen"]["id"], "id-lime")
        self.sessions[0], self.sessions[2] = one("fig", Group.WAITING), one("plum", Group.WAITING)
        self.draw()
        for _ in range(2):
            self.now += 100
            self.assertIsNotNone(self.ask({"next_waiting": True})["chosen"])
        self.assertEqual({each["name"] for each in cockpit_log.last()}, {"lime", "fig", "plum"})

    def test_a_key_that_waits_unread_stops_the_action(self):
        self.typed.return_value = ([0], [], [])
        self.assertEqual(self.refused("key", {"name": "plum"})["wait"], 10)

    def test_a_key_less_than_ten_seconds_ago_stops_the_action(self):
        self.acting.key("j")
        self.now += 9
        self.assertEqual(self.refused("key", {"name": "plum"})["wait"], 1)
        self.now += 1
        self.assertIn("chosen", self.ask({"name": "plum"}))

    def test_a_person_who_comes_back_from_another_tab_counts_as_a_key(self):
        self.acting.away(True)
        self.now += 60
        self.acting.away(False)
        self.assertEqual(self.refused("key", {"name": "plum"})["wait"], 10)
        self.now += 10
        self.acting.away(False)
        self.assertIn("chosen", self.ask({"name": "plum"}))

    def test_a_new_size_counts_as_a_key(self):
        self.acting.resized()
        self.refused("key", {"name": "plum"})

    def test_a_box_a_docked_session_and_a_keyboard_elsewhere_stop_the_action(self):
        for place, code in ((Place(box=True), "box"), (Place(docked=True), "docked"), (Place(small=True), "small"), (Place(keyboard_here=False), "docked"), (Place(keyboard_here=None), "keyboard")):
            with self.subTest(code=code):
                self.refused(code, {"name": "plum"}, place=place)

    def test_nobody_acts_for_a_program_that_left(self):
        self.refused("gone", {"name": "plum"}, still_waits=lambda: False)

    def test_an_action_that_cannot_be_logged_does_not_start(self):
        with mock.patch.object(cockpit_log, "keep", side_effect=OSError):
            self.refused(words.LOG, {"name": "plum"})

    def test_a_session_that_left_before_the_drawing_is_not_reported_as_chosen(self):
        self.assertEqual(self.ask({"name": "plum"}, redraw=lambda: shown(self.view, self.sessions[:2]))["code"], "unsure")

    def test_a_key_right_after_the_change_does_nothing_and_the_line_says_so(self):
        self.ask({"name": "plum"})
        self.now += 1.9
        self.assertFalse(self.acting.key("x"))
        self.assertTrue(self.acting.text(100).endswith(". Your key did nothing"))
        self.now += 0.1
        self.assertTrue(self.acting.key(DOWN))
        self.assertEqual(self.acting.text(100), "")

    def test_the_wall_clock_changes_no_waiting_time(self):
        self.assertIs(cockpit_act.Acting(self.actions).clock, time.monotonic)
        self.acting.key("j")
        with mock.patch.object(cockpit_act.time, "strftime", return_value="03:07"), mock.patch.object(time, "time", return_value=time.time() + 86_400):
            self.refused("key", {"name": "plum"})
            self.now += 10
            self.ask({"name": "plum"})
            self.assertFalse(self.acting.key("x"))
        self.assertIn(", 03:07", self.acting.text(100))

    def test_an_action_that_changes_the_view_answers_after_the_drawing_with_the_screen(self):
        self.assertEqual(self.ask({"op": "set", "name": "details", "on": True}), {"changed": True, "screen": {"page": "cards"}})
        self.assertTrue(self.view.details)
        self.assertRegex(self.acting.text(100), r"^Orchestrator turned details on, [0-9]{2}:[0-9]{2}$")
        self.assertFalse(self.acting.key("x"))
        self.assertEqual([{name: each[name] for name in ("action", "value")} for each in cockpit_log.last()], [{"action": "set", "value": "details on"}])

    def test_the_load_is_logged_and_answered_before_the_cockpit_ends(self):
        said = []
        self.assertEqual(self.ask({"op": "load"}, redraw=lambda: said.append(self.acting.leaves())), {"loads": True})
        self.assertEqual((said, self.loads), (["Orchestrator"], ["0.0.25"]))
        self.assertEqual([(each["action"], each["who"], each["value"]) for each in cockpit_log.last()], [("load", "Orchestrator", "installed")])

    def test_the_load_is_refused_as_each_other_action_and_nothing_loads(self):
        for place, code in ((Place(box=True), "box"), (Place(docked=True), "docked"), (Place(keyboard_here=False), "docked"), (Place(small=True), "small"), (Place(keyboard_here=None), "keyboard")):
            with self.subTest(code=code):
                self.refused(code, {"op": "load"}, place=place)
        self.acting.key("x")
        self.refused("key", {"op": "load"})
        self.now += 11
        self.sessions = [one("fig"), one("lime", Group.WAITING)]
        self.draw()
        self.refused(words.HELD, {"op": "load"})
        self.assertEqual(self.loads, [])

    def test_only_the_load_runs_behind_a_tab_that_rests(self):
        behind = Place(keyboard_here=False, tab_rests=301.0)
        for action in ({"name": "plum"}, {"op": "set", "name": "details", "on": True}):
            self.refused("docked", action, place=behind)
        self.assertEqual(self.refused("tab", {"op": "load"}, place=behind._replace(tab_rests=100.0))["wait"], 200)
        self.assertEqual(self.ask({"op": "load"}, place=behind, redraw=self.acting.leaves), {"loads": True})

    def test_an_action_that_changes_nothing_says_so_and_holds_no_key_back(self):
        self.assertEqual(self.ask({"op": "set", "name": "usage", "on": True}), {"changed": False, "screen": {"page": "cards"}})
        self.assertEqual((self.acting.text(100), cockpit_log.last()), ("", []))
        self.assertTrue(self.acting.key("x"))

    def test_a_session_that_waits_stops_each_action_but_back(self):
        self.view.details = True
        for waiting in ([one("lime", Group.WAITING)], [one("lime")]):
            self.sessions[1:] = waiting
            self.draw()
            if len(self.view.rows) == 2 and not any(row.waits for row in self.view.rows):
                self.view.hidden = [mock.Mock(waits=True)]
            for action in ({"op": "show", "page": "goals"}, {"op": "set", "name": "usage", "on": False}, {"op": "scroll", "by": 1}):
                with self.subTest(action):
                    self.refused(words.HELD, action, redraw=lambda: None)
        self.sessions[1:] = [one("lime", Group.WAITING)]
        self.draw()
        self.assertTrue(self.ask({"op": "back"})["changed"])

    def test_only_the_goals_that_an_action_opened_are_its_own_until_a_key(self):
        self.assertFalse(self.acting.own_goals)
        self.ask({"op": "show", "page": "goals"})
        self.assertTrue(self.goals.open and self.acting.own_goals)
        self.now += 100
        self.ask({"op": "set", "name": "usage", "on": False})
        self.assertTrue(self.acting.own_goals)
        self.acting.key("j")
        self.assertFalse(self.acting.own_goals)

    def test_a_refused_action_leaves_the_view_as_it_is(self):
        self.typed.return_value = ([0], [], [])
        for action in ({"op": "show", "page": "goals"}, {"op": "set", "name": "usage", "on": False}, {"op": "back"}):
            with self.subTest(action):
                self.view.details = True
                self.refused("key", action)
                self.assertEqual((self.view.usage, self.view.details, self.goals.open), (True, True, False))

    def test_the_line_of_each_action_fits_80_by_24_with_the_word_about_the_key(self):
        room = scene.note_room(self.view, 80, 24)
        says = ["scrolled the goals", "scrolled the list", "went back", "closed the goals", *(f"opened the {page}" for page in cockpit_turn.PAGES), *(f"turned {value}" for value in cockpit_turn.VALUES["set"]), *(f"pressed {key}" for key in cockpit_turn.VALUES["press"])]
        for did in says:
            self.acting.rules.changed(cockpit_act.Shown("Orchestrator", "", "12:40", did))
            self.acting.key("x")
            for columns in (cockpit_act.LEAST_ROOM, room):
                with self.subTest(did=did, columns=columns):
                    text = self.acting.text(columns)
                    self.assertLessEqual(cockpit.width_of(text), columns)
                    self.assertRegex(text, rf"^Orchestrator {did}, 12:40\. (Your key did nothing|Key held back)$")

    def test_the_whole_line_fits_a_window_of_80_by_24(self):
        self.sessions.append(one("long-" + "name" * 20))
        self.draw()
        room = scene.note_room(self.view, 80, 24)
        self.assertGreaterEqual(room, cockpit_act.LEAST_ROOM)
        self.ask({"name": self.sessions[-1].name})
        self.acting.key("x")
        for columns in (cockpit_act.LEAST_ROOM, room):
            with self.subTest(columns=columns):
                text = self.acting.text(columns)
                self.assertLessEqual(cockpit.width_of(text), columns)
                self.assertRegex(text, r'^Orchestrator chose "l.*", [0-9:]{5}\. Your key did nothing$')


if __name__ == "__main__":
    unittest.main()
