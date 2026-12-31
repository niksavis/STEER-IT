import contextlib
import fcntl
import io
import json
import os
import shutil
import sqlite3
import unittest
from unittest import mock

from steer_it import facts, memory, memory_code, memory_door, memory_entries, memory_index, memory_sources
from steer_it.memory_index import CODE
from steer_it.session import state_folder
from tests.test_memory_entries import DOUBTFUL, PRIVATE, Store, denied

PICK = '''import os


class Basket:
    size = 4

    def pick_plums(self):
        """Take each ripe plum from the tree."""
        return self.size


@staticmethod
def draw_ladder(steps):
    ladder = steps
    return ladder
'''


class Indexed(Store):
    def setUp(self):
        super().setUp()
        self.write("pick.py", PICK)
        self.git("-C", str(self.top), "commit", "-q", "-m", "pick")

    def write(self, name, text, top=None):
        place = (top or self.top) / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git("-C", str(top or self.top), "add", "-f", name)
        return place

    def code(self, *words, **named):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(memory.ask(list(words), code=True, **named), 0)
        self.said = err.getvalue()
        return json.loads(out.getvalue())

    def ids(self, *words):
        return [hit["id"] for hit in self.code(*words)["hits"]]

    @property
    def index(self):
        [found] = state_folder().glob("memory/*/code.sqlite")
        return found


class Places(Indexed):
    def test_a_function_and_a_class_come_with_file_and_lines(self):
        found = {hit["title"]: hit for hit in self.code("plums", "basket", "ladder")["hits"] if "title" in hit}
        self.assertEqual({name: (hit["id"], hit["kind"]) for name, hit in found.items()}, {"Basket": ("pick.py:4-9", "class"), "Basket.pick_plums": ("pick.py:7-9", "function"), "draw_ladder": ("pick.py:12-15", "function")})
        self.assertEqual(found["Basket.pick_plums"]["text"], '7:     def pick_plums(self):\n8:         """Take each ripe plum from the tree."""')
        self.assertIn("13: def draw_ladder(steps):", found["draw_ladder"]["text"])

    def test_the_words_of_a_question_find_other_forms_of_a_name(self):
        self.assertEqual(self.ids("where is the ladder drawn")[0], "pick.py:12-15")
        self.assertEqual(self.ids("who picked a plum")[0], "pick.py:7-9")

    def test_code_comes_before_its_test(self):
        self.write("tests/test_ladder.py", "def test_draw_ladder():\n    ladder = draw_ladder(3)\n    assert ladder\n")
        self.assertEqual(self.ids("draw", "ladder")[:2], ["pick.py:12-15", "tests/test_ladder.py:1-3"])

    def test_a_copy_of_a_file_takes_no_second_place(self):
        self.write("copies/pick.py", PICK)
        self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])

    def test_a_file_that_python_cannot_parse_is_read_as_text(self):
        self.write("broken.py", "def shake(:\n    acorns = 4\n")
        self.assertEqual(self.ids("acorns"), ["broken.py:1-2"])

    def test_the_answer_joins_code_and_entries(self):
        self.add("we draw the ladder at night")
        self.assertEqual({hit["source"] for hit in self.ask("draw", "ladder")["hits"]}, {CODE, "project memory"})

    def test_the_question_for_code_alone_reads_no_tracker_and_no_note(self):
        with mock.patch.object(memory_sources, "read_tracker", side_effect=AssertionError), mock.patch.object(memory_sources, "notes", side_effect=AssertionError):
            answer = self.code("ladder")
        self.assertEqual(list(answer["searched"]), [CODE])
        for wrong in ({"file": "pick.py"}, {"private": True}):
            with self.subTest(wrong):
                self.assertIn("--code", self.refused(**wrong))

    def refused(self, **named):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(memory.ask(["ladder"], code=True, **named), 1)
        return err.getvalue()

    def test_two_projects_are_not_mixed_unless_all_are_asked(self):
        other = self.project("vineyard")
        self.write("press.py", "def draw_wine():\n    return 1\n", other)
        self.assertEqual(self.ids("wine"), [])
        with mock.patch.object(memory_sources, "_workspace_folders", return_value=[self.top, other]):
            [hit] = self.code("wine", all_projects=True)["hits"]
        self.assertEqual((hit["id"], hit["project"]), ("press.py:1-2", "vineyard"))


class Changes(Indexed):
    def test_a_changed_a_new_and_a_deleted_file_are_in_the_next_answer(self):
        self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])
        self.write("pick.py", "\n" + PICK.replace("ladder", "bucket"))
        self.assertEqual((self.ids("ladder"), self.ids("bucket")), ([], ["pick.py:13-16"]))
        new = self.write("shed.py", "def paint_shed():\n    return 2\n")
        self.assertEqual(self.ids("shed"), ["shed.py:1-2"])
        new.unlink()
        self.assertEqual(self.ids("shed"), [])
        self.assertNotIn(b"paint", self.index.read_bytes())
        self.assertNotIn(b"ladder", self.index.read_bytes())

    def test_a_change_of_equal_size_and_time_is_seen(self):
        place = self.top / "pick.py"
        self.ids("ladder")
        seen = place.stat()
        place.write_text(PICK.replace("ladder", "bucket"))
        os.utime(place, ns=(seen.st_atime_ns, seen.st_mtime_ns))
        self.assertEqual((self.ids("ladder"), self.ids("bucket")), ([], ["pick.py:12-15"]))

    def test_an_unchanged_file_is_not_checked_again(self):
        self.ids("ladder")
        with mock.patch.object(memory_code, "check_all", side_effect=AssertionError):
            self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])

    def test_a_worktree_uses_the_checked_texts_and_keeps_its_own_changes(self):
        self.ids("ladder")
        lane = self.base / "lane"
        self.git("-C", str(self.top), "worktree", "add", "-q", str(lane))
        os.chdir(lane)
        with mock.patch.object(memory_code, "check_all", side_effect=AssertionError):
            self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])
        (lane / "pick.py").write_text("def climb():\n    return 1\n")
        self.assertEqual((self.ids("ladder"), self.ids("climb")), ([], ["pick.py:1-2"]))
        os.chdir(self.top)
        self.assertEqual((self.ids("ladder"), self.ids("climb")), (["pick.py:12-15"], []))
        self.assertNotIn(str(self.base).encode(), self.index.read_bytes())
        self.git("-C", str(self.top), "worktree", "remove", "--force", str(lane))
        self.ids("ladder")
        self.assertNotIn(b"climb", self.index.read_bytes())

    def test_a_left_out_line_is_judged_again_after_the_commit(self):
        self.write("crew.py", "helper = 'Torvik Quillfeather'\ncount = 3\n")
        judged = []
        real = memory_code.check_all
        with mock.patch.object(memory_code, "check_all", side_effect=lambda files, known: judged.append([path for path, _ in files]) or real(files, known)):
            self.ids("count")
            self.git("-C", str(self.top), "commit", "-q", "-m", "crew")
            self.ids("count")
            self.ids("count")
        self.assertEqual([sorted(paths) for paths in judged], [["crew.py", "guide.md", "pick.py"], ["crew.py"]])


class MadeAgain(Indexed):
    def setUp(self):
        super().setUp()
        self.entry = self.add("we prune after the frost")
        self.ids("ladder")
        [self.entries] = state_folder().glob("memory/*/facts.jsonl")
        self.before = self.entries.read_bytes()

    def is_whole(self):
        self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])
        self.assertEqual(self.entries.read_bytes(), self.before)
        self.assertIn(self.entry, self.found("prune"))

    def test_a_deleted_index_is_made_again_and_no_entry_is_lost(self):
        self.index.unlink()
        self.is_whole()

    def test_a_damaged_index_is_made_again_and_no_entry_is_lost(self):
        whole = self.index.read_bytes()
        middle = len(whole) // 2
        for damaged in (b"", b"no database", whole[:middle], whole[:5000] + b"\xff" * 9000 + whole[14000:], whole[:middle] + os.urandom(len(whole) - middle)):
            with self.subTest(size=len(damaged)):
                self.index.write_bytes(damaged)
                self.is_whole()

    def test_a_damage_that_only_the_search_meets_is_repaired(self):
        with contextlib.closing(sqlite3.connect(self.index)) as base:
            base.execute("DELETE FROM words_data")
            base.commit()
        self.is_whole()

    def test_an_index_of_other_rules_or_of_another_layout_is_made_again(self):
        for change in ("UPDATE made SET rules = 'old'", "UPDATE made SET own = 'old'", "PRAGMA user_version = 99"):
            with self.subTest(change):
                with contextlib.closing(sqlite3.connect(self.index)) as base:
                    base.execute("UPDATE piece SET first = 900")
                    base.execute(change)
                    base.commit()
                self.is_whole()

    def test_a_link_in_the_place_of_the_index_is_not_followed(self):
        target = self.base / "target"
        target.write_text("keep")
        self.index.unlink()
        (self.entries.parent / "code.sqlite").symlink_to(target)
        answer = self.asked_with_failure("ladder")
        self.assertIn("cannot be written", answer["unreadable"][0]["why"])
        self.assertEqual(target.read_text(), "keep")

    def asked_with_failure(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(memory.ask(list(words), code=True), 1)
        return json.loads(out.getvalue())

    def test_a_second_session_waits_and_then_answers_from_what_is_there(self):
        self.write("shed.py", "def paint_shed():\n    return 2\n")
        with open(self.index.with_name("code.lock")) as held, mock.patch.object(memory_index, "WAIT_SECONDS", 0):
            fcntl.flock(held, fcntl.LOCK_EX)
            answer = self.code("ladder")
            self.assertEqual(([hit["id"] for hit in answer["hits"]], answer["unreadable"][0]["why"]), (["pick.py:12-15"], f"orchard: {memory_index.IN_USE}"))
            self.index.unlink()
            self.assertEqual(self.asked_with_failure("ladder")["unreadable"][0]["why"], memory_index.IN_USE)
        self.is_whole()


class Private(Indexed):
    def nowhere(self, *texts):
        held = b"".join(place.read_bytes() for place in state_folder().rglob("*") if place.is_file()).lower()
        for text in texts:
            self.assertNotIn(text.lower().encode(), held)

    def test_a_refused_or_doubtful_line_is_left_out_and_counted(self):
        self.write("crew.py", "def crew():\n    owner = 'plum@orchard.se'\n    helper = 'Torvik Quillfeather'\n    return 5\n")
        self.write("crew.md", f"{PRIVATE}\n\n# Next\n\n{DOUBTFUL}\n")
        answer = self.code("crew", "owner", "helper", "Torvik", "plum@orchard.se")
        [hit] = [hit for hit in answer["hits"] if hit["id"].startswith("crew")]
        self.assertEqual((hit["id"], hit["text"]), ("crew.py:1-4", "1: def crew():"))
        self.assertTrue(answer["left_out"][CODE].startswith("5 lines"))
        self.nowhere("Quillfeather", "Torvik", "plum@orchard", "orchard.se")
        self.assertNotIn("Quillfeather", json.dumps(answer["hits"]) + self.said)

    def test_an_author_is_found_inside_a_name_of_the_code(self):
        self.write("own.py", "def marenLindqvist():\n    return 1\n\n\ndef maren_lindqvist_sum():\n    return 2\n\n\nMARENLindqvist = 4\nwater = 3\n")
        self.assertTrue(self.ids("water"))
        self.nowhere("lindqvist", "Lindqvist")

    def test_a_private_path_is_not_stored_and_not_named(self):
        self.write("Torvik Quillfeather/ladder.py", "def ladder_rest():\n    return 1\n")
        answer = self.code("ladder")
        self.assertEqual([hit["id"] for hit in answer["hits"]], ["pick.py:12-15"])
        self.assertTrue(answer["left_out"][CODE].startswith("1 lines"))
        self.nowhere("Quillfeather", "ladder_rest")
        with mock.patch.object(memory_code, "check_all", side_effect=AssertionError):
            self.ids("ladder")

    def test_only_tracked_plain_files_outside_private_folders_are_read(self):
        (self.top / "loose.py").write_text("ladder_loose = 1\n")
        for name in (".env.sample", ".basicly-local/note.md", ".orchestrator/note.md", ".basicly/ledger/day.json", "photo.bin", "package-lock.json"):
            self.write(name, "ladder_hidden = 1\n")
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "far.py").write_text("ladder_far = 1\n")
        (self.top / "linked.py").symlink_to(outside / "far.py")
        self.write("deep/far.py", "ladder_near = 1\n")
        self.git("-C", str(self.top), "add", "linked.py")
        shutil.rmtree(self.top / "deep")
        (self.top / "deep").symlink_to(outside)
        self.write("large.py", "ladder_large = 1\n" + "#" * memory_code.LARGEST)
        self.write("wide.py", "short = 1\nladder_wide = '" + "x" * memory_code.LONGEST_LINE + "'\n")
        self.assertEqual(self.ids("ladder"), ["pick.py:12-15"])
        self.nowhere("ladder_")

    def test_a_word_denied_later_is_not_shown_and_leaves_the_file(self):
        self.write("trade.py", "def sell(crop):\n    return 'grey heron farm', crop\n")
        self.assertEqual(self.ids("heron"), ["trade.py:1-2"])
        (self.top / "basicly.local.toml").write_text(denied("client", "grey heron"))
        for variable in facts.CODEX_OR_COPILOT:
            with mock.patch.dict(os.environ, {variable: "1"}):
                self.assertEqual(self.code("heron", "sell")["hits"], [])
        self.assertNotIn("heron", json.dumps(self.code("sell")["hits"]))
        self.nowhere("heron")

    def test_the_check_deletes_an_index_that_is_older_than_a_denied_word(self):
        self.write("trade.py", "def sell(crop):\n    return 'grey heron farm', crop\n")
        self.assertNotIn("code:", self.run_it(memory_entries.check))
        self.ids("heron")
        self.assertNotIn("code:", self.run_it(memory_entries.check))
        self.assertTrue(self.index.is_file())
        (self.top / memory_door.LOCAL).write_text(denied("client", "grey heron"))
        said = self.run_it(memory_entries.check)
        self.assertIn("code: the index was made before", said)
        self.assertNotIn("heron", said)
        self.nowhere("heron")
        self.assertEqual(self.ids("sell"), ["trade.py:1-2"])

    def test_no_text_of_a_file_is_in_an_error(self):
        self.write("crew.py", f"note = '{DOUBTFUL}'\n")
        with mock.patch.object(memory_index, "_content", side_effect=sqlite3.IntegrityError("Torvik Quillfeather")):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(memory.ask(["note"], code=True), 1)
        self.assertNotIn("Quillfeather", out.getvalue() + err.getvalue())
        self.assertIn("cannot be read now", out.getvalue())


class CodexAndCopilot(Indexed):
    def test_they_read_the_index_and_write_nothing(self):
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    memory.ask(["ladder"], code=True)
                self.assertEqual(json.loads(out.getvalue())["not_there"][CODE], memory_index.NO_INDEX)
                self.assertFalse(list(state_folder().rglob("code.*")))
        self.ids("ladder")
        before = self.index.read_bytes()
        self.write("shed.py", "def paint_shed():\n    return 2\n")
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                answer = self.code("ladder", "shed")
                self.assertEqual([hit["id"] for hit in answer["hits"]], ["pick.py:12-15"])
                self.assertIn("1 files changed", answer["unreadable"][0]["why"])
        self.assertEqual(self.index.read_bytes(), before)


class ManyFiles(Indexed):
    def test_the_first_build_with_two_processes_says_so_and_finds_each_file(self):
        for number in range(6):
            self.write(f"row{number}.py", f"def water_row{number}():\n    return {number}\n")
        with mock.patch.multiple(memory_code, WORTH_A_POOL=6, MOST_PROCESSES=2):
            self.assertEqual(sorted(self.ids("water")), [f"row{number}.py:1-2" for number in range(6)])
        self.assertIn("reads 8 files of orchard now", self.said)

    def test_a_broken_pool_ends_in_this_process(self):
        files, known = [(f"row{number}.py", b"water = 1\n") for number in range(6)], memory_door.Known()
        with mock.patch.multiple(memory_code, WORTH_A_POOL=6, MOST_PROCESSES=2), mock.patch.object(memory_code, "get_context", side_effect=OSError):
            self.assertEqual([one.path for one in memory_code.check_all(files, known)], [path for path, _ in files])

    def test_more_files_than_the_limit_are_named(self):
        with mock.patch.object(memory_index, "MOST_FILES", 1):
            answer = self.code("prune")
        self.assertIn("1 files, because", answer["unreadable"][0]["why"])

    def test_a_folder_without_git_has_no_code(self):
        os.chdir(self.base)
        self.assertIn(CODE, self.code("ladder")["not_there"])


if __name__ == "__main__":
    unittest.main()
