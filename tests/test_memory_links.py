import ast
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import unittest
from unittest import mock

from steer_it import facts, memory_about, memory_calls, memory_door, memory_index, memory_place
from steer_it.memory import LONGEST
from steer_it.memory_calls import BY_NAME, HERE, IMPORTED
from steer_it.session import SourceError
from tests.test_memory_entries import OWN_GIT, denied
from tests.test_memory_index import Indexed

PRESS = """from orchard.pick import draw_ladder, Basket as Box


def press(tree):
    draw_ladder(3)
    return Box()


def rest(tree):
    return tree.pick_plums()
"""
PICKED = """class Basket:
    def pick_plums(self):
        return 4


def draw_ladder(steps):
    return steps


def climb():
    return draw_ladder(2)
"""


class Linked(Indexed):
    def setUp(self):
        super().setUp()
        self.write("src/orchard/pick.py", PICKED)
        self.write("src/orchard/press.py", PRESS)
        self.git("-C", str(self.top), "rm", "-q", "-f", "pick.py")
        self.first = self.commit("feat: pick and press (orchard-a1)")

    def commit(self, subject):
        self.git("-C", str(self.top), "commit", "-q", "--allow-empty", "-m", subject)
        return subprocess.run(["git", "-C", str(self.top), "rev-parse", "HEAD"], env=OWN_GIT, check=True, capture_output=True, text=True).stdout.strip()

    def about(self, thing, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(memory_about.about(thing), code, err.getvalue())
        self.said, self.text = err.getvalue(), out.getvalue()
        return {} if code else json.loads(self.text)

    def links(self, thing, group):
        return {link["id"].removeprefix("src/orchard/"): link["sure"] for link in self.about(thing).get(group, [])}


class Calls(Linked):
    def test_a_function_names_who_calls_it_with_the_line(self):
        self.assertEqual(self.links("draw_ladder", "called_by"), {"pick.py:11": True, "press.py:5": True})
        self.assertEqual({link["name"]: link["how"] for link in self.about("draw_ladder")["called_by"]}, {"climb": HERE, "press": IMPORTED})

    def test_a_function_names_what_it_calls(self):
        self.assertEqual(self.links("press", "calls"), {"pick.py:1-3": True, "pick.py:6-7": True})

    def test_a_method_of_an_unknown_object_is_a_guess(self):
        self.assertEqual(self.links("Basket.pick_plums", "called_by"), {"press.py:10": False})
        self.write("other.py", "class sack:\n    def pick_plums(self):\n        return 1\n")
        [link] = self.about("rest")["calls"][:1]
        self.assertEqual((link["sure"], link["how"]), (False, f"{BY_NAME}, one of 2"))

    def test_a_module_in_two_places_gives_a_guess(self):
        self.write("copy/orchard/pick.py", PICKED + "\n")
        self.assertEqual(self.links("src/orchard/press.py:press", "calls"), {"pick.py:1-3": False, "pick.py:6-7": False, "copy/orchard/pick.py:1-3": False, "copy/orchard/pick.py:6-7": False})

    def test_a_module_of_another_package_with_an_equal_ending_is_a_guess(self):
        self.write("deep/garden/shed.py", "def paint():\n    return 1\n")
        self.write("use.py", "import shed\n\n\ndef work():\n    return shed.paint()\n")
        self.assertEqual(self.links("paint", "called_by"), {"use.py:5": False})

    def test_a_changed_file_is_in_the_next_answer(self):
        self.about("draw_ladder")
        self.write("src/orchard/press.py", PRESS.replace("    draw_ladder(3)\n", "    tree = 3\n"))
        self.write("src/orchard/late.py", "from .pick import draw_ladder\n\n\ndef late():\n    return draw_ladder(1)\n")
        self.assertEqual(self.links("draw_ladder", "called_by"), {"pick.py:11": True, "late.py:5": True})

    def test_a_deleted_file_leaves_no_link_in_the_index(self):
        self.about("draw_ladder")
        for name in ("press.py", "pick.py"):
            (self.top / "src/orchard" / name).unlink()
        self.about("draw_ladder")
        with contextlib.closing(sqlite3.connect(self.index)) as base:
            self.assertEqual(base.execute("SELECT count(*) FROM call").fetchone(), (0,))

    def test_code_comes_before_tests_and_a_long_answer_names_what_it_does_not_show(self):
        for number in range(40):
            self.write(f"tests/orchard/ladder/test_climb_to_the_plum_tree_{number}.py", f"from orchard.pick import draw_ladder\n\n\ndef test_the_ladder_of_the_plum_tree_stands_in_the_orchard():\n    draw_ladder({number})\n")
        answer = self.about("draw_ladder")
        self.assertLessEqual(len(self.text), LONGEST)
        self.assertEqual([link["name"] for link in answer["called_by"][:2]], ["climb", "press"])
        self.assertEqual(len(answer["called_by"]) + answer["not_shown"]["called_by"]["sure"], 42)


class Things(Linked):
    def test_each_form_of_a_name_finds_the_same_function(self):
        for thing in ("draw_ladder", "pick.py:draw_ladder", "src/orchard/pick.py:7", "src/orchard/pick.py:6-7", "orchard.pick.draw_ladder", "./src/orchard/pick.py:draw_ladder"):
            with self.subTest(thing):
                self.assertEqual(self.about(thing)["id"], "src/orchard/pick.py:6-7")

    def test_several_functions_with_one_name_are_listed(self):
        self.write("other.py", "def climb():\n    return 1\n")
        answer = self.about("climb")
        self.assertEqual((answer["answer"], answer["matches"], [found["id"] for found in answer["found"]]), (memory_about.SEVERAL, 2, ["other.py:1-2", "src/orchard/pick.py:10-11"]))
        self.assertEqual(self.about(answer["found"][1]["id"])["name"], "climb")

    def test_a_function_comes_before_one_with_its_name_in_a_test(self):
        self.write("tests/test_climb.py", "def climb():\n    return 1\n")
        answer = self.about("climb")
        self.assertEqual((answer["id"], [found["id"] for found in answer["same_name"]]), ("src/orchard/pick.py:10-11", ["tests/test_climb.py:1-2"]))

    def test_a_file_names_what_it_defines_and_the_files_beside_it(self):
        for thing in ("src/orchard/pick.py", "pick.py", "orchard.pick"):
            with self.subTest(thing):
                answer = self.about(thing)
                self.assertEqual([found["name"] for found in answer["defines"]], ["Basket", "Basket.pick_plums", "draw_ladder", "climb"])
                self.assertEqual(answer["used_by_files"], [{"id": "src/orchard/press.py", "links": 2, "sure": True}])
        self.assertEqual(self.about("press.py")["uses_files"], [{"id": "src/orchard/pick.py", "links": 2, "sure": True}])

    def test_an_unknown_thing_and_a_wrong_form_give_an_answer(self):
        for thing in ("no_such_thing", "orchard-zz9", "abcdef1234", "pick.py:999", "--all", "", ":", "HEAD", "../secret"):
            with self.subTest(thing):
                self.assertEqual(self.about(thing)["answer"], memory_about.NOTHING)


class Commits(Linked):
    def setUp(self):
        super().setUp()
        self.write("src/orchard/pick.py", PICKED.replace("draw_ladder(2)", "draw_ladder(9)"))
        self.second = self.commit("fix: climb higher, see orchard-b2 (orchard-a1.7)")

    def test_a_function_names_the_commits_of_its_lines_as_sure(self):
        self.assertEqual(self.links("climb", "commits"), {self.first[:10]: True, self.second[:10]: True})
        self.assertEqual(self.links("draw_ladder", "commits"), {self.first[:10]: True, self.second[:10]: False})
        self.assertEqual(self.links("pick.py", "commits"), {self.first[:10]: True, self.second[:10]: True})

    def test_a_line_that_is_not_committed_names_no_commit(self):
        self.write("src/orchard/new.py", "def fresh():\n    return 1\n")
        self.assertNotIn("commits", self.about("fresh"))

    def test_a_record_is_sure_only_at_the_end_of_the_subject(self):
        with mock.patch("steer_it.memory_sources._vault", return_value=("", "orchard")):
            self.assertEqual(self.links("climb", "records"), {"orchard-a1": True, "orchard-a1.7": True, "orchard-b2": False})
            self.assertEqual(self.links(self.second, "records"), {"orchard-a1.7": True, "orchard-b2": False})
        self.assertEqual(self.links(self.second, "records"), {"orchard-a1.7": False})

    def test_a_record_names_its_commits_and_their_files_and_not_those_of_its_children(self):
        self.assertEqual(self.links("orchard-a1", "commits"), {self.first[:10]: True})
        self.assertEqual(self.links("orchard-a1", "files"), {"pick.py": True, "press.py": True})
        self.assertEqual(self.links("orchard-a1.7", "commits"), {self.second[:10]: True})
        self.assertEqual(self.links("orchard-b2", "commits"), {self.second[:10]: False})
        self.assertNotIn("files", self.about("orchard-b2"))

    def test_a_file_name_that_several_files_have_lists_them(self):
        self.write("tools/pick.py", "def reach():\n    return 1\n")
        answer = self.about("pick.py")
        self.assertEqual((answer["answer"], answer["matches"]), (memory_about.SEVERAL, 2))
        self.assertEqual({one["id"] for one in answer["found"]}, {"src/orchard/pick.py", "tools/pick.py"})
        self.assertEqual({one["id"].partition(":")[0] for one in self.about("pick.py:1")["found"]}, {"src/orchard/pick.py", "tools/pick.py"})
        self.assertEqual(self.about("tools/pick.py")["id"], "tools/pick.py")
        self.assertEqual(self.about("pick.py:reach")["id"], "tools/pick.py:1-2")

    def test_a_failed_git_call_is_named_and_the_other_links_stay(self):
        real = memory_door.git
        for verb, thing in (("log", "climb"), ("blame", "climb"), ("log", "pick.py"), ("log", "orchard-a1"), ("--quiet", self.first), ("diff-tree", self.first)):
            def broken(top, *words, verb=verb, **named):
                if verb in words and "HEAD^{tree}" not in words and "--all" not in words:
                    raise SourceError("Git broke")
                return real(top, *words, **named)

            with self.subTest(verb, thing=thing), mock.patch.object(memory_door, "git", broken):
                answer = self.about(thing)
                self.assertEqual(answer["unreadable"], [memory_about.NO_GIT])
                self.assertNotEqual(answer["answer"], memory_about.NOTHING)
                self.assertEqual("defines" in answer or "calls" in answer, thing in ("climb", "pick.py"))

    def test_a_commit_names_its_files(self):
        answer = self.about(self.second[:8])
        self.assertEqual((answer["kind"], answer["id"], answer["subject"]), ("commit", self.second[:10], "fix: climb higher, see orchard-b2 (orchard-a1.7)"))
        self.assertEqual([link["id"] for link in answer["files"]], ["src/orchard/pick.py"])


class Private(Linked):
    def test_a_subject_that_the_check_stops_stays_out_and_is_counted(self):
        for subject in ("fix: a plum for Maren Lindqvist", "fix: as Torvik Quillfeather said"):
            self.write("src/orchard/pick.py", PICKED.replace("draw_ladder(2)", f"draw_ladder({len(subject)})"))
            last = self.commit(subject)
            for thing in ("climb", "pick.py", last):
                with self.subTest(subject, thing=thing):
                    self.about(thing)
                    self.assertIn(last[:10], self.text)
                    self.assertIn("left_out", self.text)
                    for word in (*subject.split()[-2:], "Lindqvist", "maren"):
                        self.assertNotIn(word, self.text)
        self.assertNotIn(b"Quillfeather", self.index.read_bytes())

    def test_no_link_comes_from_a_line_that_the_check_left_out(self):
        self.write("src/orchard/press.py", PRESS.replace("draw_ladder(3)", "draw_ladder('Torvik Quillfeather')"))
        self.assertEqual(self.links("draw_ladder", "called_by"), {"pick.py:11": True})
        self.assertIn("calls in the 1 lines", self.about("draw_ladder")["not_in_the_links"])

    def test_a_word_that_is_denied_later_takes_the_place_out(self):
        self.about("climb")
        place = self.top / memory_door.LOCAL
        with mock.patch.object(memory_index, "_made", return_value=memory_index._made(memory_place.of(self.top))):
            place.write_text(denied("shed", "climb"))
            self.about("draw_ladder")
        self.assertNotIn("climb", self.text)

    def test_the_answer_names_no_checkout(self):
        for thing in ("climb", "pick.py", "orchard-a1", self.first):
            self.about(thing)
            self.assertNotIn(str(self.base), self.text)


class CodexAndCopilot(Linked):
    def test_they_read_the_links_and_write_nothing(self):
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                self.about("draw_ladder", code=1)
                self.assertIn(memory_index.NO_INDEX, self.said)
        self.about("draw_ladder")
        before = self.index.read_bytes()
        self.write("late.py", "from orchard.pick import draw_ladder\n\ndraw_ladder(1)\n")
        for variable in facts.CODEX_OR_COPILOT:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                self.assertEqual(self.links("draw_ladder", "called_by"), {"pick.py:11": True, "press.py:5": True})
                self.assertIn("1 files changed", self.about("draw_ladder")["unreadable"][0])
                self.assertEqual(self.links("draw_ladder", "commits"), {self.first[:10]: True})
        self.assertEqual(self.index.read_bytes(), before)


class Uses(unittest.TestCase):
    def uses(self, text, path="farm/barn/door.py"):
        return {(use.how, use.target, use.is_call) for use in memory_calls.uses(ast.parse(text), path)}

    def test_each_form_of_an_import(self):
        for text, target in (
            ("import farm.hay\nfarm.hay.cut()", "farm.hay.cut"),
            ("import farm.hay as h\nh.cut()", "farm.hay.cut"),
            ("from farm import hay\nhay.cut()", "farm.hay.cut"),
            ("from farm.hay import cut as c\nc()", "farm.hay.cut"),
            ("from . import hay\nhay.cut()", "farm.barn.hay.cut"),
            ("from ..hay import cut\ncut()", "farm.hay.cut"),
        ):
            with self.subTest(text):
                self.assertEqual(self.uses(text), {(IMPORTED, target, True)})

    def test_a_name_with_two_meanings_is_only_a_guess(self):
        for text in ("def cut(): pass\ncut = other\ncut()", "def cut(): pass\ndef go(cut):\n    cut()", "def cut(): pass\nfor cut in ():\n    cut()", "from farm import cut\nfrom field import cut\ncut()"):
            with self.subTest(text):
                self.assertEqual({use for use in self.uses(text) if use[2]}, {(BY_NAME, "cut", True)})

    def test_the_names_of_a_class_are_not_seen_in_its_methods(self):
        self.assertEqual(self.uses("def cut(): pass\nclass Hay:\n    def cut(self): pass\n    def go(self):\n        cut()"), {(HERE, "cut", True)})

    def test_the_standard_library_self_and_built_in_methods_give_nothing(self):
        self.assertEqual(self.uses("import os\ndef go(self, hay):\n    os.walk('.')\n    self.cut()\n    hay.append(1)\n    print(hay)"), set())

    def test_the_call_inside_a_chain_is_kept(self):
        self.assertEqual(self.uses("def hay(): pass\nhay().cut()"), {(HERE, "hay", True), (BY_NAME, "cut", True)})


if __name__ == "__main__":
    unittest.main()
