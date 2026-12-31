import os
import tempfile
import unittest
from itertools import product
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from steer_it import cockpit, goal_form, goal_page, goal_yes, goals, needs, openings, scene, start_panel, watch
from tests import test_team as crowds

TODAY = date.today().isoformat()
FARM, HAY, SHOP, WELL = "0123456789ab", "123456789abc", "23456789abcd", "3456789abcde"
DOWN, LEFT, RIGHT = cockpit.DOWN[0], start_panel.LEFT[0], start_panel.RIGHT[0]


def event(name, title, action=goals.STARTS, **fields):
    given = {"text": f"{title}, and all can see it", "since": "2026-12-01", "id": goals.new_yes(), "at": "2026-12-01T10:00:00Z", **fields}
    return goals.checked(goals.Event(action=action, goal=name, title=title, **given))


def history(*events):
    named = {}
    for one in events:
        named.setdefault(one.goal, []).insert(0, one)
    return goals.History(tuple(goals.Goal(name, (found[0],), tuple(found)) for name, found in named.items()))


START = event(FARM, "The farm feeds the town", next="Open the shop", records=("farm-1", "farm-2"))
PART = event(HAY, "The barn holds hay", parent=FARM)
TRADE = event(SHOP, "People buy fruit", project="shop")
WATER = event(WELL, "The well has water")
DONE = replace(WATER, action=goals.REACHES, id=goals.new_yes(), previous=WATER.id, reason="The pump runs", at="2026-12-20T10:00:00Z")
HISTORY = history(START, PART, TRADE, WATER, DONE)


class Cockpit(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.root = base / "farm"
        (self.root / needs.LEDGER).mkdir(parents=True)
        person = {name: value for name, value in os.environ.items() if name not in goal_yes.MARKERS}
        patch = mock.patch.dict(os.environ, {**person, "XDG_STATE_HOME": str(base / "state")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.notes = mock.patch.object(goal_yes.goals, "notes", return_value=[])
        self.notes.start()
        self.addCleanup(self.notes.stop)
        self.clock = 100.0
        time = mock.patch.object(watch.time, "monotonic", side_effect=lambda: self.clock)
        time.start()
        self.addCleanup(time.stop)
        self.starter = watch.Starter(self.root)
        self.starter.workspace = self.root
        self.goals = openings.Goals()
        self.looks(HISTORY)

    def looks(self, found, why="", waits=()):
        self.found = goal_page.Found(found, why, waits)
        self.goals.found, self.goals.rows = self.found, goal_page.rows(found, "farm", ("farm", "shop", "barn"))

    def edit(self, key, title=""):
        rows = self.goals.rows
        self.goals.place = next(number for number, row in enumerate(rows) if (row.goal.now.title if row.goal else "") == title)
        self.starter.form = None
        self.starter.edit(key, self.goals)
        return self.starter.form

    def press(self, *keys):
        for key in keys:
            self.starter.press(key, [])

    def write(self, **texts):
        for name, text in texts.items():
            wanted = getattr(goal_form, name.upper())
            while self.form.fields[self.form.focus].name != wanted:
                self.press("\t")
            self.press(start_panel.CLEAR)
            self.press(*watch.Pasting().grouped([start_panel.PASTED, *text, start_panel.PASTE_END]))

    @property
    def form(self):
        return self.starter.form

    def picture(self, columns=80, rows=24, sessions=6):
        view = crowds.view_of(crowds.crowd(sessions))
        lines = scene.draw(view, [], crowds.NOW, columns, rows, [cockpit.Line("")], crowds.feed_of(view), opened=self.form.opened()).lines
        texts = [line.text for line in lines]
        self.assertLessEqual(max(map(cockpit.width_of, texts)), columns)
        return "\n".join(texts)

    def said(self, *size):
        return " ".join(self.picture(*size).replace("│", " ").split())

    def yes(self):
        self.picture()
        self.starter.seen()
        self.clock += 1
        self.press("y")

    def stored(self):
        return [one for kept in goal_yes.waiting(self.root) for one in kept.events]


class Writing(Cockpit):
    def test_a_new_goal_is_stored_with_one_yes_after_the_question_showed_it(self):
        self.edit("a", START.title)
        self.write(title="The mill grinds", text="Flour for a year\nand bread", next="Buy a stone", tasks="farm-3, farm-4 farm-3", since="2026-12-02")
        self.assertFalse(self.starter.needs_yes)
        self.press("\r")
        self.assertTrue(self.starter.needs_yes)
        self.assertRegex(self.said(), "lines 1 to 7 of 8. Press ↓ to read on New goal.*Store this goal\\?")
        self.assertRegex(self.said(160, 48), "New goal. It belongs to: a part of The farm feeds the town.*The mill grinds.*Flour for a year.*Next milestone: Buy a stone.*Named tasks: farm-3, farm-4.*Runs since: 2026-12-02.*Store this goal\\?")
        self.starter.seen()
        pressed = self.clock + watch.SEEN_FOR / 2
        self.clock += 60
        with mock.patch.object(self.starter, "pressed_at", return_value=pressed):
            self.press("y")
        self.assertEqual(self.stored(), [])
        self.yes()
        self.assertIsNone(self.form)
        self.assertIn("the goal is added", self.starter.told)
        self.assertTrue(self.goals.again)
        (new,) = self.stored()
        self.assertEqual((new.action, new.title, new.text, new.next, new.records, new.since, new.parent, new.project, new.by), (goals.STARTS, "The mill grinds", "Flour for a year\nand bread", "Buy a stone", ("farm-3", "farm-4"), "2026-12-02", FARM, "", "cockpit"))

    def test_a_new_goal_belongs_to_the_row_that_is_chosen(self):
        for title, shown in ((START.title, f"a part of {START.title}"), (PART.title, f"a part of {START.title}"), (TRADE.title, "the project shop"), (WATER.title, "the workspace farm")):
            with self.subTest(title=title):
                self.assertEqual(self.edit("a", title).fields[0].shown, shown)
        self.looks(goals.History())
        self.assertEqual(self.edit("a").fields[0].shown, "the workspace farm")

    def test_the_old_and_the_new_text_stand_in_the_question_of_a_change(self):
        self.edit("c", START.title)
        self.write(text="The farm feeds two towns", reason="A second town asked")
        self.press("\r")
        for size in ((80, 24), (160, 48)):
            with self.subTest(size=size):
                self.assertRegex(self.said(*size), "before: The farm feeds the town, and all can see it.*after: The farm feeds two towns.*Reason: A second town asked.*Store this change\\?")
        self.yes()
        (new,) = self.stored()
        self.assertEqual((new.action, new.goal, new.previous, new.text, new.title, new.records, new.reason), (goals.CHANGES, FARM, START.id, "The farm feeds two towns", START.title, START.records, "A second town asked"))

    def test_a_goal_ends_as_reached_or_as_stopped_and_its_parts_stay(self):
        for presses, action in ((0, goals.REACHES), (1, goals.STOPS)):
            with self.subTest(action=action), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / action)}):
                self.edit("x", START.title)
                for _ in range(presses):
                    self.press(RIGHT)
                self.write(reason="The town is full")
                self.press("\r")
                self.assertRegex(self.said(), f"State before: running.*State after: {goals.STATES[action]}.*1 part of it still runs.*End this goal\\?")
                self.yes()
                self.assertEqual([(one.action, one.goal, one.reason) for one in self.stored()], [(action, FARM, "The town is full")])

    def test_a_goal_that_ended_runs_again_after_a_change(self):
        self.edit("c", WATER.title)
        self.write(reason="The well is dry again")
        self.press("\r")
        self.assertRegex(self.said(), "State before: reached.*State after: running")
        self.yes()
        self.assertEqual([(one.action, one.previous) for one in self.stored()], [(goals.CHANGES, DONE.id)])

    def test_one_of_two_versions_is_chosen_and_names_the_other(self):
        first, second = (replace(START, action=goals.CHANGES, id=goals.new_yes(), previous=START.id, text=text, reason="r", at=f"2026-12-1{number}T10:00:00Z") for number, text in enumerate(("Feed one town", "Feed ten towns")))
        self.looks(goals.History((goals.Goal(FARM, (second, first), (second, first, START)),)))
        self.edit("c", START.title)
        self.assertIn("Feed ten towns", self.said())
        self.press(RIGHT)
        self.assertIn("Feed one town", self.said())
        self.write(reason="One is enough")
        self.press("\r")
        self.assertRegex(self.said(), "This version stays.*Feed one town.*Keep this version\\?")
        self.yes()
        (new,) = self.stored()
        self.assertEqual((new.text, {new.previous, *new.settles}), ("Feed one town", {first.id, second.id}))


class Refusing(Cockpit):
    def refused(self, key, title=""):
        self.assertIsNone(self.edit(key, title))
        return self.starter.told

    def test_a_key_that_can_do_nothing_here_says_why_and_opens_no_form(self):
        self.assertIn("no goal is set here. Press a to add one", self.refused("c"))
        self.assertIn("reached already. Press c to change it", self.refused("x", WATER.title))
        self.looks(HISTORY, why="the store is away")
        self.assertIn(goal_page.NOT_READ_AGAIN, self.refused("a"))
        self.looks(None)
        self.assertIn(goal_page.READING, self.refused("a"))
        self.looks(HISTORY)
        (self.root / needs.LEDGER).rmdir()
        self.assertIn("the task store of the workspace was not found", self.refused("a"))
        with mock.patch.dict(os.environ, {goal_yes.MARKERS[0]: "1"}):
            self.assertEqual(goal_form.ONLY_A_PERSON, self.refused("a"))

    def test_the_form_names_what_is_missing_or_wrong_and_asks_nothing(self):
        later = (date.today() + timedelta(days=1)).isoformat()
        good = {"title": "The mill grinds", "text": "Flour", "tasks": "", "since": TODAY}
        for wrong, said in (
            ({"title": " "}, "Write a title"),
            ({"text": ""}, "Write the goal"),
            ({"since": "soon"}, "write a day such as 2026-01-31"),
            ({"since": later}, "has not come yet"),
            ({"tasks": "farm 3"}, "'farm' is no task id"),
            ({"tasks": " ".join(f"farm-{number}" for number in range(goals.MOST_RECORDS + 1))}, f"at most {goals.MOST_RECORDS} fit"),
            ({"text": "see /home/lime/notes.txt"}, "holds a path of this computer or a secret"),
        ):
            with self.subTest(wrong=wrong):
                self.edit("a")
                self.write(**{**good, **wrong})
                self.press("\r")
                self.assertFalse(self.form.asks)
                self.assertIn(said, self.said())
        self.edit("c", START.title)
        self.press("\r")
        self.assertIn("Write why", self.said())
        self.write(reason="No reason")
        self.press("\r")
        self.assertIn("Nothing is changed yet", self.said())
        self.assertEqual(self.stored(), [])

    def test_a_second_running_goal_with_the_same_title_at_the_same_place_is_refused(self):
        self.edit("a", START.title)
        self.write(title=PART.title, text="Hay")
        self.press("\r")
        self.assertIn("runs here already", self.said())

    def test_a_goal_that_changed_while_the_form_was_open_is_not_stored(self):
        self.edit("c", START.title)
        self.write(text="The farm feeds two towns", reason="A second town asked")
        newer = replace(START, action=goals.CHANGES, id=goals.new_yes(), previous=START.id, text="Other", reason="Other", at="2026-12-21T10:00:00Z")
        self.press("\r")
        self.assertTrue(self.form.asks)
        self.form.sees(history(START, newer))
        self.yes()
        self.assertIn("this goal was changed in the meantime", self.said())
        self.assertEqual(self.stored(), [])

    def test_a_second_yes_before_the_first_one_is_shown_makes_no_second_version(self):
        self.edit("c", START.title)
        self.write(title="The farm feeds two towns", reason="It grows")
        self.press("\r")
        self.yes()
        self.edit("c", START.title)
        self.write(title="The farm feeds ten towns", reason="It grows")
        self.press("\r")
        self.assertIn("this goal was changed in the meantime", self.said())
        self.yes()
        self.assertEqual([one.title for one in self.stored()], ["The farm feeds two towns"])

    def test_the_choice_between_two_versions_names_the_state_of_each(self):
        reached, stopped = (replace(START, action=action, id=goals.new_yes(), previous=START.id, reason="r", at="2026-12-10T10:00:00Z") for action in (goals.REACHES, goals.STOPS))
        self.looks(goals.History((goals.Goal(FARM, (reached, stopped), (reached, stopped, START)),)))
        self.edit("c", START.title)
        self.assertIn(", reached, The farm", self.said())
        self.press(RIGHT)
        self.assertIn(", stopped, The farm", self.said())
        self.write(reason="It never worked")
        self.press("\r")
        self.assertRegex(self.said(), "This version stays.*State: stopped.*Keep this version\\?")

    def test_a_yes_counts_only_after_the_question_was_on_the_screen_for_a_moment(self):
        self.edit("x", START.title)
        self.write(reason="The town is full")
        self.press("\r")
        self.press("y")
        self.assertIn(goal_form.AGAIN[goal_form.YES], self.said())
        self.starter.seen()
        self.clock += watch.SEEN_FOR / 2
        self.press("y")
        self.assertEqual(self.stored(), [])
        self.clock += watch.SEEN_FOR
        self.press("y")
        self.assertEqual(len(self.stored()), 1)

    def test_a_full_disk_keeps_the_form_and_says_that_nothing_was_stored(self):
        self.edit("x", START.title)
        self.write(reason="The town is full")
        self.press("\r")
        with mock.patch.object(goal_yes, "keep", side_effect=OSError("No space left on device")):
            self.yes()
        self.assertIn("Nothing was stored: No space left on device", self.said())
        self.yes()
        self.assertEqual(len(self.stored()), 1)


class Leaving(Cockpit):
    def test_esc_asks_once_before_it_loses_a_text(self):
        self.edit("a")
        self.press("\x1b")
        self.assertIsNone(self.form)
        self.edit("a")
        self.write(title="The mill grinds")
        self.press("\x1b")
        self.assertIn(goal_form.WARNED, self.said())
        self.press("!")
        self.press("\x1b")
        self.assertIsNotNone(self.form)
        self.press("\x1b")
        self.assertIsNone(self.form)
        self.assertEqual(self.stored(), [])

    def test_esc_in_the_question_goes_back_to_the_text(self):
        self.edit("a")
        self.write(title="The mill grinds", text="Flour")
        self.press("\r")
        for key in ("\x1b", "n"):
            self.press(key)
            self.assertFalse(self.form.asks)
            self.assertIn("The mill grinds", self.said())
            self.press("\r")
            self.assertTrue(self.form.asks)

    def test_a_change_that_waits_for_the_store_can_be_discarded(self):
        for many in (1, 2):
            with self.subTest(many=many):
                kept = goal_yes.keep(self.root, [event(goals.new_goal(), f"Goal {number} of {many}") for number in range(many)])
                self.looks(goals.History(tuple(goals.Goal(one.goal, (one,), (one,)) for one in kept.shown())))
                self.assertIn("this goal is not stored yet", (self.edit("c", kept.events[0].title), self.starter.told)[1])
                self.edit("x", kept.events[0].title)
                self.assertRegex(self.said(), "This change is not in the task store yet" if many == 1 else "2 changes were confirmed with one yes.*Goal 0 of 2.*Goal 1 of 2")
                self.press("n")
                self.assertIsNone(self.form)
                self.assertEqual(len(self.stored()), many)
                self.edit("x", kept.events[0].title)
                self.yes()
                self.assertEqual((self.stored(), self.starter.told), ([], goal_form.TOLD[goal_form.DISCARD]))

    def test_a_question_that_went_off_the_screen_takes_no_yes_until_it_is_read_again(self):
        kept = goal_yes.keep(self.root, [event(goals.new_goal(), "The mill grinds")])
        self.looks(goals.History(tuple(goals.Goal(one.goal, (one,), (one,)) for one in kept.shown())))
        gone = {"hidden": self.starter.hide, "too small": lambda: (self.form.opened().fill(36, 2), self.starter.seen())}
        for name, goes in gone.items():
            with self.subTest(name):
                self.edit("x", "The mill grinds")
                self.picture()
                self.starter.seen()
                self.clock += 1
                goes()
                self.press("y")
                self.assertEqual(len(self.stored()), 1)
        self.yes()
        self.assertEqual(self.stored(), [])

    def test_only_the_field_of_the_goal_keeps_the_lines_of_a_pasted_text(self):
        self.edit("a", START.title)
        self.write(title="The mill\ngrinds", text="Flour\r\nand bread\r\rfor a year\x1b\u202e", next="Buy\na stone")
        self.press("\r")
        self.yes()
        self.assertEqual([(one.title, one.text, one.next) for one in self.stored()], [("The mill grinds", "Flour\nand bread\n\nfor a year", "Buy a stone")])

    def test_a_change_that_got_into_the_store_meanwhile_is_not_discarded(self):
        kept = goal_yes.keep(self.root, [event(goals.new_goal(), "The mill grinds")])
        self.looks(goals.History(tuple(goals.Goal(one.goal, (one,), (one,)) for one in kept.shown())))
        self.edit("x", "The mill grinds")
        goal_yes.discard(self.root, kept)
        self.yes()
        self.assertIn("Nothing was discarded: it is in the task store by now", self.said())


class Typing(Cockpit):
    def test_the_caret_moves_by_letter_line_and_end_and_a_letter_goes_where_it_stands(self):
        field = goal_form.Field(goal_form.TEXT, "one two three", 40)
        for key in (cockpit.HOME[0], RIGHT, "X", goal_form.DELETE):
            field.press(key)
        self.assertEqual(field.text, "oXe two three")
        field.press(cockpit.END[0])
        field.press(LEFT)
        field.press(start_panel.ERASE[0])
        self.assertEqual(field.text, "oXe two thre")
        self.assertEqual([field.text[start:end] for start, end in field.rows(6)], ["oXe ", "two ", "thre"])
        self.assertTrue(field.climb(-1, 6))
        self.assertEqual(field.at, 7)
        self.assertFalse(field.climb(-1, 6) and field.climb(-1, 6))

    def test_a_text_that_does_not_fit_is_not_cut_in_silence(self):
        self.edit("a")
        self.write(title="x" * 61)
        self.assertIn("at most 60 characters fit, so 1 are too many. Nothing was added", self.said())
        self.assertEqual(self.form.fields[1].text, "")

    def test_a_long_text_shows_the_line_of_the_caret_at_both_sizes(self):
        self.edit("a")
        self.write(title="The mill grinds", text=" ".join(f"word{number}" for number in range(200)))
        for size in ((80, 24), (160, 48), (80, 16)):
            with self.subTest(size=size):
                self.assertRegex(self.picture(*size), rf"word199{goal_form.CARET}")
        self.press(cockpit.HOME[0])
        self.assertIn(f"{goal_form.CARET}word0 ", self.picture())

    def test_a_long_question_says_which_lines_it_shows_and_scrolls_to_the_end(self):
        self.edit("a")
        self.write(title="The mill grinds", text=" ".join(f"word{number}" for number in range(200)))
        self.press("\r")
        self.assertRegex(self.said(), "lines 1 to \\d+ of \\d+. Press ↓ to read on.*Store this goal\\?")
        for _ in range(40):
            self.press(DOWN)
            self.picture()
        self.assertRegex(self.said(), "word199.*Runs since.*Store this goal\\?")
        self.assertNotIn(goal_form.MORE, self.said())

    def test_a_small_window_shows_every_key_that_changes_the_chosen_goal(self):
        offers = ([("a", "add"), ("c", "change"), ("x", "end")], [("a", "add"), ("c", "choose a version")], [("a", "add"), ("x", "discard")], [("a", "add")])
        for columns in (62, 72, 80, 109, 110, 160):
            for entered, back in ((False, "front page"), (False, "2 times to front page"), (True, "list of goals")):
                for offered, asked in product(offers, ("questions", "answer 2 questions", "12 tasks for you")):
                    with self.subTest(columns=columns, entered=entered, offered=offered, asked=asked):
                        (line,) = cockpit.key_lines(watch._goal_bar(back, entered, offered, ("f", asked), columns), columns, 1)
                        self.assertTrue(line.text.startswith(f" [Esc] {back} "))
                        for key, word in offered:
                            self.assertIn(f"[{key}] {word}", line.text)
                        if columns >= 80 and asked != "questions":
                            self.assertRegex(line.text, r"\[f\] (answer )?(2 questions|12 tasks)")
                        if columns >= (110 if asked != "questions" else 160):
                            self.assertIn(f"[f] {asked}", line.text)

    def test_the_keys_on_the_page_are_the_ones_that_work_on_the_chosen_goal(self):
        for title, shown in ((START.title, "acx"), (WATER.title, "ac"), ("", "a")):
            row = next((row for row in self.goals.rows if row.goal and row.goal.now.title == title), None)
            with self.subTest(title=title):
                self.assertEqual("".join(key for key, _ in goal_form.keys(row)), shown)
