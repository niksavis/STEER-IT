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

    def test_a_dropped_record_moves_neither(self):
        self.close("beside", close_resolution="wont-do")
        self.assertEqual(self.counts(), ((1, 2), 0))

    def closed(self, since: float, *sessions: str) -> dict[str, float]:
        holders = {"grove-a1.2": "W1", "grove-b2": "O1", "grove-a1.1": "W1", "grove-c3": "O1"}
        held = [{"id": record, "holder": {"session": name}} for record, name in holders.items()] + [{"id": "grove-a1"}]
        with mock.patch.object(goal.Ledger, "every", return_value=list(self.entries.values())), mock.patch.object(goal.Ledger, "held", return_value=held) as asked, mock.patch.object(needs, "projects_of", return_value=[]), mock.patch.object(needs, "workspace_of", return_value=self.root):
            found = progress.closed_since(self.root, sessions, since)
        self.asked = asked.call_count
        return found

    def test_the_newest_closed_task_of_each_named_session_since_a_time(self):
        self.assertEqual((self.closed(self.start, "W1", "O1"), self.asked), ({}, 0))
        self.assertEqual(self.closed(self.start - 7300, "W1", "O1"), {"W1": self.start - 3600, "O1": self.start - 7200})
        self.close("part")
        self.assertEqual(list(self.closed(self.start, "W1", "O1")), ["W1"])
        self.assertEqual(self.closed(self.start, "O1"), {})
        self.close("beside", close_resolution="wont-do")
        self.assertEqual(self.closed(self.start, "O1"), {})

    def test_no_workspace_and_a_tracker_that_cannot_be_read_finish_nothing(self):
        with mock.patch.object(needs, "workspace_of", return_value=None):
            self.assertEqual(progress.closed_since(self.root, ["W1"], 0.0), {})
        self.close("part")
        with mock.patch.object(needs, "workspace_of", return_value=self.root), mock.patch.object(needs, "projects_of", return_value=[]):
            with mock.patch.object(goal.Ledger, "every", side_effect=OSError("gone")):
                self.assertEqual(progress.closed_since(self.root, ["W1"], 0.0), {})
            with mock.patch.object(goal.Ledger, "every", return_value=list(self.entries.values())), mock.patch.object(goal.Ledger, "held", side_effect=OSError("gone")):
                self.assertEqual(progress.closed_since(self.root, ["W1"], 0.0), {})

    def test_a_project_without_a_goal_has_no_total(self):
        self.close("beside")
        self.assertEqual(self.counts("Ship it"), (None, 1))

    def test_a_tracker_that_cannot_be_read_is_named_and_is_not_an_empty_one(self):
        with mock.patch.object(goal.Ledger, "every", side_effect=OSError("gone")), mock.patch.object(needs, "projects_of", return_value=[]):
            found = progress.read(self.root, [], {}, {})
        self.assertEqual(found.empty("nothing yet"), "not read: grove")
        self.assertEqual(progress.Progress().empty("nothing yet"), "not read yet")
        self.assertEqual(progress.Progress(is_read=True).empty("nothing yet"), "nothing yet")


if __name__ == "__main__":
    unittest.main()
