import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import codex, copilot, facts, wall
from steer_it.session import SourceError
from tests.test_repository import clean, git, put
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)


@unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
class FixedFolders(Workspace):
    def setUp(self):
        super().setUp()
        self.project = self.root / "team" / "fruit" / "apple"
        put(self.project / "code", "one\n")
        put(self.project / ".basicly" / "ledger" / "events.jsonl", "one\n")
        put(self.project / ".basicly" / "rules", "one\n")
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "add", ".")
        git(self.project, "commit", "-q", "-m", "one")
        self.lane = self.root / "team" / "fruit" / "apple.worktrees" / "lane"
        git(self.project, "worktree", "add", "-q", str(self.lane))
        self.desk = self.root / "desk"
        self.desk.mkdir()
        os.chdir(self.desk)
        self.fixed = [self.project, self.lane, self.root / "team" / "gone"]

    def run_in_wall(self, tool, script, *paths):
        command = wall.around("sh", "dash", tool, fixed=self.fixed)
        handles = [int(value) for option, value in zip(command, command[1:]) if option == "--file"]
        try:
            return subprocess.run([*command, "-c", script, "sh", *map(str, paths)], env=clean(), capture_output=True, text=True, pass_fds=handles).stdout
        finally:
            for handle in handles:
                os.close(handle)

    def plan(self, outer, tool):
        plan = (
            "import json, sys; from pathlib import Path; from steer_it import wall; wall.TEMPORARY = wall.LOGIN = Path(sys.argv[1]); wall.tempfile.tempdir = sys.argv[1];"
            "print(json.dumps(wall.around('sh', 'dash', sys.argv[2], fixed=[*map(Path, sys.argv[3:])])))"
        )
        return subprocess.run([*outer, "--", sys.executable, "-c", plan, str(self.temporary), tool, *map(str, self.fixed)], capture_output=True, text=True, env=os.environ | {"PYTHONPATH": str(Path(wall.__file__).parents[1])})

    def run_below(self, outer, tool, script, *paths):
        planned = self.plan(outer, tool)
        self.assertEqual(planned.stderr, "")
        command = json.loads(planned.stdout)
        self.assertEqual(command[:4], outer[:4])
        done = subprocess.run([*outer, *command[4:], "-c", script, "sh", *map(str, paths)], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_a_session_reads_a_fixed_folder_and_changes_nothing_in_it(self):
        script = """
            cat "$1/code"
            for change in 'echo two > "$1/code"' 'echo two > "$1/new"' 'mv "$1/code" "$1/other"' 'rm "$1/code"' 'chmod 600 "$1/code"' 'echo two > "$1/.basicly/rules"' 'git -C "$1" commit --allow-empty -qm two' 'mount -o remount,rw "$1"' 'umount "$1"'
            do ( eval "$change" ) >/dev/null 2>&1 && echo "done: $change"; done; true
        """
        for tool in TOOLS:
            with self.subTest(tool):
                for folder in (self.project, self.lane):
                    self.assertEqual(self.run_in_wall(tool, script, folder), "one\n")
                    self.assertEqual((folder / "code").read_text(), "one\n")
                self.assertEqual(self.run_in_wall(tool, 'echo more > "$1/note" && cat "$1/note"', self.desk), "more\n")

    def test_a_fixed_project_with_its_git_folder_outside_the_workspace_can_be_read(self):
        store = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.root.parent))) / "apart"
        git(self.project, "init", "-q", "--separate-git-dir", str(store))
        git(self.project, "config", "core.worktree", str(self.project))
        git(self.project, "worktree", "repair", str(self.lane))
        put(self.root / ".steer-it" / "workspace.toml", '[[project]]\nname = "apple"\npath = "team/fruit/apple"\n')
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'git -C "$1" log --format=%s; echo x 2>/dev/null >"$2/new" && echo written; true', self.project, store), "one\n")
        rules = codex._limits(codex.SANDBOX, iter(self.fixed))
        self.assertEqual(rules, codex._limits(codex.SANDBOX, self.fixed))
        self.assertIn(f'{json.dumps(str(self.project / wall.LEDGER))}="write"', " ".join(rules))
        self.assertNotIn(f'{json.dumps(str(store))}="deny"', " ".join(rules))
        self.fixed = [self.lane]
        for tool in TOOLS:
            with self.subTest(tool, fixed="lane"):
                self.assertEqual(self.run_in_wall(tool, 'git -C "$1" log --format=%s', self.lane), "one\n")
        self.fixed = []
        for tool in TOOLS:
            with self.subTest(tool, fixed=False):
                self.assertEqual(self.run_in_wall(tool, 'cat "$1/HEAD" 2>/dev/null; true', store), "")

    def test_the_tracker_of_a_fixed_folder_can_be_written(self):
        for tool in TOOLS:
            with self.subTest(tool):
                ledger = self.project / ".basicly" / "ledger"
                self.assertEqual(self.run_in_wall(tool, 'echo two >> "$1/events.jsonl" && echo new > "$1/pending" && echo written', ledger), "written\n")
                self.assertEqual((ledger / "events.jsonl").read_text(), "one\ntwo\n")
                self.assertEqual((ledger / "pending").read_text(), "new\n")
                (ledger / "events.jsonl").write_text("one\n")

    def test_no_other_folder_can_take_the_place_of_a_fixed_one(self):
        script = 'mv "$1" "$1-away" 2>/dev/null && mkdir -p "$2" && echo two > "$2/code"; true'
        for tool in TOOLS:
            with self.subTest(tool):
                for above in (self.project, self.project.parent, self.project.parent.parent):
                    self.run_in_wall(tool, script, above, self.project)
                    self.assertEqual((self.project / "code").read_text(), "one\n")

    def test_a_second_mount_of_the_disk_is_read_only_too(self):
        second = self.away / "second" / "apple"
        put(second / "code", "one\n")
        with mock.patch.object(wall, "_copies", side_effect=lambda place, mounts: [second] if place == self.project else []):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1/code"; echo two > "$1/code"; cat "$1/code"', second), "one\none\n")

    def test_a_ledger_that_leads_to_another_folder_stops_the_start(self):
        for name in ("ledger", ""):
            place = self.project / ".basicly" / name
            away = self.root / f"away{name}"
            place.rename(away)
            place.symlink_to(away)
            for tool in TOOLS:
                with self.subTest(tool):
                    with self.assertRaisesRegex(SourceError, f"{place} is a link, and the tool could write where it leads"):
                        wall.around("sh", "dash", tool, fixed=self.fixed)
            place.unlink()
            away.rename(place)

    def test_a_private_folder_in_a_fixed_folder_stays_hidden(self):
        put(self.project / ".basicly-local" / "memory.md", "private\n")
        os.chdir(self.project)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'cat "$1/code" "$1/.basicly-local/memory.md" 2>/dev/null; true', self.project), "one\n")

    def test_a_session_in_a_fixed_folder_changes_no_git_data_there(self):
        source = self.root / "source"
        put(source / "code", "one\n")
        git(source, "init", "-q", "-b", "main")
        git(source, "add", ".")
        git(source, "commit", "-q", "-m", "one")
        inner = self.project / "inner"
        git(self.project, "submodule", "--quiet", "add", str(source), "inner")
        git(self.project, "commit", "-q", "-m", "two")
        before = git(self.project, "rev-parse", "HEAD"), git(inner, "rev-parse", "HEAD")
        for place in (self.project, self.lane, inner):
            os.chdir(place)
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertTrue(self.run_in_wall(tool, "git log --format=%s").startswith(("one\n", "two\n")))
                    self.assertEqual(self.run_in_wall(tool, "git commit --allow-empty -qm two 2>/dev/null || echo refused"), "refused\n")
        self.assertEqual((git(self.project, "rev-parse", "HEAD"), git(inner, "rev-parse", "HEAD")), before)

    def test_a_folder_that_holds_the_home_or_the_cache_is_refused(self):
        for folder in (self.root, self.home, self.home / ".cache"):
            folder.mkdir(exist_ok=True)
            for tool in TOOLS:
                with self.subTest(tool):
                    with self.assertRaisesRegex(SourceError, f"cannot hold {folder} read-only, because the tool must write in .*, which is in it"):
                        wall.around("sh", "dash", tool, fixed=[folder])

    def test_a_folder_that_the_wall_hides_is_not_shown_again(self):
        put(self.home / ".claude-other" / "project" / "memory.md", "private\n")
        self.fixed = [self.home / ".claude-other" / "project", self.root / ".basicly-local" / "orchestrator"]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'cat "$@" 2>/dev/null; true', *(folder / "memory.md" for folder in self.fixed)), "")

    def test_a_start_without_fixed_folders_has_the_same_wall_as_before(self):
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(wall.around("sh", "dash", tool), wall.around("sh", "dash", tool, fixed=[self.root / "gone"]))

    def test_the_start_of_each_tool_passes_the_folders_to_the_wall(self):
        with mock.patch.object(codex, "_run") as ran, mock.patch.object(wall, "check"):
            codex.start(None, None, lambda thread: None, fixed=self.fixed)
        self.assertIn(("--ro-bind", str(self.project)), [*zip(ran.call_args.args[0], ran.call_args.args[0][1:])])
        with mock.patch.object(copilot, "_open") as opened, mock.patch.object(wall, "check"), mock.patch("sys.stderr"):
            copilot.start("plum", None, lambda session: None, fixed=self.fixed)
        self.assertIn(("--ro-bind", str(self.project)), [*zip(opened.call_args.args[0], opened.call_args.args[0][1:])])
        with mock.patch.object(codex, "_run") as ran, mock.patch.object(wall, "check"):
            codex.attach("plum", None, fixed=self.fixed)
        self.assertIn(("--ro-bind", str(self.project)), [*zip(ran.call_args.args[0], ran.call_args.args[0][1:])])
        with mock.patch.object(copilot, "_open") as opened, mock.patch.object(wall, "check"), mock.patch.object(copilot, "_one", return_value=self.desk):
            copilot.attach("plum", None, fixed=self.fixed)
        self.assertIn(("--ro-bind", str(self.project)), [*zip(opened.call_args.args[0], opened.call_args.args[0][1:])])

    def test_the_limits_of_codex_open_the_tracker_only_when_it_can_write(self):
        rule = f'{json.dumps(str(self.project / ".basicly" / "ledger"))}="write"'
        with mock.patch.object(wall, "check"):
            self.assertIn(rule, " ".join(codex._command(None, fixed=self.fixed)))
            self.assertNotIn(rule, " ".join(codex._command("read-only", fixed=self.fixed)))

    def test_a_mount_of_a_part_of_a_fixed_folder_is_read_only_too(self):
        put(self.project / "src" / "f", "one\n")
        data, second, tracker = self.temporary / "data", self.temporary / "second", self.temporary / "tracker"
        put(data / "f", "one\n")
        for folder in (second, tracker, self.project / "data"):
            folder.mkdir()
        mounts = ((self.project / "src", second), (data, self.project / "data"), (self.project / ".basicly" / "ledger", tracker))
        outer = ["bwrap", "--dev-bind", "/", "/", *(part for source, target in mounts for part in ("--bind", str(source), str(target)))]
        change = 'for place; do echo two 2>/dev/null > "$place/f" && echo "$place"; done; true'
        places = [second, data, self.project / "data", self.project / "src"]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, change, *places, tracker), f"{tracker}\n")
                self.assertEqual([(place / "f").read_text() for place in (data, self.project / "src")], ["one\n", "one\n"])

    def test_the_mount_on_top_decides_which_other_mounts_are_read_only(self):
        parent, second, other, late = self.project.parent, self.root / "second", self.root / "other", self.root / "late"
        gone = self.root / "gone"
        for folder in (second, other / "sub", late, self.project / "data", gone / "sub"):
            folder.mkdir(parents=True)
        put(late / "f", "one\n")
        outer = ["bwrap", "--dev-bind", "/", "/"]
        for option, *places in (("--bind", parent, second), ("--bind", parent, parent), ("--tmpfs", parent), ("--bind", parent, parent), ("--bind", other, self.project / "data"), ("--bind", other, self.project / "data" / "sub"), ("--bind", late, self.project / "data"), ("--bind", self.project, gone / "sub"), ("--tmpfs", gone)):
            outer += [option, *map(str, places)]
        for tool in TOOLS:
            with self.subTest(tool):
                planned = self.plan(outer, tool)
                self.assertEqual(planned.stderr, "")
                command = json.loads(planned.stdout)
                held = {place for option, place in zip(command, command[1:]) if option == "--ro-bind"}
                self.assertLessEqual({*map(str, (self.project, second / "apple", late))}, held)
                self.assertFalse({str(other), str(gone / "sub")} & held)

    def test_a_part_of_a_fixed_folder_in_its_tracker_is_read_only(self):
        put(self.project / "src" / "f", "one\n")
        inner = self.project / ".basicly" / "ledger" / "src"
        inner.mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(self.project / "src"), str(inner)]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, '(echo two > "$1/f") 2>/dev/null || echo refused; echo two > "$1/../new" && echo written', inner), "refused\nwritten\n")

    def test_an_outside_folder_in_the_tracker_stays_writable(self):
        outside, inner = self.away / "outside", self.project / ".basicly" / "ledger" / "outside"
        outside.mkdir()
        inner.mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(outside), str(inner)]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, 'for place; do echo two > "$place/new" && echo "$place"; done', outside, inner), f"{outside}\n{inner}\n")

    def test_a_part_of_a_fixed_folder_that_is_in_a_tracker_is_read_only(self):
        inner, second = self.project / ".basicly" / "ledger" / "inner", self.away / "second"
        put(inner / "src" / "f", "one\n")
        outside = self.away / "outside"
        for folder in (second, outside, inner / "data"):
            folder.mkdir()
        self.fixed = [self.project, inner]
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(inner / "src"), str(second), "--bind", str(outside), str(inner / "data")]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, 'for place; do (echo two > "$place/new") 2>/dev/null || echo refused; done', second, outside), "refused\nrefused\n")

    def test_a_system_folder_in_a_fixed_folder_leaves_the_system_as_it_is(self):
        (self.project / "proc").mkdir()
        put(self.project / "masked", "")
        outer = ["bwrap", "--dev-bind", "/", "/", "--dev-bind", "/proc", str(self.project / "proc"), "--dev-bind", "/dev/null", str(self.project / "masked")]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, 'echo one > /dev/null && echo written; grep -E "^[^ ]+ [^ ]+ [^ ]+ / /(proc|dev|dev/null) ro" /proc/self/mountinfo; true'), "written\n")

    def test_the_tracker_of_a_project_in_another_one_stays_writable_when_it_is_a_mount(self):
        inner, store = self.project / "inner", self.away / "store"
        put(inner / ".basicly" / "ledger" / "events.jsonl", "one\n")
        store.mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(store), str(inner / ".basicly" / "ledger")]
        self.fixed = [self.project, inner]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_below(outer, tool, 'for place; do (echo two > "$place/new") 2>/dev/null && echo "$place"; done; true', store, inner / ".basicly" / "ledger", inner), f"{store}\n{inner / '.basicly' / 'ledger'}\n")

    def test_a_tracker_that_is_a_part_of_another_fixed_folder_stops_the_start(self):
        other = self.root / "team" / "pear"
        (other / "src").mkdir(parents=True)
        self.fixed = [self.project, other]
        ledger = self.project / ".basicly" / "ledger"
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(other / "src"), str(ledger)]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertIn(f"SourceError: the tracker folder {ledger} is a mount of a part of {other}", self.plan(outer, tool).stderr)

    def test_a_tracker_that_is_a_fixed_folder_in_another_tracker_stops_the_start(self):
        inner, other = self.project / ".basicly" / "ledger" / "inner", self.root / "team" / "pear"
        inner.mkdir()
        (other / ".basicly" / "ledger").mkdir(parents=True)
        self.fixed = [self.project, inner, other]
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(inner), str(other / ".basicly" / "ledger")]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertIn(f"SourceError: the tracker folder {other / '.basicly' / 'ledger'} is a mount of a part of {inner}", self.plan(outer, tool).stderr)

    def test_a_mount_list_without_a_root_stops_the_start(self):
        table = self.away / "mountinfo"
        table.write_text("5 4 8:1 / /somewhere rw - ext4 /dev/sda rw\n")
        with mock.patch.object(wall, "MOUNTS", table):
            for tool in TOOLS:
                with self.subTest(tool), self.assertRaisesRegex(SourceError, "names no root folder"):
                    wall.around("sh", "dash", tool)

    def test_many_mounts_are_read_once(self):
        rows = [f"{number + 9} 8 9:{number} / /somewhere/{number} rw - tmpfs none rw" for number in range(400)]
        table = self.away / "mountinfo"
        table.write_text("\n".join(["8 7 8:1 / / rw - ext4 /dev/sda rw", *rows]))
        with mock.patch.object(wall, "MOUNTS", table), mock.patch.object(wall, "_on_top", wraps=wall._on_top) as walked:
            wall.around("sh", "dash", TOOLS[0], fixed=self.fixed)
        self.assertEqual(walked.call_count, 401)

    def test_a_broken_repository_on_the_list_holds_no_repository_above_it(self):
        broken = self.root / "team" / "broken"
        (broken / ".git").mkdir(parents=True)
        git(self.root, "init", "-q", "-b", "main")
        self.assertEqual(wall._fixed([broken], "codex"), [broken])

    def test_a_hidden_cache_folder_that_is_mounted_in_a_fixed_folder_stays_hidden_in_the_cache(self):
        cache = self.root / "shelf"
        put(cache / "claude-other" / "f", "private\n")
        (self.project / "data").mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/", "--bind", str(cache / "claude-other"), str(self.project / "data")]
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_below(outer, tool, 'cat "$1/code"; cat "$2/f" 2>/dev/null; true', self.project, cache / "claude-other"), "one\n")

    def test_a_listed_link_that_the_tool_could_replace_stops_the_start(self):
        link = self.root / "team" / "link"
        link.symlink_to(self.project)
        for tool in TOOLS:
            with self.subTest(tool), self.assertRaisesRegex(SourceError, f"the project folder {link} goes through the link {link}, which the tool could replace"):
                wall.around("sh", "dash", tool, fixed=[link])

    def test_a_fixed_folder_in_the_tracker_of_another_one_stays_fixed(self):
        inner = self.project / ".basicly" / "ledger" / "inner"
        put(inner / "code", "one\n")
        self.fixed = [inner, self.project]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, '(echo two > "$1/code") 2>/dev/null || echo refused; echo new > "$1/../new" && echo written', inner), "refused\nwritten\n")
                self.assertEqual((inner / "code").read_text(), "one\n")

    def test_a_hidden_folder_of_a_chosen_cache_is_not_shown_again(self):
        cache = self.root / "shelf"
        for name in ("code", ".basicly/ledger/events.jsonl"):
            put(cache / "claude-other" / "project" / name, "private\n")
        self.fixed = [cache / "claude-other" / "project"]
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1/code" "$1/.basicly/ledger/events.jsonl" 2>/dev/null; true', self.fixed[0]), "")

    def test_a_worktree_on_the_list_protects_the_git_data_of_its_repository(self):
        self.fixed = [self.lane]
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'for name in hooks/post-checkout worktrees/lane/HEAD; do (echo two > "$1/$name") 2>/dev/null && echo "$name"; done; git -C "$2" log --format=%s', self.project / ".git", self.lane), "one\n")
                self.assertFalse((self.project / ".git" / "hooks" / "post-checkout").exists())

    def test_a_tracker_that_is_a_file_stops_the_start(self):
        ledger = self.project / ".basicly" / "ledger"
        shutil.rmtree(ledger)
        ledger.touch()
        for tool in TOOLS:
            with self.subTest(tool), self.assertRaisesRegex(SourceError, f"{ledger} is not a folder"):
                wall.around("sh", "dash", tool, fixed=self.fixed)

    def test_a_folder_that_the_tool_needs_to_write_cannot_be_in_a_fixed_folder(self):
        for tool, name in zip(TOOLS, ("CODEX_HOME", "COPILOT_HOME")):
            place = self.project / "own"
            place.mkdir(exist_ok=True)
            with self.subTest(tool), mock.patch.dict(os.environ, {name: str(place)}), self.assertRaisesRegex(SourceError, f"cannot hold {self.project} read-only, because the tool must write in {place}"):
                wall.around("sh", "dash", tool, fixed=self.fixed)
            with self.subTest(tool, temporary=True), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(place)), self.assertRaisesRegex(SourceError, f"the tool must write in {place}"):
                wall.around("sh", "dash", tool, fixed=self.fixed)
