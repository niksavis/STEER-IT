import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import copilot_usage

NOW = datetime(2026, 12, 17, 23, 0, tzinfo=UTC).timestamp()


def event(kind, total, at):
    return {"type": kind, "timestamp": at, "data": {"totalNanoAiu": total, "totalPremiumRequests": 1}}


class CopilotUsageTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [path.unlink() for path in sorted(self.home.rglob("*"), reverse=True) if path.is_file()])
        (self.home / "steer-it").mkdir()
        (self.home / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home), "XDG_STATE_HOME": str(self.home / "state")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reader = copilot_usage.Reader()

    def session(self, name, *events, stamp=NOW):
        folder = self.home / "session-state" / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "events.jsonl"
        path.write_text("".join(json.dumps(one) + "\n" for one in events))
        os.utime(path, (stamp, stamp))
        return path

    def test_no_folder_is_no_source_and_an_empty_one_spends_nothing(self):
        self.assertIsNone(self.reader.month(NOW))
        (self.home / "session-state").mkdir()
        month = self.reader.month(NOW)
        self.assertEqual((month.spent, month.sessions), (0.0, 0))
        self.assertEqual(datetime.fromtimestamp(month.resets_at, UTC), datetime(2027, 1, 1, tzinfo=UTC))

    def test_the_month_counts_only_what_each_session_spent_since_the_first(self):
        self.session("a", event("session.usage_checkpoint", 2 * 10**9, "2026-12-03T10:00:00Z"), event("session.shutdown", 3 * 10**9, "2026-12-03T11:00:00Z"))
        self.session("b", event("session.usage_checkpoint", 5 * 10**9, "2026-11-30T23:00:00Z"), event("session.shutdown", 7 * 10**9, "2026-12-01T01:00:00Z"))
        self.session("c", event("session.shutdown", 9 * 10**9, "2026-11-20T10:00:00Z"), stamp=NOW - 40 * 86400)
        self.session("d", event("assistant.message", 10**12, "2026-12-03T10:00:00Z"), '{"totalNanoAiu": broken')
        month = self.reader.month(NOW)
        self.assertEqual((month.spent, month.sessions), (5.0, 2))
        self.assertEqual(month.read_at, datetime(2026, 12, 3, 11, tzinfo=UTC).timestamp())

    def test_a_changed_file_is_read_again_and_an_unchanged_one_comes_from_memory(self):
        path = self.session("a", event("session.shutdown", 10**9, "2026-12-03T10:00:00Z"))
        self.assertEqual(self.reader.month(NOW).spent, 1.0)
        with mock.patch.object(copilot_usage, "_spent", side_effect=AssertionError):
            self.assertEqual(self.reader.month(NOW).spent, 1.0)
        path.write_text(json.dumps(event("session.shutdown", 4 * 10**9, "2026-12-03T12:00:00Z")) + "\n")
        os.utime(path, (NOW + 1, NOW + 1))
        self.assertEqual(self.reader.month(NOW).spent, 4.0)

    def test_a_deeply_nested_line_is_skipped(self):
        path = self.session("a", event("session.shutdown", 10**9, "2026-12-03T10:00:00Z"))
        path.write_text(path.read_text() + '{"totalNanoAiu": ' + "[" * 100000 + "]" * 100000 + "}\n")
        self.assertEqual(self.reader.month(NOW).spent, 1.0)

    def test_strange_totals_are_left_out(self):
        self.session("a", event("session.shutdown", -5, "2026-12-03T10:00:00Z"), event("session.shutdown", True, "2026-12-03T10:00:00Z"), event("session.shutdown", 10**30, "2026-12-03T10:00:00Z"), event("session.shutdown", 10**9, "not a time"))
        self.assertEqual(self.reader.month(NOW).spent, 0.0)


if __name__ == "__main__":
    unittest.main()
