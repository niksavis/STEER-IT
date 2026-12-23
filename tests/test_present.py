import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from steer_it import needs, present, team
from steer_it.session import Group, Session

MORNING = datetime(2026, 12, 23, 7, tzinfo=UTC).timestamp()
HOUR = 3600


def taken(hours: float) -> str:
    return datetime.fromtimestamp(MORNING + hours * HOUR, UTC).isoformat()


class TheNewestSignNamesTheTask(unittest.TestCase):
    def task(self, reported: float | None, claims: dict[str, float], commits: dict[str, float] | None = None) -> str | None:
        session = Session(Group.WORKING, "claude", "pear", "", "", MORNING, id="id-1")
        told = {} if reported is None else {("claude", "id-1"): {"item": "plum-1", "state_at": MORNING + reported * HOUR, "at": MORNING + 9 * HOUR}}
        held = {"pear": {name: taken(at) for name, at in claims.items()}}
        worked = {name: MORNING + at * HOUR for name, at in (commits or {}).items()}
        return needs.about(session, needs.Context(told, {}, [], [], held, worked=worked))["task"]

    def test_a_record_taken_after_the_report_replaces_it(self):
        self.assertEqual(self.task(0, {"plum-2": 4}), "plum-2")

    def test_a_report_after_the_claim_stays(self):
        self.assertEqual(self.task(5, {"plum-1": 4, "plum-2": 3}), "plum-1")

    def test_the_record_of_the_last_commit_wins_over_a_claim_of_before_it(self):
        self.assertEqual(self.task(0, {"plum-2": 4, "plum-3": 5}, {"plum-2": 5.1}), "plum-2 +1")

    def test_a_claim_after_the_last_commit_wins(self):
        self.assertEqual(self.task(0, {"plum-2": 4, "plum-3": 5}, {"plum-2": 4.5}), "plum-3 +1")

    def test_a_reported_none_is_no_task_and_does_not_hide_a_claim(self):
        self.assertIsNone(present.task("none", MORNING, {}, {}))
        self.assertEqual(present.task("none", MORNING + 9 * HOUR, {"plum-2": taken(4)}, {}), "plum-2")

    def test_of_two_claims_after_the_last_sign_of_work_the_newest_is_named(self):
        self.assertEqual(self.task(0, {"plum-2": 5, "plum-3": 4}), "plum-2 +1")

    def test_a_reported_word_that_names_no_record_hides_no_claim(self):
        self.assertEqual(present.task("cost", MORNING + 9 * HOUR, {"plum-2": taken(4)}, {}), "plum-2")
        self.assertEqual(present.task("cost", MORNING + 9 * HOUR, {}, {}), "cost")

    def test_a_claim_in_progress_goes_before_a_newer_one_that_is_only_open(self):
        records = [{"id": name, "status": status, "changed": taken(at), "holder": {"session": "pear"}} for name, status, at in (("plum-2", "in_progress", 1), ("plum-3", "open", 5))]
        self.assertEqual(list(needs.held_of(records)["pear"]), ["plum-2"])
        self.assertEqual(list(needs.held_of(records[1:])["pear"]), ["plum-3"])

    def test_without_any_date_the_report_stays(self):
        session = Session(Group.WORKING, "claude", "pear", "", "", MORNING, id="id-1")
        told = {("claude", "id-1"): {"item": "plum-1"}}
        self.assertEqual(needs.about(session, needs.Context(told, {}, [], [], {"pear": {"plum-2": ""}}))["task"], "plum-1")


class WordsOnTheCard(unittest.TestCase):
    def test_an_uncertain_task_never_shows_the_title_of_before(self):
        row = team.Row(("claude", "id-1"), 1, Session(Group.WORKING, "claude", "pear", "", "", MORNING, id="id-1"), "orchard", {"task": "2 records"}, [])
        view = team.View()
        view.known = {row.key: "Water the trees"}
        self.assertEqual(team.task(view, row)[1], "2 records")
        row.told["task"] = team.NOT_READ
        self.assertEqual(team.task(view, row)[1], "Water the trees")


class CommitsOfAProject(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *words: str, at: float = MORNING) -> None:
        named = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "Pear"), ("EMAIL", "pear@example.com"), ("DATE", f"@{int(at)} +0000"))}
        subprocess.run(["git", "-c", "commit.gpgsign=false", *words], cwd=self.folder, env=self.clean | named | {"GIT_CONFIG_GLOBAL": os.devnull}, check=True, capture_output=True)

    def commit(self, subject: str, hours_ago: float) -> float:
        at = int(datetime.now(UTC).timestamp() - hours_ago * HOUR)
        self.git("commit", "--quiet", "--allow-empty", "--message", subject, at=at)
        return float(at)

    def test_the_newest_commit_of_each_held_record_counts_on_every_branch(self):
        self.commit("fix(tree): water it (plum-2)", 5)
        second = self.commit("fix(tree): cut it (plum-2)", 4)
        self.git("switch", "--quiet", "--create", "side")
        third = self.commit("feat(tree): plant it (plum-3)", 3)
        self.commit("docs(tree): name plum-3 and nothing else", 2)
        self.commit("fix(tree): of somebody else (plum-9)", 1)
        self.git("switch", "--quiet", "main")
        self.assertEqual(present.commits(self.folder, ["plum-2", "plum-3"]), {"plum-2": second, "plum-3": third})

    def test_a_folder_without_git_has_no_commits(self):
        self.assertEqual(present.commits(self.folder / "none", ["plum-2"]), {})


if __name__ == "__main__":
    unittest.main()
