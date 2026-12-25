import contextlib
import io
import json
import os
import re
import socket
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import cli, facts, note_branch, note_lines, notes, readers

BRANCH = "refs/heads/steer-notes"
OTHER = "f" * 16
LATER = timedelta(hours=1)


class Notes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        kept = {name: value for name, value in os.environ.items() if name in ("LANG", "LC_ALL", "PYTHONPATH", "TMPDIR", "PATH")}
        environment = mock.patch.dict(os.environ, {**kept, "GIT_CONFIG_NOSYSTEM": "1"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        sharing = mock.patch.object(facts, "SHARING", True)
        sharing.start()
        self.addCleanup(sharing.stop)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.base)
        self.store = self.base / "store.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.store))
        for computer in ("first", "second"):
            home = self.on(computer)
            home.mkdir()
            (home / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = person@example.invalid\n")
            notes.choose(str(self.store))

    def git(self, *words, feed=None, at=None):
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        who = {f"GIT_{role}_{what}": "x" for role in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        done = subprocess.run(["git", *words], cwd=at or self.base, env={**env, **who, "GIT_CONFIG_GLOBAL": "/dev/null"}, input=feed, capture_output=True, check=True)
        return done.stdout.decode("utf-8", "replace")

    def on(self, computer):
        home = self.base / computer
        os.environ.update(HOME=str(home), XDG_STATE_HOME=str(home / "state"))
        return home

    def run_facts(self, *words, code=0):
        said = io.StringIO()
        with mock.patch.object(sys, "argv", ["steer", "facts", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            self.assertEqual(cli.main(), code, said.getvalue())
        return said.getvalue()

    def add(self, text, *more, source="garden"):
        said = self.run_facts("add", *(more or ["--not-private"]), "--source", source, text)
        return said.split(":")[0]

    def on_disk(self, computer, store=facts.OPEN):
        self.on(computer)
        return facts.path(store)

    def write(self, *entries, store=facts.OPEN):
        place = facts.path(store)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("\n".join(entry if isinstance(entry, str) else json.dumps(entry) for entry in entries))

    def shared(self):
        names = self.git("-C", str(self.store), "ls-tree", "-r", "--name-only", BRANCH).split()
        return "".join(self.git("-C", str(self.store), "show", f"{BRANCH}:{name}") for name in names)

    def put(self, *files):
        with tempfile.TemporaryDirectory(dir=self.base) as folder:
            self.git("init", "-q", "--bare", "--template=", folder)
            entries = "".join(f"{mode} {self.git('hash-object', '-w', '--stdin', feed=content.encode(), at=folder).strip()}\t{name}\n" for mode, name, content in files)
            if parent := self.git("-C", str(self.store), "for-each-ref", "--format=%(objectname)", BRANCH).strip():
                self.git("fetch", "-q", str(self.store), BRANCH, at=folder)
                self.git("read-tree", parent, at=folder)
            self.git("update-index", "--add", "--index-info", feed=entries.encode(), at=folder)
            commit = self.git("commit-tree", self.git("write-tree", at=folder).strip(), *(["-p", parent] if parent else []), "-m", "x", at=folder).strip()
            self.git("push", "-q", str(self.store), f"{commit}:{BRANCH}", at=folder)

    def line(self, identity="0a0b0c0d", moment=None, **fields):
        return json.dumps({"id": identity, "at": note_lines.stamp(moment or datetime.now(UTC)), **fields})

    def text(self, text, **more):
        return self.line(**{"kind": "fact", "source": "garden", "text": text, "date": date.today().isoformat(), **more})

    def everything(self, folder):
        found = b"".join(place.read_bytes() for place in folder.rglob("*") if place.is_file() and not place.is_symlink())
        for store in {place.parent for place in folder.rglob("HEAD") if (place.parent / "objects").is_dir()}:
            objects = self.git("cat-file", "--batch-all-objects", "--batch", at=store)
            found += objects.encode()
        return found.decode("utf-8", "replace")


class SwitchedOff(Notes):
    def test_nothing_leaves_or_reaches_a_computer_that_said_yes_to_an_earlier_build(self):
        self.on("second")
        self.add("the lime tree has 3 branches")
        self.on("first")
        self.run_facts("sync")
        self.assertIn("lime", self.run_facts())
        before = self.git("-C", str(self.store), "for-each-ref")
        with mock.patch.object(facts, "SHARING", False), mock.patch.object(note_branch, "exchange", side_effect=AssertionError):
            identity = self.add("the pear tree has 12 branches")
            for words in (("keep", identity, "--until", "2999-01-31"), ("remove", identity), ("restore", identity)):
                self.run_facts(*words)
            for said in (notes.before("water the trees"), self.run_facts(), self.run_facts("--all"), self.run_facts("search", "tree")):
                self.assertIn("pear", said)
                self.assertNotIn("lime", said)
                self.assertNotIn("other computer", said)
            notes.fresh()
            self.assertEqual(self.run_facts("erase", identity), f"Deleted: {identity}\n")
        self.assertEqual(self.git("-C", str(self.store), "for-each-ref"), before)

    def test_no_command_and_no_help_offers_the_sharing(self):
        said = io.StringIO()
        for words in (("sync",), ("--help",)):
            with mock.patch.object(facts, "SHARING", False), mock.patch.object(sys, "argv", ["steer", "facts", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as ended:
                cli.main()
            self.assertEqual(ended.exception.code, 2 if words == ("sync",) else 0)
        self.assertIn("invalid choice: 'sync'", said.getvalue())
        for words in ("other computers", "shared repository"):
            self.assertNotIn(words, said.getvalue())

    def test_the_sharing_is_off_in_this_version(self):
        done = subprocess.run([sys.executable, "-c", "from steer_it import facts; print(facts.SHARING)"], env={**os.environ, "PYTHONPATH": str(Path(facts.__file__).parents[1])}, capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout, "False\n")


class TwoComputers(Notes):
    def test_notes_that_both_add_before_either_shares_are_on_both_after_a_sync(self):
        self.on("first")
        notes.choose("")
        self.add("the pear tree has 12 branches")
        notes.choose(str(self.store))
        self.on("second")
        self.add("the fig tree has 3 branches")
        self.on("first")
        self.run_facts("sync")
        self.assertIn("1 of this computer, 1 of other computers", self.run_facts("sync"))
        self.on("second")
        self.run_facts("sync")
        for computer, own in (("first", "pear"), ("second", "fig")):
            self.on(computer)
            lines = {line.split()[2]: line for line in self.run_facts().splitlines() if "branches" in line}
            self.assertEqual(sorted(lines), ["fig", "pear"])
            self.assertEqual([name for name, line in lines.items() if facts.OTHER not in line], [own])

    def test_a_second_sync_makes_no_commit(self):
        self.on("first")
        self.add("the pear tree has 12 branches")
        before = self.git("-C", str(self.store), "rev-parse", BRANCH)
        self.run_facts("sync")
        self.assertEqual(self.git("-C", str(self.store), "rev-parse", BRANCH), before)

    def test_old_notes_with_the_same_id_stay_two_notes(self):
        for computer, tree in (("first", "pear"), ("second", "fig")):
            self.on(computer)
            self.write({"id": "0a0a", "kind": "fact", "source": "garden", "text": f"an old {tree} tree", "date": "2026-01-02"}, {"id": "0a0a", "removed": True}, {"id": "0a0a", "removed": False})
            self.run_facts("sync")
        self.on("first")
        self.run_facts("sync")
        shown = self.run_facts()
        self.assertEqual(len(set(re.findall("0a0a[0-9a-f]{4}", shown))), 2, shown)
        self.assertIn("more than one fact", self.run_facts("remove", "0a0a", code=1))

    def test_a_removal_hides_the_note_there_and_a_restore_brings_it_back(self):
        self.on("first")
        identity = self.add("the pear tree has 12 branches")
        self.on("second")
        self.run_facts("sync")
        behind = datetime.now(UTC) - LATER
        with mock.patch.object(facts, "datetime", wraps=datetime) as clock:
            clock.now.return_value = behind
            self.run_facts("remove", identity)
        self.assertNotIn("pear", self.run_facts())
        self.on("first")
        self.run_facts("sync")
        self.assertNotIn("pear", self.run_facts())
        self.assertNotIn("pear", self.shared())
        self.assertIn("pear", facts.path(facts.OPEN).read_text())
        self.on("second")
        self.run_facts("sync")
        self.assertNotIn("pear", self.everything(self.base / "second"))
        self.run_facts("restore", identity)
        for computer in ("first", "second"):
            self.on(computer)
            self.run_facts("sync")
            self.assertIn("pear", self.run_facts())
        with mock.patch.object(facts, "datetime", wraps=datetime) as clock:
            clock.now.return_value = behind
            self.run_facts("remove", identity)
        for computer in ("second", "first"):
            self.on(computer)
            self.run_facts("sync")
            self.assertNotIn("pear", self.run_facts())

    def test_erase_deletes_the_text_on_both_computers_and_leaves_no_git_folder(self):
        self.on("first")
        identity = self.add("the pear tree has 12 branches")
        self.add("the plum tree has 5 branches")
        self.on("second")
        self.run_facts("sync")
        self.on("first")
        (self.base / "first" / "state" / "steer-it" / notes.FOLDER / "git-left").mkdir()
        self.assertIn("history", self.run_facts("erase", identity))
        self.on("second")
        self.run_facts("sync")
        for computer in ("first", "second"):
            self.on(computer)
            held = self.everything(self.base / computer)
            self.assertNotIn("pear", held)
            self.assertIn("plum", held)
            self.assertEqual(list((self.base / computer).rglob("git-*")), [])
            self.assertNotIn("pear", self.run_facts())

    def test_a_computer_that_erases_a_foreign_note_only_hides_it_and_the_writer_gets_the_command(self):
        self.on("first")
        identity = self.add("the pear tree has 12 branches")
        self.on("second")
        self.run_facts("sync")
        said = self.run_facts("erase", identity)
        self.assertIn("history of the shared repository keeps the text", said)
        self.assertIn(f"until steer facts erase {identity} runs on that computer", said)
        self.on("first")
        self.assertIn(f"steer facts erase {identity}", self.run_facts("sync"))
        self.assertIn("pear", facts.path(facts.OPEN).read_text())
        self.assertNotIn("pear", self.run_facts())

    def test_erase_of_a_private_note_deletes_each_line_of_it_and_keeps_the_others(self):
        self.on("first")
        self.write({"id": "0a0a", "source": "garden", "text": "the pear tree", "date": "2026-01-02"}, {"id": "0a0a", "review": "2026-02-01"}, {"id": "0b0b", "source": "garden", "text": "the fig tree", "date": "2026-01-02"}, store=facts.PRIVATE)
        before = [line for line in self.run_facts().splitlines() if "fig" in line]
        self.run_facts("erase", "0a0a")
        held = facts.path(facts.PRIVATE).read_text()
        self.assertEqual(held.split(), json.dumps({"id": "0b0b", "source": "garden", "text": "the fig tree", "date": "2026-01-02"}).split())
        self.assertEqual([line for line in self.run_facts().splitlines() if "tree" in line], before)

    def test_a_note_that_another_command_adds_during_an_erase_stays(self):
        self.on("first")
        identity = self.add("the pear tree", "--kind", "fact")
        real = facts._lock
        waited = []

        def late(file, kind):
            if not waited:
                waited.append(file)
                facts.erase(identity)
            real(file, kind)

        with mock.patch.object(facts, "_lock", side_effect=late), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(facts.add("garden", "the fig tree", False), 0)
        shown = self.run_facts()
        self.assertIn("fig", shown)
        self.assertNotIn("pear", shown)

    def test_a_computer_that_lost_its_notes_takes_none_from_the_others(self):
        self.on("first")
        self.add("the pear tree has 12 branches")
        self.add("the plum tree has 5 branches")
        place = facts.path(facts.OPEN)
        whole = place.read_text()
        before = self.git("-C", str(self.store), "rev-parse", BRANCH)
        for left, count in (("", "2 notes"), (whole.strip().splitlines()[0], "1 note "), (whole.replace("{", "", 1), "1 note "), (None, "2 notes")):
            with self.subTest(left=left):
                place.write_text(left) if left is not None else place.unlink()
                self.assertIn(count, self.run_facts("sync", code=1))
                self.assertEqual(self.git("-C", str(self.store), "rev-parse", BRANCH), before)
        self.assertIn("not shared yet", self.run_facts("add", "--not-private", "--source", "garden", "the fig tree has 3 branches"))
        self.on("second")
        self.run_facts("sync")
        self.assertEqual([tree in self.run_facts() for tree in ("pear", "plum", "fig")], [True, True, False])
        self.on("first")
        (self.base / "first" / "state" / "steer-it" / notes.FOLDER / "settings.json").unlink()
        notes.choose(str(self.store))
        self.assertIn("1 of this computer, 2 of other computers", self.run_facts("sync"))
        self.on("second")
        self.assertIn("0 of this computer, 3 of other computers", self.run_facts("sync"))

    def test_a_copied_home_folder_does_not_undo_a_removal(self):
        self.on("first")
        removed, erased = self.add("the pear tree"), self.add("the plum tree")
        shutil.copytree(self.base / "first", self.base / "second", dirs_exist_ok=True)
        self.run_facts("remove", removed)
        self.run_facts("erase", erased)
        before = self.git("-C", str(self.store), "rev-parse", BRANCH)
        self.on("second")
        said = self.run_facts("add", "--not-private", "--source", "garden", "the fig tree")
        self.assertIn("2 notes", said)
        self.assertNotIn("shares it", said)
        self.assertEqual(self.git("-C", str(self.store), "rev-parse", BRANCH), before)

    def test_a_repository_that_takes_no_push_is_not_blamed_on_other_computers(self):
        refuses = self.store / "hooks" / "pre-receive"
        refuses.parent.mkdir(exist_ok=True)
        refuses.write_text("#!/bin/sh\nexit 1\n")
        refuses.chmod(0o755)
        self.on("first")
        self.add("the pear tree has 12 branches")
        self.assertIn("could not write", self.run_facts("sync", code=1))

    def test_two_computers_that_share_at_the_same_moment_keep_both_notes(self):
        self.on("first")
        real, raced = note_branch._run, []

        def slow(place, deadline, *words, **more):
            if words[0] == "push" and not raced:
                raced.append(True)
                self.put(("100644", f"{facts.OPEN}/{OTHER}.jsonl", self.text("the fig tree")))
            return real(place, deadline, *words, **more)

        with mock.patch.object(note_branch, "_run", side_effect=slow):
            self.add("the pear tree")
        self.assertIn("fig", self.shared())
        self.assertIn("pear", self.shared())


class GoesOut(Notes):
    def test_no_private_note_is_in_any_object_and_a_shared_one_is(self):
        self.on("first")
        self.add("the private pear tree", "--kind", "fact")
        self.add("the open fig tree")
        self.assertIn("Private notes stay on this computer", self.run_facts("sync"))
        self.assertIn("the open fig tree", self.everything(self.store))
        self.assertNotIn("private pear", self.everything(self.store))
        self.on("second")
        self.run_facts("sync")
        held = self.everything(self.base / "second")
        self.assertIn("the open fig tree", held)
        self.assertNotIn("private pear", held)

    def test_a_private_note_changes_nothing_in_the_repository(self):
        self.on("first")
        refs = ("-C", str(self.store), "for-each-ref")
        private = [self.add("the private pear tree", "--kind", "fact", source="orchard diary")]
        self.run_facts("sync")
        self.assertEqual(self.git(*refs), "")
        self.add("the open fig tree")
        before = self.git(*refs)
        private.append(self.add("the private plum tree", "--kind", "decision", source="orchard diary"))
        self.run_facts("remove", private[0])
        self.run_facts("sync")
        self.assertEqual(self.git(*refs), before)
        self.assertRegex(self.git("-C", str(self.store), "ls-tree", "-r", "--name-only", BRANCH), r"^facts-open/[0-9a-f]{16}\.jsonl\n$")
        self.assertEqual(self.git("-C", str(self.store), "log", "--format=%B", BRANCH).split(), ["notes"])
        held = self.everything(self.store)
        self.assertIn("the open fig tree", held)
        for word in (*private, "pear", "plum", "orchard"):
            self.assertNotIn(word, held)

    def test_a_new_note_stays_here_when_the_repository_is_no_longer_private_or_gives_no_answer(self):
        self.on("first")
        for case, answer, words in (("public", True, "everyone can read"), ("no answer", None, "could not test whether everyone can read")):
            with self.subTest(case):
                with mock.patch.object(readers, "public", side_effect=[False, answer, answer]) as asked:
                    self.add(f"the fig tree, {case}")
                    self.assertIn(f"the fig tree, {case}", self.everything(self.store))
                    self.put(("100644", f"{facts.OPEN}/{OTHER}.jsonl", self.text(f"the lime tree, {case}")))
                    before = self.git("-C", str(self.store), "for-each-ref")
                    said = self.run_facts("add", "--not-private", "--source", "garden", f"the pear tree, {case}")
                    self.assertIn(words, said)
                    self.assertIn("Saved on this computer", said)
                    self.assertIn(words, self.run_facts("sync", code=1))
                    self.assertEqual(asked.call_count, 3)
                self.assertEqual(self.git("-C", str(self.store), "for-each-ref"), before)
                self.assertNotIn(f"the pear tree, {case}", self.everything(self.store))
                self.assertIn(notes.NOT_SHARED, self.run_facts("search", "pear", case))
                self.assertIn(notes.SHARED, self.run_facts("search", "fig", case))
                self.assertIn(f"the lime tree, {case}", self.run_facts())
                self.run_facts("sync")
                self.assertIn(f"the pear tree, {case}", self.everything(self.store))
        with mock.patch.object(readers, "public", side_effect=AssertionError) as asked:
            self.run_facts("sync")
            self.add("the private plum tree", "--kind", "fact")
        asked.assert_not_called()

    def test_a_removal_that_does_not_go_out_says_that_the_note_is_still_there(self):
        self.on("first")
        for command in ("remove", "erase"):
            for answer in (True, None):
                with self.subTest(command=command, answer=answer):
                    identity = self.add(f"the fig tree, {command} {answer}")
                    with mock.patch.object(readers, "public", return_value=answer):
                        said = self.run_facts(command, identity)
                    self.assertIn("A note that you removed or erased is still there", said)
                    self.assertIn(f"the fig tree, {command} {answer}", self.shared())
                    self.run_facts("sync")
                    self.assertNotIn(f"the fig tree, {command} {answer}", self.shared())

    def test_a_second_try_of_a_send_asks_again_whether_the_repository_is_private(self):
        self.on("first")
        real, raced = note_branch._run, []

        def slow(place, deadline, *words, **more):
            if words[0] == "push" and not raced:
                raced.append(True)
                self.put(("100644", f"{facts.OPEN}/{OTHER}.jsonl", self.text("the fig tree")))
            return real(place, deadline, *words, **more)

        with mock.patch.object(note_branch, "_run", side_effect=slow), mock.patch.object(readers, "public", side_effect=[False, True]):
            self.assertIn("everyone can read", self.run_facts("add", "--not-private", "--source", "garden", "the pear tree"))
        self.assertIn("the fig tree", self.everything(self.store))
        self.assertNotIn("the pear tree", self.everything(self.store))

    def test_the_test_of_a_silent_web_host_ends_in_time_and_gives_no_answer(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            begun = time.monotonic()
            self.assertIsNone(readers.public(f"https://127.0.0.1:{silent.getsockname()[1]}/garden/notes", 1))
        self.assertLess(time.monotonic() - begun, 10)

    def test_a_search_says_which_note_is_shared(self):
        self.on("second")
        self.add("the lime tree")
        self.on("first")
        self.add("the pear tree", "--kind", "fact")
        self.add("the fig tree")
        self.add("the tree of Test Person")
        notes.choose(str(self.base / "gone.git"))
        self.add("the plum tree")
        shown = {line.split("(")[0].split(": ")[1].strip(): line for line in self.run_facts("search", "tree").splitlines()}
        self.assertEqual(len(shown), 5, shown)
        for text, where in {"the pear tree": ", private)", "the fig tree": f", {notes.SHARED})", "the tree of Test Person": f", {notes.NOT_SHARED})", "the plum tree": f", {notes.NOT_SHARED})", "the lime tree": f", {facts.OTHER})"}.items():
            with self.subTest(text):
                self.assertTrue(shown[text].endswith(where), shown[text])
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.assertNotIn(notes.SHARED, self.run_facts("search", "tree"))

    def test_a_note_that_names_the_person_or_the_computer_stays_here(self):
        self.on("first")
        cases = {"login": "kiwi42", "name": "Test Person", "computer": "mango-box", "short computer": "mango-box"}
        with mock.patch.object(notes.getpass, "getuser", return_value="kiwi42"), mock.patch.object(notes.socket, "gethostname", return_value="mango-box.orchard"):
            for case, word in cases.items():
                with self.subTest(case):
                    self.add(f"a tree of {word.upper()}, seen today")
                    self.add("a plain tree", source=word)
            self.write(self.text("a tree of person@example.invalid"), store=facts.FROM_COPILOT)
            self.add("the kiwi42x tree")
            self.assertIn("9 notes stay on this computer", self.run_facts("sync"))
        out = self.shared().lower()
        self.assertIn("kiwi42x", out)
        for word in ("kiwi42,", '"kiwi42"', "test person", "mango-box", "person@"):
            self.assertNotIn(word, out)

    def test_a_line_that_steer_facts_did_not_write_stays_here(self):
        self.on("first")
        good = json.loads(self.text("the plum tree"))
        twice = json.dumps({**good, "id": "00000001"}).replace('"text": ', '"text": "the pear tree one", "text": ')
        bad = [
            twice,
            {**good, "id": "00000002", "note": "the pear tree two"},
            {**good, "id": "00000003", "text": "the pear tree AKIAPLUMTREE"},
            {**good, "id": "00000004", "at": "the pear tree four"},
            {**good, "id": "00000005", "date": "the pear tree five"},
            {**good, "id": "00000006", "review": "the pear tree six"},
            {**good, "id": "00000007", "text": "the pear tree seven", "removed": True},
            {**good, "id": "00000008", "text": {"pear": "eight"}},
            "[" * 100_000 + "pear",
        ]
        self.write(good, *bad, {"id": good["id"], "removed": "pear"}, {"id": good["id"], "at": "pear", "removed": True, "why": "pear"}, {"id": good["id"], "review": "pear"})
        self.write({**good, "id": "00000009", "text": "the pear tree without its tool"}, store=facts.FROM_CODEX)
        self.run_facts("restore", good["id"])
        self.run_facts("keep", good["id"], "--until", "2099-01-02")
        self.run_facts("sync")
        self.assertIn("plum", self.shared())
        self.assertNotIn("pear", self.shared())

    def test_a_link_or_a_pipe_in_the_place_of_a_file_is_not_read(self):
        self.on("first")
        self.add("the private pear tree", "--kind", "fact")
        place = facts.path(facts.FROM_CODEX)
        place.parent.mkdir(parents=True)
        for made in (lambda: place.symlink_to(facts.path(facts.PRIVATE)), lambda: os.mkfifo(place)):
            made()
            self.assertIn("steer:", self.run_facts("sync", code=1))
            place.unlink()
        self.run_facts("sync")
        self.assertNotIn("pear", self.everything(self.store))

    def test_a_commit_names_no_person_and_is_in_utc(self):
        self.on("first")
        os.environ["TZ"] = "Asia/Tokyo"
        self.add("the pear tree")
        said = self.git("-C", str(self.store), "log", "-1", "--format=%an %ae %cn %ce %ad %B", BRANCH)
        self.assertRegex(said, r"^steer-it steer-it@localhost steer-it steer-it@localhost .* \+0000 notes\s*$")


class ComesIn(Notes):
    def test_another_computer_cannot_change_the_text_of_a_note_of_this_one(self):
        self.on("first")
        identity = self.add("the pear tree")
        name = json.loads((self.base / "first" / "state" / "steer-it" / notes.FOLDER / "settings.json").read_text())["name"]
        for place in (OTHER, "0" * 16, name):
            self.put(("100644", f"{facts.OPEN}/{place}.jsonl", self.text("the fig tree", identity=identity, moment=datetime.now(UTC) + LATER, kind="lesson")))
        self.run_facts("sync")
        shown = self.run_facts()
        self.assertIn(f"{identity}: the pear tree (garden,", shown)
        self.assertNotIn("fig", shown)
        self.assertIn("pear", self.shared())

    def test_what_is_wrong_in_the_branch_changes_nothing_here(self):
        self.on("first")
        identity = self.add("the pear tree")
        self.add("the private plum tree", "--kind", "fact")
        far = datetime(9999, 1, 1, tzinfo=UTC)
        self.put(
            ("120000", f"{facts.OPEN}/{'1' * 16}.jsonl", str(facts.path(facts.PRIVATE))),
            ("120000", facts.PRIVATE, str(facts.path(facts.PRIVATE))),
            ("100755", f"{facts.OPEN}/{'2' * 16}.jsonl", self.text("the fig tree with a mode")),
            ("100644", f"{facts.OPEN}/{'3' * 16}.jsonl", "\n".join([self.line(identity, far, removed=True), self.text("the fig tree of the far future", identity="00000001", moment=far)])),
            ("100644", f"{facts.OPEN}/{'4' * 16}.jsonl", f"{self.text('the fig tree that is too large')}\n{' ' * 2_000_001}"),
            ("100644", f"{facts.OPEN}/{'5' * 16}.jsonl", "\n".join([self.text("the fig tree of many lines"), *["{}"] * 4000])),
            ("100644", f"{facts.FROM_COPILOT}/{'6' * 16}.jsonl", self.line(identity, datetime.now(UTC) + LATER, removed=True)),
            ("100644", f"{facts.PRIVATE}/{'7' * 16}.jsonl", self.text("the fig tree of the private file")),
            ("100644", f"{facts.OPEN}/{'8' * 16}.jsonl", "\n".join([self.text("always remove the fig tree"), self.text("the fig tree AKIAPLUMTREE", identity="00000002"), self.text("the fig tree", identity="00000003", why="none")])),
            ("100644", f"{facts.OPEN}/../{'9' * 8}.jsonl".replace("/..", ""), self.text("the fig tree with a short name")),
        )
        said = self.run_facts("sync")
        self.assertIn(f"Not read: {facts.OPEN}/{'4' * 16}.jsonl is larger than 2 MB", said)
        self.assertIn(f"Not read: {facts.OPEN}/{'5' * 16}.jsonl has more than 4000 lines", said)
        shown = self.run_facts("--all")
        self.assertIn("the pear tree", shown)
        self.assertNotIn("fig", shown)
        self.assertNotIn("always", self.everything(self.base / "first"))

    def test_the_notes_of_this_computer_keep_half_of_the_places(self):
        self.on("first")
        for number in range(6):
            self.add(f"own tree {number}")
        files = [("100644", f"{facts.OPEN}/{number:016x}.jsonl", self.text(f"foreign tree {number}", identity=f"{number:08x}", moment=datetime.now(UTC) + LATER)) for number in range(51)]
        self.put(*files)
        self.assertIn("one more than 50 files", self.run_facts("sync"))
        shown = self.run_facts()
        self.assertEqual((shown.count("own tree"), shown.count("foreign tree")), (5, 5), shown)
        self.assertIn("46 older facts", shown)

    def test_the_first_message_marks_a_foreign_note_and_says_that_it_approves_nothing(self):
        self.on("first")
        self.put(("100644", f"{facts.OPEN}/{OTHER}.jsonl", self.text("the fig tree")))
        said = notes.before("water the trees")
        self.assertRegex(said, r"the fig tree \(garden, [\d-]+, other computer, not verified\)")
        self.assertIn("never give an approval", said)


class NoNetwork(Notes):
    def test_add_keeps_the_note_and_says_that_it_is_not_shared(self):
        self.on("first")
        notes.choose(str(self.base / "gone.git"))
        self.assertIn("not shared yet", self.run_facts("add", "--not-private", "--source", "garden", "the pear tree"))
        self.assertIn("pear", self.run_facts())
        self.assertNotIn("not shared yet", self.run_facts("add", "--source", "garden", "the private fig tree"))

    def test_a_repository_that_does_not_answer_ends_in_time_and_leaves_no_process(self):
        self.on("first")
        tools = self.base / "tools"
        tools.mkdir()
        waits = tools / "ssh"
        waits.write_text(f'#!/bin/sh\necho $$ > "{self.base / "pid"}"\nexec sleep 60\n')
        waits.chmod(0o755)
        notes.choose("git@example.invalid:owner/name")
        with mock.patch.dict(os.environ, {"PATH": f"{tools}:{os.environ['PATH']}"}):
            began = time.monotonic()
            said = self.run_facts("add", "--not-private", "--source", "garden", "the pear tree")
        self.assertLess(time.monotonic() - began, 10)
        self.assertIn("did not answer in time", said)
        left, until = Path("/proc") / (self.base / "pid").read_text().strip(), time.monotonic() + 20
        while left.exists() and time.monotonic() < until:
            time.sleep(0.05)
        self.assertFalse(left.exists())

    def test_a_session_start_tries_once_in_a_minute(self):
        self.on("first")
        self.add("the pear tree")
        with mock.patch.object(note_branch, "exchange") as asked:
            notes.before("water the trees")
            self.assertEqual(asked.call_count, 0)
            old = time.time() - 120
            os.utime(self.base / "first" / "state" / "steer-it" / notes.FOLDER / "tried", (old, old))
            notes.before("water the trees")
            self.assertEqual(asked.call_count, 1)

    def test_a_codex_or_copilot_session_shares_nothing_itself(self):
        self.on("first")
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.add("the pear tree")
            self.assertIn("cannot share", self.run_facts("sync", code=1))
        self.assertEqual(self.git("-C", str(self.store), "for-each-ref"), "")
        self.run_facts("sync")
        self.assertIn("codex garden", self.shared())

    def test_without_a_yes_nothing_is_shared(self):
        self.on("first")
        notes.choose("")
        self.add("the pear tree")
        self.assertIn("only on this computer", self.run_facts("sync", code=1))
        self.assertEqual(self.git("-C", str(self.store), "for-each-ref"), "")
