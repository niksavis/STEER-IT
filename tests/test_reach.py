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

from steer_it import bundle, cli, reach, state, workspace

NEW = "a new tracker was made in this folder, and it is not the tracker of a workspace"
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

    def apart(self, name, kept):
        folder = self.root / name
        kept.parent.mkdir(exist_ok=True)
        self.git(self.root, "init", "-q", f"--separate-git-dir={kept}", str(folder))
        self.git(folder, "commit", "-q", "--allow-empty", "-m", "first")
        with (self.root / ".steer-it" / "workspace.toml").open("a") as listed:
            listed.write(f'\n[[project]]\npath = "{name}"\n')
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
        return set(re.findall(r'"((?:ws|own|unlisted|plain|between)-[a-z0-9.]+)"', printed))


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

    def test_a_worktree_finds_its_project_when_the_git_folder_is_elsewhere(self):
        for name, kept in (("inside", self.root / "modules" / "inside"), ("outside", self.elsewhere.parent / "outside.git")):
            with self.subTest(name):
                project = self.apart(name, kept)
                lane = self.lane(project, self.root / f"{name}.worktrees" / "one")
                record, _, said = self.started(lane)
                self.assertRegex(record, r"^ws-")
                self.assertIn(f"{name} has no tracker of its own", said)
                self.assertFalse((lane / ".basicly").exists())
        record, _, _ = self.started(self.lane(self.root / "inside", self.elsewhere))
        self.assertRegex(record, r"^ws-")

    def test_a_worktree_with_no_way_to_the_workspace_gets_its_own_tracker_and_says_so(self):
        base = self.elsewhere.parent
        saved = base / "state" / "steer-it" / "workspace"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(f"{self.root}\n")
        known = self.apart("known", base / "kept-known" / ".git")
        named = self.apart("named", base / "kept-named" / ".git")
        self.git(named, "config", "core.worktree", str(named))
        renamed = self.apart("renamed", base / "renamed.git")
        gone = self.apart("gone", base / "gone.git")
        near = self.lane(gone, self.root / "gone.worktrees" / "one")
        gone.rename(base / "hidden")
        self.git(base, "init", "-q", f"--separate-git-dir={base / 'us.git'}", str(base / "solo"))
        self.git(base / "solo", "commit", "-q", "--allow-empty", "-m", "first")
        self.git(base, "init", "-q", f"--separate-git-dir={base / 'other.git'}", str(base / "other"))
        (base / "other" / ".steer-it").mkdir()
        (base / "other" / ".steer-it" / "workspace.toml").write_text("version = 1\n")
        self.git(base / "other", "add", ".steer-it")
        self.git(base / "other", "commit", "-q", "-m", "first")
        before = self.ids(self.root)
        cases = {
            "the saved workspace has the project": self.lane(known, base / "far-known"),
            "the git folder names the work tree": self.lane(named, base / "far-named"),
            "the git folder has another name": self.lane(renamed, base / "far-renamed"),
            "the folder of the project is gone": near,
            "a repository that is not listed": self.lane(base / "solo", base / "far-solo"),
            "a repository that is a workspace": self.lane(base / "other", base / "far-other"),
        }
        for name, lane in cases.items():
            with self.subTest(name):
                record, _, said = self.started(lane)
                self.assertFalse(record.startswith("ws-"))
                self.assertIn(f"{NEW}: {lane}", said)
                self.assertNotIn("has no tracker of its own", said)
                self.assertNotIn(NEW, self.started(lane)[2])
        self.assertEqual(self.ids(self.root), before)

    def test_a_worktree_in_a_second_workspace_finds_the_one_that_lists_its_project(self):
        second = self.elsewhere.parent / "second"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            workspace.init(second)
        project = self.apart("shared", second / "kept" / ".git")
        lanes = {
            "the git folder is in the second workspace": self.lane(project, self.root / "shared.worktrees" / "one"),
            "the worktree is in the second workspace": self.lane(self.plain, second / "plain-lane"),
        }
        for name, lane in lanes.items():
            with self.subTest(name):
                record, _, said = self.started(lane)
                self.assertRegex(record, r"^ws-")
                self.assertIn("has no tracker of its own, so this goes to the tracker of the workspace team", said)
                self.assertIn(record, self.ids(self.root))
                self.assertNotIn(record, self.ids(second))
                self.assertFalse((lane / ".basicly").exists())

    def test_a_worktree_between_two_workspaces_that_do_not_list_it_works_as_before(self):
        second = self.elsewhere.parent / "second"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            workspace.init(second)
        if not (second / ".git").exists():
            self.git(second, "init", "-q")
        self.git(second, "commit", "-q", "--allow-empty", "-m", "first")
        before = self.ids(self.root), self.ids(second)
        for name, project in (("a repository that is not listed", self.unlisted), ("the second workspace itself", second)):
            with self.subTest(name):
                place = second if project is self.unlisted else self.root
                lane = self.lane(project, place / "between")
                record, _, said = self.started(lane)
                self.assertIn(f"{NEW}: {lane}", said)
                self.assertIn(record, self.ids(lane))
        self.assertEqual((self.ids(self.root), self.ids(second)), before)

    def between(self):
        second = self.elsewhere.parent / "second"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            workspace.init(second)
        return second, second / ".steer-it" / "workspace.toml"

    def test_the_flag_between_two_workspaces_uses_the_one_that_lists_the_project(self):
        second, _ = self.between()
        kept = self.apart("kept", second / "kept" / ".git")
        inside = self.apart("inside", self.root / "modules" / "inside")
        for project in (kept, inside):
            (project / ".basicly" / "ledger").mkdir(parents=True)
        places = {
            "a worktree in the second workspace": self.lane(self.own, second / "own-lane"),
            "a worktree of a project without a tracker": self.lane(self.plain, second / "plain-lane"),
            "a worktree with its git folder in the second workspace": self.lane(kept, self.root / "kept.worktrees" / "one"),
            "a worktree outside with its git folder in the first workspace": self.lane(inside, self.elsewhere),
        }
        for name, folder in places.items():
            with self.subTest(name):
                record, _, _ = self.started(folder, "--workspace")
                self.assertRegex(record, r"^ws-")
                self.assertIn(record, self.ids(self.root))
                self.assertNotIn(record, self.ids(second))
                self.assertFalse((folder / ".basicly").exists())

    def test_the_flag_names_both_workspaces_and_the_next_step_when_neither_is_the_only_one(self):
        second, listed = self.between()
        lane = self.lane(self.own, second / "own-lane")
        other = self.lane(self.unlisted, second / "unlisted-lane")
        empty = listed.read_text()
        cases = {
            "in none": (other, empty, "none of them lists this project"),
            "in both": (lane, f'{empty}\n[[project]]\npath = "own-lane"\n', "more than one lists this project"),
            "in a file that is not readable": (lane, "[[project", "workspace.toml of the workspace second is not a TOML file"),
        }
        before = self.ids(self.root), self.ids(second)
        for name, (folder, text, reason) in cases.items():
            for words in (("list",), ("start", *TASK)):
                with self.subTest(name, verb=words[0]):
                    listed.write_text(text)
                    code, printed, said = self.steer(folder, "ledger", "--workspace", *words)
                    self.assertEqual((code, printed), (1, ""))
                    self.assertIn(reason, said)
                    self.assertIn("nothing was read or written", said)
                    self.assertIn("type the same command there without --workspace", said)
                    self.assertEqual(set(re.findall(r"cd (\S+)", said)), {str(self.root), str(second)})
                    self.assertNotIn("remove", said)
                    self.assertFalse((folder / ".basicly").exists())
        listed.write_text(empty)
        self.assertEqual((self.ids(self.root), self.ids(second)), before)

    def test_each_first_command_that_makes_a_tracker_says_so(self):
        cases = {
            "a task": (("start", *TASK), 0),
            "a refused task": (("start", "--title", "made-up task"), 1),
            "a word for new tasks": (("config", "set", "prefix", "made"), 0),
        }
        for number, (name, (words, wanted)) in enumerate(cases.items()):
            with self.subTest(name):
                folder = self.repository(f"new{number}")
                code, _, said = self.steer(folder, "ledger", *words)
                self.assertEqual((code, NEW in said), (wanted, (folder / ".basicly" / "ledger").exists()), said)
        self.assertNotIn(NEW, self.started(self.plain)[2])
        self.assertNotIn(NEW, self.started(self.own, "--workspace")[2])
        (self.root / ".basicly").rename(self.elsewhere)
        self.assertNotIn(NEW, self.started(self.root)[2])

    def test_a_worktree_of_an_unlisted_repository_without_a_main_checkout_works_as_before(self):
        base = self.elsewhere.parent
        self.git(self.unlisted, "clone", "-q", "--bare", ".", str(base / "copy.git"))
        self.git(base, "clone", "-q", str(self.unlisted), str(base / "outer"))
        self.git(base / "outer", "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(self.unlisted), "part")
        self.git(base / "outer", "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(self.unlisted), "sparse")
        self.git(base / "outer" / "sparse", "sparse-checkout", "set", "docs")
        for name, project in (("bare", base / "copy.git"), ("submodule", base / "outer" / "part"), ("sparse", base / "outer" / "sparse")):
            with self.subTest(name):
                record, _, said = self.started(self.lane(project, base / f"unlisted-{name}"))
                self.assertRegex(record, r"^unlisted")
                self.assertNotIn("has no tracker of its own", said)

    def test_a_refused_start_still_names_the_tracker_that_it_used(self):
        code, _, said = self.steer(self.plain, "ledger", "start", "--title", "made-up task")
        self.assertEqual(code, 1)
        self.assertIn("plain has no tracker of its own, so this goes to the tracker of the workspace team", said)

    def test_a_tracker_that_setup_moves_now_is_not_replaced_by_the_other(self):
        (self.own / ".basicly" / "ledger").rmdir()
        (self.own / bundle.SHARING).write_text(f"{bundle.TO}made-up.git\n{bundle.MOVES}\n")
        before = self.ids(self.root)
        code, printed, said = self.steer(self.own, "ledger", "start", *TASK)
        self.assertEqual((code, printed), (1, ""))
        self.assertIn(f"steer setup {self.own} --share", said)
        self.assertEqual(self.ids(self.root), before)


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

    def test_a_session_that_does_not_see_the_list_of_projects_makes_no_tracker(self):
        lane = self.lane(self.plain, self.root / "plain.worktrees" / "one")
        marks = {folder: reach.mark(folder) for folder in (self.plain, lane, self.own, self.unlisted)}
        self.assertEqual([bool(marks[folder]) for folder in marks], [True, True, False, False])
        (self.root / ".steer-it").rename(self.elsewhere)
        for folder in (self.plain, lane):
            with mock.patch.dict(os.environ, {reach.MARK: marks[folder]}):
                for words in (("ledger", "list"), ("ledger", "start", *TASK), ("report", "ws-abcd", "--state", "working", "--summary", "made-up summary")):
                    with self.subTest(folder=folder.name, words=words[:2]):
                        code, printed, said = self.steer(folder, *words)
                        self.assertEqual((code, printed), (1, ""))
                        self.assertIn("cannot see the tracker of the workspace of this project", said)
                self.assertFalse((folder / ".basicly").exists())
                self.assertRegex(self.started(self.unlisted)[0], r"^unlisted-")

    def test_the_help_of_a_verb_needs_no_tracker(self):
        (self.root / ".basicly").rename(self.elsewhere)
        code, printed, said = self.steer(self.plain, "ledger", "list", "--help")
        self.assertEqual((code, said), (0, ""))
        self.assertIn("usage: steer ledger list", printed)


if __name__ == "__main__":
    unittest.main()
