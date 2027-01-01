import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import board, claude, cockpit, codex, consent, copilot, frames, held, letters, privacy, scene, spotlight, team
from steer_it.cockpit import Line, Row, View
from steer_it.live import Feed
from steer_it.session import Group, Kind, Session
from steer_it.signs import NOTHING
from steer_it.stage import Stage
from tests.test_head import GREENS, head_of, picture, solid

NOW = 1_800_000_000.0
SIZES = ((160, 48), (120, 40), (80, 24))
PLANTED = "The trees are planted."
NORTH = "Shall I go north?"
UNREAD = "sessions not checked"
CALL = {"id": "gate-3", "session": "id-run", "tool": "Bash", "command": "make the-bill", "asked_at": NOW - 60, "place": "/work/orchard", "answer": "answer on http://localhost:8799/"}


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


def claude_said(*answers: str, level_two: bool = False) -> Session:
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder}):
        place = Path(folder) / "projects" / "orchard"
        place.mkdir(parents=True)
        (place / "fig-1.jsonl").write_text("".join(json.dumps({"type": "assistant", "message": {"id": "answer-1", "content": [{"type": "text", "text": answer}]}}) + "\n" for answer in answers))
        with mock.patch.object(consent, "read_sessions", return_value=True), mock.patch.object(consent, "read_answers", return_value=level_two):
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


def view_first(view: View, columns: int, rows: int) -> str:
    return scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines[0].text


class Calm(unittest.TestCase):
    def check(self, view: View, *says: str, words: str = NOTHING) -> None:
        for (columns, rows), as_board in product(SIZES, (False, True)):
            with self.subTest(size=(columns, rows), board=as_board), mock.patch.object(letters, "draw", wraps=letters.draw) as drawn, mock.patch.object(letters, "cut_out", wraps=letters.cut_out) as cut:
                text = shown(view, columns, rows, as_board)
                for said in says:
                    self.assertIn(said, text)
                self.assertIn(words, view_first(view, columns, rows))
                large = {one for call in [*drawn.call_args_list, *cut.call_args_list] for one in call.args if isinstance(one, str)}
                self.assertEqual({NOTHING in text, NOTHING in large} == {False}, words != NOTHING, text)
                self.assertNotIn("nobody", text.lower())

    def quiet(self, view: View, *says: str, words: str = NOTHING) -> None:
        self.check(view, *says, words=words)
        view.board = False
        stage = Stage(view, Feed(NOW), NOW, 160, 48)
        front, panel = picture(stage), frames.Canvas(160, 48)
        board.draw(panel, 46, stage)
        for canvas in (front, panel):
            at = "".join(glyph or " " for glyph in canvas.glyphs[0]).index(words)
            self.assertEqual({style.removeprefix("1;") for style in canvas.styles[0][at : at + len(words)]}, {spotlight.SOFT if words == NOTHING else frames.WHITE.removeprefix("1;")})
        self.assertFalse(GREENS & set(solid(front, head_of(front))))
        top = {style.removeprefix("1;") for line in panel.styles[1 : board.PANEL + 1] for style in line}
        self.assertFalse(GREENS & top)

    def test_an_idle_list_shows_the_counts_and_that_nothing_waits(self):
        self.quiet(viewed([rests("plum"), rests("fig"), rests("lime")]), "3 idle")
        self.quiet(viewed([session("plum"), rests(), session("run", kind=Kind.RUN), session("lime", pid=12)], elsewhere=(12,)), "1 in another STEER-IT", "1 work", "1 idle")

    def test_an_idle_session_whose_last_answer_is_not_read_or_not_classed_is_not_checked(self):
        unclear = "Shall I delete it\N{ARABIC QUESTION MARK}"
        for case, one in (
            ("mark, claude", claude_said(unclear)),
            ("mark, codex", codex_said(unclear)),
            ("mark, copilot", copilot_said(*copilot_answered(unclear))),
            ("mark in the middle", codex_said("Shall I delete it? The bin still holds it.")),
            ("no answer", codex_said(None)),
            ("no answer, claude", claude_said()),
            ("hidden", in_tmux(codex_said(NORTH))),
            ("hidden, no question", in_tmux(codex_said(PLANTED))),
        ):
            for others in ([], [session("plum"), rests("lime")]):
                with self.subTest(case=case, others=len(others)):
                    view = viewed([one, *others])
                    row = next(row for row in view.rows if row.session.id == one.id)
                    self.assertEqual((one.group, cockpit.asked(row)), (Group.IDLE, ""))
                    self.quiet(view, words="1 not checked")
                    for as_board in (False, True):
                        self.assertIn(f"Answer not read: {team.called(row)}.", shown(view, 160, 48, as_board))

    def test_an_answer_that_was_read_and_does_not_ask_at_its_end_is_checked(self):
        for case, one in (
            ("two records, claude", claude_said(NORTH, PLANTED)),
            ("two records, copilot", copilot_said(*copilot_answered(NORTH, PLANTED))),
            ("text after it", codex_said(f"{NORTH}\n\nI would go north.")),
        ):
            with self.subTest(case=case):
                self.assertEqual((one.group, cockpit.asked(viewed([one]).rows[0])), (Group.IDLE, ""))
                self.quiet(viewed([one]), "1 idle")

    def test_an_idle_helper_without_an_answer_is_not_counted(self):
        view = viewed([session("plum"), rests(tool="codex", kind=Kind.STARTED, text="")])
        self.assertEqual(len(view.hidden), 1)
        self.quiet(view, "1 work")

    def test_a_silent_session_and_an_answer_not_read_are_named_apart(self):
        view = viewed([session("plum", Group.UNKNOWN, tool="codex"), rests(text="")])
        self.quiet(view, words="2 not checked")
        for as_board in (False, True):
            text = shown(view, 160, 48, as_board)
            self.assertIn("No signal: plum. Answer not read: fig.", text)

    def test_a_silent_session_beside_one_with_a_signal_is_not_checked(self):
        silent = session("plum", Group.UNKNOWN, tool="codex")
        self.quiet(viewed([silent, rests()]), "1 idle", "1 no signal", words="1 not checked")
        self.quiet(viewed([silent, session("lime", pid=12)], elsewhere=(12,)), "1 no signal", words="1 not checked")
        self.quiet(viewed([session("fig"), replace(silent, pid=12)], elsewhere=(12,)), "1 work", words="1 not checked")
        with_helper = viewed([silent, rests(tool="codex", kind=Kind.STARTED)])
        self.assertEqual(len(with_helper.hidden), 1)
        self.quiet(with_helper, "1 no signal", words="1 not checked")

    def test_a_held_call_of_a_session_without_a_signal_is_shown(self):
        for group in (Group.UNKNOWN, Group.WORKING):
            self.check(viewed([session("plum"), session("lime", group, tool="codex")], {"id-lime": [{**CALL, "session": "id-lime"}]}), "make the-bill", words="lime asks you")

    def test_a_wait_in_another_steer_it_is_said_by_each_sign(self):
        for group, text, words in ((Group.WAITING, "permission prompt", "1 waiting in another STEER-IT"), (Group.IDLE, NORTH, NOTHING)):
            view = viewed([session("plum"), session("lime", group, text=text, pid=12)], elsewhere=(12,))
            self.check(view, words=words)

    def test_without_any_signal_it_is_not_known_whether_somebody_waits(self):
        for count in (1, 2):
            view = viewed([session(f"plum{place}", Group.UNKNOWN, tool="codex") for place in range(count)])
            self.quiet(view, words=f"{count} not checked")
        view = viewed([session("plum", Group.UNKNOWN, tool="codex")])
        view.rows.append(replace(view.rows[0], number=2, session=session("fig", Group.STOPPED)))
        self.quiet(view, "1 no signal", words="1 not checked")

    def test_without_a_session_here_a_silent_one_beyond_is_not_known(self):
        view = viewed([session("lime", Group.UNKNOWN, tool="codex", pid=12)], elsewhere=(12,))
        for (columns, rows), as_board in product(SIZES, (False, True)):
            view.board = as_board
            with self.subTest(size=(columns, rows), board=as_board):
                self.assertIn("1 not checked", view_first(view, columns, rows))
                self.assertIn("1 in another STEER-IT", view_first(view, columns, rows))

    def test_a_gate_that_gives_no_answer_is_not_known(self):
        view = viewed([session("plum")])
        view.unheard = True
        self.quiet(view, "1 work", words="1 not checked")
        view.unheard = False
        self.quiet(view, "1 work")

    def test_a_failed_read_is_not_known(self):
        self.quiet(viewed([session("plum"), rests()], failed=True), words=UNREAD)

    def test_a_question_of_steer_it_itself_stands_before_a_failed_read(self):
        view = viewed([session("plum")], failed=True)
        view.asks = "May STEER-IT read the sessions?"
        self.check(view, words=f"1 waiting, {UNREAD}")

    def test_a_failed_read_with_a_guess_names_both_and_counts_nothing_as_waiting(self):
        view = viewed([session("plum"), session("fig", Group.IDLE, text="Shall I go north?")], failed=True)
        self.check(view, "may ask", words=UNREAD)

    def test_a_failed_read_with_a_wait_in_another_steer_it_names_both(self):
        view = viewed([session("plum"), session("lime", Group.WAITING, pid=12)], elsewhere=(12,), failed=True)
        self.check(view, words=f"1 waiting in another STEER-IT, {UNREAD}")


class OnlyEnded(unittest.TestCase):
    def ended(self, **state: bool) -> View:
        view = viewed([])
        view.rows = [Row(("plum", 1), 1, session("plum", Group.STOPPED), "orchard", {}, [])]
        for name, value in state.items():
            setattr(view, name, value)
        return view

    def test_a_list_of_ended_sessions_claims_nothing_when_it_cannot_be_read(self):
        for state, (columns, rows), as_board in product(({"failed": True}, {"unheard": True}, {}), ((60, 20), (72, 18), *SIZES), (False, True)):
            with self.subTest(state=state, size=(columns, rows), board=as_board):
                view = self.ended(**state)
                view.board = as_board
                lines = [line.text for line in scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines]
                self.assertEqual(UNREAD in lines[0], "failed" in state, lines[0])
                self.assertNotIn("nobody", " ".join(lines).lower())
                self.assertNotIn(NOTHING, " ".join(lines))

    def test_a_session_of_another_steer_it_alone_is_not_known_while_the_gate_gives_no_answer(self):
        for columns, rows in ((60, 20), (72, 18), (90, 30), *SIZES):
            view = viewed([session("lime", pid=12)], elsewhere=(12,))
            view.unheard = True
            with self.subTest(size=(columns, rows)):
                self.assertIn("1 not checked", scene.draw(view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines[0].text)


class Counts(unittest.TestCase):
    GROUPS = {"work": Group.WORKING, "idle": Group.IDLE, "silent": Group.UNKNOWN, "ended": Group.STOPPED}

    def of(self, names: tuple[str, ...], state: str) -> View:
        asks = [session("lime", Group.IDLE, text=NORTH)] if state == "asked" else []
        away = [session("far", Group.WAITING, text="permission prompt", pid=12)] if state == "asked" else []
        view = viewed([*(session(f"{name}-{at}", self.GROUPS[name], text=PLANTED) for at, name in enumerate(names) if name != "ended"), *asks, *away], elsewhere=(12,), failed=state == "failed")
        view.rows += [Row((name, at), 50 + at, session(f"{name}-{at}", Group.STOPPED), "orchard", {}, []) for at, name in enumerate(names) if name == "ended"]
        view.unheard = state == "unheard"
        return view

    def test_the_words_push_no_count_out_of_the_first_row(self):
        mixes = {
            ("work",): ("1 work",),
            ("work", "idle"): ("1 work", "1 idle"),
            ("silent", "silent"): ("2 no signal",),
            ("work", "silent"): ("1 work", "1 no signal"),
        }
        for (names, wanted), state, (columns, rows) in product(mixes.items(), ("unheard", "failed"), SIZES):
            said = UNREAD if state == "failed" else f"{len(names)} not checked"
            first = view_first(self.of(names, state), columns, rows)
            with self.subTest(names=names, state=state, size=(columns, rows)):
                self.assertIn(said, first)
                for count in wanted:
                    self.assertIn(count, first)

    def test_a_large_window_counts_the_ended_sessions_beside_the_words(self):
        for state, (columns, rows) in product(("unheard", "failed"), ((150, 46), (160, 48))):
            first = view_first(self.of(("work", "idle", "silent", "ended", "ended"), state), columns, rows)
            with self.subTest(state=state, size=(columns, rows)):
                for count in ("3 not checked" if state == "unheard" else UNREAD, "1 work", "1 idle", "1 no signal", "2 ended"):
                    self.assertIn(count, first)

    def test_a_session_of_another_steer_it_is_counted_beside_ended_ones(self):
        for state, (columns, rows) in product(("unheard", "failed"), ((72, 18), (120, 40), (80, 24), (160, 48))):
            view = viewed([session("lime", pid=12)], elsewhere=(12,), failed=state == "failed")
            view.rows = self.of(("ended",), "calm").rows
            view.unheard = state == "unheard"
            with self.subTest(state=state, size=(columns, rows)):
                self.assertIn("1 not checked" if state == "unheard" else UNREAD, view_first(view, columns, rows))
                self.assertIn("1 in another STEER-IT", view_first(view, columns, rows))

    def test_a_small_window_keeps_the_folded_ended_ones_beside_one_of_another_steer_it(self):
        view = viewed([session("lime", pid=12)], elsewhere=(12,))
        view.stopped = {("plum", 1), ("fig", 2), ("pear", 3)}
        view.unheard = True
        first = view_first(view, 66, 20)
        for words in ("1 in another STEER-IT", "1 not checked", "3 ended"):
            with self.subTest(words=words):
                self.assertIn(words, first)

    def test_the_first_row_denies_no_idle_helper_beside_the_words(self):
        view = viewed([])
        view.hidden = [Row(("helper", 9), 9, session("helper", Group.IDLE), "orchard", {}, [])]
        view.unheard = True
        for columns, rows in ((72, 18), (80, 24), (120, 40)):
            first = view_first(view, columns, rows)
            with self.subTest(size=(columns, rows)):
                self.assertIn("1 not checked", first)
                self.assertNotIn("No other session runs", first)

    def test_a_failed_read_with_no_session_says_only_that_in_the_first_row(self):
        for columns, rows in ((150, 46), (160, 48), (66, 20)):
            first = view_first(viewed([], failed=True), columns, rows)
            with self.subTest(size=(columns, rows)):
                self.assertEqual(first.count(UNREAD), 1)

    def test_a_wait_beside_an_asked_session_and_ended_ones_shows_each_count(self):
        for columns, rows in ((120, 40), (150, 46), (160, 48)):
            first = view_first(self.of(("work", "ended"), "asked"), columns, rows)
            with self.subTest(size=(columns, rows)):
                for count in ("1 waiting in another STEER-IT", "1 work", *(["? 1 may ask", "1 ended"] if columns >= 150 else [])):
                    self.assertIn(count, first)


if __name__ == "__main__":
    unittest.main()
