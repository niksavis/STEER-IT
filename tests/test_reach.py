import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cli, state, workspace

LISTED = '[[project]]\npath = "plain"\n\n[[project]]\npath = "own"\n'
TASK = ("--title", "made-up task", "--why", "it is needed", "--check", "it works")


class Folders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        left_out = {"BASICLY_TRACKER_STATE", "BASICLY_HOLDER", *(name for name, _, _ in state.OWN)}
        kept = {name: value for name, value in os.environ.items() if name not in left_out and not name.startswith("GIT_")}
        places = {"HOME": str(base / "home"), "XDG_STATE_HOME": str(base / "state"), "XDG_CONFIG_HOME": str(base / "config")}
        (base / "home").mkdir()
        environment = mock.patch.dict(os.environ, {**kept, **places, "GIT_CEILING_DIRECTORIES": str(base)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.elsewhere, self.root = base / "elsewhere", base / "team"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            workspace.init(self.root)
        self.plain, self.own, self.unlisted = (self.repository(name) for name in ("plain", "own", "unlisted"))
        (self.own / ".basicly" / "ledger").mkdir(parents=True)
        listed = self.root / ".steer-it" / "workspace.toml"
        listed.parent.mkdir(exist_ok=True)
        listed.write_text(f"version = 1\n\n{LISTED}")

    def git(self, folder, *words):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *words], cwd=folder, check=True, capture_output=True, env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")})

    def repository(self, name):
        folder = self.root / name
        folder.mkdir()
        self.git(folder, "init", "-q")
        self.git(folder, "commit", "-q", "--allow-empty", "-m", "first")
        return folder

    def lane(self, project, folder):
        self.git(project, "worktree", "add", "-q", "--detach", str(folder))
        return folder

    def steer(self, folder, *words):
        printed, said = io.StringIO(), io.StringIO()
        with contextlib.chdir(folder), mock.patch("sys.argv", ["steer", *words]), contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
            code = cli.main()
        return code, printed.getvalue(), said.getvalue()

    def started(self, folder, *flags):
        code, printed, said = self.steer(folder, "ledger", *flags, "start", *TASK)
        self.assertEqual(code, 0, said)
        return json.loads(printed)["record"], printed, said

    def ids(self, folder, *flags):
        code, printed, said = self.steer(folder, "ledger", *flags, "list")
        self.assertEqual(code, 0, said)
        return set(re.findall(r'"((?:ws|own|unlisted|plain)-[a-z0-9.]+)"', printed))


class Project(Folders):
    def test_a_project_without_a_tracker_uses_the_tracker_of_the_workspace(self):
        below = self.plain / "src"
        below.mkdir()
        places = {
            "the project": self.plain,
            "a folder below it": below,
            "a worktree beside it": self.lane(self.plain, self.root / "plain.worktrees" / "one"),
            "a worktree outside the workspace": self.lane(self.plain, self.elsewhere),
        }
        for name, folder in places.items():
            with self.subTest(name):
                record, _, said = self.started(folder)
                self.assertRegex(record, r"^ws-")
                self.assertIn("plain has no tracker of its own", said)
                self.assertIn(record, self.ids(self.root))
                self.assertIn(record, self.ids(folder))
                code, printed, said = self.steer(folder, "report", record, "--state", "working", "--summary", "made-up summary")
                self.assertEqual(code, 0, said)
                self.assertIn("made-up summary", self.steer(self.root, "ledger", "show", record)[1])
                self.assertEqual(self.steer(folder, "ledger", "list")[2], "")
                self.assertFalse((folder / ".basicly").exists())
        self.assertFalse((self.plain / ".basicly").exists())

    def test_a_project_with_a_tracker_keeps_it_and_reaches_the_other_with_a_flag(self):
        mine, _, said = self.started(self.own)
        self.assertRegex(mine, r"^own-")
        self.assertNotIn("has no tracker of its own", said)
        shared, printed, _ = self.started(self.own, "--workspace")
        self.assertRegex(shared, r"^ws-")
        self.assertEqual((mine in self.ids(self.own), shared in self.ids(self.own)), (True, False))
        self.assertEqual((mine in self.ids(self.own, "--workspace"), shared in self.ids(self.own, "--workspace")), (False, True))
        for command in re.findall(r"steer ledger \S+", printed):
            self.assertEqual(command, "steer ledger --workspace")

    def test_a_flag_after_the_verb_is_refused_with_the_right_command(self):
        code, printed, said = self.steer(self.own, "ledger", "list", "--workspace")
        self.assertEqual((code, printed), (1, ""))
        self.assertIn("steer ledger --workspace list", said)

    def test_a_worktree_of_a_project_with_a_tracker_never_uses_the_workspace(self):
        lane = self.lane(self.own, self.root / "own.worktrees" / "one")
        code, printed, _ = self.steer(lane, "ledger", "list")
        self.assertEqual((code, printed), (1, ""))

    def test_a_repository_that_is_not_listed_works_as_before(self):
        record, _, said = self.started(self.unlisted)
        self.assertRegex(record, r"^unlisted-")
        self.assertNotIn("has no tracker of its own", said)
        self.assertNotIn(record, self.ids(self.root))


class Unseen(Folders):
    def test_nothing_is_written_when_the_tracker_of_the_workspace_cannot_be_seen(self):
        (self.root / ".basicly").rename(self.elsewhere)
        calls = (
            ("ledger", "list"),
            ("ledger", "start", *TASK),
            ("ledger", "--workspace", "start", *TASK),
            ("report", "ws-abcd", "--state", "working", "--summary", "made-up summary"),
        )
        for words in calls:
            with self.subTest(words=words[:3]):
                code, printed, said = self.steer(self.plain, *words)
                self.assertEqual((code, printed), (1, ""))
                self.assertIn("cannot see the tracker of the workspace team", said)
        self.assertEqual([(folder / ".basicly").exists() for folder in (self.plain, self.root)], [False, False])

    def test_the_help_of_a_verb_needs_no_tracker(self):
        (self.root / ".basicly").rename(self.elsewhere)
        code, printed, said = self.steer(self.plain, "ledger", "list", "--help")
        self.assertEqual((code, said), (0, ""))
        self.assertIn("usage: steer ledger list", printed)


if __name__ == "__main__":
    unittest.main()
