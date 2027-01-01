import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import facts, goals, lessons, memory, memory_index, memory_sources
from steer_it.memory_entries import ENTRIES
from steer_it.memory_index import CODE
from steer_it.memory_sources import COMMITS, GOALS, LESSONS, NOTES, RECORDS, Item, NotThere, Passage
from steer_it.session import SourceError
from tests.test_memory_entries import OWN_GIT

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", *facts.CODEX_OR_COPILOT)
LESSON = {"event": "add", "id": "0a1b2c3d", "time": "2026-12-01T10:00:00+00:00", "member": "plum", "what": "prune the orchard late", "requirement": "wait for frost", "enforcement": "a calendar", "record": "pear-1", "scope": "local"}


def item(name, *texts, source=RECORDS, title="", **more):
    return Item(source, name, tuple(Passage("comment", "2026-12-01", "plum", text) for text in texts), title, more)


class Asked(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        (self.base / lessons.MARKER).write_text("")
        (self.base / lessons.LOG).write_text(json.dumps(LESSON) + "\n")
        kept = {name: value for name, value in os.environ.items() if name not in TOOLS}
        self.start(mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": str(self.base / "state"), lessons.ROOT_ENV: str(self.base)}, clear=True))
        self.entries, self.damaged = [], 0
        self.start(mock.patch.object(memory_sources, "tracker", return_value=self.base))
        self.read = self.start(mock.patch.object(memory_sources, "read_tracker", side_effect=lambda *_: {"age": 5, "damaged": self.damaged, "records": self.entries}))
        self.code = self.start(mock.patch.object(memory_index, "ask", return_value=memory_index.Answer([], 0, 0, 0, "")))
        self.start(mock.patch.object(memory_sources, "workspace_goals", return_value=([item("goal-1", "an orchard for all", source=GOALS)], 0)))

    def start(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def ask(self, *words, code=0, tool="CLAUDECODE", private=True, **options):
        printed = io.StringIO()
        with mock.patch.dict(os.environ, {tool: "1"} if tool else {}), contextlib.redirect_stdout(printed):
            self.assertEqual(memory.ask(list(words), private=private, **options), code)
        self.assertLessEqual(len(printed.getvalue().rstrip("\n")), memory.LONGEST)
        return json.loads(printed.getvalue())

    def note(self, text, not_private=False):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(facts.add("made-up", text, not_private), 0)

    def entry(self, name, *comments, **changes):
        said = [{"seq": number, "at": "2026-12-02", "writer": "fig", "text": text} for number, text in enumerate(comments, 2)]
        return {"id": name, "status": "open", "claimed": False, "dates": {"created": "2026-12-01", "closed": None}, "writer": "plum", "closer": "", "fields": {"title": f"Title of {name}"}, "comments": said} | changes


class WhatComesBack(Asked):
    def test_each_source_gives_a_hit_with_its_origin(self):
        self.note("the orchard has ten trees")
        self.entries = [self.entry("plum-1", "water the orchard")]
        with mock.patch.object(memory_sources, "commits", return_value=[item("abc1234", "orchard", source=COMMITS)]) as commits:
            answer = self.ask("orchard", file="trees.py")
        commits.assert_called_once_with("trees.py")
        self.assertEqual({hit["source"] for hit in answer["hits"]}, {NOTES, LESSONS, GOALS, RECORDS, COMMITS})
        for hit in answer["hits"]:
            with self.subTest(hit["source"]):
                self.assertTrue(all(hit[name] for name in ("source", "id", "date", "writer", "kind", "text")), hit)
        states = {hit["source"]: hit.get("state") for hit in answer["hits"]}
        self.assertEqual((states[LESSONS], states[RECORDS]), ("open", "open"))
        self.assertTrue(states[NOTES])

    def test_a_claimed_record_is_in_progress_and_a_closed_one_has_its_result(self):
        closed = self.entry("plum-2", "frost", status="closed", closer="fig", fields={"title": "Pick", "close_reason": "all picked", "close_resolution": "completed"})
        self.entries = [self.entry("plum-1", "frost", claimed=True), closed]
        found = {hit["id"]: hit for hit in self.ask("frost")["hits"] if hit["source"] == RECORDS}
        self.assertEqual((found["plum-1"]["state"], found["plum-2"]["state"], found["plum-2"]["result"]), ("in progress", "completed", "all picked"))

    def test_a_hidden_sign_is_printed_as_its_number_and_the_text_stays_the_same(self):
        text = "frost \x1b[2J \x9b2J \u202e \ud800 ü"
        self.entries = [self.entry("plum-1", text)]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            memory.ask(["2J", "\udce4"])
        self.assertTrue(all(sign == "\n" or sign.isprintable() for sign in printed.getvalue()))
        self.assertIn("ü", printed.getvalue())
        self.assertEqual(json.loads(printed.getvalue())["hits"][0]["text"], text)

    def test_without_a_file_no_commit_is_searched(self):
        with mock.patch.object(memory_sources, "commits", side_effect=AssertionError("asked Git")):
            self.assertNotIn(COMMITS, self.ask("orchard")["searched"])

    def test_other_projects_are_read_only_when_asked(self):
        self.ask("orchard")
        self.ask("orchard", all_projects=True)
        self.assertEqual([call.args[1] for call in self.read.call_args_list], [False, True])

    def test_a_removed_note_is_counted_and_never_printed(self):
        self.note("a zeppelin over the orchard")
        [identity] = facts._facts([facts.PRIVATE])
        with contextlib.redirect_stdout(io.StringIO()):
            facts.remove(identity)
        answer = self.ask("zeppelin")
        self.assertEqual(answer["removed_notes"], 1)
        self.assertNotIn("a zeppelin over the orchard", json.dumps(answer))


class WhoMaySee(Asked):
    def setUp(self):
        super().setUp()
        self.note("a private orchard")
        self.note("an open orchard", not_private=True)

    def seen(self, answer):
        return [hit["text"] for hit in answer["hits"] if hit["source"] in (NOTES, LESSONS)]

    def test_codex_and_copilot_never_get_private_text(self):
        for tool in facts.CODEX_OR_COPILOT:
            for more in ({}, {"CLAUDECODE": "1"}):
                with self.subTest(tool, more=more), mock.patch.dict(os.environ, more):
                    answer = self.ask("orchard", tool=tool, all_projects=True)
                    self.assertEqual(self.seen(answer), ["an open orchard"])
                    self.assertEqual(set(answer["left_out"]), {"private notes", LESSONS, GOALS, "records of other projects"})
                    self.assertNotIn(GOALS, answer["searched"])
                    self.assertFalse(self.read.call_args.args[1])

    def test_every_other_tool_gets_private_text_only_when_it_says_so(self):
        for tool in (None, "CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
            with self.subTest(tool):
                answer = self.ask("orchard", tool=tool, private=False)
                self.assertEqual(self.seen(answer), ["an open orchard"])
                self.assertEqual(set(answer["left_out"]), {"private notes", LESSONS})
                self.assertIn("--private", answer["left_out"][LESSONS])
                answer = self.ask("orchard", tool=tool)
                self.assertEqual(len(self.seen(answer)), 3)
                self.assertNotIn("left_out", answer)

    def test_each_private_hit_says_that_it_is_no_project_memory(self):
        marks = {hit["text"]: hit.get("private") for hit in self.ask("orchard")["hits"]}
        self.assertEqual({text for text, mark in marks.items() if mark == memory_sources.PERSONAL}, {"a private orchard", next(text for text in marks if text.startswith("what: prune"))})


class EveryProject(unittest.TestCase):
    CONFIG = 'vault = "https://made-up.invalid/{}"\nprefix = "{}"\n'
    VAULTS = {"own": ("garden",), "shared": ("plum", "fig", "stranger"), "kiwi": ("kiwi",)}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "garden"
        self.closed = set()
        kept = {name: value for name, value in os.environ.items() if name not in TOOLS}
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name}, clear=True),
            mock.patch.object(memory_sources, "read_tracker", side_effect=self.stored),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for name, vault in (("", "own"), ("plum", "shared"), ("fig", "shared.git/"), ("kiwi", "")):
            place = self.root / name
            (place / ".git").mkdir(parents=True)
            if vault:
                (place / ".basicly-tracker.toml").write_text(self.CONFIG.format(vault, name or "garden"))
            else:
                (place / ".basicly" / "ledger").mkdir(parents=True)
        (self.root / "pot" / "soil").mkdir(parents=True)
        (self.root / "docs").mkdir()
        (self.root / ".steer-it").mkdir()
        listed = "".join(f'[[project]]\npath = "{name}"\n' for name in ("plum", "fig", "kiwi", "pot", "not-here"))
        (self.root / ".steer-it" / "workspace.toml").write_text(f"version = 1\n{listed}")

    def stored(self, root, every=False):
        name = "garden" if root == self.root else root.name
        if name in self.closed:
            raise SourceError("a made-up reason")
        vault = next(held for held in self.VAULTS.values() if name in held)
        return {"age": len(vault), "damaged": 0, "records": [self.record(one) for one in (vault if every else (name,))]}

    def record(self, name):
        return {"id": f"{name}-1", "status": "open", "claimed": False, "dates": {"created": "2026-12-01", "closed": None}, "writer": "", "closer": "", "fields": {"title": f"frost of {name}"}, "comments": []}

    def ask(self, *place, tool="CLAUDECODE", code=0, **options):
        printed = io.StringIO()
        with mock.patch.dict(os.environ, {tool: "1"}), contextlib.chdir(self.root.joinpath(*place)), contextlib.redirect_stdout(printed):
            self.assertEqual(memory.ask(["frost"], **options), code)
        answer = json.loads(printed.getvalue())
        self.assertEqual(answer.get("projects", []), sorted(hit["id"].removesuffix("-1") for hit in answer["hits"]))
        return answer

    def test_the_workspace_folder_asks_each_listed_project_once(self):
        for place in ((), ("docs",)):
            with self.subTest(place):
                answer = self.ask(*place)
                self.assertEqual(answer["projects"], ["fig", "garden", "kiwi", "plum"])
                self.assertEqual((answer["searched"][RECORDS], answer["tracker_read_seconds_ago"]), (4, 3))
        self.assertEqual(self.ask(all_projects=True)["projects"], ["fig", "garden", "kiwi", "plum", "stranger"])

    def test_a_project_folder_stays_with_its_project(self):
        self.assertEqual(self.ask("plum")["projects"], ["plum"])
        self.assertEqual(self.ask("kiwi")["projects"], ["kiwi"])
        self.assertEqual(self.ask("pot", "soil")["projects"], ["garden"])

    def test_the_option_in_a_project_folder_names_the_projects_that_it_does_not_reach(self):
        self.assertNotIn("records of projects with another tracker", self.ask("plum")["left_out"])
        answer = self.ask("plum", all_projects=True)
        self.assertEqual(answer["projects"], ["fig", "plum", "stranger"])
        self.assertIn("garden, kiwi", answer["left_out"]["records of projects with another tracker"])

    def test_one_closed_tracker_is_named_and_the_others_are_searched(self):
        self.closed = {"plum"}
        answer = self.ask()
        self.assertEqual(answer["projects"], ["garden", "kiwi"])
        self.assertEqual(answer["unreadable"], [{"source": RECORDS, "why": "plum, fig: a made-up reason"}])

    def test_codex_and_copilot_get_only_the_tracker_of_their_folder(self):
        for place in (self.root, self.root / "plum"):
            subprocess.run(["git", "init", "-q", str(place)], env=OWN_GIT, check=True, capture_output=True, timeout=60)
        for tool in facts.CODEX_OR_COPILOT:
            for place, own in (((), "garden"), (("plum",), "plum")):
                for every in (False, True):
                    with self.subTest(tool, place=place, every=every):
                        answer = self.ask(*place, tool=tool, all_projects=every)
                        self.assertEqual(answer["projects"], [own])
                        self.assertIn("records of other projects", answer["left_out"])
                        self.assertNotIn("kiwi", json.dumps(answer))

    def test_a_repository_that_git_cannot_read_gives_codex_no_answer(self):
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}), contextlib.chdir(self.root), contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(memory.ask(["frost"]), 1)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", "steer: Git cannot read this project, so the text cannot be checked\n"))

    def test_a_project_list_that_cannot_be_read_is_named(self):
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n[[project]]\n")
        answer = self.ask()
        self.assertEqual(answer["projects"], ["garden"])
        self.assertIn(RECORDS, [each["source"] for each in answer["unreadable"]])

    def test_a_folder_without_a_workspace_is_searched_alone(self):
        (self.root / ".steer-it" / "workspace.toml").unlink()
        for every, found in ((False, ["plum"]), (True, ["fig", "plum", "stranger"])):
            answer = self.ask("plum", all_projects=every)
            self.assertEqual((answer["projects"], answer.get("unreadable")), (found, None))

    def test_the_goals_come_only_from_the_workspace(self):
        with mock.patch.object(memory_sources, "workspace_goals", return_value=([], 0)) as goals_of:
            self.ask(all_projects=True)
        self.assertEqual([entry["id"] for entry in goals_of.call_args.args[0][self.root]["records"]], ["garden-1"])


class WhatCannotBeRead(Asked):
    def test_nothing_found_differs_from_a_source_that_cannot_be_read(self):
        self.assertEqual(self.ask("zeppelin")["answer"], memory.NOTHING)
        self.read.side_effect = SourceError("a made-up reason")
        answer = self.ask("zeppelin", code=1)
        self.assertEqual((answer["answer"], answer["unreadable"]), (memory.UNSURE, [{"source": RECORDS, "why": "a made-up reason"}]))
        self.assertEqual(self.ask("orchard")["answer"], memory.FOUND)

    def test_a_source_that_does_not_exist_is_no_failure(self):
        self.read.side_effect = NotThere("no tracker")
        answer = self.ask("zeppelin")
        self.assertEqual((answer["answer"], answer["not_there"]), (memory.NOTHING, {RECORDS: "no tracker"}))

    def test_a_damaged_lessons_file_is_named(self):
        for damaged in ("{half", '{"event": "add"}', "[1]"):
            with self.subTest(damaged):
                (self.base / lessons.LOG).write_text(damaged)
                self.assertEqual([each["source"] for each in self.ask("zeppelin", code=1)["unreadable"]], [LESSONS])

    def test_damaged_lines_of_the_tracker_are_counted_and_the_rest_is_found(self):
        self.damaged = 2
        self.entries = [self.entry("plum-1", "water the frost")]
        answer = self.ask("zeppelin", code=1)
        self.assertEqual((answer["answer"], [each["source"] for each in answer["unreadable"]]), (memory.UNSURE, [RECORDS]))
        self.assertIn("left out: 2", answer["unreadable"][0]["why"])
        answer = self.ask("frost")
        self.assertEqual((answer["hits"][0]["id"], len(answer["unreadable"])), ("plum-1", 1))

    def test_a_damaged_line_of_the_notes_is_named_and_the_others_are_found(self):
        self.note("ten zebras in the orchard")
        with facts.path(facts.PRIVATE).open("a") as file:
            file.write('\n{"id": "half')
        self.assertEqual([each["source"] for each in self.ask("zeppelin", code=1)["unreadable"]], [NOTES])
        self.assertEqual(self.ask("zebras")["hits"][0]["text"], "ten zebras in the orchard")

    def test_a_notes_file_that_cannot_be_opened_is_named_without_its_folder(self):
        place = facts.path(facts.PRIVATE)
        place.parent.mkdir(parents=True)
        place.symlink_to(place)
        [failed] = self.ask("zeppelin", code=1)["unreadable"]
        self.assertEqual(failed["source"], NOTES)
        self.assertNotIn(str(self.base), failed["why"])

    def test_words_without_a_letter_are_refused(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(memory.ask(["?", "--"]), 1)
            self.assertEqual(memory.ask(["tree" * 200]), 1)
        self.assertIn("a word with a letter", said.getvalue())


class StoredGoals(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name, value in (("workspace", self.root), ("holds", True)):
            patch = mock.patch.object(memory_sources.resolver if name == "workspace" else memory_sources.reach, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def goals(self, *texts, damaged=0):
        said = [{"seq": number, "at": f"2026-12-0{number}T10:00:00Z", "writer": "person:plum", "text": text} for number, text in enumerate(texts, 1)]
        return memory_sources.workspace_goals({self.root: {"damaged": damaged, "records": [{"id": "acme-1", "fields": {"labels": [goals.LABEL]}, "comments": said}]}})

    def test_a_stored_goal_is_an_item_with_its_state_and_next_step(self):
        event = goals.checked(goals.Event(action=goals.STARTS, goal=goals.new_goal(), title="Orchard", text="ten trees give fruit", next="plant one", since="2026-12-01", id=goals.new_yes(), project="acme"))
        [[found], unreadable] = self.goals(goals.note(event))
        self.assertEqual((found.id, found.title, found.more["state"], found.more["project"], unreadable), (event.goal, "Orchard", goals.RUNNING, "acme", 0))
        self.assertEqual(found.passages[0].text, "ten trees give fruit\nnext: plant one")

    def test_no_goal_is_said_and_a_damaged_one_is_counted(self):
        with self.assertRaisesRegex(NotThere, "no goal is stored"):
            self.goals()
        self.assertEqual(self.goals(f"{goals.MARK}broken"), ([], 1))
        self.assertEqual(self.goals(damaged=2), ([], 2))

    def test_a_goal_record_is_no_hit_of_the_records(self):
        self.assertEqual(memory_sources.records([{"id": "acme-1", "fields": {"labels": [goals.LABEL]}}]), [])


class Order(unittest.TestCase):
    def ranked(self, items, *words):
        return [hit.item.id for hit in memory._ranked(items, memory._wanted(list(words)))]

    def test_trees_finds_tree_and_all_words_come_first(self):
        some = item("some", "trees trees trees trees")
        everything = item("all", "one tree", "far away stands a pump")
        self.assertEqual(self.ranked([some, everything, item("none", "a lake")], "trees", "pump"), ["all", "some"])

    def test_all_words_in_one_text_come_before_words_in_many_texts(self):
        spread = item("spread", "pump pump pump", "tree tree tree")
        self.assertEqual(self.ranked([spread, item("close", "a tree far behind the old pump house of the village")], "tree", "pump"), ["close", "spread"])

    def test_the_record_of_a_commit_comes_first(self):
        commit = item("abc1234", "a pump", source=COMMITS, record="plum-2")
        self.assertEqual(self.ranked([item("plum-1", "pump pump"), item("plum-2", "the pump and many other words"), commit], "pump")[0], "plum-2")

    def test_search_signs_are_only_text(self):
        for words in (['a"b'], ["NEAR(tree"], ["title:tree"], ["tree*"], ["-tree"], ["AND"], ["tree' OR 1=1"]):
            with self.subTest(words):
                self.ranked([item("one", "a tree")], *words)

    def test_small_words_do_not_count_unless_they_stand_alone(self):
        self.assertEqual(memory._wanted(["why is the tree"]), ["tree"])
        self.assertEqual(memory._wanted(["why"]), ["why"])


class Size(Asked):
    def test_at_most_ten_whole_hits_and_most_lowers_the_number(self):
        self.entries = [self.entry(f"plum-{number}", "frost") for number in range(30)]
        self.assertEqual(len(self.ask("frost")["hits"]), memory.MOST)
        self.assertEqual(len(self.ask("frost", most=3)["hits"]), 3)
        self.assertEqual(self.ask("frost")["matches"], 31)

    def test_a_long_answer_is_cut_between_hits(self):
        text = "frost " + "ü" * 590
        self.entries = [self.entry(f"plum-{number}", text, fields={"title": "t" * 900}) for number in range(12)]
        answer = self.ask("frost")
        records = [hit for hit in answer["hits"] if hit["source"] == RECORDS]
        self.assertTrue(records)
        self.assertEqual({hit["text"] for hit in records}, {text})
        self.assertEqual(len(answer["hits"]) + len(answer["no_room_for"]), memory.MOST)


class RealTracker(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.place = self.base / "acme"
        self.environment = {"PATH": f"{Path(shutil.which('git')).parent}", "HOME": str(self.base), "XDG_STATE_HOME": str(self.base / "state"), "PYTHONPATH": str(ROOT / "src"), "CLAUDE_CONFIG_DIR": str(self.base), "CLAUDE_CODE_SESSION_ID": "0a1b2c3d-made-up"}

    def steer(self, *words, cwd=None):
        done = subprocess.run([sys.executable, "-B", "-m", "steer_it", *words], cwd=cwd or self.place, env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def files(self):
        return {path: path.stat().st_mtime_ns for path in self.base.rglob("*")}

    def test_records_and_commits_are_found_and_only_the_code_index_changes(self):
        self.steer("workspace", "init", "acme", cwd=self.base)
        started = json.loads(self.steer("ledger", "start", "--title", "Fix the pay button", "--why", "Two clicks make two charges.", "--check", "One charge."))["record"]
        self.steer("ledger", "comment", started, "--text", "The clicks come from a slow page.")
        for words in (["init", "-q"], ["add", "-A"], ["-c", "maintenance.auto=false", "-c", "user.name=made-up", "-c", "user.email=made-up@example.invalid", "commit", "-q", "-m", f"fix: count clicks once ({started})"]):
            subprocess.run(["git", *words], cwd=self.place, env=self.environment, check=True, capture_output=True, timeout=60)
        file = next(path for path in (self.place / ".basicly" / "ledger").rglob("*.jsonl"))
        before = self.files()
        answer = json.loads(self.steer("memory", "ask", "slow", "clicks", "--file", str(file.relative_to(self.place))))
        after = self.files()
        self.assertEqual({path for path in {*before, *after} if before.get(path) != after.get(path) and not path.is_dir()}, {*self.base.glob("state/steer-it/memory/acme-*/code.*")})
        self.assertEqual({path for path in before if before[path] != after.get(path)} - {self.base / "state", self.base / "state" / "steer-it"}, set())
        first, commit = answer["hits"][0], next(hit for hit in answer["hits"] if hit["source"] == COMMITS)
        self.assertEqual((first["id"], first["kind"], first["state"], first["title"]), (started, "comment", "in progress", "Fix the pay button"))
        self.assertEqual((commit["record"], commit["writer"]), (started, "made-up"))
        self.assertNotIn("unreadable", answer)
        self.assertEqual(commit["text"], commit["title"])
        for log in (self.place / ".basicly" / "ledger").rglob("*.jsonl"):
            log.write_text("".join(line[: len(line) // 2] + "\n" if "slow page" in line else line for line in log.read_text().splitlines(keepends=True)))
        answer = json.loads(self.steer("memory", "ask", "pay"))
        self.assertEqual((answer["hits"][0]["id"], [each["source"] for each in answer["unreadable"]]), (started, [RECORDS, GOALS]))

    @unittest.skipIf(os.geteuid() == 0, "root opens every folder")
    def test_a_locked_project_is_named_and_hides_no_other_one(self):
        self.steer("workspace", "init", "acme", cwd=self.base)
        for name in ("plum", "kiwi"):
            subprocess.run(["git", "init", "-q", str(self.place / name)], env=self.environment, check=True, capture_output=True, timeout=60)
            self.steer("workspace", "add", name)
            (self.place / name / ".basicly" / "ledger").mkdir(parents=True)
        for place in (self.place, self.place / "plum", self.place / "kiwi"):
            self.steer("ledger", "start", "--title", f"Count the frost in {place.name}", "--why", "It is cold.", "--check", "A number.", cwd=place)
        for locked in (self.place / "kiwi" / ".basicly", self.place / "kiwi"):
            locked.chmod(0)
            self.addCleanup(locked.chmod, 0o700)
            with self.subTest(locked.name):
                answer = json.loads(self.steer("memory", "ask", "frost"))
                self.assertEqual(sorted(hit["title"] for hit in answer["hits"]), ["Count the frost in acme", "Count the frost in plum"])
                failed = {each["source"]: each["why"].partition(": ")[0] for each in answer["unreadable"]}
                self.assertEqual(failed, {RECORDS: "kiwi", **({ENTRIES: "kiwi", CODE: "kiwi"} if locked.name == "kiwi" else {})})
                inside = json.loads(self.steer("memory", "ask", "frost", cwd=self.place / "plum"))
                self.assertEqual(([hit["title"] for hit in inside["hits"]], inside.get("unreadable")), (["Count the frost in plum"], None))
            locked.chmod(0o700)


if __name__ == "__main__":
    unittest.main()
