import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from steerly import decide_repo
from steerly.session import SourceError

GIT = {**{key: value for key, value in os.environ.items() if not key.startswith("GIT_")}, "GIT_AUTHOR_NAME": "made-up", "GIT_AUTHOR_EMAIL": "made-up@example.invalid", "GIT_COMMITTER_NAME": "made-up", "GIT_COMMITTER_EMAIL": "made-up@example.invalid"}


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, env=GIT, capture_output=True, text=True, check=True).stdout.strip()


def on_path(word):
    return None if word in ("deploy", "the") else f"/made-up/bin/{word}"


class Scratch(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.folder = Path(made.name)
        git(self.folder, "init", "-q", "-b", "main")
        (self.folder / "plum.txt").write_text("one\n")
        git(self.folder, "add", "plum.txt")
        git(self.folder, "commit", "-q", "-m", "one")
        self.first = git(self.folder, "rev-parse", "HEAD")
        git(self.folder, "checkout", "-q", "-b", "side")
        (self.folder / "pear.txt").write_text("pear\n")
        git(self.folder, "add", "pear.txt")
        git(self.folder, "commit", "-q", "-m", "side")
        self.side = git(self.folder, "rev-parse", "HEAD")
        git(self.folder, "checkout", "-q", "main")
        git(self.folder, "merge", "-q", "--no-ff", "-m", "merge", "side")
        self.merge = git(self.folder, "rev-parse", "HEAD")


class Landing(unittest.TestCase):
    def test_a_push_that_names_worktree_merge_is_refused(self):
        with self.assertRaises(SourceError) as refused:
            decide_repo.landing("push", "git fetch\nuv run basicly worktree merge lane-7")
        self.assertEqual(str(refused.exception), decide_repo.LANDING)
        self.assertTrue(decide_repo.LANDING.startswith("steer-it decide refuses basicly worktree merge: "))
        decide_repo.landing("tag", "basicly worktree merge lane-7")
        decide_repo.landing("push", "gh pr merge 7 --match-head-commit abc123")


class Runnable(unittest.TestCase):
    def setUp(self):
        self.probed = []

    def probe(self, code=0):
        def run(argv, folder):
            self.probed.append((argv, folder))
            return code

        return run

    def test_prose_and_unknown_commands_are_refused(self):
        with self.assertRaisesRegex(SourceError, "^steer-it decide refuses --action line 2: its first word 'the' is not a command on PATH: 'the head is green'. Write only commands"):
            decide_repo.runnable("gh pr view 7\nthe head is green", Path("/made-up"), on_path, self.probe())
        with self.assertRaisesRegex(SourceError, "^steer-it decide refuses --action line 1: it does not parse as a command: \"gh pr comment 7 -b 'open\". Quote it"):
            decide_repo.runnable("gh pr comment 7 -b 'open", Path("/made-up"), on_path, self.probe())
        with self.assertRaisesRegex(SourceError, "its first word 'deploy'"):
            decide_repo.runnable("gh pr view 7 && deploy now", Path("/made-up"), on_path, self.probe())

    def test_a_probed_lead_must_pass_help_in_the_checkout(self):
        decide_repo.runnable("gh pr merge 7 --merge\nuv run basicly tracker show plum-4.1\ngit push", Path("/made-up"), on_path, self.probe())
        self.assertEqual([argv for argv, _ in self.probed], [["gh", "pr", "merge", "--help"], ["uv", "run", "basicly", "tracker", "show", "--help"]])
        with self.assertRaises(SourceError) as refused:
            decide_repo.runnable("basicly land plum-4.1", Path("/made-up"), on_path, self.probe(2))
        self.assertEqual(str(refused.exception), "steer-it decide refuses --action line 1: basicly land --help exits 2 in /made-up, the checkout where the worker runs 'basicly land plum-4.1'. Name the command that runs in that checkout, for example uv run basicly land")

    def test_checkout_picks_the_housed_project(self):
        with tempfile.TemporaryDirectory() as made:
            root = Path(made)
            (root / "orchard" / ".git").mkdir(parents=True)
            self.assertEqual(decide_repo.checkout("made-up/orchard", root), (root / "orchard").resolve())
            self.assertEqual(decide_repo.checkout("grove", root), root.resolve())
            self.assertEqual(decide_repo.checkout(root.name, root), root.resolve())

    def test_the_checkout_root_is_the_git_root_of_the_start_folder(self):
        with tempfile.TemporaryDirectory() as made:
            root = Path(made)
            (root / ".git").mkdir()
            (root / "orchard" / ".git").mkdir(parents=True)
            (root / "orchard" / "src").mkdir()
            lane = root / "orchard.worktrees" / "plum-4"
            (lane / "src").mkdir(parents=True)
            (lane / ".git").write_text("gitdir: made-up\n")
            for start, found, picked in (
                (root, root, (root / "orchard").resolve()),
                (root / "orchard" / "src", root / "orchard", (root / "orchard").resolve()),
                (lane / "src", lane, lane.resolve()),
            ):
                with self.subTest(start=start):
                    self.assertEqual(decide_repo.repo_root(start), found)
                    self.assertEqual(decide_repo.checkout("made-up/orchard", decide_repo.repo_root(start)), picked)
        with tempfile.TemporaryDirectory() as bare:
            with self.assertRaises(SourceError) as refused:
                decide_repo.repo_root(Path(bare))
            self.assertEqual(str(refused.exception), f"no git repository above {bare}; run steer-it decide inside the repository")

    def test_the_probe_runs_help_for_real(self):
        self.assertEqual(decide_repo.probe([sys.executable, "--version"], Path.cwd()), 0)
        self.assertEqual(decide_repo.probe(["made-up-no-such-command"], Path.cwd()), 127)


class Revert(Scratch):
    def test_a_merge_revert_must_name_the_kept_parent(self):
        self.assertEqual(decide_repo.parents(self.folder, self.merge), [self.first, self.side])
        action = f"git revert -m 1 {self.merge}"
        with self.assertRaises(SourceError) as refused:
            decide_repo.revert(action, self.folder)
        self.assertEqual(str(refused.exception), f'steer-it decide refuses git revert -m 1 {self.merge}: --action does not name the full id of parent 1, the parent the revert keeps (parent 1 is {self.first}; parent 2 is {self.side}). Add a line test "$(git rev-parse {self.merge}^1)" = FULL_ID before the revert, with the id of the parent that holds the delivered work')
        decide_repo.revert(f'test "$(git rev-parse {self.merge}^1)" = {self.first}\n{action}', self.folder)
        with self.assertRaisesRegex(SourceError, "full id of parent 1"):
            decide_repo.revert(f"test x = {self.side}\n{action}", self.folder)

    def test_an_unknown_commit_lists_no_parents(self):
        with self.assertRaisesRegex(SourceError, f"git rev-parse found no parents of abc123 in {self.folder}"):
            decide_repo.revert("gh pr view 7\ngit revert -m 1 abc123", self.folder)
        decide_repo.revert(f"git revert {self.merge}", self.folder)


class GitDiff(Scratch):
    def test_the_hash_is_the_sha256_of_git_diff(self):
        (self.folder / "plum.txt").write_text("one\ntwo\n")
        out = subprocess.run(["git", "diff", "--", "plum.txt"], cwd=self.folder, env=GIT, capture_output=True, check=True).stdout
        lines = decide_repo.git_diff("plum.txt", self.folder)
        self.assertEqual(lines[0], f"Exact diff (sha256 {hashlib.sha256(out).hexdigest()}), the output of: git diff -- plum.txt | sha256sum")
        self.assertEqual(lines[1], "Run that command in the lane; it must print the same sha256 before you stage.")
        self.assertEqual(lines[2], out.decode().rstrip("\n"))

    def test_refusals(self):
        self.assertEqual(decide_repo.git_diff("", None), [])
        for path, folder, why in (
            ("plum.txt", None, "steer-it decide needs --git-diff FILE and --git-diff-in LANE together"),
            ("", self.folder, "steer-it decide needs --git-diff FILE and --git-diff-in LANE together"),
            ("../plum.txt", self.folder, "steer-it decide refuses --git-diff '../plum.txt': name the file relative to the lane"),
            ("/plum.txt", self.folder, "steer-it decide refuses --git-diff '/plum.txt': name the file relative to the lane"),
            ("plum.txt", self.folder, "steer-it decide refuses --git-diff: git diff -- plum.txt printed nothing in --git-diff-in; the change is staged, untracked or absent"),
        ):
            with self.assertRaises(SourceError) as refused:
                decide_repo.git_diff(path, folder)
            self.assertTrue(str(refused.exception).startswith(why), str(refused.exception))
        with tempfile.TemporaryDirectory() as bare:
            with self.assertRaisesRegex(SourceError, "^steer-it decide refuses --git-diff: git diff -- plum.txt exited "):
                decide_repo.git_diff("plum.txt", Path(bare))


if __name__ == "__main__":
    unittest.main()
