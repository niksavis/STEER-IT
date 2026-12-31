import itertools
import os
import time
import unittest
from dataclasses import replace

from steer_it import above, cockpit, engine, guess, guess_page, person_answer, person_box, transcript
from steer_it.guess_page import Guess
from steer_it.session import Group, Session
from tests import test_team
from tests.test_above import Tabs
from tests.test_engine import wait_until

BEFORE = "I compared two ways to keep the drafts. One file for each session survives a crash, but old files stay behind. One shared file stays small, but two windows can overwrite each other."
ASKS = "Do you want one file for each session, or the shared one?"
WHOLE = f"I read the notes first.\n\n{BEFORE}\n\n{ASKS}"
NOW = 1_000_000.0
FAKE = "ghp_" + "a1B2" * 9
EDGE = "│"


def found(message: str) -> Guess:
    answer = transcript.asked_in(message)
    assert answer is not None
    return Guess("fig", "atlas", "claude", answer, NOW - 120)


def drawn(message: str, columns: int = 80, room: int = 12, back: int = 0) -> list[str]:
    return [line.text.rstrip() for line in guess_page.above(found(message), NOW, columns, room, back)[0]]


class TheText(unittest.TestCase):
    def test_the_sentences_before_the_question_and_the_choices_below_it_are_kept_in_their_order(self):
        said = transcript.asked_in(f"{BEFORE}\n\n**{ASKS}**\n\n1. One file\n2. The shared one")
        self.assertEqual((said.line, said.before, said.question, said.after), (ASKS, (BEFORE, ""), ASKS, ("1. One file", "2. The shared one")))

    def test_a_long_question_is_whole(self):
        long = "Shall I " + "water the hedge and " * 30 + "rest?"
        said = transcript.asked_in(f"{BEFORE}\n\n{long}")
        self.assertEqual(said.question, long)

    def test_a_question_over_more_than_one_line_is_whole(self):
        wide = "Shall I keep one file for each session, as we do it for the notes of"
        for message, question in (
            ("I am done.\nShall I also water\nthe ferns?", "Shall I also water the ferns?"),
            (f"{BEFORE}\n\n**{wide}\nPlum and Fig?**", f"{wide} Plum and Fig?"),
            ("Next step\nShall I rest?", "Shall I rest?"),
            ("The rows:\n| a | b |\nis that right?", "is that right?"),
            ("- water the ferns\n- shall I?", "- shall I?"),
        ):
            with self.subTest(message=message):
                self.assertEqual(transcript.asked_in(message).question, question)

    def test_an_answer_without_a_question_at_its_end_has_no_text(self):
        for message in ("", "It is done.", f"{ASKS}\n\nI did not start the engine yet.", None, 7):
            with self.subTest(message=message):
                self.assertIsNone(transcript.asked_in(message))

    def test_a_token_across_the_place_of_the_cut_shows_no_part_of_itself(self):
        for shift in range(0, len(FAKE) + 40, 3):
            behind = "x " * ((transcript.MOST_SHOWN - len(ASKS)) // 2 - shift)
            with self.subTest(shift=shift):
                said = transcript.asked_in(f"The key is {FAKE} {behind}\n\n{ASKS}")
                kept = " ".join((*said.before, said.question, *said.after))
                self.assertFalse([FAKE[at : at + 6] for at in range(len(FAKE) - 5) if FAKE[at : at + 6] in kept])
                self.assertLessEqual(len(kept), transcript.MOST_SHOWN + 10)

    def test_a_password_on_the_line_below_its_name_is_masked_in_every_part(self):
        for message in (f"I set the password:\nhunter2secret\n\n{ASKS}", "I set the password:\nhunter2secret, shall I use it?", f"{ASKS}\n\npassword=hunter2secret"):
            with self.subTest(message=message):
                said = transcript.asked_in(message)
                self.assertNotIn("hunter2secret", "".join((*said.before, said.question, *said.after)) if said else "")

    def test_no_text_of_the_answer_stands_in_the_printed_form_of_a_value(self):
        self.assertNotIn("drafts", repr(found(WHOLE)))
        self.assertNotIn("drafts", repr(Session(Group.IDLE, "claude", "fig", "/orchard", "", None, answer=transcript.asked_in(WHOLE))))


class TheBlock(unittest.TestCase):
    def test_the_picture_of_the_accepted_design(self):
        lines = drawn(f"{BEFORE}\n\n{ASKS}")
        self.assertRegex(lines[0], r"^ atlas may ask you +Claude Code, 2m ago$")
        self.assertEqual(lines[1:4], [
            " │  I compared two ways to keep the drafts. One file for each session",
            " │  survives a crash, but old files stay behind. One shared file stays small,",
            " │  but two windows can overwrite each other.",
        ])
        self.assertEqual((lines[4].strip(), lines[5]), (EDGE, f" ┃  {ASKS}"))
        self.assertEqual(lines[6], " Type your answer below   [Alt+0] hide it")

    def test_only_paragraphs_that_fit_whole_stand_before_the_question_and_the_wheel_shows_the_rest(self):
        lines = drawn(WHOLE, room=8)
        self.assertIn("I compared two ways", lines[1])
        self.assertIn("[wheel] what it said before", lines[-1])
        self.assertNotIn("I read the notes first.", "\n".join(lines))
        self.assertIn("I read the notes first.", "\n".join(drawn(WHOLE, room=8, back=-50)))
        self.assertIn(ASKS, "\n".join(drawn(WHOLE, room=8, back=50)))

    def test_the_question_is_whole_in_every_small_window(self):
        for columns, room in itertools.product((56, 80, 160), range(5, 14)):
            with self.subTest(columns=columns, room=room):
                lines = drawn(f"{WHOLE}\n\nYes or no.", columns, room)
                self.assertLessEqual(len(lines), room)
                self.assertIn(ASKS, " ".join(line.strip(" ┃│") for line in lines if "┃" in line))
                self.assertIn("[Alt+0] hide it", lines[-1])
                self.assertFalse([line for line in lines if len(line) > columns])

    def test_the_block_is_as_small_as_its_text(self):
        for message, most in ((ASKS, 12), (f"{BEFORE}\n\n{ASKS}", 12), (WHOLE, 8)):
            with self.subTest(message=message):
                rows = guess_page.wants(found(message), 80, most)
                self.assertEqual(rows, len(drawn(message, room=rows)))
                self.assertIn(ASKS, "\n".join(drawn(message, room=rows)))
        self.assertEqual(guess_page.wants(found(ASKS), 80, 12), 3)

    def test_choices_in_the_text_are_text_and_no_line_looks_like_a_button(self):
        message = f"{BEFORE}\n\n{ASKS}\n\n1. One file\n2. The shared one"
        lines = guess_page.above(found(message), NOW, 80, 14)[0]
        for text in ("1. One file", "2. The shared one"):
            line = next(line for line in lines if text in line.text)
            self.assertEqual({style for _, _, style in line.marks if style}, {guess_page.GREY})


class OnThePage(unittest.TestCase):
    def view(self, count: int, message: str = WHOLE, details: bool = True, **told: object) -> cockpit.View:
        made, answer = test_team.crowd(count), transcript.asked_in(message)
        one, about = made[1]
        made[1] = (replace(one, name="atlas", group=Group.IDLE, answer=answer, question=answer.line, question_at=test_team.NOW - 120, question_read=True), about | told)
        view = test_team.view_of(made)
        test_team.all_read(view)
        view.details, view.chosen = details, next(row.key for row in view.rows if row.session.answer)
        return view

    def page(self, view: cockpit.View, columns: int = 80, rows: int = 22) -> list[str]:
        return test_team.texts(test_team.drawn(view, columns, rows))

    def test_the_page_of_the_selected_session_shows_the_text_and_tab_is_named_answer(self):
        for (columns, rows), count, looked in itertools.product(((80, 22), (160, 43)), (2, 6, 12), (False, True)):
            with self.subTest(columns=columns, count=count, looked=looked):
                text = "\n".join(self.page(self.view(count, **{guess.LOOKED: looked}), columns, rows))
                self.assertIn(f"┃  {ASKS}", text)
                self.assertRegex(text, "│  I compared two ways to keep the drafts")
                self.assertIn("two windows can overwrite each other.", text)
                self.assertIn("[Tab] answer here", text)

    def test_the_question_is_whole_without_the_details_and_the_key_d_is_named_where_it_fits(self):
        short = "Shall I publish it?"
        for message, asks, named in ((WHOLE, ASKS, False), (f"{BEFORE}\n\n{short}", short, True), (short, short, False)):
            with self.subTest(message=message):
                line = next(line for line in self.page(self.view(6, message, details=False)) if "Asked" in line)
                self.assertEqual((asks in line, "[d] read it all" in line), (True, named))

    def test_an_open_task_of_the_session_takes_the_text_off_the_page(self):
        text = "\n".join(self.page(self.view(6, **{guess.HAS_TASK: True})))
        self.assertNotIn("I compared two ways", text)
        self.assertNotIn("┃  Do you want", text)


class AboveASession(Tabs):
    def setUp(self):
        super().setUp()
        self.says("atlas", WHOLE)

    def says(self, name: str, message: str | None, at: float = NOW, group: Group = Group.IDLE) -> None:
        answer = transcript.asked_in(message)
        self.sessions = [replace(one, group=group, answer=answer, question=answer.line if answer else "", question_at=at, question_read=True) if one.name == name else one for one in self.sessions]
        self.view.update(self.sessions, cockpit.identities(self.sessions), lambda _: "orchard", lambda one: {guess.HAS_TASK: self.has_task(one)}, lambda _: [])

    def has_task(self, one: Session) -> bool:
        return any(task.key == person_box.key("claude", one.id) and not task.closed for task in person_box.every())

    def seen_by_the_person(self) -> str:
        return self._outer("capture-pane", "-p", "-t", "outer").stdout

    def low(self, name: str) -> int:
        return int(self._engine("display-message", "-p", "-t", self.tabs[name], "#{pane_height}"))

    def test_the_question_stands_above_its_session_and_the_keyboard_in_the_session(self):
        self.goes("atlas")
        self.assertTrue(self.above.on)
        for words in (ASKS, "I compared two ways", "atlas may ask you", "Type your answer below"):
            self.assertIn(words, self.drawn())
        self.assertTrue(self.hosting.place().typing)
        self._released()
        self.assertGreaterEqual(self.low("atlas"), max(above.LEAST_SESSION, self.hosting.height() // 2 - 1))
        self._press("a", "Escape", "Enter")
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "a^[\n")

    def test_the_question_of_another_tab_moves_nobody(self):
        self.goes("birch")
        self.assertFalse(self.above.on)
        self.assertEqual((self.hosting.shown(), self.hosting.docked()), (self.tabs["birch"], None))

    def test_alt_and_a_number_reach_the_tool_and_only_alt_0_reaches_the_cockpit(self):
        keys = self.root / "keys"
        self._engine("respawn-pane", "-k", "-t", f"{self.cockpit}.0", "--", "sh", "-c", 'stty raw -echo; cat -v > "$0"', str(keys))
        self.goes("atlas")
        self._released()
        self._press("M-1", "M-2", "M-3", "M-4", "M-0", "Enter")
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "^[1^[2^[3^[4\n")
        wait_until(lambda: keys.exists() and keys.read_text(), "the key in the cockpit")
        self.assertEqual(keys.read_text(), "^[[48;3u")

    def test_alt_0_hides_it_at_once_until_the_next_answer_and_keeps_the_tab_in_front(self):
        self.goes("atlas")
        self.above.press(engine.alt(0), self.view)
        self.assertEqual((self.above.on, self.hosting.shown(), self.hosting.docked()), (False, self.tabs["atlas"], None))
        self.goes("birch", "atlas")
        self.assertFalse(self.above.on)
        self.says("atlas", WHOLE, NOW + 60)
        self.look()
        self.assertTrue(self.above.on)

    def test_it_goes_when_the_session_works_and_no_key_after_it_is_lost(self):
        self.goes("atlas")
        self._released()
        self._press("o")
        self.says("atlas", None, group=Group.WORKING)
        self.look()
        self._press("k", "M-1", "Enter")
        self.assertEqual((self.above.on, self.hosting.shown()), (False, self.tabs["atlas"]))
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "ok^[1\n")

    def test_a_permission_prompt_takes_the_block_away(self):
        self.goes("atlas")
        self.says("atlas", None, group=Group.WAITING)
        self.look()
        self.assertFalse(self.above.on)
        self.assertEqual(self.low("atlas"), self.hosting.height())

    def test_a_task_of_steer_ask_stands_in_place_of_the_guess_and_its_keys_are_held_first(self):
        self.goes("atlas")
        self.asks()
        self.says("atlas", WHOLE)
        self.look()
        self.assertIsNone(self.above.guess)
        self.assertIn("Which names do we use?", self.drawn())
        self.assertNotIn("I compared two ways", self.drawn())
        self.above.press(engine.alt(1), self.view)
        self.assertIsNone(person_answer.of(person_box.every()[0]))

    def test_an_answer_that_the_session_did_not_read_yet_stops_the_guess(self):
        task = self.asks()
        self.goes("atlas")
        self._released()
        self.drawn()
        time.sleep(above.LET_GO_FOR)
        self.above.press(engine.alt(1), self.view)
        self.assertIsNotNone(person_answer.of(task))
        self.look()
        self.assertFalse(self.above.on)

    def test_the_wheel_shows_the_rest_and_a_new_question_starts_at_its_own_place(self):
        self.says("atlas", "\n\n".join([f"Part {number}. {BEFORE}" for number in range(6)] + [ASKS]))
        self.goes("atlas")
        self.assertNotIn("Part 0.", self.drawn())
        for _ in range(40):
            self.above.wheel(-1)
        self.assertIn("Part 0.", self.drawn())
        self.above.wheel(1)
        self.drawn()
        self.assertGreater(self.above.back_by, -40)
        self.says("atlas", f"{BEFORE}\n\nShall I go on?", NOW + 60)
        self.look()
        self.assertIn("Shall I go on?", self.drawn())
        self.assertEqual(self.above.back_by, 0)

    def test_a_docked_session_shows_it_while_the_person_types_there(self):
        self.hosting.dock(self.tabs["atlas"])
        self.look()
        self.assertTrue(self.above.on)
        self.above.press(engine.alt(0), self.view)
        self.assertEqual((self.above.on, self.hosting.docked()), (False, self.tabs["atlas"]))

    def test_no_file_holds_the_text(self):
        self.goes("atlas")
        self.drawn()
        self.above.press(engine.alt(0), self.view)
        holding = []
        for folder, _, names in os.walk(self.root):
            for name in names:
                place = os.path.join(folder, name)
                if os.path.isfile(place):
                    with open(place, "rb") as file:
                        holding += [place] if b"compared two ways" in file.read() else []
        self.assertEqual(holding, [])


if __name__ == "__main__":
    unittest.main()
