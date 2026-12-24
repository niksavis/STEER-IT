import json
import os
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import board, claude, cockpit, codex, consent, copilot, frames, held, letters, live, lower, privacy, scene, spotlight
from steer_it.cockpit import NOT_KNOWN, Line, Row, View
from steer_it.live import Feed
from steer_it.progress import Progress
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


class Outside(unittest.TestCase):
    TOPS = {
        "at work": [session("plum")],
        "asked": [session("plum"), session("fig", Group.IDLE, text=NORTH)],
        "asked, long names": [session(f"a-long-name-of-a-session-{at}", Group.IDLE, text=NORTH) for at in range(3)],
        "NEEDS YOU": [session("plum"), session("lime", Group.WAITING, text="permission prompt")],
        "both": [session("plum", Group.WAITING, text="permission prompt"), session("lime", Group.WAITING, text="permission prompt"), session("fig", Group.IDLE, text=NORTH)],
        "nothing": [],
    }

    def around(self, top: list[Session], runs: int, beyond: int) -> View:
        away = [session(f"far-{at}", Group.WAITING, text="permission prompt", pid=100 + at) for at in range(beyond)]
        held_by = {f"id-run-{at}": [{**CALL, "id": f"gate-{at}", "session": f"id-run-{at}"}] for at in range(runs)}
        return viewed([*top, *(session(f"run-{at}", kind=Kind.RUN) for at in range(runs)), *away], held_by, tuple(one.pid for one in away))

    def first(self, view: View, columns: int, rows: int, note: str = "") -> str:
        return " ".join(scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW), note).lines[0].text.split())

    def test_a_narrow_first_row_counts_each_wait_outside_the_list(self):
        for top in ("asked", "NEEDS YOU"):
            view = self.around(self.TOPS[top], 1, 1)
            both, short = ("1 helper run waits for you", "1 waits in another STEER-IT"), "+2 wait" if top == "asked" else "2 wait outside this list"
            narrow, wide = self.first(view, 80, 24), self.first(view, 140, 40)
            with self.subTest(top=top):
                self.assertIn(short, narrow)
                self.assertIn("asked you" if top == "asked" else "NEEDS YOU", narrow)
                self.assertNotIn(short, wide)
                for text in both:
                    self.assertNotIn(text, narrow)
                    self.assertIn(text, wide)

    def test_no_window_drops_a_wait_outside_the_list(self):
        for (top, listed), (runs, beyond), asks in product(self.TOPS.items(), ((1, 1), (2, 0), (0, 2), (12, 3)), ("", "Show what each agent is doing? It reads files.  [a] yes  [n] no", "May STEER-IT read the sessions that run in each of the projects of this machine?")):
            view, count = self.around(listed, runs, beyond), runs + beyond
            view.asks = "" if any(row.waits for row in view.rows) else asks
            texts = [text for text in (f"{runs} helper runs wait for you".replace("1 helper runs wait", "1 helper run waits") if runs else "", f"{beyond} wait{'s' if beyond == 1 else ''} in another STEER-IT" if beyond else "") if text]
            for (columns, rows), as_board in product(((30, 12), (40, 12), (50, 15), (60, 20), (72, 18), (80, 24), (90, 30), (120, 40), (150, 46), (160, 48)), (False, True)):
                view.board = as_board
                row = self.first(view, columns, rows)
                with self.subTest(top=top, runs=runs, beyond=beyond, asks=bool(asks), size=(columns, rows), board=as_board):
                    self.assertTrue(all(text in row for text in texts) or f"{count} wait outside this list" in row or f"+{count}" in row.split(), row)
                    if columns >= 72 and not view.asks and any(cockpit.asked(one) for one in view.rows):
                        self.assertIn("asked you", row)

    def test_each_kind_of_wait_leaves_the_usage_the_next_tasks_and_the_question_count(self):
        meters = [("claude", name, live.Meter(used, False, NOW + 900, NOW, "")) for name, used in (("5h", 30), ("week", 97), ("month", 11))]
        for (runs, beyond), asks, listed, following, (columns, rows) in product(((0, 0), (1, 0), (0, 1), (1, 1)), (False, True), (1, 3, 6), (0, 2, 6), ((150, 46), (200, 70))):
            asking = [session("fig", Group.IDLE, text=NORTH)] if asks else []
            view = self.around([*asking, *(session(f"plum-{at}") for at in range(listed - asks))], runs, beyond)
            view.unheard = not runs + beyond
            view.progress = Progress(following={f"grove-{at}": "Print the label" for at in range(following)})
            with self.subTest(runs=runs, beyond=beyond, asks=asks, listed=listed, following=following, size=(columns, rows)), mock.patch.object(lower, "limits", return_value=meters):
                text = shown(view, columns, rows, False)
                self.assertIn(" 30%" if asks else " 97%", text)
                self.assertEqual("? 1 session asked you" in self.first(view, columns, rows), asks)
                more = re.search(r"COMES NEXT \+(\d+) more", text)
                self.assertEqual(text.count("Print the label") + int(more[1] if more else 0), following)

    def test_a_message_leaves_the_count_of_the_waits_outside_the_list(self):
        view = self.around(self.TOPS["NEEDS YOU"], 1, 1)
        for columns, rows in ((60, 12), (70, 12), (80, 12), (100, 12)):
            message = ("the page is open now " * 20)[: scene.note_room(view, columns, rows) - 1] + "."
            row = self.first(view, columns, rows, message)
            with self.subTest(columns=columns):
                self.assertIn(message, row)
                self.assertIn("+2", row)


class OnlyEnded(unittest.TestCase):
    def ended(self, **state: bool) -> View:
        view = viewed([])
        view.rows = [Row(("plum", 1), 1, session("plum", Group.STOPPED), "orchard", {}, [])]
        for name, value in state.items():
            setattr(view, name, value)
        return view

    def test_a_list_of_ended_sessions_that_nobody_could_read_is_not_known(self):
        for state, (columns, rows), as_board in product(({"failed": True}, {"unheard": True}), ((60, 20), (72, 18), (80, 24), (120, 40), (160, 40), (160, 48)), (False, True)):
            with self.subTest(state=state, size=(columns, rows), board=as_board):
                view = self.ended(**state)
                view.board = as_board
                self.assertIn(NOT_KNOWN, scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines[0].text.lower())
        self.assertNotIn(NOT_KNOWN, shown(self.ended(), 120, 40, False).lower())

    def test_an_empty_list_that_nobody_could_read_is_not_known_and_the_first_row_cuts_no_word(self):
        for elsewhere, (columns, rows) in product((False, True), ((60, 20), (72, 18), (80, 24), (90, 30), (120, 40))):
            view = viewed([session("lime", pid=12)] if elsewhere else [], elsewhere=(12,))
            view.unheard = True
            row = scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines[0].text
            with self.subTest(elsewhere=elsewhere, size=(columns, rows)):
                self.assertIn(NOT_KNOWN, row.lower())
                self.assertNotIn("…", row)

    def test_a_wait_outside_an_unread_list_leaves_the_failure_in_the_first_row(self):
        for columns, rows in ((60, 20), (72, 18), (80, 24), (100, 30), (120, 40), (160, 48)):
            view = viewed([session("lime", Group.WAITING, text="permission prompt", pid=12)], elsewhere=(12,), failed=True)
            row = scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines[0].text
            with self.subTest(size=(columns, rows)):
                self.assertIn("1 waits in another STEER-IT", row)
                self.assertRegex(row, "sessions not read|sessions could not be read")

    def test_the_two_sentences_have_a_space_between_them(self):
        self.assertIn("Nobody is known to need you. No other session runs.", shown(self.ended(unheard=True), 120, 40, False))


if __name__ == "__main__":
    unittest.main()
