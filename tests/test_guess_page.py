import itertools
import os
import re
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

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
FERNS, EVENING = "Shall I water the ferns this evening or tomorrow?", "I recommend this evening."
END = "Shall I keep one file for each bed?"
REASONS = " ".join(f"Reason {number} is that the file of bed {number} changes on its own day." for number in range(1, 40))
LONG = f"I read the notes first.\n\n{REASONS} {END}"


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
            ("Shall I keep the seeds (all of them, from May to June)\nor delete them now, which one do you want?", "Shall I keep the seeds (all of them, from May to June) or delete them now, which one do you want?"),
            ("Is it the list of \"plum\";\nor the one of fig?", "Is it the list of \"plum\"; or the one of fig?"),
        ):
            with self.subTest(message=message):
                self.assertEqual(transcript.asked_in(message).question, question)

    def test_a_request_with_text_behind_it_on_the_last_line_is_the_question_and_the_text_stands_below_it(self):
        said = transcript.asked_in(f"{BEFORE}\n\n**{FERNS}** {EVENING}")
        self.assertEqual((said.line, said.before, said.question, said.after, said.each), (FERNS, (BEFORE, ""), FERNS, (EVENING,), ()))
        lines = [line.strip() for line in drawn(f"{BEFORE}\n\n{FERNS} {EVENING}")]
        self.assertLess(lines.index(f"┃  {FERNS}"), next(at for at, line in enumerate(lines) if EVENING in line))

    def test_a_joke_or_a_quoted_question_with_text_behind_it_is_no_question(self):
        for message in (
            "Why did the fern cross the bed? It was feeling green.",
            "Is it dry? The soil says yes.",
            f"{FERNS} The soil was dry.",
            "Who would water a stone? Nobody in this garden.",
            "The sign says \"Shall I water the ferns?\" and it hangs low.",
            f"{FERNS} {EVENING}\n\nI did not start yet.",
            f"```\n{FERNS} {EVENING}\n```",
        ):
            with self.subTest(message=message):
                self.assertIsNone(transcript.asked_in(message))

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
        self.assertEqual(lines[6], " Type your answer below   [Alt+5] not a question  [Alt+0] hide it")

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
                self.assertIn("[Alt+0] hide", lines[-1])
                self.assertFalse([line for line in lines if len(line) > columns])

    def test_a_question_longer_than_its_place_shows_its_end_and_the_wheel_shows_all_of_it(self):
        for columns, room in itertools.product((56, 80, 160), range(4, 14)):
            with self.subTest(columns=columns, room=room):
                lines = drawn(f"{LONG}\n\n1. Yes\n2. No", columns, room)
                self.assertIn(END, " ".join(line.strip(" ┃│…") for line in lines[:-1]))
                whole = " ".join(line.strip(" ┃│") for line in lines[:-1])
                self.assertTrue("Reason 1 " in whole or [line for line in lines[1:-1] if line.startswith(" …")])
                self.assertRegex(lines[-1], r"\[wheel\] (read it all|what it said before|more)")
                seen = "\n".join(line for back in range(-80, 10) for line in drawn(f"{LONG}\n\n1. Yes\n2. No", columns, room, back))
                self.assertEqual([part for part in ("I read the notes first.", "Reason 1 ", "Reason 39", "2. No") if part not in seen], [])

    def test_the_keys_are_named_in_a_narrow_window_too(self):
        for columns in range(34, 56):
            with self.subTest(columns=columns):
                last = drawn(WHOLE, columns, 8)[-1]
                self.assertRegex(last, r"\[Alt\+0\] hide")
                self.assertRegex(last, r"\[Alt\+5\] (no question|not a question|wrong)")
                self.assertTrue("[wheel] " in last or columns < 52, last)
                self.assertLessEqual(len(last), columns)

    def test_each_hidden_line_is_named_whether_it_stands_before_or_after_the_question(self):
        many = "\n".join(f"{number}. Bed {number}" for number in range(1, 6))
        for message, room, words, marked in (
            (f"{ASKS}\n\n{many}", 5, "[wheel] read it all", True),
            (f"{WHOLE}\n\n{many}", 7, "[wheel] read it all", False),
            (WHOLE, 8, "[wheel] what it said before", False),
            (ASKS, 6, None, False),
        ):
            with self.subTest(message=message):
                last = drawn(message, room=room)[-1]
                self.assertEqual(any(line.startswith(" …") for line in drawn(message, room=room)), marked)
                self.assertIn(words, last) if words else self.assertNotIn("[wheel]", last)

    def test_a_long_question_takes_more_than_half_of_the_window_when_it_is_whole_then(self):
        lines = len(guess_page.text(found(f"{REASONS[:400]} {END}").answer, 78).lines)
        self.assertEqual(guess_page.wants(found(f"{REASONS[:400]} {END}"), 80, 5, 13), lines + 2)
        self.assertEqual(guess_page.wants(found(LONG), 80, 10, 13), 13)
        self.assertEqual(guess_page.wants(found(WHOLE), 80, 6, 13), 3)

    def test_the_block_is_as_small_as_its_text(self):
        for message, most in ((ASKS, 12), (f"{BEFORE}\n\n{ASKS}", 12), (WHOLE, 8)):
            with self.subTest(message=message):
                rows = guess_page.wants(found(message), 80, most, 13)
                self.assertEqual(rows, len(drawn(message, room=rows)))
                self.assertIn(ASKS, "\n".join(drawn(message, room=rows)))
        self.assertEqual(guess_page.wants(found(ASKS), 80, 12, 13), 3)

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
        for (columns, rows), count in itertools.product(((80, 22), (160, 43)), (2, 6, 12)):
            with self.subTest(columns=columns, count=count):
                text = "\n".join(self.page(self.view(count), columns, rows))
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

    def test_a_text_that_does_not_fit_on_the_page_ends_with_its_question_and_names_the_key_for_the_rest(self):
        parts = "\n\n".join(f"Part {number}. {BEFORE}" for number in range(9))
        for (columns, rows), (message, end) in itertools.product(((80, 22), (160, 43)), ((f"{REASONS}\n\n{LONG}", END), (f"{parts}\n\n{ASKS}", ASKS))):
            with self.subTest(columns=columns, end=end):
                view = self.view(6, message)
                view.way_of = lambda _: mock.Mock(failed=False)
                lines = self.page(view, columns, rows)
                said = " ".join(" ".join(re.findall(r"(?:┃|…)  (\S.*?)(?:  |$)", line)) for line in lines)
                self.assertIn(end, said)
                self.assertTrue([line for line in lines if "[Enter] read it all" in line], lines)

    def test_an_open_task_takes_only_its_own_question_off_the_page(self):
        for asked, stands in ((ASKS, False), ("Which names do we use?", True)):
            with self.subTest(asked=asked):
                text = "\n".join(self.page(self.view(6, **{guess.HAS_TASK: True, guess.TASKS: [(asked, None)]})))
                self.assertEqual(("I compared two ways" in text, "┃  Do you want" in text), (stands, stands))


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

    def test_alt_and_a_number_reach_the_tool_and_only_alt_0_and_alt_5_reach_the_cockpit(self):
        keys = self.root / "keys"
        self._engine("respawn-pane", "-k", "-t", f"{self.cockpit}.0", "--", "sh", "-c", 'stty raw -echo; cat -v > "$0"', str(keys))
        self.goes("atlas")
        self._released()
        self._press("M-1", "M-2", "M-3", "M-4", "M-0", "M-5", "Enter")
        typed = self.root / "atlas"
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        self.assertEqual(typed.read_text(), "^[1^[2^[3^[4\n")
        wait_until(lambda: keys.exists() and keys.read_text(), "the key in the cockpit")
        wait_until(lambda: keys.read_text().endswith("53;3u"), "the second key in the cockpit")
        self.assertEqual(keys.read_text(), "^[[48;3u^[[53;3u")

    def keys_of_the_cockpit(self) -> Path:
        keys = self.root / "keys"
        self._engine("respawn-pane", "-k", "-t", f"{self.cockpit}.0", "--", "sh", "-c", 'stty raw -echo; cat -v > "$0"', str(keys))
        return keys

    def waits_for_the_release(self) -> None:
        wait_until(lambda: self._engine("display-message", "-p", engine.IS_HELD) != "1", "the keys to be let go")

    def reads(self, name: str) -> str:
        typed = self.root / name
        wait_until(lambda: typed.exists() and typed.read_text().endswith("\n"), "the session to read a line")
        return typed.read_text()

    def test_a_number_goes_to_the_task_that_took_the_place_of_the_guess(self):
        keys = self.keys_of_the_cockpit()
        self.goes("atlas")
        self._released()
        self.asks()
        self.says("atlas", WHOLE)
        self.look()
        self.assertTrue(self.hosting.place().typing)
        self._press("a", "M-2", "b", "Enter")
        self.assertEqual(self.reads("atlas"), "ab\n")
        wait_until(lambda: keys.exists() and keys.read_text(), "the key in the cockpit")
        self.assertEqual(keys.read_text(), "^[[50;3u")

    def test_a_number_goes_to_the_session_when_the_guess_took_the_place_of_the_task(self):
        keys = self.keys_of_the_cockpit()
        task = self.asks()
        self.says("atlas", WHOLE)
        self.goes("atlas")
        self._released()
        self.assertIsNotNone(self.above.task)
        person_box.close(task, "not_needed", note="known")
        self.says("atlas", WHOLE)
        self.look()
        self.assertIsNotNone(self.above.guess)
        self._press("M-3")
        self.waits_for_the_release()
        self._press("a", "M-1", "M-2", "b", "Enter")
        self.assertEqual(self.reads("atlas"), "a^[1^[2b\n")
        self.assertEqual(keys.read_text() if keys.exists() else "", "")

    def test_the_kind_changes_while_a_key_waits_in_the_cockpit_and_the_keyboard_stays_there(self):
        self.goes("atlas")
        self.above.key_waits = lambda: True
        self.hosting.focus_cockpit()
        self.asks()
        self.says("atlas", WHOLE)
        self.look()
        self.assertEqual((self.hosting.place().typing, self.hosting.place().guess), (False, False))

    def test_alt_0_hides_it_at_once_until_the_next_answer_and_keeps_the_tab_in_front(self):
        self.goes("atlas")
        self.above.press(engine.alt(0), self.view)
        self.assertEqual((self.above.on, self.hosting.shown(), self.hosting.docked()), (False, self.tabs["atlas"], None))
        self.goes("birch", "atlas")
        self.assertFalse(self.above.on)
        self.says("atlas", WHOLE, NOW + 60)
        self.look()
        self.assertTrue(self.above.on)

    def test_alt_5_and_a_click_on_its_name_take_the_question_away_and_the_next_one_stands(self):
        for way in ("the key", "a click"):
            with self.subTest(way=way), tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
                self.says("atlas", WHOLE)
                self.goes("birch", "atlas")
                self.assertTrue(self.above.on)
                lines = self.above.screen(self.view, time.time(), 100, 30).lines
                at = next(number for number, line in enumerate(lines) if "[Alt+5] not a question" in line.text)
                self.assertIn("[Alt+0] hide it", lines[at].text)
                self.view.taken_at = 0.0
                self.above.press(cockpit.PRESSED["Alt+5"] if way == "a click" else engine.alt(5), self.view)
                self.says("atlas", WHOLE)
                self.look()
                self.assertEqual((self.above.on, guess.word(self.sessions[0], {})), (False, None))
                self.says("atlas", WHOLE, NOW + 60)
                self.look()
                self.assertTrue(self.above.on)

    def test_it_stays_while_the_session_works_and_says_so(self):
        self.says("atlas", WHOLE, group=Group.WORKING)
        self.goes("atlas")
        self.assertTrue(self.above.on)
        self.assertIn("atlas may ask you and works on", self.drawn())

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
