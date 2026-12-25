import contextlib
import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli

LEDGER = bundle.LEDGER
RULES = (LEDGER / ".gitattributes", LEDGER / ".gitignore")
KEPT = ("PATH", "LANG", "LC_ALL", "PYTHONPATH", "TMPDIR")
NAMED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
for role in ("AUTHOR", "COMMITTER"):
    NAMED |= {f"GIT_{role}_NAME": "made-up", f"GIT_{role}_EMAIL": "made-up@example.com"}


class TwoClones(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        kept = {name: value for name, value in os.environ.items() if name in KEPT}
        patch = mock.patch.dict(os.environ, {**kept, **NAMED, "HOME": str(self.base), "XDG_STATE_HOME": str(self.base / "state")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.first = self.base / "plum"
        self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "acme")

    def steer(self, folder: Path, *words: str) -> tuple[str, str]:
        said, told = io.StringIO(), io.StringIO()
        with contextlib.chdir(folder), mock.patch("sys.argv", ["steer", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
            code = cli.main()
        self.assertEqual(code, 0, told.getvalue())
        return said.getvalue(), told.getvalue()

    def git(self, folder: Path, *words: str) -> subprocess.CompletedProcess[str]:
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        return subprocess.run(["git", *words], cwd=folder, env={**clean, **NAMED}, capture_output=True, text=True, check=False)

    def commit(self, folder: Path) -> None:
        for words in (("add", "--all"), ("commit", "--quiet", "--message", "made-up")):
            done = self.git(folder, *words)
            self.assertEqual(done.returncode, 0, done.stderr)

    def start(self, folder: Path, title: str) -> str:
        return self.steer(folder, "ledger", "start", "--title", title, "--why", "made-up", "--check", "it works")[1]

    def as_an_earlier_version_left_it(self) -> None:
        for name in (*RULES, LEDGER / "template.json"):
            (self.first / name).unlink(missing_ok=True)

    def prefix(self, folder: Path) -> object:
        return json.loads((folder / LEDGER / "template.json").read_text())["prefix"]

    def assert_both_computers_can_add_a_task(self) -> None:
        self.commit(self.first)
        second = self.base / "pear"
        self.git(self.base, "clone", "--quiet", str(self.first), str(second))
        for folder, title in ((self.first, "one"), (second, "two")):
            self.start(folder, title)
            self.commit(folder)
        joined = self.git(second, "pull", "--quiet", "--no-rebase", str(self.first), "HEAD")
        self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
        records = json.loads(self.steer(second, "ledger", "list", "--summary")[0])["records"]
        self.assertEqual(sorted(entry["fields"]["title"] for entry in records), ["one", "orchestration-record: plum", "two"])
        self.assertEqual({entry["record"].partition("-")[0] for entry in records}, {"acme"})

    def test_a_merge_of_two_clones_that_each_add_a_task_keeps_both(self):
        self.assert_both_computers_can_add_a_task()

    def test_a_workspace_of_an_earlier_version_gets_the_rules(self):
        for name, repair in (
            ("init", lambda: self.steer(self.base, "workspace", "init", str(self.first))[1]),
            ("a write", lambda: self.start(self.first, "zero")),
        ):
            with self.subTest(name):
                self.as_an_earlier_version_left_it()
                self.assertIn(f"Commit the folder {LEDGER}", repair())
                self.assertEqual(self.prefix(self.first), "acme")
                self.assertEqual([(self.first / rule).is_file() for rule in RULES], [True, True])
                self.assertNotIn("Commit the folder", repair())

    def test_an_earlier_workspace_merges_after_the_repair(self):
        self.as_an_earlier_version_left_it()
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assert_both_computers_can_add_a_task()

    def test_rules_of_the_person_stay_and_get_no_second_ones(self):
        self.as_an_earlier_version_left_it()
        own = {
            ".gitattributes": "events-*.jsonl -text merge=union\npending-*.jsonl -text merge=union\n",
            ".gitignore": f"{LEDGER}/snapshot.jsonl\n{LEDGER}/checkpoint-*.jsonl\n{LEDGER}/.events.lock\n",
        }
        for name, text in own.items():
            (self.first / name).write_text(text)
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assertEqual([(self.first / rule).exists() for rule in RULES], [False, False])
        self.assertEqual({name: (self.first / name).read_text() for name in own}, own)
        self.assert_both_computers_can_add_a_task()

    def test_a_rule_file_of_the_person_in_the_ledger_stays(self):
        self.as_an_earlier_version_left_it()
        for rule in RULES:
            (self.first / rule).write_text("# mine\n")
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assertEqual([(self.first / rule).read_text() for rule in RULES], ["# mine\n"] * 2)

    def test_a_commit_of_all_files_holds_none_that_the_tracker_derives(self):
        self.start(self.first, "one")
        self.steer(self.first, "ledger", "list")
        self.commit(self.first)
        self.assertEqual(self.derived(), [])

    def derived(self) -> list[str]:
        held = [Path(name).name for name in self.git(self.first, "ls-files", "--", str(LEDGER)).stdout.splitlines()]
        self.assertIn("template.json", held)
        return [name for name in held if name.startswith(("snapshot", "checkpoint", ".events"))]

    def test_derived_files_that_git_holds_already_are_named_with_the_command_that_drops_them(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "snapshot.jsonl").write_text("")
        self.commit(self.first)
        said = self.steer(self.base, "workspace", "init", str(self.first))[1]
        command = next(line.partition("run: ")[2] for line in said.splitlines() if "git rm" in line)
        done = subprocess.run(shlex.split(command), cwd=self.first, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.commit(self.first)
        self.assertEqual(self.derived(), [])

    def test_a_ledger_that_a_vault_keeps_gets_no_rules(self):
        self.as_an_earlier_version_left_it()
        for place in (self.first, self.first / LEDGER):
            with self.subTest(place.name):
                config = place / bundle.CONFIG
                config.write_text('vault = "made-up"\nprefix = "acme"\n')
                with mock.patch.object(bundle, "answer", return_value={"records": []}), mock.patch("steer_it.workspace.orchestration_record", return_value="acme-1"):
                    self.steer(self.base, "workspace", "init", str(self.first))
                config.unlink()
                self.assertEqual([(self.first / rule).exists() for rule in RULES], [False, False])


if __name__ == "__main__":
    unittest.main()
