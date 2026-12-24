import unittest
from itertools import product
from unittest import mock

from steer_it import cockpit, letters, signs
from steer_it.cockpit import View
from steer_it.session import Group, Session
from tests.test_calm import rests, session, shown, view_first, viewed

SIZES = ((170, 48), (80, 24))
EVERY = ((60, 20), (72, 18), (80, 24), (120, 40), (150, 46), (170, 48))
NOTHING = "NOTHING WAITING"
LONG = "the-session-that-plants-each-tree-of-the-large-orchard"


def asks(name: str = "Orchestrator", **changes: object) -> Session:
    return session(name, Group.WAITING, **{"text": "permission prompt", **changes})


def silent(name: str, **changes: object) -> Session:
    return session(name, Group.UNKNOWN, tool="codex", **changes)


def asked(name: str) -> Session:
    return session(name, Group.IDLE, text="Shall I go north?")


class Words(unittest.TestCase):
    def check(self, view: View, words: str, sizes: tuple[tuple[int, int], ...] = SIZES) -> None:
        for (columns, rows), as_board in product(sizes, (False, True)):
            with self.subTest(size=(columns, rows), board=as_board), mock.patch.object(letters, "draw", wraps=letters.draw) as drawn, mock.patch.object(letters, "cut_out", wraps=letters.cut_out) as cut:
                text = shown(view, columns, rows, as_board)
                self.assertIn(words, view_first(view, columns, rows))
                large = {one for call in [*drawn.call_args_list, *cut.call_args_list] for one in call.args if isinstance(one, str)}
                if columns >= 150 and not (as_board and text.count(words) > 1):
                    self.assertTrue(set(words.upper().split()) <= {part for one in large for part in one.split()}, large)
                self.assertEqual(NOTHING in text or NOTHING in large, words == NOTHING, text)
                for old in ("NEEDS YOU", "ASKED YOU"):
                    self.assertNotIn(old, large)
                self.assertNotIn(cockpit.visible("asked you"), text)
                self.assertNotIn("waits not known", text)
                self.assertNotIn("nobody", text.lower())

    def test_nothing_waits(self):
        self.check(viewed([session("plum"), rests()]), NOTHING)

    def test_one_session_asks(self):
        self.check(viewed([asks(), session("plum")]), "Orchestrator asks")
        self.check(viewed([asked("Orchestrator"), session("plum")]), "Orchestrator asks")

    def test_one_session_waits_without_a_question(self):
        self.check(viewed([asks(text=""), session("plum")]), "Orchestrator is waiting")
        self.check(viewed([asks(text="did not start; its tab shows why"), session("plum")]), "Orchestrator is waiting")

    def test_the_way_to_a_session_follows_its_tool_in_one_sentence(self):
        text = shown(viewed([asks(), session("plum"), rests()]), 80, 24, False)
        self.assertIn("claude, runs in another window.", text)
        self.assertNotIn(", It", text)

    def test_several_wait(self):
        self.check(viewed([asks(), asks("plum"), asked("fig"), session("lime")]), "3 waiting")

    def test_some_sessions_were_not_read(self):
        self.check(viewed([silent("plum"), silent("fig"), session("lime"), rests("pear")]), "2 not checked")

    def test_a_known_wait_stands_before_the_sessions_that_were_not_read(self):
        self.check(viewed([asks(), silent("plum"), silent("fig"), session("lime")]), "1 waiting, 2 not checked")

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
        view.asks = "May STEER-IT read the sessions? It reads the last answer.  [y] yes  [n] no"
        self.check(view, "STEER-IT asks")

    def test_without_a_session_nothing_is_claimed(self):
        for columns, rows in EVERY:
            self.assertNotIn(NOTHING, shown(viewed([]), columns, rows, False))

    def test_the_number_and_the_verb_never_give_way(self):
        long = [asks(LONG), session("plum")]
        for columns, rows in EVERY:
            with self.subTest(size=(columns, rows)):
                self.assertRegex(view_first(viewed(long), columns, rows), r"the-\S*…\S* asks|orchard asks")
                self.assertIn("1 waiting, 2 not checked", view_first(viewed([asks(LONG), silent("plum"), silent("fig")]), columns, rows))
                self.assertIn("12 waiting", view_first(viewed([asks(f"{LONG}-{at}") for at in range(12)]), columns, rows))


class Signs(unittest.TestCase):
    def test_the_words_of_the_tab_line_keep_the_verb_in_a_short_room(self):
        view = viewed([asks(LONG)])
        said = signs.words(view, 24)
        self.assertTrue(said.endswith(" asks"))
        self.assertLessEqual(len(said), 24)

    def test_a_session_without_a_name_is_named_by_its_number(self):
        view = viewed([asks("")])
        self.assertEqual(signs.words(view), f"session {view.rows[0].number} asks")


if __name__ == "__main__":
    unittest.main()
