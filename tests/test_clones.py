import contextlib
import io
import itertools
import json
import os
import resource
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, clones

LEDGER = bundle.LEDGER
RULES = (LEDGER / ".gitattributes", LEDGER / ".gitignore")
KEPT = ("PATH", "LANG", "LC_ALL", "PYTHONPATH", "TMPDIR")
NAMED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
for role in ("AUTHOR", "COMMITTER"):
    NAMED |= {f"GIT_{role}_NAME": "made-up", f"GIT_{role}_EMAIL": "made-up@example.com"}


class TwoClones(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        kept = {name: value for name, value in os.environ.items() if name in KEPT}
        patch = mock.patch.dict(os.environ, {**kept, **NAMED, "HOME": str(self.base), "XDG_STATE_HOME": str(self.base / "state")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.first = self.base / "plum"
        self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "acme")

    def steer(self, folder: Path, *words: str, code: int = 0) -> tuple[str, str]:
        said, told = io.StringIO(), io.StringIO()
        with contextlib.chdir(folder), mock.patch("sys.argv", ["steer", *words]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(told):
            ended = cli.main()
        self.assertEqual(ended, code, told.getvalue())
        return said.getvalue(), told.getvalue()

    def git(self, folder: Path, *words: str) -> subprocess.CompletedProcess[str]:
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        return subprocess.run(["git", *words], cwd=folder, env={**clean, **NAMED}, capture_output=True, text=True, check=False)

    def commit(self, folder: Path) -> None:
        for words in (("add", "--all"), ("commit", "--quiet", "--message", "made-up")):
            done = self.git(folder, *words)
            self.assertEqual(done.returncode, 0, done.stderr)

    def start(self, folder: Path, title: str) -> str:
        return self.steer(folder, "ledger", "start", "--title", title, "--why", "made-up", "--check", "it works")[1]

    def as_an_earlier_version_left_it(self, folder: Path | None = None) -> None:
        for name in (*RULES, LEDGER / "template.json", *(clones.DERIVED if folder else ())):
            ((folder or self.first) / name).unlink(missing_ok=True)

    def prefix(self, folder: Path) -> object:
        return json.loads((folder / LEDGER / "template.json").read_text())["prefix"]

    def assert_both_computers_can_add_a_task(self, also: tuple[str, ...] = ()) -> None:
        self.commit(self.first)
        second = self.base / "pear"
        self.git(self.base, "clone", "--quiet", str(self.first), str(second))
        for folder, title in ((self.first, "one"), (second, "two")):
            self.start(folder, title)
            self.commit(folder)
        joined = self.git(second, "pull", "--quiet", "--no-rebase", str(self.first), "HEAD")
        self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
        records = json.loads(self.steer(second, "ledger", "list", "--summary")[0])["records"]
        self.assertEqual(sorted(entry["fields"]["title"] for entry in records), sorted(["one", "orchestration-record: plum", "two", *also]))
        self.assertEqual({entry["record"].partition("-")[0] for entry in records}, {"acme"})

    def test_a_merge_of_two_clones_that_each_add_a_task_keeps_both(self):
        self.assert_both_computers_can_add_a_task()

    def test_a_workspace_of_an_earlier_version_gets_the_rules(self):
        repairs = {
            "init": lambda: self.steer(self.base, "workspace", "init", str(self.first))[1],
            "a write": lambda: self.start(self.first, "zero"),
        }
        prefixes = {"no prefix": ({}, "acme"), "the folder name": ({"prefix": "plum"}, "acme"), "a prefix that the person chose": ({"prefix": "mine"}, "mine")}
        for (name, repair), (case, (held, prefix)) in itertools.product(repairs.items(), prefixes.items()):
            with self.subTest(name, held=case):
                self.as_an_earlier_version_left_it()
                (self.first / LEDGER / "template.json").write_text(json.dumps(held))
                self.assertIn(f"Commit the folder {LEDGER}", repair())
                self.assertEqual(self.prefix(self.first), prefix)
                self.assertEqual([(self.first / rule).is_file() for rule in RULES], [True, True])
                self.assertNotIn("Commit the folder", repair())

    def test_a_renamed_clone_of_an_earlier_workspace_gets_the_prefix_of_the_record(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "plum"}')
        self.own_rules_for_all()
        self.commit(self.first)
        repairs = {"init": lambda place: self.steer(self.base, "workspace", "init", str(place)), "write": lambda place: self.start(place, "zero")}
        for name, repair in repairs.items():
            with self.subTest(name):
                clone = self.base / f"laptop-{name}"
                self.git(self.base, "clone", "--quiet", str(self.first), str(clone))
                repair(clone)
                self.assertEqual(self.prefix(clone), "acme")

    def test_the_first_repair_names_the_command_for_a_word_that_another_computer_gave(self):
        repairs = {"init": lambda: self.steer(self.base, "workspace", "init", str(self.first)), "write": lambda: ("", self.start(self.first, "zero"))}
        for name, repair in repairs.items():
            with self.subTest(name):
                self.as_an_earlier_version_left_it()
                (self.first / LEDGER / "template.json").write_text('{"prefix": "pear"}')
                self.assertIn("If you did not choose pear, run: steer workspace init", told := "\n".join(repair()))
                self.steer(self.base, *shlex.split(told.partition("run: steer ")[2].splitlines()[0]))
                self.assertNotIn("If you did not choose", self.start(self.first, "next"))
                self.assertEqual(self.prefix(self.first), "acme")
                clone = self.base / name / "pear"
                clone.parent.mkdir()
                self.commit(self.first)
                self.git(self.base, "clone", "--quiet", str(self.first), str(clone))
                self.start(clone, "one")
                self.assertEqual(self.prefix(clone), "acme")

    def test_a_write_names_the_tracked_files_that_cannot_be_joined_until_they_are_gone(self):
        self.as_an_earlier_version_left_it()
        self.steer(self.first, "ledger", "list")
        self.git(self.first, "add", "--force", "--all")
        self.git(self.first, "commit", "--quiet", "--message", "all")
        for title in ("one", "two"):
            told = self.start(self.first, title)
            self.git(self.first, "add", "--all")
            self.steer(self.first, "ledger", "list")
            self.assertIn(f"rm --cached --force -- {LEDGER}/.events.lock {LEDGER}/snapshot.jsonl", told)
        self.steer(self.first, "ledger", "comment", self.records(self.first)["one"], "made-up")
        done = self.git(self.first, *shlex.split(told.partition("run: git ")[2].splitlines()[0]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("rm --cached", self.start(self.first, "three"))
        self.assert_both_computers_can_add_a_task(also=("three", "two", "one"))

    def test_what_the_first_repair_prints_is_enough_for_a_clone_that_is_there_already(self):
        self.as_an_earlier_version_left_it()
        self.steer(self.first, "ledger", "list")
        self.git(self.first, "add", "--force", "--all")
        self.git(self.first, "commit", "--quiet", "--message", "all")
        second = self.base / "pear"
        self.git(self.base, "clone", "--quiet", str(self.first), str(second))
        told = self.start(self.first, "one")
        self.assertIn("In each other clone that is there already, add a task or a comment with steer ledger", told)
        self.assertNotIn("Git can now join", told)
        for folder, said in ((self.first, told), (second, self.start(second, "two"))):
            done = self.git(folder, *shlex.split(said.partition("run: git ")[2].splitlines()[0]))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.commit(folder)
        joined = self.git(second, "pull", "--quiet", "--no-rebase", str(self.first), "HEAD")
        self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
        self.assertEqual(sorted(self.records(second)), ["one", "orchestration-record: plum", "two"])

    def test_a_first_pull_with_a_rebase_can_be_taken_back_and_the_printed_pull_keeps_both(self):
        self.as_an_earlier_version_left_it()
        self.steer(self.first, "ledger", "list")
        self.git(self.first, "add", "--force", "--all")
        self.git(self.first, "commit", "--quiet", "--message", "all")
        second = self.base / "pear"
        self.git(self.base, "clone", "--quiet", str(self.first), str(second))
        with (second / LEDGER / "snapshot.jsonl").open("a") as held:
            held.write("\n")
        self.commit(second)
        for folder, title in ((self.first, "one"), (second, "two")):
            told = self.start(folder, title)
            self.git(folder, *shlex.split(told.partition("run: git ")[2].splitlines()[0]))
            self.commit(folder)
        self.assertNotEqual(self.git(second, "pull", "--quiet", "--rebase", str(self.first), "HEAD").returncode, 0)
        self.assertEqual(self.git(second, "rebase", "--abort").returncode, 0)
        printed = clones.CLONES.partition("with git ")[2].rstrip(".").split()
        joined = self.git(second, *printed, "--quiet", str(self.first), "HEAD")
        self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
        self.assertEqual(sorted(self.records(second)), ["one", "orchestration-record: plum", "two"])

    def test_an_end_of_line_rule_of_the_person_stays_in_force(self):
        self.as_an_earlier_version_left_it()
        (self.first / ".gitattributes").write_text("*.jsonl text eol=lf\n")
        self.steer(self.base, "workspace", "init", str(self.first))
        place = str(LEDGER / "pending-main.jsonl")
        held = self.git(self.first, "check-attr", "text", "eol", "merge", "--", place).stdout
        self.assertEqual([line.rpartition(" ")[2] for line in held.splitlines()], ["set", "lf", "union"])

    def test_an_earlier_workspace_merges_after_the_repair(self):
        self.as_an_earlier_version_left_it()
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assert_both_computers_can_add_a_task()

    def test_rules_of_the_person_stay_and_get_no_second_ones(self):
        self.as_an_earlier_version_left_it()
        own = {
            ".gitattributes": "events-*.jsonl -text merge=union\npending-*.jsonl -text merge=union\n",
            ".gitignore": f"{LEDGER}/snapshot.jsonl\n{LEDGER}/checkpoint-*.jsonl\n{LEDGER}/.events.lock\n",
        }
        for name, text in own.items():
            (self.first / name).write_text(text)
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assertEqual([(self.first / rule).exists() for rule in RULES], [False, False])
        self.assertEqual({name: (self.first / name).read_text() for name in own}, own)
        self.assert_both_computers_can_add_a_task()

    def test_a_rule_file_of_the_person_in_the_ledger_stays_and_init_names_the_missing_rules(self):
        self.as_an_earlier_version_left_it()
        for rule in RULES:
            (self.first / rule).write_text("# mine\n")
        said = self.steer(self.base, "workspace", "init", str(self.first))[1]
        self.assertEqual([(self.first / rule).read_text() for rule in RULES], ["# mine\n"] * 2)
        self.assertIn("events-*.jsonl -text merge=union; pending-*.jsonl -text merge=union", said)
        self.assertIn("snapshot.jsonl; checkpoint-*.jsonl; .events.lock", said)

    def test_a_different_merge_rule_of_the_person_stays_in_force(self):
        for rule in (f"{LEDGER}/*.jsonl -text merge=mine", "*.jsonl filter=lfs diff=lfs merge=lfs -text", f"{LEDGER}/** -merge"):
            with self.subTest(rule):
                self.as_an_earlier_version_left_it()
                (self.first / ".gitattributes").write_text(f"{rule}\n")
                place = str(LEDGER / "pending-main.jsonl")
                before = self.git(self.first, "check-attr", "merge", "--", place).stdout
                self.steer(self.base, "workspace", "init", str(self.first))
                self.assertFalse((self.first / LEDGER / ".gitattributes").exists())
                self.assertEqual(self.git(self.first, "check-attr", "merge", "--", place).stdout, before)

    def test_only_a_derived_file_without_a_rule_of_the_person_gets_one(self):
        for own, added in (
            ("snapshot.jsonl\ncheckpoint-*.jsonl\n", ".events.lock\n"),
            (f"!{LEDGER}/snapshot.jsonl\n", "checkpoint-*.jsonl\n.events.lock\n"),
            (f"*.jsonl\n!{LEDGER}/*.jsonl\n", "snapshot.jsonl\ncheckpoint-*.jsonl\n.events.lock\n"),
            (f"!{LEDGER}/.events.lock\n!{LEDGER}/checkpoint-*.jsonl\n", "snapshot.jsonl\n"),
        ):
            with self.subTest(own):
                self.as_an_earlier_version_left_it()
                (self.first / ".gitignore").write_text(own)
                self.steer(self.base, "workspace", "init", str(self.first))
                self.assertEqual((self.first / LEDGER / ".gitignore").read_text().partition("\n")[2], added)
                self.assertTrue((self.first / LEDGER / ".gitattributes").exists())

    def test_no_ignore_file_of_the_person_lets_a_derived_file_into_a_commit(self):
        for own in (f"*.jsonl\n!{LEDGER}/*.jsonl\n", "/*\n!/.gitignore\n!/.basicly/\n!/.basicly/**\n", "*.jsonl\n"):
            with self.subTest(own):
                self.first = self.base / f"plum{len(own)}"
                self.first.mkdir()
                (self.first / ".gitignore").write_text(own)
                self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "acme")
                self.start(self.first, "one")
                self.steer(self.first, "ledger", "list")
                self.commit(self.first)
                self.assertEqual(self.derived(), [])

    def test_a_rule_that_only_this_computer_has_does_not_count(self):
        self.as_an_earlier_version_left_it()
        info = self.first / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "attributes").write_text("*.jsonl merge=union\n")
        (info / "exclude").write_text(".basicly/\n")
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assertEqual([(self.first / rule).is_file() for rule in RULES], [True, True])

    def test_init_names_what_it_repairs_when_no_orchestration_record_is_open(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "plum"}')
        self.steer(self.first, "ledger", "close", self.records(self.first)["orchestration-record: plum"], "--resolution", "cancelled", "--reason", "made-up")
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "plum"}')
        said = self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "team")[1]
        self.assertEqual(self.prefix(self.first), "team")
        self.assertIn(f"Commit the folder {LEDGER}", said)

    def test_a_prefix_that_the_next_write_would_undo_is_refused(self):
        self.as_an_earlier_version_left_it()
        self.own_rules_for_all()
        told = self.steer(self.first, "ledger", "config", "set", "prefix", "plum", code=1)[1]
        self.assertIn("refuses the prefix plum", told)
        self.assertEqual(self.prefix(self.first), "acme")
        self.steer(self.first, "ledger", "config", "set", "prefix", "mine")
        self.start(self.first, "one")
        self.assertEqual(self.prefix(self.first), "mine")

    def test_a_prefix_that_the_person_chose_stays_in_a_folder_with_that_name(self):
        for chosen, name in (("plum", "pear"), ("pear", "pear")):
            with self.subTest(chosen):
                self.steer(self.first, "ledger", "config", "set", "prefix", chosen)
                self.start(self.first, "one")
                self.assertEqual(self.prefix(self.first), chosen)
                self.commit(self.first)
                clone = self.base / f"in-{chosen}" / name
                clone.parent.mkdir()
                self.git(self.base, "clone", "--quiet", str(self.first), str(clone))
                self.assertNotIn("New tasks get ids", self.start(clone, "two"))
                self.assertEqual(self.prefix(clone), chosen)

    def test_a_prefix_that_the_person_chose_before_the_first_record_stays(self):
        folder = self.base / "quince"
        folder.mkdir()
        self.git(folder, "init", "--quiet")
        (folder / LEDGER).mkdir(parents=True)
        self.start(folder, "one")
        self.steer(folder, "ledger", "config", "set", "prefix", "quince")
        self.steer(self.base, "workspace", "init", str(folder))
        self.start(folder, "two")
        self.assertEqual(self.prefix(folder), "quince")

    def test_a_prefix_is_accepted_when_the_rules_are_older_than_the_record(self):
        self.steer(self.first, "ledger", "close", self.records(self.first)["orchestration-record: plum"], "--resolution", "cancelled", "--reason", "made-up")
        self.as_an_earlier_version_left_it()
        self.start(self.first, "one")
        self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "team")
        for _ in range(2):
            self.steer(self.first, "ledger", "config", "set", "prefix", "plum")
            self.start(self.first, "two")
            self.assertEqual(self.prefix(self.first), "plum")

    def test_init_takes_a_new_prefix_when_the_orchestration_record_is_there(self):
        for _ in range(2):
            self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "team")
            self.start(self.first, "one")
            self.assertEqual(self.prefix(self.first), "team")
        self.assertEqual(list(self.records(self.first)).count("orchestration-record: plum"), 1)

    def test_init_keeps_a_new_prefix_that_is_the_name_of_the_folder(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "acme"}')
        told = self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "plum")
        self.assertIn("plum-", str(told))
        self.assertIn(clones.COMMIT, str(told))
        self.start(self.first, "one")
        self.assertEqual(self.prefix(self.first), "plum")

    def test_init_names_the_command_for_another_word_when_the_person_has_all_rules(self):
        self.as_an_earlier_version_left_it()
        self.own_rules_for_all()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "pear"}')
        self.assertIn("If you did not choose pear", str(self.steer(self.base, "workspace", "init", str(self.first))))

    def test_a_chosen_prefix_changes_no_rule_file_of_the_person(self):
        own = {rule: f"# mine\n{(self.first / rule).read_text()}".replace("# STEER-IT", "# not STEER-IT") for rule in RULES}
        for rule, text in own.items():
            (self.first / rule).write_text(text)
        self.steer(self.first, "ledger", "config", "set", "prefix", "mine")
        self.assertEqual({rule: (self.first / rule).read_text() for rule in RULES}, own)

    def test_an_earlier_workspace_without_a_record_gets_its_prefix_when_the_record_comes(self):
        self.steer(self.first, "ledger", "close", self.records(self.first)["orchestration-record: plum"], "--resolution", "cancelled", "--reason", "made-up")
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "plum"}')
        self.start(self.first, "one")
        self.steer(self.base, "workspace", "init", str(self.first), "--prefix", "team")
        self.assertEqual(self.prefix(self.first), "team")

    def own_rules_for_all(self) -> None:
        (self.first / ".gitattributes").write_text("*.jsonl merge=union\n")
        (self.first / ".gitignore").write_text(f"{LEDGER}/snapshot.jsonl\n{LEDGER}/checkpoint-*\n{LEDGER}/.events.lock\n")

    def test_a_ledger_that_git_holds_against_an_ignore_rule_gets_the_merge_rules(self):
        self.as_an_earlier_version_left_it()
        (self.first / ".gitignore").write_text("*.jsonl\n")
        self.steer(self.base, "workspace", "init", str(self.first))
        logs = [str(place.relative_to(self.first)) for place in (self.first / LEDGER).glob("pending-*.jsonl")]
        self.assertEqual(self.git(self.first, "add", "--force", "--", *logs).returncode, 0)
        self.assert_both_computers_can_add_a_task()

    def test_no_message_promises_a_merge_that_a_rule_of_the_person_prevents(self):
        cases = (
            (LEDGER / ".gitattributes", "* eol=lf\n", "events-*.jsonl -text merge=union"),
            (LEDGER / ".gitignore", "*.bak\n", "snapshot.jsonl; checkpoint-*.jsonl; .events.lock"),
            (Path(".gitattributes"), "*.jsonl binary\n", "Your own rules for Git decide"),
            (Path(".gitattributes"), "*.jsonl merge=mine -text\n", "Your own rules for Git decide"),
        )
        repairs = {"init": lambda: self.steer(self.base, "workspace", "init", str(self.first))[1], "a write": lambda: self.start(self.first, "zero")}
        for (place, own, named), (name, repair) in itertools.product(cases, repairs.items()):
            with self.subTest(own, by=name):
                self.as_an_earlier_version_left_it()
                (self.first / ".gitattributes").unlink(missing_ok=True)
                (self.first / place).write_text(own)
                said = repair()
                self.assertNotIn("Git can now join", said)
                self.assertIn(named, said)
                self.assertIn("Commit the folder", said)

    def test_a_rule_file_that_the_person_keeps_out_of_git_is_named_with_the_command_that_adds_it(self):
        self.as_an_earlier_version_left_it()
        (self.first / ".gitignore").write_text(".*\n!.gitignore\n!.basicly/\n")
        said = self.steer(self.base, "workspace", "init", str(self.first))[1]
        command = next(line.partition("run: ")[2] for line in said.splitlines() if "add --force" in line)
        self.assertEqual(subprocess.run(shlex.split(command), cwd=self.first, capture_output=True, check=False).returncode, 0)
        self.commit(self.first)
        self.assertEqual(self.git(self.first, "ls-files", "--", *map(str, RULES)).stdout.splitlines(), list(map(str, RULES)))

    def test_the_command_that_drops_a_derived_file_names_the_rule_that_would_add_it_again(self):
        self.as_an_earlier_version_left_it()
        own = f"!{LEDGER}/snapshot.jsonl"
        (self.first / ".gitignore").write_text(f"{own}\n")
        self.steer(self.first, "ledger", "list")
        self.commit(self.first)
        told = next(line for line in self.start(self.first, "one").splitlines() if "rm --cached" in line)
        self.assertIn(own, told)
        self.git(self.first, "rm", "--cached", "--quiet", "--force", "--", f"{LEDGER}/snapshot.jsonl")
        self.git(self.first, "add", "--force", "--", f"{LEDGER}/.events.lock")
        told = next(line for line in self.start(self.first, "two").splitlines() if "rm --cached" in line)
        self.assertNotIn(own, told)

    def records(self, folder: Path) -> dict[str, str]:
        return {entry["fields"]["title"]: entry["record"] for entry in json.loads(self.steer(folder, "ledger", "list", "--summary")[0])["records"]}

    def test_a_ledger_that_the_person_keeps_out_of_git_gets_no_rules(self):
        self.as_an_earlier_version_left_it()
        (self.first / ".gitignore").write_text(".basicly/\n")
        self.assertNotIn("Commit the folder", self.steer(self.base, "workspace", "init", str(self.first))[1])
        self.assertEqual([(self.first / rule).exists() for rule in RULES], [False, False])

    def test_a_full_disk_leaves_no_half_rule_file_and_the_next_run_repairs(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "template.json").write_text('{"prefix": "acme"}\n')
        self.steer(self.first, "ledger", "list")
        before = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, before[1]))
        try:
            said = self.steer(self.base, "workspace", "init", str(self.first))[1]
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, before)
        self.assertIn("cannot write the rules for Git", said)
        self.assertEqual([place.name for place in (self.first / LEDGER).iterdir() if ".git" in place.name], [])
        self.steer(self.base, "workspace", "init", str(self.first))
        self.assert_both_computers_can_add_a_task()

    def test_two_clones_that_were_each_repaired_and_committed_merge(self):
        self.as_an_earlier_version_left_it()
        self.commit(self.first)
        second = self.base / "pear"
        self.git(self.base, "clone", "--quiet", str(self.first), str(second))
        for folder, title in ((self.first, "one"), (second, "two")):
            (folder / LEDGER / "template.json").write_text(json.dumps({"prefix": folder.name}, indent=2) + "\n")
            self.start(folder, title)
            self.commit(folder)
        joined = self.git(second, "pull", "--quiet", "--no-rebase", str(self.first), "HEAD")
        self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
        records = json.loads(self.steer(second, "ledger", "list", "--summary")[0])["records"]
        self.assertEqual(sorted(entry["fields"]["title"] for entry in records), ["one", "orchestration-record: plum", "two"])

    def test_two_clones_merge_when_only_one_of_them_sees_an_open_orchestration_record(self):
        states = {"closed": ("close", "--resolution", "cancelled", "--reason", "made-up"), "deferred": ("update", "--status", "deferred")}
        for (state, (verb, *rest)), in_both in itertools.product(states.items(), (True, False)):
            with self.subTest(state, in_both=in_both):
                first, second = (self.base / f"{name}-{state}-{in_both}" for name in ("plum", "pear"))
                self.steer(self.base, "workspace", "init", str(first), "--prefix", "acme")
                steps = [lambda: self.steer(first, "ledger", verb, self.records(first)[f"orchestration-record: {first.name}"], *rest), lambda: self.shared(first, second)]
                for step in steps if in_both else reversed(steps):
                    step()
                    self.as_an_earlier_version_left_it(first)
                if state == "closed":
                    self.steer(self.base, "workspace", "init", str(second))
                for folder, title in ((first, "one"), (second, "two")):
                    self.start(folder, title)
                    self.commit(folder)
                joined = self.git(second, "pull", "--quiet", "--no-rebase", str(first), "HEAD")
                self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
                self.assertLessEqual({"one", "two"}, set(self.records(second)))
                self.assertEqual(self.prefix(second), "acme")

    def shared(self, first: Path, second: Path) -> None:
        self.as_an_earlier_version_left_it(first)
        self.commit(first)
        self.git(self.base, "clone", "--quiet", str(first), str(second))

    def test_a_commit_of_all_files_holds_none_that_the_tracker_derives(self):
        self.start(self.first, "one")
        self.steer(self.first, "ledger", "list")
        self.commit(self.first)
        self.assertEqual(self.derived(), [])

    def derived(self) -> list[str]:
        held = [Path(name).name for name in self.git(self.first, "ls-files", "--", str(LEDGER)).stdout.splitlines()]
        self.assertIn("template.json", held)
        return [name for name in held if name.startswith(("snapshot", "checkpoint", ".events"))]

    def test_derived_files_that_git_holds_already_are_named_with_the_command_that_drops_them(self):
        self.as_an_earlier_version_left_it()
        (self.first / LEDGER / "snapshot.jsonl").write_text("")
        self.commit(self.first)
        self.steer(self.base, "workspace", "init", str(self.first))
        said = self.steer(self.base, "workspace", "init", str(self.first))[1]
        command = next(line.partition("run: ")[2] for line in said.splitlines() if "git rm" in line)
        done = subprocess.run(shlex.split(command), cwd=self.first, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.commit(self.first)
        self.assertEqual(self.derived(), [])

    def test_a_ledger_that_a_vault_keeps_gets_no_rules(self):
        self.as_an_earlier_version_left_it()
        for place in (self.first, self.first / LEDGER):
            with self.subTest(place.name):
                config = place / bundle.CONFIG
                config.write_text('vault = "made-up"\nprefix = "acme"\n')
                with mock.patch.object(bundle, "answer", return_value={"records": []}), mock.patch("steer_it.workspace.orchestration_record", return_value="acme-1"):
                    self.steer(self.base, "workspace", "init", str(self.first))
                config.unlink()
                self.assertEqual([(self.first / rule).exists() for rule in RULES], [False, False])


if __name__ == "__main__":
    unittest.main()
