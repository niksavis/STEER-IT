import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import goal, needs, progress


def entry(record: str, status: str = "open", at: float = 0.0, **fields: str) -> dict:
    dates = {"closed": datetime.fromtimestamp(at, UTC).isoformat()} if at else {}
    return {"record": record, "status": status, "dates": dates, "fields": {"title": record, **fields}}


class OneRule(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "grove"
        self.root.mkdir()
        (self.root / needs.VAULT).write_text('prefix = "grove"\n', encoding="utf-8")
        self.start = progress.midnight(time.time())
        self.entries = {
            "goal": entry("grove-a1"),
            "before": entry("grove-a1.1", "closed", self.start - 3600),
            "part": entry("grove-a1.2"),
            "beside": entry("grove-b2"),
            "older": entry("grove-c3", "closed", self.start - 7200),
        }

    def counts(self, words: str = "Ship it (grove-a1)") -> tuple[tuple[int, int] | None, int]:
        with mock.patch.object(progress, "_entries", return_value=list(self.entries.values())), mock.patch.object(needs, "projects_of", return_value=[]):
            found = progress.read(self.root, [], {"grove": words}, {})
        return found.done.get("grove"), found.since(self.start)["grove"]

    def close(self, name: str, **fields: str) -> None:
        self.entries[name] = entry(self.entries[name]["record"], "closed", time.time(), **fields)

    def test_a_closed_record_moves_the_total_and_today_by_one(self):
        self.assertEqual(self.counts(), ((1, 2), 0))
        self.close("beside")
        self.assertEqual(self.counts(), ((2, 3), 1))
        self.close("part")
        self.assertEqual(self.counts(), ((3, 3), 2))

    def test_who_took_a_task_is_read_in_a_project_that_keeps_its_own_ledger(self):
        shop = self.root / "Shop"
        (shop / needs.LEDGER).mkdir(parents=True)
        self.assertFalse(needs.keeps_its_own(shop))
        (shop / needs.LEDGER / "events").mkdir()
        taken = {self.root: [{"id": "grove-a1", "project": "grove"}], shop: [{"id": "shp-1", "project": "shp", "status": "in_progress", "holder": {"session": "fig"}}]}
        for broken in (False, True):
            def held(ledger, broken=broken):
                if broken and ledger.root == shop:
                    raise OSError("gone")
                return taken[ledger.root]

            with self.subTest(broken=broken), mock.patch.object(goal.Ledger, "held", held), mock.patch.object(needs, "projects_of", return_value=["Shop"]):
                records, _, unread = needs.records_of(self.root)
                _, (_, _, found, _) = needs.blocks(self.root, {}, records, unread or ())
                self.assertEqual(found and [entry["id"] for entry in found], None if broken else ["shp-1"])

    def test_a_task_that_names_no_listed_project_belongs_to_the_workspace(self):
        held, ready = {"id": "ws-1", "project": "ws", "status": "in_progress", "holder": {"session": "fig"}}, {"id": "ws-2", "project": "ws", "status": "open", "ready": True}
        for named, free in ((False, ["ws-2"]), (True, [])):
            if not named:
                (self.root / needs.VAULT).unlink()
            else:
                (self.root / needs.VAULT).write_text('prefix = "grove"\n', encoding="utf-8")
            with self.subTest(named=named), mock.patch.object(needs, "projects_of", return_value=["shop"]):
                found = needs.blocks(self.root, {}, [held, ready])
                self.assertEqual([(name, [one["id"] for one in taken or ()], [one["id"] for one in left]) for name, _, taken, left in found], [("grove", ["ws-1"], free), ("shop", [], [])])

    def test_a_dropped_record_moves_neither(self):
        self.close("beside", close_resolution="wont-do")
        self.assertEqual(self.counts(), ((1, 2), 0))

    def test_a_project_without_a_goal_has_no_total(self):
        self.close("beside")
        self.assertEqual(self.counts("Ship it"), (None, 1))

    def test_a_tracker_that_cannot_be_read_is_named_and_is_not_an_empty_one(self):
        with mock.patch.object(goal.Ledger, "every", side_effect=OSError("gone")), mock.patch.object(needs, "projects_of", return_value=[]):
            found = progress.read(self.root, [], {}, {})
        self.assertEqual(found.empty("nothing yet"), "not read: grove")
        self.assertEqual(progress.Progress().empty("nothing yet"), "not read yet")
        self.assertEqual(progress.Progress(is_read=True).empty("nothing yet"), "nothing yet")

    def tasks(self, **more: dict) -> progress.Tasks:
        with mock.patch.object(progress, "_entries", return_value=[*self.entries.values(), *more.values()]), mock.patch.object(needs, "projects_of", return_value=[]):
            return progress.read(self.root, [], {}, {}).tasks

    def test_a_named_task_below_a_named_task_counts_as_if_it_stood_alone_and_once(self):
        tasks = self.tasks(deep=entry("grove-a1.2.1", "closed"), deeper=entry("grove-a1.2.2"))
        self.assertEqual((tasks.count(["grove-a1"]).closed, tasks.count(["grove-a1"]).total), (2, 4))
        self.assertEqual((tasks.count(["grove-a1", "grove-a1.2"]).total, tasks.count(["grove-a1.2", "grove-a1.2.1"]).total), (4, 2))

    def test_a_named_task_with_nothing_below_counts_itself_and_a_dropped_one_does_not(self):
        self.close("part", close_resolution="wont-do")
        tasks = self.tasks()
        self.assertEqual(tasks.count(["grove-b2", "grove-c3"]), progress.Count(1, 2))
        self.assertEqual(tasks.count(["grove-a1.2"]), progress.Count(0, 0))

    def test_a_workspace_that_names_no_vault_counts_the_tasks_of_its_own_store(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / ".basicly" / "ledger").mkdir(parents=True)
            with mock.patch.object(progress, "_entries", return_value=[entry("fig-1"), entry("fig-2", "closed")]), mock.patch.object(needs, "projects_of", return_value=[]):
                found = progress.read(Path(root), [], {}, {})
        self.assertEqual((found.is_read, found.failed, found.done), (True, (), {}))
        self.assertEqual(found.tasks.count(["fig-1", "fig-2", "fig-3"]), progress.Count(1, 2, ("fig-3",)))

    def test_a_named_task_of_no_store_is_named_and_of_an_unread_store_has_no_number(self):
        self.assertEqual(self.tasks().count(["grove-b2", "plum-1"]), progress.Count(0, 1, ("plum-1",)))
        (self.root / "plum").mkdir()
        (self.root / "plum" / needs.VAULT).write_text('prefix = "plum"\n', encoding="utf-8")
        held = {self.root: list(self.entries.values()), self.root / "plum": None}
        with mock.patch.object(progress, "_entries", side_effect=held.get), mock.patch.object(needs, "projects_of", return_value=["plum"]):
            tasks = progress.read(self.root, [], {}, {}).tasks
        self.assertEqual([tasks.count([one]).is_read for one in ("grove-b2", "plum-1")], [True, False])


if __name__ == "__main__":
    unittest.main()
