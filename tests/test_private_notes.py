import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from steer_it import cli, consent, facts, notes, private_notes, readers, sealed
from tests.test_notes import BRANCH, OTHER, Notes

KEY = sealed.new_key()


class Locked(Notes):
    def setUp(self):
        super().setUp()
        for computer in ("first", "second"):
            self.on(computer)
            private_notes.choose(KEY)

    def private(self, text):
        return self.add(text, "--kind", "fact")

    def head(self):
        return self.git("-C", str(self.store), "rev-parse", BRANCH).strip()

    def locked(self):
        return {name: self.blob(name) for name in self.git("-C", str(self.store), "ls-tree", "-r", "--name-only", BRANCH).split() if name.endswith(".gpg")}

    def blob(self, name):
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        return subprocess.run(["git", "-C", str(self.store), "cat-file", "blob", f"{BRANCH}:{name}"], env=clean, capture_output=True, check=True).stdout

    def own(self, computer):
        self.on(computer)
        return private_notes.own()

    def seen(self, computer):
        self.on(computer)
        self.run_facts("sync", code=None)
        return self.run_facts("--all")

    def run_facts(self, *words, code=0):
        if code is not None:
            return super().run_facts(*words, code=code)
        said = io.StringIO()
        with mock.patch.object(sys, "argv", ["steer", "facts", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            cli.main()
        return said.getvalue()

    def place(self, files):
        real = self.git

        def git(*words, feed=None, at=None):
            if words[0] == "hash-object":
                feed = files[feed.decode()]
            return real(*words, feed=feed, at=at)

        with mock.patch.object(self, "git", side_effect=git):
            self.put(*[("100644", name, name) for name in files])


class TwoComputers(Locked):
    def test_a_private_note_of_each_computer_is_on_the_other_after_a_sync(self):
        self.on("first")
        identity = self.private("the pear tree has 12 branches")
        self.on("second")
        self.private("the fig tree has 3 branches")
        said = self.run_facts("search", "fig")
        self.assertIn(f"private, {notes.SHARED}", said)
        self.assertIn(facts.OTHER, self.run_facts("search", "pear"))
        self.assertIn("fig tree", self.seen("first"))
        self.assertIn("1 of this computer, 1 of other computers", self.run_facts("sync").splitlines()[-1])
        self.on("second")
        self.run_facts("remove", identity)
        self.assertNotIn("pear", self.seen("first"))
        self.run_facts("restore", identity)
        self.assertIn("pear", self.seen("second"))

    def test_the_repository_holds_no_text_source_id_or_key(self):
        self.on("first")
        identity = self.private("the pear tree has 12 branches")
        self.add("the open fig tree")
        self.run_facts("keep", identity, "--until", "2099-01-01")
        self.run_facts("erase", identity)
        everything = self.everything(self.store)
        self.assertIn("open fig", everything)
        for word in ("pear", identity, "2099", KEY, KEY[: sealed.RANDOM], sealed.shown(KEY)):
            self.assertNotIn(word, everything)
        self.assertEqual(set(self.git("-C", str(self.store), "log", "--format=%an %ae %s", BRANCH).splitlines()), {"steer-it steer-it@localhost notes"})

    def test_a_sync_without_a_new_note_makes_no_commit(self):
        self.on("first")
        self.private("the pear tree has 12 branches")
        before = self.head()
        self.run_facts("sync")
        self.seen("second")
        with mock.patch.object(sealed, "unseal", side_effect=AssertionError("opened again")):
            self.run_facts("sync")
        self.assertEqual(self.head(), before)

    def test_an_erased_note_leaves_both_computers_and_the_newest_state(self):
        self.on("first")
        identity = self.private("the pear tree has 12 branches")
        self.on("second")
        self.run_facts("sync")
        self.assertIn("runs there", self.run_facts("erase", identity))
        self.on("first")
        self.assertIn(f"steer facts erase {identity}", self.run_facts("sync"))
        self.run_facts("erase", identity)
        self.seen("second")
        for computer in ("first", "second"):
            self.assertNotIn("pear", self.everything(self.base / computer))
        for name, content in self.locked().items():
            self.assertNotIn("pear", private_notes._open(name, content, KEY, time.monotonic() + 30)[1])


class NothingChanges(Locked):
    def setUp(self):
        super().setUp()
        self.on("first")
        self.private("the pear tree has 12 branches")
        self.old = self.locked()
        self.private("the plum tree has 5 branches")
        self.on("second")
        self.private("the fig tree has 3 branches")
        self.before = self.run_facts("--all")
        self.assertIn("plum", self.before)

    def test_a_changed_cut_older_or_exchanged_file_changes_nothing_and_is_named(self):
        first, second = self.own("first"), self.own("second")
        good = self.locked()
        bad = bytearray(good[first])
        bad[-9] ^= 1
        forged = sealed.seal(b"forged", sealed.new_key(), self.base, time.monotonic() + 30)
        cases = {
            "changed": ({first: bytes(bad)}, "does not open"),
            "cut": ({first: good[first][:-20]}, "does not open"),
            "plain": ({first: self.text("the lime tree").encode()}, "does not open"),
            "other key": ({first: forged}, "does not open"),
            "older": ({first: self.old[first]}, "is older"),
            "file of another computer": ({first: good[second]}, "does not open"),
            "under a new name": ({f"{private_notes.STORE}/{OTHER}.gpg": good[first]}, "does not open"),
        }
        for name, (files, words) in cases.items():
            with self.subTest(name):
                self.on("second")
                self.place({**good, **files})
                self.assertIn(words, self.run_facts("sync"))
                self.assertEqual(self.run_facts("--all"), self.before)
        self.place(good)

    def test_a_changed_own_file_in_the_repository_stops_only_the_private_notes(self):
        own, good = self.own("second"), self.locked()
        for name, content in {"changed": good[own][:-3], "file of another computer": good[self.own("first")]}.items():
            with self.subTest(name):
                self.place({own: content})
                self.on("second")
                said = self.run_facts("add", "--not-private", "--source", "garden", f"the open lime tree {name}")
                self.assertIn("does not open with the key here", said)
                self.assertIn(f"lime tree {name}", self.shared_open())
                self.assertEqual(self.blob(own), content)
                self.assertIn("does not open with the key here", self.run_facts("sync", code=1))

    def shared_open(self):
        names = self.git("-C", str(self.store), "ls-tree", "-r", "--name-only", BRANCH).split()
        return "".join(self.git("-C", str(self.store), "show", f"{BRANCH}:{name}") for name in names if name.endswith(".jsonl"))

    def test_an_older_or_missing_own_file_is_named_and_written_again(self):
        own, newest = self.own("first"), self.locked()
        self.run_facts("sync")
        mine = facts.path(facts.PRIVATE).read_text()
        for name, change in {"older": lambda: self.place({own: self.old[own]}), "missing": lambda: self.without(own)}.items():
            with self.subTest(name):
                self.assertNotIn("was missing or older", self.run_facts("sync"))
                change()
                self.assertIn("was missing or older", self.run_facts("sync"))
                self.assertEqual(facts.path(facts.PRIVATE).read_text(), mine)
                self.assertIn("plum", private_notes._open(own, self.locked()[own], KEY, time.monotonic() + 30)[1])
        self.assertNotEqual(self.locked()[own], newest[own])

    def without(self, name):
        rows = [row for row in self.git("-C", str(self.store), "ls-tree", "-r", BRANCH).splitlines() if not row.endswith(name)]
        with tempfile.TemporaryDirectory(dir=self.base) as folder:
            self.git("init", "-q", "--bare", "--template=", folder)
            self.git("fetch", "-q", str(self.store), BRANCH, at=folder)
            self.git("update-index", "--add", "--index-info", feed="".join(f"{row}\n" for row in rows).encode(), at=folder)
            commit = self.git("commit-tree", self.git("write-tree", at=folder).strip(), "-p", self.head(), "-m", "x", at=folder).strip()
            self.git("push", "-q", str(self.store), f"{commit}:{BRANCH}", at=folder)

    def test_a_computer_that_lost_its_private_notes_sends_none_and_can_get_them_back(self):
        self.on("first")
        place = facts.path(facts.PRIVATE)
        place.unlink()
        before = self.locked()
        self.assertIn("2 private notes of this computer", self.run_facts("sync", code=1))
        self.assertEqual(self.locked(), before)
        (self.base / "first" / "state" / "steer-it" / facts.NOTES / private_notes.FILE).unlink()
        private_notes.choose(KEY)
        self.assertIn("0 of this computer, 3 of other computers", self.run_facts("sync"))

    def test_a_copied_home_folder_does_not_undo_an_erase(self):
        self.on("first")
        shutil.rmtree(self.base / "second")
        shutil.copytree(self.base / "first", self.base / "second")
        identity = next(line.split(":")[0] for line in self.run_facts("--all").splitlines() if "plum" in line)
        self.run_facts("erase", identity)
        before = self.locked()
        self.on("second")
        self.assertIn("1 private note of this computer", self.run_facts("sync", code=1))
        self.assertEqual(self.locked(), before)

    def test_a_damaged_copy_is_not_replaced_without_the_person(self):
        self.on("second")
        copy = next(facts.copies(facts.PRIVATE).glob("*.jsonl"))
        whole = copy.read_text()
        copy.write_text(whole.partition("\n")[2])
        self.assertIn("the copy on this computer is damaged", self.run_facts("sync"))
        copy.unlink()
        self.run_facts("sync")
        self.assertEqual(copy.read_text(), whole)


class StaysHere(Locked):
    def test_without_gpg_only_the_shared_notes_travel_and_the_person_is_told(self):
        self.on("first")
        with mock.patch.object(sealed.shutil, "which", return_value=None):
            self.assertIn("gpg is missing", self.run_facts("add", "--source", "garden", "the plum tree"))
            self.add("the open fig tree")
            self.assertIn("gpg is missing", self.run_facts("sync", code=1))
        self.assertEqual(self.locked(), {})
        self.assertIn("fig", self.shared())

    def test_without_a_key_no_private_note_leaves(self):
        for held in ('{"key": ""}', "{}", "damaged", json.dumps({"key": KEY[:-1], "name": OTHER}), json.dumps({"key": KEY, "name": "x"})):
            with self.subTest(held):
                self.on("first")
                (self.base / "first" / "state" / "steer-it" / facts.NOTES / private_notes.FILE).write_text(held)
                self.private("the pear tree")
                self.add("the open fig tree")
                self.assertIn("Private notes stay on this computer", self.run_facts("sync"))
                self.assertEqual(self.locked(), {})

    def test_nothing_goes_to_a_repository_that_everyone_can_read(self):
        self.on("first")
        self.add("the open fig tree")
        before = self.head()
        for answer in (True, None):
            with mock.patch.object(readers, "public", return_value=answer):
                said = self.run_facts("add", "--source", "garden", "the pear tree")
                self.assertIn("not shared yet", said)
                self.assertEqual(self.head(), before)

    def test_a_gpg_that_hangs_does_not_stop_the_shared_notes(self):
        programs = self.base / "bin"
        programs.mkdir()
        (programs / "gpg").write_text("#!/bin/sh\nexec sleep 30\n")
        (programs / "gpg").chmod(0o700)
        self.on("first")
        with contextlib.redirect_stdout(io.StringIO()):
            facts.add("garden", "the pear tree", False)
        with mock.patch.dict(os.environ, {"PATH": f"{programs}:{os.environ['PATH']}"}):
            began = time.monotonic()
            said = self.run_facts("add", "--not-private", "--source", "garden", "the open fig tree")
        self.assertLess(time.monotonic() - began, 10)
        self.assertIn("time was over", said)
        self.assertIn("fig", self.shared())

    def test_a_codex_or_copilot_session_gets_no_private_note_and_no_key(self):
        self.on("first")
        self.private("the pear tree")
        self.add("the open fig tree")
        self.seen("second")
        for variable in facts.CODEX_OR_COPILOT:
            with mock.patch.dict(os.environ, {variable: "x"}):
                for words in (("--all",), ("search", "tree"), ("search", "pear")):
                    self.assertNotIn("the pear", self.run_facts(*words))
                self.assertIn("fig", self.run_facts("--all"))
                self.assertNotIn(KEY[:4], self.run_facts("key", code=1))


class TheKey(Locked):
    def test_the_key_is_shown_only_to_a_person_in_a_terminal(self):
        self.on("first")
        self.assertIn("only a person", self.run_facts("key", code=1))
        said = Screen()
        with mock.patch.object(notes.sys, "stdin", said), mock.patch.object(notes.sys, "stdout", said), mock.patch.object(notes.sys, "stderr", said):
            with mock.patch.object(consent, "by_an_agent", return_value=True):
                self.assertEqual(notes.key(), 1)
            self.assertNotIn(KEY[:4], said.getvalue())
            self.assertEqual(notes.key(), 0)
            self.assertIn(sealed.shown(KEY), said.getvalue())
            private_notes.choose("")
            self.assertEqual(notes.key(), 1)

    def test_the_file_with_the_key_is_only_for_the_person(self):
        self.on("first")
        place = self.base / "first" / "state" / "steer-it" / facts.NOTES / private_notes.FILE
        self.assertEqual((place.stat().st_mode & 0o777, place.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertIn(KEY, place.read_text())

    def test_no_error_or_line_of_a_sync_holds_the_key(self):
        self.on("first")
        self.private("the pear tree")
        self.place({private_notes.own(): b"x"})
        said = self.run_facts("sync", code=1)
        for part in (KEY, KEY[: sealed.RANDOM], sealed.shown(KEY)):
            self.assertNotIn(part, said)


class Screen(io.StringIO):
    def isatty(self):
        return True


if __name__ == "__main__":
    unittest.main()
