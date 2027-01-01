import contextlib
import io
import json
import os
import subprocess
import sys
from datetime import timedelta
from unittest import mock

from steer_it import cli, codex, copilot, goal_yes, own_prompt, person_answer, person_box, person_give, question, seen
from steer_it.person_answer import CHOSEN, DONE, REMOVED, WORDS
from steer_it.person_box import ANSWER, CLOSED, DECIDE, DO, Task
from steer_it.session import SourceError
from tests.test_person_box import FIG, OTHER, THREAD, Store

ASKED = Task(DECIDE, "When does the restart run?", why="It ends each session", options=("Now", "After the release"), recommended=2)
COPILOT = "0199aaaa-bbbb-4ccc-8ddd-eeeeffff0003"


class Answers(Store):
    def setUp(self):
        super().setUp()
        self.now = seen.now()
        for patch in (mock.patch.dict(os.environ, dict.fromkeys(goal_yes.MARKERS, "")), mock.patch.object(seen, "now", side_effect=lambda: self.now), mock.patch.object(question, "find", side_effect=lambda: question.Asker(self.box))):
            patch.start()
            self.addCleanup(patch.stop)
        self.box = FIG

    def later(self, seconds=person_answer.CAN_TAKE_BACK):
        self.now += timedelta(seconds=seconds)

    def task(self, number=1):
        return next(task for task in person_box.tasks(self.box) if task.number == number)

    def ask(self, *words, code=0):
        said, wrong = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", said), mock.patch("sys.stderr", wrong), mock.patch.object(sys, "argv", ["steer", "ask", *words]):
            self.assertEqual(cli.main(), code, wrong.getvalue())
        return said.getvalue() + wrong.getvalue()


class Give(Answers):
    def test_each_kind_takes_only_the_answers_that_fit(self):
        for task, fits in ((ASKED, {(CHOSEN, 1, ""), (WORDS, None, "Next week"), (REMOVED, None, "")}), (Task(ANSWER, "Which name?"), {(WORDS, None, "plum"), (REMOVED, None, "")}), (Task(DO, "Restart it"), {(DONE, None, ""), (WORDS, None, "It fails"), (REMOVED, None, "")})):
            for how, option, text in ((CHOSEN, 1, ""), (CHOSEN, 3, ""), (CHOSEN, None, ""), (WORDS, None, "Next week"), (WORDS, None, "plum"), (WORDS, None, "It fails"), (WORDS, None, " "), (WORDS, None, "x" * 2001), (DONE, None, ""), (REMOVED, None, "")):
                asked = person_box.add(FIG, task)
                with self.subTest(kind=task.kind, how=how, option=option, text=text[:9]):
                    if (how, option, text) in fits or how == WORDS and 0 < len(text.strip()) <= 2000:
                        person_give.give(asked, how, option, text)
                        self.assertEqual(person_answer.unread(FIG)[-1][0].number, asked.number)
                    else:
                        self.assertRaises(SourceError, person_give.give, asked, how, option, text)
                        self.assertTrue(self.task(asked.number).is_open)
                        person_box.close(asked, CLOSED)

    def test_an_answer_that_looks_like_a_secret_is_refused(self):
        asked = person_box.add(FIG, Task(ANSWER, "Which name?"))
        with self.assertRaisesRegex(SourceError, "secret"):
            person_give.give(asked, WORDS, text="password=hunter2hunter2")
        self.assertTrue(self.task().is_open)

    def test_no_agent_gives_or_takes_back_an_answer(self):
        asked = person_box.add(FIG, ASKED)
        for marker in goal_yes.MARKERS:
            with self.subTest(marker), mock.patch.dict(os.environ, {marker: "1"}):
                self.assertRaisesRegex(SourceError, "only a person", person_give.give, asked, CHOSEN, 1)
                self.assertRaisesRegex(SourceError, "only a person", person_give.take_back, asked, person_answer.of(asked))
        self.assertEqual(list((self.root / FIG / person_box.GIVEN).iterdir()), [])

    def test_a_task_that_changed_after_the_person_saw_it_takes_no_answer(self):
        asked = person_box.add(FIG, ASKED)
        person_box.keep(asked, "Now it is about the other computer")
        self.assertRaisesRegex(SourceError, "changed", person_give.give, asked, CHOSEN, 1)
        person_box.close(self.task(), CLOSED)
        self.assertRaisesRegex(SourceError, "changed", person_give.give, self.task(), CHOSEN, 1)

    def test_a_second_answer_does_not_replace_the_first(self):
        asked = person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 1)
        self.assertRaises(SourceError, person_give.give, asked, CHOSEN, 2)
        self.assertEqual(person_answer.unread(FIG)[0][1].option, 1)

    def test_an_answered_task_no_longer_waits_and_the_session_cannot_close_it_before_it_reads(self):
        person_give.give(person_box.add(FIG, Task(ANSWER, "Which name?", record="ws-1")), WORDS, text="plum")
        self.assertEqual((question.lines(), question.open_by()), ([], {}))
        for words in (("--close", "1", "--note", "x"), ("--keep", "1", "--note", "x"), ("--withdraw", "ws-1")):
            with self.subTest(words):
                self.assertIn("steer ask --wait", self.ask(*words, code=1))
        self.ask("--question", "Which other name?", "--record", "ws-1")
        self.later()
        self.assertIn("Answer: plum", self.ask("--list"))

    def test_an_old_answer_is_removed_only_when_its_task_is_gone(self):
        first, second = (person_box.add(FIG, ASKED) for _ in range(2))
        for task in (first, second):
            person_give.give(task, CHOSEN, 1)
        for place in (given := self.root / FIG / person_box.GIVEN).iterdir():
            os.utime(place, (1, 1))
        (self.root / FIG / person_box.TASKS / "1.json").unlink()
        person_give.give(person_box.add(FIG, ASKED), CHOSEN, 1)
        self.assertEqual({place.name[:2] for place in given.iterdir()}, {"2-", "3-"})


    def test_the_command_does_not_load_the_code_that_gives_an_answer(self):
        code = "import sys\nfrom steer_it import question, codex, copilot, bring_wait\nprint('steer_it.person_give' in sys.modules)"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60, env={**os.environ, "PYTHONPATH": "src"})
        self.assertEqual(done.stdout, "False\n")


class Read(Answers):
    def test_the_answer_is_read_after_five_seconds_once_and_as_the_answer_of_the_person(self):
        person_give.give(person_box.add(FIG, ASKED), CHOSEN, 2)
        person_box.add(FIG, Task(DO, "Restart it"))
        self.later(4)
        self.assertEqual([(task["number"], task["closed"]) for task in json.loads(self.ask("--list", "--json"))["tasks"]], [(1, {}), (2, {})])
        self.assertNotIn("answered", self.ask("--list"))
        self.later(1)
        self.assertEqual(self.ask("--list"), "The person answered your task 1 in STEER-IT. Task: When does the restart run? Answer: option 2, After the release\n2  do: Restart it\n")
        self.assertEqual(self.ask("--list"), "2  do: Restart it\n")
        self.assertIn("closed already", self.ask("--close", "1", "--note", "x", code=1))

    def test_each_answer_has_its_words_and_the_json_has_the_whole_text(self):
        text = "word " * 300
        for task, how, said, words in ((Task(ANSWER, "A?"), WORDS, text, "Answer: word word"), (Task(DO, "B"), DONE, "", "Answer: done."), (Task(DO, "C"), REMOVED, "", "closed it without an answer")):
            with self.subTest(how):
                asked = person_box.add(FIG, task)
                person_give.give(asked, how, text=said)
                self.later()
                self.assertIn(words, question._answered(person_answer.told(*person_answer.unread(FIG)[0])))
                found = json.loads(self.ask("--list", "--json"))["tasks"]
                self.assertEqual([(one["closed"]["how"], one["closed"]["answer"], one["closed"]["text"]) for one in found], [("answered", how, said.strip())])
                self.assertEqual(self.task(asked.number).how, "answered")

    def test_the_json_says_how_to_confirm_an_answer_and_which_signs_are_the_same_answer(self):
        signs = "\u2801\u2802\u2803\u2804"
        for name, task, how, beside in (
            ("of another tool", ASKED, CHOSEN, "steer ask --close {number} --note"), ("written before", ASKED, CHOSEN, signs), ("done", Task(DO, "B"), DONE, ""), ("open", Task(DO, "C"), "", ""),
        ):
            with self.subTest(name), mock.patch.object(person_answer, "OWN_TOOL", "codex-" if name == "of another tool" else person_answer.OWN_TOOL):
                asked = person_box.add(FIG, task)
                if how:
                    answer = person_give.give(asked, how, 2 if how == CHOSEN else None, own=(1, 1) if name == "written before" else None)
                    self.later()
                if name == "written before":
                    person_give.begin_own(asked, answer, signs, own_prompt.of(asked, answer, signs))
                    person_give.leaves(asked, answer)
                [found] = [one for one in json.loads(self.ask("--list", "--json"))["tasks"] if one["number"] == asked.number]
                self.assertIn(beside.format(number=asked.number), found["beside"])
                self.assertEqual(bool(found["beside"]), bool(beside))

    def test_a_session_closes_its_task_that_the_person_marked_as_done_and_no_other_answer(self):
        for number, (task, how, said, closes) in enumerate(((Task(DO, "B"), DONE, "", True), (Task(DO, "C"), WORDS, "it fails", False), (Task(DO, "D"), REMOVED, "", False), (Task(ANSWER, "A?"), WORDS, "plum", False)), 1):
            with self.subTest(task.text):
                person_box.add(FIG, task)
                person_give.give(self.task(number), how, text=said)
                self.assertIn("Read the answer first", self.ask("--close", str(number), "--note", "said in the chat", code=1))
                self.later()
                told = self.ask("--close", str(number), "--note", "said in the chat", code=0 if closes else 1)
                self.assertIn("The person marked it as done" if closes else "Read the answer first", told)
                closed = dict(self.task(number).closed)
                self.assertEqual({name: closed.get(name) for name in ("how", "answer", "note")}, {"how": person_box.CLOSED, "answer": DONE, "note": "said in the chat"} if closes else {"how": None, "answer": None, "note": None})
                self.assertEqual(person_answer.is_read(self.task(number)), closes)
        self.assertIn("closed already", self.ask("--close", "1", "--note", "again", code=1))
        self.assertNotIn("task 1 ", self.ask("--list"))

    def test_a_print_that_fails_leaves_the_answer_unread(self):
        person_give.give(person_box.add(FIG, ASKED), CHOSEN, 2)
        self.later()
        with mock.patch.object(question, "_print", side_effect=OSError("gone")):
            self.ask("--list", code=1)
        self.assertIn("option 2", self.ask("--list"))

    def test_an_answer_that_was_read_cannot_be_taken_back(self):
        asked = person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 2)
        self.later()
        self.ask("--list")
        self.assertRaisesRegex(SourceError, "read this answer already", person_give.take_back, asked, person_answer.of(asked))

    def test_a_receipt_that_is_a_dead_link_counts_as_read(self):
        asked = person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 1)
        os.symlink("nowhere", person_box.root() / FIG / person_box.READ / asked.file)
        self.assertRaisesRegex(SourceError, "read this answer already", person_give.take_back, asked, person_answer.of(asked))

    def test_an_answer_that_was_taken_back_is_never_read_and_the_task_waits_again(self):
        asked = person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 2)
        self.later(60)
        person_give.take_back(asked, person_answer.of(asked))
        self.assertRaisesRegex(SourceError, "no answer", person_give.take_back, asked, person_answer.of(asked))
        self.assertNotIn("answered", self.ask("--list"))
        person_give.give(self.task(), CHOSEN, 1)
        self.later()
        self.assertIn("option 1", self.ask("--list"))

    def test_while_the_session_reads_nothing_is_given_or_taken_back(self):
        asked, other = person_box.add(FIG, ASKED), person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 2)
        self.later()
        with person_answer.reading(FIG) as found:
            self.assertEqual(len(found), 1)
            self.assertRaisesRegex(SourceError, "at this moment", person_give.take_back, asked, person_answer.of(asked))
            self.assertRaisesRegex(SourceError, "at this moment", person_give.give, other, CHOSEN, 1)
        self.assertRaisesRegex(SourceError, "already", person_give.take_back, asked, person_answer.of(asked))

    def test_a_task_that_is_opened_again_does_not_meet_its_old_answer(self):
        person_give.give(person_box.add(FIG, ASKED), CHOSEN, 2)
        self.later()
        self.ask("--list")
        for _ in range(2):
            self.ask("--keep", "1", "--note", "Still open")
            self.assertTrue(self.task().is_open)
            person_give.give(self.task(), CHOSEN, 1)
            self.later()
            self.assertIn("option 1", self.ask("--list"))

    def test_a_damaged_or_wrong_answer_file_is_never_an_answer(self):
        asked = person_box.add(FIG, ASKED)
        for damaged in ({}, {"how": DONE}, {"option": 3}, {"option": True}, {"text": 5}, {"at": "now"}, {"at": float("nan")}, {"at": 1e300}, {"at": -1}, {"how": []}):
            with self.subTest(damaged):
                place = self.root / FIG / person_box.GIVEN / asked.file
                place.write_text(json.dumps({"v": 1, "how": CHOSEN, "option": 1, "text": "Now", "at": 1.0, **damaged} if damaged else []))
                self.assertEqual(person_answer.unread(FIG), [])
                self.assertRegex(self.ask("--list"), "When does the restart run\\?(.|\n)*cannot be read. To ask again, run steer ask --keep 1 --note TEXT")
                place.unlink()

    def test_a_task_with_a_damaged_answer_can_be_asked_again_or_closed(self):
        for words, is_open in ((("--keep", "1", "--note", "Again"), True), (("--close", "2", "--note", "Not needed"), False)):
            asked = person_box.add(FIG, ASKED)
            (self.root / FIG / person_box.GIVEN / asked.file).write_text("{")
            self.ask(*words)
            self.assertEqual(next(task for task in person_box.tasks(FIG) if task.number == asked.number).is_open, is_open)
            self.assertNotIn("cannot be read", self.ask("--list"))

    def test_a_process_that_ends_while_it_reads_leaves_the_lock_free_and_the_answer_unread(self):
        asked = person_box.add(FIG, ASKED)
        person_give.give(asked, CHOSEN, 2)
        self.later()
        code = f"import os\nfrom steer_it import person_box\nwith person_box.hold({FIG!r}):\n    os._exit(0)"
        subprocess.run([sys.executable, "-c", code], check=True, timeout=30, env={**os.environ, "PYTHONPATH": "src"})
        person_give.take_back(asked, person_answer.of(asked))


class Wait(Answers):
    def wait(self, *steps):
        left = list(steps)

        def sleep(seconds):
            self.later(seconds)
            if left:
                left.pop(0)()

        with mock.patch.object(person_answer.time, "sleep", side_effect=sleep), mock.patch.object(person_answer.time, "monotonic", side_effect=lambda: self.now.timestamp()):
            return self.ask("--wait")

    def test_it_ends_with_the_answer_five_seconds_after_the_key(self):
        asked, began = person_box.add(FIG, ASKED), self.now
        self.assertIn("option 1, Now", self.wait(lambda: None, lambda: person_give.give(asked, CHOSEN, 1)))
        self.assertEqual((self.now - began).total_seconds(), 7)

    def test_a_second_answer_that_is_not_ready_yet_stays_an_open_task_in_the_output(self):
        first, second = person_box.add(FIG, ASKED), person_box.add(FIG, Task(ANSWER, "Which name?"))
        said = self.wait(lambda: person_give.give(first, CHOSEN, 1), lambda: None, lambda: None, lambda: person_give.give(second, WORDS, text="plum"))
        self.assertIn("option 1, Now", said)
        self.assertIn("2  answer: Which name?", said)
        self.assertNotIn("plum", said)
        self.assertIn("Answer: plum", self.wait())

    def test_an_answer_that_is_taken_back_in_time_does_not_end_it(self):
        asked = person_box.add(FIG, ASKED)
        said = self.wait(lambda: person_give.give(asked, CHOSEN, 1), lambda: person_give.take_back(asked, person_answer.of(asked)), lambda: person_give.give(asked, CHOSEN, 2))
        self.assertIn("option 2", said)
        self.assertNotIn("option 1,", said)

    def test_it_ends_at_once_without_a_task_and_after_an_hour_without_an_answer(self):
        began = self.now
        self.assertEqual(self.wait(), "No open task for the person.\n")
        self.assertEqual(self.now, began)
        person_box.add(FIG, ASKED)
        self.assertIn("run steer ask --wait again", self.wait())
        self.assertLessEqual(self.now - began, timedelta(minutes=61))


class Opened(Answers):
    def attach(self, tool, conversation):
        with contextlib.ExitStack() as kept:
            for place, name, value in (
                (codex, "_command", ["codex", "resume"]), (copilot, "_one", self.root / COPILOT), (copilot, "_processes", []),
                (copilot, "_hidden_from_copilot", ["copilot"]), (copilot.ask_box, "opened", (["copilot"], self.root)),
            ):
                kept.enter_context(mock.patch.object(place, name, return_value=value))
            ran = kept.enter_context(mock.patch.object({"codex": codex, "copilot": copilot}[tool], "run_as_itself"))
            codex.attach(conversation, None) if tool == "codex" else copilot.attach(conversation, None)
        return list(ran.call_args.args)

    def test_the_first_message_of_an_opened_session_names_the_answer_that_waits(self):
        for tool, conversation in (("codex", THREAD), ("copilot", COPILOT)):
            with self.subTest(tool):
                name = person_box.begin(tool, conversation).name
                person_box.holds(name, [conversation])
                asked = person_box.add(name, ASKED)
                self.assertFalse([word for word in self.attach(tool, conversation) if "steer ask" in word])
                person_give.give(asked, CHOSEN, 2)
                *_, last = self.attach(tool, conversation)
                self.assertIn("The person answered a task of this session", last)
                self.assertTrue(last.endswith("steer ask --wait"))
                self.assertNotIn("After the release", last)
                self.assertEqual(last.startswith("--interactive="), tool == "copilot")
        self.assertEqual(person_answer.notice("codex", OTHER), [])
