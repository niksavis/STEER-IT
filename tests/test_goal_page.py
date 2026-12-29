import re
import time
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from unittest import mock
from unittest.mock import patch

from steer_it import cockpit, goal_page, goal_yes, goals, needs, openings, scene, watch
from steer_it.progress import Progress, Tasks
from steer_it.session import Group, Session
from tests import test_team as crowds

NOW = datetime(2026, 12, 29, 12).timestamp()
TODAY = date(2026, 12, 29)
BIG, SMALL = (160, 40), (80, 18)


def event(name, title, action=goals.STARTS, day=1, **fields):
    return goals.Event(action=action, goal=name, title=title, text=fields.pop("text", f"{title} is done"), since=fields.pop("since", "2026-12-01"), id=fields.pop("id", f"{name}-{action}-{day}"), at=f"2026-12-{day:02}T10:00:00+00:00", writer=fields.pop("writer", "operator"), **fields)


def goal(*events, versions=None):
    return goals.Goal(events[0].goal, versions or events[:1], events)


def follow(before, action, day, **fields):
    return event(before.goal, fields.pop("title", before.title), action, day, previous=before.id, parent=before.parent, project=before.project, **fields)


START = event("farm", "The farm feeds the town", records=("farm-1",), next="Open the shop")
OLD = event("trees", "The trees give fruit", parent="farm", records=("farm-2",), text="Ten trees give fruit")
NEW = follow(OLD, goals.CHANGES, 20, text="Twenty trees give fruit", reason="The field is larger", by="terminal", proposed_by="lime", records=("farm-2",))
SHOP = event("shop", "People can buy fruit", project="shop", records=("shop-1",))
WELL = event("well", "The well has water")
DONE = follow(WELL, goals.REACHES, 22, reason="The pump runs", by="cockpit")
HISTORY = goals.History((goal(START), goal(NEW, OLD), goal(SHOP), goal(DONE, WELL)))
TASKS = Tasks({"farm-1": {"farm-1.1", "farm-1.2"}, "farm-2": {"farm-2.1"}}, {"farm-1": False, "farm-1.1": True, "farm-1.2": False, "farm-2": False, "farm-2.1": True, "shop-1": False})


def page_of(history=HISTORY, why="", waits=(), progress=None, today=None, names=("farm", "shop", "barn")):
    found = goal_page.Found(history, why, waits)
    return goal_page.Page(found, goal_page.rows(history, "farm", names), progress or Progress(is_read=True, tasks=TASKS), today or {})


class Screens(unittest.TestCase):
    def setUp(self):
        self.goals, self.view = openings.Goals(), cockpit.View()
        self.places = [("farm", None, [], [{"id": "farm-9", "title": "Rake the leaves"}]), ("shop", None, [], []), ("barn", None, [], [])]

    def lines(self, page, size=BIG):
        opened = self.goals.opened(page, self.places, self.view, NOW, "")
        lines = [line.text for line in opened.fill(*size)]
        self.assertLessEqual(len(lines), size[1])
        self.assertLessEqual(max(map(cockpit.width_of, lines)), size[0])
        return lines

    def shown(self, page, size=BIG):
        return "\n".join(self.lines(page, size))

    def test_the_page_shows_each_goal_with_state_start_and_closed_tasks(self):
        for size in (BIG, SMALL):
            self.goals = openings.Goals()
            shown = self.shown(page_of(), size)
            with self.subTest(size=size):
                self.assertRegex(shown, r"► The farm feeds the town +running +2 of 4 +1 Dec")
                self.assertRegex(shown, r"Next: Open the shop")
                self.assertRegex(shown, r"  The trees give fruit +changed 20 Dec +1 of 1 +1 Dec")
                self.assertRegex(shown, r"shop: People can buy fruit +running +0 of 1 +1 Dec")
                self.assertRegex(shown, r"barn: no goal set")
                self.assertRegex(shown, r"(?s)Reached and stopped.*The well has water +reached +- +22 Dec")

    def test_an_opened_goal_shows_each_change_with_the_earlier_text(self):
        for size in (BIG, SMALL):
            self.goals = openings.Goals()
            self.lines(page_of(), size)
            self.goals.press(cockpit.DOWN[0])
            self.goals.press("\r")
            shown = self.shown(page_of(), (size[0], 60))
            with self.subTest(size=size):
                self.assertRegex(shown, r"● running since 1 Dec 2026, 28 days, changed 1 time")
                self.assertRegex(shown, r"20 Dec 2026 \d\d:\d\d +changed by you, in a terminal, proposed by lime")
                self.assertIn("Reason: The field is larger", shown)
                self.assertRegex(shown, r"(?s)before: Ten trees give fruit.*after: Twenty trees give fruit.*1 Dec 2026 \d\d:\d\d +set by you")
                self.assertTrue(self.goals.leave())
                self.assertFalse(self.goals.leave())

    def test_goals_that_cannot_be_read_say_so_on_each_screen_at_each_place(self):
        parts = [goal(event(f"part{number}", f"Part {number}", parent="farm")) for number in range(12)]
        for reason in ("the store is away", f"the store is away{' because the network gives no answer' * 9} to the end"):
            page = page_of(goals.History((goal(event("farm", "The farm")), *parts)), why=reason)
            for size in (BIG, SMALL):
                self.goals = openings.Goals()
                for place in range(len(page.rows)):
                    with self.subTest(size=size, place=place, reason=reason):
                        lines = self.lines(page, size)
                        self.assertRegex(" ".join(line.split("│")[0].strip() for line in lines[:4]), "the goals cannot be read. Press Enter to read again +Reason: the store is away")
                        self.assertTrue(any("►" in line for line in lines))
                    self.goals.press(cockpit.DOWN[0])
                with self.subTest(size=size, reason=reason):
                    self.assertIn(f"the goals cannot be read. Press Enter to read again Reason: {reason}", " ".join(" ".join(self.opened(page, size)).split()))
            for size in (BIG, SMALL):
                for enters in (False, True):
                    self.goals = openings.Goals()
                    if enters:
                        self.goals.press("\r")
                    with self.subTest(size=size, enters=enters, reason=reason):
                        self.assertRegex(self.shown(page_of(None, reason), size), "the goals cannot be read. Press Enter to read again")

    def test_a_yes_shows_while_the_store_that_was_read_before_is_away(self):
        known, new = (event(goals.new_goal(), title, id=goals.new_yes()) for title in ("The farm", "The well"))
        kept = goal_yes.Kept("a", "2026-12-29T08:00:00Z", (new,))
        standing = watch.Standing()
        with mock.patch.object(needs, "workspace_of", return_value=Path("/none")), mock.patch.object(needs, "tracked", return_value=Path("/none")), mock.patch.object(goal_yes, "finish", side_effect=[[], [kept]]):
            with mock.patch.object(goals, "notes", side_effect=[[{"text": goals.note(known), "at": "2026-12-01T08:00:00Z", "writer": "operator"}], OSError("gone")]):
                standing._read()
                standing._read()
        self.assertEqual({one.now.title: bool(one.now.waits) for one in standing.result.history.goals}, {"The farm": False, "The well": True})
        self.assertEqual(standing.result.why, "gone")

    def test_a_store_that_is_gone_is_not_a_workspace_without_a_goal(self):
        known, new = (event(goals.new_goal(), title, id=goals.new_yes()) for title in ("The farm", "The well"))
        note, kept = {"text": goals.note(known), "at": "2026-12-01T08:00:00Z", "writer": "operator"}, goal_yes.Kept("a", "2026-12-29T08:00:00Z", (new,))
        for before, waiting, titles in (([note], [], ["The farm"]), ([], [kept], ["The well"]), ([note], [kept], ["The farm", "The well"]), ([], [], [])):
            standing = watch.Standing()
            with mock.patch.object(needs, "workspace_of", return_value=Path("/none")), mock.patch.object(needs, "tracked", side_effect=[Path("/none"), None]):
                with mock.patch.object(goal_yes, "finish", return_value=[]), mock.patch.object(goal_yes, "waiting", return_value=waiting), mock.patch.object(goals, "notes", return_value=before):
                    standing._read()
                    standing._read()
            with self.subTest(titles=titles):
                self.assertEqual(sorted(one.now.title for one in standing.result.history.goals), titles)
                self.assertEqual(standing.result.why, "the task store of the workspace was not found" if titles else "")

    def test_the_chosen_project_stays_chosen_when_the_goals_arrive(self):
        self.lines(page_of(None), BIG)
        self.goals.press(cockpit.DOWN[0])
        self.assertEqual(self.goals.rows[self.goals.place].place, "shop")
        self.lines(page_of(), BIG)
        self.assertEqual(self.goals.rows[self.goals.place].place, "shop")

    def opened(self, page, size, row=0):
        self.goals = openings.Goals()
        self.lines(page, size)
        for key in [*[cockpit.DOWN[0]] * row, "\r"]:
            self.goals.press(key)
        return self.lines(page, size)

    def test_goals_of_one_yes_keep_the_order_of_the_file(self):
        parts = [event(name, f"Part {name}", parent="farm") for name in ("wheat", "apples", "milk")]
        history = goals.joined([], [event("farm", "The farm feeds the town"), *parts])
        shown = self.shown(page_of(history))
        self.assertEqual(sorted(("wheat", "apples", "milk"), key=lambda name: shown.index(f"Part {name}")), ["wheat", "apples", "milk"])

    def test_projects_with_a_goal_stand_above_projects_without_one(self):
        shown = self.shown(page_of(names=("farm", "barn", "shop")))
        self.assertLess(shown.index("shop: People can buy fruit"), shown.index("barn: no goal set"))

    def test_the_paragraphs_of_a_goal_stay_apart(self):
        page = page_of(goals.History((goal(event("farm", "The farm", text="The town eats.\n\nThe well stays open.")),)))
        lines = [line.strip() for line in self.opened(page, SMALL)]
        at = lines.index("The town eats.")
        self.assertEqual(lines[at : at + 3], ["The town eats.", "", "The well stays open."])

    def test_the_line_count_hides_no_text_and_each_line_can_be_reached(self):
        words = [f"word{number:03}" for number in range(300)]
        page = page_of(goals.History((goal(event("farm", "The farm", text=" ".join(words))),)))
        for size in ((160, 12), SMALL):
            seen = [self.opened(page, size)]
            for _ in range(40):
                self.goals.press(cockpit.PAGE_DOWN)
                seen.append(self.lines(page, size))
            with self.subTest(size=size):
                self.assertEqual([word for word in words if word not in " ".join(line for lines in seen for line in lines)], [])
                self.assertRegex(seen[-1][0], r"^[ │]*lines \d+ to (\d+) of \1$")

    def test_each_named_task_has_its_state_and_title_and_open_ones_come_first(self):
        records = ("shop-2", "shop-3", "shop-9", "farm-1", "shop-1")
        states = {**TASKS.states, "shop-2": True, "shop-3": None}
        titles = {"shop-1": "Paint the sign", "shop-2": "Build the shop", "shop-3": "Sell ice", "farm-1": "Plant the field"}
        history = goals.History((goal(event("farm", "The farm", records=records)),))
        for is_whole, word in ((True, "not found"), (False, "not read")):
            page = page_of(history, progress=Progress(is_read=True, tasks=Tasks(TASKS.children, states, is_whole, titles)))
            shown = [line.strip() for line in self.opened(page, (160, 60))]
            at = shown.index("Tasks named for this goal, open ones first")
            with self.subTest(word):
                self.assertEqual(shown[at + 1 : at + 6], [
                    "open, 1 of 2 below it closed: Plant the field (farm-1)", "open: Paint the sign (shop-1)", "closed: Build the shop (shop-2)", "dropped: Sell ice (shop-3)", f"{word}: shop-9",
                ])

    def test_an_opened_goal_names_the_sessions_that_took_a_task_of_it(self):
        one = Session(Group.WORKING, "claude", "fig", "/farm", "", NOW - 180, id="fig-id")
        self.view.rows = [cockpit.Row(("claude", "fig-id"), 1, one, "farm", {}, [])]
        taken = lambda name, title, holder: {"id": name, "title": title, "holder": {"session": holder}}
        self.places = [
            ("farm", None, [taken("farm-1.2", "Water the field", "fig"), taken("farm-9", "Rake the leaves", "fig"), taken("farm-1.1", "Dig the field", "gone")], []),
            ("shop", None, [taken("shop-1", "Paint the sign", "fig-id")], []),
            ("barn", None, None, []),
        ]
        for size in ((160, 60), (80, 60)):
            shown = "\n".join(line.strip() for line in self.opened(page_of(), size))
            goal = shown.partition("Tasks of farm")[0]
            with self.subTest(size=size):
                self.assertRegex(goal, r"Taken by a session, for this goal  2\n.* fig  works 3m\nfarm-1\.2  Water the field\nshop-1 +Paint the sign\n")
                self.assertNotRegex(goal, "Rake the leaves|Dig the field")
                self.assertIn("The tasks of barn could not be read", goal)
                self.assertIn("The tasks of barn could not be read", " ".join(self.opened(page_of(), size, row=1)))
                self.places[2] = ("barn", None, [], [])
                self.assertIn("No running session has taken a task of this goal", " ".join(self.opened(page_of(), size, row=1)))
                self.places[2] = ("barn", None, None, [])
                self.assertNotRegex("\n".join(self.opened(page_of(), size, row=4)), "taken a task|Taken by")

    def test_a_goal_nobody_took_a_task_of_says_that_other_tasks_of_its_project_are_taken(self):
        self.view.rows = [cockpit.Row(("claude", "fig-id"), 1, Session(Group.WORKING, "claude", "fig", "/shop", "", NOW - 180, id="fig-id"), "shop", {}, [])]
        for others, told in ((1, "1 other task is taken, see below"), (2, "2 other tasks are taken, see below")):
            held = [{"id": f"shop-{number + 7}", "title": "Wash the window", "holder": {"session": "fig"}} for number in range(others)]
            self.places[1] = ("shop", None, held, [])
            for size in ((160, 60), (80, 60)):
                shown = " ".join(" ".join(self.opened(page_of(), size, row=2)).split())
                with self.subTest(others=others, size=size):
                    self.assertIn(f"No task of this goal is taken by a running session. {told}", shown)
                    self.assertIn(f"Taken by a session {others} ", shown)

    def test_a_goal_does_not_say_that_nobody_works_on_it_while_the_claims_are_not_read(self):
        self.goals.press("\r")
        opened = self.goals.opened(page_of(), self.places, self.view, NOW, openings.READING)
        shown = "\n".join(line.text for line in opened.fill(160, 60))
        self.assertIn(openings.READING, shown.partition("Changes")[0])
        self.assertNotIn("No running session", shown)

    def test_the_order_goal_of_today_says_who_confirmed_it(self):
        for said, told in (("the owner in a terminal", ", confirmed by you"), ("Orchestrator (0rch-mad)", ", confirmed by the Orchestrator"), ("you: all done.", ', confirmed by "you: all done."'), ("", "")):
            agreed = {"farm": who} if (who := needs._agreed(f"{said} at 2026-12-29T08:00:00+00:00", "operator")) else {}
            page = page_of(today={"farm": "Rake the field"})
            shown = self.shown(goal_page.Page(page.found, page.rows, page.progress, page.today, agreed))
            with self.subTest(said=said):
                self.assertIn(f"Order goal of today{told}: Rake the field", shown)

        self.assertEqual(needs._agreed(f"{'board' * 20} at 2026-12-29T08:00:00+00:00", ""), f'"{"board" * 8}…"')

    def test_a_note_of_an_agent_does_not_count_as_your_yes(self):
        today = datetime.now(UTC).date().isoformat()
        for writer, told in (("operator", "you"), ("agent:some-tool", "you, says an agent")):
            note = {"writer": writer, "text": f"[goal {today} farm]\nGoal: Rake the field\nConfirmed: the owner in a terminal at {today}T08:00:00+00:00"}
            shown = {"comment_log": [note]}
            with self.subTest(writer=writer), patch.object(needs.goal, "find", return_value="farm-1"), patch.object(needs.goal.Ledger, "show", return_value=shown):
                self.assertEqual(needs.directed(Path("/farm"))[2], {"farm": told})

    def test_a_goal_does_not_say_that_no_session_works_on_it_when_its_tasks_are_not_read(self):
        broken = Progress(is_read=True, tasks=Tasks(is_whole=False))
        shown = " ".join(" ".join(self.opened(page_of(progress=broken), (160, 60), row=2)).split())
        self.assertIn("The tasks below this goal could not be read, so a session can be missing here", shown)
        self.assertNotRegex(shown, "No task of this goal is taken|No running session has taken a task of this goal")

    def test_a_goal_that_ended_long_ago_can_still_be_read(self):
        self.lines(page_of())
        self.goals.press(cockpit.END[0])
        self.assertRegex(self.shown(page_of()), r"(?s)✓ reached since 22 Dec 2026.*confirmed as reached by you, in the cockpit.*Reason: The pump runs")

    def test_no_goal_a_failed_reading_and_a_first_reading_have_different_words(self):
        self.assertIn("no goal set. Press Enter to see how to add one", self.shown(page_of(goals.History())))
        self.goals.press("\r")
        self.assertFalse(self.goals.asks_again())
        self.assertIn("steer goal start --file FILE", self.shown(page_of(goals.History())))
        self.goals = openings.Goals()
        shown = self.shown(page_of(None, "the store is away"))
        self.assertIn("the goals cannot be read. Press Enter to read again. Reason: the store is away", shown)
        self.assertNotIn("no goal set", shown)
        self.goals.press("\r")
        self.assertTrue(self.goals.asks_again())
        self.assertFalse(self.goals.asks_again())
        self.goals = openings.Goals()
        shown = self.shown(page_of(None))
        self.assertIn("reading the goals", shown)
        self.assertNotRegex(shown, "no goal set|cannot be read")

    def test_a_failed_reading_keeps_the_known_goals_and_says_so(self):
        shown = self.shown(page_of(why="the store is away"))
        self.assertIn("The farm feeds the town", shown)
        self.assertRegex(shown, r"the goals cannot be read\. Press Enter to read again +│.*\n +Reason: the store is away")

    def test_two_versions_are_both_shown(self):
        other = follow(OLD, goals.CHANGES, 21, text="Thirty trees give fruit")
        split = goal(other, NEW, OLD, versions=(other, NEW))
        self.lines(page_of(goals.History((goal(START), split))))
        self.goals.press(cockpit.DOWN[0])
        shown = self.shown(page_of(goals.History((goal(START), split))))
        self.assertRegex(shown, r"The trees give fruit +2 versions")
        self.assertRegex(shown, r"(?s)Version of 21 Dec.*Thirty trees give fruit.*Version of 20 Dec.*Twenty trees give fruit")

    def test_every_goal_has_one_row_also_in_a_ring_or_without_its_parent(self):
        ring = [goal(event("one", "One", parent="two")), goal(event("two", "Two", parent="one")), goal(event("lost", "Lost", parent="gone"))]
        rows = goal_page.rows(goals.History(tuple(ring)), "farm", ["farm"])
        self.assertEqual(sorted(row.goal.id for row in rows), ["lost", "one", "two"])
        self.assertEqual(goal_page.named_for(goals.History(tuple(ring)), ring[0]), ())

    def test_the_part_that_runs_keeps_an_ended_parent_in_view(self):
        history = goals.History((goal(follow(START, goals.STOPS, 23, reason="Sold"), START), goal(OLD)))
        self.assertEqual([(row.goal.id, row.is_past) for row in goal_page.rows(history, "farm", ["farm"])], [("farm", False), ("trees", False)])

    def test_the_count_says_when_it_is_not_known(self):
        for progress, words in ((Progress(), "not read yet"), (Progress(is_read=True, tasks=Tasks({}, {}, False)), "not read")):
            with self.subTest(words=words):
                self.goals = openings.Goals()
                self.assertRegex(self.shown(page_of(progress=progress)), rf"The farm feeds the town +running +{words} +1 Dec")
        self.assertIn("Not found in any task store: farm-1, farm-2, shop-1.", " ".join(self.shown(page_of(progress=Progress(is_read=True, tasks=Tasks({}, {}, True))), (400, 40)).split()))

    def test_the_line_of_a_small_window_scrolls_with_the_choice(self):
        many = goals.History((goal(START), *(goal(event(f"part-{number}", f"Part {number}", parent="farm")) for number in range(30))))
        self.lines(page_of(many), SMALL)
        self.goals.press(cockpit.END[0])
        shown = self.lines(page_of(many), SMALL)
        self.assertTrue(any("► barn" in line for line in shown), shown)
        self.goals.press(cockpit.HOME[0])
        self.assertTrue(any("► The farm" in line for line in self.lines(page_of(many), SMALL)))

    def test_a_list_of_goals_that_is_cut_says_which_ones_it_shows(self):
        many = goals.History((goal(START), *(goal(event(f"part-{number}", f"Part {number}", parent="farm")) for number in range(60))))
        for size in (BIG, SMALL):
            for key in (cockpit.HOME[0], cockpit.END[0]):
                self.lines(page_of(many), size)
                self.goals.press(key)
                shown = self.shown(page_of(many), size)
                first, last, whole = map(int, re.search(r"goals (\d+) to (\d+) of (\d+)", shown).groups())
                rows = re.findall(r"(?m)^[► ] +(?:The farm feeds|Part \d+|shop: |barn: )", shown)
                with self.subTest(size=size, key=key):
                    self.assertEqual((last - first + 1, whole), (len(rows), 63))
                    self.assertEqual(first == 1 if key == cockpit.HOME[0] else last == whole, True)
        self.assertNotIn("goals 1 to", self.shown(page_of()))

    def test_the_selected_goal_is_seen_when_the_reason_of_a_failure_leaves_two_lines(self):
        many = goals.History((goal(START), *(goal(event(f"part-{number}", f"Part {number}", parent="farm")) for number in range(30))))
        failed = page_of(many, why="the store of the farm does not answer, " * 8)
        for room in range(5, 10):
            for place in (0, 1, 5, 31, 32):
                with self.subTest(room=room, place=place):
                    shown, _ = goal_page.listed(failed, place, 77, room, date(2026, 12, 29))
                    self.assertTrue(any("►" in line.text for line in shown), shown)

    def test_the_page_of_goals_gets_more_lines_than_the_sessions_in_a_small_window(self):
        view = crowds.view_of(crowds.crowd(6))
        many = goals.History((goal(START), *(goal(event(f"part-{number}", f"Part {number}", parent="farm")) for number in range(30))))
        opened = self.goals.opened(page_of(many), self.places, view, crowds.NOW, "")
        lines = [line.text for line in scene.draw(view, [], crowds.NOW, 80, 24, [cockpit.Line("")], crowds.feed_of(view), opened=opened).lines]
        top = next(number for number, line in enumerate(lines) if openings.TITLE.upper() in line)
        self.assertGreaterEqual(len(lines) - top, openings.LEAST_ROWS - 1)
        self.assertRegex("\n".join(lines), r"goals 1 to (?:[789]|1\d) of 33")

    def test_the_page_of_goals_hides_no_session_that_a_smaller_page_would_show(self):
        many = goals.History((goal(START), *(goal(event(f"part-{number}", f"Part {number}", parent="farm")) for number in range(30))))
        for sessions in (6, 14, 20):
            shown = []
            for least in (0, openings.LEAST_ROWS):
                view = crowds.view_of(crowds.crowd(sessions))
                opened = replace(self.goals.opened(page_of(many), self.places, view, crowds.NOW, ""), least=least)
                shown.append(scene.draw(view, [], crowds.NOW, 80, 24, [cockpit.Line("")], crowds.feed_of(view), opened=opened).lines)
            shown = [{row.session.name for row in view.rows if re.search(rf"\b{row.session.name}\b", "\n".join(line.text for line in lines))} for lines in shown]
            with self.subTest(sessions=sessions):
                self.assertEqual(shown[0], shown[1])
                self.assertEqual(len(shown[0]), sessions)

    def test_the_choice_stays_on_its_goal_when_a_goal_is_added_above(self):
        self.lines(page_of())
        self.goals.press(cockpit.DOWN[0])
        more = goals.History((goal(START), goal(event("bees", "The bees fly", parent="farm")), *HISTORY.goals[1:]))
        self.assertRegex(self.shown(page_of(more)), r"► +The trees give fruit")

    def test_what_is_wrong_with_the_store_is_named(self):
        history = goals.History(HISTORY.goals, ignored=(START, OLD), unreadable=1)
        shown = " ".join(self.shown(page_of(history, waits=("the file is cut",)), SMALL).split())
        self.assertIn("A stored yes waits: the file is cut", shown)
        self.assertIn("1 note of the goals cannot be read", shown)
        self.assertIn("2 changes by an agent: only a person changes a goal", shown)

    def test_what_is_wrong_with_the_store_shows_at_the_end_of_a_long_list(self):
        many = tuple(goal(event(f"part{number}", f"Part {number}", parent="farm")) for number in range(30))
        page = page_of(goals.History((goal(START), *many), unreadable=1), waits=("the file is cut",))
        for size in ((160, 20), SMALL):
            self.goals = openings.Goals()
            self.lines(page, size)
            self.goals.press(cockpit.END[0])
            shown = " ".join(self.shown(page, size).split())
            with self.subTest(size=size):
                self.assertIn("► barn", shown)
                self.assertIn("A stored yes waits: the file is cut", shown)
                self.assertIn("1 note of the goals cannot be read", shown)

    def test_a_page_key_moves_one_screen_of_goals_in_a_small_window(self):
        page = page_of(goals.History((goal(START), *(goal(event(f"part{number}", f"Part {number}", parent="farm")) for number in range(30)))))
        seen = [self.shown(page, SMALL)]
        for _ in range(3):
            self.goals.press(cockpit.PAGE_DOWN)
            seen.append(self.shown(page, SMALL))
        self.assertGreater(self.goals.place, 20)
        self.assertEqual([number for number in range(30) if not re.search(rf"Part {number}\b", "\n".join(seen))], [])

    def test_no_control_character_reaches_the_screen(self):
        bad = "\x1b[31m\u202e\u200b\x07"
        history = goals.History((goal(event("farm", f"Farm{bad}", text=f"Text{bad}", next=f"Next{bad}", reason=f"Why{bad}", writer=f"who{bad}", proposed_by=f"agent{bad}")),))
        for enters in (False, True):
            self.goals.entered = enters
            for size in (BIG, SMALL):
                self.assertNotRegex(self.shown(page_of(history, f"away{bad}", (f"cut{bad}",)), size), "[\x00-\x09\x0b-\x1f\u202e\u200b]")

    def test_the_front_page_names_the_goal_and_the_order_of_today(self):
        self.assertEqual(goal_page.aims({"farm": "Rake", "barn": "Paint"}, HISTORY, "farm"), {"farm": "The farm feeds the town. Today: Rake", "barn": "Paint", "shop": "People can buy fruit"})
        self.assertEqual(goal_page.aims({"farm": "Rake"}, None, "farm"), {"farm": "Rake"})

    def test_the_page_opens_on_the_project_that_was_chosen(self):
        self.goals.turn("shop")
        self.assertRegex(self.shown(page_of()), r"► shop: People can buy fruit")

    def test_a_page_of_many_goals_is_drawn_fast(self):
        many = goals.History(tuple(goal(event(f"part-{number}", f"Part {number}", parent=f"part-{number - 1}" if number else "", records=("farm-1",))) for number in range(60)))
        page = page_of(many)
        began = time.perf_counter()
        self.lines(page)
        self.assertLess(time.perf_counter() - began, 1)
