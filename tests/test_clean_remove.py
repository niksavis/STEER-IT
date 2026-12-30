import contextlib
import errno
import io
import json
import os
import tarfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_git, clean_judge, clean_remove, clean_saved, clean_use
from steer_it.caller import Caller
from tests.test_clean import Kinds, Workspace, changed, everything, git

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
    def test_an_ignored_file_between_committed_packages_is_saved(self):
        packages = self.place / "node_modules" / "pkg"
        packages.mkdir(parents=True)
        (packages / "index.js").write_text("work")
        self.commit(self.place, "packages")
        self.land()
        (packages / "result.log").write_text("found")
        item = self.clean()[0][clean.WORKTREE, "lane"]
        self.assertEqual((item.action, item.saves), (clean.REMOVED, "2 ignored files, 11 bytes"))
        with tarfile.open(Path(item.saved) / clean_saved.ARCHIVE) as archive:
            self.assertEqual(archive.extractfile("node_modules/pkg/result.log").read(), b"found")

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
        admin = clean_git.own(self.place)
        for log in ((clean_git.common(self.main) / "logs" / "refs" / "heads" / "lane"), admin / "logs" / "HEAD"):
            log.write_text("".join(f"{line.rpartition('> ')[0]}> {LONG_AGO} +0000\t{line.partition(chr(9))[2]}" for line in log.read_text().splitlines(keepends=True)))
        for path in sorted(admin.rglob("*")):
            os.utime(path, (LONG_AGO, LONG_AGO))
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

    def test_an_agent_cannot_start_the_removal(self):
        for who in (Caller(), Caller(process=(7, 7)), Caller(codex_or_copilot=True)):
            with self.subTest(who=who), contextlib.chdir(self.main), mock.patch.object(clean.caller, "find", return_value=who), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(clean.run(), 2)
                self.assertIn("steer clean --dry-run", said.getvalue())
                self.assertTrue((self.place / "run.log").is_file())
                self.assertEqual((self.branches(), self.notes(), self.kept()), (["lane", "trunk"], [], []))


class EveryKindRemoved(Kinds):
    def tips(self):
        return dict(line.split() for line in git(self.main, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines())

    def test_only_the_kinds_that_are_proved_go_and_each_other_kind_is_not_touched(self):
        keys = {(item.kind, item.name): item for item in self.listed().values()}
        goes = {key for key, (action, _, _) in self.kinds.items() if action == clean.REMOVE}
        folders = {key: Path(item.path) for key, item in keys.items() if item.path}
        before = {key: everything(path) for key, path in folders.items() if key not in goes}
        tips = self.tips()
        found, problems = clean.cleaned(self.main)
        self.assertEqual(problems, [])
        items = {(item.kind, item.name): item for item in found}
        self.assertEqual(sorted(items), sorted(self.kinds))
        for key, (_, reason, saves) in self.kinds.items():
            with self.subTest(key):
                item = items[key]
                self.assertEqual((item.action, item.saves), (clean.REMOVED if key in goes else clean.KEEP, saves), item.reason)
                self.assertIn(reason, item.reason)
                self.assertEqual(bool(item.saved), bool(saves))
                if key in goes and key in folders:
                    self.assertFalse(folders[key].exists())
                elif key in folders:
                    self.assertEqual(everything(folders[key]), before[key])
        gone = {keys[key].branch for key in goes}
        self.assertEqual(self.tips(), {name: tip for name, tip in tips.items() if name not in gone})
        self.assertTrue((self.top / "lanes" / "scratch").is_dir())
        self.assertIn("only-on-origin", git(self.origin, "branch", "--format=%(refname:short)").split())
        again = {(item.kind, item.name): item.action for item in clean.cleaned(self.main)[0]}
        self.assertEqual(again, {key: clean.KEEP for key in self.kinds if key not in goes})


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

    def test_a_bisect_that_begins_elsewhere_during_the_removal_keeps_it(self):
        self.at_look(3, lambda: (self.main / ".git" / "BISECT_START").write_text("lane\n"))
        self.stopped(clean_judge.OPEN)

    def test_a_pull_request_that_github_no_longer_calls_merged_during_the_removal_keeps_it(self):
        self.clean()
        place = self.lane("second", files=(("one", "1\n"),))
        self.squash("second")
        self.at_look(3, lambda: self.says("OPEN", "second"))
        items, _ = self.clean()
        item = items[clean.WORKTREE, "second"]
        self.assertEqual(item.action, clean.KEEP, item.reason)
        self.assertIn("GitHub does not say", item.reason)
        self.assertTrue((place / "one").is_file())
        self.assertIn("second", self.branches())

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

    def test_a_branch_that_moves_while_its_commits_are_saved_stays(self):
        repository = clean._repository("app", self.main, clean_git.trees(self.main))
        git(self.main, "branch", "loose", "lane")
        tip, save = clean_git.text(self.main, "rev-parse", "loose"), clean_saved.save

        def late(*given):
            until = save(*given)
            git(self.main, "update-ref", "refs/heads/loose", git(self.main, "commit-tree", "loose^{tree}", "-p", "loose", "-m", "late"))
            return until

        with mock.patch.object(clean_judge, "UNUSED_SECONDS", 0), mock.patch.object(clean_saved, "save", late), clean_saved.alone():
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
                    self.clean()
                    self.assertNotIn(name, self.branches())
                    self.assertFalse(place.exists())
                    saved = [path for path in self.kept() if json.loads((path / clean_saved.ABOUT).read_text())["name"] == name]
                    self.assertTrue(saved)
                    for path in [path for path in saved if (path / clean_saved.ARCHIVE).exists() or path == saved[0] and len(saved) == 1]:
                        with tarfile.open(path / clean_saved.ARCHIVE) as archive:
                            self.assertEqual(archive.extractfile("own.log").read().decode(), name)
                        self.assertTrue((path / clean_saved.BUNDLE).is_file())

    def half(self, stop, *lost):
        real = clean_git.run

        def run(place, *given, **more):
            if given[:2] == ("worktree", "remove"):
                for name in lost:
                    (Path(given[2]) / name).unlink()
                raise stop
            return real(place, *given, **more)

        return mock.patch.object(clean_git, "run", side_effect=run)

    def saved_log(self, text):
        (folder,) = self.kept()
        self.assertIn(str(folder), text)
        with tarfile.open(folder / clean_saved.ARCHIVE) as archive:
            self.assertEqual(archive.extractfile("run.log").read(), b"result")

    def test_a_late_repair_names_the_saved_files_and_keeps_them_for_30_more_days(self):
        for lost in (("run.log",), (".git", "run.log")):
            with self.subTest(lost=lost):
                with self.half(Crash, *lost), self.assertRaises(Crash):
                    clean.cleaned(self.main)
                late = time.time() + 31 * clean_saved.DAY
                with mock.patch.object(clean_saved.time, "time", return_value=late), clean_saved.alone():
                    told = clean_remove.recover()
                    clean_saved.expire(late)
                self.saved_log("".join(told))
                self.assertEqual((self.place / "new").read_text(), "work\n")
                self.assertEqual(self.notes(), [])
                (self.place / "run.log").write_text("result")
                clean_saved.drop(self.kept()[0].name)

    def test_a_person_who_stops_a_removal_reads_where_the_saved_files_are(self):
        self.lane("later", files=(("later", "x\n"),))
        self.land("later")
        with self.half(KeyboardInterrupt, "run.log"):
            found, _ = clean.cleaned(self.main)
        items = {item.name: item for item in found}
        self.assertEqual({item.action for item in found}, {clean.KEEP})
        self.saved_log(items["lane"].reason)
        self.assertEqual(items["later"].reason, "the run was stopped")
        self.assertTrue((self.place / "new").is_file())

    def test_a_commit_made_after_a_killed_removal_is_saved(self):
        with self.crash(("worktree", "remove"), True), self.assertRaises(Crash):
            clean.cleaned(self.main)
        git(self.main, "worktree", "add", "--quiet", str(self.place), "lane")
        (self.place / "idea").write_text("x")
        self.commit(self.place, "idea")
        idea = git(self.place, "rev-parse", "HEAD")
        git(self.place, "reset", "--quiet", "--keep", "HEAD~1")
        git(self.main, "worktree", "remove", str(self.place))
        items, problems = self.clean()
        item = items[clean.BRANCH, "lane"]
        self.assertEqual(item.action, clean.REMOVED, item.reason)
        self.assertIn("looks at its branch again", problems[0])
        self.assertIn(idea, git(self.main, "bundle", "list-heads", str(Path(item.saved) / clean_saved.BUNDLE)))

    def test_an_error_in_the_next_run_does_not_hide_where_the_saved_files_are(self):
        with self.half(Crash, "run.log"), self.assertRaises(Crash):
            clean.cleaned(self.main)
        found, problems = clean.cleaned(self.top)
        self.assertEqual((found, problems[1:]), ([], [clean.NOWHERE]))
        self.saved_log(problems[0])

    def test_an_error_at_the_second_item_does_not_hide_the_first(self):
        self.lane("later", files=(("later", "x\n"),))
        self.land("later")
        note, seen = clean_saved.note, []

        def full(move):
            seen.append(move.key)
            if len(set(seen)) == 2:
                raise OSError(28, "No space left on device", "note")
            note(move)

        with mock.patch.object(clean_saved, "note", full):
            (item,), problems = clean.cleaned(self.main)
        self.assertEqual((item.name, item.action), ("lane", clean.REMOVED))
        self.saved_log(item.saved)
        self.assertEqual(problems, ["worktree later: note cannot be read: No space left on device"])
        self.assertTrue((self.place.with_name("later") / "later").is_file())

    def test_a_new_folder_at_the_old_place_does_not_hide_the_removal(self):
        real = clean_git.run

        def run(place, *given, **more):
            if given[:2] == ("worktree", "remove"):
                self.place.mkdir()
                (self.place / "mine").write_text("x")
            return real(place, *given, **more)

        with mock.patch.object(clean_git, "run", side_effect=run):
            items, _ = self.clean()
        self.assertEqual(items[clean.WORKTREE, "lane"].action, clean.REMOVED)
        self.saved_log(items[clean.WORKTREE, "lane"].saved)
        self.assertEqual((self.place / "mine").read_text(), "x")

    def test_a_stop_after_the_branch_is_gone_says_so(self):
        git(self.main, "worktree", "remove", "--force", str(self.place))
        real = clean_git.run

        def run(place, *given, **more):
            done = real(place, *given, **more)
            if given[:2] == ("update-ref", "-d"):
                raise KeyboardInterrupt
            return done

        with mock.patch.object(clean_git, "run", side_effect=run):
            items, _ = self.clean()
        self.assertEqual(items[clean.BRANCH, "lane"].action, clean.REMOVED)
        self.assertNotIn("lane", self.branches())


class OtherForms(Removal):
    def test_a_hook_that_prints_a_line_costs_no_bundle(self):
        place = self.lane("second", files=(("s", "x\n"), ("lost", "x\n")))
        lost = git(place, "rev-parse", "HEAD")
        git(place, "reset", "--quiet", "--keep", "HEAD~1")
        self.squash("second")
        git(self.main, "worktree", "remove", str(place))
        hook = self.main / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho noted >&2\n")
        hook.chmod(0o700)
        item = self.clean()[0][clean.BRANCH, "second"]
        self.assertEqual(item.action, clean.REMOVED, item.reason)
        self.assertNotIn("second", self.branches())
        self.assertIn(lost, git(self.main, "bundle", "list-heads", str(Path(item.saved) / clean_saved.BUNDLE)))

    def test_the_fetch_changes_no_local_branch(self):
        git(self.main, "push", "--quiet", "origin", "lane:shared")
        git(self.main, "branch", "shared", "lane")
        for name in ("shared", "alone"):
            git(self.main, "update-ref", f"refs/heads/{name}", git(self.main, "commit-tree", "lane^{tree}", "-p", "lane", "-m", name))
        git(self.main, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")
        git(self.main, "config", "fetch.prune", "true")
        before = {name: git(self.main, "rev-parse", name) for name in ("shared", "alone", "trunk")}
        items, _ = self.clean()
        self.assertEqual({name: git(self.main, "rev-parse", name) for name in before}, before)
        self.assertEqual(items[clean.WORKTREE, "lane"].action, clean.REMOVED)

    def test_a_run_inside_a_merged_worktree_removes_it(self):
        found, problems = clean.cleaned(self.place)
        self.assertEqual(([item.action for item in found], problems), ([clean.REMOVED], []))
        self.assertFalse(self.place.exists())
        self.assertNotIn("lane", self.branches())


if __name__ == "__main__":
    unittest.main()
