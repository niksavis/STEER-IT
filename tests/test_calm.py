import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import board, claude, cockpit, codex, consent, copilot, frames, held, letters, privacy, scene, spotlight
from steer_it.cockpit import NOT_KNOWN, Line, View
from steer_it.lanes import Lanes
from steer_it.live import Feed
from steer_it.session import Group, Kind, Session
from steer_it.stage import Stage
from tests.test_head import GREENS, head_of, picture, solid

NOW = 1_800_000_000.0
SIZES = ((160, 48), (120, 40), (80, 24))
PLANTED = "The trees are planted."
NORTH = "Shall I go north?"
PAGE = "answer on http://localhost:8799/"
CALL = {"id": "gate-3", "session": "id-run", "tool": "Bash", "command": "make the-bill", "asked_at": NOW - 60, "place": "/work/orchard", "answer": PAGE}


def session(name: str, group: Group = Group.WORKING, **changes: object) -> Session:
    return replace(Session(group, "claude", name, "orchard", "", NOW - 600, id=f"id-{name}", kind=Kind.WINDOW), **changes)


def copilot_said(*events: tuple[str, dict]) -> Session:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "events.jsonl"
        path.write_text("".join(json.dumps({"type": kind, "timestamp": "2026-12-22T12:00:00Z", "data": data}) + "\n" for kind, data in events))
        group, text, since, fault = copilot._state(path)
    return session("fig", group, tool="copilot", text=text, since=since, fault=fault)


def copilot_answered(*answers: str) -> list[tuple[str, dict]]:
    return [("user.message", {"content": "Plant."}), ("assistant.turn_start", {}), *(("assistant.message", {"content": answer}) for answer in answers), ("assistant.turn_end", {})]


def codex_said(answer: str | None) -> Session:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rollout.jsonl"
        path.write_text(json.dumps({"type": "event_msg", "timestamp": "2026-12-22T12:00:00Z", "payload": {"type": "task_complete", "last_agent_message": answer}}) + "\n")
        group, text, since, active = codex._state(path)
    return session("fig", group, tool="codex", text=text, since=since, active=active)


def claude_said(*answers: str) -> Session:
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder}):
        place = Path(folder) / "projects" / "orchard"
        place.mkdir(parents=True)
        (place / "fig-1.jsonl").write_text("".join(json.dumps({"type": "assistant", "message": {"id": "answer-1", "content": [{"type": "text", "text": answer}]}}) + "\n" for answer in answers))
        with mock.patch.object(consent, "read_sessions", return_value=True), mock.patch.object(consent, "read_answers", return_value=False):
            found = claude._session({"pid": 11, "sessionId": "fig-1", "name": "fig", "cwd": "/work/orchard", "status": "idle", "kind": "interactive"}, {}, set())
    assert found is not None
    return found


def rests(name: str = "fig", **changes: object) -> Session:
    return session(name, Group.IDLE, **{"text": PLANTED, **changes})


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
    def check(self, view: View, *says: str, known: bool = True) -> None:
        for (columns, rows), as_board in product(SIZES, (False, True)):
            with self.subTest(size=(columns, rows), board=as_board), mock.patch.object(letters, "draw", wraps=letters.draw) as large:
                text = shown(view, columns, rows, as_board)
                for words in says:
                    self.assertIn(words, text)
                self.assertEqual(NOT_KNOWN in text.lower(), not known, text)
                self.assertNotIn("nobody", text.lower().replace(NOT_KNOWN, ""))
                self.assertEqual([call for call in large.call_args_list if "NOBODY" in call.args], [])

    def quiet(self, view: View, *says: str, known: bool = True) -> None:
        self.check(view, *says, known=known)
        view.board = False
        stage = Stage(view, Feed(NOW), NOW, 160, 48)
        front, panel = picture(stage), frames.Canvas(160, 48)
        board.draw(panel, 46, stage)
        self.assertEqual((front.inks[1, 1][1], panel.inks[1, 0][1]), (spotlight.SOFT, frames.FRAME))
        self.assertFalse(GREENS & set(solid(front, head_of(front))))
        top = {style.removeprefix("1;") for line in panel.styles[1 : board.PANEL + 1] for style in line}
        self.assertFalse(GREENS & top)

    def test_an_idle_list_shows_the_counts_and_no_claim(self):
        self.quiet(viewed([rests("plum"), rests("fig"), rests("lime")]), "3 sessions", "3 idle")
        self.quiet(viewed([session("plum"), rests(), session("run", kind=Kind.RUN), session("lime", pid=12)], elsewhere=(12,)), "2 sessions", "1 work", "1 idle")

    def test_a_question_that_no_reader_finds_shows_the_counts_and_no_claim(self):
        unread = "Shall I delete it\N{ARABIC QUESTION MARK}"
        for case, one in (
            ("mark, claude", claude_said(unread)),
            ("mark, codex", codex_said(unread)),
            ("mark, copilot", copilot_said(*copilot_answered(unread))),
            ("two records, claude", claude_said(NORTH, PLANTED)),
            ("two records, copilot", copilot_said(*copilot_answered(NORTH, PLANTED))),
            ("text after it", codex_said(f"{NORTH}\n\nI would go north.")),
            ("no answer", codex_said(None)),
            ("hidden", in_tmux(codex_said(NORTH))),
        ):
            with self.subTest(case=case):
                self.assertEqual((one.group, cockpit.asked(viewed([one]).rows[0])), (Group.IDLE, ""))
                self.quiet(viewed([one]), "1 session", "1 idle")

    def test_a_silent_session_beside_one_with_a_signal_leaves_the_counts(self):
        silent = session("plum", Group.UNKNOWN, tool="codex")
        self.quiet(viewed([silent, rests()]), "1 idle", "1 no signal")
        self.quiet(viewed([silent, session("lime", pid=12)], elsewhere=(12,)), "1 no signal")
        self.quiet(viewed([silent, session("run", kind=Kind.RUN)]), "1 no signal")
        self.quiet(viewed([session("fig"), replace(silent, pid=12)], elsewhere=(12,)), "1 work")
        with_helper = viewed([silent, rests(tool="codex", kind=Kind.STARTED)])
        self.assertEqual(len(with_helper.hidden), 1)
        self.quiet(with_helper, "1 no signal")

    def test_a_held_call_of_a_session_without_a_signal_is_shown(self):
        for group in (Group.UNKNOWN, Group.WORKING):
            self.check(viewed([session("plum"), session("lime", group, tool="codex")], {"id-lime": [{**CALL, "session": "id-lime"}]}), "make the-bill")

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
            self.quiet(view, known=False)
        view = viewed([session("plum", Group.UNKNOWN, tool="codex")])
        view.rows.append(replace(view.rows[0], number=2, session=session("fig", Group.STOPPED)))
        self.quiet(view, "1 no signal", known=False)

    def test_without_a_session_here_a_silent_one_beyond_is_not_known(self):
        self.check(viewed([session("lime", Group.UNKNOWN, tool="codex", pid=12)], elsewhere=(12,)), known=False)
        self.check(viewed([session("run", Group.UNKNOWN, tool="codex", kind=Kind.RUN)]), known=False)

    def test_a_gate_that_gives_no_answer_is_not_known(self):
        view = viewed([session("plum")])
        view.unheard = True
        self.quiet(view, "1 work", known=False)
        view.unheard = False
        self.quiet(view, "1 work")

    def test_a_failed_read_is_not_known(self):
        self.quiet(viewed([session("plum"), rests()], failed=True), known=False)

    def test_a_question_of_steer_it_itself_takes_the_place_of_the_words(self):
        view = viewed([session("plum")], failed=True)
        self.assertEqual(view.unseen(), NOT_KNOWN)
        view.asks = "May STEER-IT read the sessions?"
        self.assertEqual(view.unseen(), "")

    def test_a_helper_run_that_waits_without_a_call_counts_and_an_ended_one_does_not(self):
        self.check(viewed([session("plum"), session("run", Group.WAITING, kind=Kind.RUN)]), "1 helper run waits for you")
        with mock.patch.object(held, "joined", lambda sessions, calls: sessions):
            ended = viewed([session("plum"), session("run", Group.STOPPED, kind=Kind.RUN)], {"id-run": [CALL]})
        self.quiet(ended, "1 work")

    def test_a_failed_read_with_an_open_question_names_the_question_only(self):
        view = viewed([session("plum"), session("fig", Group.IDLE, text="Shall I go north?")], failed=True)
        self.check(view, "asked you")

    def test_a_failed_read_with_a_wait_in_another_steer_it_names_the_wait_only(self):
        view = viewed([session("plum"), session("lime", Group.WAITING, pid=12)], elsewhere=(12,), failed=True)
        self.check(view, "1 waits in another STEER-IT")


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
