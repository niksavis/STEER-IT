import io
import itertools
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from unittest import mock

from steer_it import cockpit, facts, guess, herdr, needs, person_box, question, scene, settled, signs, transcript
from steer_it.cockpit import Line, View
from steer_it.live import Feed
from steer_it.session import Group, Session, SourceError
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

    def test_an_open_task_hides_only_the_question_that_it_asks_itself(self):
        for case, tasks, words in (
            ("no task", [], "may ask"),
            ("a task about something else", [("Which lane do we take?", None)], "may ask"),
            ("the same words", [("Shall I publish it now or later?", None), ("The page is ready. Shall I publish it?", None)], "idle"),
            ("other signs and capitals", [("the page is ready - SHALL I publish it", None)], "idle"),
            ("closed after the question", [(REAL, NOW + 60)], "idle"),
            ("closed before the question", [(REAL, NOW - 9000)], "may ask"),
        ):
            with self.subTest(case=case):
                one = replace(claude_said(REAL, level_two=True), question_at=NOW - 120)
                view = seen(View(), [one], {guess.HAS_TASK: bool(tasks), guess.TASKS: tasks})
                self.assertEqual((words_of(view), signs.words(view)), ([words], signs.NOTHING))
                found = guess.whole(view.rows[0].session, view.rows[0].told)
                self.assertEqual(found.question if found else "", REAL if words == "may ask" else "")

    def test_an_answer_without_a_question_in_the_part_that_is_read_is_no_guess(self):
        for case, one in (("no question", rests()), ("only the last line is read", claude_said(ABOVE_A_LIST))):
            with self.subTest(case=case):
                self.assertEqual(words_of(seen(View(), [one])), ["idle"])


class Saved(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}))
        self.view = View()

    def asks(self, text: str = REAL, group: Group = Group.IDLE, at: float = NOW - 120, name: str = "fig", **more: object) -> Session:
        answer = transcript.asked_in(text)
        return replace(claude_said(text), name=name, id=f"{name}-1", group=group, answer=answer, question=answer.line if group is not Group.WAITING else "", question_at=at, question_read=True, **more)

    def word(self, one: Session, told: dict | None = None) -> str:
        seen(self.view, [one, rests("plum")], told)
        return next(cockpit.state_of(row)[1] for row in self.view.rows if row.session.name == one.name)

    def row(self) -> cockpit.Row:
        return next(row for row in self.view.rows if row.session.name == "fig")

    def presses(self, later: float = 5.0) -> str:
        self.view.taken_at -= later
        return self.view.not_a_question(self.row())


class Stands(Saved):
    def test_a_working_session_shows_its_question_and_says_that_it_works(self):
        self.assertEqual(self.word(self.asks(group=Group.WORKING)), "may ask")
        text = "\n".join(line.text for line in scene.draw(self.view, [], NOW, 120, 40, [Line("")], Feed(NOW)).lines)
        self.assertIn("Shall I publish it?", text)
        self.assertIn("works on", text)
        self.assertEqual((signs.words(self.view), self.row().waits), (signs.NOTHING, False))

    def test_an_open_task_and_a_small_window_leave_the_question_on_the_front_page(self):
        for told, columns, rows in itertools.product(({guess.HAS_TASK: True}, ASKED | {guess.HAS_TASK: True}), (120, 180), (40, 50)):
            with self.subTest(told=told, columns=columns, rows=rows):
                seen(self.view, [replace(self.asks(), text="All tests pass.")], told)
                self.assertIn("Shall I publish it?", "\n".join(line.text for line in scene.draw(self.view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines))
        for group in (Group.IDLE, Group.WORKING):
            seen(self.view, [replace(self.asks(group=group), text="All tests pass.")])
            page = scene.draw(self.view, [], NOW, 90, 24, [Line("")], Feed(NOW)).lines
            self.assertIn("Shall I publish it?", "\n".join(line.text for line in page), group)

    def test_a_row_that_nobody_selected_shows_its_question_with_each_number(self):
        several = "I need two answers:\n\n1. Shall the gate stay?\n2. Is Monday right?"
        for group, board, (columns, rows) in itertools.product((Group.IDLE, Group.WORKING), (False, True), ((100, 30), (120, 40), (150, 45), (188, 57), (240, 60))):
            self.view.board = board
            seen(self.view, [replace(rests(name), group=Group.WORKING) for name in ("plum", "pear")] + [self.asks(several, group=group), self.asks(name="kiwi")])
            self.view.choose(next(row.number for row in self.view.rows if row.session.name == "plum"))
            page = " ".join(" ".join(line.text for line in scene.draw(self.view, [], NOW, columns, rows, [Line("")], Feed(NOW)).lines).split())
            with self.subTest(group=group, board=board, columns=columns, rows=rows):
                self.assertRegex(page, r"1\. Shall the")
                self.assertIn("Shall I publish", page)

    def test_a_question_in_the_text_stands_beside_a_permission_prompt(self):
        self.assertEqual(self.word(replace(self.asks(group=Group.WAITING), text="permission prompt")), "asks you")
        self.assertEqual(cockpit.in_chat(self.row()), REAL)
        text = "\n".join(line.text for line in scene.draw(self.view, [], NOW, 120, 40, [Line("")], Feed(NOW)).lines)
        self.assertIn("permission prompt", text)
        self.assertIn("Shall I publish it?", text)

    def test_a_stopped_or_a_broken_session_asks_nothing(self):
        for one in (self.asks(group=Group.STOPPED), self.asks(fault="the login ended")):
            seen(self.view, [one])
            self.assertNotIn("may ask", words_of(self.view))


class TheTexts(Saved):
    def task(self, text: str) -> person_box.Task:
        box = person_box.key("claude", "fig-1")
        person_box.make(box)
        return person_box.add(box, person_box.Task(person_box.DECIDE, text, why="It waits.", options=("yes", "no")))

    def test_the_texts_of_the_tasks_are_read_in_each_state_of_a_task(self):
        self.assertEqual(question.texts_by(), {})
        task = self.task(REAL)
        self.assertEqual(question.texts_by(), {"fig-1": [(REAL, None)]})
        with mock.patch.object(person_box, "every", return_value=[replace(task, answered=True)]):
            self.assertEqual(question.texts_by(), {"fig-1": [(REAL, None)]})
        for at, known in (("2027-01-01T10:00:00+00:00", True), ("no time", False), ("", False)):
            with self.subTest(at=at), mock.patch.object(person_box, "every", return_value=[replace(task, closed=(("how", "withdrawn"), ("at", at)))]):
                self.assertEqual([until is not None for _, until in question.texts_by().get("fig-1", [])], [True] if known else [])
        with mock.patch.object(person_box, "every", return_value=[replace(task, closed=(("how", "withdrawn"),))]):
            self.assertEqual(question.texts_by(), {})


class NotAQuestion(Saved):
    def test_the_key_takes_the_question_away_for_every_reader_and_a_second_press_brings_it_back(self):
        self.assertEqual(self.word(self.asks()), "may ask")
        self.assertIn("taken away", self.presses())
        self.assertEqual(self.word(self.asks()), "idle")
        settled.KEPT = settled._Kept()
        other = View()
        seen(other, [self.asks()])
        self.assertEqual(words_of(other), ["idle"])
        self.assertIn("is back", self.presses())
        self.assertEqual(self.word(self.asks()), "may ask")

    def test_a_held_key_takes_away_one_question_only(self):
        self.word(self.asks())
        self.assertIn("taken away", self.presses())
        self.word(self.asks())
        self.assertEqual([self.presses(0), self.presses(0.5), self.presses(0.5)], [""] * 3)
        self.assertEqual(self.word(self.asks()), "idle")

    def test_the_same_words_asked_again_and_another_session_stand(self):
        self.word(self.asks())
        self.presses()
        self.assertEqual(self.word(self.asks(at=NOW - 60)), "may ask")
        self.assertEqual(self.word(self.asks(name="lime")), "may ask")

    def test_it_says_so_when_nothing_was_asked_and_when_nothing_could_be_saved(self):
        self.word(rests("fig"))
        self.assertIn("no question stands", self.presses())
        self.word(self.asks())
        with mock.patch.object(settled, "_write", side_effect=OSError):
            self.assertIn("could not save", self.presses())
        self.assertEqual(self.word(self.asks()), "may ask")

    def test_the_file_holds_no_words_and_no_name(self):
        self.word(self.asks())
        self.presses()
        saved = (settled.state_folder() / settled.FILE).read_text()
        self.assertEqual([word for word in ("publish", "fig", "ready") if word in saved], [])

    def test_a_damaged_file_hides_no_question(self):
        self.word(self.asks())
        self.presses()
        for text in ("{", "[]", "[" * 100_000, '{"format": 9}', '{"format": 1, "marks": [], "until": {}}'):
            (settled.state_folder() / settled.FILE).write_text(text)
            self.assertEqual(self.word(self.asks()), "may ask")

    def test_the_session_withdraws_the_questions_of_its_text_and_later_ones_stand(self):
        now = time.time()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "fig-1"}):
            self.assertIn("withdrawn", question._withdraw_chat())
        self.assertEqual(self.word(self.asks(at=now - 60)), "idle")
        self.assertEqual(self.word(self.asks(at=now + 60)), "may ask")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": ""}), self.assertRaises(SourceError):
            question._withdraw_chat()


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
            self.assertRegex(self.listed(claude_said(JOKE)), r"MAY ASK[^\n]*\n[^\n]*fig")
        person_box.close(person_box.every()[0], "not_needed", note="The lane is known")
        self.assertEqual(question.with_a_task(), frozenset())
        self.assertRegex(self.listed(claude_said(JOKE)), r"(?s)^No session is known[^\n]*\n\nMAY ASK[^\n]*\n[^\n]*fig")

    def test_steer_needs_names_each_question_of_a_session_that_works(self):
        answer = transcript.asked_in("Two things:\n\n1. Which bed is first?\n2. May I sell the rake?")
        works = replace(claude_said(REAL), group=Group.WORKING, answer=answer, question=answer.line, question_at=NOW - 120, question_read=True)
        text = self.listed(works)
        for words in ("works on, asked: 1. Which bed is first?", "2. May I sell the rake?"):
            self.assertIn(words, text)
        [row] = json.loads(self.listed(works, as_json=True))["sessions"]
        self.assertEqual((row["asks"], row["waits"], row["may_ask"]), ("may ask", False, ["1. Which bed is first?", "2. May I sell the rake?"]))

    def test_a_conversation_without_a_task_is_not_in_the_list_of_those_with_an_open_one(self):
        self.assertEqual((question.with_a_task(), person_box.every()), (frozenset(), []))


class StartText(unittest.TestCase):
    def test_the_start_text_says_once_that_a_question_goes_through_steer_ask(self):
        self.assertIn("steer ask --question", facts.TO_THE_PERSON)
        self.assertEqual(facts.before("water the trees", []).count(facts.TO_THE_PERSON), 1)


if __name__ == "__main__":
    unittest.main()
