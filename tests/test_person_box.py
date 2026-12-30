import contextlib
import json
import os
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from steer_it import codex, person_box, seen, session
from steer_it.person_box import ANSWER, DECIDE, DO, NO_SESSION, Task

FIG = "claude-fig-1"
THREAD = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"
OTHER = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0002"


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.root = person_box.root()

    def old(self, name="ws-1", **changed):
        saved = {"record": name, "question": "Which lane?", "opened_at": "2026-12-16T09:00:00+00:00", "session": "fig-1", "choices": [{"id": "1", "text": "a"}, {"id": "2", "text": "b"}], "recommended": "2"}
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / f"{name}.json").write_text(json.dumps({key: value for key, value in (saved | changed).items() if value is not None}))
        person_box.move_old()

    def ended(self, place):
        saved = json.loads((place / person_box.ABOUT).read_text())
        (place / person_box.ABOUT).write_text(json.dumps({**saved, "pid_start": 1}))
        return place.name


class Old(Store):
    def test_an_old_question_goes_into_the_box_of_its_session_and_the_file_is_kept(self):
        self.old()
        self.assertEqual(person_box.every(), [Task(DECIDE, "Which lane?", options=("a", "b"), recommended=2, record="ws-1", opened_at="2026-12-16T09:00:00+00:00", key=FIG, number=1)])
        self.assertTrue((self.root / person_box.OLD / "ws-1.json").is_file())
        self.assertFalse((self.root / "ws-1.json").exists())
        self.old()
        self.assertEqual(len(person_box.every()), 1)

    def test_an_old_question_without_a_session_and_one_that_no_kind_fits_still_wait(self):
        self.old(session=None)
        self.old("ws-2", choices=[{"id": "1", "text": "only"}])
        self.old("ws-3", choices=None, recommended=None)
        found = {task.record: task for task in person_box.every()}
        self.assertEqual(found["ws-1"].key, NO_SESSION)
        self.assertEqual((found["ws-2"].kind, found["ws-2"].why, found["ws-2"].recommended), (ANSWER, "Options: only", None))
        self.assertEqual((found["ws-3"].kind, found["ws-3"].why), (ANSWER, ""))

    def test_a_closed_or_damaged_old_file_gives_no_task_and_is_kept(self):
        for number, changed in enumerate(({"closed_at": "x"}, {"resolved": {"id": "1"}}, {"question": 5}, {"question": " "}, {"record": "../x"}, {"session": "../../x"}, {"session": 5}), start=1):
            self.old(f"ws-{number}", **changed)
        self.assertEqual([task.record for task in person_box.every()], ["ws-7"])
        self.assertEqual(len(list((self.root / person_box.OLD).iterdir())), 7)


class Files(Store):
    def test_a_link_a_pipe_a_folder_a_large_and_a_strange_file_are_no_task_and_stop_nothing(self):
        good = person_box.add(FIG, Task(DO, "Restart it", commands=("steer",)))
        folder = self.root / FIG / person_box.TASKS
        saved = json.loads((folder / "1.json").read_text())
        (folder / "2.json").symlink_to(folder / "1.json")
        os.mkfifo(folder / "3.json")
        (folder / "4.json").mkdir()
        (folder / "5.json").write_text(json.dumps({**saved, "why": "x" * person_box.LARGEST}))
        for number, damaged in enumerate(({"commands": ["ls\nrm x"]}, {"commands": ["\u202els"]}, {"commands": ["x"] * 9}, {"commands": "ls"}, {"kind": ANSWER}, {"kind": []}, {"options": ["a", "b"]}, {"recommended": True}, {"record": "x y"}, {"text": ""}), start=6):
            (folder / f"{number}.json").write_text(json.dumps({**saved, **damaged}))
        (folder / "16.json").write_text("[" * 20_000)
        (folder / "0.json").write_text(json.dumps(saved))
        (folder / "x.json").write_text(json.dumps(saved))
        began = time.monotonic()
        self.assertEqual(person_box.tasks(FIG), [good])
        self.assertLess(time.monotonic() - began, 5)

    def test_a_link_in_the_place_of_a_box_is_no_box(self):
        person_box.add(FIG, Task(DO, "Restart it"))
        (self.root / "claude-plum").symlink_to(self.root / FIG)
        self.assertEqual(person_box.keys(), [FIG])

    def test_a_session_that_writes_too_much_shows_fifty_tasks(self):
        name = person_box.begin("codex").name
        folder = self.root / name / person_box.TASKS
        for number in range(1, 71):
            (folder / f"{number}.json").write_text(json.dumps(person_box._raw(Task(DO, "x"))))
        self.assertEqual([task.number for task in person_box.tasks(name)], list(range(1, 51)))

    def test_an_open_task_of_a_claude_session_stays_when_many_later_ones_were_closed(self):
        first = person_box.add(FIG, Task(ANSWER, "Which lane?"))
        done = json.dumps(person_box._raw(Task(DO, "later", closed=(("how", "closed"), ("at", person_box.stamp_now())))))
        for number in range(2, person_box.MOST_FILES + 10):
            (self.root / FIG / person_box.TASKS / f"{number}.json").write_text(done)
        self.assertEqual(person_box.tasks(FIG)[0], first)

    def test_no_old_question_is_lost_or_stops_the_others_when_there_are_many(self):
        for number in range(1, 53):
            self.old(f"ws-{number}")
        self.assertEqual({task.record for task in person_box.tasks(FIG)}, {f"ws-{number}" for number in range(1, 53)})
        with self.assertRaisesRegex(session.SourceError, "50 tasks"):
            person_box.add(FIG, Task(DO, "one more"))

    def test_a_number_is_used_once_also_after_the_task_is_gone(self):
        with mock.patch.object(seen, "now", return_value=seen.now() - person_box.KEPT_FOR - timedelta(hours=1)):
            person_box.close(person_box.add(FIG, Task(DO, "old")), person_box.CLOSED)
        (person_box.make(FIG) / person_box.GIVEN / "1-abc.json").write_text("{}")
        self.assertEqual(person_box.add(FIG, Task(DO, "new")).number, 2)
        self.assertEqual(person_box.add(FIG, Task(DO, "newer")).number, 3)
        self.assertEqual([task.number for task in person_box.tasks(FIG)], [2, 3])

    def test_the_last_number_is_not_used_again_when_all_tasks_are_old(self):
        with mock.patch.object(seen, "now", return_value=seen.now() - person_box.KEPT_FOR - timedelta(hours=1)):
            person_box.close(person_box.add(FIG, Task(DO, "old")), person_box.CLOSED)
        self.assertEqual(person_box.add(FIG, Task(DO, "new")).number, 2)
        self.assertEqual([task.number for task in person_box.tasks(FIG)], [2])

    def test_the_digest_changes_with_each_text_that_the_person_reads(self):
        task = person_box.add(FIG, Task(DO, "Restart it", commands=("steer",)))
        for changed in ({"text": "x"}, {"commands": ("ls",)}, {"why": "x"}, {"kept": "x"}):
            self.assertNotEqual(person_box.change(task, **changed).digest, task.digest)
        self.assertEqual(person_box.close(task, person_box.CLOSED).digest, task.digest)

    def test_the_stamp_changes_with_a_new_a_changed_and_an_answered_task(self):
        stamps = [person_box.stamp()]
        task = person_box.add(FIG, Task(DO, "Restart it"))
        stamps.append(person_box.stamp())
        person_box.close(task, person_box.CLOSED)
        stamps.append(person_box.stamp())
        person_box.write(self.root / FIG / person_box.GIVEN / "1.json", {})
        stamps.append(person_box.stamp())
        self.assertEqual(len(set(stamps)), 4)


class CodexBox(Store):
    def begin(self, thread="", tool="codex"):
        return person_box.begin(tool, thread)

    def session(self, thread, kind):
        return session.Session(session.Group.IDLE, "codex", "fig", "/work", "", None, id=thread, kind=kind)

    def test_a_codex_session_finds_its_box_again_by_the_thread_that_was_seen(self):
        place = self.begin()
        person_box.add(place.name, Task(DO, "Restart it"))
        person_box.holds(place.name, [THREAD])
        self.ended(place)
        self.assertEqual(person_box.conversations(place.name), [THREAD])
        self.assertEqual(self.begin(THREAD), place)
        self.assertNotEqual(self.begin(OTHER), place)

    def test_a_box_that_a_running_session_has_is_given_to_no_second_one(self):
        place = self.begin(THREAD)
        person_box.add(place.name, Task(DO, "Restart it"))
        second = self.begin(THREAD)
        self.assertNotEqual(second, place)
        person_box.add(second.name, Task(DO, "Read it"))
        for each in (place, second):
            self.ended(each)
        self.assertEqual(self.begin(THREAD), place)

    def test_a_box_belongs_to_the_first_conversation_of_its_window(self):
        window = self.begin()
        person_box.add(window.name, Task(DO, "private of one"))
        person_box.holds(window.name, [THREAD])
        person_box.holds(window.name, [THREAD, OTHER])
        self.assertEqual(person_box.conversations(window.name), [THREAD, OTHER])
        self.ended(window)
        self.assertNotEqual(self.begin(OTHER), window)
        self.assertEqual(self.begin(THREAD), window)

    def test_a_session_that_holds_the_thread_of_another_one_does_not_get_its_place(self):
        victim, other = self.begin(), self.begin()
        person_box.add(victim.name, Task(DO, "victim private words"))
        person_box.holds(victim.name, [THREAD])
        person_box.add(other.name, Task(DO, "later"))
        person_box.holds(other.name, [THREAD])
        self.ended(victim)
        self.ended(other)
        self.assertEqual(self.begin(THREAD), victim)

    def test_a_box_whose_first_sight_shows_two_threads_belongs_to_none(self):
        place = self.begin()
        person_box.add(place.name, Task(DO, "Restart it"))
        person_box.holds(place.name, [THREAD, OTHER])
        self.ended(place)
        self.assertNotIn(place, (self.begin(THREAD), self.begin(OTHER)))

    def test_an_empty_box_of_an_ended_session_goes_and_one_with_a_task_stays(self):
        empty, full = self.begin(), self.begin()
        person_box.add(full.name, Task(DO, "Restart it"))
        for place in (empty, full):
            self.ended(place)
        (empty / person_box.TASKS / ".git").mkdir()
        now = self.begin("fig-1", "copilot")
        self.assertEqual(person_box.keys(), sorted([full.name, now.name]))

    def test_a_start_that_was_cut_off_loses_no_task_and_no_answer(self):
        real = person_box._put_down
        for step in range(8):
            with self.subTest(step):
                place, left = self.begin(f"fig-{step}", "copilot"), [step]
                for text in ("one", "two"):
                    person_box.add(place.name, Task(DO, text))
                    person_box.write(place / person_box.GIVEN / f"1-{text.encode().hex():a<32}.json", {"text": text})
                before = person_box.tasks(place.name)
                self.ended(place)

                def cut(*given, left=left):
                    left[0] -= 1
                    if left[0] < 0:
                        raise KeyboardInterrupt
                    return real(*given)

                with mock.patch.object(person_box, "_put_down", cut), contextlib.suppress(KeyboardInterrupt):
                    self.begin(f"fig-{step}", "copilot")
                self.begin("other", "copilot")
                self.assertEqual(self.begin(f"fig-{step}", "copilot"), place)
                self.assertEqual(person_box.tasks(place.name), before)
                self.assertEqual(len(list((place / person_box.GIVEN).iterdir())), 2)
                self.assertEqual({each.name for each in place.iterdir()}, {*person_box.PARTS, person_box.ABOUT})

    def test_a_folder_of_the_session_before_that_cannot_be_deleted_goes_aside_and_nothing_strange_comes_along(self):
        place = self.begin("fig-1", "copilot")
        person_box.add(place.name, Task(DO, "Restart it"))
        (place / person_box.TASKS / "deep").mkdir()
        (place / person_box.TASKS / "deep" / "x").write_text("x")
        (place / person_box.TASKS / "7.json").symlink_to(place / person_box.TASKS / "1.json")
        self.assertEqual(self.begin("fig-1", "copilot"), place)
        self.assertEqual([each.name for each in (place / person_box.TASKS).iterdir()], ["1.json"])
        self.assertEqual([each.name.rpartition(".")[0] for each in (self.root / person_box.OLD).iterdir()], [f"{place.name}.tasks.before"])
        self.assertEqual(person_box.keys(), [place.name])

    def test_a_broken_folder_of_one_session_stops_no_start_and_loses_nothing(self):
        deep = '{"text": ' + "[" * 3000 + "]" * 3000 + "}"
        for name, spoil in (
            ("nested", lambda folder: (folder / "5.json").write_text(deep)),
            ("closed", lambda folder: folder.chmod(0)),
            ("read-only", lambda folder: folder.chmod(0o555)),
            ("closed-file", lambda folder: (folder / "1.json").chmod(0)),
        ):
            with self.subTest(name):
                place = self.begin(name, "copilot")
                person_box.add(place.name, Task(DO, "Restart it"))
                person_box.add(place.name, Task(DO, "Read it"))
                spoil(place / person_box.TASKS)
                self.ended(place)
                self.assertTrue(self.begin("other", "copilot"))
                self.assertEqual(self.begin(name, "copilot"), place)
                self.assertTrue(self.begin("other", "copilot"))
                self.assertEqual([task.text for task in person_box.tasks(place.name)], ["Read it"] if name == "closed-file" else ["Restart it", "Read it"])
        self.assertEqual([sorted(each.name for each in folder.iterdir()) for folder in (self.root / person_box.OLD).iterdir()], [["1.json", "2.json"]])

    def test_a_start_that_cannot_write_deletes_no_task(self):
        place = self.begin("fig-1", "copilot")
        person_box.add(place.name, Task(DO, "Restart it"))
        before = person_box.tasks(place.name)
        self.ended(place)
        with mock.patch.object(person_box, "_put_down", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            self.begin("fig-1", "copilot")
        self.assertTrue(self.begin("other", "copilot"))
        self.assertEqual(self.begin("fig-1", "copilot"), place)
        self.assertEqual(person_box.tasks(place.name), before)

    def test_the_cockpit_notes_the_thread_of_the_process_in_the_wall(self):
        place = self.begin()
        one, helper = (self.session(thread, kind) for thread, kind in ((THREAD, session.Kind.WINDOW), (OTHER, session.Kind.STARTED)))
        with mock.patch.object(codex.lifecycle, "ancestors", return_value=[7, os.getpid(), 1]):
            codex._note_boxes({one: 999_999, helper: 999_998})
        self.assertEqual(person_box.conversations(place.name), [THREAD])
        with mock.patch.object(codex.lifecycle, "ancestors", return_value=[1]):
            codex._note_boxes({self.session(OTHER, session.Kind.WINDOW): 999_997})
        self.assertEqual(person_box.conversations(place.name), [THREAD])

    def test_a_name_gives_the_thread_only_when_it_is_the_newest_name_of_one_thread(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(codex, "_home", return_value=Path(home)), mock.patch.object(codex.consent, "read_sessions", return_value=True) as reads:
            rows = [(THREAD, "fig"), (OTHER, "fig"), (OTHER, "plum")]
            (Path(home) / "session_index.jsonl").write_text("".join(json.dumps({"id": thread, "thread_name": name}) + "\n" for thread, name in rows))
            self.assertEqual([codex._thread(name) for name in ("fig", "plum", "pear", OTHER)], [THREAD, OTHER, "", OTHER])
            with (Path(home) / "session_index.jsonl").open("a") as index:
                index.write(json.dumps({"id": OTHER, "thread_name": "fig"}) + "\n")
            self.assertEqual(codex._thread("fig"), "")
            reads.return_value = False
            self.assertEqual([codex._thread(name) for name in ("plum", OTHER)], ["", OTHER])


if __name__ == "__main__":
    unittest.main()
