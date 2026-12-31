import re
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest import mock

from steer_it import cockpit_press, front_task, letters, person_page, scene, signs, team, watch
from steer_it.cockpit import Given, View
from steer_it.opening import Way
from steer_it.person_box import ANSWER, DECIDE, DO, Task
from steer_it.session import Group, Session
from tests import test_team as crowds

ASKED = datetime.fromtimestamp(crowds.NOW - 180, UTC).isoformat()
WORDS = "Which of the two seed orders do we send first, the one for the herbs or the one for the trees?"
WHY = "The herbs grow faster, but the trees are half the price until Friday."
OPTIONS = ("Send the herbs first", "Send the trees first and order the herbs next week")
QUESTION = Task(DECIDE, WORDS, WHY, (), OPTIONS, 2, opened_at=ASKED)
COMMANDS = ("pump start --garden north --minutes 20 --then 'close the valve of the second bed and write the time'", "pump  status")
TO_DO = Task(DO, "Turn the water on", "The pump has no key.", COMMANDS, opened_at=ASKED)
SIZES = ((80, 24), (80, 22), (100, 34), (120, 40), (160, 45), (150, 46), (170, 48))


def front(tasks, count=3, waiting=0, group=Group.IDLE, chosen=None, names=("herb-garden",), prompts=(), text=""):
    made = crowds.crowd(count, waiting)
    for name in names:
        asks = any(task.asks for task, one in tasks if one == name)
        made.append((Session(group, "claude", name, "", text, crowds.NOW - 180, id=name), {"question": WORDS, "asked_at": crowds.NOW - 180, "open": True} if asks else {}))
    view = crowds.view_of(made)
    rows = {row.session.name: row for row in view.rows}
    view.tasks = tuple(Given(task, rows[name].key if name in rows else None, name) for task, name in tasks)
    view.for_you, view.questions = len(tasks), sum(task.asks for task, _ in tasks)
    if prompts:
        rows["herb-garden"].prompts.extend(prompts)
    if chosen:
        view.choose(rows[chosen].number)
    return view, rows


def box(view, columns, rows):
    shown = crowds.texts(crowds.drawn(view, columns, rows))
    top = next(place for place, line in enumerate(shown) if "┏" in line)
    end = next(place for place, line in enumerate(shown) if "┗" in line)
    split = [re.sub(r"[╷│╵].*", "", line) if columns >= 150 and rows >= 46 else line for line in shown[top : end + 1]]
    return split, shown


def listed(view, columns, rows):
    tasks = person_page.Tasks()
    tasks.asked = [given.task for given in view.tasks]
    return tasks.above_the_keys(view, crowds.NOW, columns, rows)


def said(lines):
    return " ".join(re.sub("[━┃┏┓┗┛]", " ", " ".join(lines)).split())


class WhatAnAgentReads(unittest.TestCase):
    def test_no_word_of_a_question_or_a_task_reaches_the_page_that_an_agent_reads(self):
        kept = replace(TO_DO, kept="The hose leaks.", record="orchard-7")
        for task, secrets in ((QUESTION, ("orders", "faster", "Friday", "week", front_task.GOOD)), (kept, ("Turn", "pump", "valve", "hose", "orchard-7"))):
            for columns, rows in SIZES:
                for chosen in (None, "herb-garden"):
                    for board in (False, True):
                        view, _ = front([(task, "herb-garden")], chosen=chosen)
                        view.board = board
                        with self.subTest(kind=task.kind, columns=columns, rows=rows, chosen=chosen, board=board):
                            page = " ".join(crowds.texts(crowds.drawn(view, columns, rows)))
                            self.assertEqual([word for word in secrets if word not in page], [])
                            public = " ".join(crowds.texts(crowds.drawn(cockpit_press.public(view), columns, rows)))
                            self.assertEqual([word for word in secrets if word in public], [])
                            self.assertIn("herb-garden", public)
                            self.assertEqual(front_task.meant(view), task)


class TheRedBox(unittest.TestCase):
    def test_it_shows_the_whole_question_the_reason_and_each_option_with_its_number(self):
        for columns, rows in SIZES:
            for board in (False, True):
                for group in (Group.IDLE, Group.WORKING):
                    for count, waiting in ((0, 0), (3, 0), (3, 2), (10, 1)):
                        view, _ = front([(QUESTION, "herb-garden")], count, waiting, group)
                        view.board = board
                        text = said(box(view, columns, rows)[0])
                        with self.subTest(columns=columns, rows=rows, board=board, group=group, count=count, waiting=waiting):
                            self.assertIn(WORDS, text)
                            self.assertIn(f"Why: {WHY}", text)
                            self.assertIn(f"1 {OPTIONS[0]} 2 {OPTIONS[1]} recommended", text)
                            self.assertIn("asks you 3 minutes", text)
                            self.assertNotIn("more line", text)

    def test_the_words_count_a_session_and_its_question_once(self):
        other = replace(QUESTION, text="Which pond?", number=2)
        for given, words, large in (([QUESTION], "herb-garden asks you", "1 WAITING"), ([QUESTION, other], "herb-garden asks you, 1 task for you", "2 WAITING"), ([QUESTION, TO_DO], "herb-garden asks you, 1 task for you", "2 WAITING")):
            view, _ = front([(task, "herb-garden") for task in given], 0)
            with self.subTest(given=len(given), words=words):
                self.assertEqual(signs.words(view), words)
                self.assertEqual(signs.large(view, letters.width(large, 1))[0], large)
        view, _ = front([(QUESTION, "herb-garden")], 0, group=Group.WAITING, text="Shall I dig the pond now?")
        self.assertEqual(signs.words(view), "herb-garden asks you, 1 task for you")
        view, _ = front([(TO_DO, "herb-garden")], 0)
        self.assertTrue(signs.words(view).startswith("1 task for you"), signs.words(view))

    def test_the_first_hint_answers_here_and_the_last_one_opens_the_session(self):
        for columns, rows in SIZES:
            for waiting in (0, 2):
                view, made = front([(QUESTION, "herb-garden")], 3, waiting)
                lines, shown = box(view, columns, rows)
                number = made["herb-garden"].number
                keys = next(line for line in lines if "[f]" in line)
                with self.subTest(columns=columns, rows=rows, waiting=waiting):
                    self.assertEqual(re.findall(r"\[(?!\d)[^]]+\] [a-z ]+", keys)[0].strip(), "[f] answer here")
                    self.assertTrue(said([keys]).endswith(f"[Enter] open {number}"), keys)
                    self.assertNotIn("to answer", said(shown))
                    self.assertIn("[f] answer here", shown[-1])
                    self.assertNotIn("[Tab] answer here", shown[-1])

    def test_what_does_not_fit_is_counted_in_words(self):
        long = Task(DECIDE, "Which bed? " + "It has a wall and a gate. " * 7, "The soil is dry and the frost comes. " * 5, (), tuple(f"{name} " + "with the long hose and the short one " * 5 for name in ("North", "South", "East", "West")), 1, opened_at=ASKED)
        for columns, rows in ((80, 18), (80, 22), (80, 24), (100, 34)):
            view, _ = front([(long, "herb-garden")])
            lines, _ = box(view, columns, rows)
            width = columns - 5
            whole = front_task.content(long, width, 99)
            told = [line for line in lines if "more line" in line]
            with self.subTest(columns=columns, rows=rows):
                self.assertEqual(len(told), 1)
                left = int(re.search(r"(\d+) more lines?", told[0])[1])
                self.assertEqual(left + len(lines) - 4 - (rows >= 34), len(whole))
                self.assertNotIn("…", said(lines[2:-1]))
        self.assertEqual("".join(text for text, _ in front_task.content(QUESTION, 200, 2)[-1]), "3 more lines")
        self.assertEqual("".join(text for text, _ in front_task.content(TO_DO, 200, 3)[-1]), "2 more lines")
        self.assertEqual("".join(text for text, _ in front_task.content(replace(QUESTION, options=OPTIONS[:1] * 2), 60, 5)[-1]), "2 more lines of the reason")

    def test_a_kept_task_shows_its_note_and_its_record_or_counts_them(self):
        note, record = "The herbs came, the trees did not.", "garden-4k2"
        for task in (QUESTION, TO_DO):
            kept = replace(task, kept=note, record=record)
            view, _ = front([(kept, "herb-garden")])
            for columns, rows in ((100, 40), (120, 40), (160, 45)):
                with self.subTest(kind=task.kind, columns=columns, rows=rows):
                    text = said(box(view, columns, rows)[0])
                    self.assertIn(f"Why: {task.why} Still open: {note} Record {record}", text)
                    self.assertNotIn("more line", text)
            whole = front_task.content(kept, 60, 99)
            self.assertEqual(len(whole), len(front_task.content(task, 60, 99)) + 2)
            for most in range(1, len(whole)):
                *lines, last = ["".join(text for text, _ in line) for line in front_task.content(kept, 60, most)]
                with self.subTest(kind=task.kind, most=most):
                    left = int(re.match(r"(\d+) more lines?$", last)[1])
                    self.assertEqual(left + sum(bool(line) for line in lines), len(whole))

    def test_a_task_to_do_shows_its_text_and_its_exact_commands(self):
        for columns, rows in SIZES:
            view, _ = front([(TO_DO, "herb-garden")])
            lines, _ = box(view, columns, rows)
            inner = [line[line.index("┃") + 3 :].rstrip("┃ ").rstrip() for line in lines if "┃" in line]
            first = next(place for place, line in enumerate(inner) if line.startswith("$ pump start"))
            with self.subTest(columns=columns, rows=rows):
                self.assertIn("Turn the water on", said(lines))
                self.assertIn("The pump has no key.", said(lines))
                self.assertIn("[f] answer here", said(lines))
                self.assertIn("$ pump  status", inner)
                self.assertIn("has a task for you 3 minutes", said(lines))
                joined = "".join(line[2:] for line in inner[first : inner.index("$ pump  status")])
                self.assertEqual(joined.replace(" ", ""), COMMANDS[0].replace(" ", ""))

    def test_an_open_answer_has_no_options_and_the_same_first_key(self):
        view, _ = front([(Task(ANSWER, "What is the name of the new bed?", opened_at=ASKED), "herb-garden")])
        text = said(box(view, 80, 24)[0])
        self.assertIn("What is the name of the new bed?", text)
        self.assertIn("[f] answer here", text)
        self.assertNotIn("Why:", text)

    def test_a_prompt_of_the_tool_itself_keeps_its_own_line(self):
        prompt = {"id": "p1", "command": "rm seeds.txt", "tool": "Bash", "answer": True}
        for changes in ({"group": Group.WAITING, "prompts": (prompt,)}, {"group": Group.WAITING, "text": "Shall I dig the pond now?"}):
            view, _ = front([(QUESTION, "herb-garden")], **changes)
            with self.subTest(changes=changes):
                self.assertIsNone(front_task.focus(view))
                self.assertNotIn(OPTIONS[0], said(box(view, 80, 24)[0]))
                self.assertIn("[f] answer 1 question", crowds.texts(crowds.drawn(view, 100, 24))[-1])
                for columns, rows in SIZES:
                    for board in (False, True):
                        view.board = board
                        self.assertNotIn(f"[f] {front_task.HERE}", " ".join(crowds.texts(crowds.drawn(view, columns, rows))))
                        self.assertNotIn(f"[f] {front_task.HERE}", " ".join(line.text for line in listed(view, columns, rows)))

    def test_a_task_to_do_never_hides_a_session_that_waits(self):
        view, _ = front([(TO_DO, "herb-garden")], 3, 1)
        self.assertIsNone(front_task.focus(view))
        self.assertIn("[Enter] open", said(box(view, 80, 24)[0]))

    def test_the_other_waiting_sessions_stay_in_the_box_or_are_counted(self):
        for columns, rows in SIZES:
            view, made = front([(QUESTION, "herb-garden")], 9, 6)
            _, shown = box(view, columns, rows)
            text = " ".join(shown)
            numbers = {row.number for row in made.values() if row.waits}
            also = re.search(r"also ([\d ]+)", text)
            named = {int(found) for found in re.findall(r"! +(\d+) ", text)} | {int(found) for found in (also[1].split() if also else [])}
            with self.subTest(columns=columns, rows=rows):
                self.assertLessEqual(numbers - {made["herb-garden"].number}, named)

    def test_a_click_on_the_question_selects_its_session_and_answers_nothing(self):
        for columns, rows in SIZES:
            view, made = front([(QUESTION, "herb-garden")])
            screen = crowds.drawn(view, columns, rows)
            line = next(line for line in screen.lines if OPTIONS[0] in line.text)
            with self.subTest(columns=columns, rows=rows):
                self.assertEqual({number for _, _, number in line.places}, {made["herb-garden"].number})

    def test_a_session_that_runs_no_more_still_shows_its_question(self):
        for columns, rows in SIZES:
            view, _ = front([(QUESTION, "old-orchard")])
            text = said(box(view, columns, rows)[0])
            with self.subTest(columns=columns, rows=rows):
                self.assertIn(WORDS, text)
                self.assertIn("old-orchard", text)
                self.assertIn("[f] answer here", text)
                self.assertNotIn("[Enter]", text)

    def test_an_opened_page_and_a_question_of_steer_it_take_no_place_from_each_other(self):
        view, _ = front([(TO_DO, "herb-garden")])
        view.asks = "May STEER-IT read the last answers?"
        self.assertIsNone(front_task.focus(view))
        view.asks = ""
        view.over = ("goals",)
        self.assertNotEqual(front_task.key(view)[1], front_task.HERE)
        self.assertIsNone(front_task.meant(view))


class TheKeyOfTheAnswer(unittest.TestCase):
    def setUp(self):
        self.second = Task(DECIDE, "Which pond?", options=("Left", "Right"), key="claude-second", number=1, opened_at=ASKED)
        self.first = Task(DECIDE, "Which bed?", options=("North", "South"), key="claude-first", number=1, opened_at=ASKED)

    def test_it_means_the_question_that_the_box_shows_also_with_several(self):
        tasks = [(self.first, "herb-garden"), (self.second, "rose-garden"), (TO_DO, "rose-garden")]
        for chosen, meant in (("herb-garden", self.first), ("rose-garden", self.second)):
            for columns, rows in SIZES:
                view, _ = front(tasks, 2, 0, names=("herb-garden", "rose-garden"), chosen=chosen)
                text = said(box(view, columns, rows)[0])
                with self.subTest(chosen=chosen, columns=columns, rows=rows):
                    self.assertIs(front_task.meant(view), meant)
                    self.assertIn(meant.text, text)
                    self.assertIn(f"question {1 + (meant is self.second)} of 2", text)

    def test_a_selected_session_with_a_task_opens_it_when_the_box_shows_no_question(self):
        view, _ = front([(self.first, "herb-garden"), (TO_DO, "rose-garden")], 3, 1, Group.WAITING, names=("herb-garden", "rose-garden"), text="Shall I dig?", chosen="rose-garden")
        self.assertIsNone(front_task.focus(view))
        self.assertIs(front_task.meant(view), TO_DO)
        view.choose(next(row.number for row in view.rows if row.session.name == "fix-login"))
        self.assertIsNone(front_task.meant(view))

    def test_the_page_opens_on_exactly_this_question(self):
        tasks = person_page.Tasks()
        tasks.asked = [self.first, self.second]
        with mock.patch.object(tasks, "refresh"):
            view, _ = front([(self.first, "herb-garden"), (self.second, "rose-garden")], 2, 0, names=("herb-garden", "rose-garden"), chosen="rose-garden")
            tasks.turn(view, front_task.meant(view))
        self.assertEqual((tasks._stands, tasks.task), (person_page.PAGE, self.second))


class OneSource(unittest.TestCase):
    def test_the_line_for_you_names_the_key_as_the_box_does(self):
        for task in (QUESTION, TO_DO):
            view, _ = front([(task, "herb-garden")])
            for columns, rows in ((40, 12), *SIZES):
                with self.subTest(kind=task.kind, columns=columns, rows=rows):
                    head = listed(view, columns, rows)[0]
                    self.assertTrue(head.text.rstrip().endswith("[f] answer here"), head.text)
                    start, stop, pressed = head.keys[0]
                    self.assertEqual((head.text[start:stop], pressed), ("[f] answer here", "f"))

    def test_the_small_line_for_you_names_the_task_that_its_key_opens(self):
        first, second = replace(QUESTION, text="Which pond?", number=1), replace(QUESTION, text="Which gate?", number=2)
        to_do = replace(TO_DO, number=3)
        given = [(first, "herb-garden"), (second, "tree-garden"), (to_do, "herb-garden")]
        cases = ((given, "tree-garden", second), (given, "herb-garden", first), ([given[2], given[1]], None, second), ([given[2], (replace(TO_DO, text="Close the gate"), "tree-garden")], "tree-garden", None))
        for tasks, chosen, wanted in cases:
            view, _ = front(tasks, chosen=chosen, names=("herb-garden", "tree-garden"))
            opened = front_task.meant(view)
            with self.subTest(chosen=chosen, wanted=wanted):
                if wanted:
                    self.assertEqual(opened, wanted)
                self.assertIn(opened.text[:10], listed(view, 80, 24)[0].text)
        view.over = ("tasks",)
        self.assertIn(tasks[0][0].text[:10], listed(view, 80, 24)[0].text)

    def test_the_answer_page_never_gives_a_key_two_meanings(self):
        for count, waiting, chosen in ((1, 0, None), (1, 0, "herb-garden"), (3, 2, None), (3, 2, "herb-garden"), (9, 6, "herb-garden")):
            for columns, rows in ((60, 20), *SIZES):
                view, rows_of = front([(QUESTION, "herb-garden")], count, waiting, chosen=chosen)
                hosted = Way("a tab", "press F12", hosted=True)
                tasks = person_page.Tasks()
                tasks.asked = [QUESTION]
                with mock.patch.object(tasks, "refresh"), mock.patch.object(view, "way_of", return_value=hosted):
                    before = " ".join(crowds.texts(crowds.drawn(view, columns, rows)))
                    tasks.turn(view, QUESTION)
                    view.over = ("tasks",)
                    crowds.drawn(view, columns, rows, opened=tasks.opened(view, crowds.NOW))
                    drawn = crowds.texts(scene.draw(view, [], crowds.NOW, columns, rows, watch._bottom(tasks.bar(view), columns), opened=tasks.opened(view, crowds.NOW)))
                with self.subTest(count=count, waiting=waiting, chosen=chosen, columns=columns, rows=rows):
                    if columns >= 80:
                        self.assertIn("[Enter] open", before)
                    text = "\n".join(drawn)
                    self.assertIn(WORDS.split(",")[0], text)
                    self.assertLessEqual(text.count("[Enter]"), 1, text)
                    self.assertNotIn("[Enter] open", text)
                    self.assertNotRegex(text, r"\[(\d+|w|number)\] (choose|next)")
    def test_the_last_line_says_the_same_words_and_a_page_of_goals_its_own(self):
        view = View()
        self.assertNotIn(("f", front_task.HERE), team.keys(view))
        view, _ = front([(QUESTION, "herb-garden")])
        self.assertIn(("f", front_task.HERE), team.keys(view))
        self.assertNotIn(("f", front_task.HERE), team.keys(view, True))


if __name__ == "__main__":
    unittest.main()
