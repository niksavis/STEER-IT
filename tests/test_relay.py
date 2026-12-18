import re
import unittest
from datetime import UTC, datetime, timedelta

from steerly import relay
from steerly.session import SourceError
from tests.test_decision import ACTION, HEAD, NOW, STAMP, relay as decided


class Merge(unittest.TestCase):
    def check(self, goal, notes, stamp=STAMP, now=NOW):
        return relay.check(notes, stamp, relay.merges(goal, "one PR", "CI green"), now)

    def note(self, **changes):
        return {"id": "dev-1#ev-1", "text": decided(**changes)}

    def test_an_order_without_merge_text_needs_no_decision(self):
        self.assertEqual(self.check("ship the fix", [], stamp=""), "")

    def test_merge_text_needs_a_decision(self):
        with self.assertRaises(SourceError) as refused:
            self.check(f"run {ACTION}", [], stamp="")
        self.assertEqual(str(refused.exception), f"steer-it send --order refuses merge text without a decision: the order names {ACTION}; decide it with steer-it decide, then pass its entry stamp with --decision STAMP")

    def test_the_decided_merge_passes(self):
        self.assertEqual(self.check(f"run {ACTION}; then report", [self.note()]), f"Decision: {STAMP} on the orchestration record")
        self.assertEqual(self.check(f"run gh pr merge 7 --repo made-up/orchard \\\n --merge --match-head-commit {HEAD}", [self.note()]), f"Decision: {STAMP} on the orchestration record")

    def test_another_merge_is_refused_by_name(self):
        other = ACTION.replace("--merge", "--squash")
        with self.assertRaisesRegex(SourceError, re.escape(f"the decision {STAMP} does not name {other} as a whole command in its exact action")):
            self.check(f"run {other}", [self.note()])

    def test_a_missing_voided_or_expired_decision_is_refused(self):
        with self.assertRaisesRegex(SourceError, "the orchestration record holds no decision with that entry stamp"):
            self.check(f"run {ACTION}", [])
        with self.assertRaisesRegex(SourceError, f"the decision {re.escape(STAMP)} was voided: the head moved$"):
            self.check(f"run {ACTION}", [self.note(), {"text": f"[void {STAMP}] the head moved"}])
        with self.assertRaisesRegex(SourceError, "expired at 2026-12-10T22:43\\+00:00; decide again"):
            self.check(f"run {ACTION}", [self.note()], now=NOW + timedelta(hours=1))
        with self.assertRaisesRegex(SourceError, "is in the future"):
            self.check(f"run {ACTION}", [self.note()], now=NOW - timedelta(minutes=20))
        self.assertTrue(self.check(f"run {ACTION}", [self.note(landed=True)], now=NOW + timedelta(days=3)).startswith("Decision: "))

    def test_unreadable_merge_text_is_refused(self):
        with self.assertRaisesRegex(SourceError, "it cannot read the merge text"):
            relay.merges("gh pr merge 7 --body 'open")


if __name__ == "__main__":
    unittest.main()
