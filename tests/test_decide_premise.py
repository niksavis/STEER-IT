import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from steerly import decide_premise
from steerly.decide_premise import Done
from steerly.session import SourceError

HEAD = "abc123" + "0" * 34
CLEAN = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
GIT = {**CLEAN, "GIT_AUTHOR_NAME": "made-up", "GIT_AUTHOR_EMAIL": "made-up@example.invalid", "GIT_COMMITTER_NAME": "made-up", "GIT_COMMITTER_EMAIL": "made-up@example.invalid"}
MERGE = f"gh pr merge 7 --repo made-up/orchard --merge --match-head-commit {HEAD}"


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, env=GIT, capture_output=True, text=True, check=True).stdout.strip()


def shown(**changes):
    found = {"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": [{"name": "gates", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
    found.update(changes)
    return lambda argv, folder: Done(0, json.dumps(found), "")


def refused(case, why, call, *args):
    with case.assertRaises(SourceError) as caught:
        call(*args)
    case.assertEqual(str(caught.exception), why)


class Runner(unittest.TestCase):
    def test_the_start_and_timeout_texts_are_orchs(self):
        with tempfile.TemporaryDirectory() as made:
            missing = str(Path(made) / "missing")
            self.assertEqual(decide_premise.attempt([missing], 5, Path.cwd(), CLEAN), Done(127, "", f"{missing} cannot start: No such file or directory"))
        self.assertEqual(decide_premise.attempt([sys.executable, "-c", "import time; time.sleep(5)"], 0.2, Path.cwd(), CLEAN), Done(124, "", f"{sys.executable} ran past 0 s and was stopped"))
        refused(self, "steer-it decide refuses: the premise of pull request 7 could not be checked (gh ran past 30 s and was stopped); check it by hand and decide again", decide_premise.premise, MERGE, Path("/made-up"), lambda argv, folder: Done(124, "", "gh ran past 30 s and was stopped"))


class Merge(unittest.TestCase):
    def test_the_merge_premises(self):
        folder = Path("/made-up")
        for action, read, why in (
            ("gh pr merge --merge", shown(), "steer-it decide refuses gh pr merge without a pull request number"),
            ("gh pr merge 7 --match-head-commit abc123", shown(), "steer-it decide refuses the merge of pull request 7 without --match-head-commit and the full 40-character head SHA: run gh pr view 7 --json headRefOid"),
            (f"gh pr merge 7 --squash --match-head-commit {HEAD}", shown(), 'steer-it decide refuses the squash merge of pull request 7 without --subject: GitHub appends (#7) to the subject and the commit-message check on main refuses it; add --subject "<PR title>"'),
            (MERGE, lambda argv, folder: Done(1, "", "no pull request found\nmore"), "steer-it decide refuses: the premise of pull request 7 could not be checked (no pull request found); check it by hand and decide again"),
            (MERGE, lambda argv, folder: Done(0, "not json", ""), "steer-it decide refuses: the premise of pull request 7 could not be checked (gh printed no JSON); check it by hand and decide again"),
            (MERGE, shown(state="MERGED"), "steer-it decide refuses the merge of pull request 7: it is merged, not open"),
            (MERGE, shown(isDraft=True), "steer-it decide refuses the merge of pull request 7: it is a draft; run gh pr ready 7 --repo made-up/orchard first, then decide again"),
            (MERGE, shown(headRefOid="f" * 40), f"steer-it decide refuses the merge of pull request 7: its head is {'f' * 40}, not {HEAD}; decide on the current head"),
            (MERGE, shown(statusCheckRollup=[{"name": "gates", "status": "COMPLETED", "conclusion": "FAILURE"}]), "steer-it decide refuses the merge of pull request 7: a check failed (gates failure); run gh pr checks 7"),
        ):
            with self.subTest(action=action, why=why):
                refused(self, why, decide_premise.premise, action, folder, read)

    def test_an_open_green_pull_request_passes_and_pending_is_noted(self):
        asked = []

        def read(argv, folder):
            asked.append(argv)
            return shown()(argv, folder)

        decide_premise.premise(MERGE, Path("/made-up"), read)
        self.assertEqual(asked, [["gh", "pr", "view", "7", "--json", "state,isDraft,headRefOid,statusCheckRollup", "--repo", "made-up/orchard"]])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            decide_premise.premise(MERGE, Path("/made-up"), shown(statusCheckRollup=[{"name": "gates", "status": "IN_PROGRESS"}]))
        self.assertEqual(err.getvalue(), "checks pending: the condition must wait for green (pull request 7: gates in_progress)\n")

    def test_joined_expanded_and_hidden_merges_are_refused(self):
        folder = Path("/made-up")
        refused(self, f"steer-it decide refuses an action line that joins {MERGE} to echo done with a shell operator (&&, ;, | or another): the joined command would run under the decision unchecked; put each merge or delete alone on its own line and decide any other command on its own", decide_premise.premise, MERGE + " && echo done", folder, shown())
        refused(self, "steer-it decide refuses 'gh pr merge 7 --match-head-commit $HEAD': the words $HEAD expand in the shell (a backtick or $), so the command that runs is not the one checked; write the merge or delete with literal values", decide_premise.premise, "gh pr merge 7 --match-head-commit $HEAD", folder, shown())
        refused(self, f"steer-it decide refuses an action it cannot check: 'env X=1 {MERGE}'. Write gh pr merge and a git push that deletes a branch as plain commands, each alone on its own line, with no NAME=VALUE, env, command, bash -c or sh -c in front, so their premises can be checked", decide_premise.premise, f"env X=1 {MERGE}", folder, shown())


class Delete(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        root = Path(made.name)
        self.remote, self.folder = root / "remote.git", root / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], env=GIT, check=True)
        self.folder.mkdir()
        git(self.folder, "init", "-q", "-b", "main")
        git(self.folder, "remote", "add", "origin", str(self.remote))
        (self.folder / "plum.txt").write_text("one\n")
        git(self.folder, "add", "plum.txt")
        git(self.folder, "commit", "-q", "-m", "one")
        git(self.folder, "push", "-q", "origin", "main")
        git(self.folder, "checkout", "-q", "-b", "merged")
        git(self.folder, "push", "-q", "origin", "merged")
        git(self.folder, "checkout", "-q", "-b", "open")
        (self.folder / "pear.txt").write_text("pear\n")
        git(self.folder, "add", "pear.txt")
        git(self.folder, "commit", "-q", "-m", "pear")
        git(self.folder, "push", "-q", "origin", "open")
        git(self.folder, "fetch", "-q", "origin")

    def premise(self, action):
        decide_premise.premise(action, self.folder, lambda argv, folder: decide_premise.read(argv, folder, CLEAN))

    def test_the_delete_premises(self):
        for ref, why in (
            ("gone", "steer-it decide refuses the delete of origin/gone: the branch is not on origin; a merged pull request may have deleted it already"),
            ("main", "steer-it decide refuses the delete of origin/main: it is the default branch"),
            ("open", f"steer-it decide refuses the delete of origin/open: its tip {git(self.folder, 'rev-parse', 'open')[:12]} is not merged into origin/main"),
        ):
            for action in (f"gh pr view 7\ngit push origin --delete {ref}", f"gh pr view 7\ngit push origin :{ref}"):
                with self.subTest(action=action):
                    refused(self, why, self.premise, action)
        self.premise("gh pr view 7\ngit push origin --delete merged")

    def test_a_delete_with_an_unknown_flag_is_refused(self):
        refused(self, "steer-it decide refuses an action it cannot check: 'git push --force origin --delete merged'. Write gh pr merge and a git push that deletes a branch as plain commands, each alone on its own line, with no NAME=VALUE, env, command, bash -c or sh -c in front, so their premises can be checked", self.premise, "gh pr view 7\ngit push --force origin --delete merged")


class CommitDry(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.folder = Path(made.name)
        hooks = self.folder / ".basicly" / "core" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "commit-msg.py").write_text("import sys\nfrom pathlib import Path\nsubject = Path(sys.argv[1]).read_text().splitlines()[0]\nif 'Bad' in subject:\n    print('first line')\n    print('second line')\n    print('third line')\n    print('Subject must be lower case.')\n    sys.exit(1)\n")

    def test_a_refused_subject_names_the_last_three_lines(self):
        why = f"steer-it decide refuses: the commit-msg checks of {self.folder} refuse the subject 'Bad subject': second line | third line | Subject must be lower case.; fix the message in --action before you send it"
        refused(self, why, decide_premise.commit_dry, "gh pr view 7\ngit commit -m 'Bad subject' -m body", self.folder, CLEAN)
        refused(self, why, decide_premise.commit_dry, "gh pr view 7\ngit -c core.x=1 commit --message='Bad subject'", self.folder, CLEAN)
        decide_premise.commit_dry("gh pr view 7\ngit commit -m 'fix(plum): good subject (plum-4)'", self.folder, CLEAN)

    def test_the_hook_runs_as_the_person_without_session_or_git_variables(self):
        seen = []

        def runner(argv, cwd, env):
            seen.append((argv, cwd, env, Path(argv[-1]).read_text()))
            return subprocess.CompletedProcess(argv, 0, "", "")

        environ = {"PATH": "/made-up/bin", "GIT_DIR": "/made-up", "CLAUDE_CODE_SESSION_ID": "made-up", "BASICLY_TRACKER_SESSION": "made-up"}
        decide_premise.commit_dry("gh pr view 7\ngit commit -m one -m two", self.folder, environ, runner)
        self.assertEqual(seen[0][1:], (self.folder, {"PATH": "/made-up/bin", "BASICLY_TRACKER_SESSION": "orch-handoff-person"}, "one\n\ntwo\n"))

    def test_no_checks_prints_a_notice(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as bare, contextlib.redirect_stderr(err):
            decide_premise.commit_dry("gh pr view 7\ngit commit -m one", Path(bare), CLEAN)
        self.assertEqual(err.getvalue(), f"steer-it decide: no commit-msg checks in {bare}; the message is not dry-run\n")


if __name__ == "__main__":
    unittest.main()
