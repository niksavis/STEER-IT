import contextlib
import io
import itertools
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_files, clean_git, clean_mounts, clean_use, cli, guard, lifecycle
from steer_it.clean_files import Unproved
from steer_it.session import SourceError

NAME = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
REAL_WORKERS = clean_use._workers
CLOCK = itertools.count(int(time.time()) - 40_000)


def git(place, *words):
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    done = subprocess.run(["git", *words], cwd=place, env=kept | NAME | {"GIT_COMMITTER_DATE": f"@{next(CLOCK)} +0000"}, capture_output=True, text=True, check=False)
    if done.returncode:
        raise AssertionError(f"{words}: {done.stderr}")
    return done.stdout.strip()


def changed(before, after):
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def everything(top):
    found = {}
    for folder, names, files in os.walk(top):
        for name in [*names, *files]:
            about = os.lstat(Path(folder, name))
            is_object = name in files and "/.git/objects/" in f"{folder}/"
            found[str(Path(folder, name))] = (about.st_mode, about.st_size, 0 if is_object else about.st_mtime_ns, about.st_ino)
    return found


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.set(mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.top / "state")}))
        self.entries = self.set(mock.patch.object(clean_use.claude, "_entries", return_value=[]))
        self.workers = self.set(mock.patch.object(clean_use, "_workers", return_value=([], [])))
        for tool in (clean_use.codex, clean_use.copilot):
            self.set(mock.patch.object(tool, "_home", return_value=self.top / "none"))
        self.set(mock.patch.object(clean, "QUIET_SECONDS", 0))
        self.origin = self.top / "origin.git"
        self.main = self.top / "app"
        git(self.top, "init", "--quiet", "--bare", "--initial-branch=trunk", str(self.origin))
        git(self.top, "init", "--quiet", "--initial-branch=trunk", str(self.main))
        git(self.main, "remote", "add", "origin", str(self.origin))
        (self.main / ".gitignore").write_text("*.log\n.venv/\nbuild/\n.env*\ncache/\n")
        (self.main / "text").write_text("one\n\n\ntwo\n\n\nthree\n")
        self.commit(self.main, "first")
        git(self.main, "push", "--quiet", "--set-upstream", "origin", "trunk")

    def set(self, patch):
        found = patch.start()
        self.addCleanup(patch.stop)
        return found

    def commit(self, place, message):
        git(place, "add", "--all")
        git(place, "commit", "--quiet", "-m", message)

    def lane(self, name="lane", files=(("new", "work\n"),)):
        place = self.top / "lanes" / name
        git(self.main, "worktree", "add", "--quiet", "-b", name, str(place))
        for path, text in files:
            (place / path).write_text(text)
            self.commit(place, f"change {path}")
        return place

    def land(self, name="lane"):
        git(self.main, "merge", "--quiet", "--no-ff", "-m", "merge", name)
        git(self.main, "push", "--quiet")

    def ask(self, name="lane", ref="refs/pull/7/head"):
        git(self.main, "push", "--quiet", "--force", "origin", f"{name}:{ref}")

    def squash(self, name="lane"):
        self.ask(name)
        git(self.main, "merge", "--quiet", "--squash", name)
        self.commit(self.main, "squashed")
        git(self.main, "push", "--quiet")

    def listed(self):
        items, problems = clean.listed(self.main)
        self.assertEqual(problems, [])
        return {(item.kind, item.name): item for item in items}

    def goes(self, reason, name="lane", kind=clean.WORKTREE):
        return self._judged(clean.REMOVE, reason, name, kind)

    def stays(self, reason, name="lane", kind=clean.WORKTREE):
        return self._judged(clean.KEEP, reason, name, kind)

    def _judged(self, action, reason, name, kind):
        item = self.listed()[kind, name]
        self.assertEqual(item.action, action, item.reason)
        self.assertIn(reason, item.reason)
        return item


class Merged(Workspace):
    def test_a_merge_commit_is_a_proof(self):
        self.lane()
        self.stays("1 of its commits is not on trunk")
        self.land()
        self.goes("merged into trunk")

    def test_a_squash_is_a_proof_also_when_the_same_file_changed_later(self):
        self.lane(files=(("text", "ONE\n\n\ntwo\n\n\nthree\n"), ("new", "work\n")))
        self.squash()
        (self.main / "text").write_text("other\n\n\ntwo\n\n\nthree\n")
        self.commit(self.main, "later")
        git(self.main, "push", "--quiet")
        self.goes("by a squash or a rebase")

    def test_a_rebase_is_a_proof(self):
        self.lane(files=(("new", "work\n"), ("more", "work\n")))
        (self.main / "other").write_text("x\n")
        self.commit(self.main, "other")
        self.ask()
        git(self.main, "cherry-pick", "trunk..lane")
        git(self.main, "push", "--quiet")
        self.goes("by a squash or a rebase")

    def test_a_commit_after_the_squash_is_no_proof(self):
        place = self.lane()
        self.squash()
        (place / "late").write_text("more\n")
        self.commit(place, "after the squash")
        self.stays("not on trunk")

    def test_a_merge_that_origin_does_not_have_is_no_proof(self):
        self.lane()
        git(self.main, "merge", "--quiet", "--no-ff", "-m", "merge", "lane")
        self.stays("not on trunk")

    def test_a_branch_that_was_pushed_and_removed_on_origin_is_no_proof(self):
        self.lane()
        git(self.main, "push", "--quiet", "origin", "lane")
        git(self.origin, "update-ref", "-d", "refs/heads/lane")
        self.stays("not on trunk")

    def test_a_part_that_was_undone_after_the_squash_is_no_proof(self):
        place = self.lane(files=(("text", "ONE\n\n\ntwo\n\n\nTHREE\n"), ("new", "work\n"), ("more", "work\n")))
        self.squash()
        self.goes("by a squash or a rebase")
        for name, left in (("more", None), ("text", "ONE\n\n\ntwo\n\n\nthree\n")):
            with self.subTest(name):
                if left is None:
                    (place / name).unlink()
                else:
                    (place / name).write_text(left)
                self.commit(place, "undo")
                self.stays("not on trunk")
                git(place, "reset", "--quiet", "--hard", "HEAD~1")
                self.goes("by a squash or a rebase")

    def test_a_part_that_was_undone_after_a_second_squash_or_a_rebase_is_no_proof(self):
        whole = (self.main / "text").read_text()
        for how in ("two squashes", "rebase"):
            for undone in ("text", "new"):
                name = f"{how}-{undone}".replace(" ", "-")
                with self.subTest(name):
                    place = self.lane(name, files=(("text", "ONE\n\n\ntwo\n\n\nthree\n"),))
                    if how == "two squashes":
                        self.squash(name)
                    (place / "new").write_text(name)
                    self.commit(place, "second part")
                    if how == "two squashes":
                        self.squash(name)
                    else:
                        (self.main / "other").write_text(name)
                        self.commit(self.main, "other")
                        self.ask(name)
                        git(self.main, "cherry-pick", f"trunk..{name}")
                        git(self.main, "push", "--quiet")
                    self.goes("by a squash or a rebase", name)
                    if undone == "text":
                        (place / "text").write_text(whole)
                    else:
                        (place / "new").unlink()
                    self.commit(place, "undo")
                    self.stays("not on trunk", name)
                    git(self.main, "worktree", "remove", str(place))
                    self.stays("not on trunk", name, clean.BRANCH)
                    (self.main / "text").write_text(whole)
                    (self.main / "new").unlink()
                    self.commit(self.main, "start again")
                    git(self.main, "push", "--quiet")

    def test_a_squash_without_a_pull_request_stays_with_a_hint(self):
        self.lane()
        self.squash()
        self.goes("by a squash or a rebase, and pull request 7 of origin holds its last commit")
        git(self.origin, "update-ref", "-d", "refs/pull/7/head")
        self.stays("seem to be there by a squash or a rebase, but no pull request of origin has its last commit as its head")

    def test_a_merge_request_is_a_proof_too_and_a_branch_with_such_a_name_is_none(self):
        self.lane()
        self.squash()
        git(self.origin, "update-ref", "refs/merge-requests/12/head", "refs/pull/7/head")
        git(self.origin, "update-ref", "-d", "refs/pull/7/head")
        self.goes("merge request 12 of origin holds its last commit")
        git(self.origin, "update-ref", "refs/heads/refs/pull/7/head", "refs/merge-requests/12/head")
        git(self.origin, "update-ref", "-d", "refs/merge-requests/12/head")
        self.stays("no pull request of origin")

    def test_an_open_pull_request_stays(self):
        self.lane()
        self.ask()
        self.stays("1 of its commits is not on trunk of origin")

    def test_a_change_of_mind_that_was_not_pushed_is_no_proof(self):
        cases = {
            "same place": ((("same", "one\n"), ("same", "two\n")), ("same", "one\n")),
            "only the second": ((("kept", "x\n"), ("debug", "x\n")), ("debug", None)),
        }
        for name, (files, (path, left)) in cases.items():
            with self.subTest(name):
                lane = name.replace(" ", "-")
                place = self.lane(lane, files=files)
                self.ask(lane)
                git(self.main, "cherry-pick", f"trunk..{lane}")
                git(self.main, "push", "--quiet")
                self.goes("by a squash or a rebase", lane)
                (place / path).write_text(left) if left else (place / path).unlink()
                self.commit(place, "undo")
                self.stays("no pull request of origin", lane)
                git(place, "reset", "--quiet", "--hard", "HEAD~2")
                self.stays("no pull request of origin", lane)

    def test_an_amended_commit_that_was_not_pushed_is_no_proof(self):
        place = self.lane(files=(("text", "ONE\n\n\ntwo\n\n\nTHREE\n"),))
        self.squash()
        (place / "text").write_text("ONE\n\n\ntwo\n\n\nthree\n")
        git(place, "commit", "--quiet", "--all", "--amend", "-m", "less")
        self.stays("not on trunk")
        for _ in range(2):
            git(self.main, "revert", "--no-edit", "HEAD")
        git(self.main, "push", "--quiet")
        self.stays("no pull request of origin")

    def test_a_squash_of_a_branch_that_took_trunk_in_and_changed_its_mind_is_a_proof(self):
        place = self.lane(files=(("new", "first\n"), ("new", "second\n"), ("more", "x\n")))
        (self.main / "text").write_text("one\n\n\nTWO\n\n\nthree\n")
        self.commit(self.main, "other")
        git(self.main, "push", "--quiet")
        git(place, "merge", "--quiet", "-m", "take trunk in", "trunk")
        (place / "more").unlink()
        self.commit(place, "not needed")
        self.squash()
        self.goes("by a squash or a rebase")

    def test_too_many_commits_are_no_proof(self):
        self.lane()
        self.squash()
        with mock.patch.object(clean_git, "MOST_COMPARED", 0):
            self.stays("too many commits to compare")

    def test_a_squash_that_origin_took_back_later_is_still_a_proof(self):
        self.lane()
        self.squash()
        git(self.main, "revert", "--no-edit", "HEAD")
        git(self.main, "push", "--quiet")
        self.goes("by a squash or a rebase")

    def test_commits_that_together_change_nothing_are_no_proof(self):
        place = self.lane()
        (place / "new").unlink()
        self.commit(place, "back")
        self.stays("together they change nothing")

    def test_a_union_file_is_no_proof(self):
        (self.main / ".gitattributes").write_text("list merge=union\n")
        (self.main / "list").write_text("a\nb\n")
        self.commit(self.main, "union")
        git(self.main, "push", "--quiet")
        self.lane(files=(("list", "a\nb\nc\n"),))
        self.squash()
        self.stays("a merge rule of Git")

    def test_a_union_rule_that_only_a_file_on_disk_gives_is_no_proof(self):
        self.lane()
        self.squash()
        self.goes("by a squash or a rebase")
        (self.main / ".gitattributes").write_text("new merge=union\n")
        self.stays("a merge rule of Git")

    def test_a_merge_driver_for_every_file_is_no_proof(self):
        self.lane()
        self.squash()
        git(self.main, "config", "merge.default", "union")
        self.stays("a merge rule of Git")

    def renamed(self):
        lines = [f"{number}\n" for number in range(30)]
        (self.main / "a.txt").write_text("".join(lines))
        self.commit(self.main, "long")
        git(self.main, "push", "--quiet")
        self.lane(files=(("a.txt", "".join(["work\n", *lines[1:]])),))
        self.ask()
        git(self.main, "mv", "a.txt", "a.gen")
        (self.main / "a.gen").write_text("".join([*lines[:-1], "other\n"]))
        self.commit(self.main, "renamed")
        git(self.main, "push", "--quiet")

    def test_a_merge_program_of_the_repository_is_not_started_and_proves_nothing(self):
        started = self.top / "started"
        git(self.main, "config", "merge.own.driver", f"touch '{started}'")
        info = clean_git.common(self.main) / "info" / "attributes"
        info.parent.mkdir(exist_ok=True)
        wide = self.top / "wide"
        git(self.main, "config", "core.attributesFile", str(wide))
        self.renamed()
        for place in (self.main / ".gitattributes", info, wide):
            with self.subTest(place.name):
                place.write_text("*.gen merge=own\n")
                before = everything(self.top)
                self.stays("1 of its commits is not on trunk")
                self.assertEqual(changed(before, everything(self.top)), [])
                git(self.main, "merge-tree", "trunk", "lane")
                self.assertTrue(started.exists())
                started.unlink()
                place.unlink()

    def test_a_union_rule_for_a_new_name_of_a_file_is_no_proof(self):
        (self.main / ".gitattributes").write_text("*.gen merge=union\n")
        lines = [f"{number}\n" for number in range(30)]
        (self.main / "a.txt").write_text("".join(lines))
        self.commit(self.main, "long")
        git(self.main, "push", "--quiet")
        self.lane(files=(("a.txt", "".join(lines[1:])),))
        self.ask()
        git(self.main, "mv", "a.txt", "a.gen")
        (self.main / "a.gen").write_text("".join(["other\n", *lines[1:]]))
        self.commit(self.main, "renamed")
        git(self.main, "push", "--quiet")
        self.stays("1 of its commits is not on trunk")

    def test_a_union_rule_for_another_file_does_not_stop_the_proof(self):
        (self.main / ".gitattributes").write_text("list merge=union\n")
        (self.main / "list").write_text("a\n")
        self.commit(self.main, "union")
        git(self.main, "push", "--quiet")
        self.lane()
        (self.main / "list").write_text("a\nb\n")
        self.squash()
        self.goes("by a squash or a rebase")

    def test_a_repository_without_origin_keeps_everything(self):
        self.lane()
        self.land()
        git(self.main, "remote", "remove", "origin")
        self.stays("no remote named origin")

    def test_an_origin_that_does_not_answer_keeps_everything(self):
        self.lane()
        self.land()
        git(self.main, "branch", "loose", "lane")
        self.origin.rename(self.top / "away")
        self.assertGreater(self.stays("origin gave no answer").size, 0)
        self.assertIsNotNone(self.stays("origin gave no answer", "loose", clean.BRANCH).size)

    def test_a_newer_origin_is_no_proof_until_it_is_fetched(self):
        self.lane()
        self.land()
        other = self.top / "other"
        git(self.top, "clone", "--quiet", str(self.origin), str(other))
        (other / "newer").write_text("x\n")
        self.commit(other, "newer")
        git(other, "push", "--quiet")
        self.stays("Run: git fetch origin")
        git(self.main, "fetch", "--quiet")
        self.goes("merged into trunk")


class Kept(Workspace):
    def setUp(self):
        super().setUp()
        self.place = self.lane()
        self.land()

    def test_unsaved_work_stays(self):
        (self.place / "new").write_text("changed\n")
        self.stays("unsaved or new file, such as new")

    def test_a_new_file_stays(self):
        (self.place / "note").write_text("x")
        self.stays("unsaved or new file, such as note")

    def test_a_change_that_git_is_told_not_to_show_stays(self):
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag):
                git(self.place, "update-index", f"--{flag}", "new")
                self.stays("Git is told not to look")
                git(self.place, "update-index", f"--no-{flag}", "new")

    def test_an_open_step_stays(self):
        admin = clean_git.own(self.place)
        for name in clean_git.OPEN_STEPS:
            with self.subTest(name):
                (admin / name).write_text(git(self.place, "rev-parse", "HEAD") + "\n" if name.endswith("_HEAD") else "x")
                self.stays("a merge, rebase or bisect is open in it")
                (admin / name).unlink()

    def test_an_ignored_file_is_saved_and_a_cache_or_a_copy_is_not(self):
        (self.place / "run.log").write_text("result")
        for place in (self.main, self.place):
            (place / "same.log").write_text("same")
        for cache in (".venv", "cache"):
            (self.place / cache).mkdir()
            (self.place / cache / "x.log").write_text("cached")
        (self.place / "cache" / clean_files.TAG).write_bytes(clean_files.SIGNATURE)
        self.assertEqual(self.goes("merged").saves, "1 ignored file, 6 bytes")

    def test_a_settings_file_with_secrets_stays_unless_a_package_brought_it(self):
        (self.place / ".venv").mkdir()
        (self.place / ".venv" / ".env.example").write_text("x")
        self.goes("merged")
        for name in (".venv/.env", ".env.local"):
            (self.place / name).write_text("x")
            self.stays(f"{name}, which can hold secrets")
            (self.place / name).unlink()

    def test_a_folder_that_now_belongs_to_another_repository_stays(self):
        self.place.rename(self.top / "away")
        other = self.top / "other"
        git(self.top, "clone", "--quiet", str(self.origin), str(other))
        git(other, "worktree", "add", "--quiet", "-b", "lane", str(self.place))
        (self.place / "late").write_text("x")
        self.commit(self.place, "only here")
        self.stays("now belongs to another repository")

    def test_a_folder_that_two_entries_name_stays(self):
        other = self.lane("other", files=(("second", "x\n"),))
        self.place.rename(self.top / "away")
        other.rename(self.place)
        self.stays("another worktree entry has its folder too")
        git(self.place, "worktree", "repair")
        items = [item for item in clean.listed(self.main)[0] if item.path == str(self.place)]
        self.assertEqual({item.branch: item.action for item in items}, {"lane": clean.KEEP, "other": clean.KEEP})
        for item in items:
            self.assertIn("another worktree entry has its folder too", item.reason)

    def test_a_folder_that_is_mounted_in_it_stays(self):
        disk = clean_mounts.Mount("8:1", "/data", str(self.place / ".venv"))
        with mock.patch.object(clean_mounts, "world", return_value=clean_mounts.World("here", (disk,))):
            self.stays("another folder is mounted in it")

    def test_many_ignored_bytes_stay(self):
        (self.place / "run.log").write_text("result")
        with mock.patch.object(clean_files, "MOST_SAVED", 3):
            self.stays("no known cache")

    def test_a_repository_inside_stays_also_in_a_cache(self):
        for count, (inner, bare) in enumerate((("build/clone", ()), ("build/clone", ("--bare",)), (".venv/src/clone", ()), (".venv/src/clone", ("--bare",)))):
            with self.subTest(inner=inner, bare=bare):
                (self.place / inner).mkdir(parents=True)
                git(self.top, "init", "--quiet", *bare, str(self.place / inner))
                self.stays("another Git repository lies in it")
                (self.place / inner).rename(self.top / f"moved-{count}")
                self.goes("merged")
                (self.place / inner).parent.rmdir()

    def test_a_folder_that_cannot_be_read_stays(self):
        tree = clean_git.trees(self.main)[1]
        with mock.patch.object(clean_files.os, "scandir", side_effect=PermissionError), self.assertRaisesRegex(Unproved, "cannot be read"):
            clean_files.check(tree, self.main)

    def test_a_worktree_on_no_branch_or_on_the_default_branch_stays(self):
        git(self.place, "checkout", "--quiet", "--detach")
        self.stays("on no branch")
        git(self.main, "checkout", "--quiet", "--detach")
        git(self.place, "checkout", "--quiet", "trunk")
        self.stays("the default branch")

    def test_two_worktrees_on_one_branch_stay(self):
        git(self.main, "worktree", "add", "--quiet", "--force", str(self.top / "lanes" / "second"), "lane")
        self.stays("another worktree is on lane too")
        self.stays("another worktree is on lane too", "second")

    def test_a_submodule_stays(self):
        head = clean_git.text(self.place, "rev-parse", "HEAD")
        git(self.place, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
        git(self.place, "commit", "--quiet", "-m", "sub")
        (self.place / "sub").mkdir()
        self.land()
        self.stays("it holds a submodule")

    def test_work_in_the_last_minutes_stays(self):
        with mock.patch.object(clean, "QUIET_SECONDS", 300):
            self.stays("it stays for 5 min after that")

    def test_a_step_of_git_that_only_its_folder_shows_stays(self):
        admin = clean_git.own(self.place)
        for log in ((clean_git.common(self.main) / "logs" / "refs" / "heads" / "lane"), admin / "logs" / "HEAD"):
            log.write_text("".join(f"{line.rpartition('> ')[0]}> 1000000000 +0000\t{line.partition(chr(9))[2]}" for line in log.read_text().splitlines(keepends=True)))
        with mock.patch.object(clean, "QUIET_SECONDS", 300):
            for path in sorted(admin.rglob("*")):
                os.utime(path, (1_000_000_000, 1_000_000_000))
            self.goes("merged")
            os.utime(admin / "index")
            self.stays("Git worked in it 0 min ago")

    def test_a_file_that_a_filter_changes_stays(self):
        (clean_git.common(self.main) / "info").mkdir(exist_ok=True)
        (clean_git.common(self.main) / "info" / "attributes").write_text("new filter=short\n")
        self.stays("a filter of Git changes 1 of its files, such as new")

    def test_a_filter_of_the_repository_is_not_started(self):
        started = self.top / "started"
        (clean_git.common(self.main) / "info").mkdir(exist_ok=True)
        (clean_git.common(self.main) / "info" / "attributes").write_text("new filter=short\n")
        git(self.main, "config", "filter.short.clean", f"tee -a '{started}'")
        (self.place / "new").write_text("WORK\n")
        before = everything(self.top)
        self.stays("a filter of Git changes 1 of its files, such as new")
        self.assertEqual(changed(before, everything(self.top)), [])
        git(self.place, "status")
        self.assertTrue(started.exists())

    def test_a_disk_of_its_own_stays(self):
        about = list(os.lstat(self.place))
        about[stat.ST_DEV] += 1
        real, other = os.lstat, os.stat_result(about)
        with mock.patch.object(clean_files.os, "lstat", side_effect=lambda path, **words: other if Path(path) == self.place else real(path, **words)):
            self.stays("another disk is mounted in it")

    def test_a_rebase_without_a_commit_of_its_own_is_no_work(self):
        place = self.lane("fresh", files=())
        (self.main / "other").write_text("x\n")
        self.commit(self.main, "other")
        git(self.main, "push", "--quiet")
        git(place, "rebase", "--quiet", "trunk")
        self.stays("it stays for 24 h", "fresh")

    def test_a_new_worktree_without_a_commit_stays_for_a_day(self):
        self.lane("fresh", files=())
        self.stays("it stays for 24 h", "fresh")
        with mock.patch.object(clean, "UNUSED_SECONDS", 0):
            self.goes("merged", "fresh")

    def test_a_branch_without_a_history_stays(self):
        (clean_git.common(self.main) / "logs" / "refs" / "heads" / "lane").unlink()
        self.stays("no history")

    def test_a_folder_that_is_gone_stays(self):
        self.place.rename(self.top / "away")
        self.stays("its folder is gone")

    def test_a_worktree_of_an_unknown_form_stays(self):
        admin = clean_git.own(self.place)
        for name in ("modules", "config.worktree"):
            with self.subTest(name):
                (admin / name).mkdir()
                self.stays(f"it has a form that STEER-IT does not know: {name} lies in its Git folder")
                (admin / name).rmdir()
        self.goes("merged")
        (self.place / ".git").rename(self.top / "link")
        self.stays("the link between Git and its folder is broken")
        (self.top / "link").rename(self.place / ".git")
        git(self.place, "checkout", "--quiet", "--orphan", "empty")
        self.stays("its branch has no commit")

    def test_a_setting_of_git_does_not_hide_a_change(self):
        cases = {
            "core.ignoreCase=true": lambda file: file.with_name(file.name.upper()).write_text("only here"),
            "core.fileMode=false": lambda file: file.chmod(0o755),
            "core.trustctime=false": self.rewrite,
        }
        for setting, change in cases.items():
            with self.subTest(setting):
                lane = setting.partition("=")[0].partition(".")[2]
                file = self.lane(lane, files=((lane, "work\n"),)) / lane
                self.land(lane)
                os.utime(file, (1_000_000_000, 1_000_000_000))
                git(file.parent, "status")
                self.goes("merged", lane)
                git(self.main, "config", *setting.split("="))
                change(file)
                self.stays("unsaved or new file", lane)

    def rewrite(self, file):
        while time.time() < int(file.stat().st_ctime) + 1.1:
            time.sleep(0.05)
        with open(file, "r+") as open_file:
            open_file.write("WORK\n")
        os.utime(file, (1_000_000_000, 1_000_000_000))

    def test_a_file_that_no_answer_of_git_names_keeps_it(self):
        (self.place / "late").write_text("only here")
        with mock.patch.object(clean_files, "_status", return_value=[]):
            self.stays("it has a new file that Git does not list: late")

    def test_an_old_file_of_grafts_proves_nothing(self):
        (self.place / "own").write_text("x")
        self.commit(self.place, "only here")
        tip = git(self.place, "rev-parse", "HEAD")
        info = self.main / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "grafts").write_text(f"{git(self.main, 'rev-parse', 'origin/trunk')} {tip}\n")
        self.stays("of its commits is not on trunk of origin")

    def test_a_branch_name_with_a_line_separator_is_read_whole(self):
        git(self.main, "branch", "lane\u2028x", "lane")
        (self.place / "own").write_text("x")
        self.commit(self.place, "only here")
        self.stays("of its commits is not on trunk of origin")
        git(self.main, "worktree", "remove", str(self.place))
        self.assertEqual(clean_git.branches(self.main)["lane"], git(self.main, "rev-parse", "lane"))

    def test_a_locked_worktree_without_its_link_is_of_an_unknown_form(self):
        git(self.main, "worktree", "lock", str(self.place))
        (self.place / ".git").unlink()
        self.stays("the link between Git and its folder is broken")

    def test_a_commit_in_a_submodule_that_the_lane_removed_keeps_it(self):
        other = self.top / "other"
        git(self.top, "clone", "--quiet", str(self.origin), str(other))
        git(self.place, "-c", "protocol.file.allow=always", "submodule", "add", "--quiet", str(other), "sub")
        self.commit(self.place, "add sub")
        (self.place / "sub" / "own").write_text("x")
        self.commit(self.place / "sub", "only here")
        git(self.place, "rm", "--quiet", "-f", "sub")
        self.commit(self.place, "remove sub")
        self.land()
        self.assertFalse((self.place / "sub").exists())
        self.stays("modules lies in its Git folder")

    def test_commits_that_only_the_history_names_are_saved_first(self):
        (self.place / "dropped").write_text("x")
        self.commit(self.place, "dropped")
        git(self.place, "update-ref", "-m", "back", "refs/heads/lane", "HEAD~1")
        git(self.place, "rm", "--quiet", "--cached", "dropped")
        (self.place / "dropped").unlink()
        self.assertEqual(self.goes("merged").saves, "1 commit that trunk does not have")

    def test_a_commit_that_only_the_old_side_of_the_history_names_is_saved_first(self):
        log = clean_git.common(self.main) / "logs" / "refs" / "heads" / "lane"
        head, tree = (clean_git.text(self.place, "rev-parse", name) for name in ("HEAD", "HEAD^{tree}"))
        lost = git(self.place, "commit-tree", tree, "-p", head, "-m", "lost")
        log.write_text(f"{lost} {head} t <t@example.invalid> {next(CLOCK)} +0000\tcommit (amend): x\n")
        self.assertEqual(self.goes("merged").saves, "1 commit that trunk does not have")

    def test_commits_that_only_the_folder_of_git_names_are_saved_first(self):
        tree, head = clean_git.text(self.place, "rev-parse", "HEAD^{tree}"), clean_git.text(self.place, "rev-parse", "HEAD")
        kept, fetched, before = (git(self.place, "commit-tree", tree, "-p", head, "-m", name) for name in ("kept", "fetched", "before"))
        git(self.place, "update-ref", "refs/worktree/kept", kept)
        admin = clean_git.own(self.place)
        (admin / "FETCH_HEAD").write_text(f"{fetched}\tnot-for-merge\tbranch 'x' of y\n")
        (admin / "ORIG_HEAD").write_text(f"{before}\n")
        self.assertEqual(self.goes("merged").saves, "3 commits that trunk does not have")

    def test_a_copy_that_the_main_folder_reaches_through_a_link_is_no_second_copy(self):
        (self.place / "build").mkdir()
        (self.place / "build" / "result").write_text("result")
        (self.main / "build").symlink_to(self.place / "build")
        self.assertEqual(self.goes("merged").saves, "1 ignored file, 6 bytes")


class Used(Workspace):
    def setUp(self):
        super().setUp()
        self.place = self.lane()
        self.land()

    def test_a_program_in_it_or_one_that_cannot_be_read_keeps_it(self):
        self.workers.return_value = ([clean_use.Worker(7, "vim", (str(self.place / "new"),))], [])
        self.stays("vim (process 7) works in it")
        self.workers.return_value = ([], [clean_use.Worker(8, "odd", ())])
        self.stays("cannot see where odd (process 8) works")

    def test_a_program_in_a_folder_with_a_longer_name_does_not_keep_it(self):
        self.workers.return_value = ([clean_use.Worker(7, "vim", (f"{self.place}-2/new",), (f"cat {self.place}-2/new {self.place}2",))], [])
        self.goes("merged")
        self.workers.return_value = ([clean_use.Worker(7, "vim", (), (f"cat '{self.place}'",))], [])
        self.stays("vim (process 7) works in it")

    def test_a_real_program_is_found_by_its_folder_its_words_and_its_open_file(self):
        held = self.place / "new"
        with open(held) as file:
            near = held.relative_to(self.top)
            for where, words, given in ((self.place, (), ()), (self.top, (str(held),), ()), (self.top, (f"--file={held}",), ()), (self.top, (str(near),), ()), (self.top, (f"--file={near}",), ()), (self.top, (f"of={near}",), ()), (self.top, (f"--open=file://{held}",), ()), (self.top, (f"sleep 30; echo x > {self.place}/late",), ()), (self.top, (f"{self.place}:/work",), ()), (self.top, (), (file.fileno(),))):
                with self.subTest(where=where, words=words, given=given):
                    child = subprocess.Popen([sys.executable, "-c", "import sys; print('up', flush=True); sys.stdin.read()", *words], cwd=where, stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=given)
                    self.addCleanup(child.stdout.close)
                    try:
                        child.stdout.readline()
                        mine = [worker for worker in REAL_WORKERS()[0] if worker.pid == child.pid]
                    finally:
                        child.stdin.close()
                        child.wait(10)
                    self.workers.return_value = (mine, [])
                    self.stays(f"process {child.pid}) works in it")

    def test_a_program_whose_first_thread_ended_keeps_it(self):
        words = "import ctypes, sys, threading, time; log = open('run.log', 'w'); threading.Thread(target=lambda: (print('up', flush=True), time.sleep(60))).start(); ctypes.CDLL(None).pthread_exit(None)"
        with subprocess.Popen([sys.executable, "-c", words], cwd=self.place, stdout=subprocess.PIPE, text=True) as child:
            self.addCleanup(child.kill)
            self.assertEqual(child.stdout.readline(), "up\n")
            until = time.monotonic() + 30
            while (state := clean_use.processes.every()[child.pid].state) != "Z" and time.monotonic() < until:
                time.sleep(0.01)
            self.assertEqual(state, "Z")
            mine = [worker for worker in REAL_WORKERS()[0] if worker.pid == child.pid]
            child.kill()
        self.assertIn(str(self.place / "run.log"), mine[0].places)
        self.workers.return_value = (mine, [])
        self.stays(f"process {child.pid}) works in it")

    def test_a_program_that_names_it_below_the_home_folder_keeps_it(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.top)}):
            for start in ("~", "$HOME", "${HOME}", '"$HOME"', "'/other/name'", "$WORK"):
                with self.subTest(start):
                    self.workers.return_value = ([clean_use.Worker(7, "bash", ("/",), (f"sleep 20; echo x > {start}/lanes/lane/late",))], [])
                    self.stays("bash (process 7) works in it")
            self.workers.return_value = ([clean_use.Worker(7, "bash", ("/",), ("cat ~/lanes/lane-2/late",))], [])
            self.goes("merged")

    def test_a_real_program_that_names_it_with_quote_marks_keeps_it(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.top)}):
            for start in ('"$HOME"/lanes', '"${HOME}"/"lanes"', "'/link/to/lanes'"):
                with self.subTest(start):
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"echo x > {start}/lane/late"], cwd="/")
                    try:
                        mine = [worker for worker in REAL_WORKERS()[0] if worker.pid == child.pid]
                    finally:
                        child.kill()
                        child.wait()
                    self.workers.return_value = (mine, [])
                    self.stays(f"(process {child.pid}) works in it")

    def test_a_session_keeps_it_until_it_is_done(self):
        entry = {"name": "worker", "cwd": str(self.place), "pid": 5, "state": "working"}
        self.entries.return_value = [entry]
        self.stays("the session worker works in it")
        self.entries.return_value = [entry | {"pid": None, "state": "blocked"}]
        self.stays("it can go on in it")
        self.entries.return_value = [entry | {"pid": None, "state": "done"}]
        self.goes("merged")

    def test_a_list_of_sessions_that_cannot_be_read_keeps_everything(self):
        self.entries.side_effect = SourceError("no answer")
        self.stays("cannot see every session: no answer")
        self.entries.side_effect = clean_use.claude.NotInstalled("none")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.top / "absent")}):
            self.goes("merged")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.top)}):
            self.stays("its program is not on PATH")

    def test_a_codex_or_copilot_list_that_cannot_be_read_keeps_everything(self):
        for tool in (clean_use.codex, clean_use.copilot):
            with self.subTest(tool=tool.__name__), mock.patch.object(tool, "_home", return_value=self.top), mock.patch.object(tool, "read", side_effect=SourceError("broken list")):
                self.stays("cannot see every session: broken list")

    def test_a_program_whose_open_files_cannot_be_read_is_named(self):
        with mock.patch.object(clean_use, "_places", side_effect=PermissionError), mock.patch.object(clean_use, "_at_the_top", return_value=False):
            seen, unread = REAL_WORKERS()
        self.assertEqual(seen, [])
        self.assertIn(os.getpid(), [worker.pid for worker in unread])

    def test_a_program_that_sees_the_folder_under_another_name_keeps_it(self):
        proc, inside = self.top / "proc", self.place / "new"
        for pid, world, lines in (("self", "mnt:[1]", ("/ /",)), ("7", "mnt:[2]", ("/ /", f"{self.place} /mnt/my\\040work"))):
            (proc / pid / "ns").mkdir(parents=True)
            (proc / pid / "ns" / "mnt").symlink_to(world)
            (proc / pid / "mountinfo").write_text("".join(f"{number} 1 8:1 {line} rw - ext4 disk rw\n" for number, line in enumerate(lines)))
        with mock.patch.object(clean_mounts.processes, "PROCESSES", proc):
            here = clean_mounts.world("self")
            self.assertIn(str(inside), clean_mounts.seen_from(here, 7, ("/mnt/my work/new",)))
            self.assertIn(str(self.place), clean_mounts.seen_from(here, 7, ("/mnt/my work",)))
            self.assertNotIn(str(self.place), clean_mounts.seen_from(here, 7, ("/mnt/other",)))
            (proc / "7" / "mountinfo").unlink()
            with self.assertRaises(OSError):
                clean_mounts.seen_from(here, 7, ("/mnt/my work",))

    def test_a_program_that_uses_a_second_name_of_the_folder_keeps_it(self):
        mounts = (clean_mounts.Mount("8:1", "/", "/"), clean_mounts.Mount("8:1", str(self.place), "/mnt/work"))
        here = clean_mounts.World(os.readlink("/proc/self/ns/mnt"), mounts)
        self.assertIn(str(self.place / "new"), clean_mounts.seen_from(here, os.getpid(), ("/mnt/work/new",)))

    def test_a_live_codex_session_with_the_name_of_an_ended_session_works(self):
        self.entries.return_value = [{"name": "one", "cwd": str(self.place), "state": "done"}]
        session = mock.Mock(place=str(self.top))
        session.name = "one"
        self.assertEqual(clean_use.users().resting, {"one"})
        with mock.patch.object(clean_use.codex, "_home", return_value=self.top), mock.patch.object(clean_use.codex, "read", return_value=[session]):
            self.assertEqual(clean_use.users().resting, frozenset())

    def test_a_waiting_session_without_a_folder_keeps_everything(self):
        self.entries.return_value = [{"name": "lost", "state": "blocked"}]
        self.stays("names no folder for lost")

    def test_a_codex_or_copilot_session_keeps_it(self):
        for tool, name in ((clean_use.codex, "Codex"), (clean_use.copilot, "Copilot")):
            for place, reason in ((str(self.place), f"the {name} session one works in it"), ("?", f"{name} names no folder for one")):
                session = mock.Mock(place=place)
                session.name = "one"
                with self.subTest(name=name, place=place), mock.patch.object(tool, "_home", return_value=self.top), mock.patch.object(tool, "read", return_value=[session]):
                    self.stays(reason)

    def test_a_record_of_steer_it_keeps_it_until_it_ended(self):
        with lifecycle.book() as book:
            book.create("codex-one")
            book.start("codex-one", [("worktree", str(self.place), lambda: None)], {})
        self.stays("the STEER-IT record of")

    def test_a_half_way_restart_keeps_it(self):
        with mock.patch.object(clean_use.half_way, "notes", return_value=[(self.top / "note.json", {"name": "worker", "place": str(self.place)})]):
            self.stays("a restart of worker")

    def test_a_lock_that_names_no_record_keeps_it(self):
        for text, reason in (("", "gives no reason"), ("standing lane, do not remove", "it is locked: standing lane"), ("claude agent x (pid 99999999)", "it is locked: claude agent")):
            with self.subTest(text):
                git(self.main, "worktree", "lock", *(("--reason", text) if text else ()), str(self.place))
                self.stays(reason)
                git(self.main, "worktree", "unlock", str(self.place))

    def test_a_lock_for_a_record_follows_the_record(self):
        git(self.main, "worktree", "lock", "--reason", "basicly lane: app-1", str(self.place))
        self.stays("cannot read that record")
        self.entries.return_value = [{"name": "worker", "cwd": str(self.place), "state": "done"}]
        for status, holder, judge, reason in (("closed", None, self.goes, "merged"), ("open", None, self.stays, "record app-1, which is not closed"), ("open", "worker", self.goes, "merged"), ("open", "other", self.stays, "is held by other")):
            ledger = mock.Mock()
            ledger.show.return_value = {"status": status}
            ledger.held.return_value = [{"id": "app-1", "holder": {"session": holder}}] if holder else []
            with self.subTest(status=status, holder=holder), mock.patch.object(clean_use.goal, "Ledger", return_value=ledger):
                judge(reason)


class Branches(Workspace):
    def setUp(self):
        super().setUp()
        git(self.main, "worktree", "remove", str(self.lane()))

    def test_a_merged_branch_without_a_worktree_goes(self):
        self.stays("not on trunk", kind=clean.BRANCH)
        self.land()
        self.assertGreater(self.goes("merged into trunk", kind=clean.BRANCH).size, -1)

    def test_a_branch_shows_the_size_of_what_only_it_holds(self):
        self.assertGreater(self.stays("not on trunk", kind=clean.BRANCH).size, 0)

    def test_a_branch_that_origin_still_has_stays(self):
        self.land()
        git(self.main, "push", "--quiet", "origin", "lane")
        self.stays("origin still has a branch of this name", kind=clean.BRANCH)

    def test_the_default_branch_and_the_branch_of_the_main_checkout_are_never_listed(self):
        self.land()
        git(self.main, "checkout", "--quiet", "lane")
        self.assertEqual(self.listed(), {})

    def test_a_branch_that_a_rebase_holds_stays(self):
        self.land()
        folder = clean_git.common(self.main) / "rebase-merge"
        folder.mkdir()
        (folder / "head-name").write_text("refs/heads/lane\n")
        self.stays(clean.OPEN, kind=clean.BRANCH)

    def test_a_worktree_on_a_branch_that_a_step_elsewhere_uses_stays(self):
        place = self.lane("low")
        git(place, "checkout", "--quiet", "-b", "top")
        (place / "more").write_text("x\n")
        self.commit(place, "more")
        self.land("top")
        git(self.main, "worktree", "remove", str(place))
        other = self.top / "lanes" / "other"
        git(self.main, "worktree", "add", "--quiet", "--detach", str(other), "trunk")
        steps = {
            "bisect": ("top", ("bisect", "start", "top", "top~2"), ("bisect", "reset")),
            "rebase": ("top", ("rebase", "--quiet", "--force-rebase", "--exec", "false", "top~2"), ("rebase", "--abort")),
            "rebase with a branch below": ("low", ("rebase", "--quiet", "--update-refs", "--force-rebase", "--exec", "false", "top~2"), ("rebase", "--abort")),
        }
        for place in (self.main, other):
            for name, (used, start, end) in steps.items():
                with self.subTest(name, place=place.name):
                    git(place, "checkout", "--quiet", "top")
                    with contextlib.suppress(AssertionError):
                        git(place, *start)
                    git(self.main, "worktree", "add", "--quiet", "--force", str(self.top / "lanes" / "again"), used)
                    self.stays(clean.OPEN, "again")
                    git(place, *end)
                    git(place, "checkout", "--quiet", "--detach", "trunk")
                    self.goes("merged", "again")
                    git(self.main, "worktree", "remove", str(self.top / "lanes" / "again"))

    def test_a_bisect_in_a_folder_that_is_gone_keeps_its_branch(self):
        self.land()
        place = self.lane("more", files=(("a", "x\n"), ("b", "x\n")))
        self.land("more")
        git(place, "bisect", "start", "more", "more~2")
        place.rename(self.top / "away")
        self.stays(clean.OPEN, "more", clean.BRANCH)
        self.stays("its folder is gone", "more")

    def test_work_that_began_at_a_merged_branch_stays_and_the_branch_goes(self):
        side = self.lane("side", files=(("new", "other\n"),))
        self.land()
        for words in (("merge", "lane"), ("cherry-pick", "lane"), ("rebase", "lane")):
            with self.subTest(words[0]):
                with contextlib.suppress(AssertionError):
                    git(side, *words)
                self.stays("", "side")
                self.goes("merged", kind=clean.BRANCH)
                git(side, words[0], "--abort")
        git(side, "checkout", "--quiet", "--detach", "lane")
        (side / "own").write_text("x\n")
        self.commit(side, "own")
        self.stays("it is on no branch", "side")
        self.goes("merged", kind=clean.BRANCH)

    def test_a_second_name_for_a_branch_stops_the_repository(self):
        self.land()
        git(self.main, "symbolic-ref", "refs/heads/again", "refs/heads/lane")
        for name in ("lane", "again"):
            self.stays("only another name for a branch", name, clean.BRANCH)


class Command(Workspace):
    def ran(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.chdir(self.main), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "argv", ["steer", *words]):
            try:
                code = cli.main()
            except SystemExit as end:
                code = end.code
        return code or 0, out.getvalue(), err.getvalue()

    def test_the_dry_run_lists_size_reason_and_action_and_changes_nothing(self):
        place = self.lane()
        self.land()
        self.lane("open", files=(("o", "x\n"),))
        self.lane("squashed", files=(("s", "x\n"),))
        self.squash("squashed")
        os.utime(place / "new", (1, 1))
        before = everything(self.top)
        code, out, err = self.ran("clean", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"remove  worktree lane, \d+ kB: merged into trunk")
        self.assertRegex(out, r"remove  worktree squashed, \d+ kB: its changes are on trunk")
        self.assertRegex(out, r"keep    worktree open, \d+ kB: 1 of its commits is not on trunk of origin")
        self.assertRegex(out, r"Would remove 2 and free \d+ kB\. Keeps 1 with \d+ kB\. This run changed nothing\.")
        self.assertEqual(changed(before, everything(self.top)), [])

    def test_the_list_for_a_program_holds_every_fact(self):
        self.lane()
        self.land()
        code, out, _ = self.ran("clean", "--dry-run", "--json")
        found = json.loads(out)
        self.assertEqual((code, found["version"], found["dry_run"], found["problems"]), (0, 1, True, []))
        (item,) = found["items"]
        self.assertEqual((item["repository"], item["kind"], item["name"], item["branch"], item["action"]), ("app", "worktree", "lane", "lane", "remove"))
        self.assertGreater(item["size"], 0)

    def test_without_the_dry_run_it_removes_nothing_and_says_so(self):
        self.lane()
        self.land()
        before = everything(self.top)
        code, out, err = self.ran("clean")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("steer clean --dry-run", err)
        self.assertEqual(changed(before, everything(self.top)), [])

    def test_outside_a_repository_it_says_where_to_go(self):
        with mock.patch.object(clean.Path, "cwd", return_value=self.top):
            code, out, err = self.ran("clean", "--dry-run")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("in no workspace and in no Git repository", err)

    def test_a_workspace_lists_each_project_once(self):
        self.lane()
        with mock.patch.object(clean.resolver, "workspace", return_value=self.top), mock.patch.object(clean.resolver, "projects", return_value=["app", "app/.", "lanes/lane"]):
            self.assertEqual(list(self.listed()), [("worktree", "lane")])
            self.assertEqual(len(clean.listed(self.main)[0]), 1)

    def test_a_project_that_cannot_be_read_does_not_hide_the_others(self):
        self.lane()
        git(self.top, "init", "--quiet", str(self.top / "broken"))
        (self.top / "broken" / ".git" / "HEAD").unlink()
        with mock.patch.object(clean.resolver, "workspace", return_value=self.top), mock.patch.object(clean.resolver, "projects", return_value=["broken", "app"]):
            items, problems = clean.listed(self.main)
        self.assertEqual([item.name for item in items], ["lane"])
        self.assertEqual([problem.partition(":")[0] for problem in problems], ["broken"])
        self.assertIn("broken: Git cannot read this repository", problems[0])

    def test_a_broken_project_inside_a_repository_is_named(self):
        self.lane()
        git(self.top, "init", "--quiet", str(self.main / "bad"))
        (self.main / "bad" / ".git" / "HEAD").unlink()
        with mock.patch.object(clean.resolver, "workspace", return_value=self.main), mock.patch.object(clean.resolver, "projects", return_value=["bad"]):
            items, problems = clean.listed(self.main)
        self.assertEqual(([item.name for item in items], len(problems)), (["lane"], 1))
        self.assertIn("bad: Git cannot read this repository", problems[0])

    def test_names_cannot_write_to_the_screen(self):
        item = clean.Item("app", "branch", "a\x1b[2Jb", "", "", "", None, clean.KEEP, "r\x1b]0;x\x07")
        self.assertNotIn("\x1b", clean.report([item]))

    def test_the_seat_of_the_orchestrator_may_run_the_dry_run_only(self):
        self.assertIn(["clean", "--dry-run"], guard.STEER_IT_READS)
        self.assertNotIn(["clean"], guard.STEER_IT_READS)


if __name__ == "__main__":
    unittest.main()
