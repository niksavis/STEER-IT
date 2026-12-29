import os
import random
import shutil
import unittest
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_git, clean_judge
from tests.test_clean import Workspace, git

SEED, SAMPLE = 20261229, 80
ONLY_HERE = "2 commits"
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


def moved_away(path):
    path.rename(path.with_name(f"{path.name}.away"))


def a_file(path):
    moved_away(path)
    path.write_text("a file")


def a_link_to_nowhere(path):
    moved_away(path)
    path.symlink_to("nowhere")


def a_link_to_itself(path):
    moved_away(path)
    path.symlink_to(f"{path.name}.away")


HARM = (emptied, cut, garbled, longer, taken_away, closed, a_folder, a_loose_link)
FOLDER_HARM = (closed, a_file, a_link_to_nowhere, a_link_to_itself)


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
        place = self.top / "lanes" / "landed"
        tip = git(place, "rev-parse", "HEAD")
        self.dropped = [git(place, "commit-tree", "-p", tip, "-m", text, f"{tip}^{{tree}}") for text in ("idea", "undone")]
        git(place, "update-ref", "refs/worktree/idea", self.dropped[0])
        for commit in (self.dropped[1], tip):
            git(place, "update-ref", "-m", "commit: try", "refs/heads/landed", commit)

    def folders(self):
        home = self.main / ".git"
        return [path for path in sorted(home.rglob("*")) if path.is_dir() and "objects" not in path.parts and "hooks" not in path.parts]

    def commits(self):
        return [self.main / ".git" / "objects" / name[:2] / name[2:] for name in self.dropped]

    def parts(self):
        home = self.main / ".git"
        lanes = [self.top / "lanes" / name / ".git" for name in ("landed", "lane", "open")]
        return [path for path in sorted(home.rglob("*")) if path.is_file() and "objects" not in path.parts and "hooks" not in path.parts] + lanes

    def harmed(self, path, harm):
        if harm in FOLDER_HARM and path.is_dir():
            return self.folder_harmed(path, harm)
        before, facts = path.read_bytes(), path.stat()
        path.chmod(0o600)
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

    def folder_harmed(self, path, harm):
        away, mode = path.with_name(f"{path.name}.away"), path.stat().st_mode & 0o777
        harm(path)
        try:
            return clean.listed(self.main)
        except clean_git.SourceError as error:
            return [], [str(error)]
        finally:
            if away.exists():
                path.unlink()
                away.rename(path)
            path.chmod(mode)

    def check(self, cases):
        for path, harm in cases:
            with self.subTest(part=str(path.relative_to(self.top)), harm=harm.__name__):
                items, problems = self.harmed(path, harm)
                gone = {(item.kind, item.name) for item in items if item.action == clean.REMOVE}
                self.assertLessEqual(gone, MERGED, [(item.name, item.reason) for item in items])
                self.assertEqual([item.saves for item in items if item.action == clean.REMOVE and item.name == "landed" and not item.saves.startswith(ONLY_HERE) and (path.name, harm) not in (("idea", taken_away), ("idea", a_folder))], [])
                named = {item.name for item in items if item.kind == clean.WORKTREE}
                self.assertTrue(problems or {"landed", "lane", "open"} <= named or any("nothing is removed here" in item.reason for item in items), (named, problems))
                kept = {item.name for item in items if item.kind == clean.BRANCH and item.action == clean.KEEP}
                self.assertTrue(problems or "alone" in kept or (path.name == "alone" and harm in (taken_away, a_folder)), (kept, problems))

    def test_no_damage_to_one_part_removes_unsaved_work_or_hides_a_worktree(self):
        cases = [(path, harm) for path in self.parts() for harm in HARM] + [(path, harm) for path in self.folders() for harm in FOLDER_HARM]
        self.check(random.Random(SEED).sample(cases, SAMPLE))

    def test_a_commit_that_cannot_be_read_keeps_the_worktree(self):
        cases = [(path, harm) for path in self.commits() for harm in (emptied, garbled, taken_away, closed)]
        self.check(cases)
        for path, harm in cases:
            with self.subTest(harm=harm.__name__):
                landed = next(item for item in self.harmed(path, harm)[0] if item.name == "landed")
                self.assertEqual(landed.action, clean.KEEP)
                self.assertRegex(landed.reason, "reports damage|could not read everything|cannot read the commit|refs/worktree/idea lies in its Git folder")

    def test_a_folder_of_git_that_cannot_be_read_hides_no_work(self):
        home = self.main / ".git" / "worktrees"
        self.check([(path, harm) for path in (home, home / "landed" / "refs", home / "landed" / "refs" / "worktree", home / "landed" / "logs") for harm in FOLDER_HARM])

    def test_a_folder_of_branches_that_cannot_be_read_keeps_everything_and_is_named(self):
        tip = git(self.main, "rev-parse", "refs/heads/alone")
        git(self.main, "branch", "deep/work", "refs/heads/done")
        heads = self.main / ".git" / "refs" / "heads"
        for packed in (False, True):
            if packed:
                git(self.main, "pack-refs", "--all")
            git(self.main, "update-ref", "-m", "commit: more", "refs/heads/deep/work", tip)
            self.assertEqual(next(item.action for item in clean.listed(self.main)[0] if item.name == "deep/work"), clean.KEEP)
            for path in (heads / "deep", heads):
                for harm in FOLDER_HARM:
                    with self.subTest(packed=packed, part=path.name, harm=harm.__name__):
                        items, problems = self.folder_harmed(path, harm)
                        self.assertEqual([item.name for item in items if item.action == clean.REMOVE], [])
                        self.assertTrue(problems or all("nothing is removed here" in item.reason for item in items), problems)
            git(self.main, "update-ref", "refs/heads/deep/work", "refs/heads/done")

    def test_a_branch_file_that_was_lost_does_not_show_an_older_packed_value_as_merged(self):
        tip = git(self.main, "rev-parse", "refs/heads/alone")
        git(self.main, "branch", "work", "refs/heads/done")
        git(self.main, "pack-refs", "--all")
        git(self.main, "update-ref", "-m", "commit: more", "refs/heads/work", tip)
        (self.main / ".git" / "refs" / "heads" / "work").unlink()
        self.assertEqual(next(item.action for item in clean.listed(self.main)[0] if item.name == "work"), clean.KEEP)

    def test_a_branch_that_is_a_name_of_nothing_keeps_everything(self):
        git(self.main, "symbolic-ref", "refs/heads/alias", "refs/heads/nothing")
        items, problems = clean.listed(self.main)
        self.assertEqual([item.name for item in items if item.action == clean.REMOVE], [])
        self.assertIn("alias", " ".join(problems))

    def test_damage_that_only_the_check_of_git_reports_keeps_everything(self):
        self.assertIn(clean.REMOVE, [item.action for item in clean.listed(self.main)[0]])
        tags = self.main / ".git" / "refs" / "tags"
        tags.mkdir(exist_ok=True)
        (tags / "broken").write_text("no commit\n")
        items, problems = clean.listed(self.main)
        self.assertEqual([item.name for item in items if item.action == clean.REMOVE], [])
        self.assertIn("reports damage", " ".join([*problems, *(item.reason for item in items)]))

    def test_a_damaged_line_of_a_history_keeps_the_branch_or_the_worktree(self):
        git_folder = self.main / ".git"
        extra = git(self.main, "commit-tree", "-p", "refs/heads/done", "-m", "extra", "refs/heads/done^{tree}")
        tip = git(self.main, "rev-parse", "refs/heads/done")
        for commit in (extra, tip):
            git(self.main, "update-ref", "-m", "commit: try", "refs/heads/done", commit)
        logs = {"done": git_folder / "logs" / "refs" / "heads" / "done", "landed": git_folder / "logs" / "refs" / "heads" / "landed"}
        whole = {item.name: item for item in clean.listed(self.main)[0]}
        self.assertEqual([(whole[name].action, whole[name].saves[:2]) for name in logs], [(clean.REMOVE, "1 "), (clean.REMOVE, "2 ")])
        for name, log in logs.items():
            before = log.read_bytes()
            lines = before.splitlines(keepends=True)
            first, last = lines[-2], lines[-1]
            for harm, row in {"zero": b"\0" * len(first), "zero with its end": b"\0" * (len(first) - 1) + b"\n", "cut": first[:60] + b"\n", "wrong": first[:50] + b"x" + first[51:], "one word": first[:40] + b"\n", "empty": b"\n"}.items():
                with self.subTest(name=name, harm=harm):
                    log.write_bytes(b"".join([*lines[:-2], row, last]))
                    self.assertEqual(next(item.action for item in clean.listed(self.main)[0] if item.name == name), clean.KEEP)
            with self.subTest(name=name, harm="end missing"):
                log.write_bytes(b"".join(lines[:-1]))
                self.assertEqual(next(item.action for item in clean.listed(self.main)[0] if item.name == name), clean.KEEP)
            log.write_bytes(before)

    def test_a_worktree_with_a_damaged_or_missing_record_of_its_last_places_stays(self):
        admin = self.main / ".git" / "worktrees" / "landed"
        (admin / "ORIG_HEAD").write_text(self.dropped[0] + "\n")
        self.assertEqual(next(item.action for item in clean.listed(self.main)[0] if item.name == "landed"), clean.REMOVE)
        for name, harms in {"ORIG_HEAD": (emptied, cut, garbled, closed), "logs/HEAD": (emptied, garbled, closed, taken_away)}.items():
            for harm in harms:
                with self.subTest(part=name, harm=harm.__name__):
                    self.assertEqual(next(item.action for item in self.harmed(admin / name, harm)[0] if item.name == "landed"), clean.KEEP)

    def test_a_default_branch_with_a_commit_that_origin_lacks_is_listed_and_stays(self):
        git(self.main, "checkout", "-q", "-b", "other")
        self.assertNotIn("trunk", {item.name for item in clean.listed(self.main)[0]})
        git(self.main, "update-ref", "-m", "commit: more", "refs/heads/trunk", git(self.main, "rev-parse", "refs/heads/alone"))
        item = next(item for item in clean.listed(self.main)[0] if item.name == "trunk")
        self.assertEqual(item.action, clean.KEEP)
        self.assertIn("does not have all of its commits", item.reason)

    def test_a_branch_that_is_another_name_keeps_everything(self):
        git(self.main, "symbolic-ref", "refs/heads/alias", "refs/heads/done")
        items = clean.listed(self.main)[0]
        self.assertEqual({item.action for item in items}, {clean.KEEP})
        self.assertIn("only another name for a branch", items[0].reason)

    def test_the_list_starts_no_hook_of_the_repository(self):
        ran = self.top / "ran"
        for name in ("post-index-change", "reference-transaction", "post-checkout"):
            hook = self.main / ".git" / "hooks" / name
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f"#!/bin/sh\necho {name} >> '{ran}'\n")
            hook.chmod(0o755)
        git(self.main, "update-index", "--force-write-index")
        self.assertEqual(ran.read_text(), "post-index-change\n")
        ran.unlink()
        clean.listed(self.main)
        self.assertFalse(ran.exists())

    def test_without_damage_only_the_merged_work_goes(self):
        items, problems = clean.listed(self.main)
        self.assertEqual([item.saves for item in items if item.name == "landed"], ["2 commits that trunk does not have"])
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
        done = {(item.kind, item.name): item for item in clean.listed(self.main)[0]}[clean.BRANCH, "done"]
        self.assertEqual((done.action, done.reason), (clean.KEEP, clean_judge.OPEN))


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

    def test_each_kind_of_edit_of_a_saved_file_shows_in_the_comparison(self):
        (self.place / "tool").write_text("run\n")
        (self.place / "tool").chmod(0o755)
        (self.place / "link").symlink_to("text")
        self.commit(self.place, "more kinds")
        self.assertEqual(clean_git.compared(self.place), [])
        for name, edit in (
            ("tool", lambda path: path.chmod(0o644)),
            ("text", lambda path: path.chmod(0o755)),
            ("text", lambda path: path.write_text("other")),
            ("text", lambda path: path.unlink()),
            ("link", lambda path: (path.unlink(), path.symlink_to("tool"))),
            ("link", lambda path: (path.unlink(), path.write_text("text"))),
            ("tool", lambda path: (path.unlink(), path.symlink_to("text"))),
        ):
            with self.subTest(name=name):
                edit(self.place / name)
                self.assertEqual(clean_git.compared(self.place), [name])
                git(self.place, "checkout", "HEAD", "--", name)
        self.assertEqual(clean_git.compared(self.place), [])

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
