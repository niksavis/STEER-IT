import contextlib
import io
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from steer_it import goal_request, goal_start, goal_yes, goals
from steer_it.session import SourceError

from tests.test_goals import Case, Store, event, told

TODAY = date(2026, 12, 29)
FARM = """
[[goal]]
title = "Fruit all year"
goal = '''
The farm sells fruit in each month.
A visitor can pick it.
'''
since = 2026-12-01
next = "the first ten trees"
reason = "as agreed in the barn"

[[goal.part]]
title = "Trees"
goal = "Ten trees stand."
records = ["plum-4", "plum-4.2"]

[[goal]]
title = "Sell plums"
project = "shop"
goal = "The shop sells plums."
"""


class StartCase(Case):
    def setUp(self):
        super().setUp()
        (self.root / "shop" / ".git").mkdir(parents=True)
        self.store = Store()
        self.file = self.base / "farm.toml"
        self.answers = ["yes"]
        self.asked = []
        for target, name, value in (
            (goal_start.resolver, "workspace", lambda place: self.root),
            (goal_request, "terminal", lambda: True),
            (goal_request, "ask", self.answer),
            (goal_start, "ledger_write", lambda root: None),
            (goal_start.report, "_scanner", lambda: lambda text: None),
            (goals, "read", self.history),
            (goal_yes, "finish", self.finish),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def answer(self, question):
        self.asked.append(question)
        said = self.answers.pop(0)
        if isinstance(said, BaseException):
            raise said
        return said

    def history(self, root, kept=()):
        return goals.joined(self.store.notes, kept)

    def finish(self, root):
        return REAL_FINISH(root, lambda _: self.store)

    def run_it(self, text=FARM):
        self.file.write_text(text, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = goal_start.start(str(self.file))
        return code, out.getvalue(), err.getvalue()


REAL_FINISH = goal_yes.finish


class Start(StartCase):
    def test_one_yes_starts_each_goal_with_its_parts(self):
        code, out, err = self.run_it()
        self.assertEqual((code, err, len(self.asked)), (0, "", 1))
        found = goals.joined(self.store.notes)
        top = next(one for one in found.goals if one.now.title == "Fruit all year")
        self.assertEqual((top.state, top.now.since, top.now.by, top.now.reason), ("running", "2026-12-01", "terminal", "as agreed in the barn"))
        self.assertEqual([(one.now.title, one.now.records) for one in found.below(top.id)], [("Trees", ("plum-4", "plum-4.2"))])
        self.assertEqual([one.now.title for one in found.of("shop")], ["Sell plums"])
        self.assertEqual(goal_yes.waiting(self.root), [])

    def test_the_question_comes_after_the_whole_text(self):
        _, out, _ = self.run_it()
        for text in ("Goal of the workspace acme: Fruit all year", "The farm sells fruit in each month.", "A visitor can pick it.", "Next milestone: the first ten trees", "Part: Trees", "Named tasks: plum-4, plum-4.2", "Goal of shop: Sell plums", "Runs since: 2026-12-01"):
            self.assertIn(text, out)
        self.assertEqual(self.asked, ["Start these 3 goals? yes or no: "])

    def test_nothing_starts_without_a_yes(self):
        for said, code in (("no", 0), ("", 2), ("maybe", 2), (KeyboardInterrupt(), 2)):
            with self.subTest(said=repr(said)):
                self.answers = [said]
                self.assertEqual(self.run_it()[0], code)
                self.assertEqual((self.store.notes, goal_yes.waiting(self.root)), ([], []))

    def test_it_asks_nothing_in_an_agent_or_without_a_terminal(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            code, out, err = self.run_it()
        self.assertEqual((code, out, self.asked), (1, "", []))
        self.assertRegex(err, "only a person says yes.*Open a new terminal for it.*with ! in the chat of an agent does not count")
        with mock.patch.object(goal_request, "terminal", lambda: False):
            code, out, err = self.run_it()
        self.assertEqual((code, out, self.asked), (1, "", []))
        self.assertIn("needs a terminal", err)

    def test_a_store_that_is_away_keeps_the_yes(self):
        self.store.dies_after = 0
        code, out, _ = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("not in the task store yet: the store is away", out)
        self.assertEqual(len(goal_yes.waiting(self.root)[0].events), 3)
        self.store.dies_after = None
        self.assertEqual(self.finish(self.root), [])
        self.assertEqual(len(goals.joined(self.store.notes).goals), 3)

    def test_a_goal_that_runs_is_not_started_twice(self):
        self.assertEqual(self.run_it()[0], 0)
        self.answers = ["yes"]
        code, out, err = self.run_it()
        self.assertEqual((code, out, len(self.asked)), (1, "", 1))
        self.assertIn("'Fruit all year' runs already", err)

    def test_a_kept_yes_counts_as_running(self):
        self.store.dies_after = 0
        self.run_it()
        self.answers = ["yes"]
        self.assertEqual(self.run_it()[0], 1)
        self.assertEqual(len(goal_yes.waiting(self.root)), 1)

    def test_a_goal_that_another_terminal_started_during_the_question_is_not_started_twice(self):
        other = goals.note(event("Fruit all year"))
        with mock.patch.object(goal_request, "ask", lambda question: self.store.comment(self.store.create(), other) or "yes"):
            code, out, err = self.run_it()
        self.assertEqual((code, len(self.store.notes)), (1, 1))
        self.assertIn("'Fruit all year' runs already", err)
        self.assertNotIn("Started", out)

    def test_goals_that_cannot_be_read_start_nothing(self):
        def away(root, kept=()):
            raise SourceError("the store is away")
        with mock.patch.object(goals, "read", away):
            code, out, err = self.run_it()
        self.assertEqual((code, out, self.asked), (1, "", []))
        self.assertIn("the store is away", err)

    def test_an_ended_goal_can_start_again(self):
        self.run_it()
        found = goals.joined(self.store.notes)
        ended = [goals.changed(one, goals.STOPS, "winter", "terminal") for one in found.goals]
        self.store.records["acme-1"] += told(*ended)
        self.answers = ["yes"]
        self.assertEqual(self.run_it()[0], 0)
        self.assertEqual(sum(one.state == goals.RUNNING for one in goals.joined(self.store.notes).goals), 3)


class File(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "farm.toml"

    def read(self, text):
        self.file.write_text(text, encoding="utf-8")
        return goal_start.read(self.file, self.root, TODAY)

    def test_a_goal_without_a_day_runs_since_today(self):
        self.assertEqual([event.since for event in self.read('[[goal]]\ntitle = "A"\ngoal = "B"\n')], ["2026-12-29"])

    def test_a_wrong_file_names_what_is_wrong(self):
        good = '[[goal]]\ntitle = "A"\ngoal = "B"\n'
        for text, why in (
            ("", "[[goal]]"),
            ("goal = 3\n", "[[goal]]"),
            (good + "[other]\n", "nothing else"),
            ("[[goal]\n", "is no file of goals"),
            ('[[goal]]\ntitle = "A"\n', "needs a title and a goal"),
            ('[[goal]]\ntitle = " "\ngoal = "B"\n', "a title and a text"),
            (good + "colour = 1\n", "'colour'"),
            (good + "next = 1\n", "next is no text"),
            (good + 'records = "plum-4"\n', "a list of task ids"),
            (good + 'records = ["not an id"]\n', "is no task id"),
            (good + 'since = "2026-12-01"\n', "without quotes"),
            (good + "since = 2026-12-01T10:00:00Z\n", "without quotes"),
            (good + "since = 2026-12-30\n", "has not come yet"),
            (good + "part = 3\n", "[[goal.part]]"),
            (good + '[[goal.part]]\ntitle = "C"\ngoal = "D"\nproject = "shop"\n', "'project'"),
            (good + 'project = "nowhere"\n', "nowhere"),
        ):
            with self.subTest(text=text), self.assertRaises(SourceError) as raised:
                self.read(text)
            self.assertIn(why, str(raised.exception))

    def test_a_missing_file_is_named_without_its_folder(self):
        with self.assertRaises(SourceError) as raised:
            goal_start.read(self.root / "gone.toml", self.root, TODAY)
        self.assertIn("gone.toml cannot be read", str(raised.exception))
        self.assertNotIn(str(self.root), str(raised.exception))


if __name__ == "__main__":
    unittest.main()
