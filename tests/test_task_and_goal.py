import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, frames, listing, needs, openings, scene, spotlight, watch, team
from steer_it.session import Group, Session, SourceError
from steer_it.stage import LIST, Stage
from tests import test_areas
from tests import test_team as crowds

SIZES = ((150, 46), (168, 59), (170, 60), (250, 80))
CROWDS = ((3, 3, 0), (6, 3, 0), (9, 3, 1), (9, 6, 0), (14, 6, 1))
TASK = "a page that a person reads from across the room, with the open work of each project and who holds it"
GOAL = "The baker knows in the evening how much flour the next morning needs, and nobody carries a sack twice, also when the road is closed."
STEP = "Bash: " + "python3 tools/report.py --every-project --with-the-open-work --and-who-holds-it " * 5


def told(stage: Stage, step: str = "Edit: prices.py", task: str = TASK, goal: str = GOAL) -> Stage:
    view = stage.view
    view.rows = [replace(row, told={**row.told, "task": f"{task} {row.number}" if task else ""}, session=replace(row.session, action=step if row.session.group is Group.WORKING else "")) for row in view.rows]
    view.goals = {name: f"{goal} {place}" for place, name in enumerate(view.goals)} if goal else {}
    return stage


def drawn(stage: Stage) -> list[str]:
    return [line.text for line in scene.draw(stage.view, [], stage.now, stage.columns, stage.rows, [], stage.feed).lines]


def told_beside(lines: list[str], label: str) -> str:
    start, found = next((place, found) for place, line in reversed(list(enumerate(lines))) if (found := re.match(rf"( ?[▌┃│])(?: .*?)? {label} +(?=\S)", line)))
    at, end = found.start() + found.group().rindex(label), found.end()
    words = []
    for place, line in enumerate(lines[start:]):
        if place and (line[: len(found[1])] != found[1] or line[at:end].strip() or not line[end:].strip()):
            break
        words.append(re.split(r"[┃│]", line[end:])[0].strip())
    return " ".join(words).strip()


def on_card(stage: Stage, number: int) -> str:
    canvas = frames.Canvas(stage.columns, stage.rows)
    spotlight.draw(canvas, stage.rows - 2, stage)
    cells = {line: "".join(glyph or " " for glyph in canvas.glyphs[line][left:right]).strip(" ▌┃│") for line, places in enumerate(canvas.places) for left, right, place in places if place == number}
    return " ".join(" ".join(cells[line] for line in sorted(cells)).split())


def in_frames(stage: Stage) -> dict[str, str]:
    canvas, frames_drawn = frames.Canvas(stage.columns, stage.rows), []
    with mock.patch.object(canvas, "box", lambda left, top, right, bottom, *look: frames_drawn.append((left, top, right, bottom))):
        spotlight.draw(canvas, stage.rows - 2, stage)
    found = {}
    for left, top, right, bottom in frames_drawn:
        name, *inside = ["".join(glyph or " " for glyph in canvas.glyphs[line][left + 1 : right]) for line in range(top, bottom)]
        words = " ".join(" ".join(inside).split())
        if "goal: " in words:
            found[name.split()[0]] = re.split(r" \d+ of \d+( done)?\b| ✓ | nothing finished", words.split("goal: ", 1)[1])[0]
    return found


def shown_of(task: str, card: str) -> int:
    words = task.split()
    return next(count for count in range(len(words), -1, -1) if " ".join(words[:count]) in card)


class Lanes(unittest.TestCase):
    def test_the_group_with_the_lowest_number_stands_first(self):
        for alone in (("ant", "bee"), ("yak", "zebra"), ("ant", "zebra"), ("moth", "newt")):
            with self.subTest(alone=alone):
                names = sorted([*alone, "lynx", "lynx", "otter", "otter"])
                sessions = [Session(Group.WORKING, "claude", f"worker-{place}", "", "", crowds.NOW - 60, id=f"id-{place}") for place in range(len(names))]
                places = dict(zip((one.name for one in sessions), names, strict=True))
                view = cockpit.View()
                view.update(sessions, cockpit.identities(sessions), lambda one: places[one.name], lambda one: {}, lambda one: [])
                plan = listing.plan(Stage(view, crowds.feed_of(cockpit.View()), crowds.NOW, 170, 24, LIST), 22, one_line=True)
                groups = []
                for _, one in plan.rest:
                    if isinstance(one, listing.Band):
                        groups.append([])
                    elif isinstance(one, cockpit.Row):
                        groups[-1].append(one.number)
                self.assertEqual(sorted(number for group in groups for number in group), list(range(1, 7)))
                self.assertEqual([min(group) for group in groups], sorted(min(group) for group in groups))
                self.assertIn(2, [len(group) for group in groups])


class GoalsPage(unittest.TestCase):
    def _page(self, places: list[openings.Place], view: cockpit.View | None = None, width: int = 168) -> list[str]:
        return [line.text for line in openings.Goals().opened(places, view or cockpit.View(), crowds.NOW, "", "", width).fill(width, 30)]

    def test_a_project_name_of_up_to_24_letters_stands_whole_beside_its_counts(self):
        taken, free = [{"id": "a-1", "title": "Rake", "holder": {"session": "gone"}}] * 2, [{"id": "a-2", "title": "Sow"}] * 3
        for name, shown in (("mill", "mill"), ("orchard-planner", "orchard-planner"), ("a" * 24, "a" * 24), ("a" * 25, "a" * 12 + "…" + "a" * 11)):
            for width in (100, 168):
                lines = self._page([(name, "Open", taken, free), ("bakery", "Bake", [], [])], width=width)
                with self.subTest(name=name, width=width):
                    head = next(line for line in lines if "can start" in line)
                    row = next(line for line in lines if line.startswith("►"))
                    self.assertRegex(row, rf"^► {re.escape(shown)} +2 +3\b")
                    self.assertEqual(row.index("2", 2 + len(shown)) + 1, head.index("taken") + len("taken"))
                    self.assertEqual(row.index("3", 2 + len(shown)) + 1, head.index("can start") + len("can start"))

    def test_a_border_stands_between_the_projects_and_the_goal_of_the_chosen_one(self):
        names = ("mill", "orchard-planner", "bakery", "a" * 30)
        ready = [{"id": f"mill-{number}", "title": f"Sow row {number} " + "with the red seeds " * 12} for number in range(60)]
        places = [(name, " ".join([GOAL] * 3), [], ready) for name in names]
        for width, beside in ((80, False), (99, False), (100, True), (120, True), (168, True)):
            for chosen in names[1:]:
                goals = openings.Goals()
                goals.turn(chosen)
                lines = [line.text for line in goals.opened(places, cockpit.View(), crowds.NOW, "", "", width).fill(width, 30)]
                with self.subTest(width=width, chosen=chosen):
                    self.assertTrue(all(cockpit.width_of(line) <= width for line in lines))
                    right = lines
                    if beside:
                        at = lines[0].index("│")
                        self.assertEqual({line[at - 1 : at + 2] for line in lines}, {" │", " │ "})
                        self.assertTrue(all(any(line.startswith(name[:12], 2) for line in (part[:at] for part in lines)) for name in names))
                        right = [line[at + 1 :] for line in lines]
                    else:
                        self.assertNotIn("│", "".join(lines))
                    self.assertEqual(next(line.strip() for line in right if line.strip()), f"Goal of {chosen}")
                    self.assertFalse([line for line in right for name in names if name != chosen and re.search(rf"\b{name}\b(?!-)", line)])
                    self.assertRegex(lines[-1], r"…  lines 1 to 29 of \d+$")

    def test_a_card_with_a_task_of_its_own_words_leaves_the_sentence_about_the_tracker_true(self):
        view = crowds.view_of([(Session(Group.WORKING, "claude", "fig", "", "", crowds.NOW - 60, id="id-fig"), {"task": "Write the export"})])
        self.assertIn("No running session has taken a task of the tracker", "\n".join(self._page([("shop", "Open", [], [])], view)))

    def test_a_tracker_that_cannot_be_read_gives_no_count_and_no_sentence_about_a_session(self):
        known, goals, starter = mock.Mock(), openings.Goals(), watch.Starter(Path("/none"))
        known.claims.records, known.goals_unread, goals.open, starter.workspace = [], False, True, Path("/none")
        for failed in (True, False):
            known.claims.silent = None if failed else set()
            for width in (80, 168):
                with mock.patch.object(needs, "blocks", return_value=[("shop", "Open", [], []), ("mill", "Bake", [], [])]):
                    opened, _ = watch._opened(starter, cockpit.View(), None, goals, known, mock.Mock(), [], width, False, False, False, mock.Mock(), mock.Mock())
                shown = "\n".join(line.text for line in opened.fill(width, 30))
                with self.subTest(failed=failed, width=width):
                    self.assertEqual("The tracker could not be read" in shown, failed)
                    self.assertEqual("No running session" in shown, not failed)
                    self.assertEqual(re.search(r"(shop|mill) +0 +0\b", shown) is not None, not failed and width == 168)
                    self.assertEqual("not read yet" in shown, False)

    def _pages_of(self, tracked, failing, records=()):
        names, shown = ("fig", "plum", "pear"), {}

        def ledger(folder):
            fault = SourceError("the lock is held") if folder.name in failing or folder.name not in tracked else None
            return mock.Mock(held=mock.Mock(side_effect=fault, return_value=list(records) if folder.name == "fig" else []))

        with tempfile.TemporaryDirectory() as made:
            root = Path(made) / "acme"
            (root / ".steer-it").mkdir(parents=True)
            for folder in (root, *(root / name for name in names)):
                folder.mkdir(exist_ok=True)
                if folder.name in tracked:
                    (folder / needs.VAULT).parent.mkdir(exist_ok=True)
                    (folder / needs.VAULT).write_text(f'vault = "{folder.name}-vault"\nprefix = "{folder.name}"\n')
            (root / ".steer-it" / "workspace.toml").write_text("".join(f'[[project]]\npath = "{name}"\n' for name in names))
            claims, goals, starter = watch.Claims(), openings.Goals(), watch.Starter(root)
            known, goals.open, starter.workspace = mock.Mock(claims=claims, goals_unread=False), True, root
            with mock.patch.object(needs.goal, "Ledger", side_effect=ledger), mock.patch.object(needs, "workspace_of", return_value=root), mock.patch.object(needs, "changes_of", return_value=({}, {}, [])):
                claims._read()
            for width in (80, 100, 168):
                for name in ("acme", *names):
                    goals.wanted = name
                    opened, _ = watch._opened(starter, cockpit.View(), None, goals, known, mock.Mock(aims={}), [], width, False, False, False, mock.Mock(), mock.Mock())
                    shown[width, name] = [line.text for line in opened.fill(width, 30)]
        return shown

    def _counts_in(self, lines):
        return {name: re.findall(rf"{name} +(not read|\d+ +\d+)", " ".join(lines)) for name in ("acme", "fig", "plum", "pear")}

    def test_only_the_project_whose_tracker_cannot_be_read_says_so(self):
        some = [{"id": "fig-1", "project": "fig", "title": "Rake", "status": "open", "holder": {"session": "gone"}}, {"id": "fig-2", "project": "fig", "title": "Sow", "status": "open", "ready": True}]
        for records, counted in ((some, "1         1"), ([], "0         0")):
            for (width, name), lines in self._pages_of(("fig", "plum", "pear"), ("plum",), records).items():
                with self.subTest(width=width, name=name, counted=counted):
                    if width >= openings.BESIDE:
                        self.assertEqual(self._counts_in(lines), {"acme": ["0         0"], "fig": [counted], "plum": ["not read"], "pear": ["0         0"]})
                    page = " ".join(" ".join(line.split("│")[-1] for line in lines).split())
                    self.assertEqual("The tracker of this project could not be read, so its tasks are not known." in page, name == "plum")
                    self.assertEqual("could not be read" in page, name == "plum")
                    self.assertEqual("No running session has taken a task" in page, name != "plum")
                    if name == "plum":
                        self.assertNotRegex(page, "running session|Left behind|Can start|Taken")

    def test_a_project_without_a_tracker_of_its_own_follows_the_tracker_of_the_workspace(self):
        some = [{"id": "fig-1", "project": "fig", "title": "Rake", "status": "open", "holder": {"session": "gone"}}, {"id": "fig-2", "project": "fig", "title": "Sow", "status": "open", "ready": True}]
        for tracked, failing, silent in ((("acme", "fig"), ("acme",), ("acme", "plum", "pear")), (("fig", "plum"), ("plum",), ("plum",))):
            for records, counted in ((some, "1         1"), ([], "0         0")):
                for (width, name), lines in self._pages_of(tracked, failing, records).items():
                    with self.subTest(tracked=tracked, width=width, name=name, counted=counted):
                        if width >= openings.BESIDE:
                            rows = {"acme": ["0         0"], "fig": [counted], "plum": ["0         0"], "pear": ["0         0"]}
                            self.assertEqual(self._counts_in(lines), {**rows, **dict.fromkeys(silent, ["not read"])})
                        page = " ".join(" ".join(line.split("│")[-1] for line in lines).split())
                        self.assertEqual("The tracker of this project could not be read, so its tasks are not known." in page, name in silent)
                        self.assertEqual("No running session has taken a task" in page, name not in silent)

    def test_no_project_has_a_count_when_no_tracker_can_be_read(self):
        for tracked in (("acme",), ("fig", "plum", "pear"), ("acme", "fig")):
            for (width, name), lines in self._pages_of(tracked, tracked).items():
                with self.subTest(tracked=tracked, width=width, name=name):
                    if width >= openings.BESIDE:
                        self.assertEqual(self._counts_in(lines), dict.fromkeys(("acme", "fig", "plum", "pear"), ["not read"]))
                    page = " ".join(" ".join(line.split("│")[-1] for line in lines).split())
                    self.assertIn("The tracker could not be read, so the tasks are not known.", page)
                    self.assertNotRegex(page, "running session|Left behind|Can start|Taken")

    def test_a_task_of_a_session_in_another_steer_it_is_not_left_behind(self):
        session = Session(Group.WORKING, "claude", "fig", "", "", crowds.NOW - 60, id="id-fig", pid=4)
        view = cockpit.View()
        with mock.patch.object(cockpit, "lives_elsewhere", return_value=True):
            view.update([session], cockpit.identities([session]), lambda one: "shop", lambda one: {}, lambda one: [])
        self.assertEqual((view.rows, view.elsewhere), ([], 1))
        for holder in ("fig", "id-fig"):
            shown = "\n".join(self._page([("shop", "Open", [{"id": "shop-1", "title": "Rake", "holder": {"session": holder}}], [])], view))
            with self.subTest(holder=holder):
                self.assertRegex(shown, r"(?s)Taken by a session  1\b.*fig +works.*shop-1 +Rake")
                self.assertNotIn("Left behind", shown)


class TaskAndGoal(unittest.TestCase):
    def test_a_long_last_step_takes_no_word_from_the_task_on_the_card(self):
        for columns, rows in SIZES:
            for count, projects, waiting in CROWDS[:4]:
                short, long = (told(test_areas.staged(count, projects, columns, rows, waiting), step) for step in ("", STEP))
                for row in long.view.rows:
                    if row.session.group is Group.WORKING and not row.told.get("role"):
                        with self.subTest(size=(columns, rows), sessions=count, projects=projects, card=row.number):
                            task = str(row.told["task"])
                            self.assertEqual(shown_of(task, on_card(long, row.number)), shown_of(task, on_card(short, row.number)))

    def test_a_card_with_free_lines_shows_the_whole_task_beside_a_long_last_step(self):
        stage = told(test_areas.staged(9, 3, 170, 60), STEP)
        working = [row for row in stage.view.rows if row.session.group is Group.WORKING and not row.told.get("role")]
        self.assertTrue(working)
        for row in working:
            self.assertIn(str(row.told["task"]), on_card(stage, row.number))

    def test_the_first_screen_shows_the_whole_task_and_goal_of_the_chosen_session(self):
        for columns, rows in SIZES:
            for count, projects, waiting in CROWDS:
                stage = told(test_areas.staged(count, projects, columns, rows, waiting))
                places = set()
                for row in stage.view.rows:
                    with self.subTest(size=(columns, rows), sessions=count, projects=projects, waiting=waiting, chosen=row.number):
                        stage.view.choose(row.number)
                        lines = drawn(stage)
                        self.assertEqual(told_beside(lines, "Task"), row.told["task"])
                        self.assertEqual(told_beside(lines, "Goal"), stage.view.goals[row.project])
                        places.add(max(place for place, line in enumerate(lines) if re.match(r" ▌.* Task  ", line)))
                self.assertEqual(len(places), 1)

    def test_a_new_wait_does_not_move_the_task_and_the_goal(self):
        for columns, rows in SIZES:
            with self.subTest(size=(columns, rows)):
                found = [[place for place, line in enumerate(drawn(told(test_areas.staged(9, 3, columns, rows, waiting)))) if re.match(r" ▌.* (Task|Goal)  ", line)] for waiting in (0, 1)]
                self.assertEqual(len(found[0]), 2)
                self.assertEqual(*found)

    def test_the_details_show_the_whole_task_and_goal_of_the_chosen_session(self):
        for columns, rows in ((120, 40), *SIZES):
            stage = told(test_areas.staged(9, 3, columns, rows))
            stage.view.details = True
            for row in stage.view.rows:
                with self.subTest(size=(columns, rows), chosen=row.number):
                    stage.view.choose(row.number)
                    lines = drawn(stage)
                    self.assertEqual(told_beside(lines, "Task"), row.told["task"])
                    self.assertEqual(told_beside(lines, "Goal"), stage.view.goals[row.project])

    def test_a_low_window_gives_its_free_line_to_the_goal(self):
        stage = told(test_areas.staged(9, 3, 80, 24), task="Undo the last delete", goal="Each part of the plan has an owner, a date and a check that a person can read")
        stage.view.choose(next(row.number for row in stage.view.rows if row.session.group is Group.IDLE and not row.told.get("role")))
        self.assertEqual(told_beside(drawn(stage), "Goal"), stage.view.goals[stage.chosen.project])

    def test_a_low_window_shows_the_whole_goal_while_it_has_empty_lines(self):
        for columns, rows in ((72, 24), (80, 24), (100, 30), (120, 33)):
            for count, projects, waiting in ((1, 1, 0), (2, 2, 0), (3, 3, 0), (4, 2, 1), (9, 3, 0), (9, 3, 1)):
                for goal in ("Each part has an owner, a date and a check that a person can read in a minute.", GOAL):
                    stage = told(test_areas.staged(count, projects, columns, rows, waiting), task="Undo the last delete", goal=goal)
                    for row in stage.view.rows:
                        stage.view.choose(row.number)
                        lines = drawn(stage)
                        with self.subTest(size=(columns, rows), sessions=count, waiting=waiting, goal=len(goal), chosen=row.number):
                            if row.waits and count == 9 and rows == 24:
                                self.assertEqual(told_beside(lines, "Asks"), "Run the database migration now?")
                                self.assertFalse([line for line in lines if not line.strip(" │┃█")])
                                continue
                            shown, whole = told_beside(lines, "Goal"), stage.view.goals[row.project]
                            empty = sum(not line.strip(" │┃█") for line in lines)
                            self.assertTrue(shown == whole or (waiting and shown.endswith("…") and empty == 0), (shown, empty))

    def test_a_low_window_shows_the_whole_question_of_the_chosen_session_before_its_goal(self):
        asks = "Round each line, or only the total? The two differ by up to 3 cents."
        for columns, rows, count in ((80, 24, 9), (80, 24, 12), (100, 30, 14)):
            for group in (Group.WAITING, Group.IDLE, Group.WORKING):
                stage = told(test_areas.staged(count, 3, columns, rows, 2))
                chosen = max((row for row in stage.view.rows if row.session.group is group), key=lambda row: len(team.question(row)))
                number, question = chosen.number, team.question(chosen) if group is Group.WAITING else asks
                if group is not Group.WAITING:
                    stage.view.rows = [replace(row, session=replace(row.session, question=question)) if row.number == number else row for row in stage.view.rows]
                stage.view.choose(number)
                with self.subTest(size=(columns, rows), sessions=count, group=group):
                    self.assertEqual(told_beside(drawn(stage), "Asks" if group is Group.WAITING else "Asked"), question)

    def test_a_low_window_shows_the_error_of_the_chosen_session_before_its_goal(self):
        stage = told(test_areas.staged(9, 3, 80, 24, 2))
        number = next(row.number for row in stage.view.rows if row.session.group is Group.IDLE)
        stage.view.rows = [replace(row, session=replace(row.session, text="The server refused the login.", fault="server_error")) if row.number == number else row for row in stage.view.rows]
        stage.view.choose(number)
        self.assertEqual(told_beside(drawn(stage), "Error"), "The server refused the login.")

    def test_without_a_task_and_a_goal_the_first_screen_gives_no_line_away(self):
        for columns, rows in SIZES:
            with self.subTest(size=(columns, rows)):
                lines = drawn(told(test_areas.staged(9, 3, columns, rows), task="", goal=""))
                self.assertFalse([line for line in lines if re.match(r" ▌.* (Task|Goal)  ", line)])

    def test_a_frame_of_two_sessions_shows_its_whole_goal(self):
        stage = told(test_areas.staged(9, 6, 170, 60), goal="A pilot sees on one map which berth is free, how deep it is and for how long, before the ship passes the light.")
        goals = in_frames(stage)
        self.assertEqual(len(goals), 6)
        for project in ("orchard-planner", "ox", "harbour"):
            self.assertEqual(goals[project], stage.view.goals[project])

    def test_a_goal_that_is_cut_ends_with_a_mark(self):
        for columns, rows in SIZES:
            for count, projects in ((9, 6), (9, 3), (3, 3)):
                with self.subTest(size=(columns, rows), sessions=count, projects=projects):
                    stage = told(test_areas.staged(count, projects, columns, rows), goal=" ".join([GOAL] * 20))
                    for project, goal in in_frames(stage).items():
                        self.assertRegex(goal, "^The baker knows .*…$", project)
                    self.assertRegex(told_beside(drawn(stage), "Goal"), "^The baker knows .*…$")
                    stage.view.details = True
                    self.assertRegex(told_beside(drawn(stage), "Goal"), "^The baker knows .*…$")

    def test_a_goal_that_is_cut_in_a_low_window_ends_with_a_mark(self):
        stage = told(test_areas.staged(9, 3, 80, 24), goal=" ".join([GOAL] * 20))
        for row in stage.view.rows:
            with self.subTest(chosen=row.number):
                stage.view.choose(row.number)
                self.assertRegex(told_beside(drawn(stage), "Goal"), "^The .*…$")


if __name__ == "__main__":
    unittest.main()
