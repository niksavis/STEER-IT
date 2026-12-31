import unittest
from dataclasses import replace
from unittest import mock

from steer_it import attention, claude, cockpit, cockpit_press, consent, front_task, frames, mouse, question_box, question_hook, question_popup, question_reader, scene, team, watch
from steer_it.session import Group, Session
from tests import test_team as crowds
from tests.test_front_task import QUESTION, SIZES, front

SOUP = "Which soup do we cook for the whole garden team on the first day of the year?"
OPTIONS = [{"label": "Leek", "description": "It is green and there is a lot of it."}, {"label": "Pumpkin (Recommended)", "description": "It is ripe now."}, {"label": "None"}]
ONE = [{"question": SOUP, "header": "Soup", "multiSelect": False, "options": OPTIONS}]
SEEN_FOR = 0.5


class Box:
    def __init__(self, given):
        self.questions, self.mark = question_box.read(given), question_box.mark(given)


class Boxes:
    def __init__(self):
        self.standing, self.answers, self.why = {}, [], ""

    def of(self, session):
        return self.standing.get(session.id)

    def joined(self, sessions):
        return {session.id: self.standing[session.id] for session in sessions if session.id in self.standing}

    def answer(self, box, number):
        self.answers.append((box, number))
        return self.why


class Popup(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(consent, "by_an_agent", side_effect=lambda: self.agent)
        patch.start()
        self.addCleanup(patch.stop)
        clock = mock.patch.object(question_popup.time, "monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.agent, self.now = False, 100.0
        self.boxes = Boxes()
        self.asking = question_popup.Asking(self.boxes, SEEN_FOR)
        self.asking.pressed_at = lambda: self.now
        self.page_of()

    def page_of(self, tasks=(), given=ONE, waiting=1):
        self.view, rows = front(list(tasks), count=6, waiting=waiting, group=Group.WAITING if not tasks else Group.IDLE, text=claude.INPUT if not tasks else "")
        self.row = rows["herb-garden"] if not tasks else next(row for row in self.view.rows if row.waits)
        self.boxes.standing = {self.row.session.id: Box(given)} if given else {}
        self.asking.on_the_page(self.view)
        self.row = next(row for row in self.view.rows if row.key == self.row.key)

    def opens(self, given=ONE):
        self.boxes.standing = {self.row.session.id: Box(given)} if given else {}
        self.asking.open(self.row, True)

    def reads(self, columns=100, rows=34, wait=1.0):
        over, whole = watch._asked(self.asking, columns, rows)
        self.asking.drawn(whole, (columns, rows))
        self.now += wait
        return over, whole

    def screen(self, columns, rows):
        over, _ = watch._asked(self.asking, columns, rows)
        self.assertIsNotNone(over)
        feed = crowds.feed_of(self.view)
        return scene.draw(self.view, [], crowds.NOW, columns, rows, watch._bottom(team.front_keys(self.view), columns), feed, "", None, over)

    def words(self, columns=100, rows=34):
        lines = [line.text for line in self.screen(columns, rows).lines]
        top = next(place for place, line in enumerate(lines) if "A QUESTION FOR YOU" in line)
        left = lines[top].rindex("┌", 0, lines[top].index("A QUESTION FOR YOU"))
        right = lines[top].index("┐", left)
        bottom = next(place for place in range(top + 1, len(lines)) if lines[place][left] == "└")
        return " ".join(" ".join(line[left + 1 : right].strip("│─") for line in lines[top : bottom + 1]).split())

    def test_the_whole_question_stands_there_and_a_number_answers_it(self):
        for columns, rows in ((80, 24), (100, 34), (160, 45)):
            for number, label in enumerate(("Leek", "Pumpkin (Recommended)", "None"), 1):
                with self.subTest(columns=columns, number=number):
                    self.opens()
                    self.assertTrue(self.reads(columns, rows)[1])
                    box = self.asking.box
                    shown = "".join(self.words(columns, rows).split())
                    for text in ("Soup", *(f"[{place}] {one['label']}" for place, one in enumerate(OPTIONS, 1)), "herb-garden", "[1 to 3] answer", "[o] open the session"):
                        self.assertIn("".join(text.split()), shown)
                    self.assertEqual(self.asking.press(str(number)), f'herb-garden got your answer: "{label}"')
                    self.assertEqual(self.boxes.answers.pop(), (box, number))
                    self.assertFalse(self.asking.on)
        self.assertEqual(self.boxes.answers, [])

    def test_enter_and_every_other_key_answers_nothing(self):
        self.opens()
        self.reads()
        for key in ("\r", "\n", " ", "y", "n", "0", "4", "9", "12", "k", "j", "\x1b[A", "\t", "", "¹", "١", "o"):
            with self.subTest(key=key):
                self.assertEqual((self.asking.press(key), self.asking.on), ("", True))
        self.assertEqual(self.boxes.answers, [])
        self.asking.press(cockpit.ESCAPE)
        self.assertEqual((self.asking.on, self.boxes.answers), (False, []))

    def test_a_key_before_the_question_was_read_begins_the_time_again(self):
        self.opens()
        self.assertEqual(self.asking.press("1"), "")
        self.reads(wait=0.4)
        for _ in range(9):
            self.asking.press("1")
            self.now += 0.4
        self.assertEqual(self.boxes.answers, [])
        self.now += 0.2
        self.asking.press("1")
        self.assertEqual(len(self.boxes.answers), 1)

    def test_a_cover_another_size_and_a_small_window_begin_the_time_again(self):
        for case, change in {
            "covered": self.asking.covered,
            "another size": lambda: self.asking.drawn(True, (90, 30)),
            "too small": lambda: self.asking.drawn(False, (100, 34)),
            "small and large again": lambda: (self.asking.drawn(False, (100, 34)), self.asking.drawn(True, (100, 34))),
        }.items():
            with self.subTest(case=case):
                self.opens()
                self.reads()
                change()
                self.asking.press("1")
                self.assertEqual((self.boxes.answers, self.asking.on), ([], True))

    def test_the_advice_is_named_as_the_one_of_the_session_and_nothing_is_chosen_before(self):
        self.opens()
        for columns, rows in ((80, 24), (160, 45)):
            screen = self.screen(columns, rows)
            told = [place for place, line in enumerate(screen.lines) if question_popup.ADVICE in line.text]
            pumpkin = next(place for place, line in enumerate(screen.lines) if "[2]  Pumpkin" in line.text)
            none = next(place for place, line in enumerate(screen.lines) if "[3]  None" in line.text)
            self.assertEqual(len(told), 1)
            self.assertTrue(pumpkin < told[0] < none)
            styles = {next(style for start, end, style in line.marks if start <= line.text.index(f"[{number}]") < end) for number, line in ((number, next(line for line in screen.lines if f"[{number}] " in line.text)) for number in (1, 2, 3))}
            self.assertEqual(len(styles), 1)

    def test_a_click_on_an_option_is_its_number_and_nothing_behind_can_be_clicked(self):
        self.opens()
        for columns, rows in ((80, 24), (160, 45)):
            screen = self.screen(columns, rows)
            found = {}
            for place, line in enumerate(screen.lines):
                for column in range(columns):
                    act = mouse.Mouse().act(f"\x1b[<0;{column + 1};{place + 1}M", screen.lines, 1.0)
                    if act:
                        self.assertEqual(act[0], "key")
                        found.setdefault(act[1], set()).add(place)
            self.assertEqual(set(found) - {"Esc", "o"}, {"1", "2", "3"})
            for number in ("1", "2", "3"):
                first = next(place for place, line in enumerate(screen.lines) if f"[{number}] " in line.text)
                self.assertEqual(min(found[number]), first)
            self.assertFalse(found["1"] & found["2"] or found["2"] & found["3"])

    def test_a_question_that_ends_while_it_is_read_says_so_and_takes_no_key(self):
        for case, change in {"closed": lambda: self.boxes.standing.clear(), "another question": lambda: self.boxes.standing.update({self.row.session.id: Box([{**ONE[0], "question": "Which bread?"}])}), "no session": lambda: setattr(self.view, "rows", [])}.items():
            with self.subTest(case=case):
                self.page_of()
                self.opens()
                self.reads()
                change()
                self.asking.look(self.view)
                self.assertIn("This question is no longer open, so nothing was sent.", self.words())
                self.assertNotIn("[1]", self.words())
                self.reads()
                self.assertEqual((self.asking.press("1"), self.boxes.answers, self.asking.on), ("", [], True))

    def test_each_refusal_stays_open_with_its_reason(self):
        for why in (*question_hook.REFUSALS, question_reader.UNKNOWN):
            with self.subTest(why=why):
                self.opens()
                self.reads()
                self.boxes.why = why
                self.assertEqual(self.asking.press("1"), "")
                self.assertTrue(self.asking.on)
                self.assertIn("".join(question_popup.SAID[why].split()), "".join(self.words().split()))
                self.assertEqual("nothing was sent" in self.words().lower(), why != question_reader.UNKNOWN)
                count = len(self.boxes.answers)
                self.reads()
                self.asking.press("1")
                self.assertEqual(len(self.boxes.answers), count)

    def test_what_has_several_parts_is_shown_whole_and_answered_in_the_session(self):
        bread = {"question": "Which bread?", "options": [{"label": "Rye"}, {"label": "Oat"}]}
        for why, given in {question_box.SEVERAL: [ONE[0], bread], question_box.MORE_THAN_ONE: [{**ONE[0], "multiSelect": True}], question_box.OTHER_PARTS: [{**ONE[0], "preview": "x"}]}.items():
            with self.subTest(why=why):
                self.opens(given)
                self.assertTrue(self.reads(100, 34)[1])
                shown = "".join(self.words().split())
                for text in (why, *(one["label"] for one in OPTIONS), *(("Which bread?", "Rye", "Oat") if len(given) > 1 else ())):
                    self.assertIn("".join(text.split()), shown)
                self.assertNotIn("[1", shown)
                self.asking.press("1")
        self.assertEqual(self.boxes.answers, [])

    def test_labels_that_look_the_same_after_masking_are_answered_in_the_session(self):
        for labels in (("Leek", "Leek "), ("Le\xa0ek", "Le ek"), ("ghp_" + "a" * 36, "ghp_" + "b" * 36)):
            with self.subTest(labels=labels):
                self.opens([{"question": SOUP, "options": [{"label": one} for one in labels]}])
                self.reads()
                self.asking.press("1")
                self.assertEqual(self.boxes.answers, [])

    def test_control_signs_of_a_question_never_reach_the_terminal(self):
        self.opens([{"question": "Which\x1b[2J soup?\r\nSecond line.\x9b31m", "header": "So\x07up", "options": [{"label": "Le\x1b]0;x\x07ek", "description": "gr\x1b[1Aeen"}, {"label": "None"}]}])
        self.reads()
        for line in self.screen(100, 34).lines:
            self.assertTrue(line.text.isprintable(), line.text)
        shown = self.words()
        for sign in (r"\x1b[2J", r"\x9b31m", r"\x07", r"Le\x1b]0;x\x07ek", r"gr\x1b[1Aeen"):
            self.assertIn(sign, shown)
        self.assertEqual(self.asking.press("1"), r'herb-garden got your answer: "Le\x1b]0;x\x07ek"')

    def test_letters_that_nobody_sees_are_shown_by_their_number(self):
        self.opens([{"question": SOUP, "options": [{"label": "\u202eLeek"}, {"label": "Leek"}, {"label": "\u200b"}]}])
        self.reads()
        shown = self.words()
        for text in (r"[1] \u202eLeek", "[2] Leek", r"[3] \u200b"):
            self.assertIn(text, shown)

    def test_a_question_that_does_not_fit_is_never_answered_here(self):
        long = [{**ONE[0], "question": "\n".join(f"Line {number} of the question." for number in range(40))}]
        self.opens(long)
        over, whole = self.reads(80, 24)
        self.assertFalse(whole)
        self.assertIn("does not fit in this window", self.words(80, 24))
        self.asking.press("1")
        self.assertEqual(self.boxes.answers, [])
        self.assertTrue(self.reads(160, 60)[1])
        self.assertEqual(watch._asked(self.asking, 20, 5), (None, False))

    def test_a_cockpit_that_an_agent_started_shows_the_question_without_its_keys(self):
        self.agent = True
        self.opens()
        self.reads()
        shown = self.words()
        self.assertIn(question_popup.ONLY_A_PERSON.split(",")[0], shown)
        self.assertNotIn("[1]", shown)
        self.asking.press("1")
        self.assertEqual((self.boxes.answers, self.asking.on), ([], True))

    def test_a_session_without_a_box_says_what_to_do_and_shows_the_question_when_it_comes(self):
        self.opens(None)
        self.reads()
        shown = self.words()
        self.assertIn("STEER-IT cannot show it here", shown)
        self.assertIn("steer restart herb-garden", shown)
        self.asking.press("1")
        self.boxes.standing = {self.row.session.id: Box(ONE)}
        self.asking.look(self.view)
        self.assertIsNone(self.asking.seen_at)
        self.reads()
        self.assertIn("got your answer", self.asking.press("1"))
        self.assertEqual(len(self.boxes.answers), 1)

    def test_a_session_in_the_background_is_told_that_no_restart_helps(self):
        self.row = replace(self.row, session=replace(self.row.session, attach_id="0a1b2c3d"))
        self.opens(None)
        self.reads()
        self.assertIn("runs in the background", self.words())
        self.assertNotIn("steer restart", self.words())

    def test_the_front_page_shows_the_question_and_offers_the_key(self):
        for columns, rows in SIZES:
            with self.subTest(columns=columns, rows=rows):
                self.page_of(waiting=0)
                self.assertEqual(front_task.boxed(self.view).key, self.row.key)
                self.assertEqual(front_task.key(self.view), (front_task.KEY, front_task.HERE))
                shown = " ".join(crowds.texts(crowds.drawn(self.view, columns, rows)))
                self.assertIn(SOUP[:20], shown)
                self.assertIn(f"[{front_task.KEY}] {front_task.HERE}", shown)

    def test_a_terminal_that_cannot_be_opened_still_has_the_answer_here(self):
        self.page_of(waiting=0)
        self.view.way_of = lambda session: None
        shown = " ".join(crowds.texts(crowds.drawn(self.view, 120, 40)))
        self.assertIn(f"[{front_task.KEY}] {front_task.HERE}", shown)

    def test_no_word_of_the_question_reaches_the_page_that_an_agent_reads(self):
        self.page_of(waiting=0)
        public = cockpit_press.public(self.view)
        self.assertEqual(public.boxes, frozenset())
        for columns, rows in SIZES:
            self.assertNotIn(SOUP[:12], " ".join(crowds.texts(crowds.drawn(public, columns, rows))))
        self.assertIn(SOUP[:12], " ".join(crowds.texts(crowds.drawn(self.view, 120, 40))))
        self.assertIsNone(cockpit_press.told([], {"box": question_popup.PAGE, "page": "cards", "chosen": None}))

    def test_a_task_of_the_person_and_a_box_each_keep_their_way(self):
        self.page_of([(QUESTION, "herb-garden")])
        task = next(row for row in self.view.rows if row.session.name == "herb-garden")
        for chosen, expected in ((self.row, self.row.key), (task, None)):
            with self.subTest(chosen=chosen.session.name):
                self.view.choose(chosen.number)
                found = front_task.boxed(self.view)
                self.assertEqual(found.key if found else None, expected)


if __name__ == "__main__":
    unittest.main()
