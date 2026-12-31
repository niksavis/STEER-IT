import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import facts, memory, memory_door, memory_entries, memory_sources, resolver
from steer_it.caller import Caller
from steer_it.memory_door import MAIL, NAMES, RANDOM
from steer_it.memory_entries import ENTRIES
from steer_it.memory_sources import NotThere
from steer_it.session import state_folder

TOOLS = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", *facts.CODEX_OR_COPILOT)
OWN_GIT = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GUIDE = "We prune the pear tree after the frost because the wood is dry then. The lock stays open and we count twice."
PRIVATE = "we prune the pear tree, write to plum@orchard.se"
DOUBTFUL = "we prune the pear tree with Torvik Quillfeather"


def denied(name, word):
    return f"[[privacy.denied]]\nname = {json.dumps(name)}\ntoken = {json.dumps(word)}\n"


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        kept = {name: value for name, value in os.environ.items() if name not in TOOLS and not name.startswith("GIT_")}
        self.start(mock.patch.dict(os.environ, {**kept, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "XDG_STATE_HOME": str(self.base / "state")}, clear=True))
        self.start(mock.patch.object(memory_sources, "tracker", side_effect=NotThere("no tracker")))
        self.start(mock.patch.object(memory_door, "_computer", return_value=frozenset()))
        self.person = self.start(mock.patch("steer_it.caller.find", return_value=Caller()))
        self.top = self.project("orchard")
        before = Path.cwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.top)

    def start(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def git(self, *words):
        subprocess.run(["git", "-c", "user.name=Maren Lindqvist", "-c", "user.email=maren.l@orchard.se", *words], env=OWN_GIT, check=True, capture_output=True)

    def project(self, name):
        top = self.base / name
        top.mkdir()
        (top / "guide.md").write_text(GUIDE)
        for words in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", f"plant the {name}")):
            self.git("-C", str(top), *words)
        return top

    def run_it(self, action, *given, code=0, **named):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(action(*given, **named), code, err.getvalue())
        return (err if code else out).getvalue()

    def add(self, text, code=0, kind="decision", **named):
        said = self.run_it(memory_entries.add, kind, text, code=code, **named)
        return said if code else said.split()[0]

    def ask(self, *words, code=0, **named):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(memory.ask(list(words), **named), code)
        return json.loads(out.getvalue())

    def found(self, *words, **named):
        return {hit["id"]: hit for hit in self.ask(*words, **named)["hits"] if hit["source"] == ENTRIES}

    def on_disk(self):
        return "".join(path.read_bytes().decode(errors="replace") for path in state_folder().rglob("*") if path.is_file())

    def tracker(self, *identities):
        entries = [{"id": identity, "status": "open", "claimed": False, "dates": {"created": "2026-12-01", "closed": None}, "writer": "", "closer": "", "fields": {"title": "count"}, "comments": []} for identity in identities]
        self.start(mock.patch.object(memory_sources, "tracker", return_value=self.top))
        self.start(mock.patch.object(memory_sources, "read_tracker", return_value={"records": entries, "damaged": 0, "age": 1}))

    def as_a_person(self):
        self.person.return_value = Caller(person=True)


class ToTheProjectMemory(Store):
    def test_a_harmless_entry_is_found_with_its_origin(self):
        self.tracker("pear-1")
        identity = self.add("we prune after the frost", kind="reason", record="pear-1", file="guide.md")
        hit = self.found("prune")[identity]
        self.assertEqual((hit["kind"], hit["text"], hit["record"], hit["file"], hit["project"], hit["state"]), ("reason", "we prune after the frost", "pear-1", "guide.md", "orchard", memory_entries.IN_FORCE))
        self.assertTrue(hit["commit"] and hit["date"] and hit["writer"])

    def test_a_private_entry_is_refused_with_the_rule_and_nothing_reaches_the_disk(self):
        said = self.add(PRIVATE, code=1)
        self.assertIn(MAIL, said)
        self.assertNotIn("plum", said)
        self.assertEqual(self.on_disk(), "")

    def test_an_entry_replaces_an_older_one_and_both_stay(self):
        first = self.add("we prune before the frost")
        second = self.add("we prune after the frost", replaces=first)
        found = self.found("prune")
        self.assertEqual((found[first]["state"], found[first]["replaced_by"], found[second]["replaces"]), ("replaced", second, first))

    def test_wrong_details_are_refused(self):
        (self.top / "loose.md").write_text("x")
        for named in ({"record": "no record"}, {"file": "loose.md"}, {"file": "../orchard"}, {"file": "/etc/hostname"}, {"file": "*"}, {"replaces": "0a1b2c3d"}):
            with self.subTest(named):
                self.assertIn("nothing was written", self.add("we prune", code=1, **named))
        for text in ("", " 12 ", "prune " * 300):
            with self.subTest(text[:9]):
                self.assertIn("nothing was written", self.add(text, code=1))
        self.assertEqual(self.on_disk(), "")

    def test_a_denied_word_in_a_detail_is_refused(self):
        (self.top / memory_door.LOCAL).write_text(denied("friend", "torvik"))
        self.tracker("torvik-1")
        self.assertIn(memory_door.DENIED, self.add("we prune", code=1, record="torvik-1"))
        self.assertEqual(self.on_disk(), "")

    def test_a_record_that_the_tracker_does_not_hold_is_refused(self):
        self.assertIn("in the tracker", self.add("we prune", code=1, record="maren-lindqvist"))
        self.tracker("pear-1")
        said = self.add("we prune", code=1, record="maren-lindqvist")
        self.assertIn("in the tracker", said)
        self.assertNotIn("lindqvist", said)
        self.assertEqual(self.on_disk(), "")

    def test_a_signed_commit_brings_no_mail_address_into_the_memory(self):
        key = self.base / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True, capture_output=True)
        (self.base / "signers").write_text(f"plum@orchard.se {key.with_suffix('.pub').read_text()}")
        for name, value in (("gpg.format", "ssh"), ("user.signingkey", str(key)), ("gpg.ssh.allowedSignersFile", str(self.base / "signers")), ("log.showSignature", "true")):
            self.git("config", name, value)
        (self.top / "signed.md").write_text("x")
        self.git("add", "signed.md")
        self.git("commit", "-q", "-S", "-m", "count")
        shown = subprocess.run(["git", "log", "-1", "--format=%h"], env=OWN_GIT, capture_output=True, text=True, check=True)
        self.assertIn("plum@", shown.stdout + shown.stderr)
        identity = self.add("we prune", file="signed.md")
        self.assertRegex(self.found("prune")[identity]["commit"], r"\A[0-9a-f]{7,40}\Z")

    def test_a_file_that_is_in_no_commit_is_refused(self):
        (self.top / "staged.md").write_text("x")
        self.git("add", ".")
        self.assertIn("--file takes one file that is in a commit", self.add("we prune", code=1, file="staged.md"))

    def test_a_file_name_with_other_letters_keeps_its_name_and_its_commit(self):
        (self.top / "bäume.md").write_text("x")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "count")
        identity = self.add("we prune", file="bäume.md")
        hit = self.found("prune")[identity]
        self.assertEqual(hit["file"], "bäume.md")
        self.assertTrue(hit["commit"])

    def test_two_workspaces_around_a_project_do_not_stop_the_answer(self):
        identity = self.add("we prune after the frost")
        for folder in (self.base, self.top):
            (folder / resolver.FILE).parent.mkdir(exist_ok=True)
            (folder / resolver.FILE).write_text("")
            if folder == self.base:
                self.assertIn("goals: not checked, run steer memory check in the folder of the workspace", self.run_it(memory_entries.check))
        answer = self.ask("prune", all_projects=True)
        self.assertIn(identity, [hit["id"] for hit in answer["hits"]])
        self.assertIn(ENTRIES, [each["source"] for each in answer["unreadable"]])
        self.assertIn("goals: not checked, two STEER-IT workspaces", self.run_it(memory_entries.check))

    def test_a_merge_of_an_older_history_keeps_the_memory(self):
        identity = self.add("we prune after the frost")
        self.git("branch", "orchard")
        self.git("checkout", "-q", "--orphan", "older")
        self.git("commit", "-q", "-m", "plant long ago")
        self.git("checkout", "-q", "orchard")
        self.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "join", "older")
        self.assertIn(identity, self.found("prune"))

    def test_a_worktree_shares_the_memory_and_another_project_does_not(self):
        identity = self.add("we prune after the frost")
        self.git("worktree", "add", "-q", str(self.base / "lane"))
        os.chdir(self.base / "lane")
        self.assertIn(identity, self.found("prune"))
        os.chdir(self.project("meadow"))
        self.assertEqual(self.found("prune"), {})

    def test_the_git_variables_of_a_hook_lead_to_no_other_project(self):
        meadow = self.project("meadow")
        with mock.patch.dict(os.environ, {"GIT_DIR": str(meadow / ".git"), "GIT_WORK_TREE": str(meadow)}):
            self.assertIn("project orchard", self.run_it(memory_entries.add, "decision", "we prune after the frost"))

    def test_two_projects_with_one_name_do_not_share_a_memory(self):
        self.add("we prune after the frost")
        (self.base / "other").mkdir()
        other = self.project("other/orchard")
        (other / "guide.md").write_text(f"{GUIDE} Twice.")
        self.git("-C", str(other), "commit", "-q", "-a", "--amend", "-m", "plant another")
        os.chdir(other)
        self.assertEqual(self.found("prune"), {})

    def test_the_workspace_folder_reads_each_project_and_one_closed_folder_does_not_stop_it(self):
        identity = self.add("we prune after the frost")
        closed = self.project("closed")
        with mock.patch.object(memory_sources, "_workspace_folders", return_value=[closed, self.top, self.top]):
            closed.chmod(0)
            self.addCleanup(closed.chmod, 0o700)
            answer = self.ask("prune", all_projects=True)
        self.assertEqual([hit["id"] for hit in answer["hits"] if hit["source"] == ENTRIES], [identity])
        self.assertIn("closed: STEER-IT cannot open this folder", [each["why"] for each in answer["unreadable"]])

    def test_a_folder_without_git_has_no_project_memory(self):
        os.chdir(self.base)
        self.assertIn("Git repository", self.add("we prune", code=1))
        self.assertIn(ENTRIES, self.ask("prune")["not_there"])

    def test_codex_and_copilot_read_and_cannot_write(self):
        identity = self.add("we prune after the frost")
        self.add(DOUBTFUL)
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                self.assertEqual(self.add("we prune", code=1), f"steer: {memory_entries.CLOSED}\n")
                self.assertIn(memory_entries.CLOSED, self.run_it(memory_entries.remove, identity, code=1))
                answer = self.ask("prune")
                self.assertEqual([hit["id"] for hit in answer["hits"] if hit["source"] == ENTRIES], [identity])
                self.assertNotIn("waiting notes", answer["left_out"])
        self.assertIn(identity, self.found("prune"))


class TheWaitingNotes(Store):
    def test_a_doubtful_entry_waits_and_no_answer_shows_it(self):
        said = self.run_it(memory_entries.add, "decision", DOUBTFUL)
        self.assertIn(NAMES, said)
        for private in (False, True):
            printed = self.run_it(memory.ask, ["prune", "Torvik"], private=private)
            self.assertNotIn("Quillfeather", printed)
            self.assertIn("1. Only the person", json.loads(printed)["left_out"]["waiting notes"])

    def test_only_a_person_can_list_and_move_the_notes(self):
        identity = self.add(DOUBTFUL)
        for given in ((), (identity,)):
            said = self.run_it(memory_entries.release, *given, code=1)
            self.assertIn("1 notes wait", said)
            self.assertNotIn("Torvik", said)
        self.assertEqual(self.found("prune"), {})
        self.as_a_person()
        listed = self.run_it(memory_entries.release)
        self.assertTrue(identity in listed and DOUBTFUL in listed and NAMES in listed)
        self.run_it(memory_entries.release, identity)
        self.assertEqual(self.found("prune")[identity]["text"], DOUBTFUL)
        self.assertEqual(self.run_it(memory_entries.release), "No note waits\n")

    def test_a_note_that_the_check_refuses_now_cannot_be_released(self):
        identity = self.add(DOUBTFUL)
        (self.top / memory_door.LOCAL).write_text(denied("friend", "torvik"))
        self.as_a_person()
        self.assertIn(memory_door.DENIED, self.run_it(memory_entries.release, identity, code=1))
        self.assertEqual(self.found("prune"), {})
        self.assertIn(identity, self.run_it(memory_entries.release))

    def test_the_list_shows_no_control_sign_of_a_changed_file(self):
        self.add(DOUBTFUL)
        [held] = state_folder().glob("memory-waiting/*/facts.jsonl")
        held.write_text(held.read_text().replace("Torvik", "\\u001b[2J\\u202e"))
        self.as_a_person()
        listed = self.run_it(memory_entries.release)
        self.assertTrue(all(sign == "\n" or sign.isprintable() for sign in listed))


class OutOfTheMemory(Store):
    def test_a_note_that_is_removed_during_its_release_does_not_come_back(self):
        identity, judged = self.add(DOUBTFUL), memory_door.known
        self.as_a_person()

        def removed_first(top):
            self.run_it(memory_entries.remove, identity)
            return judged(top)

        with mock.patch.object(memory_door, "known", side_effect=removed_first):
            self.assertIn("no note with this id", self.run_it(memory_entries.release, identity, code=1))
        self.assertNotIn("prune", self.on_disk())

    def test_an_entry_that_is_removed_during_the_check_does_not_come_back(self):
        identity, refused = self.add("we prune after the frost"), memory_entries._refused
        (self.top / memory_door.LOCAL).write_text(denied("work", "after the frost"))

        def removed_first(entry, known):
            self.run_it(memory_entries.remove, identity)
            return refused(entry, known)

        with mock.patch.object(memory_entries, "_refused", side_effect=removed_first):
            self.assertNotIn(identity, self.run_it(memory_entries.check))
        self.assertNotIn("prune", self.on_disk())

    def test_a_denied_word_closes_an_entry_for_codex_and_copilot_too(self):
        self.add("we prune after the frost")
        (self.top / memory_door.LOCAL).write_text(denied("work", "after the frost"))
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                self.assertEqual(self.ask("prune", code=1)["hits"], [])

    def test_a_denied_entry_that_denies_nothing_stops_the_check(self):
        for text in ("[[privacy.denied]]\nname = 'x'\n", "[[privacy.denied]]\nname = 'x'\nword = 'y'\n", "[[privacy.deny]]\nname = 'x'\n", "[privacy]\ndenied = 'y'\n"):
            with self.subTest(text):
                (self.top / memory_door.LOCAL).write_text(text)
                self.assertIn("denies nothing", self.add("we prune", code=1))
        (self.top / memory_door.LOCAL).write_text("[other]\nname = 'x'\n")
        self.add("we prune")

    def test_a_damaged_note_is_named_by_the_check_and_can_be_removed(self):
        identity = self.add(DOUBTFUL)
        [held] = state_folder().glob("memory-waiting/*/facts.jsonl")
        held.write_text(held.read_text().rstrip()[:-1])
        self.assertIn("waiting notes: 1 damaged lines", self.run_it(memory_entries.check))
        self.run_it(memory_entries.remove, identity)
        self.assertNotIn("Torvik", self.on_disk())

    def test_a_removed_text_is_gone_from_the_disk(self):
        kept, gone, waits = self.add("we count twice"), self.add("we prune after the frost"), self.add(DOUBTFUL)
        for identity in (gone, waits):
            self.assertIn(identity, self.run_it(memory_entries.remove, identity))
            self.assertIn("no entry", self.run_it(memory_entries.remove, identity, code=1))
        self.assertTrue("prune" not in self.on_disk() and gone in self.on_disk())
        self.assertIn(kept, self.found("count"))

    def test_a_new_denied_word_closes_an_old_entry_at_once_and_the_check_takes_it_out(self):
        kept, old = self.add("we count twice"), self.add("we prune after the frost")
        (self.top / memory_door.LOCAL).write_text(denied("work", "after the frost"))
        answer = self.ask("prune", code=1)
        self.assertEqual(answer["hits"], [])
        self.assertIn(old, answer["unreadable"][0]["why"])
        said = self.run_it(memory_entries.check)
        self.assertIn(f"{ENTRIES} {old}: {memory_door.DENIED}", said)
        self.assertNotIn("frost", said)
        [entries] = state_folder().glob("memory/*/facts.jsonl")
        self.assertNotIn("frost", entries.read_text())
        self.assertIn(kept, self.found("count"))
        self.assertIn("1. Only", self.ask("prune")["left_out"]["waiting notes"])

    def test_the_check_names_the_records_and_commits_that_fail_and_not_the_value(self):
        self.git("commit", "-q", "--allow-empty", "-m", PRIVATE)
        self.git("commit", "-q", "--allow-empty", "-m", f"count {'0a1b2c3d' * 5}")
        entry = {"id": "pear-1", "status": "open", "claimed": False, "dates": {"created": "2026-12-01", "closed": None}, "writer": "", "closer": "", "fields": {"title": "count"}, "comments": [{"seq": 2, "at": "", "writer": "", "text": PRIVATE}]}
        with mock.patch.object(memory_sources, "tracker", return_value=self.top), mock.patch.object(memory_sources, "read_tracker", return_value={"records": [entry], "damaged": 0, "age": 1}):
            said = self.run_it(memory_entries.check)
        self.assertIn(f"records pear-1: {MAIL}", said)
        self.assertRegex(said, rf"commits [0-9a-f]+: {MAIL}")
        self.assertIn("1 commits hold a doubtful word", said)
        self.assertNotIn("plum@", said)
        self.assertEqual(judge_of("0a1b2c3d" * 5), (RANDOM,))

    def test_a_damaged_line_is_counted_and_the_others_are_read(self):
        identity = self.add("we prune after the frost")
        [held] = state_folder().glob("memory/*/facts.jsonl")
        lines = ["{", '{"id": 5}', '{"id": "0a1b2c3d", "text": 4}', '{"id": "0a1b2c3d", "kind": "decision", "text": "we prune", "date": "x", "replaces": []}']
        held.write_text(held.read_text() + "\n" + "\n".join(lines))
        answer = self.ask("prune")
        self.assertEqual([hit["id"] for hit in answer["hits"] if hit["source"] == ENTRIES], [identity])
        self.assertIn("left out: 4", answer["unreadable"][0]["why"])


def judge_of(text):
    return memory_door.judge(text, memory_door.Known()).doubts


if __name__ == "__main__":
    unittest.main()
