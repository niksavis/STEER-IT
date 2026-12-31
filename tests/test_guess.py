import io
import itertools
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from unittest import mock

from steer_it import cockpit, engine, facts, guess, herdr, needs, opening, person_box, question, scene, signs, watch
from steer_it.cockpit import Line, View
from steer_it.live import Feed
from steer_it.session import Group, Session
from tests.test_calm import NOW, claude_said, rests, session
from tests.test_question import Ask

JOKE = "The Orchestrator runs the entire building and he does not have a MAILBOX, chat. Sir, where do we put your letters?"
REAL = "The page is ready. Shall I publish it?"
ABOVE_A_LIST = "What changed?\n\n- The page is built.\n- The tests pass."
GUESSES = {"the joke": JOKE, "a real question without steer ask": REAL, "a question above a list": ABOVE_A_LIST}
ASKED = {"question": "Which lane?", "asked_at": NOW - 60, "open": True}


def seen(view: View, sessions: list[Session], told: dict | None = None) -> View:
    view.update(sessions, cockpit.identities(sessions), lambda one: "orchard", lambda one: dict(told or {}), lambda one: [])
    return view


def words_of(view: View) -> list[str]:
    return [cockpit.state_of(row)[1] for row in view.rows]


class TwoWords(unittest.TestCase):
    def test_a_question_in_the_text_is_only_a_guess_and_calls_nobody(self):
        for (case, text), level_two in itertools.product(GUESSES.items(), (False, True)):
            if text == ABOVE_A_LIST and not level_two:
                continue
            with self.subTest(case=case, level_two=level_two), mock.patch.object(herdr, "notify") as rings:
                view = seen(View(), [claude_said(text, level_two=level_two), session("plum")])
                self.assertEqual(sorted(words_of(view)), ["may ask", "works"])
                self.assertEqual((signs.words(view), view.waits_elsewhere, any(row.waits for row in view.rows)), (signs.NOTHING, 0, False))
                self.assertRegex("\n".join(line.text for line in scene.draw(view, [], NOW, 120, 40, [Line("")], Feed(NOW)).lines), r"\? \d +fig may ask")
                rings.assert_not_called()

    def test_a_known_fact_asks_you_and_is_never_a_guess(self):
        for case, one, told in (
            ("a task of steer ask", rests(), ASKED),
            ("a task of steer ask while it works", session("fig"), ASKED),
            ("a permission prompt", session("fig", Group.WAITING, text="permission prompt"), {}),
            ("a permission prompt below a question", session("fig", Group.WAITING, text=REAL), {}),
            ("an open question box", session("fig", Group.WAITING, text="input needed"), {}),
            ("a permission prompt after a steer ask", session("fig", Group.WAITING, text="permission prompt"), {guess.HAS_TASK: True}),
        ):
            with self.subTest(case=case):
                view = seen(View(), [one], told)
                self.assertEqual((words_of(view), signs.words(view)), (["asks you"], "fig asks you"))
                self.assertEqual(guess.word(one, told), "asks you")

    def test_only_an_open_task_of_steer_ask_stops_the_guess_and_not_one_that_was_answered(self):
        for open_task, words, called in ((True, "idle", ""), (False, "may ask", REAL)):
            with self.subTest(open_task=open_task):
                view = seen(View(), [claude_said(REAL, level_two=True)], {guess.HAS_TASK: open_task})
                self.assertEqual((words_of(view), signs.words(view)), ([words], signs.NOTHING))
                found = guess.whole(view.rows[0].session, view.rows[0].told)
                self.assertEqual(found.question if found else "", called)

    def test_an_answer_without_a_question_in_the_part_that_is_read_is_no_guess(self):
        for case, one in (("no question", rests()), ("only the last line is read", claude_said(ABOVE_A_LIST))):
            with self.subTest(case=case):
                self.assertEqual(words_of(seen(View(), [one])), ["idle"])


class LookedAt(unittest.TestCase):
    def setUp(self):
        self.view = seen(View(), [claude_said(REAL), rests("plum")])
        self.key = next(row.key for row in self.view.rows if row.name == "fig")

    def word(self, one: Session) -> str:
        seen(self.view, [one, rests("plum")])
        return next(cockpit.state_of(row)[1] for row in self.view.rows if row.key == self.key)

    def test_a_guess_stays_until_the_person_looked_at_its_session(self):
        self.assertEqual([self.word(claude_said(REAL)) for _ in range(3)], ["may ask"] * 3)
        self.view.look(next(row.key for row in self.view.rows if row.key != self.key))
        self.assertEqual(self.word(claude_said(REAL)), "may ask")
        self.view.look(self.key)
        self.assertEqual([self.word(claude_said(REAL)) for _ in range(3)], ["idle"] * 3)

    def test_a_guess_ends_when_the_session_works_and_the_same_words_later_are_new(self):
        self.view.look(self.key)
        self.assertEqual(self.word(claude_said(REAL)), "idle")
        self.assertEqual(self.word(replace(claude_said(REAL), group=Group.WORKING, question_at=None)), "works")
        self.assertEqual(self.word(claude_said(REAL)), "may ask")

    def test_a_new_question_after_a_look_is_shown(self):
        self.view.look(self.key)
        self.assertEqual(self.word(claude_said("The page is out. Shall I tell the others?")), "may ask")

    def test_a_look_does_not_hide_a_known_fact(self):
        self.view.look(self.key)
        self.assertEqual(self.word(session("fig", Group.WAITING, id="fig-1", text="permission prompt")), "asks you")


class Visited(unittest.TestCase):
    def test_the_session_whose_tab_is_in_front_or_was_opened_is_the_one_last_seen(self):
        opener, one, other = opening.Opener(mock.create_autospec(engine.TmuxEngine, instance=True)), rests(), rests("plum")
        with mock.patch.object(opener, "in_front", return_value=(True, one)):
            self.assertIs(opener.seen_last([one, other]), one)
            opener.visited = other
            self.assertEqual([opener.seen_last([one, other]) for _ in range(2)], [other, one])


class InView(unittest.TestCase):
    def test_the_sessions_in_view_are_the_one_in_front_and_the_one_beside_the_list_while_the_cockpit_is_in_front(self):
        fig, plum = ("claude", "fig", "", 0), ("claude", "plum", "", 0)
        for case, hidden, here, in_front, expected in (
            ("beside the list", False, fig, None, {fig}),
            ("another tab is in front of the docked one", True, fig, plum, {plum}),
            ("a program without a row is in front of the docked one", True, fig, None, set()),
            ("a tab was opened and left again", False, None, plum, {plum}),
            ("a tab was opened and left again beside a docked one", False, fig, plum, {fig, plum}),
            ("only the list", False, None, None, set()),
        ):
            with self.subTest(case=case):
                self.assertEqual(watch._in_view(hidden, here, in_front), expected)


class ForAgents(Ask):
    def listed(self, *sessions: Session, as_json: bool = False):
        output = io.StringIO()
        with mock.patch.object(needs, "collect", return_value=(list(sessions), [])), mock.patch.object(needs, "context", return_value=needs.Context({}, {}, None, [])), redirect_stdout(output):
            (needs.run_json if as_json else needs.run)()
        return output.getvalue()

    def test_steer_needs_names_both_states_with_different_words(self):
        waiting, guessed = session("plum", Group.WAITING, text="permission prompt"), claude_said(JOKE)
        text = self.listed(waiting, guessed)
        self.assertRegex(text, r"(?s)^ASKS YOU\n[^\n]*plum.*\nMAY ASK \(a guess[^\n]*\n[^\n]*fig")
        rows = {row["name"]: (row["asks"], row["waits"]) for row in json.loads(self.listed(waiting, guessed, rests("lime"), as_json=True))["sessions"]}
        self.assertEqual(rows, {"plum": ("asks you", True), "fig": ("may ask", False), "lime": (None, False)})

    def test_steer_needs_shows_an_open_task_of_a_session_and_guesses_again_after_it(self):
        find, inside = self.agent("fig-1")
        with find, inside:
            self.run_ask("--question", "Which lane?", "--options", "north|south")
        self.assertEqual(question.with_a_task(), {"fig-1"})
        for busy in (False, True):
            one = replace(claude_said(JOKE), group=Group.WORKING) if busy else claude_said(JOKE)
            with self.subTest(busy=busy):
                self.assertRegex(self.listed(one), r"^ASKS YOU\n[^\n]*fig")
        with mock.patch.object(question, "open_by", return_value={}):
            self.assertNotRegex(self.listed(claude_said(JOKE)), "ASKS YOU|MAY ASK")
        person_box.close(person_box.every()[0], "not_needed", note="The lane is known")
        self.assertEqual(question.with_a_task(), frozenset())
        self.assertRegex(self.listed(claude_said(JOKE)), r"(?s)^No session is known[^\n]*\n\nMAY ASK[^\n]*\n[^\n]*fig")

    def test_a_conversation_without_a_task_is_not_in_the_list_of_those_with_an_open_one(self):
        self.assertEqual((question.with_a_task(), person_box.every()), (frozenset(), []))


class StartText(unittest.TestCase):
    def test_the_start_text_says_once_that_a_question_goes_through_steer_ask(self):
        self.assertIn("steer ask --question", facts.TO_THE_PERSON)
        self.assertEqual(facts.before("water the trees", []).count(facts.TO_THE_PERSON), 1)


if __name__ == "__main__":
    unittest.main()
