import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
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
        for words in (str(self.store), "3 tasks", "Everyone who can read that repository can read them", "as it is written, with your Git name and your email address", ".basicly-tracker.toml", "ledger-archive", "never changes who can read one"):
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
                if last == "vault-init":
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

                def leave(root=root, left=left):
                    (root / ".basicly" / "ledger-freeze.lock").touch()
                    if left > 0:
                        (root / bundle.LEDGER).rename(root / ".basicly" / "ledger-archive")
                    if left > 1:
                        (root / bundle.LEDGER).touch()
                    if left > 2:
                        (root / bundle.CONFIG).touch()

                self.stopped(root, "--freeze", leave)
                if left:
                    self.assertIn(f"No task is lost. To finish, run this in a terminal: steer setup {root} --share {self.store}", self.not_done(root, "list"))
                else:
                    self.assertEqual(self.titles(root), titles)
                self.finishes(root, titles)
                self.assertFalse((root / ".basicly" / "ledger-freeze.lock").exists())
                self.ledger(root, "create", "--title", "zz")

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

    def test_a_task_that_another_program_wrote_in_the_middle_is_kept(self):
        root = self.with_tasks("one")
        self.stopped(root, "--no-map-kept")
        subprocess.run(bundle.tracker("create", "--title", "past the lock"), cwd=root, check=True, capture_output=True)
        self.assertIn("Make a new empty private repository", self.refused(root, str(self.store)))
        self.assertEqual(self.titles(root), ["one", ROW, "past the lock"])
        self.store = self.base / "new.git"
        self.bare(self.store)
        self.finishes(root, ["one", ROW, "past the lock"])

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
        self.on("second")
        self.assertEqual(self.titles(second), [ROW, "other"])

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
