import re
import unittest
from dataclasses import replace
from itertools import product
from unittest import mock

from steer_it import cockpit, held, letters, signs
from steer_it.cockpit import View
from steer_it.session import Group, Kind, Session
from tests.test_calm import rests, session, shown, view_first, viewed

SIZES = ((170, 48), (80, 24))
EVERY = ((60, 20), (72, 18), (80, 24), (120, 40), (150, 46), (170, 48))
NOTHING = "nothing waits for you"
OWN_QUESTION = "May STEER-IT read the sessions? It reads the last answer.  [y] yes  [n] no"
LONG = "the-session-that-plants-each-tree-of-the-large-orchard"


def asks(name: str = "Orchestrator", **changes: object) -> Session:
    return session(name, Group.WAITING, **{"text": "permission prompt", **changes})


def silent(name: str, **changes: object) -> Session:
    return session(name, Group.UNKNOWN, tool="codex", **changes)


def asked(name: str) -> Session:
    return session(name, Group.IDLE, text="Shall I go north?")


def with_helpers(sessions: list[Session]) -> View:
    view, listed = View(), held.joined(sessions, {})
    view.helpers = True
    with mock.patch.object(cockpit, "lives_elsewhere", lambda pid: False):
        view.update(listed, cockpit.identities(listed), lambda one: "orchard", lambda one: {}, lambda one: [])
    return view


def view_named(view: View) -> str:
    return signs.words(view).upper()


class Words(unittest.TestCase):
    def check(self, view: View, words: str, sizes: tuple[tuple[int, int], ...] = SIZES) -> None:
        for (columns, rows), as_board in product(sizes, (False, True)):
            with self.subTest(size=(columns, rows), board=as_board), mock.patch.object(letters, "draw", wraps=letters.draw) as drawn, mock.patch.object(letters, "cut_out", wraps=letters.cut_out) as cut:
                text = shown(view, columns, rows, as_board)
                self.assertIn(words, view_first(view, columns, rows))
                self.assertLessEqual(text.lower().count(NOTHING), 1, text)
                large = {call.args[3] for call in drawn.call_args_list} | {call.args[4] for call in cut.call_args_list}
                if words == NOTHING:
                    self.assertFalse(large, text)
                elif columns >= 150 and not as_board and (view.asks or signs.waiting(view)):
                    self.assertIn(words.upper(), large)
                for sign in large - {f"{row.number} {row.name}".upper() for row in view.rows}:
                    self.assertTrue(sign == words.upper() or re.match(r"\d+ WAITING", sign), large)
                    self.assertEqual("NOT CHECKED" in sign, "not checked" in words, large)
                self.assertEqual(NOTHING in text, words == NOTHING, text)
                for old in ("NEEDS YOU", "ASKED YOU"):
                    self.assertNotIn(old, large)
                self.assertNotIn(cockpit.visible("asked you"), text)
                self.assertNotIn("waits not known", text)
                self.assertNotIn("nobody", text.lower())

    def test_nothing_waits(self):
        self.check(viewed([session("plum"), rests()]), NOTHING)

    def test_one_session_asks(self):
        self.check(viewed([asks(), session("plum")]), "Orchestrator asks you")
        self.check(viewed([asked("Orchestrator"), session("plum")]), NOTHING)

    def test_one_session_waits_without_a_question(self):
        self.check(viewed([asks(text=""), session("plum")]), "Orchestrator asks you")
        self.check(viewed([asks(text="did not start; its tab shows why"), session("plum")]), "Orchestrator asks you")

    def test_the_way_to_a_session_follows_its_tool_in_one_sentence(self):
        text = shown(viewed([asks(), session("plum"), rests()]), 80, 24, False)
        self.assertIn("claude, runs in another window.", text)
        self.assertNotIn(", It", text)

    def test_several_wait(self):
        self.check(viewed([asks(), asks("plum"), asked("fig"), session("lime")]), "2 waiting")

    def test_the_tasks_for_the_person_are_counted_and_nothing_waiting_goes(self):
        cases = (
            ([session("plum"), rests()], 2, "2 tasks for you"),
            ([session("plum"), rests()], 1, "1 task for you"),
            ([asks("plum"), session("lime")], 2, "plum asks you, 2 tasks for you"),
            ([silent("plum"), session("lime")], 2, "2 tasks for you, 1 not checked"),
        )
        for sessions, count, words in cases:
            view = viewed(sessions)
            view.for_you = count
            with self.subTest(words):
                self.check(view, words)
                self.assertEqual(signs.tone(view), signs.HOT)

    def test_a_task_shows_in_the_first_row_at_each_size_also_when_no_session_runs(self):
        for sessions, (columns, rows), as_board in product(([session("plum")], []), ((40, 12), *EVERY), (False, True)):
            view = viewed(sessions)
            view.for_you = 12
            with self.subTest(sessions=len(sessions), size=(columns, rows), board=as_board):
                self.assertIn("12 tasks for you", view_first(view, columns, rows))
                self.assertNotIn(NOTHING, shown(view, columns, rows, as_board))

    def test_a_narrow_window_counts_waits_and_tasks_together(self):
        view = viewed([asks(LONG), silent("fig")])
        view.for_you = 2
        self.assertEqual([signs.words(view, room) for room in (43, 40, 26)], ["1 waiting, 2 tasks for you, 1 not checked", "3 waiting, 1 not checked", "3 waiting, 1 not checked"])

    def test_some_sessions_were_not_read(self):
        self.check(viewed([silent("plum"), silent("fig"), session("lime"), rests("pear")]), "2 not checked")

    def test_a_known_wait_stands_before_the_sessions_that_were_not_read(self):
        self.check(viewed([asks(), silent("plum"), silent("fig"), session("lime")]), "1 waiting, 2 not checked")

    def test_the_large_sign_never_shows_a_part_of_the_numbers(self):
        own = viewed([asks(), session("plum")])
        own.asks = OWN_QUESTION
        own_unread = viewed([silent("fig"), session("plum")])
        own_unread.asks = OWN_QUESTION
        cases = (
            (viewed([asks(), rests("fig", text=""), session("plum")]), "1 WAITING, 1 NOT CHECKED"),
            (viewed([*(asks(f"plum-{at}") for at in range(12)), *(silent(f"fig-{at}") for at in range(12))]), "12 WAITING, 12 NOT CHECKED"),
            (viewed([asks(), session("plum")], failed=True), "1 WAITING, SESSIONS NOT CHECKED"),
            (viewed([asks(), asks("lime", pid=12)], elsewhere=(12,)), "2 WAITING"),
            (own, "2 WAITING"),
            (own_unread, "1 WAITING, 1 NOT CHECKED"),
        )
        for (view, whole), (columns, rows), as_board in product(cases, EVERY, (False, True)):
            with self.subTest(whole=whole, size=(columns, rows), board=as_board), mock.patch.object(letters, "draw", wraps=letters.draw) as drawn:
                text = shown(view, columns, rows, as_board)
                large = {call.args[3] for call in drawn.call_args_list}
                self.assertLessEqual({one for one in large if "WAITING" in one or "ASKS" in one}, {whole, view_named(view)})
                if columns == 170 and "SESSIONS" not in whole:
                    self.assertTrue(large, text)

    def test_a_session_whose_answer_was_not_read_is_named_at_each_size(self):
        fig = rests("fig", text="")
        cases = (viewed([session("plum"), fig]), viewed([asks(), fig]), viewed([session("plum"), fig, asks("lime", pid=12)], elsewhere=(12,)))
        for view, (columns, rows), as_board in product(cases, EVERY[1:], (False, True)):
            with self.subTest(size=(columns, rows), board=as_board):
                self.assertRegex(shown(view, columns, rows, as_board), r"(?i)not read")
        there = shown(cases[2], 170, 48, True)
        self.assertRegex(there, r"(?s)lime waits there\. The last lines say how to open it\. Answer not read:.*\bfig\.")

    def test_a_helper_in_the_list_whose_answer_was_not_read_is_not_checked(self):
        helper = rests("lime", tool="codex", kind=Kind.STARTED, text="")
        self.check(viewed([session("plum"), helper]), NOTHING)
        view = with_helpers([session("plum"), helper])
        self.check(view, "1 not checked")
        self.assertRegex(shown(view, 80, 24, False), r"lime\b.*○ not read")
        self.assertIn("Answer not read: lime.", shown(view, 170, 48, True))
        self.check(with_helpers([session("plum"), replace(helper, text="The trees stand.")]), NOTHING)

    def test_the_first_row_gives_no_total_and_marks_a_count_that_has_no_room(self):
        calm = [session("plum"), session("pear"), rests(), rests("kiwi"), silent("lime")]
        first = view_first(viewed([asks(), *calm]), 80, 24)
        self.assertRegex(first, r"━ 1 waiting, 1 not checked ━+ ● 2 work   ○ 2 idle   · 1 no signal   \d\d:\d\d ━")
        self.assertRegex(view_first(viewed([asks(), silent("fig"), silent("lime"), session("plum")]), 80, 24), r"━ 1 waiting, 2 not checked ━+ ● 1 work   · 2 no signal   \d\d:\d\d ━")
        long = [asked("orchard-planner"), asked("apple-press"), asks(), session("plum"), rests()]
        self.assertRegex(view_first(viewed(long), 80, 24), r"━ Orchestrator asks you ━+ \? 2 orchard-planner and 1 more may ask   …   \d\d:\d\d ━")
        many = [*(asked(name) for name in ("fig", "lime", "pear", "kiwi")), asks(), session("plum"), rests(), silent("nut")]
        self.assertRegex(view_first(viewed(many), 80, 24), r"━ 1 waiting, 1 not checked ━+ \? sessions 2, 3, 4, 5 may ask   …   \d\d:\d\d ━")
        for page in ("details", "changes"):
            view = viewed(calm)
            setattr(view, page, True)
            with self.subTest(page=page):
                self.assertNotIn("5 sessions", view_first(view, 80, 24))
                self.assertRegex(view_first(view, 80, 24), r"1 not checked(?:: lime)?   ● 2 work   ○ 2 idle   · 1 no signal   ")

    def test_a_count_that_has_no_room_leaves_a_mark(self):
        view = viewed([session("plum"), session("pear"), rests(), rests("kiwi"), silent("lime")])
        for columns in range(50, 80):
            with self.subTest(columns=columns):
                first = view_first(view, columns, 20 if columns < 72 else 17)
                self.assertIn("1 not checked", first)
                self.assertTrue("1 no signal" in first or "…" in first, first)
                self.assertEqual(columns >= 60, bool(re.search(r" \d\d:\d\d", first)))

    def test_a_silent_gate_leaves_each_session_without_a_known_wait_unchecked(self):
        view = viewed([asks(), session("plum"), rests()])
        view.unheard = True
        self.check(view, "1 waiting, 2 not checked")

    def test_a_failed_read_does_not_know_the_number(self):
        self.check(viewed([session("plum"), rests()], failed=True), "sessions not checked")
        self.check(viewed([], failed=True), "sessions not checked", ((80, 24),))

    def test_a_wait_outside_the_list_is_said(self):
        self.check(viewed([session("plum"), asks("lime", pid=12)], elsewhere=(12,)), "1 waiting in another STEER-IT")

    def test_a_question_of_steer_it_itself_is_a_wait(self):
        view = viewed([session("plum")])
        view.asks = OWN_QUESTION
        self.check(view, "STEER-IT asks")

    def test_without_a_session_nothing_is_claimed(self):
        for columns, rows in EVERY:
            self.assertNotIn(NOTHING, shown(viewed([]), columns, rows, False))

    def test_the_number_and_the_verb_never_give_way(self):
        long = [asks(LONG), session("plum")]
        for columns, rows in EVERY:
            with self.subTest(size=(columns, rows)):
                self.assertRegex(view_first(viewed(long), columns, rows), r"the-\S*…\S* asks you|orchard asks you")
                self.assertIn("1 waiting, 2 not checked", view_first(viewed([asks(LONG), silent("plum"), silent("fig")]), columns, rows))
                self.assertIn("12 waiting", view_first(viewed([asks(f"{LONG}-{at}") for at in range(12)]), columns, rows))


class Signs(unittest.TestCase):
    def test_the_words_of_the_tab_line_keep_the_verb_in_a_short_room(self):
        view = viewed([asks(LONG)])
        said = signs.words(view, 24)
        self.assertTrue(said.endswith(" asks you"))
        self.assertLessEqual(len(said), 24)

    def test_a_session_without_a_name_is_named_by_its_number(self):
        view = viewed([asks("")])
        self.assertEqual(signs.words(view), f"session {view.rows[0].number} asks you")


if __name__ == "__main__":
    unittest.main()
