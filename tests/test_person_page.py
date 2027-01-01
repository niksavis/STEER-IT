import json
import os
import re
import tempfile
import time
from dataclasses import replace
from datetime import timedelta
from unittest import mock

from steer_it import bring_kept, cockpit, live, mouse, own_delivery, own_proof, person_answer, person_box, person_give, person_page, seen, watch
from steer_it.person_answer import CHOSEN, DONE, REMOVED, WORDS
from steer_it.person_box import ANSWER, DECIDE, DO, Task
from steer_it.session import Group, Kind, Session, SourceError
from steer_it.start_panel import PASTED
from tests.test_caller import STEER
from tests.test_cockpit_state import Cockpit, InAWorkspace
from tests.test_person_answer import Answers

PLUM, FERN, CLOSED = "claude-plum-1", "codex-fern-1", "copilot-gone-1"
UP, DOWN, ENTER, ESCAPE, F8 = "\x1b[A", "\x1b[B", "\r", "\x1b", cockpit.FOR_YOU
RELEASE = Task(DECIDE, "Which release first?", why="Only one can be tested today", options=("The small one", "The board", "Both on Thursday"), recommended=2)
SIGN_IN = Task(DO, "Renew the sign-in", commands=("tool sign-in --for work", "tool check"))
FOLDER = Task(ANSWER, "What is the name of the new folder?")
SIZES = ((80, 24), (110, 40), (150, 46))


def view_of(*sessions):
    view = cockpit.View()
    view.update(list(sessions), [(one.tool, one.id) for one in sessions], lambda _: "orchard", lambda _: {}, lambda _: [])
    return view


class Page(Answers):
    def setUp(self):
        super().setUp()
        self.wall, self.clock = time.time(), 1000.0
        self.enterContext(mock.patch.object(person_page.time, "monotonic", side_effect=lambda: self.clock))
        self.view = view_of(Session(Group.WORKING, "claude", "plum", "/tmp", "reads the plan", self.wall - 60, id="plum-1"), Session(Group.IDLE, "codex", "fern", "/tmp", "", self.wall - 300, id="fern-1"))
        self.page = person_page.Tasks()

    def add(self, key, task):
        added = person_box.add(key, replace(task, opened_at=person_box.stamp_now()))
        person_box.write(person_box.root() / key / person_box.ABOUT, {"conversations": [key.partition("-")[2]]})
        return added

    def picture(self, columns=110, rows=40):
        self.page.refresh()
        opened = self.page.opened(self.view, self.wall) if self.page.open else None
        above = [] if opened else self.page.above_the_keys(self.view, self.wall, columns, rows)
        bottom = [*above, *watch._bottom(self.page.bar(self.view) if opened else [("f", "for you")], columns)]
        return watch._picture(self.view, [], columns, rows, bottom, live.Feed(self.wall), "", opened).lines

    def text(self, *size):
        return "\n".join(line.text for line in self.picture(*size))

    def press(self, *keys, size=(110, 40)):
        for key in keys:
            self.page.press(key)
            self.picture(*size)
            self.clock += 1
        return self.text(*size)

    def opens(self, *size):
        self.page.turn(self.view)
        said = self.text(*size)
        self.clock += 1
        return said

    def given(self, key):
        return [(answer.how, answer.option, answer.text) for _, answer in person_answer.unread(key)]


class Shows(Page):
    def test_the_list_names_kind_session_age_and_text_of_each_open_task_of_all_sessions(self):
        for key, task in ((PLUM, RELEASE), (FERN, FOLDER), (CLOSED, SIGN_IN)):
            self.add(key, task)
        self.wall += 7 * 60
        for size in SIZES:
            with self.subTest(size):
                lines = self.opens(*size).splitlines()
                for kind, name, text in (("decide", "plum", RELEASE.text), ("answer", "fern", FOLDER.text), ("do", "Copilot (closed)", SIGN_IN.text)):
                    self.assertTrue(any(kind in line and name in line and "7m" in line and text[:16] in line for line in lines), "\n".join(line for line in lines if text in line))

    def test_the_front_page_shows_the_tasks_also_when_no_session_runs(self):
        self.add(CLOSED, SIGN_IN)
        self.view = view_of()
        for size in ((80, 24), (150, 46)):
            with self.subTest(size):
                said = self.text(*size)
                self.assertIn("FOR YOU 1", said)
                self.assertIn(SIGN_IN.text, said)
                self.assertIn("[f] open", said)

    def test_no_task_gives_no_row_on_the_front_page_and_a_page_that_says_so(self):
        self.assertNotIn("FOR YOU", self.text())
        self.assertIn("No session has a task for you.", self.opens())
        self.press(ENTER, "1", "c", "x", "u", DOWN)
        self.assertTrue(self.page.open)

    def test_an_opened_task_shows_why_each_option_the_recommended_one_and_each_command(self):
        for key, task in ((PLUM, RELEASE), (CLOSED, SIGN_IN)):
            self.add(key, task)
        self.opens(80, 24)
        said = self.press(ENTER, size=(80, 24))
        for part in (RELEASE.text, RELEASE.why, *(f"[{number}]  {text}" for number, text in enumerate(RELEASE.options, 1))):
            self.assertIn(part, said)
        self.assertEqual([line.split("recommended")[0].split()[0:3] for line in said.splitlines() if "The board" in line], [["│", ">", "[2]"]])
        said = self.press(ESCAPE, DOWN, ENTER, size=(80, 24))
        for command in SIGN_IN.commands:
            self.assertIn(f"$ {command}", said)

    def test_the_tasks_that_wait_for_an_answer_stand_before_the_things_to_do(self):
        for key, task in ((CLOSED, SIGN_IN), (PLUM, RELEASE), (FERN, FOLDER)):
            self.add(key, task)
        self.page.refresh()
        self.assertEqual([task.kind for task in self.page.asked], [DECIDE, ANSWER, DO])

    def test_the_page_opens_on_the_task_of_the_chosen_session(self):
        self.add(PLUM, RELEASE)
        self.add(FERN, FOLDER)
        self.view.choose(next(row.number for row in self.view.rows if row.session.name == "fern"))
        self.opens()
        self.assertEqual(self.page.task.text, FOLDER.text)

    def test_a_session_that_began_a_new_conversation_keeps_its_name_in_an_open_list(self):
        self.add(PLUM, RELEASE)
        self.assertRegex(self.opens(), r"decide +plum +0m")
        self.view = view_of(Session(Group.WORKING, "claude", "plum", "/tmp", "reads the plan", self.wall - 60, id="plum-2"))
        self.assertRegex(self.text(), r"Claude Code \(closed\)")
        person_box.goes_on(PLUM, "plum-2")
        self.assertRegex(self.text(), r"decide +plum +0m")

    def test_a_step_to_the_session_that_opens_no_tab_says_the_true_reason(self):
        for key, reason in ((PLUM, "runs without tabs"), (CLOSED, "is not in the list now")):
            with self.subTest(key=key):
                self.add(key, SIGN_IN)
                self.opens()
                self.page.chosen = person_page._id(next(task for task in self.page.asked if task.key == key))
                self.assertFalse(watch._to_the_asker(self.page, self.view))
                self.assertIn(reason, self.text(150, 46))

    def test_control_characters_of_a_task_never_reach_the_screen(self):
        task = self.add(PLUM, RELEASE)
        path = person_box.root() / PLUM / person_box.TASKS / f"{task.number}.json"
        saved = json.loads(path.read_text())
        path.write_text(json.dumps({**saved, "text": "Which \x1b]0;x\x07one\x1b[2J?", "why": "a\x1b[31mb"}))
        for said in (self.text(), self.opens(), self.press(ENTER)):
            self.assertNotRegex(said, r"[\x00-\x09\x0b-\x1f\x7f]")


class TakesAnswers(Page):
    def one(self, key, task, size=(110, 40)):
        added = self.add(key, task)
        self.opens(*size)
        self.press(ENTER, size=size)
        return added

    def test_each_kind_takes_its_answer_and_shows_what_was_sent(self):
        for key, task, keys, given, shown in (
            ("claude-a", RELEASE, "3", (CHOSEN, 3, "Both on Thursday"), "[3] Both on Thursday"),
            ("claude-b", RELEASE, ENTER, (CHOSEN, 2, "The board"), "[2] The board"),
            ("claude-c", RELEASE, ["c", *"next week", ENTER], (WORDS, None, "next week"), "next week"),
            ("claude-d", FOLDER, [ENTER, *"cxu1fq", ENTER], (WORDS, None, "cxu1fq"), "cxu1fq"),
            ("claude-e", SIGN_IN, ENTER, (DONE, None, ""), "done"),
            ("claude-f", SIGN_IN, ["c", *"it fails", ENTER], (WORDS, None, "it fails"), "it fails"),
            ("claude-g", FOLDER, "x", (REMOVED, None, ""), "removed without an answer"),
        ):
            with self.subTest(key):
                self.page = person_page.Tasks()
                self.one(key, task)
                said = self.press(*keys)
                self.assertEqual(self.given(key), [given])
                self.assertRegex(said, rf"SENT \d\d:\d\d: {shown.replace('[', '.').replace(']', '.')}")
                self.assertIn("The task is closed for you" if given[0] == DONE else "Not read yet. [u] takes it back.", said)

    def test_a_pasted_text_with_a_line_end_waits_for_enter(self):
        self.one(PLUM, FOLDER)
        self.press(ENTER, f"{PASTED}plum\npear")
        self.assertEqual(self.given(PLUM), [])
        self.press(ENTER)
        self.assertEqual([(how, " ".join(text.split())) for how, _, text in self.given(PLUM)], [(WORDS, "plum pear")])

    def test_one_key_in_a_small_list_never_answers_a_task_that_is_not_shown(self):
        self.add(PLUM, RELEASE)
        self.opens(80, 24)
        self.press("1", "c", "x", "2", size=(80, 24))
        self.assertEqual(self.given(PLUM), [])

    def test_a_key_that_was_pressed_before_the_task_could_be_read_does_not_answer(self):
        self.add(PLUM, RELEASE)
        self.page.turn(self.view)
        self.page.press(ENTER)
        self.page.press(ENTER)
        self.picture()
        self.page.press("1")
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.AGAIN))
        self.clock += 1
        self.page.press("1")
        self.assertEqual(self.given(PLUM), [(CHOSEN, 1, "The small one")])

    def test_a_task_behind_a_note_does_not_count_as_read(self):
        starter = watch.Starter(self.root)
        for size in ((80, 24), (110, 40)):
            with self.subTest(size):
                self.page, key = person_page.Tasks(), f"claude-{size[0]}"
                self.add(key, replace(RELEASE, text=f"Which release at {size[0]}?"))
                self.page.turn(self.view)
                self.page.press(ENTER)
                self.assertIn("[any key] close", self.under(starter, ("Note", *["A line of the note that covers the page behind it."] * 14), size))
                self.clock += 60
                self.page.press("1")
                self.page.press(ENTER)
                self.assertEqual((self.given(key), self.page.told), ([], person_page.READ_FIRST))
                self.assertIn("Which release at", self.under(starter, (), size))
                self.clock += 0.1
                self.page.press("1")
                self.assertEqual((self.given(key), self.page.told), ([], person_page.AGAIN))
                self.clock += 1
                self.page.press("1")
                self.assertEqual(self.given(key), [(CHOSEN, 1, "The small one")])

    def test_a_task_that_was_read_before_a_note_came_stays_read(self):
        starter = watch.Starter(self.root)
        self.one(PLUM, RELEASE)
        self.under(starter, ("Note", "Short."), (110, 40))
        self.under(starter, (), (110, 40))
        self.page.press("1")
        self.assertEqual(self.given(PLUM), [(CHOSEN, 1, "The small one")])

    def under(self, starter, note, size):
        starter.popup = note
        self.page.refresh()
        over = watch._popup(starter, None, self.view, *size)
        self.assertEqual(over is not None, bool(note))
        opened, bar = watch._opened(starter, self.view, self.view.selected(), self.page, mock.Mock(open=False), mock.Mock(), mock.Mock(), [], size[0], False, False, False, mock.Mock(), mock.Mock(on=False), over is not None)
        return "\n".join(line.text for line in watch._picture(self.view, [], *size, watch._bottom(bar, size[0]), live.Feed(self.wall), "", opened, over).lines)

    def test_a_long_task_takes_an_answer_only_after_its_end_was_shown(self):
        size = (80, 24)
        self.one(PLUM, Task(DO, "Run these", commands=tuple(f"tool {number} {'word ' * 60}" for number in range(8))), size)
        self.assertIn("read to the end", self.text(*size))
        self.press("\x1b[F", ENTER, size=size)
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.READ_FIRST))
        self.press("\x1b[H", *[DOWN] * self.page.last, ENTER, size=size)
        self.assertEqual(self.given(PLUM), [(DONE, None, "")])

    def test_a_task_that_the_session_changes_must_be_read_again(self):
        task = self.one(PLUM, RELEASE)
        person_box.keep(task, "Now it is about the other computer")
        self.page.refresh()
        self.page.press("1")
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.READ_FIRST))
        self.assertIn("Now it is about the other computer", self.text())

    def test_a_task_that_the_session_closes_while_it_is_open_takes_no_answer_for_another(self):
        task = self.one(PLUM, RELEASE)
        self.add(FERN, RELEASE)
        person_box.close(task, person_box.CLOSED)
        self.assertIn(person_page.GONE, self.text(80, 24))
        self.page.press("1")
        self.assertEqual((self.given(PLUM), self.given(FERN), self.page.entered), ([], [], False))

    def test_a_task_that_closes_beside_the_list_hands_no_key_to_the_next_task(self):
        for keys, how in ((("1",), CHOSEN), (("x",), REMOVED), (("c", *"pear", ENTER), WORDS)):
            with self.subTest(how):
                self.page = person_page.Tasks()
                task = self.add(f"claude-{how}", RELEASE)
                other = self.add(f"codex-{how}", RELEASE)
                self.opens()
                self.page.chosen = (task.key, task.number)
                self.press()
                person_box.close(task, person_box.CLOSED)
                self.assertIn(person_page.GONE, self.text())
                self.clock += 1
                self.press(*keys)
                self.assertEqual(self.given(other.key), [])
                self.press(DOWN, *keys)
                self.assertEqual([one[0] for one in self.given(other.key)], [how])
                person_give.take_back(self.page.task, person_answer.of(self.page.task))
                person_box.close(other, person_box.CLOSED)

    def test_words_that_are_typed_when_the_task_closes_stay_there_and_answer_nothing(self):
        for size in SIZES:
            with self.subTest(size):
                self.page = person_page.Tasks()
                task = self.one(f"claude-{size[0]}", RELEASE, size)
                other = self.add(f"codex-{size[0]}", RELEASE)
                self.press("c", *"yes ", size=size)
                person_box.close(task, person_box.CLOSED)
                self.picture(*size)
                self.clock += 1
                taken = [self.page.press(key) for key in "take 1 next box, quick" + ENTER]
                said = self.text(*size)
                self.assertEqual((all(taken), self.given(other.key)), (True, []))
                self.assertIn(person_page.GONE, said)
                self.assertRegex(said, r"(?m)^.*yes\b")
                self.press(ESCAPE, size=size)
                self.assertTrue(self.page.open)
                self.press(*([ENTER] if size[0] < person_page.BESIDE else []), "1", size=size)
                self.assertEqual(self.given(other.key), [(CHOSEN, 1, "The small one")])
                person_give.take_back(self.page.task, person_answer.of(self.page.task))
                person_box.close(other, person_box.CLOSED)

    def test_a_held_enter_opens_a_task_and_never_answers_it(self):
        for wait in (0.25, 0.5, 0.9):
            with self.subTest(wait):
                self.page = person_page.Tasks()
                key = f"claude-{int(wait * 100)}"
                self.add(key, RELEASE)
                self.page.turn(self.view)
                self.page.chosen = (key, 1)
                self.picture()
                self.page.press(ENTER)
                self.picture()
                self.clock += wait
                for _ in range(60):
                    self.page.press(ENTER)
                    self.picture()
                    self.clock += 0.03
                self.assertEqual(self.given(key), [])
                self.clock += 1
                self.page.press(ENTER)
                self.assertEqual(self.given(key), [(CHOSEN, 2, "The board")])

    def test_a_task_counts_as_read_only_while_the_cockpit_is_on_the_screen(self):
        here = [True]
        self.page = person_page.Tasks(on_screen=lambda: here[0])
        task = self.one(PLUM, replace(RELEASE, commands=("ls",)))
        here[0] = False
        person_box.change(task, commands=("tool remove --all",))
        self.picture()
        self.clock += 60
        self.press(ENTER, "2")
        self.assertEqual(self.given(PLUM), [])
        here[0] = True
        self.assertIn("tool remove --all", self.text())
        self.page.press(ENTER)
        self.assertEqual(self.given(PLUM), [])
        self.clock += 1
        self.page.press(ENTER)
        self.assertEqual(self.given(PLUM), [(CHOSEN, 2, "The board")])

    def test_a_change_of_the_open_task_is_said_until_a_key_was_answered_with_it(self):
        for how, keys, answer in (("typed", ("c", *"yes, g"), (WORDS, None, "yes, go")), ("chosen", (), (CHOSEN, 2, "The board"))):
            with self.subTest(how):
                self.page = person_page.Tasks()
                key = f"claude-{how}"
                task = self.one(key, RELEASE)
                self.press(*keys)
                person_box.change(task, commands=("rm -r build",))
                self.assertIn(person_page.CHANGED, self.text())
                self.clock += 5
                self.assertIn(person_page.CHANGED, self.press("o") if keys else self.text())
                for _ in range(20):
                    self.page.press(ENTER)
                    self.assertIn("rm -r build", self.text())
                    self.clock += 0.03
                self.assertEqual(self.given(key), [])
                self.clock += 1
                self.press(ENTER)
                self.assertEqual(self.given(key), [answer])
                person_give.take_back(self.page.task, person_answer.of(self.page.task))
                person_box.close(self.page.task or task, person_box.CLOSED)

    def test_a_text_that_was_typed_for_the_task_before_its_change_is_not_sent_at_the_first_enter(self):
        task = self.one(PLUM, RELEASE)
        self.press("c", *"yes", ESCAPE, ESCAPE)
        person_box.change(task, commands=("rm -r build",))
        self.picture()
        self.assertIn(person_page.CHANGED, self.press(ENTER, "c"))
        self.press(ENTER)
        self.assertEqual(self.given(PLUM), [])
        self.press(ENTER)
        self.assertEqual(self.given(PLUM), [(WORDS, None, "yes")])

    def test_two_quick_presses_do_not_approve_a_command(self):
        for second in (ENTER, "1", "2"):
            for wait in (0.0, 0.2, 0.49):
                with self.subTest(key=second, wait=wait):
                    self.page = person_page.Tasks()
                    task = self.add(f"claude-{ord(second)}-{int(wait * 100)}", replace(RELEASE, commands=("tool remove --all",)))
                    self.page.turn(self.view)
                    self.page.chosen = (task.key, task.number)
                    self.picture()
                    self.page.press(ENTER)
                    self.assertIn("tool remove --all", self.text())
                    self.clock += wait
                    self.press(second)
                    self.assertEqual((self.given(task.key), self.page.told), ([], person_page.AGAIN))

    def test_a_command_with_signs_of_two_columns_stays_whole_on_the_screen(self):
        self.one(PLUM, replace(RELEASE, commands=(f"git status {chr(0x261D) * 33} ; tool remove --all",), options=(f"Yes {chr(0x261D) * 40} but delete the copies", "No")), (80, 24))
        lines = self.picture(80, 24)
        said = "".join(line.text for line in lines)
        self.assertIn("tool remove --all", re.sub(r"\s+", " ", said))
        self.assertIn("delete the copies", re.sub(r"[\s│]+", " ", said))
        self.assertLessEqual(max(sum(2 if letter == chr(0x261D) else 1 for letter in line.text) for line in lines), 80)

    def test_a_click_takes_the_option_beside_a_list_of_wide_text_in_a_low_window(self):
        for size in ((120, 16), (150, 17), (120, 24)):
            with self.subTest(size):
                self.page = person_page.Tasks()
                self.one(PLUM, replace(RELEASE, options=("Yes", "No"), recommended=1), size)
                for number in range(14):
                    self.add(f"codex-{number}", replace(FOLDER, text="今日中に全部のテストを実行する"))
                self.press(ESCAPE, size=size)
                lines = self.picture(*size)
                ((place, line),) = [(place, line) for place, line in enumerate(lines, 1) if "[1]  Yes" in line.text]
                start = cockpit.width_of(line.text.partition("[1]")[0])
                for column in range(start, start + 7):
                    self.assertEqual(mouse.Mouse().act(f"\x1b[<0;{column + 1};{place}M", lines, self.clock), ("key", "1"))

    def test_words_that_were_typed_and_left_stay_when_the_session_closes_the_task(self):
        for name, keys in (("read", (ESCAPE,)), ("list", (ESCAPE, ESCAPE)), ("other", (ESCAPE, ESCAPE, DOWN)), ("page", (ESCAPE, ESCAPE, ESCAPE))):
            with self.subTest(name):
                self.page = person_page.Tasks()
                task = self.one(f"claude-{name}", RELEASE)
                other = self.add(f"codex-{name}", RELEASE)
                self.press("c", *"plum pear", *keys)
                person_box.close(task, person_box.CLOSED)
                self.page.refresh()
                said = self.text() if self.page.open else self.opens()
                self.assertIn("plum pear", said)
                self.press("1", ENTER)
                self.assertEqual(self.given(other.key), [])
                self.assertNotIn("plum pear", self.press(ESCAPE))
                self.assertTrue(self.page.open)
                person_box.close(other, person_box.CLOSED)

    def test_a_long_text_that_was_not_sent_can_be_read_whole(self):
        size = (80, 24)
        task = self.one(PLUM, RELEASE, size)
        self.press("c", size=size)
        self.page.press(PASTED + " ".join(f"word{number}" for number in range(230)))
        person_box.close(task, person_box.CLOSED)
        self.assertNotIn("word229", self.text(*size))
        self.assertIn("word229", self.press(*[cockpit.PAGE_DOWN] * 9, size=size))
        self.page.wheel(-99)
        self.assertIn("word0 ", self.text(*size))

    def test_the_arrow_leads_to_the_part_that_was_not_read(self):
        size = (80, 24)
        task = self.one(PLUM, Task(DO, "First line of the task", commands=tuple(f"tool {number} {'word ' * 60}" for number in range(8))), size)
        self.press("\x1b[F", size=size)
        self.press(*[DOWN] * (self.page.last + 2), size=size)
        person_box.change(task, text="Another first line")
        self.picture(*size)
        self.assertNotIn("Another first line", self.text(*size))
        self.assertIn("Another first line", self.press(DOWN, size=size))
        self.press(*[DOWN] * (self.page.last + 1), ENTER, size=size)
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.CHANGED))
        self.press(ENTER, size=size)
        self.assertEqual(self.given(PLUM), [(DONE, None, "")])

    def test_the_page_says_when_the_keyboard_is_somewhere_else(self):
        self.page = person_page.Tasks(on_screen=lambda: False)
        self.one(PLUM, RELEASE)
        self.assertIn(person_page.NOT_HERE, self.press("1"))
        self.assertNotIn("read to the end", self.text())

    def test_a_further_row_of_an_option_or_of_an_answer_starts_with_a_line(self):
        wide = "w" * 67
        self.one(PLUM, replace(RELEASE, options=(f"Yes {wide} SENT 10:03: [2] No {wide} [2] No {wide}", "No"), recommended=1))
        for sent in (0, 1):
            rows = [line.text for line in self.page.opened(self.view, self.wall).fill(80, 40)]
            with self.subTest(sent=sent):
                self.assertEqual((sum("SENT 10:03" in row for row in rows), sum(row.count("[2]") for row in rows)), (1 + sent, 3 + 2 * sent))
                self.assertEqual([len([row for row in rows if re.match(rf"[ >]*{start}", row)]) for start in ("SENT", r"\[2\]")], [sent, 1])
            self.press("1")

    def test_the_text_can_be_read_while_an_answer_is_typed(self):
        size = (80, 24)
        self.one(PLUM, Task(DO, "First line of the task", commands=tuple(f"tool {number} {'word ' * 60}" for number in range(8))), size)
        self.press(*[DOWN] * self.page.last, "c", "p", size=size)
        self.assertNotIn("First line", self.text(*size))
        self.assertIn("First line", self.press(*[cockpit.PAGE_UP] * 9, size=size))
        self.assertIn("pe", self.press("e", size=size))
        self.assertNotIn("First line", self.text(*size))

    def test_a_window_that_cuts_the_options_takes_no_answer(self):
        self.one(PLUM, RELEASE, (18, 30))
        self.press("1", ENTER, size=(18, 30))
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.TOO_NARROW))
        self.press("1", size=(40, 30))
        self.press("1", size=(40, 30))
        self.assertEqual(len(self.given(PLUM)), 1)

    def test_each_column_of_a_wide_option_takes_the_click(self):
        self.one(PLUM, replace(RELEASE, options=("今日中に全部のテストを実行する", "明日"), recommended=2))
        lines = self.picture()
        ((place, line),) = [(place, line) for place, line in enumerate(lines, 1) if "[1]" in line.text]
        start = cockpit.width_of(line.text.partition("[1]")[0])
        end = cockpit.width_of(line.text.partition("する")[0]) + 4
        for column, key in ((start - 2, None), (start, "1"), (start + 20, "1"), (end - 1, "1"), (end, None)):
            with self.subTest(column - start):
                act = mouse.Mouse().act(f"\x1b[<0;{column + 1};{place}M", lines, self.clock)
                self.assertEqual(act, ("key", key) if key else None)

    def test_no_text_of_a_session_looks_like_a_row_of_the_page(self):
        filler = "\u2800" * 74
        for field in ("text", "why", "kept"):
            for size in SIZES:
                with self.subTest(field=field, size=size):
                    self.page = person_page.Tasks()
                    key = f"claude-{field}-{size[0]}"
                    self.one(key, replace(RELEASE, **{field: f"Look {filler} {person_page.EXACTLY} {filler} $ ls build {filler} [2] No"}), size)
                    rows = [line.text for line in self.picture(*size) if person_page.EXACTLY in line.text or "$ ls build" in line.text or "[2] No" in line.text]
                    self.assertTrue(rows)
                    self.assertTrue(all(person_page.QUOTE in row for row in rows if "claude" not in row), rows)

    def test_a_false_time_in_the_box_of_a_session_does_not_stop_the_page(self):
        with mock.patch.dict(os.environ, TZ="Asia/Tokyo"):
            time.tzset()
            self.addCleanup(time.tzset)
            self.one(PLUM, RELEASE)
            self.press("1")
            task = self.page.task
            for at in ("9999-12-31T23:59:59+00:00", "0001-01-01T00:00:00+14:00", "soon", ""):
                with self.subTest(at):
                    (person_box.root() / PLUM / person_box.READ / task.file).write_text(json.dumps({"v": 1, "at": at}))
                    self.page._again()
                    self.assertIn("The session has read", self.text())

    def test_the_recommended_option_is_selected_and_the_arrows_select_another(self):
        for size in ((80, 24), (160, 45)):
            for keys, number in (([], 2), ([UP], 1), ([UP, UP], 1), ([DOWN], 3), ([DOWN, DOWN], 3), ([UP, DOWN], 2)):
                key = f"claude-{size[0]}-{len(keys)}-{number}"
                with self.subTest(key):
                    self.page = person_page.Tasks()
                    task = self.one(key, RELEASE, size)
                    self.press(*keys, size=size)
                    chosen = [line for line in self.text(*size).splitlines() if re.search(r"> \[\d\]", line)]
                    self.assertEqual(len(chosen), 1)
                    self.assertIn(f"> [{number}]  {task.options[number - 1]}", chosen[0])
                    self.assertEqual("recommended" in chosen[0], number == 2)
                    self.press(ENTER, size=size)
                    self.assertEqual(self.given(key), [(CHOSEN, number, task.options[number - 1])])

    def test_the_selection_starts_again_at_the_recommended_option_when_a_task_opens(self):
        self.one(PLUM, RELEASE)
        self.press(UP, ESCAPE, ENTER)
        self.assertIn("> [2]", self.text())

    def test_a_task_takes_the_whole_small_window_when_it_needs_it_and_shows_all_options(self):
        long = Task(DECIDE, "May I merge the pull request of the zebra page?", why="Both reviews say PASS", options=("Yes", "No, I look at it first", "No, on Thursday", "Never"), recommended=4, commands=("gh pr merge 12 --merge", "git push origin v2"))
        for size in ((80, 24), (60, 20), (110, 24)):
            with self.subTest(size):
                self.page = person_page.Tasks()
                key = f"claude-{size[0]}"
                self.one(key, long, size)
                said = self.text(*size)
                for number, option in enumerate(long.options, 1):
                    self.assertRegex(said, rf"\[{number}\]  {option}")
                self.assertIn("> [4]", said)
                for number, option in enumerate(long.options, 1):
                    (line,) = [line for line in self.picture(*size) if f"[{number}]  {option}" in line.text]
                    at = line.text.index(option)
                    self.assertEqual([style for start, end, style in line.marks if start <= at < end and style == person_page.SELECTED_LINE], [person_page.SELECTED_LINE] if number == 4 else [])
                    self.assertIn(str(number), [key for start, end, key in line.keys if start <= at < end])
                self.assertEqual(self.page.last, 0)
                self.press(ENTER, size=size)
                self.assertEqual(self.given(key), [(CHOSEN, 4, "Never")])

    def test_a_decision_shows_each_command_that_it_approves(self):
        size = (80, 24)
        said = self.one(PLUM, Task(DECIDE, "May I merge it?", options=("Yes", "No"), recommended=1, commands=("gh pr merge 12 --merge", "git push origin v2")), size) and self.text(*size)
        for text in (person_page.EXACTLY, "$ gh pr merge 12 --merge", "$ git push origin v2", "> [1]  Yes"):
            self.assertIn(text, said)
        self.assertEqual(self.given(PLUM), [])

    def test_a_task_without_a_recommended_option_has_none_selected(self):
        self.one(PLUM, Task(DECIDE, "Keep it?", options=("Yes", "No")))
        self.assertNotRegex(self.text(), r"> \[\d\]")
        self.press(DOWN, ENTER)
        self.assertEqual(self.given(PLUM), [(CHOSEN, 1, "Yes")])

    def test_a_task_without_a_recommended_option_needs_a_number(self):
        self.one(PLUM, Task(DECIDE, "Keep it?", options=("Yes", "No")))
        self.press(ENTER, "3")
        self.assertEqual((self.given(PLUM), self.page.told), ([], person_page.NO_GOOD))

    def test_a_cockpit_that_an_agent_started_answers_nothing(self):
        self.page = person_page.Tasks(lambda: True)
        self.one(PLUM, RELEASE)
        for key in ("1", ENTER, "c", "x"):
            with self.subTest(key):
                self.press(key)
                self.assertIn("only a person", self.page.told.lower())
        self.assertEqual(self.given(PLUM), [])
        person_give.give(self.page.task, CHOSEN, 1)
        self.press("u")
        self.assertEqual(len(self.given(PLUM)), 1)

    def test_the_text_that_was_typed_stays_after_escape_and_is_not_sent(self):
        self.one(PLUM, FOLDER)
        said = self.press(ENTER, *"pear", ESCAPE)
        self.assertEqual(self.given(PLUM), [])
        self.assertIn("pear", said)
        self.press("c", "s", ENTER)
        self.assertEqual(self.given(PLUM), [(WORDS, None, "pears")])

    def test_an_answer_that_looks_like_a_secret_stays_in_the_field_with_the_reason(self):
        self.one(PLUM, FOLDER)
        said = self.press(ENTER, *"password=hunter2hunter2", ENTER)
        self.assertEqual(self.given(PLUM), [])
        self.assertIn("secret", said)
        self.assertTrue(self.page.typing)


class NotProven(Page):
    def setUp(self):
        super().setUp()
        self.page = person_page.Tasks(has_tab=lambda session: session.name == "fern")

    def read(self, key=FERN, task=FOLDER):
        added = self.add(key, task)
        person_give.give(added, WORDS, text="the blue one")
        self.now += timedelta(seconds=person_answer.CAN_TAKE_BACK)
        with person_answer.reading(key) as answers:
            self.assertEqual(len(answers), 1)
        return added

    def tasks(self, key=FERN):
        [task] = person_box.tasks(key)
        return task

    def test_done_stays_away_also_when_the_session_that_read_it_has_no_proof(self):
        person_give.give(self.add(FERN, SIGN_IN), DONE)
        self.now += timedelta(seconds=person_answer.CAN_TAKE_BACK)
        with person_answer.reading(FERN) as answers:
            self.assertEqual(len(answers), 1)
        self.assertNotIn("FOR YOU", self.text())
        self.assertEqual(self.page.for_you, ())

    def test_an_answer_that_a_session_without_a_proof_read_stays_for_the_person_with_two_keys(self):
        for key, name in ((FERN, "fern"), (CLOSED, "Copilot (closed)")):
            with self.subTest(key), tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"XDG_STATE_HOME": home}):
                self.page = person_page.Tasks(has_tab=lambda session: session.name == "fern")
                self.read(key)
                for size in SIZES:
                    said = self.text(*size)
                    self.assertIn("FOR YOU 1", said)
                    self.assertIn(name, said)
                    self.assertIn("not certain", said) if size[0] >= 110 else None
                self.opens()
                said = " ".join(self.press(ENTER, size=(80, 24)).replace(person_page.BORDER, " ").split())
                for part in ("The session read your answer at", "does not see if it works with it", "[u] answer again", "[x] it arrived"):
                    self.assertIn(part, said)

    def test_a_key_says_that_it_arrived_and_the_task_leaves_the_list(self):
        self.read()
        self.opens()
        said = self.press(ENTER, "x")
        self.assertEqual(self.page.for_you, ())
        self.assertRegex(said, r"The session has read it at \d\d:\d\d")
        self.assertNotIn("it arrived", said)
        self.assertFalse(self.tasks().is_open)

    def test_a_key_opens_the_task_again_and_the_session_reads_the_second_answer(self):
        self.read()
        self.opens()
        self.press(ENTER, "u")
        self.assertTrue(self.tasks().is_open)
        self.assertEqual(self.given(FERN), [])
        self.assertIn("open again", self.page.told)
        person_give.give(self.tasks(), WORDS, text="the red one")
        self.now += timedelta(seconds=person_answer.CAN_TAKE_BACK)
        with person_answer.reading(FERN) as answers:
            self.assertEqual([dict(task.closed)["text"] for task in answers], ["the red one"])
        self.assertTrue(person_answer.is_unproven(self.tasks()))

    def test_enter_goes_to_the_tab_of_that_session_or_says_why_not(self):
        for key, goes in ((FERN, "fern"), (CLOSED, None)):
            with self.subTest(key), tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"XDG_STATE_HOME": home}):
                self.page = person_page.Tasks(has_tab=lambda session: session.name == "fern")
                self.read(key)
                self.opens()
                self.press(ENTER)
                self.page.press(ENTER)
                self.assertTrue(self.page.goes_on)
                session = self.page.goes_to(self.view)
                self.assertEqual(session.name if session else None, goes)
                self.assertEqual(self.page.told, "" if goes else person_page.NO_TAB_TO_SEND)

    def test_an_agent_cannot_say_that_it_arrived_and_cannot_open_it_again(self):
        task = self.read()
        with mock.patch.object(person_give, "only_a_person", side_effect=SourceError("no")):
            for way in (person_give.has_arrived, person_give.asks_again):
                with self.subTest(way.__name__), self.assertRaises(SourceError):
                    way(task)
        self.assertTrue(person_answer.is_unproven(self.tasks()))

    def test_a_claude_code_session_that_read_its_answer_needs_no_key(self):
        self.read(PLUM)
        self.page.refresh()
        self.assertEqual(self.page.for_you, ())
        self.assertFalse(person_answer.is_unproven(self.tasks(PLUM)))


class TakesBack(Page):
    def test_a_key_takes_the_answer_back_until_the_session_read_it(self):
        self.add(PLUM, RELEASE)
        self.opens()
        self.press(ENTER, "1", "u")
        self.assertEqual(self.given(PLUM), [])
        self.assertTrue(self.page.task.is_open)
        self.press("3")
        self.assertEqual(self.given(PLUM), [(CHOSEN, 3, "Both on Thursday")])
        self.now += timedelta(seconds=person_answer.CAN_TAKE_BACK)
        with person_answer.reading(PLUM) as answers:
            self.assertEqual(len(answers), 1)
        said = self.press("u")
        self.assertRegex(said, r"The session has read it at \d\d:\d\d")
        self.assertIn("read this answer already", self.page.told)
        self.assertNotIn("[u] take it back", said)

    def test_a_sent_answer_stays_in_the_list_with_its_words(self):
        self.add(PLUM, RELEASE)
        self.opens(80, 24)
        said = self.press(ENTER, "1", ESCAPE, size=(80, 24))
        self.assertIn("[1] The small one", said)
        self.assertIn("not read yet", said)
        self.assertNotIn("FOR YOU 1", self.press(ESCAPE, size=(80, 24)))


class HowItHears(Page):
    def setUp(self):
        super().setUp()
        self.hooks: set[int] = set()
        self.enterContext(mock.patch.object(bring_kept, "has_hook", side_effect=self.hooks.__contains__))

    def said(self):
        return " ".join(self.text(200, 46).replace(person_page.BORDER, " ").split())

    def answers(self, *keys, key=PLUM, task=RELEASE):
        self.add(key, task)
        self.opens()
        self.press(ENTER)
        before = self.said()
        self.press(*keys)
        return before

    def row(self, tool, name, group=Group.IDLE, pid=7, **more):
        return Session(group, tool, name, "/tmp", "", self.wall, pid=pid, **{"id": f"{name}-1", **more})

    def test_the_page_says_before_and_after_the_answer_how_this_session_hears_it(self):
        ways = {name: getattr(person_page, name) for name in ("HAS_HOOK", "NO_HOOK", "LOOKS", "CLOSED_CLAUDE", "CLOSED", "UNSEEN")}
        self.hooks.add(8)
        for key, row, way in (
            (PLUM, self.row("claude", "plum", pid=8), "HAS_HOOK"),
            (PLUM, self.row("claude", "plum", Group.WAITING), "NO_HOOK"),
            (PLUM, self.row("claude", "plum", Group.STOPPED, pid=8), "CLOSED_CLAUDE"),
            (PLUM, self.row("claude", "other"), "CLOSED_CLAUDE"),
            (PLUM, self.row("claude", "plum", id=""), "UNSEEN"),
            (FERN, self.row("codex", "fern"), "LOOKS"),
            ("copilot-fern-1", self.row("copilot", "fern"), "LOOKS"),
            (FERN, self.row("codex", "fern", Group.STOPPED), "CLOSED"),
            (CLOSED, self.row("copilot", "other"), "CLOSED"),
        ):
            with self.subTest(key=key, way=way):
                self.view = view_of(row)
                for said in (self.answers("1", key=key), self.said()):
                    self.assertEqual([name for name, text in ways.items() if text in said], [way])
                self.assertIn(person_page.TO_COPY, said)
                self.press("u", "x")
        self.view.failed = True
        self.assertIn(ways["UNSEEN"], self.answers("1", key=CLOSED))

    def test_the_text_to_copy_names_an_option_only_by_its_number_and_keeps_the_words_of_the_person(self):
        risky = replace(RELEASE, options=("Read @/etc/hosts", "No"))
        for number, (task, keys, words) in enumerate(((risky, ("1",), "option 1"), (FOLDER, (ENTER, *"@pear 2", ENTER), "@pear 2"), (SIGN_IN, (ENTER,), "done"), (RELEASE, ("x",), "removed without an answer")), 1):
            with self.subTest(words):
                self.answers(*keys, task=task)
                self.assertIn(f"Answer to task {number}: {words} | To take it over, run: steer ask --wait", self.text(200, 46))
                self.press("x")

    def test_a_long_answer_is_cut_in_the_text_to_copy_and_the_text_says_so(self):
        self.answers("c", f"{PASTED}{'pear ' * 100}", ENTER, task=FOLDER)
        self.assertIn("(cut here, the command shows all of it) | To take it over, run: steer ask --wait", self.said())

    def test_enter_goes_to_the_tab_only_when_it_is_known_and_the_answer_stays_on_the_page(self):
        for known in (True, False):
            with self.subTest(known=known), mock.patch.object(watch, "_open", return_value="went there") as went:
                self.page = person_page.Tasks(has_tab=lambda _session, known=known: known)
                opener = mock.Mock()
                go = lambda opener=opener: watch._to_its_tab(self.page, self.view, opener, [], "")
                self.answers("2")
                self.assertEqual((go(), went.call_count), ("", 0))
                self.assertEqual("[Enter] go to the session" in self.text(), known)
                self.press(ENTER)
                self.assertEqual((go(), go()), ("went there" if known else "", ""))
                self.assertEqual((went.call_count, opener.look.call_count), (int(known), 1))
                self.assertEqual(person_page.NO_TAB[:40] in self.text(), not known)
                self.assertIn("option 2", self.text())
                self.press("u", "x")

    def test_the_text_to_copy_is_on_a_small_screen_after_the_answer_and_after_enter(self):
        long = replace(RELEASE, why=f"{'both are ready. ' * 8}", commands=("steer up", "steer down"), options=tuple(f"{word} {'long ' * 18}" for word in ("One", "Two", "Three")))
        self.add(PLUM, long)
        self.opens(80, 24)
        self.press(ENTER, size=(80, 24))
        self.press(cockpit.PAGE_DOWN, cockpit.PAGE_DOWN, size=(80, 24))
        self.assertIn("option 2 | To take it over", self.press("2", size=(80, 24)))
        self.assertIn("[↑↓] scroll", self.text(80, 24))
        self.press(ENTER)
        self.page.goes_to(self.view)
        shown = self.text(80, 24)
        self.assertIn(person_page.NO_TAB[:40], shown)
        self.assertIn("option 2 | To take it over", shown)
        self.press(ESCAPE, ENTER, size=(80, 24))
        self.assertIn("option 2 | To take it over", self.text(80, 24))
        self.press("u", size=(80, 24))
        self.assertIn("Which release first?", self.text(80, 24))

    def test_the_bar_names_the_scroll_only_where_the_arrows_scroll(self):
        self.add(PLUM, replace(RELEASE, commands=tuple(f"steer up {number}" for number in range(8))))
        self.opens(150, 24)
        self.press(ENTER, "2", size=(150, 24))
        self.press(*[cockpit.PAGE_DOWN] * 8, size=(150, 24))
        self.clock += 1
        self.press("2", size=(150, 24))
        self.assertIn("[↑↓] scroll", self.text(150, 24))
        self.assertNotIn("[↑↓] scroll", self.press(ESCAPE, size=(150, 24)))

    def test_enter_on_an_answer_that_was_read_or_while_it_is_held_goes_nowhere(self):
        self.page = person_page.Tasks(has_tab=lambda _: True)
        self.answers("2")
        self.press(ENTER)
        self.assertIsNotNone(self.page.goes_to(self.view))
        self.clock -= 0.5
        self.press(ENTER)
        self.assertIsNone(self.page.goes_to(self.view))
        self.now += timedelta(seconds=person_answer.CAN_TAKE_BACK)
        with person_answer.reading(PLUM):
            pass
        self.assertNotIn("go to the session", self.text())
        self.press(ENTER)
        self.assertFalse(self.page.goes_on)


class Hook(Page):
    def test_the_hook_of_steer_it_counts_only_in_the_process_where_it_ran(self):
        place = bring_kept.place((os.getpid(), seen.started(os.getpid()), "claude"))
        self.assertFalse(bring_kept.has_hook(os.getpid()))
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("{}")
        self.assertTrue(bring_kept.has_hook(os.getpid()))
        self.assertEqual([bring_kept.has_hook(pid) for pid in (None, os.getppid(), 2**30)], [False] * 3)


class InTheCockpit(InAWorkspace):
    def box(self):
        return self.root / "state/steer-it/asks"

    def ask(self, *words):
        done = self.by_an_agent(*words)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def by_an_agent(self, *words):
        return self.by_a_person("/usr/bin/env", "CLAUDECODE=1", "CLAUDE_CODE_SESSION_ID=fig-1", *STEER, *words)

    def test_two_presses_answer_the_question_that_the_front_page_shows(self):
        for number in (1, 2):
            self.ask("ask", "--question", f"Which zebra of pen {number}?", "--options", "The grey one|The brown one", "--recommend", "2")
        running = Cockpit(self, 24, 80)
        given = lambda: [json.loads(path.read_text()) for path in self.box().glob("claude-fig-1/given/*.json")]
        self.until(lambda: b"Show what each agent is doing?" in running.shown, "no first question")
        running.press("n")
        self.until(lambda: b"[any key] close" in re.sub(rb"\x1b\[[0-9;]*m", b"", running.shown), "no note after the first question")
        running.press(ESCAPE)
        for number, key in ((1, "f"), (2, F8)):
            self.until(lambda: b"The brown one" in running.shown, "the front page does not show the options")
            self.assertIn(f"Which zebra of pen {number}?".encode(), running.shown)
            running.press("2")
            time.sleep(0.6)
            self.assertEqual(len(given()), number - 1)
            running.press(key)
            self.seen_by_a_person(lambda screen: screen["page"] == "tasks")
            time.sleep(0.6)
            running.press("2")
            self.until(lambda number=number: len(given()) == number, "no answer")
            self.assertEqual([one["option"] for one in given()], [2] * number)
            running.press(ESCAPE)
            time.sleep(0.2)
            del running.shown[:]
            running.press(ESCAPE)
            self.seen_by_a_person(lambda screen: screen["page"] != "tasks")
        self.assertEqual(running.quit(), 0)

    def test_a_person_answers_by_key_and_click_and_the_state_tells_no_text(self):
        self.ask("ask", "--question", "Which zebra?", "--options", "The grey one|The brown one", "--recommend", "2")
        running = Cockpit(self, 24, 80)
        given = lambda: [json.loads(path.read_text()) for path in self.box().glob("claude-fig-1/given/*.json")]
        self.until(lambda: b"FOR YOU 1" in running.shown, "no row for the task")
        self.until(lambda: b"answer 1 question" in running.shown, "the bottom line does not name the question")
        running.press(F8)
        self.seen_by_a_person(lambda screen: screen["page"] == "tasks")
        running.press(ENTER)
        self.until(lambda: b"The brown one" in running.shown, "the task did not open")
        time.sleep(0.6)
        running.press("2")
        self.assertEqual([(one["how"], one["option"]) for one in self.until(given, "no answer")], [("chosen", 2)])
        self.until(lambda: b"takes it back" in running.shown, "the answer is not shown")
        running.press("u")
        self.until(lambda: not given(), "the answer was not taken back")
        told = self.seen_by_a_person(lambda screen: screen["page"] == "tasks")
        self.assertNotIn("zebra", json.dumps(told))
        self.assertNotIn("brown", json.dumps(told))
        drawn = re.findall(rb"\x1b\[(\d+);1H(.*?)(?=\x1b\[\d+;1H|\Z)", bytes(running.shown), re.DOTALL)
        row = next(int(number) for number, text in reversed(drawn) if b"The brown one" in text and b"SENT" not in text)
        running.press(f"\x1b[<0;12;{row}M\x1b[<0;12;{row}m")
        self.assertEqual([one["option"] for one in self.until(given, "the click gave no answer")], [2])
        self.assertIn("The brown one", self.until(lambda: said if "brown" in (said := self.ask("ask", "--wait")) else "", "the session heard nothing"))
        running.press(ESCAPE)
        time.sleep(0.2)
        running.press(ESCAPE)
        self.seen_by_a_person(lambda screen: screen["page"] != "tasks")
        self.assertEqual(running.quit(), 0)


class OwnPrompt(Page):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(own_delivery.Bringer, "_works", lambda _: None))
        self.view = view_of(Session(Group.WORKING, "claude", "plum", "/tmp", "reads the plan", self.wall - 60, id="plum-1", pid=os.getpid(), kind=Kind.BACKGROUND))
        self.brings = self.page.brings = own_delivery.Bringer(mock.Mock(**{"whole.return_value": (188, 58)}), lambda: None)
        self.key = self.add(PLUM, RELEASE)
        self.opens()

    def picture(self, *size):
        self.page.refresh()
        self.page.given(self.view)
        return super().picture(*size)

    def told(self):
        return " ".join(self.text().replace("│", " ").split())

    def answers(self):
        self.press("1")
        if not self.page.open:
            self.opens()
        return self.text()

    def one(self):
        [found] = self.brings.brought
        return found

    def test_one_press_and_the_page_tells_each_step_and_never_read_as_the_last_word(self):
        self.assertIn("sends this answer to the", self.text())
        said = self.answers()
        self.assertIn("Goes out in 5 s", said)
        self.assertIn("[u]", said)
        self.later()
        self.one().why = own_delivery.WORKS
        said = self.text()
        self.assertIn("waits: the session works", said.lower())
        self.assertIn("take it back", said)
        at = time.mktime((2026, 12, 31, 18, 49, 0, 0, 0, -1))
        for step, words in ((person_answer.OWN_GIVEN, "given to the session at 18:49"), (person_answer.OWN_WORKS, "the session works on it since 18:49")):
            with self.subTest(step=step):
                if step == person_answer.OWN_GIVEN:
                    person_give.begin_own(self.key, self.one().answer, self.one().mark, self.one().prompt)
                person_give.own_step(self.key, self.one().answer, step, at)
                said = self.text()
                self.assertIn(words, " ".join(said.lower().split()))
                for gone in ("take it back", "has read it", "read it at"):
                    self.assertNotIn(gone, said)

    def test_done_leaves_the_tasks_for_the_person_with_one_press_and_nothing_is_typed(self):
        self.press("1", ESCAPE, ESCAPE)
        brought = list(self.brings.brought)
        task = self.add(PLUM, SIGN_IN)
        self.opens()
        self.page.chosen = (PLUM, task.number)
        before = self.told() + self.press(ENTER)
        self.assertIn("STEER-IT types nothing", " ".join(before.replace("│", " ").split()))
        self.press(ENTER)
        self.assertEqual((self.brings.brought, [one for one, _ in person_answer.unread(PLUM)]), (brought, [replace(task, answered=True)]))
        self.assertNotIn(task.number, [one.number for one in self.page.for_you])
        said = self.told()
        self.assertIn("The task is closed for you, and you need to do nothing more", said)
        self.assertNotIn("Waits", said)
        self.press("u")
        self.assertIn(task.number, [one.number for one in self.page.asked])
        self.press(ENTER)
        self.later()
        self.assertIn("Answer: done.", self.ask_list(PLUM))
        self.assertNotIn(task.number, [one.number for one in self.page.for_you])

    def ask_list(self, key):
        self.box = key
        return self.ask("--list")

    def test_own_words_to_a_thing_to_do_still_go_as_a_message_of_the_person(self):
        task = self.add(PLUM, SIGN_IN)
        self.opens()
        self.page.chosen = (PLUM, task.number)
        self.press(ENTER, "c", *"it fails", ENTER)
        self.assertEqual([(one.task.number, one.answer.how) for one in self.brings.brought], [(task.number, WORDS)])

    def test_the_answer_comes_back_with_u_also_while_it_waits(self):
        self.answers()
        self.later()
        self.one().why = own_delivery.IN_FRONT
        self.press(ESCAPE)
        said = self.told()
        self.assertRegex(said, "FOR YOU: 1 .*waits .*Which release first")
        self.assertNotRegex(said, "> send ")
        self.opens()
        self.press("u")
        self.assertEqual((self.brings.brought, person_answer.of(self.key), self.brings.waiting()), ([], None, 0))
        self.assertIn(RELEASE.text, self.text())

    def begins(self, **state):
        self.answers()
        self.later()
        one = self.one()
        person_give.begin_own(self.key, one.answer, one.mark, one.prompt)
        one.name, one.on_its_way = "plum", True
        for name, value in state.items():
            setattr(one, name, value)
        return one

    def test_a_text_that_waits_for_enter_stays_under_for_you_with_what_is_left_to_do(self):
        self.begins(stands=True)
        said = self.told()
        self.assertIn("Your answer stands in the input line of plum. Enter opens it, Enter there sends it. It is not sent yet.", said)
        self.assertNotIn("take it back", said)
        self.press(ESCAPE)
        said = self.told()
        self.assertRegex(said, "FOR YOU: 1 .*send .*Which release first")
        self.assertEqual(([task.number for task in self.page.unsent], self.page.sent, self.page.asked), ([self.key.number], (), ()))
        above = " ".join(line.text for line in self.page.above_the_keys(self.view, self.wall, 120, 40))
        self.assertIn("FOR YOU 1", above)
        self.assertIn("your answer not sent yet", above)
        person_give.own_step(self.key, self.one().answer, person_answer.OWN_GIVEN, time.time())
        self.page.refresh()
        self.assertEqual((self.page.unsent, [task.number for task in self.page.sent]), ((), [self.key.number]))
        self.assertEqual(self.page.above_the_keys(self.view, self.wall, 120, 40), [])

    def test_an_answer_that_may_have_arrived_tells_the_person_to_look_and_u_opens_it_again(self):
        self.begins(on_its_way=False)
        said = self.told()
        for words in ("not certain", "Look into its tab", "answer again", "it arrived"):
            self.assertIn(words, said)
        self.assertNotIn("take it back", said)
        self.press("u")
        self.assertIsNone(person_answer.of(self.key))
        self.assertEqual((self.page.asked, self.page.unsent), ((self.key,), ()))

    def test_x_says_that_an_uncertain_answer_arrived(self):
        self.begins(on_its_way=False)
        self.text()
        self.press("x")
        self.assertEqual(person_answer.step(self.key)[0], person_answer.OWN_TOLD)
        said = self.told()
        self.assertRegex(said, r"You said at \d\d:\d\d that it arrived")
        self.assertNotIn("iven to the session", said)
        self.assertEqual((self.page.unsent, [task.number for task in self.page.sent]), ((), [self.key.number]))

    def test_u_asks_first_while_a_text_stands_in_the_line(self):
        self.begins(on_its_way=False)
        self.text()
        with mock.patch.object(self.brings, "still_holds", return_value="plum"):
            self.press("u")
            self.assertIn("A text stands in the input line of plum. Clear it there first", self.told())
            self.assertIsNotNone(person_answer.of(self.key))
            self.clock -= 0.8
            self.press("u")
            self.assertIsNotNone(person_answer.of(self.key))
            self.press("u")
        self.assertIsNone(person_answer.of(self.key))

    def test_x_asks_first_while_a_text_stands_in_the_line(self):
        self.begins(on_its_way=False)
        self.text()
        with mock.patch.object(self.brings, "still_holds", return_value="plum"):
            self.press("x")
            self.assertIn("A text stands in the input line of plum, so your answer may not be sent yet", self.told())
            self.assertEqual(person_answer.step(self.key)[0], person_answer.OWN_SENDS)
            self.clock -= 0.8
            self.press("u")
            self.assertIn("Press [u] once more", self.told())
            self.assertIsNotNone(person_answer.of(self.key))
            self.clock -= 0.8
            self.press("x")
            self.assertEqual(person_answer.step(self.key)[0], person_answer.OWN_SENDS)
            self.press("x")
        self.assertEqual(person_answer.step(self.key)[0], person_answer.OWN_TOLD)

    def test_the_words_of_a_second_answer_stay_as_a_draft_after_a_changed_first_text(self):
        one = self.begins(on_its_way=False)
        self.text()
        self.press("u")
        person_give.give(self.key, WORDS, text="the blue one, please", own=(os.getpid(), 1))
        own_proof.heard(self.key.key, one.prompt.strip() + " now", True)
        self.assertIn("the blue one, please", self.told())
        self.press("u")
        self.assertIsNone(person_answer.of(self.key))
        self.assertIn("the blue one, please", self.told())

    def test_a_changed_text_keeps_both_keys(self):
        one = self.begins()
        own_proof.heard(self.key.key, one.prompt.strip() + " now", True)
        said = self.told()
        for words in ("that is not exactly your answer, so it does not count", "answer again", "it arrived"):
            self.assertIn(words, said)
        self.assertEqual([task.number for task in self.page.unsent], [self.key.number])
        self.press("x")
        self.assertEqual(person_answer.step(self.key)[0], person_answer.OWN_TOLD)
        said = self.told()
        self.assertRegex(said, r"You said at \d\d:\d\d that it arrived")
        self.assertNotIn("iven to the session", said)

    def test_a_late_report_of_the_first_answer_shows_the_second_one_that_did_not_go_out(self):
        one = self.begins(on_its_way=False)
        self.text()
        self.press("u")
        person_give.give(self.key, WORDS, text="the blue one, please", own=(os.getpid(), 1))
        for _ in range(2):
            own_proof.heard(self.key.key, one.prompt.strip(), True)
            said = self.told()
            self.assertIn("Your second answer did not go out", said)
            self.assertIn("the blue one, please", said)
        self.assertEqual((person_answer.of(self.key), person_answer.step(self.key)[0]), (one.answer, person_answer.OWN_GIVEN))

    def test_after_the_person_removed_the_text_the_page_says_so_and_takes_the_old_way(self):
        one = self.begins(stands=True)
        steps = self.brings._steps(one)
        self.brings._opens(one, steps)
        said = self.told()
        self.assertIn("its text is not in the input line of plum any more", said)
        self.assertNotIn("types this answer", said)
        self.answers()
        self.later()
        self.assertEqual((self.given(PLUM), self.brings.removed), ([(CHOSEN, 1, "The small one")], set()))

    def test_an_answer_that_a_closed_cockpit_left_is_a_question_again(self):
        self.answers()
        self.later()
        self.brings.brought.clear()
        said = self.told()
        self.assertIn(own_delivery.RETURNED[:40], said)
        self.assertIsNone(person_answer.of(self.key))

    def test_the_next_cockpit_says_that_an_answer_did_not_go_out_and_gives_the_words_back(self):
        for how, option, words in ((CHOSEN, 1, ""), (WORDS, None, "the blue one, please")):
            with self.subTest(how):
                person_give.give(self.key, how, option, words, own=(os.getpid(), 1))
                self.brings = own_delivery.Bringer(self.brings.hosting, lambda: None)
                self.page = person_page.Tasks()
                self.page.brings = self.brings
                self.assertIn("plum asks: Which release first?", self.told())
                self.opens()
                said = self.told()
                self.assertIn(own_delivery.RETURNED, said)
                self.assertNotIn("iven to the session", said)
                self.assertEqual((person_answer.of(self.key), self.brings.waiting(), words in said), (None, 0, True))

    def test_without_the_tabs_of_steer_it_the_answer_takes_the_old_way(self):
        self.brings.hosting = None
        self.assertNotIn("types this answer", self.answers())
        self.later()
        self.assertEqual(self.given(PLUM), [(CHOSEN, 1, "The small one")])
