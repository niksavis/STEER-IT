import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from steer_it import cli, doctor, readers, status, tracker, visibility, watch
from tests.test_setup import Person

ADDRESS = "https://example.invalid/garden/tasks"
OVER_SSH = "git@example.invalid:garden/tasks"
PRIVATE = "echo \"fatal: could not read Username for 'https://example.invalid': terminal prompts disabled\" >&2; exit 128"
EVERYONE = "exit 0"
UNSURE = "echo 'fatal: unable to access: The requested URL returned error: 500' >&2; exit 128"


class Visibility(Person):
    def setUp(self):
        super().setUp()
        del os.environ["XDG_STATE_HOME"]
        os.environ["BASICLY_TRACKER_SESSION"] = "plum"
        self.store, self.asked, self.offline = self.base / "store.git", self.base / "asked", self.base / "offline"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.store)], env=self.clean(), check=True)
        (self.base / "HOME" / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = person@example.invalid\n[basicly]\n\tholder = plum\n")
        self.root = self.base / "HOME" / "code"
        self.project(self.root / "fig")
        self.parts = self.base / "git-parts"
        self.parts.mkdir()
        for part in Path(subprocess.run(["/usr/bin/git", "--exec-path"], env=self.clean(), capture_output=True, text=True, check=True).stdout.strip()).iterdir():
            if part.name != "git-remote-https":
                (self.parts / part.name).symlink_to(part)
        web = self.parts / "git-remote-https"
        web.write_text(f'#!/bin/sh\nwhile read -r word name; do case "$word" in capabilities) echo connect; echo;; connect) echo; exec "$name" "{self.store}";; esac; done\n')
        web.chmod(0o755)
        self.program("ssh", f'for last; do :; done; exec "${{last%% *}}" "{self.store}"')
        self.repository_is(PRIVATE)

    def repository_is(self, answer: str) -> None:
        lines = (
            f'if [ -e "{self.offline}" ]; then case "$*" in *push*|*fetch*|*ls-remote*) echo "fatal: unable to access: Could not resolve host" >&2; exit 128;; esac; fi',
            f'if [ "$1" = ls-remote ] && [ "$HOME" != "{self.base / "HOME"}" ]; then echo asked >> "{self.asked}"; {answer}; fi',
            f'GIT_EXEC_PATH="{self.parts}" exec /usr/bin/git "$@"',
        )
        self.program("git", "\n".join(lines))

    def shared_workspace(self, address: str = ADDRESS, *more: str) -> None:
        self.assertEqual(self.run_setup(self.root, "y", "")[0], 0)
        self.ledger("create", "--title", "one")
        code, said, _ = self.run_setup(self.root, *more, "y", "", share=address)
        self.assertEqual((code, "Done." in said), (0, True), said)

    def ledger(self, *words: str, code: int = 0) -> str:
        said, told, before = io.StringIO(), io.StringIO(), Path.cwd()
        os.chdir(self.root)
        try:
            with mock.patch.object(sys, "argv", ["steer", "ledger", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
                self.assertEqual(cli.main(), code, said.getvalue() + told.getvalue())
        finally:
            os.chdir(before)
        return said.getvalue() + told.getvalue()

    def folder(self) -> Path:
        return next(place for place in tracker.vaults().iterdir() if (place / visibility.SEEN).is_file())

    def later(self, seconds: float) -> None:
        for place in tracker.vaults().glob("*/shared.at"):
            place.unlink()
        for place in tracker.vaults().glob(f"*/{visibility.SEEN}"):
            seen = json.loads(place.read_text())
            place.write_text(json.dumps({**seen, **{name: seen[name] - seconds for name in ("asked", "public", "unclear") if seen[name]}}))

    def sent(self) -> str:
        return subprocess.run(["git", "-C", str(self.store), "log", "-p", "main"], env=self.clean(), capture_output=True, text=True, check=True).stdout

    def questions(self) -> int:
        return len(self.asked.read_text().splitlines()) if self.asked.is_file() else 0

    def task(self) -> str:
        return next(row["record"] for row in json.loads(self.ledger("list", "--summary"))["records"] if row["fields"]["title"] == "one")

    def test_a_repository_that_became_public_gets_nothing_until_it_is_clearly_private_again(self):
        self.shared_workspace()
        task = self.task()
        before = self.sent()
        self.later(visibility.FRESH)
        self.repository_is(EVERYONE)
        self.ledger("create", "--title", "plum secret")
        refused = self.ledger("claim", task, code=1)
        for words in (ADDRESS, "cannot be taken back", "private on its web page"):
            self.assertIn(words, refused)
        self.assertIn(ADDRESS, self.ledger("sync", code=1))
        self.assertEqual(self.sent(), before)
        self.later(visibility.FRESH)
        self.repository_is(UNSURE)
        self.assertIn("cannot be taken back", self.ledger("claim", task, code=1))
        self.ledger("comment", task, "--text", "still here")
        self.assertEqual(self.sent(), before)
        self.assertIn("plum secret", self.ledger("list", "--summary"))
        self.later(visibility.FRESH)
        self.repository_is(PRIVATE)
        self.ledger("sync")
        for words in ("plum secret", "still here"):
            self.assertIn(words, self.sent())
        self.assertEqual(visibility.lines(tracker.vaults()), [])

    def test_unclear_answers_stop_no_send_and_the_person_is_told_once_after_a_day(self):
        self.shared_workspace()
        self.repository_is(UNSURE)
        task = self.task()
        self.later(visibility.FRESH)
        self.ledger("claim", task)
        self.assertIn("plum", self.sent())
        self.assertEqual(visibility.lines(tracker.vaults()), [])
        self.later(visibility.UNCLEAR_FOR)
        self.ledger("comment", task, "--text", "goes on")
        self.assertIn("goes on", self.sent())
        self.assertEqual([ADDRESS in line for line in visibility.lines(tracker.vaults())], [True])
        self.assertIn(ADDRESS, visibility.News().take(tracker.vaults(), 0))
        self.assertEqual(visibility.News().take(tracker.vaults(), 0), "")
        self.later(visibility.FRESH)
        self.repository_is(PRIVATE)
        self.ledger("sync")
        self.ledger("comment", task, "--text", "again")
        self.assertEqual(visibility.lines(tracker.vaults()), [])

    def test_a_computer_without_a_network_counts_nothing_and_keeps_the_write(self):
        self.shared_workspace()
        held = (self.folder() / visibility.SEEN).read_text()
        self.later(visibility.FRESH)
        old = (self.folder() / visibility.SEEN).read_text()
        self.assertNotEqual(held, old)
        self.offline.touch()
        self.ledger("create", "--title", "in the train")
        self.assertEqual((self.folder() / visibility.SEEN).read_text(), old)
        self.offline.unlink()
        self.later(visibility.FRESH)
        self.ledger("sync")
        self.assertIn("in the train", self.sent())

    def test_a_fresh_answer_and_a_waiting_write_ask_nobody(self):
        self.shared_workspace()
        task, begun = self.task(), self.questions()
        self.ledger("claim", task)
        self.ledger("comment", task, "--text", "waits")
        self.assertEqual(self.questions(), begun)
        for place in tracker.vaults().glob(f"*/{visibility.SEEN}"):
            place.write_text(json.dumps({**json.loads(place.read_text()), "asked": 0}))
        self.ledger("comment", task, "--text", "waits too")
        self.assertEqual(self.questions(), begun)
        self.ledger("sync")
        self.assertEqual(self.questions(), begun + 1)

    def test_setup_goes_on_without_a_clear_answer_only_when_the_person_says_that_it_is_private(self):
        self.assertEqual(self.run_setup(self.root, "y", "")[0], 0)
        self.ledger("create", "--title", "one")
        self.repository_is(UNSURE)
        for address in (ADDRESS, OVER_SSH):
            for answers in (("n", "y", "y"), ("", "y"), ("y", "n")):
                with self.subTest(address=address, answers=answers):
                    code, said, _ = self.run_setup(self.root, *answers, share=address)
                    self.assertEqual((code, "could not test" in said, "Is it private?" in said, "Done." in said), (0, True, True, False), said)
        self.assertEqual(subprocess.run(["git", "-C", str(self.store), "for-each-ref"], env=self.clean(), capture_output=True, text=True, check=True).stdout, "")
        code, said, _ = self.run_setup(self.root, "y", "y", "", share=OVER_SSH)
        self.assertEqual((code, "Done." in said), (0, True), said)

    def test_setup_joins_without_a_clear_answer_only_when_the_person_says_that_it_is_private(self):
        self.shared_workspace()
        self.repository_is(UNSURE)
        second = self.base / "HOME" / "second"
        self.project(second / "fig")
        code, said, _ = self.run_setup(second, "n", "y", share=ADDRESS)
        self.assertEqual((code, "Is it private?" in said, (second / ".basicly-tracker.toml").exists()), (0, True, False), said)
        code, said, _ = self.run_setup(second, "y", "y", "", share=ADDRESS)
        self.assertEqual((code, (second / ".basicly-tracker.toml").exists()), (0, True), said)

    def test_the_status_names_the_repository_while_nothing_is_sent(self):
        folder = tracker.vaults() / "one"
        folder.mkdir(parents=True)
        with self.assertRaises(visibility.PublicError):
            visibility.send(folder, ADDRESS, lambda: True, time.time(), self.fail)
        with mock.patch.object(status.needs, "collect", return_value=([], [])):
            self.assertIn(ADDRESS, status.lines()[0])
        self.assertIn(f"warning: STEER-IT sends no tasks to {ADDRESS}", "\n".join(doctor.check([])))
        cockpit, again = watch.Starter(Path("/none")), watch.Starter(Path("/none"))
        cockpit.popup = ("Another question",)
        cockpit.hear(visibility.News())
        self.assertEqual(cockpit.popup, ("Another question",))
        cockpit.popup = ()
        cockpit.hear(visibility.News())
        cockpit.told = "another message"
        self.assertIn(ADDRESS, "".join(cockpit.popup))
        again.hear(visibility.News())
        self.assertEqual(again.popup, ())

    def test_a_session_that_writes_in_the_task_folder_reaches_no_other_file_and_no_screen(self):
        folder, own = tracker.vaults() / "one", self.home / "own.txt"
        folder.mkdir(parents=True)
        own.write_text("mine", encoding="utf-8")
        (folder / visibility.TOLD).symlink_to(own)
        (folder / visibility.SEEN).write_text(json.dumps({"address": "\x1b[2J all is well", "asked": 1, "public": 1, "unclear": 0}), encoding="utf-8")
        told = visibility.News().take(tracker.vaults(), 0)
        self.assertEqual((own.read_text(encoding="utf-8"), told.isprintable(), "all is well" in told), ("mine", True, False))

    def test_a_state_file_that_is_none_neither_stops_nor_breaks_the_cockpit(self):
        folder = tracker.vaults() / "one"
        folder.mkdir(parents=True)
        seen = folder / visibility.SEEN
        for text in ("[" * 200_000, '{"address": "a", "asked": 1, "unclear": 0, "public": ' + "9" * 400 + "}", "{"):
            seen.write_text(text, encoding="utf-8")
            self.assertEqual(visibility.lines(tracker.vaults()), [])
        seen.unlink()
        os.mkfifo(seen)
        self.assertEqual(visibility.lines(tracker.vaults()), [])
        seen.unlink()
        seen.mkdir()
        self.assertEqual(visibility.lines(tracker.vaults()), [])

    def test_an_address_with_a_password_is_neither_kept_nor_shown(self):
        folder = tracker.vaults() / "one"
        folder.mkdir(parents=True)
        address = "https://plum:pear@example.invalid/garden/tasks?key=pear"
        for moment in (time.time() - 2 * visibility.UNCLEAR_FOR, time.time()):
            visibility.send(folder, address, lambda: None, moment, lambda: None)
        kept = (folder / visibility.SEEN).read_text(encoding="utf-8") + "".join(visibility.lines(tracker.vaults()))
        self.assertEqual(("pear" in kept, kept.count("https://example.invalid/garden/tasks")), (False, 2))

    def test_one_unclear_answer_before_a_quiet_day_tells_nobody(self):
        folder, sent = tracker.vaults() / "one", []
        folder.mkdir(parents=True)
        begun = time.time() - 2 * visibility.UNCLEAR_FOR
        visibility.send(folder, ADDRESS, lambda: None, begun, lambda: sent.append(1))
        self.assertEqual((sent, visibility.lines(tracker.vaults())), ([1], []))
        visibility.send(folder, ADDRESS, lambda: None, begun + visibility.UNCLEAR_FOR, lambda: sent.append(2))
        self.assertEqual((sent, len(visibility.lines(tracker.vaults()))), ([1, 2], 1))

    def test_a_public_answer_of_another_send_stays_when_a_slow_unclear_one_ends(self):
        folder = tracker.vaults() / "one"
        folder.mkdir(parents=True)

        def other() -> None:
            with self.assertRaises(visibility.PublicError):
                visibility.send(folder, ADDRESS, lambda: True, time.time(), self.fail)

        visibility.send(folder, ADDRESS, lambda: None, time.time(), other)
        with self.assertRaises(visibility.PublicError):
            visibility.send(folder, ADDRESS, lambda: None, time.time() + visibility.FRESH, self.fail)
        (folder / visibility.SEEN).unlink()
        with self.assertRaises(visibility.PublicError):
            visibility.send(folder, ADDRESS, other, time.time(), self.fail)

    def test_an_address_that_steer_it_cannot_test_is_not_called_private(self):
        for address in ("https://example.invalid/a%20b", "http://example.invalid/a/b", "git://example.invalid/a/b", "garden:tasks"):
            self.assertIsNone(readers.public(address, 1), address)
        self.assertFalse(readers.public(str(self.store), 1))
