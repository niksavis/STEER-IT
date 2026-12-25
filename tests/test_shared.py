import contextlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, facts, notes, private_notes, sealed, setup, shared, workspace
from steer_it.session import SourceError, state_folder
from tests.test_setup import PLACES, Person

DERIVED = ("snapshot.jsonl", ".events.lock")
GPG = shutil.which("gpg")
ROW = "orchestration-record: code"
FREEZE = Path(".basicly") / "ledger-freeze.lock"
ARCHIVE = Path(".basicly") / "ledger-archive"


def half_moved(root: Path, left: int) -> None:
    (root / FREEZE).touch()
    if left > 0:
        (root / bundle.LEDGER).rename(root / ARCHIVE)
    if left > 1:
        (root / bundle.LEDGER).touch()
    if left > 2:
        (root / bundle.CONFIG).touch()


class Steps:
    def __init__(self, case: "SharedTasks", computer: str) -> None:
        self.case, self.root = case, case.on(computer)
        self.home = case.homes[computer] / "HOME"
        self.found: dict[tuple, Path] = {}
        self.ways: dict[tuple, tuple] = {}
        self.moved: set[tuple] = set()
        self.after: tuple = ()

    def state(self, home: Path) -> tuple:
        root = home / self.root.relative_to(self.home)
        places = sorted((*(root / ".basicly").rglob("*"), root / bundle.CONFIG, *root.glob(".steer-it*/*")))
        files = tuple((str(place.relative_to(root)), place.read_bytes()) for place in places if place.is_file() and place.name not in DERIVED)
        count = subprocess.run(["git", "-C", str(self.case.store), "rev-list", "--count", "--all"], env=self.case.clean(), capture_output=True, text=True, check=True).stdout
        return files, count.strip()

    def keep(self, change=None) -> None:
        if not change and self.state(self.home) in self.found:
            return
        aside = self.case.base / "aside"
        shutil.rmtree(aside, ignore_errors=True)
        shutil.copytree(self.home, aside / "home", symlinks=True)
        shutil.copytree(self.case.store, aside / "store")
        if change:
            change(aside / "home" / self.root.relative_to(self.home))
        if (state := self.state(aside / "home")) not in self.found:
            self.found[state] = self.case.base / f"{self.root.name}-{id(self)}-{len(self.found)}"
            self.ways[state] = (*self.after, len(self.found))
            aside.rename(self.found[state])

    def back_to(self, state: tuple) -> None:
        os.chdir(self.case.base)
        for kept, place in (("home", self.home), ("store", self.case.store)):
            shutil.rmtree(place)
            shutil.copytree(self.found[state] / kept, place, symlinks=True)
        self.after = self.ways[state]

    @contextlib.contextmanager
    def watched(self):
        def around(real):
            def runs(*words, **more):
                self.keep()
                if "--freeze" in words and (now := self.state(self.home)) not in self.moved:
                    self.moved.add(now)
                    for left in range(4):
                        self.keep(lambda root, left=left: half_moved(root, left))
                found = real(*words, **more)
                self.keep()
                if "--freeze" in words:
                    self.keep(lambda root: (root / FREEZE).touch())
                return found

            return runs

        with contextlib.ExitStack() as patches:
            for owner, name in (
                (bundle, "answer"),
                (shared.Sending, "_note"),
                (shared.Sending, "_hold"),
                (Path, "unlink"),
                (Path, "rename"),
                (os, "link"),
                (workspace, "init"),
                (workspace, "add"),
            ):
                patches.enter_context(mock.patch.object(owner, name, around(getattr(owner, name))))
            yield


class SharedTasks(Person):
    def setUp(self):
        super().setUp()
        self.store = self.base / "store.git"
        self.bare(self.store)
        self.program("gpg", f'exec "{GPG}" "$@"')
        self.homes = {"first": self.base, "second": self.base / "other"}
        for place in self.homes.values():
            for name in PLACES:
                (place / name).mkdir(mode=0o700, parents=True, exist_ok=True)
            (place / "HOME" / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = person@example.invalid\n")
            self.project(place / "HOME" / "code" / "fig")

    def bare(self, place: Path) -> None:
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(place)], env=self.clean(), check=True)

    def on(self, computer: str) -> Path:
        for name in PLACES:
            os.environ.pop(name, None)
        os.environ.update({name: str(self.homes[computer] / name) for name in ("HOME", "XDG_RUNTIME_DIR")})
        notes.choose("elsewhere")
        return self.homes[computer] / "HOME" / "code"

    def ledger(self, root: Path, *words: str) -> str:
        said, told, before = io.StringIO(), io.StringIO(), Path.cwd()
        os.chdir(root)
        try:
            with mock.patch.object(sys, "argv", ["steer", "ledger", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
                self.assertEqual(cli.main(), 0, told.getvalue())
        finally:
            os.chdir(before)
        return said.getvalue()

    def titles(self, root: Path) -> list[str]:
        return sorted(entry["fields"]["title"] for entry in json.loads(self.ledger(root, "list", "--summary"))["records"])

    def with_tasks(self, *titles: str) -> Path:
        root = self.on("first")
        self.assertEqual(self.run_setup(root, "y", "")[0], 0)
        for title in titles:
            self.ledger(root, "create", "--title", title)
        return root

    def share(self, root: Path, *answers: str) -> str:
        code, said, _ = self.run_setup(root, *answers, share=str(self.store))
        self.assertEqual(code, 0, said)
        return said

    def kept(self, root: Path) -> dict[str, bytes]:
        return {name: held for name, (_, held) in self.files(root).items() if Path(name).name not in DERIVED}

    def pushed(self) -> str:
        return subprocess.run(["git", "-C", str(self.store), "for-each-ref"], env=self.clean(), capture_output=True, text=True, check=True).stdout

    def test_the_tasks_of_a_workspace_go_to_an_empty_repository_after_a_yes(self):
        root = self.with_tasks("one", "two")
        said = self.share(root, "y", "")
        asked = said.partition("Send the tasks?")[0]
        for words in (str(self.store), "3 tasks", "Everyone who can read that repository can read them", "as it is written, with your Git name and your email address", ".basicly-tracker.toml", "ledger-archive", "never changes who can read one"):
            self.assertIn(words, asked)
        self.assertEqual(self.titles(root), ["one", ROW, "two"])
        self.assertEqual(sorted(row["title"] for row in shared._look(str(self.store)).rows), ["one", ROW, "two"])

    def with_notes(self, *, open: tuple[str, ...], private: tuple[str, ...] = ()) -> None:
        (state_folder() / facts.NOTES / "settings.json").unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            for text in (*open, *private):
                self.assertEqual(facts.add("garden", text, text in open), 0)

    def listed(self) -> str:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            facts.show()
        return said.getvalue()

    def test_setup_names_what_sharing_notes_means_and_shares_none_without_a_yes(self):
        root = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree", "the plum tree"))
        said = self.share(root, "y", "", "")
        asked = said.partition("Share the notes that are not private?")[0].partition("Sessions keep notes")[2]
        for words in (str(self.store), "leave this computer and go to the private repository", "1 note of this computer", "Everyone who can read that repository can read them", "stays in the history", "Private notes stay on this computer: 2 notes"):
            self.assertIn(words, asked)
        self.assertNotIn("steer-notes", self.pushed())
        code, said, _ = self.run_setup(root, "")
        self.assertEqual((code, "Share the notes" in said), (0, False), said)
        self.assertIn("Share the notes", self.share(root, "", ""))
        self.assertNotIn("steer-notes", self.pushed())

    def test_two_computers_that_say_yes_list_the_notes_of_both(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.share(first, "y", "y", "", "")
        second = self.on("second")
        self.with_notes(open=("the lime tree",))
        self.share(second, "y", "y", "", "")
        self.assertIn("fig", self.listed())
        self.assertNotIn("pear", self.listed())
        os.environ.update({name: str(self.homes["first"] / name) for name in ("HOME", "XDG_RUNTIME_DIR")})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(notes.sync(), 0)
        self.assertIn("lime", self.listed())

    def locked(self) -> str:
        return subprocess.run(["git", "-C", str(self.store), "log", "--all", "--name-only", "--format=", "--", private_notes.STORE], env=self.clean(), capture_output=True, text=True, check=True).stdout

    def test_two_computers_with_one_key_list_the_private_notes_of_both(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree", "the plum tree"))
        said = self.share(first, "y", "y", "y", "")
        asked = said.partition("Share the private notes, locked with a key?")[0].partition("gpg locks them")[2]
        for words in (str(self.store), "2 notes of this computer", "sees that locked files exist", "stays in the history", "Codex and Copilot sessions see neither", "A Claude Code session can read both"):
            self.assertIn(words, asked)
        self.assertIn("steer facts key", said)
        key = private_notes.key()
        self.assertNotIn(sealed.shown(key), said)
        second = self.on("second")
        self.with_notes(open=(), private=("the lime tree",))
        wrong = sealed.shown(key)[:-1] + ("A" if key[-1] != "A" else "B")
        said = self.share(second, "y", "y", "y", wrong, sealed.shown(sealed.new_key()), sealed.shown(key).lower(), "")
        self.assertIn("one letter is wrong", said)
        self.assertIn("opens none of the private notes", said)
        self.assertNotIn("have a key now", said)
        self.assertEqual(private_notes.key(), key)
        self.assertIn("pear", self.listed())
        self.on("first")
        notes.choose(str(self.store))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(notes.sync(), 0)
        self.assertIn("lime", self.listed())

    def test_the_second_computer_is_asked_for_the_key_before_the_first_has_a_private_note(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",))
        self.share(first, "y", "y", "y", "")
        key = private_notes.key()
        self.assertTrue(key)
        second = self.on("second")
        self.with_notes(open=(), private=("the lime tree",))
        before = self.locked()
        said = self.share(second, "y", "y", "y", sealed.shown(sealed.new_key()), "", "")
        self.assertIn("This key opens none of the private notes there. Nothing was written.", said)
        self.assertNotIn("have a key now", said)
        self.assertEqual((private_notes.held_key(), self.locked()), ("", before))
        self.assertNotIn("have a key now", self.share(second, "y", sealed.shown(key), ""))
        self.assertEqual(private_notes.key(), key)
        self.on("first")
        self.with_notes(open=(), private=("the pear tree",))
        for computer, word in (("first", "lime"), ("second", "pear")):
            self.on(computer)
            notes.choose(str(self.store))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(notes.sync(), 0)
            self.assertIn(word, self.listed())

    def test_enter_shares_no_private_note_and_the_question_comes_back_only_when_asked(self):
        root = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.assertIn("Your private notes stay on this computer", self.share(root, "y", "y", "", ""))
        self.assertEqual((private_notes.key(), self.locked()), ("", ""))
        self.assertNotIn("Share the private notes", self.run_setup(root, "")[1])
        self.assertIn("Share the private notes", self.share(root, "", ""))
        self.assertEqual((private_notes.key(), self.locked()), ("", ""))

    def test_a_yes_for_one_repository_is_no_yes_for_another(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.share(first, "y", "y", "y", "")
        key, settings = private_notes.key(), state_folder() / facts.NOTES / "settings.json"
        for address, answers in ((self.base / "plum.git", ("y", "", "")), (self.base / "lime.git", ("y", "y", ""))):
            with self.subTest(answers=answers):
                settings.unlink()
                self.bare(address)
                with mock.patch.object(shared, "address_of", return_value=str(address)):
                    said = self.run_setup(first, *answers)[1]
                before, asked, after = said.partition("Share the private notes, locked with a key?")
                self.assertTrue(asked, said)
                self.assertIn("Private notes stay on this computer: 1 note", before)
                held = subprocess.run(["git", "-C", str(address), "log", "--all", "--name-only", "--format=", "--", private_notes.STORE], env=self.clean(), capture_output=True, text=True, check=True).stdout
                self.assertEqual(bool(held), answers[1] == "y")
                self.assertEqual(private_notes.key(), key if answers[1] == "y" else "")
                self.assertEqual(private_notes.held_key(), key)

    def test_setup_says_that_the_private_notes_go_to_the_same_repository_again(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.share(first, "y", "y", "y", "")
        for answer in ("", "y"):
            (state_folder() / facts.NOTES / "settings.json").unlink()
            said = self.share(first, answer, "")
            asked = said.partition("Share these notes?")[0]
            self.assertIn("Your private notes go there too, locked with the key of this computer: 1 note", asked)
            self.assertNotIn("Private notes stay on this computer", asked)

    def test_enter_in_place_of_the_key_writes_nothing_and_new_makes_another_key(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.share(first, "y", "y", "y", "")
        key, second = private_notes.key(), self.on("second")
        self.with_notes(open=(), private=("the lime tree",))
        before = self.locked()
        self.assertIn("Your private notes stay on this computer", self.share(second, "y", "y", "y", "", ""))
        self.assertEqual((private_notes.answered(), self.locked()), (False, before))
        said = self.share(second, "y", "new", "")
        self.assertIn("have a key now", said)
        self.assertIn("1 file there with private notes does not open", said)
        self.assertNotIn(private_notes.key(), ("", key))
        self.assertNotIn("pear", self.listed())

    def test_two_computers_that_each_make_a_key_are_told(self):
        first = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        self.share(first, "y", "y", "y", "")
        second = self.on("second")
        self.with_notes(open=(), private=("the lime tree",))
        with mock.patch.object(notes, "locked_files", return_value={}):
            self.assertIn("does not open with the key of this computer", self.share(second, "y", "y", "y", ""))
        self.on("first")
        notes.choose(str(self.store))
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            notes.sync()
        self.assertIn("does not open with the key of this computer", said.getvalue())
        self.assertNotIn("lime", self.listed())

    def test_without_gpg_or_a_look_at_the_repository_no_key_is_made(self):
        root = self.with_tasks("one")
        self.with_notes(open=("the fig tree",), private=("the pear tree",))
        with mock.patch.object(sealed, "available", return_value=False):
            said = self.share(root, "y", "y", "y", "")
        self.assertIn("STEER-IT needs gpg", said)
        self.assertNotIn("Share the private notes", said)
        with mock.patch.object(notes, "locked_files", side_effect=SourceError("the shared repository gives no answer")):
            self.assertIn("gives no answer", self.share(root, "y", ""))
        with mock.patch.object(shared, "refuse_public", return_value=False):
            self.assertIn("Your private notes stay on this computer", self.share(root, "y", ""))
        self.assertEqual((private_notes.answered(), self.locked()), (False, ""))

    def test_notes_do_not_go_to_a_repository_that_steer_it_cannot_test(self):
        root = self.with_tasks("one")
        self.with_notes(open=("the fig tree",))
        with mock.patch.object(shared, "refuse_public", side_effect=lambda address, what="tasks": what != "notes"):
            said = self.share(root, "y", "")
        self.assertIn("could not test whether everyone can read", said)
        self.assertIn("Your notes stay on this computer", said)
        self.assertNotIn("Share the notes", said)
        self.assertEqual(notes.address(), "")
        self.assertNotIn("steer-notes", self.pushed())

    def test_notes_do_not_go_to_a_repository_that_became_public(self):
        root = self.with_tasks("one")
        self.with_notes(open=("the fig tree",))

        def public(address, what="tasks"):
            if what == "notes":
                raise SourceError("everyone can read it")

        with mock.patch.object(shared, "refuse_public", side_effect=public):
            said = self.share(root, "y", "")
        self.assertIn("Your notes stay on this computer. everyone can read it", said)
        self.assertNotIn("steer-notes", self.pushed())

    def test_the_question_counts_what_the_list_no_longer_shows_and_one_command_shows_it(self):
        root = self.with_tasks("Zeta offer", "Omega plan", "kept")
        ids = {row["title"]: row["id"] for row in shared._own(root)}
        self.ledger(root, "update", ids["Zeta offer"], "--field", "title=plain offer")
        self.ledger(root, "update", ids["kept"], "--field", "description=ask Theta")
        self.ledger(root, "update", ids["kept"], "--field", "description=ask them")
        self.ledger(root, "comment", ids["kept"], "--text", "still here")
        self.ledger(root, "comment", ids["Omega plan"], "--text", "call Sigma")
        subprocess.run(bundle.tracker("delete", ids["Omega plan"]), cwd=root, check=True, capture_output=True)
        before = self.kept(root)
        asked = self.share(root, "").partition("Send the tasks?")[0]
        self.assertEqual((self.kept(root), self.pushed()), (before, ""))
        for words in ("3 tasks with 1 comment.", "2 replaced values, such as titles and texts", "1 deleted task with 1 comment", "A name or a secret that you removed", f"steer setup {root} --earlier"):
            self.assertIn(words, asked)
        code, shown, opened = self.run_setup(root, typed=False, shown=False, earlier=True)
        self.assertEqual((code, opened, self.kept(root), self.pushed()), (0, [], before, ""))
        for words in ("Zeta offer", "ask Theta", "Omega plan", "call Sigma"):
            self.assertIn(words, shown)
        for words in ("ask them", "still here", ROW):
            self.assertNotIn(words, shown)
        self.assertEqual(self.run_setup(root, "y", typed=False, share=str(self.store))[0], 1)
        self.assertEqual(self.pushed(), "")
        self.share(root, "y", "")
        code, said, _ = self.run_setup(root, earlier=True)
        self.assertEqual((code, "are in" in said), (1, True), said)

    def test_a_no_sends_nothing_and_changes_no_file(self):
        root = self.with_tasks("one")
        before = self.kept(root)
        self.assertIn("Nothing was sent", self.share(root, "n"))
        self.assertEqual((self.kept(root), self.pushed()), (before, ""))

    def test_the_second_computer_reads_and_writes_the_same_tasks(self):
        first = self.with_tasks("one")
        self.share(first, "y", "")
        second = self.on("second")
        said = self.share(second, "y", "")
        self.assertIn("2 so far", said.partition("Write this?")[0])
        self.assertEqual(self.titles(second), ["one", ROW])
        self.ledger(second, "create", "--title", "made on the second")
        self.ledger(second, "sync")
        self.on("first")
        self.ledger(first, "sync")
        self.assertEqual(self.titles(first), ["made on the second", "one", ROW])
        for root, computer in ((first, "first"), (second, "second")):
            self.on(computer)
            before = (root / bundle.CONFIG).read_bytes()
            self.assertIn("shares its tasks through", self.share(root))
            self.assertEqual(((root / bundle.CONFIG).read_bytes(), self.titles(root)), (before, ["made on the second", "one", ROW]))

    def test_a_new_folder_and_an_empty_repository_share_from_the_start(self):
        root = self.on("first")
        self.share(root, "y", "y", "")
        second = self.on("second")
        self.share(second, "y", "")
        self.assertEqual((self.titles(root), self.titles(second)), ([ROW], [ROW]))

    def stopped(self, root: Path, last: str, leave=None) -> str:
        real = bundle.answer

        def stops(start, verb, *rest, **more):
            if leave and last in rest:
                leave()
                raise SourceError("stopped")
            found = real(start, verb, *rest, **more)
            if last in (verb, *rest):
                raise SourceError("stopped")
            return found

        with mock.patch.object(bundle, "answer", side_effect=stops), mock.patch.object(shared.Sending, "_let_go", create=True):
            code, said, _ = self.run_setup(root, "y", "y", "", share=str(self.store))
        self.assertEqual(code, 1, said)
        return said

    def not_written(self, root: Path) -> str:
        return self.not_done(root, "create", "--title", "late")

    def not_done(self, root: Path, *words: str) -> str:
        said, told, before = io.StringIO(), io.StringIO(), Path.cwd()
        os.chdir(root)
        try:
            with mock.patch.object(sys, "argv", ["steer", "ledger", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
                self.assertEqual(cli.main(), 1, said.getvalue())
        finally:
            os.chdir(before)
        return told.getvalue()

    def test_a_run_that_stopped_goes_on_and_no_task_is_written_before_it_ends(self):
        for last in ("vault-init", "--no-map-kept", "--freeze"):
            with self.subTest(stopped_after=last):
                self.store = self.base / f"store{last}.git"
                self.bare(self.store)
                root = self.with_tasks("one") if last == "vault-init" else self.with_another_folder(last.strip("-"))
                before = self.titles(root)
                self.stopped(root, last)
                self.assertEqual(self.titles(root), before)
                if last == "--freeze":
                    self.assertEqual(self.run_setup(root, "")[0], 0)
                elif last == "vault-init":
                    self.ledger(root, "create", "--title", "in between")
                    before = self.titles(root)
                    self.assertEqual(self.run_setup(root, "")[0], 0)
                    self.assertFalse((root / bundle.SHARING).exists())
                else:
                    self.assertIn(f"steer setup {root} --share {self.store}", self.not_written(root))
                    self.assertEqual(self.run_setup(root, "y", "")[0], 1)
                self.share(root, "y", "")
                self.assertEqual(self.titles(root), before)
                self.ledger(root, "create", "--title", "zz")
                self.assertEqual(self.titles(root), [*before, "zz"])

    def test_a_run_that_was_killed_while_it_moved_the_tasks_goes_on(self):
        for left in range(4):
            with self.subTest(left):
                self.store = self.base / f"killed{left}.git"
                self.bare(self.store)
                root = self.with_another_folder(f"killed{left}")
                titles = self.titles(root)

                self.stopped(root, "--freeze", lambda root=root, left=left: half_moved(root, left))
                if left:
                    self.assertIn(f"No task is lost. To finish, run this in a terminal: steer setup {root} --share {self.store}", self.not_done(root, "list"))
                else:
                    self.assertEqual(self.titles(root), titles)
                self.finishes(root, titles)
                self.assertFalse((root / ".basicly" / "ledger-freeze.lock").exists())
                self.ledger(root, "create", "--title", "zz")

    def test_sharing_can_be_stopped_after_a_kill_at_each_step_of_the_move(self):
        for left in range(4):
            with self.subTest(left):
                self.store = self.base / f"left{left}.git"
                self.bare(self.store)
                root = self.with_another_folder(f"left{left}")
                titles = self.titles(root)
                self.stopped(root, "--freeze", lambda root=root, left=left: half_moved(root, left))
                code, said, _ = self.run_setup(root)
                self.assertEqual(code, 1, said)
                self.assertIn(f"delete {root / bundle.SHARING}", said)
                (root / bundle.SHARING).unlink()
                self.ledger(root, "create", "--title", "zz")
                self.assertEqual(self.titles(root), sorted([*titles, "zz"]))
                self.assertEqual(self.run_setup(root, "")[0], 0)

    def test_a_lost_connection_after_the_move_never_says_that_the_sharing_can_be_stopped(self):
        root = self.with_tasks("one")
        away, real = self.base / "away.git", bundle.answer

        def lost(start, *words, **more):
            held = real(start, *words, **more)
            if "--freeze" in words:
                self.store.rename(away)
            return held

        with mock.patch.object(bundle, "answer", side_effect=lost):
            runs = [self.run_setup(root, "y", "", share=str(self.store)), self.run_setup(root)]
        for code, said, _ in runs:
            self.assertEqual(code, 1, said)
            self.assertIn(f"The tasks moved to {self.store} already", said)
            self.assertNotIn("not shared yet", said)
            self.assertNotIn(str(bundle.SHARING), said)
        away.rename(self.store)
        self.assertEqual(self.run_setup(root, "")[0], 0)
        self.assertEqual(self.titles(root), ["one", ROW])

    def test_a_lost_connection_before_the_move_ends_leaves_the_tasks_here_and_later_ones_too(self):
        root = self.with_tasks("one")
        away, real = self.base / "away.git", bundle.answer

        def lost(start, *words, **more):
            if "--freeze" in words:
                self.store.rename(away)
            return real(start, *words, **more)

        with mock.patch.object(bundle, "answer", side_effect=lost):
            code, said, _ = self.run_setup(root, "y", "", share=str(self.store))
        self.assertEqual(code, 1, said)
        for words in ("not shared yet", f"delete {root / bundle.SHARING}", "What was sent already stays in the repository"):
            self.assertIn(words, said)
        (root / bundle.SHARING).unlink()
        away.rename(self.store)
        sent = self.pushed()
        self.ledger(root, "create", "--title", "zz")
        self.assertEqual((self.titles(root), self.pushed()), (["one", ROW, "zz"], sent))
        self.assertFalse((root / bundle.CONFIG).exists())

    def test_later_tasks_wait_here_while_the_computer_cannot_write_to_the_repository(self):
        root = self.with_tasks("one")
        asked = self.share(root, "y", "").partition("Send the tasks?")[0]
        for words in ("you cannot turn the sharing off again", "take away its access to write", "they then wait here"):
            self.assertIn(words, asked)
        folders = [self.store, *(place for place in self.store.rglob("*") if place.is_dir())]

        def writable(mode):
            for place in folders:
                place.chmod(mode)

        self.addCleanup(writable, 0o755)
        sent = self.pushed()
        writable(0o555)
        self.ledger(root, "create", "--title", "waits")
        self.assertEqual((self.titles(root), self.pushed()), (["one", ROW, "waits"], sent))
        writable(0o755)
        self.ledger(root, "sync")
        self.assertIn("waits", [row["title"] for row in shared._look(str(self.store)).rows])

    def test_a_move_that_fails_in_the_middle_shows_the_tasks_again_at_once(self):
        root = self.with_tasks("one")
        real = bundle.answer

        def fails(start, verb, *rest, **more):
            if "--freeze" in rest:
                (root / bundle.LEDGER).rename(root / ".basicly" / "ledger-archive")
                (root / bundle.LEDGER).touch()
                raise SourceError("disk full")
            return real(start, verb, *rest, **more)

        with mock.patch.object(bundle, "answer", side_effect=fails):
            self.assertEqual(self.run_setup(root, "y", "", share=str(self.store))[0], 1)
        self.assertEqual(self.titles(root), ["one", ROW])
        self.not_written(root)
        self.finishes(root)

    def test_a_workspace_with_two_open_orchestration_records_can_share(self):
        root = self.with_tasks("orchestration-record: older")
        self.share(root, "y", "")
        self.assertEqual(self.titles(root), [ROW, "orchestration-record: older"])

    def test_a_second_computer_that_stopped_while_it_joined_goes_on(self):
        self.share(self.with_tasks("one"), "y", "")
        for step in ("init", "add"):
            with self.subTest(step):
                self.homes[step] = self.base / step
                shutil.copytree(self.homes["second"], self.homes[step])
                root = self.on(step)
                with mock.patch.object(setup.workspace, step, side_effect=SourceError("stopped")):
                    code, said, _ = self.run_setup(root, "y", "", share=str(self.store))
                self.assertEqual(code, 1, said)
                self.share(root, "y", "")
                self.assertEqual(self.titles(root), ["one", ROW])

    def test_a_lock_of_a_run_that_could_still_work_stays(self):
        root = self.with_tasks("one")
        lock = root / ".basicly" / "ledger-freeze.lock"
        lock.touch()
        self.assertIn(str(lock), self.refused(root, str(self.store)))
        lock.unlink()
        self.stopped(root, "--freeze", lock.touch)
        with lock.open():
            self.assertIn(str(lock), self.refused(root, str(self.store)))
        self.assertTrue(lock.exists())
        self.finishes(root)

    def entries(self, folder: Path) -> Counter:
        found = Counter()
        for place in (*folder.glob("events-*.jsonl"), *folder.glob("pending-*.jsonl")):
            for line in place.read_text().splitlines():
                event = json.loads(line)
                found[event["record"], event["kind"], event["ts"]] += 1
        return found

    def test_a_run_that_is_killed_at_any_step_any_number_of_times_goes_on(self):
        root = self.with_tasks("one")
        record = next(row["id"] for row in shared._rows(root) if row["title"] == "one")
        self.ledger(root, "comment", record, "--text", "a comment")
        sent = self.entries(root / bundle.LEDGER)
        self.every_stop(Steps(self, "first"), sent, ["one", ROW], 10)
        self.every_stop(Steps(self, "second"), sent, ["one", ROW], 3)

    def every_stop(self, steps: Steps, sent: Counter, titles: list[str], least: int) -> None:
        root = steps.root
        steps.keep()
        done: set[tuple] = set()
        while waiting := [state for state in steps.found if state not in done]:
            state = waiting[0]
            done.add(state)
            with self.subTest(killed_after=steps.ways[state], files=[(name, held[:90]) for name, held in state[0] if "sharing" in name or name.endswith("toml")]):
                steps.back_to(state)
                began = (root / bundle.CONFIG).exists() or (root / bundle.LEDGER).is_dir()
                if began:
                    self.reads_or_names_the_way(root, titles)
                with steps.watched():
                    self.share(root, "y", "y", "")
                self.assertEqual(self.titles(root), titles)
                self.assertEqual(shared._look(str(self.store)).entries, sent)
                self.assertFalse((root / bundle.SHARING).exists())
                steps.back_to(state)
                if began and self.writes(root):
                    self.share(root, "y", "y", "")
                    self.assertEqual(self.titles(root), sorted([*titles, "late"]))
        self.assertGreaterEqual(len(done), least)
        steps.back_to(next(iter(steps.found)))
        self.share(root, "y", "y", "")

    def tried(self, root: Path, *words: str) -> tuple[int, str, str]:
        said, told, before = io.StringIO(), io.StringIO(), Path.cwd()
        os.chdir(root)
        try:
            with mock.patch.object(sys, "argv", ["steer", "ledger", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
                return cli.main(), said.getvalue(), told.getvalue()
        finally:
            os.chdir(before)

    def reads_or_names_the_way(self, root: Path, titles: list[str]) -> None:
        code, said, told = self.tried(root, "list", "--summary")
        if code:
            self.assertIn(f"steer setup {root} --share {self.store}", told)
        else:
            self.assertEqual(sorted(entry["fields"]["title"] for entry in json.loads(said)["records"]), titles)

    def writes(self, root: Path) -> bool:
        code, _, told = self.tried(root, "create", "--title", "late")
        if code:
            self.assertIn(f"steer setup {root} --share {self.store}", told)
        return code == 0

    def follows(self, root: Path, said: str, twice: bool = False) -> None:
        self.assertNotRegex(said, "delete the|new empty|[Mm]ake a new")
        moves, _, again = said.rpartition("in a terminal: ")[2].strip().partition(" && steer setup ")
        self.assertEqual(again, f"{root} --share {self.store}", said)
        subprocess.run(["sh", "-c", moves], cwd=self.base, check=True)
        code, said, _ = self.run_setup(root, "y", "", share=str(self.store))
        self.assertEqual((code, "2 orchestration records" in said), (int(twice), twice), said)

    def test_a_task_that_another_program_wrote_in_the_middle_is_named_and_kept(self):
        root = self.with_tasks("one")
        self.stopped(root, "--no-map-kept")
        subprocess.run(bundle.tracker("create", "--title", "past the lock"), cwd=root, check=True, capture_output=True)
        second = self.on("second")
        self.share(second, "y", "")
        self.ledger(second, "create", "--title", "early")
        self.on("first")
        (root / ".basicly" / "ledger-kept").mkdir()
        self.assertIn('"past the lock"', said := self.refused(root, str(self.store)))
        self.assertNotIn('"one"', said)
        self.assertEqual(self.titles(root), ["one", ROW, "past the lock"])
        self.follows(root, said)
        self.assertEqual(self.titles(root), ["early", "one", ROW])
        self.assertIn("past the lock", "".join(place.read_text() for place in (root / ".basicly" / "ledger-kept-2" / "ledger").glob("*.jsonl")))
        self.assertEqual(list((root / ".basicly" / "ledger-kept").iterdir()), [])

    def test_a_git_copy_with_one_comment_more_is_refused_before_the_question(self):
        first = self.with_tasks("one", "two")
        second = self.on("second").with_name("cloned")
        shutil.copytree(first, second, ignore=shutil.ignore_patterns(".git", ".steer-it*"))
        self.project(second / "pear")
        record = next(row["id"] for row in shared._rows(second) if row["title"] == "one")
        self.ledger(second, "comment", record, "--text", "only here")
        self.on("first")
        self.share(first, "y", "")
        self.on("second")
        said = self.refused(second, str(self.store))
        self.assertNotIn("Send the tasks?", said)
        self.assertIn('"one"', said)
        self.assertNotIn('"two"', said)
        self.ledger(second, "comment", record, "--text", "still open")
        self.follows(second, said)
        self.assertEqual(self.titles(second), ["one", ROW, "two"])

    def test_an_archive_that_git_changed_is_never_called_shared(self):
        root = self.with_tasks("one")
        self.share(root, "y", "")
        archive = root / ARCHIVE
        kept = {place.name: place.read_text() for place in archive.glob("*.jsonl")}
        name, held = next(iter(kept.items()))
        event = json.loads(held.splitlines()[0])
        event = {**event, "record": "ws-late", "id": "ws-late#ev-f00ffe074c", "payload": {"title": "joined by git"}}
        (archive / name).write_text(held + json.dumps(event) + "\n")
        self.assertIn(f"steer setup {root}", self.not_done(root, "list"))
        for share in ("", str(self.store)):
            code, said, _ = self.run_setup(root, share=share)
            self.assertEqual(code, 1, said)
            self.assertIn('"joined by git"', said)
            self.assertNotIn("This workspace shares", said)
        self.follows(root, said)
        self.assertEqual(self.titles(root), ["one", ROW])
        self.assertIn("joined by git", (root / ".basicly" / "ledger-kept" / "ledger-archive" / name).read_text())

    def test_a_stopped_run_does_not_go_on_with_another_repository(self):
        root = self.with_tasks("one")
        self.stopped(root, "--no-map-kept")
        held, self.store = self.store, self.base / "another.git"
        self.bare(self.store)
        self.assertIn(f"--share {held}", self.refused(root, str(self.store)))
        self.assertEqual(self.pushed(), "")

    def test_a_lost_connection_before_the_first_task_does_not_close_the_tasks(self):
        root = self.with_tasks("one")
        away, real = self.base / "away.git", bundle.answer

        def lost(start, verb, *rest, **more):
            if "--no-map-kept" in rest:
                self.store.rename(away)
            return real(start, verb, *rest, **more)

        with mock.patch.object(bundle, "answer", side_effect=lost):
            self.assertEqual(self.run_setup(root, "y", "", share=str(self.store))[0], 1)
        away.rename(self.store)
        self.assertEqual(self.run_setup(root)[0], 0)
        self.ledger(root, "create", "--title", "late")
        self.finishes(root, ["late", "one", ROW])

    def test_a_login_that_begins_each_id_stays_and_nothing_else_does(self):
        root = self.with_tasks("one")
        self.ledger(root, "config", "set", "prefix", "acme")
        folder = self.with_another_folder("acmes")
        self.ledger(folder, "config", "set", "prefix", "acme")
        shutil.rmtree(folder / bundle.LEDGER)
        (folder / bundle.LEDGER).mkdir()
        (folder / bundle.LEDGER / "template.json").write_text('{"prefix": "acme"}\n')
        for title in (ROW, "Test Person wrote person@example.org in /home/acme/plans", "acme did it"):
            subprocess.run(bundle.tracker("create", "--title", title), cwd=folder, check=True, capture_output=True)
        with mock.patch.dict(os.environ, {"LOGNAME": "acme"}):
            said = self.share(folder, "y", "y", "")
            self.assertIn("Not replaced: acme.", said.partition("Send the tasks?")[0])
            self.assertEqual(self.titles(folder), ["acme did it", "contributor wrote <redacted:email> in <redacted:home-path>/plans", ROW])

    def test_a_computer_name_that_begins_each_id_is_refused_before_the_question(self):
        root = self.with_tasks("one")
        self.ledger(root, "config", "set", "prefix", "acme")
        folder = self.with_another_folder("acmes")
        shutil.rmtree(folder / bundle.LEDGER)
        (folder / bundle.LEDGER).mkdir()
        (folder / bundle.LEDGER / "template.json").write_text('{"prefix": "acme"}\n')
        subprocess.run(bundle.tracker("create", "--title", ROW), cwd=folder, check=True, capture_output=True)
        with mock.patch.object(platform, "node", return_value="acme.example"):
            said = self.refused(folder, str(self.store))
        self.assertNotIn("Send the tasks?", said)
        self.assertIn("the name of this computer", said)
        self.assertEqual(self.pushed(), "")

    def test_the_send_waits_for_a_task_that_is_being_written(self):
        root = self.with_tasks("one")
        with shared.Sending(root) as sending:
            with bundle.writing(root):
                waits = threading.Thread(target=sending.begin, args=(str(self.store),))
                waits.start()
                waits.join(0.3)
                self.assertTrue(waits.is_alive())
            waits.join(30)
            self.assertFalse(waits.is_alive())
            with self.assertRaises(SourceError), bundle.writing(root):
                pass
            with self.assertRaisesRegex(SourceError, "another steer setup"), shared.Sending(root):
                pass

    def test_a_no_after_a_stopped_run_opens_the_tasks_again_when_none_was_sent(self):
        for last, opens in (("vault-init", True), ("--no-map-kept", False)):
            with self.subTest(last):
                self.store = self.base / f"no{last}.git"
                self.bare(self.store)
                root = self.with_another_folder(f"no{last}")
                self.stopped(root, last)
                said = self.share(root, "n", "")
                if opens:
                    self.ledger(root, "create", "--title", "late")
                else:
                    self.assertIn(str(root / bundle.SHARING), said)
                    self.not_written(root)

    def test_a_second_computer_joins_only_when_the_tasks_have_arrived(self):
        first = self.with_tasks("one")
        self.stopped(first, "vault-init")
        second = self.on("second")
        self.assertIn("no computer has finished", self.refused(second, str(self.store)))
        self.on("first")
        self.assertIn("Send the tasks?", said := self.stopped(first, "--no-map-kept"))
        self.assertIn("steer: stopped", said)
        second = self.on("second")
        self.share(second, "y", "")
        self.ledger(second, "create", "--title", "early")
        self.ledger(second, "sync")
        self.on("first")
        self.share(first, "y", "")
        self.assertEqual(self.titles(first), ["early", "one", ROW])

    def test_two_computers_that_send_at_the_same_time_keep_their_own_tasks(self):
        first = self.with_tasks("one")
        second = self.on("second")
        self.assertEqual(self.run_setup(second, "y", "")[0], 0)
        self.ledger(second, "create", "--title", "other")
        self.on("first")
        real = bundle.answer

        def both(start, verb, *rest, **more):
            if "--no-map-kept" in rest:
                self.on("second")
                real(second, verb, *rest)
                self.on("first")
            return real(start, verb, *rest, **more)

        with mock.patch.object(bundle, "answer", side_effect=both):
            code, said, _ = self.run_setup(first, "y", "", share=str(self.store))
        self.assertEqual(code, 1, said)
        self.assertIn("another computer", said)
        self.assertEqual(self.titles(first), ["one", ROW])
        self.assertIn("refuses to join two lists", self.refused(first, str(self.store)))
        self.follows(first, said, twice=True)
        self.assertEqual(self.titles(first), ["one", ROW, ROW, "other"])
        self.on("second")
        self.assertEqual(self.titles(second), [ROW, "other"])
        self.follows(second, self.refused(second, str(self.store)), twice=True)
        self.assertEqual(self.titles(second), ["one", ROW, ROW, "other"])

    def test_a_short_login_is_replaced_too(self):
        for login, shown in (("qz", "contributor"), ("ws", "ws")):
            with self.subTest(login):
                self.store = self.base / f"{login}.git"
                self.bare(self.store)
                root = self.with_another_folder(f"more{login}")
                first = next(row["id"] for row in shared._rows(root) if row["title"] == "two")
                self.ledger(root, "create", "--title", f"{login} made this after {first}")
                with mock.patch.dict(os.environ, {"LOGNAME": login}):
                    said = self.share(root, "y", "")
                self.assertEqual(f"Not replaced: {login}." in said, shown == login)
                self.assertEqual(self.titles(root), sorted([f"{shown} made this after {first}", ROW.replace("code", f"more{login}"), "two"]))
                self.assertIn(first, [row["id"] for row in shared._rows(root)])

    def finishes(self, root: Path, titles: list[str] | None = None) -> None:
        self.share(root, "y", "")
        self.assertEqual(self.titles(root), titles or ["one", ROW])
        self.assertEqual(sorted(row["title"] for row in shared._look(str(self.store)).rows), titles or ["one", ROW])
        self.assertTrue((root / bundle.CONFIG).is_file())

    def test_a_git_clone_of_a_shared_workspace_joins_with_the_same_command(self):
        first = self.with_tasks("one")
        self.share(first, "y", "")
        second = self.on("second").with_name("cloned")
        shutil.copytree(first, second, ignore=shutil.ignore_patterns(".git", ".steer-it*"))
        self.project(second / "pear")
        self.share(second, "y", "")
        self.assertEqual(self.titles(second), ["one", ROW])

    def with_another_folder(self, name: str = "more") -> Path:
        root = self.on("first").with_name(name)
        self.project(root / "pear")
        self.assertEqual(self.run_setup(root, "y", "")[0], 0)
        self.ledger(root, "create", "--title", "two")
        return root

    def refused(self, root: Path, address: str) -> str:
        before = self.kept(root)
        code, said, _ = self.run_setup(root, "y", "y", "", share=address)
        self.assertEqual((code, self.kept(root) == before), (1, True), said)
        return said

    def test_an_address_that_cannot_hold_the_tasks_is_refused_and_nothing_changes(self):
        root = self.with_tasks("one")
        code = self.project(self.base / "HOME" / "plain")
        self.repository(code)
        (code / "file").write_text("x")
        who = {**self.clean(), "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.invalid", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b.invalid"}
        for words in (["add", "file"], ["commit", "-qm", "x"], ["branch", "-M", "main"]):
            subprocess.run(["git", "-C", str(code), *words], env=who, check=True)
        for address, reason in ((str(code), "no tasks of STEER-IT"), (str(self.base / "HOME"), "cannot read"), (str(self.base / "none"), "does not repeat it")):
            with self.subTest(address):
                self.assertIn(reason, self.refused(root, address))
        for address in ("https://me:hunter2@example.invalid/a/b", "https://hunter2@example.invalid/a/b", "ssh://git:hunter2@example.invalid/a/b", "http://example.invalid/hunter2", "https://example.invalid/a?token=hunter2", "--upload-pack=hunter2", "ext::sh -c hunter2"):
            with self.subTest(address):
                said = self.refused(root, address) if not address.startswith("--") else str(self.wrong(address))
                self.assertIn("does not repeat it", said)
                self.assertNotIn("hunter2", said)

    def wrong(self, address: str) -> SourceError:
        with self.assertRaises(SourceError) as caught:
            shared._address(address)
        return caught.exception

    def git_answers(self, *lines: str) -> Path:
        seen = self.base / "seen"
        here = self.homes["first"] / "HOME"
        self.program("git", "\n".join((f'if [ "$1" = ls-remote ] && [ "$HOME" != "{here}" ]; then', f'env > "{seen}"', *lines, "exit 128; fi", f'[ "$1" = ls-remote ] && [ "$3" != "{self.store}" ] && exec /usr/bin/git ls-remote -- "{self.store}"', 'exec /usr/bin/git "$@"')))
        return seen

    def test_a_repository_that_everyone_can_read_is_refused(self):
        root = self.with_tasks("one")
        self.git_answers('[ "$3" = https://example.invalid/a/b ] && exit 0')
        for address in ("https://example.invalid/a/b", "git@example.invalid:a/b", "ssh://git@example.invalid/a/b"):
            with self.subTest(address):
                self.assertIn("everyone can read it", self.refused(root, address))

    def test_a_test_without_a_clear_answer_is_no_proof_that_a_repository_is_private(self):
        root = self.with_tasks("one")
        self.git_answers("echo 'fatal: unable to access: server certificate verification failed' >&2")
        self.assertIn("cannot tell", self.refused(root, "https://example.invalid/a/b"))
        asked = self.run_setup(root, "n", share="git@example.invalid:a/b")[1].partition("Send the tasks?")[0]
        self.assertIn("could not test", asked)
        self.git_answers("echo 'fatal: unable to access: The requested URL returned error: 404' >&2")
        asked = self.run_setup(root, "n", share="git@example.invalid:a/b")[1].partition("Send the tasks?")[0]
        self.assertIn("could not test", asked)
        self.git_answers("echo \"fatal: could not read Username for 'https://example.invalid': terminal prompts disabled\" >&2")
        asked = self.run_setup(root, "n", share="https://example.invalid/a/b")[1]
        self.assertIn("Send the tasks?", asked)
        self.assertNotIn("could not test", asked)

    def test_the_test_uses_the_proxy_and_the_certificates_of_the_person_and_no_login(self):
        root = self.with_tasks("one")
        with (Path(os.environ["HOME"]) / ".gitconfig").open("a") as config:
            config.write('[http]\n\tsslCAInfo = /own/ca.pem\n\textraHeader = "Authorization: hunter2"\n\tcookieFile = /own/cookies\n[http "https://example.invalid"]\n\tproxy = http://proxy.invalid:3128\n[credential]\n\thelper = "!echo password=hunter2"\n')
        seen = self.git_answers('[ "$3" = https://example.invalid/a/b ] && exit 0')
        self.assertIn("everyone can read it", self.refused(root, "https://example.invalid/a/b"))
        given = seen.read_text()
        for value in ("/own/ca.pem", "http://proxy.invalid:3128"):
            self.assertIn(value, given)
        for value in ("hunter2", "cookies"):
            self.assertNotIn(value, given)

    def test_two_workspaces_with_their_own_tasks_are_not_joined(self):
        self.share(self.with_tasks("one"), "y", "")
        second = self.on("second")
        self.assertEqual(self.run_setup(second, "y", "")[0], 0)
        self.ledger(second, "create", "--title", "other")
        self.assertIn("refuses to join two lists", self.refused(second, str(self.store)))

    def test_ids_with_two_first_words_are_refused_before_anything_is_sent(self):
        root = self.with_tasks("one")
        self.ledger(root, "config", "set", "prefix", "plum")
        self.ledger(root, "create", "--title", "two")
        self.assertIn("plum, ws", self.refused(root, str(self.store)))
        self.assertEqual(self.pushed(), "")

    def test_setup_without_the_option_names_the_command_that_shares(self):
        root = self.on("first")
        for answers in (("y", ""), ()):
            said = self.run_setup(root, *answers)[1]
            self.assertIn(f"steer setup {root} --share ADDRESS", said)

    def test_another_repository_than_the_one_in_use_is_refused(self):
        root = self.with_tasks("one")
        self.share(root, "y", "")
        other = self.base / "another.git"
        self.bare(other)
        self.assertIn("names another repository", self.refused(root, str(other)))

    def test_with_several_workspaces_in_the_repository_the_person_chooses(self):
        self.assertEqual(self.chosen({"ws": "code", "acme": "work"}, "9", "x", "1"), "acme")

    def chosen(self, names: dict[str, str], *answers: str) -> str:
        with mock.patch.object(sys, "stdin", io.StringIO("".join(f"{answer}\n" for answer in answers))), contextlib.redirect_stdout(io.StringIO()):
            return setup._choose_workspace(names)
