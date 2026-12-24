import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import claude, cockpit, codex, consent, copilot, held, privacy, scene, spotlight, verifier
from steer_it.cockpit import Line, View
from steer_it.lanes import Lanes
from steer_it.live import Feed
from steer_it.session import Group, Kind, Session
from steer_it.stage import Stage
from tests.test_head import picture, words_in

NOW = 1_800_000_000.0
SIZES = ((160, 48), (120, 40), (80, 24))
PLANTED = "The trees are planted."
NORTH = "Shall I go north?"
KNOWN, UNKNOWN = "nobody needs you", "nobody is known to need you"
PAGE = "answer on http://localhost:8799/"
CALL = {"id": "gate-3", "session": "id-run", "tool": "Bash", "command": "make the-bill", "asked_at": NOW - 60, "place": "/work/orchard", "answer": PAGE}


def session(name: str, group: Group = Group.WORKING, **changes: object) -> Session:
    return replace(Session(group, "claude", name, "orchard", "", NOW - 600, id=f"id-{name}", kind=Kind.WINDOW), **changes)


def copilot_said(*events: tuple[str, dict]) -> Session:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "events.jsonl"
        path.write_text("".join(json.dumps({"type": kind, "timestamp": "2026-12-22T12:00:00Z", "data": data}) + "\n" for kind, data in events))
        group, text, since, fault, settled = copilot._state(path)
    return session("fig", group, tool="copilot", text=text, since=since, fault=fault, settled=settled)


def copilot_answered(*answers: str) -> list[tuple[str, dict]]:
    return [("user.message", {"content": "Plant."}), ("assistant.turn_start", {}), *(("assistant.message", {"content": answer}) for answer in answers), ("assistant.turn_end", {})]


def codex_said(answer: str | None) -> Session:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rollout.jsonl"
        path.write_text(json.dumps({"type": "event_msg", "timestamp": "2026-12-22T12:00:00Z", "payload": {"type": "task_complete", "last_agent_message": answer}}) + "\n")
        group, text, since, active, settled = codex._state(path)
    return session("fig", group, tool="codex", text=text, since=since, active=active, settled=settled)


def claude_said(answer: str, **more: object) -> Session:
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder}):
        place = Path(folder) / "projects" / "orchard"
        place.mkdir(parents=True)
        (place / "fig-1.jsonl").write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}, **more}) + "\n")
        with mock.patch.object(consent, "read_sessions", return_value=True), mock.patch.object(consent, "read_answers", return_value=False):
            found = claude._session({"pid": 11, "sessionId": "fig-1", "name": "fig", "cwd": "/work/orchard", "status": "idle", "kind": "interactive"}, {}, set())
    assert found is not None
    return found


def rests(name: str = "fig", **changes: object) -> Session:
    return session(name, Group.IDLE, **{"text": PLANTED, "settled": True, **changes})


def in_tmux(one: Session) -> Session:
    with mock.patch.dict(os.environ, {"TMUX": "plum"}), mock.patch.object(sys.stdout, "isatty", return_value=True, create=True):
        return privacy.hide([one])[0][0]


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
        self.check(viewed([session("plum"), rests(), session("run", kind=Kind.RUN), session("lime", pid=12)], elsewhere=(12,)), KNOWN, calm=True)

    def test_a_silent_session_beside_one_with_a_signal_leaves_the_words(self):
        silent = session("plum", Group.UNKNOWN, tool="codex")
        self.check(viewed([silent, rests()]), KNOWN, calm=True)
        self.check(viewed([silent, session("lime", pid=12)], elsewhere=(12,)), KNOWN, calm=True)
        self.check(viewed([silent, session("run", kind=Kind.RUN)]), KNOWN, calm=True)
        self.check(viewed([session("fig"), replace(silent, pid=12)], elsewhere=(12,)), KNOWN, calm=True)

    def test_an_idle_session_whose_whole_answer_was_read_without_a_question_rests(self):
        for one in (claude_said(PLANTED), codex_said(PLANTED), copilot_said(*copilot_answered(PLANTED))):
            with self.subTest(tool=one.tool):
                self.assertEqual((one.group, one.text), (Group.IDLE, PLANTED))
                self.check(viewed([one]), KNOWN, calm=True)

    def test_an_idle_session_without_an_answer_is_not_known(self):
        for one in (claude_said(""), codex_said(None), codex_said(""), copilot_said(), session("fig", Group.IDLE)):
            with self.subTest(tool=one.tool):
                self.assertEqual((one.group, one.text), (Group.IDLE, ""))
                self.check(viewed([session("plum"), one]), UNKNOWN)
        self.check(viewed([session("plum"), session("lime", Group.IDLE, pid=12)], elsewhere=(12,)), UNKNOWN)
        self.check(viewed([session("plum"), session("run", Group.IDLE, kind=Kind.RUN)]), UNKNOWN)

    def test_a_question_anywhere_in_the_last_answer_is_not_known(self):
        for answer in (f"{NORTH}\n\nI would go north.", f"{NORTH} Tell me.", f"{NORTH}\n| north | south |", f"{NORTH}\N{ZERO WIDTH SPACE}", "North？ Tell me."):
            for one in (claude_said(answer), codex_said(answer), copilot_said(*copilot_answered(answer)), copilot_said(*copilot_answered(PLANTED, answer))):
                with self.subTest(tool=one.tool, answer=answer):
                    view = viewed([session("plum"), one])
                    self.assertNotEqual(view.calm(), cockpit.NOBODY)
                    self.assertNotIn(KNOWN, shown(view, 160, 48, False).lower())
        self.check(viewed([session("plum"), codex_said(f"{NORTH}\n\nI would go north.")]), UNKNOWN)

    def test_an_answer_of_which_no_line_is_shown_is_not_known(self):
        one = codex_said("| north | south |")
        self.assertEqual((one.group, one.text), (Group.IDLE, ""))
        self.check(viewed([session("plum"), one]), UNKNOWN)

    def test_a_held_call_of_a_session_without_a_signal_ends_the_words(self):
        calls = {"id-lime": [{**CALL, "session": "id-lime"}]}
        for group in (Group.UNKNOWN, Group.WORKING):
            sessions = [session("plum"), session("lime", group, tool="codex")]
            self.check(viewed(sessions, calls), "make the-bill")
            with mock.patch.object(held, "joined", lambda listed, _: listed):
                self.assertEqual(viewed(sessions, calls).calm(), UNKNOWN)

    def test_an_answer_that_is_an_error_is_not_known(self):
        self.check(viewed([session("plum"), claude_said("API Error: 500 the server had an error", isApiErrorMessage=True)]), UNKNOWN)

    def test_an_idle_session_whose_text_this_terminal_hides_is_not_known(self):
        for one in (codex_said(PLANTED), codex_said(NORTH), codex_said(f"{NORTH}\N{ZERO WIDTH SPACE}"), copilot_said(*copilot_answered(PLANTED))):
            hidden = in_tmux(one)
            with self.subTest(tool=one.tool, text=one.text):
                self.assertEqual((hidden.text, hidden.id, hidden.settled), ("", "", False))
                self.check(viewed([session("plum"), hidden]), UNKNOWN)
        self.check(viewed([session("plum"), in_tmux(session("fig", Group.UNKNOWN, tool="codex"))]), KNOWN, calm=True)

    def test_an_idle_helper_that_the_list_leaves_out_needs_the_same_proof(self):
        helper = rests(tool="codex", kind=Kind.STARTED)
        self.check(viewed([session("plum"), helper]), KNOWN, calm=True)
        for one in (replace(helper, settled=False), in_tmux(helper)):
            view = viewed([session("plum"), one])
            self.assertEqual(len(view.hidden), 1)
            self.check(view, UNKNOWN)

    def test_a_helper_run_with_an_open_question_is_not_known(self):
        self.check(viewed([session("plum"), session("run", kind=Kind.RUN, question=NORTH, question_read=True)]), UNKNOWN)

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

    def test_without_a_session_here_a_silent_one_beyond_is_not_known(self):
        self.check(viewed([session("lime", Group.UNKNOWN, tool="codex", pid=12)], elsewhere=(12,)), "obody is known to need you")
        self.check(viewed([session("run", Group.UNKNOWN, tool="codex", kind=Kind.RUN)]), "obody is known to need you")

    def test_an_error_of_copilot_after_its_question_is_not_known(self):
        said = copilot_answered("Shall I go north or south?")
        self.check(viewed([session("plum"), copilot_said(*said)]), "asked you")
        stopped = copilot_said(*said, ("session.error", {"errorType": "query", "message": "The connection ended."}))
        self.check(viewed([session("plum"), stopped]), "nobody is known to need you")
        self.check(viewed([session("plum"), in_tmux(stopped)]), "nobody is known to need you")
        self.check(viewed([session("plum"), replace(stopped, pid=12)], elsewhere=(12,)), "nobody is known to need you")
        changed = copilot_said(*said, ("session.error", {"errorType": "query", "message": "The connection ended."}), ("session.model_change", {"newModel": "plum-1"}))
        self.assertEqual((changed.group, changed.text, changed.fault), (Group.IDLE, "", ""))
        self.check(viewed([session("plum"), changed]), UNKNOWN)
        self.check(viewed([session("plum"), in_tmux(changed)]), UNKNOWN)

    def test_a_gate_that_gives_no_answer_is_not_known(self):
        view = viewed([session("plum")])
        view.unheard = True
        self.check(view, "nobody is known to need you")

    def test_a_question_of_steer_it_itself_ends_the_calm(self):
        view = viewed([session("plum")])
        view.asks = "May STEER-IT read the sessions?"
        self.assertEqual(view.calm(), "")

    def test_a_helper_run_that_waits_without_a_call_counts_and_an_ended_one_does_not(self):
        self.check(viewed([session("plum"), session("run", Group.WAITING, kind=Kind.RUN)]), "1 helper run waits for you")
        with mock.patch.object(held, "joined", lambda sessions, calls: sessions):
            ended = viewed([session("plum"), session("run", Group.STOPPED, kind=Kind.RUN)], {"id-run": [CALL]})
        self.check(ended, "nobody needs you", calm=True)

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

    def test_a_gap_counts_from_two_minutes_and_a_silent_tool_is_no_gap(self):
        self.assertIsNone(self.began((0, Group.WORKING), (120, Group.WAITING)))
        self.assertEqual(self.began((0, Group.WORKING), (119, Group.WAITING)), 119)
        silent = [(after, Group.UNKNOWN) for after in range(2, 200, 4)]
        self.assertEqual(self.began((0, Group.WORKING), *silent, (200, Group.WAITING)), 200)

    def test_a_wait_that_the_cockpit_saw_begin_keeps_its_time(self):
        self.assertEqual(self.began((0, Group.WORKING), (2, Group.WAITING), (4, Group.WAITING)), 2)
        self.assertEqual(self.began((0, Group.WORKING), (2, Group.WAITING), (62, Group.WAITING)), 2)
        self.assertEqual(self.began((0, Group.WORKING), (300, Group.WORKING), (302, Group.WAITING)), 302)


if __name__ == "__main__":
    unittest.main()
