import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from steerly import goal, workspace
from steerly.session import SourceError


class FakeLedger:
    def __init__(self, records: list[dict]) -> None:
        self.records = records

    def active(self) -> list[dict]:
        return list(self.records)


class FakeTools:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.records: list[dict] = []
        self.fail: str | None = None

    def run(self, argv: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, folder))
        if self.fail and argv[0] == self.fail:
            return subprocess.CompletedProcess(argv, 2, '{"refused": "no"}', "")
        if argv[:2] == ["git", "init"]:
            (folder / ".git").mkdir()
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["basicly-tracker", "create"]:
            (folder / workspace.LEDGER).mkdir(parents=True, exist_ok=True)
            record = f"{argv[argv.index('--prefix') + 1]}-r{len(self.records) + 1}"
            self.records.append({"record": record, "status": "open", "fields": {"title": argv[argv.index("--title") + 1]}})
            return subprocess.CompletedProcess(argv, 0, json.dumps({"record": record}), "")
        raise AssertionError(argv)

    def ledger(self, root: Path) -> FakeLedger:
        return FakeLedger(self.records)


class WorkspaceInitTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "acme"
        self.tools = FakeTools()

    def init(self, **given):
        return workspace.init(self.folder, run=self.tools.run, ledger=self.tools.ledger, **given)

    def test_init_in_an_empty_folder_creates_one_orchestration_record(self):
        record = self.init()
        self.assertTrue((self.folder / ".git").is_dir())
        self.assertEqual(goal.find(self.tools.ledger(self.folder)), record)
        create = next(argv for argv, _ in self.tools.calls if argv[:2] == ["basicly-tracker", "create"])
        self.assertEqual(create[2], str(workspace.LEDGER))
        self.assertEqual(create[create.index("--title") + 1], "orchestration-record: acme")
        self.assertTrue(create[create.index("--description") + 1].startswith("## Context"))
        self.assertTrue(all(folder == self.folder.resolve() for _, folder in self.tools.calls))

    def test_a_second_init_creates_no_second_orchestration_record(self):
        first = self.init()
        second = self.init()
        self.assertEqual(first, second)
        self.assertEqual(len(self.tools.records), 1)
        self.assertEqual(goal.find(self.tools.ledger(self.folder)), first)
        self.assertEqual(sum(argv[:2] == ["git", "init"] for argv, _ in self.tools.calls), 1)

    def test_init_takes_the_prefix_and_refuses_a_bad_one(self):
        self.assertEqual(self.init(prefix="acme"), "acme-r1")
        for bad in ("Acme", "a-b", "", "1x"):
            with self.subTest(bad), self.assertRaises(SourceError) as caught:
                self.init(prefix=bad)
            self.assertIn("--prefix", str(caught.exception))

    def test_init_refuses_when_the_ledger_holds_two_orchestration_records(self):
        self.init()
        self.tools.records.append({"record": "ws-r9", "status": "open", "fields": {"title": "orchestration-record: other"}})
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertIn("ws-r1", str(caught.exception))
        self.assertIn("ws-r9", str(caught.exception))
        self.assertEqual(len(self.tools.records), 2)

    def test_init_names_the_tool_that_failed(self):
        self.tools.fail = "basicly-tracker"
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertIn("basicly-tracker create", str(caught.exception))
        self.assertEqual(self.tools.records, [])


if __name__ == "__main__":
    unittest.main()
