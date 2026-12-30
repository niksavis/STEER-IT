import contextlib
import io
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, control, copilot, facts, reach, repository, resolver, up, wall
from steer_it.session import SourceError
from tests.test_repository import clean, git, put
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)


@unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
class OwnView(Workspace):
    def setUp(self):
        super().setUp()
        self.fill(self.root)

    def fill(self, root):
        self.work = root
        git(root, "init", "-q", "-b", "main")
        put(root / ".gitignore", "*\n")
        git(root, "add", "--force", ".gitignore")
        git(root, "commit", "-q", "-m", "workspace")
        for name in ("AGENTS.md", ".env", ".facts-private.md", ".beads/issues.jsonl"):
            put(root / name, "private\n")
        self.apple, self.pear = root / "apple", root / "pear"
        for project in (self.apple, self.pear):
            put(project / "code", f"{project.name}\n")
            put(project / ".gitignore", ".env\n.basicly-local\n")
            git(project, "init", "-q", "-b", "main")
            git(project, "add", ".")
            git(project, "commit", "-q", "-m", project.name)
            git(project, "worktree", "add", "-q", str(root / f"{project.name}.worktrees" / "lane"))
        self.lane = root / "apple.worktrees" / "lane"
        for project in (self.pear, root / "pear.worktrees" / "lane"):
            for name in (".env", ".basicly-local/notes.md", ".basicly/ledger/events.jsonl"):
                put(project / name, "private\n")
        self.neighbour = [path for place in (self.pear, root / "pear.worktrees") for path in place.rglob("*") if path.is_file()]
        self.above = [root / name for name in ("AGENTS.md", ".env", ".facts-private.md", ".beads/issues.jsonl", ".steer-it/workspace.toml", ".git/config", ".basicly-local/orchestrator/memory.md")]

    def run_in_wall(self, tool, script, *paths):
        command = wall.around("sh", "dash", tool)
        handles = [int(value) for option, value in zip(command, command[1:]) if option in ("--file", "--ro-bind-data")]
        try:
            return subprocess.run([*command, "-c", script, "sh", *map(str, paths)], env=clean(), capture_output=True, text=True, pass_fds=handles).stdout
        finally:
            for handle in handles:
                os.close(handle)

    def readable(self, tool, *paths):
        return self.run_in_wall(tool, 'for file; do (cat "$file" >/dev/null) 2>/dev/null && echo "$file"; done; true', *paths)

    def refused(self, advice):
        for tool in TOOLS:
            with self.subTest(tool), self.assertRaisesRegex(SourceError, advice):
                wall.around("sh", "dash", tool)

    def test_a_session_sees_its_own_repository_and_nothing_else_of_the_workspace(self):
        self.assertGreater(len(self.neighbour), 20)
        for start in (self.apple, self.lane):
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(tool, start=start.name):
                    self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.apple / "code", self.lane / "code"), f"{self.apple / 'code'}\n{self.lane / 'code'}\n")
                    self.assertEqual(self.run_in_wall(tool, 'ls -A "$1" | grep -E "apple|pear"; git worktree list | wc -l', self.work).split(), ["apple", "apple.worktrees", "2"])

    def test_a_session_knows_that_the_tasks_of_its_project_are_outside(self):
        put(self.work / resolver.FILE, '[[project]]\npath = "apple"\n\n[[project]]\npath = "pear"\n')
        put(self.pear / ".basicly-tracker.toml", "")
        for start, known in ((self.apple, True), (self.lane, True), (self.pear, False)):
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(tool, start=start.name), mock.patch.dict(os.environ, {reach.MARK: "old"}):
                    self.assertEqual(self.run_in_wall(tool, f'echo "${reach.MARK}"'), f"{self.apple / '.git'}\n" if known else "\n")

    def test_git_works_in_the_project_and_in_its_worktree(self):
        for start in (self.apple, self.lane):
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(tool, start=start.name):
                    name = f"{start.name}-{tool}"
                    self.assertEqual(self.run_in_wall(tool, 'echo more > "$1" && git add "$1" && git commit -qm "$1" && git log -1 --format=%s', name), f"{name}\n")
                    self.assertEqual(git(start, "log", "-1", "--format=%s"), f"{name}\n")

    def test_what_appears_after_the_start_stays_unseen(self):
        os.chdir(self.apple)
        late = [self.work / "late" / ".basicly-local" / "notes.md", self.work / "apple.worktrees" / "late" / "code", self.work / "late.md"]
        for tool in TOOLS:
            with self.subTest(tool):
                command = wall.around("sh", "dash", tool)
                for path in late:
                    put(path, "private\n")
                shown = subprocess.run([*command, "-c", 'for file; do cat "$file" 2>/dev/null; done; true', "sh", *map(str, late)], capture_output=True, text=True).stdout
                self.assertEqual(shown, "")

    def test_a_new_file_beside_the_project_is_refused_and_not_lost(self):
        os.chdir(self.apple)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'for place in "$1/new" "$1/apple.worktrees/new"; do (echo work > "$place") 2>/dev/null || echo refused; done', self.work), "refused\nrefused\n")

    def test_a_folder_without_a_repository_shows_only_itself(self):
        desk = self.work / "desk"
        put(desk / "note", "one\n")
        os.chdir(desk)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.apple / "code", desk / "note"), f"{desk / 'note'}\n")

    def test_a_project_that_lost_its_git_data_does_not_open_the_workspace(self):
        (self.apple / ".git").rename(self.apple / "moved")
        os.chdir(self.apple)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.apple / "code"), f"{self.apple / 'code'}\n")

    def test_git_data_that_names_another_folder_stops_the_start(self):
        kept = self.apple / ".git"
        kept.rename(self.apple / "moved")
        os.chdir(self.apple)
        lane = self.pear / ".git" / "worktrees" / "lane"
        forged = self.apple / "forged" / "worktrees" / "lane"
        put(forged / "HEAD", "ref: refs/heads/main\n")
        put(forged / "commondir", f"{self.pear / '.git'}\n")
        put(forged / "gitdir", f"{kept}\n")
        for target in (self.pear / ".git", self.work / ".git", lane, forged):
            kept.write_text(f"gitdir: {target}\n")
            with self.subTest(target.name):
                self.refused(f"the Git data of apple is in {target}, which does not name this folder as its own")
            kept.unlink()
        kept.symlink_to(self.pear / ".git")
        self.refused(f"apple/.git is a link to {self.pear / '.git'}, which the tool could replace")
        kept.unlink()
        (self.apple / "moved").rename(kept)
        put(kept / "commondir", f"{self.pear / '.git'}\n")
        self.refused("which does not name this folder as its own")

    def test_a_forged_worktree_entry_opens_no_other_repository(self):
        os.chdir(self.apple)
        entry = self.apple / ".git" / "worktrees" / "forged"
        for target in (self.pear, self.work / "pear.worktrees" / "lane"):
            put(entry / "gitdir", f"{target / '.git'}\n")
            with self.subTest(target.name):
                self.refused("lists the worktree .*, but that folder belongs to another worktree")
        plain = self.work / "plain"
        put(plain / "note", "private\n")
        put(entry / "gitdir", f"{plain / '.git'}\n")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, plain / "note"), "")

    def test_a_link_in_the_list_of_worktrees_opens_no_other_repository(self):
        os.chdir(self.apple)
        lists = self.apple / ".git" / "worktrees"
        for target in (self.pear / ".git" / "worktrees" / "lane", self.lane):
            self.assertEqual(self.run_in_wall(TOOLS[0], 'ln -s "$1" .git/worktrees/x && echo made', target), "made\n")
            with self.subTest(target.name):
                if (target / "gitdir").is_file():
                    self.refused("the entry .*/x in the Git folder of apple goes through a link")
            (lists / "x").unlink()
        lists.rename(self.apple / ".git" / "kept")
        lists.symlink_to(self.pear / ".git" / "worktrees")
        self.refused("the entry .*/lane in the Git folder of apple goes through a link")

    def inner_repository(self, separate):
        inner = self.pear / "inner"
        put(inner / "code", "inner\n")
        (self.pear / ".git" / "modules").mkdir(exist_ok=True)
        git(inner, "init", "-q", "-b", "main", *(["--separate-git-dir", str(self.pear / ".git" / "modules" / "inner")] if separate else []))
        if separate:
            git(inner, "config", "core.worktree", str(inner))
        git(inner, "add", ".")
        git(inner, "commit", "-q", "-m", "inner")
        os.chdir(inner)
        return inner

    def test_a_session_in_an_inner_repository_cannot_open_the_project_around_it(self):
        for separate in (False, True):
            inner = self.inner_repository(separate)
            for tool in TOOLS:
                with self.subTest(tool, separate=separate):
                    self.assertEqual(self.readable(tool, *self.neighbour, inner / "code"), f"{inner / 'code'}\n")
                    self.assertEqual(self.run_in_wall(tool, 'head=$(git rev-parse --absolute-git-dir)/HEAD; (rm -rf .git; mv .git away; rm -f "$head") 2>/dev/null; test -e .git && echo there'), "there\n")
                    self.refused("the Git data of .*/pear/inner is no repository, so the tool would see the project .*/pear around it")
                    if separate:
                        put(self.pear / ".git" / "modules" / "inner" / "HEAD", "ref: refs/heads/main\n")
                    else:
                        git(inner, "init", "-q", "-b", "main")
            shutil.rmtree(inner)

    def test_a_lost_marker_of_a_worktree_in_another_project_stays(self):
        os.chdir(self.apple)
        lane = self.pear / "lane"
        git(self.apple, "worktree", "add", "-q", "-b", "second", str(lane))
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, '(rm "$1" || mv "$1" away) 2>/dev/null; cat "$1" | wc -l', lane / ".git"), "1\n")

    def test_a_git_link_stops_the_start(self):
        (self.apple / ".git").rename(self.apple / "moved")
        (self.apple / ".git").symlink_to("moved")
        os.chdir(self.apple)
        self.refused("apple/.git is a link to .*/apple/moved, which the tool could replace")

    def test_a_replaced_folder_of_a_variable_opens_no_project(self):
        os.chdir(self.apple)
        for name, tools in (("CODEX_HOME", TOOLS[:1]), ("COPILOT_HOME", TOOLS[1:]), ("XDG_CACHE_HOME", TOOLS)):
            deep = self.home / "tools" / name
            deep.mkdir(parents=True)
            (deep / "own").symlink_to(self.pear)
            with mock.patch.dict(os.environ, {name: str(deep / "own")}):
                for tool in tools:
                    with self.subTest(name, tool=tool), self.assertRaisesRegex(SourceError, "goes through the link .*/own, which the tool could replace"):
                        wall.around("sh", "dash", tool)
        usual = self.home / ".cache"
        if usual.is_dir():
            usual.rmdir()
        usual.symlink_to(self.home / "tools" / "XDG_CACHE_HOME" / "own")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / "other")}):
            self.refused("the cache folder .*/.cache goes through the link .*/own, which the tool could replace")
        self.assertFalse((self.pear / "copilot").exists())
        usual.unlink()
        late = self.home / "tools" / "late"
        late.symlink_to(self.pear)
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(late / "new")}):
            self.refused("the cache folder .*/late/new goes through the link .*/late, which the tool could replace")
        self.assertFalse((self.pear / "new").exists())

    def test_a_second_mount_of_a_part_of_the_workspace_is_closed(self):
        os.chdir(self.apple)
        places = [self.away / name for name in ("pear", "file", "apple")]
        for place in places:
            place.write_text("") if place.name == "file" else place.mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/"]
        for source, place in zip((self.pear, self.pear / ".env", self.apple), places):
            outer += ["--bind", str(source), str(place)]
        real = wall._mounts()
        added = [wall.Mount(f"new{number}", wall._mount_of(place, real).number, *wall._real(source, real), place) for number, (source, place) in enumerate(zip((self.pear, self.pear / ".env", self.apple), places))]
        for tool in TOOLS:
            with self.subTest(tool), mock.patch.object(wall, "_mounts", return_value=[*real, *added]):
                command = wall.around("sh", "dash", tool)
                script = 'for file; do (cat "$file" >/dev/null) 2>/dev/null && test -s "$file" && echo "$file"; done; true'
                names = [places[0] / ".env", places[0] / "code", places[1], places[2] / "code"]
                shown = subprocess.run([*outer, *command[4:], "-c", script, "sh", *map(str, names)], capture_output=True, text=True).stdout.split()
                self.assertLessEqual({*shown}, {str(places[2] / "code")})
                self.assertEqual({(option, place) for option, place in zip(command, command[1:]) if place in map(str, places)}, {("--tmpfs", str(places[0])), (os.devnull, str(places[1])), ("--remount-ro", str(places[0]))})
                with mock.patch.dict(os.environ, {wall.HOMES[{TOOLS[0]: "codex", TOOLS[1]: "copilot"}[tool]][0]: str(places[0])}), self.assertRaisesRegex(SourceError, "second mount of a folder in the workspace, which STEER-IT hides, and dash needs a folder in it"):
                    wall.around("sh", "dash", tool)
                with mock.patch.object(wall, "_settings", return_value=places[0]), self.assertRaisesRegex(SourceError, "second mount of a folder in the workspace"):
                    wall.around("sh", "dash", tool)

    def test_a_workspace_in_the_cache_folder_stops_the_start(self):
        os.chdir(self.apple)
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work)}), mock.patch.object(wall, "_cache_folders", return_value=[self.work]):
            self.refused("the workspace .* is in the cache folder .*, which STEER-IT replaces with an empty one")

    def test_a_submodule_with_a_sparse_checkout_starts(self):
        inner = self.inner_repository(True)
        git(inner, "config", "extensions.worktreeConfig", "true")
        git(inner, "config", "--unset", "core.worktree")
        self.refused("Look at .*/pear/inner/.git first, .* run git config core.worktree .*/pear/inner there")
        put(self.pear / ".git" / "modules" / "inner" / "config.worktree", f"[core]\n\tworktree = {inner}\n")
        for value in ("true", "yes", "1"):
            git(inner, "config", "--file", str(self.pear / ".git" / "modules" / "inner" / "config"), "extensions.worktreeConfig", value)
            for tool in TOOLS:
                with self.subTest(tool, value=value):
                    self.assertEqual(self.run_in_wall(tool, "git log --format=%s"), "inner\n")

    def test_the_folder_around_a_separate_git_folder_stays_closed(self):
        store, plain = self.work / "store", self.work / "plain"
        put(store / "note", "private\n")
        put(plain / "code", "one\n")
        git(plain, "init", "-q", "-b", "main", "--separate-git-dir", str(store / ".git"))
        git(plain, "config", "core.worktree", str(plain))
        os.chdir(plain)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, store / "note", plain / "code"), f"{plain / 'code'}\n")
        put(plain / ".basicly-local" / "notes.md", "private\n")
        git(plain, "add", "code")
        git(plain, "commit", "-q", "-m", "plain")
        lane = self.work / "plain.worktrees" / "lane"
        git(plain, "worktree", "add", "-q", str(lane))
        os.chdir(lane)
        for tool in TOOLS:
            with self.subTest(tool, start="lane"):
                self.assertEqual(self.readable(tool, store / "note", plain / ".basicly-local" / "notes.md", plain / "code", lane / "code"), f"{plain / 'code'}\n{lane / 'code'}\n")

    def test_a_renamed_git_folder_of_another_project_gets_no_command(self):
        other, data = self.work / "other", self.work / "data"
        put(other / "code", "private\n")
        git(other, "init", "-q", "-b", "main", "--separate-git-dir", str(data))
        git(other, "config", "core.worktree", str(other))
        (self.apple / ".git").rename(self.apple / "moved")
        put(self.apple / ".git", f"gitdir: {data}\n")
        os.chdir(self.apple)
        self.refused("Look at .*/apple/.git: a tool could have changed it")

    def test_the_advice_for_forged_git_data_names_no_command(self):
        (self.apple / ".git").rename(self.apple / "moved")
        os.chdir(self.apple)
        for target in (self.pear / ".git", self.pear / ".git" / "worktrees" / "lane"):
            put(self.apple / ".git", f"gitdir: {target}\n")
            for tool in TOOLS:
                with self.subTest(tool, target=target.name), self.assertRaises(SourceError) as stopped:
                    wall.around("sh", "dash", tool)
                self.assertNotIn("core.worktree", str(stopped.exception))

    def test_a_submodule_of_the_workspace_sees_its_own_history_only(self):
        source = self.away / "source"
        put(source / "code", "one\n")
        git(source, "init", "-q", "-b", "main")
        git(source, "add", ".")
        git(source, "commit", "-q", "-m", "one")
        git(self.work, "submodule", "--quiet", "add", "--force", str(source), "inner")
        git(self.work, "commit", "-q", "-m", "submodule")
        os.chdir(self.work / "inner")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log --format=%s"), "one\n")
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above), "")

    def test_a_worktree_of_a_repository_without_a_main_folder_works(self):
        bare, lane = self.work / "plum.git", self.work / "plum.worktrees" / "lane"
        git(self.work, "clone", "-q", "--bare", str(self.apple), str(bare))
        git(bare, "worktree", "add", "-q", str(lane), "main")
        os.chdir(lane)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log --format=%s"), "apple\n")
                self.assertEqual(self.readable(tool, *self.neighbour, self.apple / "code"), "")

    def test_a_state_folder_in_the_project_cannot_be_moved_away(self):
        os.chdir(self.apple)
        state = self.apple / "deep" / "inner" / "state"
        state.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state)}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'for place; do mv "$place" "$place-away" 2>/dev/null && echo "$place"; done; true', state.parent, state.parent.parent), "")

    def test_a_workspace_in_the_home_folder_is_closed_too(self):
        root = self.home / "development"
        put(root / ".steer-it" / "workspace.toml", "")
        put(root / ".basicly-local" / "orchestrator" / "memory.md", "private\n")
        self.fill(root)
        put(self.home / "notes" / "one", "private\n")
        self.assertGreater(len(self.neighbour), 20)
        (self.root / ".steer-it" / "workspace.toml").unlink()
        os.chdir(self.apple)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.apple / "code", self.home / "notes" / "one"), f"{self.apple / 'code'}\n")

    def commit_in_the_workspace(self):
        for name in ("docs/one.md", "docs/deep/two.md", "mixed/three.md", "changed.md"):
            put(self.work / name, "one\n")
        (self.work / "link").symlink_to("docs/one.md")
        put(self.work / "mixed" / "notes.md", "private\n")
        put(self.work / "mixed" / "nested" / "code", "private\n")
        put(self.work / ".basicly" / "ledger" / "events.jsonl", "one\n")
        git(self.work, "add", "--force", "docs", "mixed/three.md", "changed.md", "link")
        git(self.work, "commit", "-q", "-m", "files")
        put(self.work / "changed.md", "two\n")
        os.chdir(self.work)

    def test_a_start_at_the_workspace_shows_what_git_holds_and_no_other_file(self):
        self.commit_in_the_workspace()
        shown = [self.work / name for name in ("docs/one.md", "docs/deep/two.md", "mixed/three.md", "link", ".gitignore", ".git/config", ".basicly/ledger/events.jsonl", ".steer-it/workspace.toml", "changed.md")]
        closed = [*self.neighbour, *(path for path in self.above if path not in shown), self.apple / "code", *(self.work / name for name in ("mixed/notes.md", "mixed/nested/code"))]
        self.assertGreater(len(closed), 25)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *shown, *closed), "".join(f"{path}\n" for path in shown))

    def git_data(self, place):
        return {str(path): path.read_bytes() for path in place.rglob("*") if path.is_file()}

    def outside(self, *words):
        return subprocess.run(["git", *words], cwd=self.work, env=clean(), capture_output=True, text=True).returncode

    def test_a_session_at_the_workspace_reads_git_and_writes_only_the_ledger(self):
        self.commit_in_the_workspace()
        before = self.git_data(self.work / ".git")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git status --short -uno && git log -1 --format=%s && echo more >> docs/one.md && git diff --stat | grep -c one.md; (echo two >> .basicly/ledger/events.jsonl) && echo written; (echo work > new.md) 2>/dev/null || echo refused"), "files\n1\nwritten\nrefused\n")
                put(self.work / "docs" / "one.md", "one\n")
        self.assertEqual(self.git_data(self.work / ".git"), before)

    def test_work_that_is_not_committed_stays_after_a_git_switch_in_the_session(self):
        self.commit_in_the_workspace()
        git(self.work, "branch", "old", "HEAD~1")
        before = self.git_data(self.work / ".git")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'for words in "switch old" "reset -q old" "merge -q old --no-ff" "add changed.md" "commit -qam session" "update-ref HEAD old" "config a.b c" "worktree add -q ../late"; do git $words 2>/dev/null && echo "$words"; done; true'), "")
                self.assertEqual(self.git_data(self.work / ".git"), before)
        self.assertNotEqual(self.outside("switch", "old"), 0)
        self.assertEqual((self.work / "changed.md").read_text(), "two\n")

    def test_a_commit_of_the_person_during_the_session_is_not_taken_back(self):
        self.commit_in_the_workspace()
        for tool in TOOLS:
            with self.subTest(tool):
                command = wall.around("sh", "dash", tool)
                handles = [int(value) for option, value in zip(command, command[1:]) if option == "--ro-bind-data"]
                put(self.work / "changed.md", f"{tool}\n")
                put(self.work / "mixed" / f"{tool}.md", "new\n")
                git(self.work, "add", "--force", "changed.md", f"mixed/{tool}.md")
                git(self.work, "commit", "-q", "-m", tool)
                subprocess.run([*command, "-c", "echo more >> docs/one.md; git commit -qam session"], env=clean(), capture_output=True, pass_fds=handles)
                for handle in handles:
                    os.close(handle)
                self.assertEqual(git(self.work, "log", "-1", "--format=%s"), f"{tool}\n")
                self.assertEqual(git(self.work, "show", f"HEAD:mixed/{tool}.md", "HEAD:changed.md"), f"new\n{tool}\n")

    def test_a_submodule_of_the_workspace_is_not_shown_as_deleted(self):
        self.commit_in_the_workspace()
        git(self.work, "submodule", "--quiet", "add", "--force", str(self.pear), "inner")
        git(self.work, "commit", "-q", "-m", "submodule")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git status --short -uno; ls -A inner; git ls-files --stage inner | cut -c1-6"), "160000\n")

    def test_a_start_in_a_worktree_of_the_workspace_is_refused(self):
        self.commit_in_the_workspace()
        before = {name: (self.work / ".git" / name).read_bytes() for name in ("HEAD", "index", "config")}
        for number, lane in enumerate((self.work / "lanes" / "one", self.away / "lane")):
            git(self.work, "worktree", "add", "-q", "-b", f"lane{number}", str(lane))
            for listed in ("", '[[project]]\nname = "apple"\npath = "apple"\n'):
                put(self.work / ".steer-it" / "workspace.toml", listed)
                os.chdir(lane)
                with self.subTest(number=number, listed=bool(listed)):
                    self.refused("worktree of the workspace repository .* because (it has a list of projects|(apple|pear)[^ ]* is not part of its repository).* Start it in a project, or in a worktree of a project")
        after = {name: (self.work / ".git" / name).read_bytes() for name in before}
        self.assertEqual(after, before)

    def test_a_worktree_of_a_workspace_with_its_git_folder_elsewhere_is_refused(self):
        self.commit_in_the_workspace()
        marker, data = self.work / ".git", self.away / "data"
        marker.rename(data)
        for layout in ("named", "linked"):
            if layout == "named":
                put(marker, f"gitdir: {data}\n")
            else:
                marker.unlink()
                marker.symlink_to(data)
            lane = self.work / "lanes" / layout
            git(self.work, "worktree", "add", "-q", "-b", layout, str(lane))
            os.chdir(lane)
            with self.subTest(layout):
                self.refused("worktree of the workspace repository .* Start it in a project, or in a worktree of a project")

    def daily_work(self, tool):
        script = """
set -e
main=$(git branch --show-current)
git switch -qc "$1-topic"; echo topic > topic; git add -f topic; git commit -qm topic --author "Other <other@example.com>"
git switch -q "$main"; echo base > base; git add -f base; git commit -qm base
git switch -q "$1-topic"; git rebase -q "$main"
git switch -q "$main"; git cherry-pick "$1-topic" >/dev/null
echo own > own; git add -f own; git commit -qm own
git branch -qD "$1-topic"
git status --short -uno; git log -3 --format="%s %an"
"""
        return self.run_in_wall(tool, script, tool)

    def test_a_worktree_of_a_project_commits_and_rebases(self):
        os.chdir(self.lane)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.daily_work(tool), "own test@example.com\ntopic Other\nbase test@example.com\n")
                self.assertEqual(git(self.apple, "status", "--short", "-uno"), "")
                git(self.lane, "rm", "-q", "--cached", "topic", "base", "own")
                git(self.lane, "commit", "-q", "-m", "removed")

    def test_a_worktree_of_the_only_repository_commits_and_rebases(self):
        root = self.one_repository()
        for number, lane in enumerate((root / "lanes" / "one", self.away / "lane")):
            git(root, "worktree", "add", "-q", "-b", f"lane{number}", str(lane))
            os.chdir(lane)
            with self.subTest(number=number):
                self.assertEqual(self.daily_work(TOOLS[number]), "own test@example.com\ntopic Other\nbase test@example.com\n")

    def test_the_git_file_of_a_worktree_cannot_be_changed_at_the_workspace(self):
        self.commit_in_the_workspace()
        lane = self.work / "lanes" / "one"
        git(self.work, "worktree", "add", "-q", str(lane))
        before = (lane / ".git").read_text()
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, '(echo planted > "$1") 2>/dev/null || echo refused', lane / ".git"), "refused\n")
                self.assertEqual((lane / ".git").read_text(), before)

    def one_repository(self):
        root = self.away / "solo"
        for name in (".steer-it/workspace.toml", "code", ".env", "deep/code"):
            put(root / name, "")
        put(root / ".basicly-local" / "notes.md", "private\n")
        put(root / ".gitignore", "*\n!code\n")
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "--force", ".gitignore", "code")
        git(root, "commit", "-q", "-m", "solo")
        os.chdir(root)
        return root

    def commits(self, tool):
        return self.run_in_wall(tool, 'echo work >> code; echo work > new.md; git add --force code new.md && git commit -qm "$1" && echo yes; cat .basicly-local/notes.md; true', tool)

    def test_a_workspace_with_one_repository_is_a_project(self):
        root = self.one_repository()
        git(root, "worktree", "add", "-q", str(root / "lanes" / "one"))
        source = self.away / "source"
        put(source / "code", "")
        git(source, "init", "-q", "-b", "main")
        git(source, "add", ".")
        git(source, "commit", "-q", "-m", "one")
        git(root, "submodule", "--quiet", "add", "--force", str(source), "inner")
        git(self.away, "clone", "-q", str(source), str(root / "older"))
        git(root, "submodule", "--quiet", "add", "--force", str(source), "older")
        git(root, "commit", "-q", "-m", "submodules")
        self.assertTrue((root / "older" / ".git").is_dir())
        self.assertEqual(repository.not_one_project(repository.own(root), root), "older is not part of its repository")
        git(root, "submodule", "--quiet", "absorbgitdirs", "older")
        wall._say.cache_clear()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.commits(tool), "yes\n")
                    self.assertEqual((root / "new.md").read_text(), "work\n")
        self.assertEqual(said.getvalue(), "")

    def test_a_workspace_with_another_repository_is_no_project(self):
        root = self.one_repository()
        other = root / "deep" / "other"
        for made in (lambda: put(root / ".steer-it" / "workspace.toml", '[[project]]\nname = "deep"\npath = "deep"\n'), lambda: git(self.away, "init", "-q", str(other)), lambda: git(self.away, "init", "-q", "--bare", str(other)), lambda: put(other / ".git", "gitdir: nowhere\n")):
            made()
            wall._say.cache_clear()
            for tool in TOOLS:
                with self.subTest(tool), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                    wall._say.cache_clear()
                    self.assertEqual(self.commits(tool), "")
                    self.assertRegex(said.getvalue(), "cannot commit, switch or merge, because (it has a list of projects|deep/other is not part of its repository)")
            put(root / ".steer-it" / "workspace.toml", "")
            shutil.rmtree(other, ignore_errors=True)

    def test_a_folder_that_cannot_be_read_counts_as_another_repository(self):
        root = self.one_repository()
        (root / "deep").chmod(0)
        self.addCleanup((root / "deep").chmod, 0o700)
        self.assertEqual(repository.not_one_project(repository.own(root), root), "STEER-IT cannot read deep and so cannot tell if it is another repository")

    def test_a_workspace_with_a_separate_git_folder_starts(self):
        self.commit_in_the_workspace()
        (self.work / ".git").rename(self.away / "data")
        put(self.work / ".git", f"gitdir: {self.away / 'data'}\n")
        git(self.work, "config", "core.worktree", str(self.work))
        put(self.work / ".agents", "one\n")
        git(self.work, "add", "--force", ".agents")
        git(self.work, "commit", "-q", "-m", "agents")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log -1 --format=%s; cat .agents; git commit -q --allow-empty -m session 2>/dev/null || echo refused"), "agents\none\nrefused\n")

    def test_a_file_that_waits_for_a_merge_is_shown_as_the_own_side(self):
        self.commit_in_the_workspace()
        git(self.work, "add", "--update")
        git(self.work, "commit", "-q", "-m", "ours")
        git(self.work, "switch", "-q", "-c", "other", "HEAD~1")
        put(self.work / "changed.md", "theirs\n")
        git(self.work, "commit", "-q", "-a", "-m", "theirs")
        git(self.work, "switch", "-q", "main")
        self.assertNotEqual(self.outside("merge", "other"), 0)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "cat changed.md"), "two\n")

    def test_a_file_with_other_line_ends_is_not_called_changed(self):
        self.commit_in_the_workspace()
        put(self.work / ".gitattributes", "*.ps1 text eol=crlf\n")
        (self.work / "one.ps1").write_bytes(b"one\r\ntwo\r\n")
        git(self.work, "add", "--force", ".gitattributes", "one.ps1")
        git(self.work, "commit", "-q", "-m", "lines")
        self.assertEqual([file.place.name for file in repository.held(self.work)[1]], ["changed.md"])

    def test_a_forged_index_opens_no_private_file(self):
        self.commit_in_the_workspace()
        names = (".facts-private.md", ".env", "pear/code", "pear/.basicly-local/notes.md", ".basicly-local/orchestrator/memory.md", "mixed/notes.md")
        blob = git(self.work, "hash-object", "-w", "--stdin").strip()
        for name in names:
            git(self.work, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
            git(self.work, "update-index", "--assume-unchanged", name)
        with mock.patch.object(wall.repository, "check"), mock.patch.object(wall.repository, "committed", return_value=[]):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'cat "$@" 2>/dev/null; true', *(self.work / name for name in names)), "")

    def test_the_start_names_the_changed_files_that_it_hides(self):
        self.commit_in_the_workspace()
        put(self.work / "login" / "kept.md", "one\n")
        (self.work / "login" / "link").symlink_to("kept.md")
        git(self.work, "add", "--force", "login")
        git(self.work, "commit", "-q", "-m", "shared")
        put(self.work / "login" / "kept.md", "two\n")
        for tool in TOOLS:
            self.assertEqual(self.run_in_wall(tool, "cat login/link; readlink login/link link .agents"), "two\nkept.md\ndocs/one.md\n")
            self.assertNotIn(str(self.work / "login" / "link"), wall.around("sh", "dash", tool))
        wall._say.cache_clear()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            for tool in TOOLS:
                wall.around("sh", "dash", tool)
        self.assertEqual(said.getvalue(), "steer: in this workspace folder the session can read Git, but it cannot commit, switch or merge, because apple is not part of its repository. Do that outside the session.\nsteer: this session sees these files as Git holds them, not as they are on the disk, and cannot change them: changed.md. To show your changes, commit them outside the session, then start it again.\n")

    def test_the_start_prints_no_control_character_of_a_file_name(self):
        self.commit_in_the_workspace()
        name = "odd\x1b[31m.md"
        put(self.work / name, "one\n")
        git(self.work, "add", "--force", name)
        put(self.work / name, "two\n")
        wall._say.cache_clear()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            wall.around("sh", "dash", TOOLS[0])
        self.assertIn("odd?[31m.md", said.getvalue())
        self.assertNotIn("\x1b", said.getvalue())

    def test_the_limit_of_open_files_counts_the_files_that_are_open(self):
        opened = len(os.listdir("/proc/self/fd"))
        with mock.patch.object(repository.resource, "getrlimit", return_value=(opened, opened + repository.SPARE)), self.assertRaisesRegex(SourceError, "open files for the changed files of the workspace, .* or commit your changes"):
            repository._room_for(10, "changed files of the workspace", "commit your changes")

    def test_a_changed_file_is_shown_as_git_holds_it_and_stays_as_it_is(self):
        self.commit_in_the_workspace()
        for name in ("run.sh", "login/kept.md"):
            put(self.work / name, "one\n")
        (self.work / "run.sh").chmod(0o755)
        git(self.work, "add", "--force", "run.sh", "login/kept.md")
        git(self.work, "commit", "-q", "-m", "more")
        own = [self.work / name for name in ("changed.md", "run.sh", "login/kept.md")]
        (self.work / "docs" / "deep" / "two.md").unlink()
        for place in (*own, self.work / "link"):
            place.unlink()
            put(place, "two\n")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "cat changed.md run.sh; test -x run.sh && echo program; readlink link; (echo three > changed.md) 2>/dev/null || echo refused; git status --short -uno -- changed.md run.sh link"), "one\none\nprogram\ndocs/one.md\nrefused\n")
                self.assertEqual(self.run_in_wall(tool, "cat login/kept.md; cat docs/deep/two.md 2>/dev/null; git status --short -uno -- docs/deep"), "two\n D docs/deep/two.md\n")
                self.assertIn("--ro-bind-data", wall.around("sh", "dash", tool))
                self.assertNotIn("--file", wall.around("sh", "dash", tool))
                self.assertEqual([place.read_text() for place in own], ["two\n"] * 3)

    def test_a_setting_that_names_a_neighbour_opens_nothing(self):
        for start in (self.apple, self.lane):
            os.chdir(start)
            git(self.apple, "config", "core.worktree", str(self.pear))
            for tool in TOOLS:
                with self.subTest(tool, start=start.name):
                    self.assertEqual(self.readable(tool, *self.neighbour), "")

    def test_a_private_folder_in_a_tracked_folder_is_never_shown_whole(self):
        self.commit_in_the_workspace()
        put(self.work / "docs" / ".basicly-local" / "agents" / "plum.md", "one\n")
        git(self.work, "add", "--force", "docs")
        git(self.work, "commit", "-q", "-m", "catalog")
        shown = repository.held(self.work)[0]
        self.assertIn(self.work / "docs" / "one.md", shown)
        self.assertFalse({self.work / "docs", self.work / "docs" / ".basicly-local"} & {*shown})

    def test_a_workspace_with_a_private_folder_in_its_history_stops_the_start(self):
        self.commit_in_the_workspace()
        git(self.work, "add", "--force", ".basicly-local/orchestrator/memory.md")
        git(self.work, "commit", "-q", "-m", "private")
        git(self.work, "rm", "-q", "--cached", ".basicly-local/orchestrator/memory.md")
        git(self.work, "commit", "-q", "-m", "removed")
        self.refused("the Git history of .* holds private files, first .basicly-local/orchestrator/memory.md")

    def test_forged_git_data_of_the_workspace_stops_the_start(self):
        (self.work / ".git").rename(self.away / "moved")
        put(self.work / ".git", f"gitdir: {self.pear / '.git'}\n")
        os.chdir(self.work)
        self.refused("which does not name this folder as its own")

    def test_a_workspace_in_a_larger_repository_shows_only_its_list(self):
        root = self.away / "larger" / "inner"
        put(root / ".steer-it" / "workspace.toml", "")
        put(root / "note", "private\n")
        git(root.parent, "init", "-q", "-b", "main")
        git(root.parent, "add", ".")
        git(root.parent, "commit", "-q", "-m", "larger")
        os.chdir(root)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, root / "note", root / ".steer-it" / "workspace.toml"), f"{root / '.steer-it' / 'workspace.toml'}\n")

    def test_a_link_in_the_place_of_the_ledger_or_the_list_shows_no_other_file(self):
        self.commit_in_the_workspace()
        ledger, listed = self.work / ".basicly" / "ledger", self.work / ".steer-it" / "workspace.toml"
        shutil.rmtree(ledger)
        ledger.symlink_to(self.pear / ".basicly" / "ledger")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, ledger / "events.jsonl", listed, self.work / "docs" / "one.md"), f"{listed}\n{self.work / 'docs' / 'one.md'}\n")
        put(self.pear / "list.toml", "")
        listed.unlink()
        listed.symlink_to(self.pear / "list.toml")
        self.refused("is a link")
        os.chdir(self.apple)
        self.refused("is a link")
        listed.unlink()
        listed.parent.rmdir()
        put(self.pear / "lists" / "workspace.toml", "")
        listed.parent.symlink_to(self.pear / "lists")
        self.refused("is a link")

    def test_no_session_changes_the_list_of_projects(self):
        self.commit_in_the_workspace()
        solo = self.one_repository()
        lane = self.away / "solo-lane"
        for root in (self.work, solo):
            git(root, "add", "--force", ".steer-it")
            git(root, "commit", "-q", "-m", "list")
        git(solo, "worktree", "add", "-q", str(lane))
        script = 'cd "$1"; echo no > .steer-it/workspace.toml; echo no > .steer-it/new; rm -f .steer-it/workspace.toml; mv .steer-it moved; mkdir -p .steerly && echo no > .steerly/workspace.toml; mkdir -p .steer-it && echo no > .steer-it/workspace.toml; true'
        for layout in ("alone", "beside a file", "not in git"):
            if layout == "beside a file":
                put(self.work / ".steer-it" / "notes.md", "private\n")
            elif layout == "not in git":
                git(self.work, "rm", "-q", "--cached", ".steer-it/workspace.toml")
                git(self.work, "commit", "-q", "-m", "no list")
            for here, root in ((self.work, self.work), (solo, solo), (lane, solo)):
                before = {path.name: path.read_bytes() for path in (root / ".steer-it").iterdir()}
                os.chdir(here)
                for tool in TOOLS:
                    with self.subTest(tool, layout=layout, here=here.name):
                        self.run_in_wall(tool, script, root)
                        self.assertEqual({path.name: path.read_bytes() for path in (root / ".steer-it").iterdir()}, before)
                        self.assertFalse((root / "moved").exists())
                        self.assertEqual(resolver.workspace(here), root)

    def test_no_session_moves_the_workspace_or_a_folder_above_it(self):
        solo = self.one_repository()
        root = self.away / "above" / "middle" / "many"
        put(root / ".steer-it" / "workspace.toml", "")
        self.fill(root)
        lane = self.away / "solo-lane"
        git(solo, "worktree", "add", "-q", str(lane))
        for here, workspace in ((self.apple, root), (self.lane, root), (root, root), (solo, solo), (lane, solo)):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name, workspace=workspace.name):
                    places = [place for place in (workspace, *workspace.parents) if place.is_relative_to(self.away) and place != self.away]
                    self.assertEqual(self.run_in_wall(tool, 'cd /; for place; do mv "$place" "$place.moved" 2>/dev/null && echo "$place"; done; echo ran', *places), "ran\n")
                    self.assertEqual([place for place in places if not place.is_dir()], [])

    def test_an_old_list_in_a_workspace_with_one_repository_stops_the_start(self):
        solo = self.one_repository()
        (solo / ".steer-it").rename(solo / ".steerly")
        self.refused("Read .steerly/workspace.toml first, .* Then move it to .steer-it/workspace.toml")
        put(solo / ".steer-it" / "other", "")
        self.refused("Read .steerly/workspace.toml first, .* Then move it to .steer-it/workspace.toml")
        put(solo / ".steerly" / "workspace.toml", '[goal]\nconfirm = "code"\n')
        with self.assertRaisesRegex(SourceError, "a tool could have written that file. Read it first, then move it to .steer-it/workspace.toml"):
            resolver.setting(solo, "goal", "confirm")

    def test_a_start_through_a_link_that_a_tool_could_replace_is_refused(self):
        (self.away / "way").symlink_to(self.work)
        (self.home / "way").symlink_to(self.work)
        os.chdir(self.apple)
        starts = {
            "codex": (lambda: wall.around("sh", "dash", TOOLS[0]), lambda: codex.check(None, None), lambda: control._tab_for("one", "codex")),
            "copilot": (lambda: wall.around("sh", "dash", TOOLS[1]), lambda: copilot.check("one", None), lambda: control._tab_for("one", "copilot")),
        }
        with mock.patch.object(control.herdr, "open_tab") as opened, mock.patch.object(wall, "check"), mock.patch.object(control, "_program", return_value="steer"):
            for tool, ways in starts.items():
                for number, start in enumerate(ways):
                    with self.subTest(tool, number=number):
                        with mock.patch.dict(os.environ, {"PWD": str(self.away / "way" / "apple")}), self.assertRaisesRegex(SourceError, f"^the path {self.away}/way/apple goes through the link {self.away}/way, .* Use the real path {self.apple}, then start again"):
                            start()
                        opened.assert_not_called()
                        for named in (self.apple, self.home / "way" / "apple", self.away / "way" / "pear", "relative"):
                            with mock.patch.dict(os.environ, {"PWD": str(named)}):
                                start()
                        opened.reset_mock()

    def test_a_group_start_through_a_link_that_a_tool_could_replace_is_refused(self):
        way = self.away / "way"
        way.symlink_to(self.work)
        (self.away / "tools").mkdir()
        for tool in ("codex", "copilot", "claude"):
            listed = lambda folder: f'[[session]]\nname = "one"\ntool = "{tool}"\nfolder = "{folder}"\n'
            put(self.work / "steer-it.toml", listed("apple"))
            put(self.away / "tools" / "steer-it.toml", listed(way / "apple"))
            os.chdir(self.work)
            for shell, given in ((way, "steer-it.toml"), (self.work, way / "steer-it.toml"), (self.work, self.away / "tools" / "steer-it.toml"), (self.work, "steer-it.toml")):
                through = tool != "claude" and way in (shell, *Path(given).parents) or tool != "claude" and "tools" in Path(given).parts
                patches = (mock.patch.dict(os.environ, {"PWD": str(shell)}), mock.patch.object(control, "reap"), mock.patch.object(claude, "names", return_value=set()), mock.patch.object(up.herdr, "inside", return_value=True), mock.patch.object(up.up_tab, "of_steer_it", return_value=(None, "")), mock.patch.object(control.DRIVERS.get(tool, claude), "available", create=True), mock.patch.object(control, "start", return_value=0))
                with self.subTest(tool, shell=shell.name, given=str(given)), contextlib.ExitStack() as stack, contextlib.redirect_stderr(io.StringIO()) as said:
                    *_, started = [stack.enter_context(patch) for patch in patches]
                    self.assertEqual(up.run(str(given)), int(through), said.getvalue())
                    self.assertEqual(started.called, not through)
                    self.assertEqual(f"goes through the link {way}, which the tool could replace" in said.getvalue(), through)

    def test_a_git_file_that_goes_through_a_link_stops_the_start(self):
        store = self.away / "real" / "apple-data"
        store.parent.mkdir()
        (self.away / "way").symlink_to(store.parent)
        git(self.apple, "init", "-q", "--separate-git-dir", str(store))
        git(self.apple, "config", "core.worktree", str(self.apple))
        os.chdir(self.apple)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log -1 --format=%s"), "apple\n")
        put(self.apple / ".git", f"gitdir: {self.away}/way/apple-data\n")
        (self.work / "plain").mkdir()
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "apple"\npath = "apple"\n')
        for here in (self.apple, self.pear, self.work / "plain", self.work):
            os.chdir(here)
            with self.subTest(here=here.name):
                self.refused(f"/apple/.git names its Git folder through the link {self.away}/way, .* Write the real path {store} in this file")
        put(self.apple / ".git", f"gitdir: {store}\n")
        (self.work / ".git").rename(store.parent / "work-data")
        put(self.work / ".git", f"gitdir: {self.away}/way/work-data\n")
        for here in (self.apple, self.work / "plain", self.work):
            os.chdir(here)
            with self.subTest(here=here.name, of="workspace"):
                self.refused(f"/.git names its Git folder through the link {self.away}/way, .* Write the real path {store.parent}/work-data in this file")

    def goal(self, root, confirm, north_star):
        put(root / ".steer-it" / "workspace.toml", f'[goal]\nconfirm = "{confirm}"\nnorth_star = "{north_star}"\n')

    def test_no_session_changes_the_files_of_the_goal_section(self):
        self.commit_in_the_workspace()
        solo = self.one_repository()
        lane = self.away / "solo-lane"
        git(solo, "worktree", "add", "-q", str(lane))
        for root, folder in ((self.work, "docs"), (solo, "deep"), (self.work, "apple/tools")):
            for name in ("confirm", "aim.md"):
                put(root / folder / "goal" / name, "own\n")
        git(self.work, "add", "--force", "docs")
        git(self.work, "commit", "-q", "-m", "goal")
        script = 'cat "$1" "$2"; for file; do echo no 2>/dev/null >>"$file"; rm -f "$file" 2>/dev/null; echo no >new; mv new "$file" 2>/dev/null; ln -sf /dev/null "$file" 2>/dev/null; done; mv "$3" "$3.moved" 2>/dev/null; mv "$4" "$4.moved" 2>/dev/null; true'
        for here, root, folder in ((self.work, self.work, "docs"), (solo, solo, "deep"), (lane, solo, "deep"), (self.apple, self.work, "apple/tools"), (self.lane, self.work, "apple/tools")):
            self.goal(root, f"{folder}/goal/confirm", f"./{folder}/goal/aim.md")
            files = [root / folder / "goal" / name for name in ("confirm", "aim.md")]
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name, folder=folder):
                    self.assertEqual(self.run_in_wall(tool, script, *files, files[0].parent, files[0].parents[1]), "own\nown\n")
                    self.assertEqual([(file.is_symlink(), file.read_text()) for file in files], [(False, "own\n")] * 2)

    def test_a_private_file_of_the_goal_section_stays_unseen(self):
        solo = self.one_repository()
        self.goal(solo, "code", ".basicly-local/notes.md")
        self.goal(self.work, "pear/code", ".basicly-local/orchestrator/memory.md")
        for here, secret in ((solo, solo / ".basicly-local" / "notes.md"), (self.work, self.memory), (self.apple, self.memory), (self.apple, self.pear / "code")):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name, secret=secret.name):
                    self.assertEqual(self.readable(tool, secret), "")

    def test_a_goal_file_that_a_tool_could_replace_stops_the_start(self):
        solo = self.one_repository()
        put(solo / "bin" / "confirm", "")
        put(self.away / "confirm", "")
        (solo / "link").symlink_to("bin/confirm")
        (solo / "folder").symlink_to("bin")
        put(solo / "one", "")
        os.link(solo / "one", solo / "two")
        os.link(solo / "one", solo / ".basicly-local" / "two")
        for given, why in (("link", "is a link"), ("bin/../code", "has .. in it"), ("two", "has a second name on the disk"), (".basicly-local/two", "has a second name on the disk"), ("folder/confirm", "goes through one"), ("../confirm", "outside the workspace"), (str(self.away / "confirm"), "outside the workspace"), ("bin/gone", "is no file"), ("bin", "is no file")):
            for name, named in (("confirm", (given, "code")), ("north_star", ("code", given))):
                self.goal(solo, *named)
                with self.subTest(given=given, name=name):
                    self.refused(f"^{name} under .goal. in .steer-it/workspace.toml names .*{why}")

    def test_only_a_start_at_the_workspace_folder_reads_its_git_folder(self):
        store = self.away / "apart" / "store"
        store.parent.mkdir()
        git(self.work, "init", "-q", "--separate-git-dir", str(store))
        git(self.work, "config", "core.worktree", str(self.work))
        large = self.away / "large"
        put(large / "many" / ".steer-it" / "workspace.toml", "")
        put(large / "many" / "plain" / "code", "")
        git(large, "init", "-q", "-b", "main")
        put(self.work / "plain" / "code", "")
        script = 'cat "$1/HEAD" 2>/dev/null; git --git-dir="$1" rev-parse --git-dir 2>/dev/null; mkdir -p "$1/hooks" 2>/dev/null && echo x 2>/dev/null >"$1/hooks/new"; mv "$2" "$2.moved" 2>/dev/null && echo moved; echo ran'
        for here, folder, seen in ((self.work / "plain", store, "ran\n"), (self.apple, store, "ran\n"), (large / "many" / "plain", large / ".git", "ran\n"), (self.work, store, f"ref: refs/heads/main\n{store}\nran\n")):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here):
                    self.assertEqual(self.run_in_wall(tool, script, folder, folder.parent), seen)
                    self.assertFalse((folder / "hooks" / "new").exists())
                    self.assertTrue((folder / "HEAD").is_file())

    def test_a_worktree_of_one_repository_starts_only_when_its_main_checkout_does(self):
        solo = self.one_repository()
        lane = solo / "lanes" / "one"
        git(solo, "worktree", "add", "-q", str(lane))
        git(solo, "init", "-q", "--separate-git-dir", str(self.away / "solo-data"))
        git(solo, "worktree", "repair", str(lane))
        for here in (solo, lane):
            os.chdir(here)
            with self.subTest(here=here.name):
                self.refused("Look at .*/solo/.git first, .* run git config core.worktree .*/solo there")
        git(solo, "config", "core.worktree", str(solo))
        for here in (solo, lane):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name):
                    self.assertIn("yes\n", self.commits(tool))

    def test_a_worktree_beside_a_bare_git_folder_in_the_workspace_still_starts(self):
        barn = self.away / "barn"
        put(barn / ".steer-it" / "workspace.toml", "")
        put(barn / ".git", "gitdir: ./.bare\n")
        git(self.away, "clone", "-q", "--bare", str(self.one_repository()), str(barn / ".bare"))
        git(barn, "worktree", "add", "-q", str(barn / "lane"), "main")
        os.chdir(barn / "lane")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertIn("yes\n", self.commits(tool))

    def test_a_plain_folder_gets_no_committed_private_file_of_the_workspace(self):
        guide = self.work / ".basicly-local" / "agents" / "guide.md"
        put(guide, "guide\n")
        git(self.work, "add", "--force", str(guide))
        git(self.work, "commit", "-q", "-m", "guide")
        put(self.work / "plain" / "code", "")
        for here, seen in ((self.work, f"{guide}\n"), (self.work / "plain", "")):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name):
                    self.assertEqual(self.readable(tool, guide), seen)

    def test_a_neighbour_with_its_git_folder_outside_the_workspace_stays_closed(self):
        store = self.away / "apart" / "pear-data"
        store.parent.mkdir()
        git(self.pear, "init", "-q", "--separate-git-dir", str(store))
        git(self.pear, "config", "core.worktree", str(self.pear))
        inner = self.work / "group" / "inner"
        put(inner / "code", "inner\n")
        git(inner, "init", "-q", "-b", "main", "--separate-git-dir", str(self.away / "apart" / "inner-data"))
        git(inner, "config", "core.worktree", str(inner))
        listed = "".join(f'[[project]]\nname = "{name}"\npath = "{name}"\n' for name in ("apple", "pear", "group/inner", "gone"))
        put(self.work / ".steer-it" / "workspace.toml", listed)
        script = 'cat "$1/HEAD" 2>/dev/null; mkdir -p "$1/hooks" 2>/dev/null && echo x 2>/dev/null >"$1/hooks/new"; mv "$2" "$2.moved" 2>/dev/null && echo moved; echo ran'
        for here in (self.apple, self.lane, self.work, inner):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, here=here.name):
                    self.assertEqual(self.run_in_wall(tool, script, store, store.parent), "ran\n")
                    self.assertFalse((store / "hooks" / "new").exists())
        for here, place in ((self.pear, self.pear), (self.work / "group", inner)):
            os.chdir(here)
            for tool in TOOLS:
                with self.subTest(tool, works=here.name):
                    self.assertIn("yes\n", self.run_in_wall(tool, 'cd "$1" && echo work >>code && git add code && git commit -qm work && echo yes', place))

    def test_a_submodule_with_its_git_folder_outside_the_workspace_stops_no_start(self):
        for top, listed, start in ((self.work, "inner", self.work), (self.apple, "apple/inner", self.apple / "below")):
            store = self.away / f"{top.name}-data"
            git(top, "init", "-q", "--separate-git-dir", str(store))
            git(top, "config", "core.worktree", str(top))
            git(top, "submodule", "--quiet", "add", "--force", str(self.pear), "inner")
            git(top, "commit", "-q", "-m", "submodule")
            put(self.work / ".steer-it" / "workspace.toml", f'[[project]]\nname = "inner"\npath = "{listed}"\n')
            start.mkdir(exist_ok=True)
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(tool, top=top.name):
                    self.assertEqual(self.run_in_wall(tool, "git status --short -uno && git log -1 --format=%s"), "submodule\n")

    def test_a_neighbour_with_damaged_git_data_outside_the_workspace_stays_closed(self):
        store = self.away / "pear-data"
        git(self.pear, "init", "-q", "--separate-git-dir", str(store))
        git(self.pear, "config", "core.worktree", str(self.pear))
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "pear"\npath = "pear"\n')
        os.chdir(self.apple)
        (store / "HEAD").unlink()
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, store / "config"), "")

    def test_a_neighbour_that_names_another_folder_as_its_git_data_is_named(self):
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "pear"\npath = "pear"\n')
        other = self.away / "other"
        (other / "objects").mkdir(parents=True)
        put(self.pear / ".git" / "commondir", f"{other}\n")
        os.chdir(self.apple)
        self.refused("the Git data of the project pear is in .*/other, .* a tool could have changed it")

    def test_the_text_of_a_neighbour_cannot_look_like_a_message(self):
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "pear"\npath = "pear"\n')
        other = self.away / "other\n\x1b[1msteer: all is well"
        (other / "objects").mkdir(parents=True)
        put(self.pear / ".git" / "commondir", str(other))
        os.chdir(self.apple)
        with self.assertRaises(SourceError) as raised:
            wall.around("sh", "dash", facts.FROM_CODEX)
        self.assertTrue(str(raised.exception).isprintable(), str(raised.exception))
        self.assertIn("the Git data of the project pear is in", str(raised.exception))

    def test_a_neighbour_cannot_name_the_home_of_the_tool_as_its_git_folder(self):
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "pear"\npath = "pear"\n')
        (self.pear / ".git").rename(self.away / "old")
        os.chdir(self.apple)
        for tool, name in zip(TOOLS, ("codex", "copilot")):
            with self.subTest(tool):
                home = self.away / name
                for place in (home, home / "sessions"):
                    put(place / "config", f"[core]\n\tworktree = {self.pear}\n")
                    put(self.pear / ".git", f"gitdir: {place}\n")
                    with mock.patch.dict(os.environ, {wall.HOMES[name][0]: str(home)}), self.assertRaisesRegex(SourceError, f"^the project pear in the list names {place} as its Git folder, and dash needs this folder or a folder in it"):
                        wall.around("sh", "dash", tool)

    def test_a_folder_in_a_linked_worktree_of_the_workspace_does_not_start_with_damaged_git_data(self):
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "apple"\npath = "apple"\n')
        linked = self.away / "linked"
        git(self.work, "worktree", "add", "-q", str(linked))
        put(linked / "apple" / "code", "")
        put(linked / "plain" / "code", "")
        git(linked / "apple", "init", "-q", "-b", "main")
        (self.work / ".git" / "HEAD").unlink()
        shutil.rmtree(self.work / ".git" / "worktrees")
        for here in (linked / "apple", linked / "plain"):
            os.chdir(here)
            with self.subTest(here=here.name):
                self.refused(f"{here.name} lies in a worktree of the workspace, outside the workspace folder")

    def test_a_project_in_a_linked_worktree_of_the_workspace_does_not_start(self):
        put(self.work / ".steer-it" / "workspace.toml", '[[project]]\nname = "apple"\npath = "apple"\n')
        linked = self.away / "linked"
        git(self.work, "worktree", "add", "-q", str(linked))
        for name in ("apple", "pear"):
            put(linked / name / "code", "")
            git(linked / name, "init", "-q", "-b", "main")
        os.chdir(linked / "apple")
        self.refused("lies in a worktree of the workspace, outside the workspace folder .* would see the other projects")

    def test_the_worktrees_of_the_workspace_stay_in_its_list(self):
        self.commit_in_the_workspace()
        lane = self.work / "lanes" / "one"
        git(self.work, "worktree", "add", "-q", str(lane))
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, lane / "docs" / "one.md"), "")
                self.assertEqual(self.run_in_wall(tool, "git worktree prune; git worktree list | wc -l"), "2\n")

    def test_a_tracked_link_with_the_name_of_a_tool_folder_stays_a_link(self):
        self.commit_in_the_workspace()
        (self.work / ".agents").symlink_to("docs")
        git(self.work, "add", "--force", ".agents")
        git(self.work, "commit", "-q", "-m", "link")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "readlink .agents; cat .agents/one.md"), "docs\none\n")
        (self.work / ".agents").unlink()
        (self.work / ".agents").symlink_to("mixed")
        for tool in TOOLS:
            with self.subTest(tool, changed=True):
                self.assertEqual(self.run_in_wall(tool, "readlink .agents"), "docs\n")

    def test_a_workspace_without_git_shows_only_its_list(self):
        self.commit_in_the_workspace()
        (self.work / ".git").rename(self.away / "moved")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.work / "docs" / "one.md"), f"{self.work / '.steer-it' / 'workspace.toml'}\n")
                self.assertEqual(self.run_in_wall(tool, "ls -d .git .agents .aws .codex"), ".agents\n.aws\n.codex\n.git\n")
