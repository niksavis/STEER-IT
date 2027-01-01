import contextlib
import io
import json
import os
import subprocess
from unittest import mock

from steer_it import facts, memory, memory_door, memory_names, memory_sources
from steer_it.memory_index import CODE
from steer_it.memory_sources import COMMITS, NOTES, RECORDS, Item, Passage
from steer_it.session import SourceError
from tests.test_memory_entries import GUIDE, OWN_GIT, Store
from tests.test_memory_links import Linked

NAMES = ("maren", "lindqvist", "orchard.se")
SIGNED = "The pear tree needs it.\n\nSigned-off-by: Maren Lindqvist <maren.l@orchard.se>"
RECORD = {
    "id": "orchard-a1",
    "status": "open",
    "claimed": False,
    "dates": {"created": "2026-12-01", "closed": None},
    "writer": "Maren Lindqvist",
    "closer": "",
    "fields": {"title": "Prune the pear tree for Maren"},
    "comments": [
        {"seq": 2, "at": "2026-12-02", "writer": "maren.l@orchard.se", "text": "the pear tree is dry"},
        {"seq": 3, "at": "2026-12-03", "writer": "fig", "text": "the pear tree, as maren_lindqvist_list says"},
    ],
}


class Names(Store):
    def setUp(self):
        super().setUp()
        self.commits = {self.commit(text): text for text in ("fix: water the pear tree (orchard-a1)", f"fix: feed the pear tree\n\n{SIGNED}", "fix: move the pear tree of Maren", "fix: cut the pear tree\n\nTorvik Quillfeather asked for it")}

    def commit(self, message):
        with (self.top / "guide.md").open("a") as file:
            file.write("\nWe water the tree.")
        self.git("-C", str(self.top), "commit", "-q", "-a", "-m", message)
        return subprocess.run(["git", "-C", str(self.top), "rev-parse", "--short", "HEAD"], env=OWN_GIT, check=True, capture_output=True, text=True).stdout.strip()

    def asked(self, *words, tool="CODEX_THREAD_ID", code=0, **named):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {tool: "1"}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(memory.ask([*words], **named), code, err.getvalue())
        self.text = out.getvalue() + err.getvalue()
        return json.loads(out.getvalue()) if out.getvalue() else {}

    def with_a_record(self):
        self.start(mock.patch.object(memory_sources, "tracker", return_value=self.top))
        self.start(mock.patch.object(memory_sources, "read_tracker", return_value={"age": 5, "damaged": 0, "records": [RECORD]}))

    def no_name(self):
        for name in (*NAMES, "quillfeather"):
            self.assertNotIn(name, self.text.lower())

    def test_codex_and_copilot_get_no_author_of_a_commit(self):
        self.with_a_record()
        for tool in facts.CODEX_OR_COPILOT:
            with self.subTest(tool):
                answer = self.asked("pear", "tree", "fix", tool=tool, file="guide.md")
                self.no_name()
                found = {hit["id"]: hit for hit in answer["hits"] if hit["source"] == COMMITS}
                titles = {hit.get("title") for hit in found.values()}
                self.assertEqual(titles, {"fix: water the pear tree (orchard-a1)", "fix: feed the pear tree", "fix: cut the pear tree"})
                self.assertTrue(all("writer" not in hit and hit["date"] for hit in found.values()))
                self.assertTrue(answer["left_out"][COMMITS].startswith("3 texts"), answer["left_out"])

    def test_a_commit_whose_text_stays_out_is_found_by_its_id(self):
        [name] = [name for name, text in self.commits.items() if text.endswith("of Maren")]
        [hit] = [hit for hit in self.asked(name, file="guide.md")["hits"] if hit["source"] == COMMITS]
        self.assertEqual((hit["id"], hit["text"], "title" in hit), (name, "", False))

    def test_a_question_with_the_name_finds_nothing(self):
        self.with_a_record()
        for word in ("Maren", "Lindqvist", "maren.l@orchard.se", "Quillfeather"):
            with self.subTest(word):
                answer = self.asked(word, file="guide.md")
                self.assertEqual(answer["hits"], [])

    def test_a_record_and_a_note_lose_only_the_texts_with_a_name(self):
        self.with_a_record()
        for text in ("the pear tree of Maren is old", "the pear tree is old"):
            self.run_it(facts.add, "made-up", text, True)
        answer = self.asked("pear", "tree")
        self.no_name()
        [record] = [hit for hit in answer["hits"] if hit["source"] == RECORDS]
        self.assertEqual((record["text"], record["writer"], "title" in record), ("the pear tree is dry", "", False))
        self.assertEqual([hit["text"] for hit in answer["hits"] if hit["source"] == NOTES], ["the pear tree is old"])
        self.assertTrue(answer["left_out"][RECORDS].startswith("4 texts"), answer["left_out"])

    def test_a_writer_that_is_no_author_stays(self):
        self.with_a_record()
        with mock.patch.dict(RECORD, {"writer": "plum", "comments": []}):
            [record] = [hit for hit in self.asked("orchard-a1")["hits"] if hit["source"] == RECORDS]
        self.assertEqual(record["writer"], "plum")

    def test_every_other_tool_still_gets_the_author(self):
        self.with_a_record()
        for tool in ("CLAUDECODE", "MADE_UP"):
            with self.subTest(tool):
                answer = self.asked("pear", "tree", "fix", tool=tool, file="guide.md")
                self.assertEqual({hit["writer"] for hit in answer["hits"] if hit["source"] == COMMITS}, {"Maren Lindqvist"})
                self.assertIn("fix: move the pear tree of Maren", self.text)
                self.assertNotIn(COMMITS, answer.get("left_out", {}))

    def test_without_the_list_of_authors_there_is_no_answer(self):
        self.with_a_record()
        with mock.patch.object(memory_names, "_authors", side_effect=SourceError("Git broke")):
            self.asked("pear", code=1)
        self.assertEqual(self.text, "steer: Git broke\n")

    def test_a_folder_without_git_still_answers(self):
        plain = self.base / "plain"
        plain.mkdir()
        (plain / "guide.md").write_text(GUIDE)
        self.run_it(facts.add, "made-up", "the pear tree is old", True)
        os.chdir(plain)
        self.assertEqual([hit["text"] for hit in self.asked("pear")["hits"]], ["the pear tree is old"])

    def hits_by(self, author, *texts):
        self.git("-C", str(self.top), "commit", "-q", "--allow-empty", "--author", author, "-m", "a tree")
        for text in texts:
            self.run_it(facts.add, "made-up", text, True)
        return sorted(hit["text"] for hit in self.asked("wet")["hits"])

    def test_a_name_is_found_in_every_form_of_a_path_and_a_function(self):
        (self.top / "words.md").write_text("the plumrow is a row")
        self.git("-C", str(self.top), "add", ".")
        texts = [f"it is wet in {name}" for name in ("docs/plumrow-list.md", "plumrow/tree.py", "map(plumrow, trees)", "plumrow2.py", "plumrow_list", "PlumrowList", "solveigplumrow.py", "the plumrow", "PLUMROW")]
        self.assertEqual(self.hits_by("Solveig Plumrow <m@orchard.se>", *texts, "it is wet in the plum row"), ["it is wet in the plum row"])

    def test_each_part_of_a_double_name_and_of_an_account_counts(self):
        self.assertEqual(self.hits_by("Anna-Lena O'Fernhill <m@orchard.se>", *(f"it is wet in {name}" for name in ("lena_list", "fernhill.py", "ofernhill.py", "annalena"))), [])
        self.assertEqual(self.hits_by("solveig-plumrow <p@orchard.se>", "solveig is wet", "the plumrow/tree.py is wet"), [])
        self.assertEqual(self.hits_by("RF <runa.fernhill@orchard.se>", "runa is wet", "the fernhill_list is wet"), [])

    def test_a_name_with_a_capital_or_a_digit_inside_counts_beside_each_sign(self):
        for author, names in {
            "Ann McDonald": ("McDonald_notes.md", "get_McDonald()", "McDonaldTree", "getMcDonald", "mcdonald_list", "MCDONALD", "HTMLMcDonald", "get_mc_donald"),
            "Ann LeBlanc": ("LeBlanc_list", "LeBlancTree", "see LeBlanc2"),
            "maren77": ("maren77_notes.md", "Maren77Tree", "get_maren77", "maren_77"),
        }.items():
            with self.subTest(author=author):
                self.assertEqual(self.hits_by(f"{author} <x@orchard.se>", *(f"wet {name}" for name in names)), [])
        self.assertEqual(self.hits_by("Ann Plum <x@orchard.se>", "a wet plumage", "wet annual list"), ["a wet plumage", "wet annual list"])

    def test_a_name_with_two_signs_in_a_row_or_a_sign_at_its_end_counts(self):
        self.with_a_record()
        for author in ("J. Li", "Bo (Li)", "J. R. Tu", "Ed - Ox", "Jo_", "J R"):
            with self.subTest(author=author):
                for text in (author, author.replace(" ", "_")):
                    with mock.patch.dict(RECORD, {"fields": {"title": f"wet by {text}"}, "writer": text, "comments": []}):
                        self.assertEqual(self.hits_by(f"{author} <x@orchard.se>"), [])

    def test_a_commit_without_the_name_of_its_author_has_an_empty_writer_for_claude_code(self):
        item = Item(COMMITS, "abc1234", (Passage("message", "2026-12-31", "", "wet"),), "wet")
        shown = memory._Hit(item, item.passages[0], (), False).shown()
        self.assertEqual(shown["writer"], "")
        names = memory_names.Names(None, memory_door.Known(computer=frozenset(), authors=frozenset({"Solveig"}), denied=()))
        without = names.without([item])[0]
        self.assertNotIn("writer", memory._Hit(without, without.passages[0], (), False).shown())

    def test_an_author_without_a_letter_hides_nothing(self):
        self.assertEqual(self.hits_by("--- <-@->", "the plum is wet"), ["the plum is wet"])

    def test_an_author_with_the_mail_address_of_a_machine_is_still_an_author(self):
        for number, author in enumerate(("Solveig Plumrow <github@orchard.se>", "Osgar Fernhill <noreply@orchard.se>", "Runa Actions <r@orchard.se>")):
            first = author.split()[0]
            with self.subTest(author):
                self.assertEqual(self.hits_by(author, f"{first} is wet {number}", f"bed {number} is wet"), [f"bed {each} is wet" for each in range(number + 1)])

    def test_a_machine_is_no_author(self):
        self.assertEqual(self.hits_by("dependabot[bot] <1+dependabot[bot]@users.noreply.github.com>", "the list of dependabot is wet"), ["the list of dependabot is wet"])

    def test_letters_with_an_accent_count_in_both_forms(self):
        whole, apart = "\u00c5sa \u00d6berg", "A\u030asa O\u0308berg"
        self.with_a_record()
        for author, text in ((apart, whole), (whole, apart), (apart, "\u00c5saTree"), (whole, "trees/\u00f6berg-list.md")):
            with self.subTest(author=author, text=text), mock.patch.dict(RECORD, {"fields": {"title": f"wet {text}"}, "writer": text, "comments": []}):
                self.assertEqual(self.hits_by(f"{author} <m@orchard.se>"), [])

    def test_a_record_without_a_writer_looks_the_same_for_claude_code(self):
        self.with_a_record()
        with mock.patch.dict(RECORD, {"writer": "", "comments": []}):
            [record] = [hit for hit in self.asked("orchard-a1", tool="CLAUDECODE")["hits"] if hit["source"] == RECORDS]
        self.assertEqual(record["writer"], "")


class LateAuthor(Linked):
    def setUp(self):
        super().setUp()
        self.write("solveig.py", "def shake_tree():\n    return 1\n")
        self.write("late.py", "from solveig import shake_tree\n\n\nclass SolveigTree:\n    size = 3\n\n\ndef plumrow_pick():\n    return shake_tree()\n\n\ndef shake_all():\n    return plumrow_pick()\n")
        self.commit("feat: shake the tree")
        self.about("climb")
        self.git("-C", str(self.top), "commit", "-q", "--allow-empty", "--author", "Solveig Plumrow <sol@orchard.se>", "-m", "feat: one more")

    def test_codex_and_copilot_get_no_name_of_an_author_who_is_new_since_the_index(self):
        for tool in facts.CODEX_OR_COPILOT:
            with mock.patch.dict(os.environ, {tool: "1"}):
                for thing in ("late.py", "shake_tree", "shake_all", "late.py:8", "feat: shake"):
                    with self.subTest(tool, thing=thing):
                        self.about(thing)
                        self.assertNotRegex(self.text.lower(), "solveig|plumrow")
                for words in (["shake", "tree"], ["size", "pick"], ["shake"]):
                    with self.subTest(tool, words=words):
                        answer = self.code(*words)
                        self.assertNotRegex(json.dumps(answer["hits"]).lower(), "solveig|plumrow")
                        self.assertIn(CODE, answer["left_out"])

    def test_a_name_in_a_line_of_another_file_stays_out(self):
        self.write("far.md", "See docs/solveig-notes.md for the acorn list.\n")
        self.write("far.py", "def acorns(solveig, trees):\n    return map(solveig, trees)\n")
        self.commit("feat: two far files")
        self.about("climb")
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.assertEqual(self.code("acorn")["hits"], [])

    def test_a_file_is_found_when_only_its_first_function_has_the_name(self):
        self.write("first.py", "def solveig_pick():\n    return 1\n\n\ndef cut_grass():\n    return 2\n")
        self.commit("feat: a first file")
        self.about("climb")
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.assertEqual([one["name"] for one in self.about("first.py")["defines"]], ["cut_grass"])
            self.assertNotIn("solveig", self.text)

    def test_every_other_tool_still_gets_them(self):
        self.assertEqual([hit["id"] for hit in self.code("plumrow")["hits"]], ["late.py:8-9", "late.py:12-13"])
        self.assertIn("plumrow_pick", [one["name"] for one in self.about("late.py")["defines"]])

    def test_the_other_links_stay(self):
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "1"}):
            self.assertEqual([one["name"] for one in self.about("late.py")["defines"]], ["shake_all"])
            self.assertEqual(self.links("draw_ladder", "called_by"), {"pick.py:11": True, "press.py:5": True})
