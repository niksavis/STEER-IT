import tempfile
import time
import unittest
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, needs, progress, scene, watch
from tests.test_attention import staged


def entry(record: str, status: str = "open", created: str = "2026-01-02T00:00:00+00:00") -> dict:
    return {"record": record, "status": status, "dates": {"created": created}, "fields": {"title": f"Title of {record}"}}


def free(record: str, priority: int = 2, **more: object) -> dict:
    return {"id": record, "project": "grove", "ready": True, "status": "open", "priority": priority, **more}


class NextOfTheGoal(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "grove"
        self.root.mkdir()
        (self.root / needs.VAULT).write_text('prefix = "grove"\n', encoding="utf-8")

    def next(self, records: list[dict], goal: str | None, words: str = "", unread: Collection[str] | None = ()) -> str | None:
        entries = [entry(one) for one in ("grove-a1", "grove-a1.7", "grove-a1.7.2", "grove-a1.7.3", "grove-a1.9", "grove-b2", "grove-old")]
        with mock.patch.object(progress, "_entries", return_value=entries), mock.patch.object(needs, "projects_of", return_value=[]):
            found = progress.read(self.root, records, {"grove": words}, {"grove": goal} if goal else {}, unread)
        return found.following.get("grove")

    def test_the_parent_in_brackets_does_not_open_the_whole_backlog(self):
        records = [free("grove-a1.9", 0), free("grove-a1.7.2")]
        words = "every record is under an anchor of acme-1: grove-a1.7 (grove-a1)"
        self.assertEqual(self.next(records, "Ship the gate (grove-a1.7)", words), "Title of grove-a1.7.2")

    def test_the_record_that_the_goal_names_is_the_next_task_itself(self):
        records = [free("grove-old", 0), free("grove-b2")]
        self.assertEqual(self.next(records, "Ship the gate grove-a1.7, then grove-b2", "yes"), "Title of grove-b2")

    def test_priority_decides_between_the_records_of_the_goal(self):
        records = [free("grove-a1.7.2", 3), free("grove-a1.7.3", 1), free("grove-old", 0)]
        self.assertEqual(self.next(records, "Ship the gate (grove-a1.7)"), "Title of grove-a1.7.3")

    def test_a_goal_without_a_free_record_says_so_and_names_no_old_record(self):
        held = free("grove-a1.7", 0, holder={"session": "W1"})
        self.assertEqual(self.next([held, free("grove-old", 0)], "Ship the gate (grove-a1.7)"), "the goal has no free record")

    def test_a_goal_that_names_no_record_shows_no_old_record(self):
        self.assertEqual(self.next([free("grove-old")], "Ship the gate"), "the goal has no free record")

    def test_a_goal_is_not_hidden_when_nothing_in_the_project_is_ready(self):
        self.assertEqual(self.next([], "Ship the gate (grove-a1.7)"), "the goal has no free record")

    def beside(self, goal: str, unread: Collection[str] | None = (), other: list[dict] | None = None) -> dict[str, str]:
        shop = self.root / "shop"
        shop.mkdir(exist_ok=True)
        (shop / needs.VAULT).write_text('prefix = "corner-shop"\nvault = "shop"\n', encoding="utf-8")
        entries = {"grove": [entry("grove-a1"), entry("grove-old")], "shop": other}
        records = [free("grove-old", 0), free("corner-shop-c3.1", project="corner-shop"), free("corner-shop-d4", 0, project="corner-shop")]
        with mock.patch.object(progress, "_entries", side_effect=lambda folder: entries[folder.name]), mock.patch.object(needs, "projects_of", return_value=["shop"]):
            return progress.read(self.root, records, {}, {"grove": goal}, unread).following

    def test_a_goal_that_names_a_record_of_another_project_shows_that_record(self):
        other = [entry("corner-shop-c3"), entry("corner-shop-c3.1"), entry("corner-shop-d4")]
        self.assertEqual(self.beside("Ship it (corner-shop-c3)", other=other)["grove"], "Title of corner-shop-c3.1")
        self.assertEqual(self.beside("Ship it (corner-shop-c3).", other=other)["shop"], "Title of corner-shop-d4")

    def test_a_goal_whose_records_were_not_read_is_not_called_without_a_free_record(self):
        for unread, other in ((("shop",), [entry("corner-shop-c3")]), ((), None)):
            with self.subTest(unread=unread):
                self.assertNotIn("grove", self.beside("Ship it (corner-shop-e5)", unread, other))
                self.assertNotIn("", self.beside("Ship it (grove-a1)", unread, other).values())
        self.assertEqual(self.beside("Ship it (corner-shop-e5)", (), [entry("corner-shop-c3")])["grove"], "the goal has no free record")

    def test_a_free_child_in_a_tracker_that_was_not_read_is_not_hidden_behind_the_sentence(self):
        child = entry("corner-shop-e5") | {"dependencies": [{"id": "grove-a1", "dependency_type": "parent-child"}]}
        self.assertEqual(self.beside("Ship it (grove-a1)", (), [child])["grove"], "the goal has no free record")
        self.assertNotIn("grove", self.beside("Ship it (grove-a1)", ("shop",), [child]))

    def test_a_record_in_a_tracker_that_the_cockpit_does_not_read_is_not_called_not_free(self):
        (self.root / "bare" / ".basicly" / "ledger").mkdir(parents=True)
        kept = {"grove": [entry("grove-b2")], "bare": [entry("bare-b2") | {"dependencies": [{"id": "grove-b2", "dependency_type": "parent-child"}]}]}
        cases = (("Ship the clean-up (bare-b2)", kept, None), ("Ship the clean-up (grove-a1)", kept, "the goal has no free record"), ("Ship it (grove-b2)", kept, None), ("Ship it (grove-a1)", kept | {"bare": None}, None))
        for goal, entries, expected in cases:
            with self.subTest(goal=goal), mock.patch.object(progress, "_entries", side_effect=lambda folder, entries=entries: entries[folder.name]), mock.patch.object(needs, "projects_of", return_value=["bare"]):
                found = progress.read(self.root, [], {}, {"grove": goal, "bare": "Ship it"}).following
                self.assertEqual(found.get("grove"), expected)
                self.assertNotIn("bare", found)

    def test_a_project_without_a_tracker_of_its_own_uses_the_one_of_the_workspace(self):
        records, goals = [free("grove-old", 0), free("grove-b2")], {"bare": "Ship it (grove-b2)"}
        for ready, unread, expected in ((records, (), "Title of grove-b2"), (records[:1], (), "the goal has no free record"), (records[:1], None, None), (records[:1], {str(self.root)}, None)):
            with self.subTest(expected=expected, unread=unread), mock.patch.object(progress, "_entries", return_value=[entry("grove-b2"), entry("grove-old")]), mock.patch.object(needs, "projects_of", return_value=["bare", "idle"]):
                found = progress.read(self.root, ready, {}, goals, unread).following
                self.assertEqual(found.pop("bare", None), expected)
                self.assertEqual(found, {"grove": "Title of grove-old"})

    def test_a_goal_says_nothing_when_the_workspace_has_no_tracker(self):
        (self.root / needs.VAULT).unlink()
        found = self.beside("Ship it (corner-shop-d4)", other=[entry("corner-shop-d4")])
        self.assertEqual(found, {"grove": "Title of corner-shop-d4", "shop": "Title of corner-shop-d4"})
        self.assertNotIn("grove", self.beside("Ship it (corner-shop-e5)", other=[entry("corner-shop-d4")]))

    def test_a_record_id_in_a_goal_is_read_whole(self):
        self.assertEqual(self.next([free("grove-b2")], "Ship it (grove-b2-x1)"), "the goal has no free record")
        for text in ("Ship it: grove-b2.", "Ship grove-b2.Then rest", "Ship **grove-b2**", "Ship grove-b2, now"):
            with self.subTest(text=text):
                self.assertEqual(self.next([free("grove-b2")], text), "Title of grove-b2")

    def test_without_a_goal_the_ready_list_decides(self):
        records = [free("grove-b2", 2), free("grove-old", 1)]
        self.assertEqual(self.next(records, None), "Title of grove-old")

    def test_records_that_were_not_read_are_not_called_no_free_record(self):
        for unread in ({str(self.root)}, None):
            with self.subTest(unread=unread):
                self.assertIsNone(self.next([], "Ship the gate (grove-a1.7)", unread=unread))

    def test_without_a_goal_and_without_a_ready_record_nothing_is_next(self):
        self.assertIsNone(self.next([], None))

    def test_the_front_page_and_the_board_say_that_the_goal_has_no_free_record(self):
        for as_board in (False, True):
            with self.subTest(board=as_board):
                stage = staged(3, 0, 160, 48)
                stage.view.board = as_board
                stage.view.progress = replace(stage.view.progress, following={stage.view.rows[0].project: progress.NONE_FREE}, is_read=True)
                text = " ".join(line.text for line in scene.draw(stage.view, [], stage.now, 160, 48, [cockpit.Line("")], stage.feed).lines)
                self.assertRegex(text, r"NEXT TASKS.*the goal has no free record")

    def test_the_cockpit_reads_the_next_task_with_the_goals_of_today(self):
        known = watch.Known()
        known.claims.records, known.claims.started_at, known.claims.dated = [free("grove-old", 0), free("grove-a1.7")], time.monotonic(), True
        known.goals.result = ("dev-1", {"grove": "Ship the gate (grove-a1.7)"}, [])
        entries = [entry(one) for one in ("grove-a1.7", "grove-old")]
        with (
            mock.patch.object(watch.Goals, "refresh"),
            mock.patch.object(watch.Claims, "refresh"),
            mock.patch.object(needs, "context", return_value=needs.Context({}, {}, [], [])),
            mock.patch.object(needs, "workspace_of", return_value=self.root),
            mock.patch.object(needs, "tracked", return_value=self.root),
            mock.patch.object(needs, "projects_of", return_value=[]),
            mock.patch.object(progress, "_entries", return_value=entries),
        ):
            known.read([])
            known.progress.reading.join(5)
        self.assertEqual(known.progress.result.following, {"grove": "Title of grove-a1.7"})


if __name__ == "__main__":
    unittest.main()
