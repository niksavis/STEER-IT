import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, copilot, privacy
from steer_it.cockpit import View
from steer_it.session import QUIET_AFTER, Group, Kind, Session, quiet
from steer_it.stage import Stage
from tests import test_attention, test_lower
from tests import test_team as crowds

NOW = crowds.NOW


def at(minutes: float) -> str:
    return datetime.fromtimestamp(NOW - 60 * minutes, UTC).isoformat().replace("+00:00", "Z")


def call(name: str, minutes: float | None, **more: object) -> dict:
    record = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": {"description": f"{name} of the pages"}}]}, **more}
    return record if minutes is None else {**record, "timestamp": at(minutes)}


def result(minutes: float, **more: object) -> dict:
    return {"type": "user", "timestamp": at(minutes), "message": {"content": [{"type": "tool_result", "content": "ok"}]}, **more}


class Life(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.root = Path(made.name)
        reads = mock.patch("steer_it.consent.read_sessions", return_value=True)
        self.reads = reads.start()
        self.addCleanup(reads.stop)
        chosen = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": made.name})
        chosen.start()
        self.addCleanup(chosen.stop)

    def working(self, records: list[dict]) -> Session:
        place = self.root / "projects" / "orchard" / "one.jsonl"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("\n".join(json.dumps(record) for record in records))
        found = claude._session({"pid": 1, "sessionId": "one", "name": "kiwi", "status": "busy", "cwd": "/orchard"}, {}, set())
        assert found is not None
        return found

    def test_the_last_action_has_its_own_time_and_the_newest_record_is_the_sign_of_life(self):
        found = self.working([call("Read", 50), result(49), call("Bash", 40), result(12), {"type": "progress", "timestamp": at(5)}])
        self.assertEqual((found.action, found.acted, found.active), ("Bash: Bash of the pages", NOW - 2400, NOW - 300))

    def test_without_a_time_in_the_record_no_time_is_guessed(self):
        found = self.working([call("Bash", None)])
        self.assertEqual((found.action, found.acted, found.active), ("Bash: Bash of the pages", None, None))
        self.assertIsNone(quiet(found, NOW))

    def test_without_consent_no_time_is_read(self):
        self.reads.return_value = False
        found = self.working([call("Bash", 40)])
        self.assertEqual((found.action, found.acted, found.active), ("", None, None))

    def test_a_working_session_is_quiet_after_thirty_minutes_without_a_sign_of_life(self):
        works = Session(Group.WORKING, "claude", "kiwi", "", "", NOW - 9000, active=NOW - QUIET_AFTER)
        self.assertEqual(quiet(works, NOW), QUIET_AFTER)
        self.assertIsNone(quiet(works, NOW - 1))
        self.assertIsNone(quiet(replace(works, since=NOW - 60), NOW))
        for group in (Group.IDLE, Group.UNKNOWN, Group.WAITING, Group.STOPPED):
            self.assertIsNone(quiet(replace(works, group=group), NOW))

    def test_codex_and_copilot_tell_their_last_sign_of_life(self):
        rollout = self.root / "rollout.jsonl"
        started = {"type": "event_msg", "timestamp": at(40), "payload": {"type": "task_started"}}
        rollout.write_text("\n".join(json.dumps(one) for one in (started, {"type": "response_item", "timestamp": at(3), "payload": {}})))
        self.assertEqual(codex._state(rollout), (Group.UNKNOWN, "", NOW - 2400, NOW - 180))
        folder = self.root / "one"
        folder.mkdir()
        (folder / "events.jsonl").write_text(json.dumps({"type": "tool.execution_start", "timestamp": at(7), "data": {}}))
        self.assertEqual(copilot._session(folder, os.getpid()).active, NOW - 420)

    def test_a_hidden_session_hides_its_times_too(self):
        session = Session(Group.UNKNOWN, "codex", "kiwi", "", "", None, kind=Kind.WINDOW, active=NOW, acted=NOW)
        shown = privacy._shown(session, True, False)
        self.assertEqual((shown.active, shown.acted), (None, None))

    def test_both_areas_name_a_quiet_session_and_the_age_of_its_last_action(self):
        made = [(Session(Group.WORKING, "claude", "kiwi", "", "", NOW - 9000, id="kiwi", action="Bash: build the pages", acted=NOW - 2400, active=NOW - 2400), {}), *crowds.crowd(3, 0)[1:]]
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            view = crowds.view_of(made)
            view.choose(next(row.number for row in view.rows if row.name == "kiwi"))
            stage = test_lower.with_usage(Stage(view, crowds.feed_of(View()), NOW, columns, rows))
            above = "\n".join(test_attention.drawn(stage)[0])
            self.assertIn("1 quiet", above)
            self.assertIn("quiet 40m, last action: Bash: build the pages, 40m ago", above)
            self.assertIn("40m", test_lower.drawn(stage)[0])


if __name__ == "__main__":
    unittest.main()
