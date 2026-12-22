import subprocess
import tempfile
import unittest
from pathlib import Path

from steer_it import bundle, order
from steer_it.session import SourceError

OPEN = {
    "status": "open",
    "max_seq": 7,
    "fields": {"title": "a made-up record", "description": "## Context\n\nline 1\nline 2\nline 3\nline 4\nline 5\nline 6"},
    "comment_log": [{"id": "plum-3#ev-1", "at": "2026-12-10T09:00:00Z", "text": "made-up " + "w" * 700}],
}
CLOSED = {**OPEN, "status": "closed", "dates": {"closed": "2026-12-09T10:00:00Z"}, "fields": {**OPEN["fields"], "close_reason": "shipped"}}


class Fields(unittest.TestCase):
    def test_the_order_text(self):
        self.assertEqual(order.text("pear", "plum-3", "ship it", "one PR", "tests pass"), "Order to pear on plum-3.\nGoal: ship it\nLimits: one PR\nExpected proof: tests pass")

    def test_a_missing_field_is_named(self):
        with self.assertRaisesRegex(SourceError, r"^steer send --order refuses an incomplete message; give --limits, --proof$"):
            order.text("pear", "plum-3", "ship it", " ", "")

    def test_each_placeholder_is_refused(self):
        for value in ("<goal>", "TODO later", "TBD", "a FIXME", "XXX"):
            with self.assertRaisesRegex(SourceError, r"refuses --goal: it holds the placeholder '.+'; send only a complete, checked text"):
                order.text("pear", "plum-3", value, "one PR", "tests pass")


class Seen(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n')
        (self.root / ".basicly-tracker.toml").write_text('prefix = "dev"\n')
        (self.root / "orchard").mkdir()
        (self.root / "orchard" / ".basicly-tracker.toml").write_text('prefix = "plum"\n')

    def check(self, shown, given="7", reopen=False):
        return order.seen(self.root, "plum-3", given, reopen, show=lambda repo, name: shown)

    def test_ledgers_are_found_by_prefix(self):
        self.assertEqual(order.ledgers(self.root), {"dev": self.root, "plum": self.root / "orchard"})

    def test_a_ledger_without_a_vault_is_found_by_the_prefix_of_its_records(self):
        for folder, prefix in ((self.root, "dev"), (self.root / "orchard", "pear")):
            (folder / ".basicly-tracker.toml").unlink()
            (folder / ".git").mkdir()
            self.assertEqual(order.ledgers(self.root).get(prefix), None)
            made = subprocess.run(bundle.tracker("create", "--prefix", prefix, "--title", "a made-up record"), cwd=folder, capture_output=True, text=True, timeout=60)
            self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        self.assertEqual(order.ledgers(self.root), {"dev": self.root, "pear": self.root / "orchard"})
        for folder, prefix in ((self.root / "orchard", "fig"), (self.root, "plum")):
            made = subprocess.run(bundle.tracker("create", "--prefix", prefix, "--title", "a made-up record"), cwd=folder, capture_output=True, text=True, timeout=60)
            self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        self.assertEqual(order.ledgers(self.root), {"dev": self.root, "plum": self.root, "pear": self.root / "orchard", "fig": self.root / "orchard"})
        (self.root / "orchard" / ".basicly-tracker.toml").write_text('prefix = "plum"\n')
        self.assertEqual(order.ledgers(self.root)["plum"], self.root / "orchard")

    def test_the_newest_event_passes(self):
        self.assertEqual(self.check(OPEN), [])

    def test_a_wrong_or_missing_seen_is_refused_with_the_read_back(self):
        for given, said in (("6", "--seen 6 is not its newest event 7"), ("", "no --seen")):
            with self.assertRaises(SourceError) as refused:
                self.check(OPEN, given)
            lines = str(refused.exception).splitlines()
            self.assertEqual(lines[0], f"steer send --order refuses plum-3: {said}. Read the record below, then run the order again with --seen 7.")
            self.assertEqual(lines[1:5], ["Record: plum-3 (open), newest event 7", "Title: a made-up record", "Description head:", "  ## Context"])
            self.assertEqual(len([line for line in lines if line.startswith("  ")]), 6)
            self.assertTrue(lines[-1].startswith("Newest comment: plum-3#ev-1 at 2026-12-10T09:00:00Z: made-up "))
            self.assertTrue(lines[-1].endswith(" ..."))

    def test_a_closed_record_needs_reopen(self):
        with self.assertRaisesRegex(SourceError, r"^steer send --order refuses plum-3: it was closed at 2026-12-09T10:00:00Z \(shipped\)\. Order a closed record only with --reopen\.\nRecord: plum-3 \(closed\)"):
            self.check(CLOSED)
        self.assertEqual(self.check(CLOSED, reopen=True), [])

    def test_an_unreadable_record_gives_a_warning(self):
        def broken(repo, name):
            raise OSError("no tracker")
        self.assertEqual(order.seen(self.root, "plum-3", "7", False, show=broken), ["steer send --order could not read plum-3: no tracker; the order is sent without the --seen check"])
        self.assertEqual(order.seen(self.root, "fig-1", "7", False, show=lambda r, n: OPEN), ["steer send --order could not read fig-1: no ledger in the workspace has its prefix; the order is sent without the --seen check"])


if __name__ == "__main__":
    unittest.main()
