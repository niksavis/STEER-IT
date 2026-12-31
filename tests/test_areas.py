import tempfile
import time
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import cockpit, counts, frames, scene, session, signs, spotlight, team
from steer_it.cockpit import View
from steer_it.progress import Finished, Progress
from steer_it.session import Group, Kind, Session
from steer_it.stage import LIST, Stage
from tests import test_team as crowds

SIZES = ((150, 46), (168, 59), (170, 56), (250, 80))
PROJECTS = ("orchard-planner", "ox", "harbour", "mill", "granary", "weather-station")
GOAL = "Each part of the plan has an owner, a date and a check that a person can read without help."
EDGES = ("▌", "┃", "█")
TITLE = "Print the delivery note with the address of the customer and the number of boxes"


def staged(count: int, projects: int, columns: int, rows: int, waiting: int = 0) -> Stage:
    made = crowds.crowd(count, waiting)
    view = View()
    view.tabs = True
    place = {id(one): number % projects for number, (one, _) in enumerate(made)}
    told = {id(one): about for one, about in made}
    sessions = [one for one, _ in made]
    view.update(sessions, cockpit.identities(sessions), lambda one: PROJECTS[place[id(one)]], lambda one: told[id(one)], lambda one: [], dict.fromkeys(PROJECTS, GOAL))
    finished = [Finished(crowds.NOW - 60 * step, row.session.name, TITLE, row.project, f"r-{row.number}-{step}") for row in view.rows for step in range(1, 21)]
    view.progress = Progress(finished=finished, is_read=True, done={name: (69 + 400 * number, 112 + 900 * number) for number, name in enumerate(PROJECTS)})
    view.tracked = True
    view.choose(view.rows[0].number)
    return Stage(view, crowds.feed_of(View()), crowds.NOW, columns, rows, LIST)


def crossings(stage: Stage) -> list[str]:
    boxes = []
    canvas = frames.Canvas(stage.columns, stage.rows)
    drawn = canvas.box

    def box(left: int, top: int, right: int, bottom: int, *look: object) -> None:
        boxes.append((left, top, right, bottom))
        drawn(left, top, right, bottom, *look)

    with mock.patch.object(canvas, "box", box):
        spotlight.draw(canvas, stage.rows - 2, stage)
    assert boxes, "no frame was drawn"
    wrong = []
    for left, top, right, bottom in boxes:
        for line in range(top, bottom + 1):
            text = "".join(glyph or " " for glyph in canvas.glyphs[line][left : right + 1])
            walls = [at for at in range(left, right + 1) if at in (left, right) or all(canvas.links.get((line, at), [0, 0])[:2])]
            beside = [(at + step, (None, " ", *EDGES) if step > 0 else (None, " ")) for at in walls for step in (-1, 1) if left < at + step < right] if top < line < bottom else []
            if any(canvas.glyphs[line][at] is not None for at in walls) or any(canvas.glyphs[line][at] not in allowed for at, allowed in beside):
                wrong.append(f"{stage.columns}x{stage.rows}, line {line}, columns {left} to {right}: {text}")
    return wrong


class Areas(unittest.TestCase):
    def test_no_text_touches_the_border_of_its_area(self):
        for columns, rows in SIZES:
            for count in range(5, 15):
                for projects in range(3, 7):
                    for waiting in (0, 1):
                        with self.subTest(size=(columns, rows), sessions=count, projects=projects, waiting=waiting):
                            self.assertEqual(crossings(staged(count, projects, columns, rows, waiting)), [])

    def test_a_card_reads_task_then_last_step_then_what_was_finished(self):
        stage = staged(6, 3, 168, 59)
        row = next(row for row in stage.view.rows if row.session.group is Group.WORKING and not row.told.get("role"))
        stage.view.rows[stage.view.rows.index(row)] = replace(row, told={**row.told, "task": "Undo the last delete"}, session=replace(row.session, action="Edit: prices.py"))
        canvas = frames.Canvas(168, 59)
        spotlight.draw(canvas, 57, stage)
        cells = {}
        for line, places in enumerate(canvas.places):
            for left, right, number in places:
                if number == row.number:
                    cells[line] = "".join(glyph or " " for glyph in canvas.glyphs[line][left:right]).strip(" ▌┃")
        lines = [cells[line] for line in sorted(cells)]
        label = lines.index("last step")
        finished = next(place for place, line in enumerate(lines) if line.startswith("✓"))
        self.assertIn("Undo the last delete", " ".join(lines[:label]))
        self.assertIn("prices.py", lines[label + 1])
        self.assertEqual(lines[finished - 1], "")
        self.assertLess(label, finished)
        self.assertRegex(lines[finished], r"^✓ \d\d:\d\d +\d+ today$")
        self.assertTrue(TITLE.startswith(lines[finished + 1]))

    def test_the_card_of_a_waiting_session_has_walls_of_its_own(self):
        for count, projects in ((3, 3), (7, 3), (12, 5)):
            with self.subTest(sessions=count):
                stage = staged(count, projects, 168, 59, 1)
                canvas = frames.Canvas(stage.columns, stage.rows)
                spotlight.draw(canvas, stage.rows - 2, stage)
                head = next(line for line, drawn in enumerate(canvas.lines()) if "THE LAST" in drawn.text)
                walls = {at for (line, at), (up, down, *_) in canvas.links.items() if line > head + count and up == down == 2}
                self.assertEqual(len(walls), 2)


class ChosenLine(unittest.TestCase):
    def test_the_line_beside_the_chosen_session_is_a_half_block_in_every_view(self):
        for (columns, rows), board, waits in product(((80, 24), (160, 45), (168, 59)), (False, True), (False, True)):
            for count in (6, 14, 40):
                with self.subTest(size=(columns, rows), sessions=count, board=board, waits=waits):
                    stage = staged(count, 3, columns, rows, 2)
                    stage.view.board = board
                    row = next(row for row in stage.view.rows if row.waits == waits)
                    stage.view.choose(row.number)
                    screen = crowds.drawn(stage.view, columns, rows, stage.feed)
                    beside = {line.text[start] for line in screen.lines for start, _, style in line.marks if style in (frames.PICK, frames.WHITE) and line.text[start] in "█▌▐" and any(number == row.number and left - 1 <= start <= left + 2 for left, _, number in line.places)}
                    self.assertTrue(beside)
                    self.assertLessEqual(beside, {"▌", "▐"} if waits else {"▌"})

    def test_on_the_board_the_line_of_a_chosen_waiting_session_stands_on_the_other_side(self):
        stage = staged(8, 3, 168, 59, 2)
        stage.view.board = True
        for waits, sign in ((True, "▐"), (False, "▌")):
            with self.subTest(waits=waits):
                row = next(row for row in stage.view.rows if row.waits == waits)
                stage.view.choose(row.number)
                screen = crowds.drawn(stage.view, 168, 59, stage.feed)
                self.assertEqual({line.text[start] for line in screen.lines for start, _, style in line.marks if style == frames.PICK and line.text[start] in "█▌▐"}, {sign})


class OtherSteerIt(unittest.TestCase):
    def view(self, folders: dict[int, str | None], tab: int | None = None, told: dict | None = None, only: int | None = None, prompted: bool = False, **changes: object) -> View:
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        for pid, folder in folders.items():
            home = Path(held.name) / str(pid)
            home.mkdir()
            (home / "environ").write_bytes(b"LANG=C\0" + (b"" if folder is None else f"XDG_RUNTIME_DIR={folder}\0".encode()))
        sessions = [replace(Session(Group.WORKING, "claude", f"worker-{pid}", "", "", crowds.NOW - 60, id=f"id-{pid}", pid=pid, kind=Kind.WINDOW), **(changes if only in (None, pid) else {})) for pid in folders]
        view = View()
        view.tab_of = lambda one: tab
        with mock.patch.object(session, "PROCESSES", Path(held.name)), mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": "/run/ours"}):
            view.update(sessions, cockpit.identities(sessions), lambda one: "orchard", lambda one: (told or {}) if only in (None, one.pid) else {}, lambda one: [object()] if prompted and only in (None, one.pid) else [])
        return view

    def test_a_session_of_another_steer_it_takes_no_number_and_is_counted(self):
        view = self.view({11: "/run/ours", 12: "/run/scratch", 13: None})
        self.assertEqual({row.session.name for row in view.rows}, {"worker-11", "worker-13"})
        self.assertEqual(set(view.numbers.values()), {1, 2})
        canvas = frames.Canvas(170, 56)
        counts.head(canvas, Stage(view, crowds.feed_of(View()), crowds.NOW, 170, 56, LIST), 0)
        first = canvas.lines()[0].text
        self.assertIn("1 in another STEER-IT", first)
        self.assertIn("2 sessions in 1 project", first)

    def test_a_question_in_another_steer_it_is_never_said_to_be_nobody(self):
        saved = {"question": "north or south?", "asked_at": crowds.NOW - 60, "open": True}
        helper = {"group": Group.IDLE, "tool": "codex", "kind": Kind.STARTED, "text": "Shall I go north?"}
        for case, told, changes, said in (
            ("saved", saved, {"group": Group.IDLE}, "1 waiting in another STEER-IT"),
            ("saved, works on", saved, {"group": Group.WORKING}, "1 waiting in another STEER-IT"),
            ("asked", {}, {"group": Group.IDLE, "text": "Shall I go north?"}, "1 in another STEER-IT"),
            ("held", {}, {"group": Group.WORKING, "prompted": True}, "1 waiting in another STEER-IT"),
            ("idle", {}, {"group": Group.IDLE, "text": "All is done."}, "1 in another STEER-IT"),
            ("idle helper", {}, helper, "1 in another STEER-IT"),
        ):
            view = self.view({11: "/run/ours", 12: "/run/scratch"}, told=told, only=12, **changes)
            for (columns, rows), as_board in product(((160, 48), (120, 40), (80, 24)), (False, True)):
                view.board = as_board
                first = scene.draw(view, [], crowds.NOW, columns, rows, [cockpit.Line("")], crowds.feed_of(View())).lines[0].text
                with self.subTest(case=case, size=(columns, rows), board=as_board):
                    self.assertIn(said, first)
                    self.assertNotIn("nobody", first.lower())

    @mock.patch.object(session, "terminal_of", new=lambda _: "pts/7")
    def page(self, view: View, columns: int, rows: int) -> str:
        return " ".join(" ".join(line.text.strip("│┃ ") for line in scene.draw(view, [], crowds.NOW, columns, rows, [cockpit.Line("")], crowds.feed_of(View())).lines).split())

    def test_a_wait_in_a_second_steer_it_says_who_waits_and_where_and_how_to_open_it(self):
        home = str(Path.home())
        for (tool, place, attach, folder, way), here, (columns, rows), as_board in product(
            (("claude", f"{home}/orchard/far", "1a2b3c4d", "~/orchard/far", "Open it: claude attach 1a2b3c4d"), ("claude", "/far/orchard", "", "/far/orchard", "STEER-IT cannot open it. It runs in the terminal pts/7"), ("codex", "/far/orchard", "1a2b3c4d", "/far/orchard", "STEER-IT cannot open it. It runs in the terminal pts/7")),
            (Group.WORKING, Group.WAITING),
            ((170, 55), (150, 46), (120, 40), (80, 24), (80, 18)),
            (False, True),
        ):
            view = self.view({11: "/run/ours", 12: "/run/scratch"}, only=12, group=Group.WAITING, tool=tool, place=place, attach_id=attach)
            view.rows = [replace(row, session=replace(row.session, group=here)) for row in view.rows]
            view.board = as_board
            with self.subTest(way=way, here=here, size=(columns, rows), board=as_board):
                said = self.page(view, columns, rows)
                self.assertIn(f"worker-12 waits in another STEER-IT. {way}. Folder: {folder}.", said)
                if here is Group.WORKING and columns == 170:
                    self.assertRegex(said, r"worker-12 waits there\. The last lines say how to open.*\bit\.")

    def test_a_wait_in_a_trial_under_the_temporary_folder_is_quiet_and_has_a_name(self):
        saved = {"question": "north or south?", "asked_at": crowds.NOW - 60, "open": True}
        for folder, (told, changes), (columns, rows), as_board in product(
            (f"{tempfile.gettempdir()}/scratch/run", "/tmp/scratch", "/var/tmp/scratch"),
            ((saved, {"group": Group.WORKING}), ({}, {"group": Group.WAITING}), ({}, {"group": Group.WORKING, "prompted": True})),
            ((170, 55), (120, 40), (80, 24)),
            (False, True),
        ):
            view = self.view({11: "/run/ours", 12: folder}, told=told, only=12, **changes)
            view.board = as_board
            with self.subTest(folder=folder, changes=changes, size=(columns, rows), board=as_board):
                self.assertEqual((view.elsewhere, view.waits_elsewhere), (1, 0))
                self.assertEqual((signs.words(view), signs.tone(view), signs.known(view)), (signs.NOTHING, frames.SOFT, 0))
                said = self.page(view, columns, rows)
                self.assertIn("1 trial session waits: worker-12.", said)
                self.assertNotIn("1 waiting", said)

    def test_a_trial_that_gives_no_signal_is_not_counted_as_not_checked(self):
        for folder, silent in (("/tmp/scratch", 0), ("/run/scratch", 1)):
            with self.subTest(folder=folder):
                self.assertEqual(len(self.view({11: "/run/ours", 12: folder}, only=12, group=Group.UNKNOWN).unchecked()), silent)

    def test_a_very_low_window_keeps_its_rows_for_the_sessions_of_this_cockpit(self):
        for folder, (rows, named) in product(("/run/scratch", "/tmp/scratch"), ((10, False), (13, False), (14, True), (17, True))):
            view = self.view({11: "/run/ours", 12: folder}, only=12, group=Group.WAITING)
            with self.subTest(folder=folder, rows=rows):
                self.assertEqual("worker-12" in self.page(view, 80, rows), named and folder == "/run/scratch")
                self.assertIn("in another STEER-IT", self.page(view, 80, rows))

    def test_a_runtime_folder_with_a_very_long_name_does_not_stop_the_cockpit(self):
        for start, elsewhere in (("/run/scratch", 1), ("/tmp/scratch", 0)):
            began = time.monotonic()
            view = self.view({11: "/run/ours", 12: start + "/a" * 60000}, only=12, group=Group.WAITING)
            with self.subTest(start=start):
                self.assertEqual((view.elsewhere, view.waits_elsewhere), (1, elsewhere))
                self.assertLess(time.monotonic() - began, 8)

    def test_a_computer_without_a_usable_temporary_folder_still_counts_the_waits(self):
        with mock.patch.object(session, "tempfile", mock.Mock(**{"gettempdir.side_effect": FileNotFoundError})):
            for folder, waits in (("/run/scratch", 1), ("/tmp/scratch", 0)):
                with self.subTest(folder=folder):
                    self.assertEqual(self.view({11: "/run/ours", 12: folder}, only=12, group=Group.WAITING).waits_elsewhere, waits)

    def test_a_temporary_folder_that_is_the_whole_disk_makes_no_trial(self):
        with mock.patch.object(session, "tempfile", mock.Mock(**{"gettempdir.return_value": "/"})):
            self.assertEqual(self.view({11: "/run/ours", 12: "/run/scratch"}, only=12, group=Group.WAITING).waits_elsewhere, 1)

    def test_a_wait_in_a_real_second_steer_it_still_counts_beside_a_trial(self):
        for folder in ("/run/scratch", "/tmpfs/run", "tmp/run", "/run/tmp"):
            view = self.view({11: "/run/ours", 12: folder, 13: "/tmp/scratch", 14: "/tmp/other"}, group=Group.WAITING, text="", place="/far")
            view.rows = [replace(row, session=replace(row.session, group=Group.WORKING)) for row in view.rows]
            with self.subTest(folder=folder):
                self.assertEqual((view.waits_elsewhere, signs.words(view), signs.tone(view)), (1, "1 waiting in another STEER-IT", cockpit.ASKED))
                said = self.page(view, 170, 55)
                self.assertIn("worker-12 waits in another STEER-IT. STEER-IT cannot open it. It runs in the terminal pts/7. Folder: /far.", said)
                self.assertIn("2 trial sessions wait: worker-13, worker-14.", said)

    def test_many_waits_in_a_second_steer_it_are_counted_when_they_have_no_room(self):
        view = self.view({pid: "/run/scratch" for pid in range(12, 17)}, group=Group.WAITING, place="/far")
        self.assertEqual(view.waits_elsewhere, 5)
        self.assertIn("worker-12 waits in another STEER-IT. STEER-IT cannot open it. It runs in the terminal pts/7. Folder: /far. Also there: worker-13, worker-14, worker-15 and 1 more.", self.page(view, 170, 55))

    def test_a_name_and_a_folder_of_another_steer_it_are_cleaned_before_they_show(self):
        for folder in ("/run/scratch", "/tmp/scratch"):
            view = self.view({11: "/run/ours", 12: folder}, only=12, group=Group.WAITING, name="wor\x1b]0;planted\x07ker", place="/far\x1b[2J\n/away", attach_id="1a; rm")
            with self.subTest(folder=folder):
                said = "".join(line.text for line in scene.draw(view, [], crowds.NOW, 170, 55, [cockpit.Line("")], crowds.feed_of(View())).lines)
                self.assertFalse([letter for letter in said if ord(letter) < 32 or 127 <= ord(letter) < 160])
                self.assertNotIn("claude attach", said)
                self.assertIn("ker", said)

    def test_a_session_with_a_tab_in_this_cockpit_is_never_taken_for_another_one(self):
        view = self.view({12: "/run/scratch"}, tab=1)
        self.assertEqual([row.session.name for row in view.rows], ["worker-12"])
        self.assertEqual(view.elsewhere, 0)

    def test_a_session_whose_process_cannot_be_read_keeps_its_place(self):
        view = self.view({11: "/run/ours"}, pid=99)
        self.assertEqual([row.session.name for row in view.rows], ["worker-11"])
        self.assertEqual(view.elsewhere, 0)


class BottomLine(unittest.TestCase):
    def last(self, size: tuple[int, int], waiting: int, opened: int, asked: int, page: str = "") -> str:
        stage = staged(8, 3, *size, waiting)
        view = stage.view
        view.choose(view.rows[4].number)
        view.for_you, view.questions = opened, asked
        if page:
            setattr(view, page, True)
        return crowds.drawn(view, *size, stage.feed).lines[-1].text

    def test_an_open_task_is_named_at_its_key_in_every_view_and_size(self):
        cases = ((1, 1, "answer 1 question"), (2, 2, "answer 2 questions"), (1, 0, "1 task for you"), (12, 5, "12 tasks for you"))
        for size, waiting, page, (opened, asked, words) in product(((80, 24), (100, 30), *SIZES), (0, 2), ("", "board", "details", "changes"), cases):
            with self.subTest(size=size, waiting=waiting, page=page, words=words):
                self.assertIn(f"[f] {words}  ", self.last(size, waiting, opened, asked, page))

    def test_without_an_open_task_a_wide_window_still_names_the_key(self):
        for (size, waiting), page in product((((160, 45), 0), ((200, 58), 0), ((200, 58), 2)), ("", "board", "details", "changes")):
            with self.subTest(size=size, waiting=waiting, page=page):
                self.assertIn("[f] questions  ", self.last(size, waiting, 0, 0, page))

    def test_without_an_open_task_the_key_for_questions_takes_the_place_of_no_other_key(self):
        stage = staged(8, 3, 80, 24, 2)
        stage.view.choose(stage.view.rows[4].number)
        bar = team.keys(stage.view)
        others = [one for one in bar if one != cockpit.NO_QUESTION]
        self.assertEqual(len(others), len(bar) - 1)
        for room in range(20, 240):
            for keep in (lambda keys: [one for one in cockpit.kept_keys(keys, room, 5) if one != cockpit.NO_QUESTION], lambda keys: cockpit.key_lines(keys, room, 1)[0].text.replace(" [f] questions ", "")):
                self.assertEqual(keep(bar), keep(others), room)


if __name__ == "__main__":
    unittest.main()
