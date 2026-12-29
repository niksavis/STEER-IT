import os
import random
import shutil
import unittest
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_git
from tests.test_clean import Workspace, git

SEED, SAMPLE = 20261229, 60
MERGED = {(clean.WORKTREE, "landed"), (clean.BRANCH, "done")}


def emptied(path):
    path.write_bytes(b"")


def cut(path):
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])


def garbled(path):
    path.write_bytes(b"\xff\x00 no text of git\n")


def longer(path):
    path.write_bytes(path.read_bytes() + b"more\n")


def taken_away(path):
    path.unlink()


def closed(path):
    path.chmod(0)


def a_folder(path):
    path.unlink()
    path.mkdir()


def a_loose_link(path):
    path.unlink()
    path.symlink_to("nowhere")


HARM = (emptied, cut, garbled, longer, taken_away, closed, a_folder, a_loose_link)


class Damaged(Workspace):
    def setUp(self):
        super().setUp()
        for name in ("landed", "lane", "done"):
            self.lane(name, files=((name, f"{name}\n"),))
            self.land(name)
        for name in ("open", "alone"):
            self.lane(name, files=((name, f"{name}\n"),))
        for name in ("done", "alone"):
            git(self.main, "worktree", "remove", str(self.top / "lanes" / name))
        (self.top / "lanes" / "lane" / "unsaved").write_text("work")

    def parts(self):
        home = self.main / ".git"
        lanes = [self.top / "lanes" / name / ".git" for name in ("landed", "lane", "open")]
        return [path for path in sorted(home.rglob("*")) if path.is_file() and "objects" not in path.parts and "hooks" not in path.parts] + lanes

    def harmed(self, path, harm):
        before, facts = path.read_bytes(), path.stat()
        harm(path)
        try:
            return clean.listed(self.main)
        except clean_git.SourceError as error:
            return [], [str(error)]
        finally:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            path.write_bytes(before)
            path.chmod(facts.st_mode & 0o777)
            os.utime(path, ns=(facts.st_atime_ns, facts.st_mtime_ns))

    def check(self, cases):
        for path, harm in cases:
            with self.subTest(part=str(path.relative_to(self.top)), harm=harm.__name__):
                items, problems = self.harmed(path, harm)
                gone = {(item.kind, item.name) for item in items if item.action == clean.REMOVE}
                self.assertLessEqual(gone, MERGED, [(item.name, item.reason) for item in items])
                named = {item.name for item in items if item.kind == clean.WORKTREE}
                self.assertTrue(problems or {"landed", "lane", "open"} <= named or any("nothing is removed here" in item.reason for item in items), (named, problems))

    def test_no_damage_to_one_part_removes_unsaved_work_or_hides_a_worktree(self):
        cases = [(path, harm) for path in self.parts() for harm in HARM]
        self.check(random.Random(SEED).sample(cases, SAMPLE))

    def test_without_damage_only_the_merged_work_goes(self):
        items, problems = clean.listed(self.main)
        self.assertEqual(({(item.kind, item.name) for item in items if item.action == clean.REMOVE}, problems), (MERGED, []))

    def test_a_broken_entry_of_a_worktree_keeps_everything_and_is_named(self):
        entry = self.main / ".git" / "worktrees" / "lane"
        for part in ("gitdir", "HEAD", "commondir"):
            for harm in (emptied, garbled, taken_away):
                with self.subTest(part=part, harm=harm.__name__):
                    items, problems = self.harmed(entry / part, harm)
                    self.assertEqual([item.name for item in items if item.action == clean.REMOVE], [])
                    self.assertTrue(problems or all("entry lane" in item.reason for item in items), items)

    def test_a_reading_that_nobody_expected_keeps_the_whole_project(self):
        with mock.patch.object(clean_git, "last_touch", side_effect=KeyError("new")):
            items, problems = clean.listed(self.main)
        self.assertEqual(([item for item in items if item.action == clean.REMOVE], len(problems)), ([], 1))
        self.assertIn("a form that STEER-IT does not know", problems[0])

    def test_a_branch_that_an_open_rebase_moves_stays(self):
        steps = self.main / ".git" / "worktrees" / "open" / "rebase-merge"
        steps.mkdir()
        tip = git(self.main, "rev-parse", "done").strip()
        (steps / "update-refs").write_text(f"refs/heads/done\n{tip}\n{tip}\n")
        self.assertNotIn((clean.BRANCH, "done"), {(item.kind, item.name) for item in clean.listed(self.main)[0]})


class Hidden(Workspace):
    def setUp(self):
        super().setUp()
        self.lane()
        self.land("lane")
        self.place = self.top / "lanes" / "lane"

    def reason(self):
        items = {(item.kind, item.name): item for item in clean.listed(self.main)[0]}
        return items[clean.WORKTREE, "lane"].action, items[clean.WORKTREE, "lane"].reason

    def test_an_edit_that_git_status_misses_stays(self):
        index = Path(git(self.place, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
        one = next(path for path in sorted(self.place.iterdir()) if path.is_file() and path.name != ".git")
        text, facts, listed = one.read_bytes(), one.stat(), index.stat()
        one.write_bytes(text.swapcase())
        self.assertNotEqual(one.read_bytes(), text)
        os.utime(one, ns=(facts.st_atime_ns, facts.st_mtime_ns))
        os.utime(index, ns=(listed.st_atime_ns, listed.st_mtime_ns + 5_000_000_000))
        with mock.patch.object(clean_git, "STRICT", ["-c", "core.trustctime=false", "-c", "core.checkStat=minimal"]), mock.patch.object(clean_git, "last_touch", return_value=0.0):
            self.assertEqual(git(self.place, "-c", "core.trustctime=false", "-c", "core.checkStat=minimal", "status", "--porcelain"), "")
            action, reason = self.reason()
        self.assertEqual(action, clean.KEEP)
        self.assertIn("an unsaved change that git status does not show", reason)

    def test_a_text_that_only_the_git_folder_of_the_worktree_holds_stays(self):
        (self.top / "draft").write_text("the only copy")
        blob = git(self.place, "hash-object", "-w", str(self.top / "draft")).strip()
        git(self.place, "update-ref", "refs/worktree/draft", blob)
        action, reason = self.reason()
        self.assertEqual(action, clean.KEEP)
        self.assertIn("refs/worktree/draft", reason)

    def test_a_note_between_the_logs_of_the_worktree_stays(self):
        logs = Path(git(self.place, "rev-parse", "--absolute-git-dir").strip()) / "logs"
        (logs / "note").write_text("remember this\n")
        action, reason = self.reason()
        self.assertEqual(action, clean.KEEP)
        self.assertIn("logs/note", reason)


class Projects(Workspace):
    def problems(self, *names):
        with mock.patch.object(clean.resolver, "workspace", return_value=self.main), mock.patch.object(clean.resolver, "projects", return_value=list(names)):
            return clean.listed(self.main)[1]

    def test_a_project_that_cannot_be_looked_at_is_named(self):
        lost, shut, away = (self.main / name for name in ("lost", "shut", "away"))
        lost.mkdir()
        (lost / ".git").symlink_to("nowhere")
        shut.mkdir()
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        away.symlink_to("nowhere")
        found = self.problems("lost", "shut", "away", "never-cloned")
        self.assertEqual([problem.partition(":")[0] for problem in found], ["lost", "shut", "away"])

    def test_a_colon_in_the_path_does_not_hide_a_broken_project(self):
        git(self.top, "clone", "--quiet", str(self.origin), str(self.top / "a:b"))
        self.main = self.top / "a:b"
        git(self.main, "init", "--quiet", "bad")
        (self.main / "bad" / ".git" / "HEAD").write_text("")
        self.assertIn("bad: Git cannot read this repository", self.problems("bad")[0])


if __name__ == "__main__":
    unittest.main()
