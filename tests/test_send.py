import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import register, send
from tests.test_goal import FakeLedger

DAY = "2026-12-11"
NOW = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / ".basicly-tracker.toml").write_text('prefix = "plum"\n')
        (self.root / "orchard" / ".git").mkdir(parents=True)
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n')
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"), "BASICLY_USAGE_SNAPSHOT_DIR": str(self.root / "none")})
        environment.start()
        self.addCleanup(environment.stop)
        entries = mock.patch.object(register.claude, "_entries", return_value=[])
        entries.start()
        self.addCleanup(entries.stop)
        self.notes, self.written = [], []

    def ledger(self, root):
        return FakeLedger({"dev-1": ("orchestration-record: made-up", "in_progress")}, self.notes, self.written)

    def send(self, gate=True, **changes):
        given = {"order_": True, "to": "pear", "record": "plum-4", "goal_text": "Build plum-4.", "limits": "One PR.", "proof": "CI green.", "repo": "orchard", "purpose": None, "purpose_record": "", "seen": "5", "reopen": False, "decision": ""}
        given.update(changes)
        extra = {"gate": lambda root, repo, purpose, record: ("seven_day today: made-up", "")} if gate else {}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = send.run(**given, workspace=self.root, ledger=self.ledger, show=lambda repo, name: {"max_seq": 5, "status": "open", "fields": {"title": "made-up"}}, state=lambda repo, name: "open", now=NOW, **extra)
        return code, out.getvalue(), err.getvalue()

    def registered(self):
        path = register.path()
        return [json.loads(line)["record"] for line in path.read_text().splitlines()] if path.is_file() else []

    def refused(self, why, **changes):
        code, out, err = self.send(**changes)
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(why, err)
        self.assertEqual(self.registered(), [])


class Send(Case):
    def test_an_order_is_printed_not_sent_and_registered(self):
        code, out, err = self.send()
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "printed, not sent: steer send delivers only with --deliver. Send the order below to pear with SendMessage, or with your client's message tool.\nOrder to pear on plum-4.\nGoal: Build plum-4.\nLimits: One PR.; seven_day today: made-up\nExpected proof: CI green.\n")
        self.assertEqual(self.registered(), ["plum-4"])

    def test_fields_and_placeholders(self):
        self.refused("steer send --order refuses an incomplete message; give --goal", goal_text=" ")
        self.refused("steer send --order refuses --proof: it holds the placeholder 'TODO'", proof="TODO")

    def test_stop_words_need_the_stop_purpose(self):
        self.refused("steer send --order refuses a goal that stops, ends or hands over work without --purpose stop", goal_text="Hand over plum-4.")

    def test_a_stop_order_runs_the_stop_check(self):
        seen = []
        code, out, err = self.send(purpose="stop", purpose_record="plum-4", goal_text="Stop plum-4.", stop_order=lambda limits: seen.append(limits) or ["made-up warning"])
        self.assertEqual((code, seen), (0, ["One PR."]), err)
        self.assertIn("made-up warning", err)

    def test_the_record_must_be_read_first(self):
        self.refused("steer send --order refuses plum-4: --seen 4 is not its newest event 5", seen="4")

    def test_merge_text_needs_a_decision(self):
        self.refused("steer send --order refuses merge text without a decision: the order names gh pr merge 7; decide it with steer decide, then pass its entry stamp with --decision STAMP", goal_text="Run gh pr merge 7")

    def test_the_register_limit(self):
        for each in ("plum-1", "plum-2", "plum-3"):
            register.note("pear", each)
        code, out, err = self.send()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("steer send --order refuses: pear holds 3 open items (plum-1, plum-2, plum-3), at its limit of 3", err)

    def test_no_goal_of_today_is_refused_by_the_real_gate(self):
        code, out, err = self.send(gate=False)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("steer send --order refuses orchard: it has no goal of today. The owner confirms a goal first: steer goal set --repo orchard --goal TEXT --proof COMMAND", err)
        self.notes.append({"id": "dev-1#ev-1", "text": f"[goal {datetime.now(UTC).date().isoformat()} orchard]\nGoal: made-up\nProof: true"})
        code, out, err = self.send(gate=False)
        self.assertEqual(code, 0, err)
        self.assertIn("\nLimits: One PR.; today's stop unknown (no fresh usage snapshot); run steer pace\n", out)


if __name__ == "__main__":
    unittest.main()
