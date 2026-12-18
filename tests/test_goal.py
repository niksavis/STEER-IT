import tempfile
import unittest
from pathlib import Path

from steerly import goal
from steerly.session import SourceError

DAY = "2026-12-10"


class FakeLedger:
    def __init__(self, records, notes, written):
        self.records = records
        self.notes = notes
        self.written = written

    def active(self):
        return [{"record": name, "fields": {"title": title}} for name, (title, state) in self.records.items() if state in goal.ACTIVE]

    def show(self, name):
        if name not in self.records:
            raise SourceError("no such record")
        return {"status": self.records[name][1], "comment_log": self.notes if name == "dev-1" else []}

    def comment(self, name, text):
        self.written.append((name, text))


class Gate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("orchard", "grove"):
            (self.root / name / ".git").mkdir(parents=True)
        self.notes = []
        self.written = []
        self.workspace = {"dev-1": ("orchestration-record: made-up", "in_progress"), "dev-2": ("other", "open")}
        self.project = {"plum-4": ("red CI", "open"), "plum-5": ("done", "closed")}

    def ledger(self, root):
        return FakeLedger(self.workspace if root == self.root else self.project, self.notes, self.written)

    def gate(self, repo="orchard", purpose=None, record=""):
        return goal.check(self.root, repo, purpose, record, ledger=self.ledger, scan=lambda line: None, day=DAY)

    def goal_note(self, repo, day=DAY):
        self.notes.append({"id": f"dev-1#ev-{len(self.notes) + 1}", "text": f"[goal {day} {repo}]\nGoal: made-up\nProof: true"})

    def exempt_note(self, repo="grove"):
        self.notes.append({"id": f"dev-1#ev-{len(self.notes) + 1}", "text": f"[exempt {DAY} {repo} repair plum-4]\nCommand: orch send --order\nUse: 1 of 3"})

    def test_a_goal_of_today_passes_without_a_note(self):
        self.goal_note("orchard")
        self.assertEqual(self.gate(), "")
        self.assertEqual(self.written, [])

    def test_no_goal_of_today_is_refused_with_the_hint(self):
        self.goal_note("orchard", day="2026-12-09")
        self.goal_note("grove")
        with self.assertRaises(SourceError) as refused:
            self.gate()
        self.assertEqual(str(refused.exception), "steer-it send --order refuses orchard: it has no goal of today. The owner confirms a goal first: steer-it goal set --repo orchard --goal TEXT --proof COMMAND. Only the repair of a red CI run or a stop order passes without one: add --purpose repair|stop --purpose-record ID, at most 3 times a day")

    def test_an_exempt_use_writes_the_shared_note(self):
        self.exempt_note()
        self.assertEqual(self.gate(purpose="repair", record="plum-4"), "[exempt 2026-12-10 orchard repair plum-4]\nCommand: steer-it send --order\nUse: 2 of 3")
        self.assertEqual(self.written, [("dev-1", "[exempt 2026-12-10 orchard repair plum-4]\nCommand: steer-it send --order\nUse: 2 of 3")])

    def test_a_fourth_exempt_use_today_is_refused(self):
        for _ in range(3):
            self.exempt_note()
        with self.assertRaisesRegex(SourceError, r"^steer-it send --order refuses a fourth exempt use today: 3 were used \(dev-1#ev-1, dev-1#ev-2, dev-1#ev-3\)\. The owner confirms a goal of today first: steer-it goal set --repo orchard"):
            self.gate(purpose="stop", record="plum-4")
        self.assertEqual(self.written, [])

    def test_a_closed_unknown_or_missing_purpose_record_is_refused(self):
        for record in ("plum-5", "plum-9"):
            with self.assertRaisesRegex(SourceError, f"^steer-it send --order refuses --purpose-record {record}: it is no open record of orchard or of the workspace ledger$"):
                self.gate(purpose="repair", record=record)
        with self.assertRaisesRegex(SourceError, "refuses --purpose repair without --purpose-record"):
            self.gate(purpose="repair", record=" ")
        self.assertEqual(self.gate(purpose="repair", record="dev-2").splitlines()[0], "[exempt 2026-12-10 orchard repair dev-2]")

    def test_the_project_must_be_named_and_be_a_repository(self):
        with self.assertRaisesRegex(SourceError, r"^steer-it send --order refuses: name the project with --repo NAME; it must have a goal of today \(steer-it goal set --repo NAME"):
            self.gate(repo="")
        with self.assertRaisesRegex(SourceError, "^--repo fig: it is not a git repository of the workspace$"):
            self.gate(repo="fig")

    def test_exactly_one_orchestration_record(self):
        self.workspace["dev-3"] = ("orchestration-record: second", "open")
        with self.assertRaisesRegex(SourceError, "found 2 active records whose title starts with 'orchestration-record:': dev-1, dev-3; exactly one must match"):
            self.gate()

    def test_spend_uses_its_own_refusal_and_spends_even_with_a_goal(self):
        self.goal_note("orchard")
        with self.assertRaisesRegex(SourceError, "^pace stop$"):
            goal.spend(self.root, "orchard", None, "", "pace stop", ledger=self.ledger, scan=lambda line: None, day=DAY)
        self.assertTrue(goal.spend(self.root, "orchard", "stop", "plum-4", "pace stop", ledger=self.ledger, scan=lambda line: None, day=DAY).endswith("Use: 1 of 3"))

    def test_a_scanner_hit_writes_nothing(self):
        with self.assertRaisesRegex(SourceError, "secret scanner"):
            goal.check(self.root, "orchard", "repair", "plum-4", ledger=self.ledger, scan=lambda line: "made-up-rule", day=DAY)
        self.assertEqual(self.written, [])


if __name__ == "__main__":
    unittest.main()
