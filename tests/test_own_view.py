import io
import os
import shutil
import subprocess
import unittest
from unittest import mock

from steer_it import facts, wall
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
        handles = [int(value) for option, value in zip(command, command[1:]) if option == "--file"]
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
        self.refused(f"the Git data of apple is in {self.pear / '.git'}")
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
        put(self.home / "notes" / "one", "one\n")
        self.assertGreater(len(self.neighbour), 20)
        (self.root / ".steer-it" / "workspace.toml").unlink()
        os.chdir(self.apple)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.apple / "code", self.home / "notes" / "one"), f"{self.apple / 'code'}\n{self.home / 'notes' / 'one'}\n")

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
        shown = [self.work / name for name in ("docs/one.md", "docs/deep/two.md", "mixed/three.md", "link", ".gitignore", ".git/config", ".basicly/ledger/events.jsonl", ".steer-it/workspace.toml")]
        closed = [*self.neighbour, *(path for path in self.above if path not in shown), self.apple / "code", *(self.work / name for name in ("mixed/notes.md", "mixed/nested/code", "changed.md"))]
        self.assertGreater(len(closed), 25)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *shown, *closed), "".join(f"{path}\n" for path in shown))

    def test_a_session_at_the_workspace_commits_and_writes_the_ledger(self):
        self.commit_in_the_workspace()
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'echo "$1" >> docs/one.md && git add --force docs && git commit -qm "$1" && git log -1 --format=%s; echo two >> .basicly/ledger/events.jsonl && echo written; (echo work > new.md) 2>/dev/null || echo refused; git worktree prune', tool), f"{tool}\nwritten\nrefused\n")
                self.assertEqual(git(self.work, "log", "-1", "--format=%s"), f"{tool}\n")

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
                    self.assertEqual(self.readable(tool, *(self.work / name for name in names)), "")

    def test_the_start_names_the_changed_files_that_it_hides(self):
        self.commit_in_the_workspace()
        wall._say.cache_clear()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            for tool in TOOLS:
                wall.around("sh", "dash", tool)
        self.assertEqual(said.getvalue(), "steer: 1 changed files of the workspace are hidden from this session until you commit them: changed.md\n")

    def test_a_worktree_of_the_workspace_sees_itself_and_the_git_data(self):
        self.commit_in_the_workspace()
        lane = self.away / "lane"
        git(self.work, "worktree", "add", "-q", str(lane))
        self.addCleanup(git, self.work, "worktree", "remove", "--force", str(lane))
        put(lane / "work.md", "one\n")
        os.chdir(lane)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log -1 --format=%s"), "files\n")
                self.assertEqual(self.readable(tool, *self.neighbour, *(path for path in self.above if path.name != "config"), lane / "docs" / "one.md", lane / "work.md"), f"{lane / 'docs' / 'one.md'}\n{lane / 'work.md'}\n")

    def test_a_workspace_without_git_shows_only_its_list(self):
        self.commit_in_the_workspace()
        (self.work / ".git").rename(self.away / "moved")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *self.neighbour, *self.above, self.work / "docs" / "one.md"), f"{self.work / '.steer-it' / 'workspace.toml'}\n")
