import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, setup, shared
from steer_it.session import SourceError
from tests.test_setup import PLACES, Person

DERIVED = ("snapshot.jsonl", ".events.lock")
ROW = "orchestration-record: code"


class SharedTasks(Person):
    def setUp(self):
        super().setUp()
        self.store = self.base / "store.git"
        self.bare(self.store)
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
        for words in (str(self.store), "3 tasks", "Everyone who can read that repository can read them", ".basicly-tracker.toml", "ledger-archive", "never changes who can read one"):
            self.assertIn(words, asked)
        self.assertEqual(self.titles(root), ["one", ROW, "two"])
        self.assertEqual(sorted(row["title"] for row in shared._look(str(self.store))), ["one", ROW, "two"])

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

    def test_a_run_that_stopped_goes_on_and_makes_no_second_copy(self):
        for last in ("vault-init", "--no-map-kept"):
            with self.subTest(stopped_after=last):
                self.store = self.base / f"store{last}.git"
                self.bare(self.store)
                root = self.with_tasks("one") if last == "vault-init" else self.with_another_folder()
                before = self.titles(root)
                real = bundle.answer

                def stops(start, verb, *rest, real=real, last=last, **more):
                    found = real(start, verb, *rest, **more)
                    if last in (verb, *rest):
                        raise SourceError("stopped")
                    return found

                with mock.patch.object(bundle, "answer", side_effect=stops):
                    code, said, _ = self.run_setup(root, "y", "", share=str(self.store))
                self.assertEqual(code, 1, said)
                self.assertIn("goes on where it stopped", said)
                self.assertEqual(self.titles(root), before)
                self.share(root, "y", "")
                self.assertEqual(self.titles(root), before)

    def test_a_run_that_stopped_after_it_wrote_the_marker_goes_on(self):
        root = self.with_tasks("one")
        self.share(root, "y", "")
        (root / bundle.CONFIG).unlink()
        before = self.kept(root)
        code, said, _ = self.run_setup(root, "y", "")
        self.assertEqual((code, self.kept(root) == before), (1, True), said)
        self.assertIn("--share ADDRESS", said)
        self.finishes(root)

    def test_a_run_that_stopped_after_it_moved_the_folder_goes_on(self):
        for again in ("with the option", "without it first"):
            with self.subTest(again):
                self.store = self.base / f"{again}.git"
                self.bare(self.store)
                root = self.with_tasks("one") if again == "with the option" else self.with_another_folder()
                titles = self.titles(root)
                self.share(root, "y", "")
                (root / bundle.CONFIG).unlink()
                (root / bundle.LEDGER).unlink()
                if again == "without it first":
                    self.assertEqual(self.run_setup(root, "y", "")[0], 0)
                    self.assertEqual(self.titles(root), titles)
                self.finishes(root, titles)

    def finishes(self, root: Path, titles: list[str] | None = None) -> None:
        self.share(root, "y", "")
        self.assertEqual(self.titles(root), titles or ["one", ROW])
        self.assertEqual(sorted(row["title"] for row in shared._look(str(self.store))), titles or ["one", ROW])
        self.assertTrue((root / bundle.CONFIG).is_file())

    def test_a_git_clone_of_a_shared_workspace_joins_with_the_same_command(self):
        first = self.with_tasks("one")
        self.share(first, "y", "")
        second = self.on("second").with_name("cloned")
        shutil.copytree(first, second, ignore=shutil.ignore_patterns(".git", ".steer-it*"))
        self.project(second / "pear")
        self.share(second, "y", "")
        self.assertEqual(self.titles(second), ["one", ROW])

    def with_another_folder(self) -> Path:
        root = self.base / "HOME" / "more"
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

    def test_a_repository_that_everyone_can_read_is_refused(self):
        root = self.with_tasks("one")
        self.program("git", 'if [ "$1" = ls-remote ]; then [ "$HOME" != "' + str(self.homes["first"] / "HOME") + '" ] && [ "$3" = https://example.invalid/a/b ] && exit 0; exit 1; fi\nexec /usr/bin/git "$@"')
        for address in ("https://example.invalid/a/b", "git@example.invalid:a/b", "ssh://git@example.invalid/a/b"):
            with self.subTest(address):
                self.assertIn("everyone can read it", self.refused(root, address))
        self.assertIn("cannot read", self.refused(root, "https://example.invalid/a/private"))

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
