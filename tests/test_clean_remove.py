import contextlib
import errno
import json
import os
import shlex
import tarfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_git, clean_judge, clean_remove, clean_saved, clean_use
from steer_it.caller import Caller
from tests.test_clean import Workspace, changed, everything, git

LONG_AGO = 1_000_000_000


class Crash(BaseException):
    pass


class Removal(Workspace):
    def setUp(self):
        super().setUp()
        self.place = self.lane()
        self.land()
        (self.place / "run.log").write_text("result")

    def clean(self):
        found, problems = clean.cleaned(self.main)
        self.assertEqual(self.notes(), [])
        return {(item.kind, item.name): item for item in found}, problems

    def rest(self, name="lane", moment=LONG_AGO):
        place = self.top / "lanes" / name
        logs = [clean_git.common(self.main) / "logs" / "refs" / "heads" / name]
        paths = [place]
        if place.exists():
            admin = clean_git.own(place)
            logs.append(admin / "logs" / "HEAD")
            paths += [*admin.rglob("*"), *place.rglob("*")]
        for log in logs:
            log.write_text("".join(f"{line.rpartition('> ')[0]}> {moment} +0000\t{line.partition(chr(9))[2]}" for line in log.read_text().splitlines(keepends=True)))
        for path in paths:
            if path.exists():
                os.utime(path, (moment, moment))

    def notes(self):
        return sorted((self.top / "state" / "steer-it" / "clean" / "moves").iterdir()) if (self.top / "state" / "steer-it").is_dir() else []

    def kept(self):
        return sorted(path.parent for path in (self.top / "state").rglob(clean_saved.ABOUT))

    def branches(self):
        return git(self.main, "branch", "--format=%(refname:short)").split()

    def at_look(self, number, act):
        looks = iter(range(1, 99))

        def workers():
            if next(looks) == number:
                act()
            return [], []

        self.workers.side_effect = workers

    def stopped(self, reason):
        items, _ = self.clean()
        item = items[clean.WORKTREE, "lane"]
        self.assertEqual(item.action, clean.KEEP, item.reason)
        self.assertIn(reason, item.reason)
        self.assertTrue((self.place / "new").is_file())
        self.assertIn("lane", self.branches())
        self.assertEqual(self.kept(), [])
        self.assertEqual([path.name for path in self.place.parent.iterdir()], ["lane"])
        return item


class Removed(Removal):
    def test_a_merged_worktree_goes_with_its_branch_and_its_ignored_file_is_saved(self):
        other = self.lane("open", files=(("o", "x\n"),))
        before = everything(other)
        items, problems = self.clean()
        item = items[clean.WORKTREE, "lane"]
        self.assertEqual((item.action, item.saves, problems), (clean.REMOVED, "1 ignored file, 6 bytes", []))
        self.assertFalse(self.place.exists())
        self.assertEqual(self.branches(), ["open", "trunk"])
        self.assertEqual(changed(before, everything(other)), [])
        with tarfile.open(Path(item.saved) / clean_saved.ARCHIVE) as archive:
            self.assertEqual(archive.extractfile("run.log").read(), b"result")
        again, problems = self.clean()
        self.assertEqual((list(again), problems), ([(clean.WORKTREE, "open")], []))

    def test_the_wait_of_five_minutes_does_not_begin_again_with_the_removal(self):
        self.rest()
        with mock.patch.object(clean_judge, "QUIET_SECONDS", 300):
            items, _ = self.clean()
        self.assertEqual(items[clean.WORKTREE, "lane"].action, clean.REMOVED, items[clean.WORKTREE, "lane"].reason)

    def test_the_run_fetches_first_and_then_proves(self):
        place = self.lane("second", files=(("s", "x\n"),))
        git(place, "push", "--quiet", "origin", "second")
        other = self.top / "other"
        git(self.top, "clone", "--quiet", str(self.origin), str(other))
        git(other, "merge", "--quiet", "--no-ff", "-m", "merge", "origin/second")
        git(other, "push", "--quiet")
        self.stays("origin is newer than this copy", "second")
        items, _ = self.clean()
        self.assertEqual(items[clean.WORKTREE, "second"].action, clean.REMOVED)

    def test_a_squashed_branch_comes_back_from_its_bundle(self):
        place = self.lane("second", files=(("one", "1\n"), ("two", "2\n")))
        (place / "lost").write_text("x")
        self.commit(place, "lost")
        lost = clean_git.text(place, "rev-parse", "HEAD")
        git(place, "reset", "--quiet", "--keep", "HEAD~1")
        tip = clean_git.text(place, "rev-parse", "HEAD")
        self.squash("second")
        items, _ = self.clean()
        item = items[clean.WORKTREE, "second"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "3 commits that trunk does not have"))
        fresh = self.top / "fresh"
        git(self.top, "clone", "--quiet", str(self.origin), str(fresh))
        git(fresh, "fetch", "--quiet", str(Path(item.saved) / clean_saved.BUNDLE), "refs/steer-it/*:refs/heads/saved/*")
        self.assertEqual(clean_git.text(fresh, "show", f"{lost}:lost"), "x")
        self.assertEqual(clean_git.text(fresh, "show", f"{tip}:two"), "2")
        about = json.loads((Path(item.saved) / clean_saved.ABOUT).read_text())
        self.assertEqual((about["branch"], about["tip"], clean_saved.day(about["until"])), ("second", tip, item.until))

    def test_a_merged_branch_without_a_worktree_goes(self):
        git(self.main, "branch", "loose", "lane")
        git(self.main, "config", "branch.loose.remote", "origin")
        with mock.patch.object(clean_judge, "UNUSED_SECONDS", 0):
            items, _ = self.clean()
        self.assertEqual(items[clean.BRANCH, "loose"].action, clean.REMOVED)
        self.assertEqual(self.branches(), ["trunk"])
        self.assertNotIn("branch.loose", (self.main / ".git" / "config").read_text())

    def test_what_was_saved_goes_after_thirty_days_and_not_before(self):
        self.clean()
        (saved,) = self.kept()
        until = json.loads((saved / clean_saved.ABOUT).read_text())["until"]
        clean_saved.expire(until - 1)
        self.assertEqual(self.kept(), [saved])
        clean_saved.expire(until + 1)
        self.assertEqual(self.kept(), [])

    def test_the_records_of_checks_are_copied_before_the_folder_goes(self):
        usage = self.place / ".basicly" / "usage"
        (usage / "steps").mkdir(parents=True)
        given = {".gitignore": "*\n", "check-passes.json": "{}", "guard-failures.log": "one\n", "steps/a.json": "[]"}
        for name, text in given.items():
            (usage / name).write_text(text)
        seen = []

        def remove(place, *words, **more):
            if words[:2] == ("worktree", "remove"):
                (saved,) = self.kept()
                with tarfile.open(saved / clean_saved.ARCHIVE) as archive:
                    seen.append({name: archive.extractfile(f".basicly/usage/{name}").read().decode() for name in given})
                self.assertTrue(Path(words[2], ".basicly", "usage", "check-passes.json").is_file())
            return real(place, *words, **more)

        real = clean_git.run
        with mock.patch.object(clean_git, "run", side_effect=remove):
            items, _ = self.clean()
        self.assertEqual(items[clean.WORKTREE, "lane"].action, clean.REMOVED)
        self.assertEqual(seen, [given])
        self.assertFalse(self.place.exists())

    def test_a_copy_that_fails_keeps_the_worktree(self):
        with mock.patch.object(tarfile.TarFile, "add", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.stopped("No space left on device")
        (self.top / "state" / "steer-it" / "clean" / "saved").chmod(0o500)
        self.addCleanup((self.top / "state" / "steer-it" / "clean" / "saved").chmod, 0o700)
        self.stopped("Permission denied")

    def test_two_runs_at_the_same_time_do_not_meet(self):
        with clean_saved.alone(), self.assertRaisesRegex(clean.SourceError, "another clean-up"):
            clean.cleaned(self.main)
        self.assertTrue(self.place.is_dir())

    def test_a_person_sees_what_went_and_where_it_was_saved(self):
        out = clean.report([self.clean()[0][clean.WORKTREE, "lane"]], dry_run=False)
        self.assertRegex(out, r"removed worktree lane, \d+ kB: merged into trunk; saved 1 ignored file, 6 bytes until \d{4}-\d\d-\d\d in /")
        self.assertRegex(out, r"Removed 1 and freed \d+ kB\. Kept 0 with 0 bytes\.")

    def test_a_person_starts_the_removal(self):
        with contextlib.chdir(self.main), mock.patch.object(clean.caller, "find", return_value=Caller(person=True)), contextlib.redirect_stdout(None):
            self.assertEqual(clean.run(), 0)
        self.assertFalse(self.place.exists())


class NotLost(Removal):
    def test_a_program_that_starts_in_it_during_the_removal_keeps_it(self):
        for number in (2, 3):
            looks = iter(range(1, 99))
            self.workers.side_effect = lambda looks=looks, number=number: ([clean_use.Worker(7, "vim", (str(self.place),))] if next(looks) == number else [], [])
            with self.subTest(number):
                self.stopped("vim (process 7) works in it")

    def test_a_file_that_is_written_during_the_removal_keeps_it(self):
        for number in (2, 3):
            for name, reason in (("run.log", "changed while it was saved" if number == 3 else ""), ("new", "unsaved or new file"), ("late.log", "something changed in it" if number == 3 else "")):
                def act(name=name):
                    (moved,) = self.place.parent.iterdir()
                    with open(moved / name, "a") as file:
                        file.write("later")
                self.at_look(number, act)
                with self.subTest(number=number, name=name):
                    if reason:
                        self.stopped(reason)
                        git(self.place, "checkout", "--quiet", "--", "new")
                        (self.place / "late.log").unlink(missing_ok=True)

    def test_a_commit_or_a_lock_during_the_removal_keeps_it(self):
        moved = lambda: next(self.place.parent.iterdir())
        for number in (2, 3):
            self.at_look(number, lambda: git(self.main, "worktree", "lock", "--reason", "mine", str(moved())))
            with self.subTest(number=number, what="lock"):
                self.stopped("its lock changed during the removal")
                self.assertEqual(clean_git.trees(self.main)[1].locked, "mine")
                git(self.main, "worktree", "unlock", str(self.place))
        self.at_look(3, lambda: git(moved(), "commit", "--quiet", "--allow-empty", "-m", "late"))
        self.stopped("changed during the removal")

    def test_something_new_at_the_old_place_is_never_touched(self):
        def act():
            self.place.mkdir()
            (self.place / "mine").write_text("x")
            self.workers.side_effect = lambda: ([clean_use.Worker(7, "vim", (str(self.place),))], [])
        self.at_look(1, lambda: None)
        real = clean_git.run

        def run(place, *words, **more):
            done = real(place, *words, **more)
            if words[:2] == ("worktree", "move") and not self.place.exists():
                act()
            return done

        with mock.patch.object(clean_git, "run", side_effect=run):
            found, _ = clean.cleaned(self.main)
        (item,) = [item for item in found if item.kind == clean.WORKTREE]
        self.assertIn("something new is at its old place", item.reason)
        self.assertEqual((self.place / "mine").read_text(), "x")
        (moved,) = [path for path in self.place.parent.iterdir() if path != self.place]
        self.assertEqual((moved / "run.log").read_text(), "result")
        self.assertIn("lane", self.branches())

    def test_a_folder_that_git_could_not_delete_keeps_the_worktree(self):
        (self.place / "build").mkdir()
        (self.place / "build").chmod(0o500)
        self.addCleanup(lambda: (self.place / "build").chmod(0o700))
        self.stopped("is read-only")

    def test_a_branch_that_moved_after_the_list_stays(self):
        repository = clean._repository("app", self.main, clean_git.trees(self.main))
        git(self.main, "branch", "loose", "lane")
        tip = clean_git.text(self.main, "rev-parse", "loose")
        git(self.main, "update-ref", "refs/heads/loose", git(self.main, "commit-tree", "loose^{tree}", "-p", "loose", "-m", "late"))
        with mock.patch.object(clean_judge, "UNUSED_SECONDS", 0), clean_saved.alone():
            done = clean_remove.branch(repository, "loose", tip)
        self.assertEqual((done.removed, done.text), (False, "it has a new commit"))
        self.assertIn("loose", self.branches())
        self.assertEqual(self.kept(), [])

    def test_a_lock_comes_back_with_its_words(self):
        git(self.main, "worktree", "lock", "--reason", "basicly lane: app-1", str(self.place))
        with mock.patch.object(clean_use, "_check_record"):
            self.at_look(3, lambda: (next(self.place.parent.iterdir()) / "new").write_text("changed"))
            self.stopped("unsaved or new file")
        self.assertEqual(clean_git.trees(self.main)[1].locked, "basicly lane: app-1")


class OnOrigin(Removal):
    def setUp(self):
        super().setUp()
        self.saved = self.lane("saved", files=(("part", "half\n"),))
        self.tip = clean_git.text(self.saved, "rev-parse", "HEAD")
        git(self.saved, "push", "--quiet", "origin", "saved:kept/saved")
        (self.saved / ".venv").mkdir()
        (self.saved / ".venv" / "tool").write_text("made again")
        self.rest("saved")

    def test_a_worktree_goes_its_branch_stays_and_the_line_opens_it_again(self):
        items, problems = self.clean()
        item = items[clean.WORKTREE, "saved"]
        self.assertEqual((item.action, item.saved, problems), (clean.REMOVED, "", []), item.reason)
        self.assertIn("kept/saved of origin holds its last commit", item.reason)
        self.assertFalse(self.saved.exists())
        self.assertEqual(clean_git.branches(self.main)["saved"], self.tip)
        self.assertIn("kept/saved", clean_git.origin(self.main).branches)
        git(self.main, *shlex.split(item.again)[1:])
        self.assertEqual((self.saved / "part").read_text(), "half\n")
        self.assertEqual(clean_git.trees(self.main)[1].branch, "saved")

    def test_a_worktree_on_no_branch_goes_too_and_comes_back(self):
        git(self.saved, "checkout", "--quiet", "--detach")
        self.rest("saved")
        items, _ = self.clean()
        item = items[clean.WORKTREE, "saved"]
        self.assertEqual(item.action, clean.REMOVED, item.reason)
        git(self.main, *shlex.split(item.again)[1:])
        self.assertEqual(clean_git.text(self.saved, "rev-parse", "HEAD"), self.tip)

    def test_what_only_the_worktree_remembers_is_saved_first(self):
        (self.saved / "lost").write_text("x")
        self.commit(self.saved, "lost")
        lost = clean_git.text(self.saved, "rev-parse", "HEAD")
        git(self.saved, "reset", "--quiet", "--keep", "HEAD~1")
        self.rest("saved")
        items, _ = self.clean()
        item = items[clean.WORKTREE, "saved"]
        self.assertEqual(item.action, clean.REMOVED, item.reason)
        git(self.main, "fetch", "--quiet", str(Path(item.saved) / clean_saved.BUNDLE), "refs/steer-it/*:refs/heads/back/*")
        self.assertEqual(clean_git.text(self.main, "rev-parse", "back/1"), lost)

    def test_each_failed_condition_keeps_it(self):
        def ignored():
            (self.saved / "own.log").write_text("result")
            self.rest("saved")

        def changed():
            os.utime(self.saved / ".venv" / "tool")

        def ahead():
            (self.saved / "more").write_text("x")
            self.commit(self.saved, "more")
            self.rest("saved")

        for act, reason, person in ((changed, "one of its files changed 0 min ago", False), (ignored, "no known cache, such as own.log", True), (ahead, "no pull request of origin holds its last commit", True)):
            act()
            with self.subTest(reason):
                item = self.clean()[0][clean.WORKTREE, "saved"]
                self.assertEqual(item.action, clean.KEEP)
                self.assertIn(reason, item.reason)
                self.assertTrue(self.saved.is_dir())
                self.assertEqual(item.needs_a_person, person)

    def records(self):
        usage = self.saved / ".basicly" / "usage"
        usage.mkdir(parents=True)
        for name, words in ((".gitignore", "*\n"), ("check-passes.json", '{"one": 1}'), ("guard-failures.log", "refused\n")):
            (usage / name).write_text(words)
        self.rest("saved")
        return {str(path.relative_to(self.saved)): path.read_bytes() for path in usage.iterdir()}

    def test_the_records_of_checks_are_copied_before_the_folder_goes(self):
        records = self.records()
        seen = []
        real = clean_git.run

        def run(place, *words, **more):
            if words[:2] == ("worktree", "remove") and Path(words[2]).name.startswith("saved"):
                (kept,) = self.kept()
                with tarfile.open(kept / clean_saved.ARCHIVE) as archive:
                    seen.append({member.name: archive.extractfile(member).read() for member in archive})
            return real(place, *words, **more)

        with mock.patch.object(clean_git, "run", side_effect=run):
            items, _ = self.clean_without_lane()
        item = items[clean.WORKTREE, "saved"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "3 ignored files, 20 bytes"), item.reason)
        self.assertEqual(seen, [records])
        self.assertFalse(self.saved.exists())
        self.assertIn(f"saved 3 ignored files, 20 bytes until {item.until} in {item.saved}", clean.report([item], False))
        self.assertTrue((Path(item.saved) / clean_saved.ARCHIVE).is_file())

    def test_a_copy_of_the_records_that_fails_keeps_the_worktree(self):
        records = self.records()
        for error in (OSError(errno.ENOSPC, "No space left on device"), PermissionError(errno.EACCES, "Permission denied")):
            with self.subTest(error), mock.patch.object(clean_saved, "_archive", side_effect=error):
                item = self.clean_without_lane()[0][clean.WORKTREE, "saved"]
                self.assertEqual(item.action, clean.KEEP)
                self.assertIn(error.strerror, item.reason)
                self.assertEqual({name: (self.saved / name).read_bytes() for name in records}, records)
                self.assertEqual([path for path in self.kept() if "saved" in (path / clean_saved.ABOUT).read_text()], [])
                self.rest("saved")

    def test_records_do_not_excuse_another_ignored_file(self):
        self.records()
        (self.saved / "own.log").write_text("result")
        self.rest("saved")
        self.stays("it holds 1 ignored file that is no known cache, such as own.log", "saved")

    def clean_without_lane(self):
        if self.place.exists():
            (self.place / "run.log").unlink()
            git(self.main, "worktree", "remove", str(self.place))
        return self.clean()

    def only_asked(self, *words):
        git(self.origin, "update-ref", "-d", "refs/heads/kept/saved")
        self.ask("saved", *words)

    def test_a_worktree_of_an_open_pull_request_goes_and_opens_again(self):
        for words, name in (((), "pull request 7"), (("refs/merge-requests/12/head",), "merge request 12")):
            with self.subTest(name):
                self.only_asked(*words)
                item = self.clean()[0][clean.WORKTREE, "saved"]
                self.assertEqual(item.action, clean.REMOVED, item.reason)
                self.assertIn(f"{name} of origin holds its last commit", item.reason)
                self.assertEqual(clean_git.branches(self.main)["saved"], self.tip)
                git(self.main, *shlex.split(item.again)[1:])
                self.assertEqual((self.saved / "part").read_text(), "half\n")
                git(self.origin, "update-ref", "-d", *(words or ("refs/pull/7/head",)))
                self.rest("saved")
                git(self.origin, "branch", "kept/saved", "trunk")

    def test_a_lock_with_other_words_keeps_the_worktree_of_an_open_pull_request(self):
        self.only_asked()
        git(self.main, "worktree", "lock", "--reason", "the person needs it", str(self.saved))
        self.rest("saved")
        self.stays("the person needs it", "saved")

    def test_a_pull_request_that_lacks_the_last_commit_is_no_proof(self):
        self.only_asked()
        (self.saved / "more").write_text("x")
        self.commit(self.saved, "more")
        self.rest("saved")
        self.stays("no pull request of origin holds its last commit", "saved")

    def test_a_branch_below_a_pull_request_goes_and_comes_back_in_a_fresh_copy(self):
        (self.saved / "more").write_text("x")
        self.commit(self.saved, "more")
        self.only_asked()
        git(self.saved, "reset", "--quiet", "--keep", "HEAD~1")
        self.rest("saved")
        self.stays("no pull request of origin holds its last commit", "saved")
        git(self.main, "worktree", "remove", str(self.saved))
        item = self.clean()[0][clean.BRANCH, "saved"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "2 commits that trunk does not have"), item.reason)
        self.assertIn("pull request 7 of origin holds its last commit", item.reason)
        fresh = self.top / "fresh"
        git(self.top, "clone", "--quiet", str(self.origin), str(fresh))
        for command in item.again.split(" && "):
            git(fresh, *shlex.split(command)[1:])
        self.assertEqual(clean_git.branches(fresh)["saved"], self.tip)

    def test_the_commit_of_a_worktree_on_no_branch_is_saved(self):
        git(self.saved, "checkout", "--quiet", "--detach")
        self.rest("saved")
        item = self.clean()[0][clean.WORKTREE, "saved"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "1 commit that trunk does not have"), item.reason)

    def test_work_two_days_ago_keeps_it(self):
        self.rest("saved", int(time.time()) - 2 * 86400)
        item = self.stays("it stays for 3 days after that", "saved")
        self.assertEqual((item.untouched_days, item.needs_a_person), (2, False))

    def test_a_branch_that_is_gone_on_origin_since_the_last_fetch_is_no_proof(self):
        git(self.origin, "update-ref", "-d", "refs/heads/kept/saved")
        self.assertTrue(clean_git.has(self.main, "refs/remotes/origin/kept/saved"))
        item = self.clean()[0][clean.WORKTREE, "saved"]
        self.assertIn("no pull request of origin holds its last commit", item.reason)
        self.assertTrue(self.saved.is_dir())

    def test_a_branch_without_a_worktree_goes_and_its_commits_are_saved(self):
        git(self.main, "worktree", "remove", str(self.saved))
        items, _ = self.clean()
        item = items[clean.BRANCH, "saved"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "1 commit that trunk does not have"), item.reason)
        self.assertIn("kept/saved of origin holds its last commit", item.reason)
        self.assertNotIn("saved", self.branches())
        self.assertIn("kept/saved", clean_git.origin(self.main).branches)
        self.assertTrue((Path(item.saved) / clean_saved.BUNDLE).is_file())
        git(self.main, *shlex.split(item.again)[1:])
        self.assertEqual(clean_git.branches(self.main)["saved"], self.tip)

    def test_a_branch_that_moved_two_days_ago_stays(self):
        git(self.main, "worktree", "remove", str(self.saved))
        self.rest("saved", int(time.time()) - 2 * 86400)
        self.assertEqual(self.clean()[0][clean.BRANCH, "saved"].action, clean.KEEP)
        self.assertIn("saved", self.branches())

    def test_a_merged_branch_on_origin_is_named_and_stays(self):
        git(self.origin, "branch", "old", "trunk~1")
        with mock.patch.object(clean_judge, "UNTOUCHED_SECONDS", -60):
            items, _ = self.clean()
        item = items[clean.ON_ORIGIN, "old"]
        self.assertEqual((item.action, item.needs_a_person, item.reason), (clean.KEEP, True, "merged into trunk"))
        self.assertNotIn((clean.ON_ORIGIN, "kept/saved"), items)
        self.assertIn("old", clean_git.origin(self.main).branches)
        text = clean.report([item])
        self.assertRegex(text, r"Only a person can decide[^\n]*\n  app: branch on origin old, 0 bytes, untouched for \d+ days: merged into trunk")

    def test_a_removal_that_was_killed_keeps_the_branch_too(self):
        with mock.patch.object(clean_remove, "_settled", side_effect=Crash), self.assertRaises(Crash):
            clean_remove.worktree(*self.found())
        self.assertFalse(self.saved.exists())
        with clean_saved.alone():
            self.assertEqual(len(clean_remove.recover()), 1)
        self.assertEqual(clean_git.branches(self.main)["saved"], self.tip)

    def found(self):
        with clean_saved.alone():
            found, _ = clean._candidates(self.main)
        (each,) = [each for each in found if each.item.name == "saved" and each.tree]
        return each.repository, each.tree


class HalfWay(Removal):
    def crash(self, words, after):
        real = clean_git.run

        def run(place, *given, **more):
            hit = given[:len(words)] == words
            if hit and not after:
                raise Crash
            done = real(place, *given, **more)
            if hit:
                raise Crash
            return done

        return mock.patch.object(clean_git, "run", side_effect=run)

    def test_the_next_run_repairs_a_removal_that_was_killed_at_any_step(self):
        steps = (("worktree", "unlock"), ("worktree", "move"), ("bundle", "create"), ("worktree", "remove"), ("update-ref", "-d"))
        with mock.patch.object(clean_use, "_check_record"):
            for count, (words, after) in enumerate((words, after) for words in steps for after in (False, True)):
                name = f"killed-{count}"
                place = self.lane(name, files=((name, "work\n"),))
                self.squash(name)
                (place / "own.log").write_text(name)
                git(self.main, "worktree", "lock", "--reason", "basicly lane: app-1", str(place))
                tip = clean_git.text(place, "rev-parse", "HEAD")
                with self.subTest(words=words, after=after):
                    with self.crash(words, after), self.assertRaises(Crash):
                        clean.cleaned(self.main)
                    with clean_saved.alone():
                        told = clean_remove.recover()
                    self.assertEqual(self.notes(), [])
                    self.assertEqual(len(told), 1)
                    if place.exists():
                        self.assertEqual((place / "own.log").read_text(), name)
                        (tree,) = [tree for tree in clean_git.trees(self.main) if tree.path == place]
                        self.assertEqual((tree.head, tree.branch, tree.locked), (tip, name, "basicly lane: app-1"))
                        items, _ = self.clean()
                        self.assertEqual(items[clean.WORKTREE, name].action, clean.REMOVED)
                    self.assertNotIn(name, self.branches())
                    self.assertFalse(place.exists())
                    saved = [path for path in self.kept() if json.loads((path / clean_saved.ABOUT).read_text())["name"] == name]
                    self.assertTrue(saved)
                    for path in saved:
                        with tarfile.open(path / clean_saved.ARCHIVE) as archive:
                            self.assertEqual(archive.extractfile("own.log").read().decode(), name)
                        self.assertTrue((path / clean_saved.BUNDLE).is_file())


if __name__ == "__main__":
    unittest.main()
