import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import register
from steer_it.session import SourceError


class Register(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "workspace"
        (self.root / ".steer-it").mkdir(parents=True)
        (self.root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n')
        (self.root / "orchard").mkdir()
        (self.root / "orchard" / ".basicly-tracker.toml").write_text('prefix = "plum"\n')
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(Path(folder.name) / "state")})
        environment.start()
        self.addCleanup(environment.stop)
        self.states = {}

    def state(self, repo, record):
        return self.states.get(record, "in_progress")

    def order(self, *records, to="pear"):
        for record in records:
            register.note(to, record, datetime(2026, 12, 10, tzinfo=UTC))

    def test_two_open_items_pass_and_three_refuse(self):
        self.order("plum-1", "plum-2")
        self.assertEqual(register.check(self.root, "pear", "plum-9", self.state, now_item=""), [])
        with self.assertRaises(SourceError) as refused:
            register.check(self.root, "pear", "plum-9", self.state, now_item="plum-3")
        self.assertEqual(str(refused.exception), "steer send --order refuses: pear holds 3 open items (plum-1, plum-2, plum-3), at its limit of 3 (2 in progress and 1 waiting); help one of them land first")

    def test_a_closed_item_frees_a_slot_and_is_marked(self):
        self.order("plum-1", "plum-2", "plum-3")
        self.states["plum-2"] = "closed"
        self.assertEqual(register.check(self.root, "pear", "plum-9", self.state, now_item=""), [])
        self.assertIn('{"to": "pear", "record": "plum-2", "closed": true}', register.path().read_text())
        self.states.pop("plum-2")
        self.assertEqual(register.count(self.root, "pear", "plum-9", self.state, now_item="")[0], ["plum-1", "plum-3"])

    def test_the_record_being_ordered_and_other_targets_do_not_count(self):
        self.order("plum-1", "plum-2", "plum-3")
        self.order("plum-4", "plum-5", "plum-6", to="fig")
        self.assertEqual(register.count(self.root, "pear", "plum-3", self.state, now_item="")[0], ["plum-1", "plum-2"])

    def test_an_item_with_an_unknown_prefix_warns(self):
        self.order("fig-1")
        self.assertEqual(register.check(self.root, "pear", "plum-9", self.state, now_item=""), ["steer send --order could not count fig-1 for pear: no ledger in the workspace has its prefix; the order is sent without it"])

    def test_the_current_item_comes_from_the_reported_state_of_the_newest_session_with_that_name(self):
        entries = [{"name": "pear", "sessionId": "old", "startedAt": 1}, {"name": "pear", "sessionId": "new", "startedAt": 2}]
        reported = {("claude", "new"): {"item": "plum-7 building"}, ("claude", "old"): {"item": "plum-1"}}
        with mock.patch.object(register.claude, "_entries", return_value=entries), mock.patch.object(register.saved_state, "as_saved", return_value=reported):
            self.assertEqual(register.current("pear"), "plum-7")
            self.assertEqual(register.current("fig"), "")

    def test_the_register_is_private(self):
        self.order("plum-1")
        self.assertEqual(os.stat(register.path()).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
