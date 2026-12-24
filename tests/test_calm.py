import unittest
from dataclasses import replace
from itertools import product
from unittest import mock

from steer_it import cockpit, held, scene, spotlight
from steer_it.cockpit import Line, View
from steer_it.lanes import Lanes
from steer_it.live import Feed
from steer_it.session import Group, Kind, Session
from steer_it.stage import Stage
from tests.test_head import picture, words_in

NOW = 1_800_000_000.0
SIZES = ((160, 48), (120, 40), (80, 24))
PAGE = "answer on http://localhost:8799/"
CALL = {"id": "gate-3", "session": "id-run", "tool": "Bash", "command": "make the-bill", "asked_at": NOW - 60, "place": "/work/orchard", "answer": PAGE}


def session(name: str, group: Group = Group.WORKING, **changes: object) -> Session:
    return replace(Session(group, "claude", name, "orchard", "", NOW - 600, id=f"id-{name}", kind=Kind.WINDOW), **changes)


def viewed(sessions: list[Session], calls: dict | None = None, elsewhere: tuple[int, ...] = (), failed: bool = False) -> View:
    view, listed = View(), held.joined(sessions, calls or {})
    view.failed = failed
    with mock.patch.object(cockpit, "lives_elsewhere", lambda pid: pid in elsewhere):
        view.update(listed, cockpit.identities(listed), lambda one: "orchard", lambda one: {}, lambda one: (calls or {}).get(one.id, []))
    return view


def shown(view: View, columns: int, rows: int, as_board: bool) -> str:
    view.board = as_board
    return " ".join("\n".join(line.text for line in scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines).split())


class Calm(unittest.TestCase):
    def check(self, view: View, says: str, calm: bool = False) -> None:
        for (columns, rows), as_board in product(SIZES, (False, True)):
            with self.subTest(size=(columns, rows), board=as_board):
                text = shown(view, columns, rows, as_board)
                self.assertIn(says, text)
                self.assertEqual("nobody needs you" in text.lower(), calm, text)
        view.board = False
        self.assertEqual(words_in(picture(Stage(view, Feed(NOW), NOW, 160, 48)), "NOBODY NEEDS YOU", spotlight.CALM), calm)

    def test_nobody_needs_you_when_each_session_works_or_rests(self):
        self.check(viewed([session("plum"), session("fig", Group.IDLE), session("run", kind=Kind.RUN), session("lime", pid=12)], elsewhere=(12,)), "nobody needs you", calm=True)

    def test_a_silent_session_beside_one_with_a_signal_leaves_the_words(self):
        self.check(viewed([session("plum", Group.UNKNOWN), session("fig", Group.IDLE)]), "nobody needs you", calm=True)

    def test_a_wait_in_another_steer_it_is_said_by_each_sign(self):
        for group, text, says in ((Group.WAITING, "permission prompt", "1 waits in another STEER-IT"), (Group.IDLE, "Shall I go north?", "1 asked you in another STEER-IT")):
            view = viewed([session("plum"), session("lime", group, text=text, pid=12)], elsewhere=(12,))
            self.check(view, says)
            for as_board in (False, True):
                self.assertGreaterEqual(shown(view, 160, 48, as_board).count(says), 2, as_board)

    def test_a_helper_run_that_holds_a_call_is_said_by_each_sign(self):
        view = viewed([session("plum"), session("run", kind=Kind.RUN)], {"id-run": [CALL]})
        self.check(view, "1 helper run waits for you")
        for as_board in (False, True):
            text = shown(view, 160, 48, as_board)
            self.assertGreaterEqual(text.count("helper run waits for you"), 2, as_board)
            self.assertIn(f"A{PAGE[1:]} ", text)

    def test_a_helper_run_that_holds_a_call_is_said_when_no_session_runs_here(self):
        self.check(viewed([session("run", kind=Kind.RUN)], {"id-run": [CALL]}), "1 helper run waits for you")

    def test_two_helper_runs_that_hold_calls_are_counted(self):
        runs = [session(name, kind=Kind.RUN) for name in ("run", "run2")]
        self.check(viewed([session("plum"), *runs], {"id-run": [CALL], "id-run2": [{**CALL, "id": "gate-4", "session": "id-run2"}]}), "2 helper runs wait for you")

    def test_without_any_signal_it_is_not_known_whether_somebody_waits(self):
        for count in (1, 2):
            view = viewed([session(f"plum{place}", Group.UNKNOWN, tool="codex") for place in range(count)])
            self.check(view, "nobody is known to need you")

    def test_an_error_hides_no_open_question(self):
        self.check(viewed([session("plum"), session("fig", Group.IDLE, question="north or south?", fault="the connection ended")]), "nobody is known to need you")

    def test_a_failed_read_with_an_open_question_names_the_question_only(self):
        view = viewed([session("plum"), session("fig", Group.IDLE, text="Shall I go north?")], failed=True)
        self.check(view, "asked you")
        for (columns, rows), as_board in product(SIZES, (False, True)):
            self.assertNotIn("nobody is known", shown(view, columns, rows, as_board).lower())

    def test_a_failed_read_with_a_wait_in_another_steer_it_names_the_wait_only(self):
        view = viewed([session("plum"), session("lime", Group.WAITING, pid=12)], elsewhere=(12,), failed=True)
        self.check(view, "1 waits in another STEER-IT")
        for (columns, rows), as_board in product(SIZES, (False, True)):
            self.assertNotIn("nobody is known", shown(view, columns, rows, as_board).lower())


class SeenWait(unittest.TestCase):
    def began(self, *looks: tuple[float, Group]) -> float | None:
        lanes = Lanes(NOW)
        for after, group in looks:
            view = viewed([session("plum", group, tool="codex", since=None if group is Group.WAITING else NOW, wait_began_unseen=group is Group.WAITING)])
            lanes.update(view.rows, NOW + after)
        found = lanes.began(view.rows[0])
        return None if found is None else found - NOW

    def test_a_wait_that_began_in_a_long_gap_shows_no_time(self):
        self.assertIsNone(self.began((0, Group.WORKING), (300, Group.WAITING), (302, Group.WAITING)))
        self.assertIsNone(self.began((0, Group.WAITING), (300, Group.WAITING), (302, Group.WAITING)))
        self.assertIsNone(self.began((0, Group.WORKING), (300, Group.UNKNOWN), (302, Group.WAITING)))

    def test_a_wait_that_the_cockpit_saw_begin_keeps_its_time(self):
        self.assertEqual(self.began((0, Group.WORKING), (2, Group.WAITING), (4, Group.WAITING)), 2)
        self.assertEqual(self.began((0, Group.WORKING), (2, Group.WAITING), (62, Group.WAITING)), 2)
        self.assertEqual(self.began((0, Group.WORKING), (300, Group.WORKING), (302, Group.WAITING)), 302)


if __name__ == "__main__":
    unittest.main()
