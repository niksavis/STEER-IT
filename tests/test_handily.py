import json
import os
import time
from unittest import mock

from steer_it import handily, person_box, watch
from steer_it.person_box import ANSWER, DECIDE, DO
from tests.test_cockpit_state import Cockpit, InAWorkspace
from tests.test_person_page import ENTER, F8, FOLDER, PLUM, SIGN_IN, Page

ASKS = {"id": 3, "kind": DECIDE, "title": "Which colour?", "options": ["Red", "Blue"], "recommended": 2, "takes_answer": True, "approval": {"option": 1, "text": "I approve: paint it"}}


class Files(Page):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"HANDILY_BOARDS_DIR": ""}))
        self.folder = person_box.root().parents[1] / "handily" / "boards"
        self.folder.mkdir(parents=True)

    def board(self, called, *tasks, **more):
        now = int(self.wall * 1000)
        listed = [{"asked_at": now - 120_000, "options": [], "recommended": None, **task} for task in tasks]
        whole = {"format": "handily.board", "v": 1, "writer": "handily-board", "vendor": "claude", "session": called, "name": "fig tree", "updated_at": now, "ended_at": None, "for_person": listed}
        return self.put(called, json.dumps({**whole, **more}))

    def put(self, session, text):
        place = self.folder / f"{session}.json"
        place.write_text(text)
        self.clock += handily.LOOK_EVERY
        return place

    def rows(self):
        self.page.refresh()
        return [(task.key, task.number, task.text) for task in self.page.asked]


class Shows(Files):
    def test_the_tasks_stand_in_the_list_with_kind_session_age_text_and_the_mark(self):
        self.board("plum-1", ASKS)
        self.board("fig-1", {"id": 1, "kind": DO, "title": "Turn the key"})
        self.add(PLUM, FOLDER)
        said = self.opens(80, 24)
        self.assertRegex(said, r"decide +plum +2m +\(handily\) Which colour\?")
        self.assertRegex(said, r"do +fig tree +2m +\(handily\) Turn the key")
        self.assertRegex(said, r"answer +plum +0?\S* +What is the name")
        self.assertIn("FOR YOU: 3", said)

    def test_the_front_page_names_them_too(self):
        self.board("plum-1", ASKS)
        for size in ((80, 24), (150, 46)):
            with self.subTest(size=size):
                self.assertIn("(handily) Which colour?", self.text(*size))

    def test_an_open_task_shows_its_options_and_that_it_is_answered_in_the_session(self):
        self.board("plum-1", ASKS)
        self.opens(80, 24)
        said = self.press(ENTER, size=(80, 24))
        for part in ("Which colour?", "[1]  Red", "[2]  Blue   recommended", "handily", "[Enter] opens"):
            self.assertIn(part, said)
        self.assertNotIn("I approve", said)

    def test_a_session_that_is_silent_is_named_as_closed_and_leaves_after_seven_days(self):
        now = int(self.wall * 1000)
        self.board("fig-1", ASKS, updated_at=now - 600_000)
        self.board("fig-2", ASKS, updated_at=now - 8 * 24 * 3_600_000)
        self.board("fig-3", ASKS, ended_at=now)
        self.assertEqual([key for key, *_ in self.rows()], ["handily-fig-1"])
        self.assertIn("fig tree (closed)", self.opens(110, 40))

    def test_a_task_leaves_the_list_when_handily_closed_it(self):
        self.board("plum-1", ASKS)
        self.assertEqual(len(self.rows()), 1)
        self.board("plum-1")
        self.assertEqual(self.rows(), [])

    def test_the_folder_of_handily_can_stand_in_another_place(self):
        other = self.folder.parent / "other"
        other.mkdir()
        self.board("plum-1", ASKS).rename(other / "plum-1.json")
        self.assertEqual(self.rows(), [])
        self.clock += handily.LOOK_EVERY
        with mock.patch.dict(os.environ, {"HANDILY_BOARDS_DIR": str(other)}):
            self.assertEqual(len(self.rows()), 1)


class Answers(Files):
    def test_no_key_answers_it_and_no_file_changes(self):
        place = self.board("plum-1", ASKS)
        before = place.read_bytes(), place.stat().st_mtime_ns, sorted(os.listdir(self.folder))
        self.opens(110, 40)
        for key in ("1", "2", "c", "x", "u"):
            with self.subTest(key=key):
                self.press(key)
                self.assertFalse(self.page.typing)
                self.assertEqual(len(self.page.asked), 1)
        self.assertIn("Answer it in its session", self.press("1"))
        self.assertEqual((place.read_bytes(), place.stat().st_mtime_ns, sorted(os.listdir(self.folder))), before)
        self.assertEqual(person_box.keys(), [])

    def test_enter_leads_to_the_session_once_the_task_is_shown(self):
        self.board("plum-1", ASKS)
        self.opens(80, 24)
        self.assertFalse(self.page.opens_its_session(ENTER))
        self.press(ENTER, size=(80, 24))
        self.assertTrue(self.page.opens_its_session(ENTER))
        self.view.tabs, chosen = True, []
        with mock.patch.object(self.view, "choose", side_effect=lambda number: chosen.append(number) or True):
            self.assertTrue(watch._to_the_asker(self.page, self.view))
        self.assertEqual(chosen, [next(row.number for row in self.view.rows if row.session.name == "plum")])

    def test_enter_on_a_task_of_steer_it_still_belongs_to_the_task(self):
        self.add(PLUM, SIGN_IN)
        self.opens(110, 40)
        self.press(ENTER)
        self.assertFalse(self.page.opens_its_session(ENTER))


class Refuses(Files):
    def test_each_file_of_another_form_is_named_and_counted_and_the_others_stay(self):
        self.board("plum-1", ASKS)
        self.board("a", ASKS, v=2)
        self.board("b", ASKS, v=2)
        self.board("b2", ASKS, v=True)
        self.board("c", ASKS, format="other")
        self.board("d", ASKS, writer="other")
        self.put("e", "x" * (handily.LARGEST + 1))
        self.put("f", "[" * 60_000)
        self.board("g", ASKS, session="plum-1")
        self.board("h", ASKS, updated_at=float("inf"))
        os.symlink(self.folder / "plum-1.json", self.folder / "i.json")
        os.mkfifo(self.folder / "j.json")
        said = self.opens(150, 46)
        self.assertEqual([key for key, *_ in self.rows()], ["handily-plum-1"])
        for part in ("handily: 3 files not read (another version)", "1 file not read (another format)", "1 file not read (another writer)", "1 file not read (over 64 KiB)", "5 files not read (not readable)"):
            self.assertIn(part, said)

    def test_the_page_names_them_also_when_no_task_is_open(self):
        self.board("a", ASKS, v=2)
        self.assertRegex(self.opens(80, 24), r"No session has a task for you\.[^/]*1 file not read \(another version\)")

    def test_a_file_that_is_read_in_the_middle_of_a_write_keeps_its_tasks_once(self):
        self.board("plum-1", ASKS)
        self.assertEqual(len(self.rows()), 1)
        self.put("plum-1", '{"format": "handily.bo')
        self.assertEqual(len(self.rows()), 1)
        self.clock += handily.LOOK_EVERY
        self.assertEqual(self.rows(), [])
        self.board("plum-1", ASKS)
        self.assertEqual(len(self.rows()), 1)

    def test_a_task_of_another_form_is_left_out_and_its_neighbours_stay(self):
        odd = [{**ASKS, "id": number} for number in (0, True, 1.5, "4", 10**9)] + [{**ASKS, "id": 9, "kind": "order"}, {**ASKS, "id": 9, "title": 7}, {**ASKS, "id": 9, "title": " "}]
        self.board("plum-1", *odd, {**ASKS, "asked_at": 10**400, "recommended": 7, "options": ["One", 2]}, {"id": 4, "kind": ANSWER, "title": "Which name?"})
        self.assertEqual([number for _, number, _ in self.rows()], [3, 4])
        self.assertEqual((self.page.asked[0].options, self.page.asked[0].recommended, self.page.asked[0].opened_at), ((), None, ""))

    def test_control_characters_and_secrets_never_reach_the_screen(self):
        self.board("fig-1", {**ASKS, "title": "Paint \x1b[31mit\u202e password=hunter2hunter2", "options": ["a\x1bb", "c"]}, name="fig\x1b[2J")
        said = self.opens(150, 46)
        for part in ("\x1b", "\u202e", "hunter2"):
            self.assertNotIn(part, said)

    def test_only_the_newest_two_hundred_files_are_read(self):
        for number in range(handily.MOST_FILES + 3):
            place = self.board(f"s{number}", ASKS)
            os.utime(place, (time.time() - number,) * 2)
        self.assertEqual(len(self.rows()), handily.MOST_FILES)
        self.assertIn("handily: 3 files not read (only the newest 200 are read)", self.page.boards.told)
        self.assertNotIn("handily-s202", {key for key, *_ in self.rows()})

    def test_a_file_is_read_again_only_when_it_changed_and_at_most_each_five_seconds(self):
        self.board("plum-1", ASKS)
        with mock.patch.object(handily, "_read", side_effect=handily._read) as read:
            self.rows()
            self.rows()
            self.clock += handily.LOOK_EVERY
            self.rows()
            self.assertEqual(read.call_count, 1)


class InTheCockpit(InAWorkspace):
    def test_enter_on_an_open_task_looks_for_the_tab_of_its_session(self):
        folder = self.root / "state" / "handily" / "boards"
        folder.mkdir(parents=True)
        now = int(time.time() * 1000)
        (folder / "fig-1.json").write_text(json.dumps({"format": "handily.board", "v": 1, "writer": "handily-board", "session": "fig-1", "name": "fig tree", "updated_at": now, "ended_at": None, "for_person": [ASKS]}))
        running = Cockpit(self, 24, 80)
        self.until(lambda: b"(handily) Which colour?" in running.shown, "the front page does not name the task")
        running.press(F8)
        self.seen_by_a_person(lambda screen: screen["page"] == "tasks")
        running.press(ENTER)
        self.until(lambda: b"you answer it in its session" in running.shown, "the task did not open")
        running.press(ENTER)
        self.until(lambda: b"This session is not in the list now" in running.shown, "Enter did not look for the session")
