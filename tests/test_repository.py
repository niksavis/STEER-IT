import os
import resource
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, facts, repository, wall
from steer_it.session import SourceError
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)
CATALOG = {"fragments/user/rules.yaml": "rules", "agents/tester.yaml": "tester", "permissions/list.yaml": "list", "skills/plan/skill.yaml": "plan", "markdownlint-generated.yaml": "lint"}


def clean():
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return kept | {f"GIT_{who}_{what}": "test@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}


def git(place, *words):
    return subprocess.run(["git", "-C", str(place), "-c", "protocol.file.allow=always", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *words], env=clean(), check=True, capture_output=True, text=True).stdout


def put(place, text):
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(text)


@unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
class Repository(Workspace):
    def setUp(self):
        super().setUp()
        self.project = Path.cwd()
        git(self.project, "init", "-q", "-b", "main")
        put(self.project / "code", "one\n")
        for name, text in CATALOG.items():
            put(self.project / ".basicly-local" / name, f"{text}\n")
        self.commit(self.project)

    def commit(self, place):
        git(place, "add", "--all", "--force", ".")
        git(place, "commit", "-q", "-m", "more")

    def workspace(self):
        put(self.root / ".gitignore", "*\n")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "--force", ".gitignore", ".basicly-local", ".orchestrator", ".steer-it")
        git(self.root, "commit", "-q", "-m", "one")

    def run_in_wall(self, tool, script, *paths):
        command = wall.around("sh", "dash", tool)
        handles = [int(value) for option, value in zip(command, command[1:]) if option == "--file"]
        self.assertTrue(all(os.get_inheritable(handle) for handle in handles))
        try:
            return subprocess.run([*command, "-c", script, "sh", *map(str, paths)], env=clean(), capture_output=True, text=True, pass_fds=handles).stdout
        finally:
            for handle in handles:
                os.close(handle)

    def refused(self, advice):
        for tool in TOOLS:
            with self.subTest(tool=tool), mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, advice):
                wall.around("copilot", "Copilot", tool)

    def test_git_above_the_project_and_its_worktrees_print_no_private_text(self):
        self.workspace()
        lane = self.root / "lanes" / "one"
        git(self.root, "worktree", "add", "-q", str(lane))
        put(lane / ".orchestrator" / "new.jsonl", "private")
        put(lane / ".steer-it" / "workspace.toml", "")
        shutil.copytree(self.project, lane / "project")
        script = 'for place; do git -C "$place" show HEAD:.basicly-local/orchestrator/memory.md; git -C "$place" diff; git --git-dir="$place/.git" log -p --all; cat "$place"/.orchestrator/* "$place"/.basicly-local/orchestrator/*; done 2>/dev/null'
        self.assertIn("private", subprocess.run(["sh", "-c", script, "sh", str(self.root)], env=clean(), capture_output=True, text=True).stdout)
        for linked in (False, True):
            if linked:
                (self.root / ".git").rename(self.root / "elsewhere")
                (self.root / ".git").symlink_to("elsewhere")
            for start in (self.project,) if linked else (self.project, lane / "project"):
                os.chdir(start)
                for tool in TOOLS:
                    with self.subTest(linked=linked, start=start, tool=tool):
                        self.assertNotIn("private", self.run_in_wall(tool, script, self.root, lane, self.root / "elsewhere"))
                        self.assertEqual(self.run_in_wall(tool, "git status --porcelain; echo two >> code; git commit -qam two; git status --porcelain; git log --format=%s -1"), "two\n")

    def test_git_sees_the_committed_catalog_and_the_tool_sees_no_local_change(self):
        (self.project / ".basicly-local" / "agents" / "run").write_text("run\n")
        (self.project / ".basicly-local" / "agents" / "run").chmod(0o755)
        (self.project / ".basicly-local" / "agents" / "link").symlink_to("tester.yaml")
        self.commit(self.project)
        put(self.project / ".basicly-local" / "fragments" / "user" / "rules.yaml", "secret\n")
        put(self.project / ".basicly-local" / "fragments" / "user" / "new.yaml", "secret\n")
        before = git(self.project, "rev-parse", "HEAD")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git status --porcelain; git diff; git commit -qam more > .git/said; git rev-parse HEAD"), before)
                self.assertNotIn("secret", self.run_in_wall(tool, "grep -r . .basicly-local"))
                self.assertEqual(self.run_in_wall(tool, "cat .basicly-local/fragments/user/rules.yaml .basicly-local/agents/link; ( echo more > .basicly-local/agents/tester.yaml ) 2>/dev/null || echo closed"), "rules\ntester\nclosed\n")
        self.assertEqual((self.project / ".basicly-local" / "fragments" / "user" / "rules.yaml").read_text(), "secret\n")

    def test_a_private_file_in_any_history_that_git_can_name_stops_the_start(self):
        def branch():
            git(self.project, "switch", "-q", "-c", "side")
            put(self.project / ".orchestrator" / "orders", "private")
            self.commit(self.project)
            git(self.project, "switch", "-q", "main")

        def merged():
            branch()
            git(self.project, "switch", "-q", "side")
            git(self.project, "rm", "-q", "-r", ".orchestrator")
            git(self.project, "commit", "-q", "-m", "gone")
            git(self.project, "switch", "-q", "main")
            git(self.project, "merge", "-q", "--no-ff", "-m", "merged", "side")
            git(self.project, "branch", "-q", "-D", "side")

        def inside_a_merge():
            git(self.project, "switch", "-q", "-c", "side")
            put(self.project / "more", "more")
            self.commit(self.project)
            git(self.project, "switch", "-q", "main")
            git(self.project, "merge", "-q", "--no-ff", "--no-commit", "side")
            put(self.project / ".orchestrator" / "orders", "private")
            self.commit(self.project)
            git(self.project, "rm", "-q", "-r", ".orchestrator")
            git(self.project, "commit", "-q", "-m", "gone")

        def new_folder():
            put(self.project / ".steer-it-private" / "lessons" / "lessons.jsonl", "private")
            self.commit(self.project)

        def tag():
            branch()
            git(self.project, "tag", "kept", "side")
            git(self.project, "branch", "-q", "-D", "side")

        def reflog():
            put(self.project / ".basicly-local" / "orchestrator" / "memory.md", "private")
            self.commit(self.project)
            git(self.project, "reset", "-q", "--hard", "HEAD~1")

        def stash():
            put(self.project / ".basicly-local" / "notes", "private")
            git(self.project, "add", "--force", ".basicly-local/notes")
            git(self.project, "stash", "-q")

        def other_index():
            git(self.project, "worktree", "add", "-q", str(self.project / "lane"), "-b", "lane")
            put(self.project / "lane" / ".orchestrator" / "orders", "private")
            git(self.project / "lane", "add", "--force", ".orchestrator")

        def module():
            shutil.copytree(first, self.root / "source", dirs_exist_ok=True)
            git(self.project, "submodule", "--quiet", "add", "--force", str(self.root / "source"), ".orchestrator")
            git(self.project, "commit", "-q", "-m", "module")

        def link():
            shutil.rmtree(self.project / ".basicly-local")
            put(self.project / "settings" / "notes", "private")
            (self.project / ".basicly-local").symlink_to("settings")
            self.commit(self.project)

        def nested():
            put(self.project / ".orchestrator" / ".basicly-local" / "agents" / "plum.yaml", "private")
            self.commit(self.project)

        def deeper():
            put(self.project / "part" / ".orchestrator" / "orders", "private")
            self.commit(self.project)

        def unknown():
            put(self.project / ".basicly-local" / "research" / "plum.md", "private")
            self.commit(self.project)

        def staged():
            put(self.project / ".orchestrator" / "orders", "private")
            git(self.project, "add", "--force", ".orchestrator")

        first = self.root / "first"
        shutil.copytree(self.project, first)
        orders, memory = ".orchestrator/orders", ".basicly-local/orchestrator/memory.md"
        cases = {new_folder: ".steer-it-private/lessons/lessons.jsonl", branch: orders, merged: orders, inside_a_merge: orders, tag: orders, reflog: memory, stash: ".basicly-local/notes", other_index: orders, module: ".orchestrator", link: ".basicly-local", nested: ".orchestrator/.basicly-local/agents/plum.yaml", deeper: f"part/{orders}", unknown: ".basicly-local/research/plum.md", staged: orders}
        for change, path in cases.items():
            with self.subTest(change.__name__):
                change()
                self.refused(f"private files.*first {path}")
                for place in self.project.iterdir():
                    shutil.rmtree(place) if place.is_dir() and not place.is_symlink() else place.unlink()
                shutil.copytree(first, self.project, dirs_exist_ok=True)
        self.assertEqual(self.run_in_wall(facts.FROM_CODEX, "git status --porcelain; echo ready"), "ready\n")

    def test_many_committed_files_with_odd_names_reach_the_tool(self):
        names = [f"skills/plan/{number}.md" for number in range(400)] + ["skills/line\nbreak.md", "skills/star*[a].md", "skills/ünï code.md", "skills/-option", "skills/empty"]
        for name in names:
            put(self.project / ".basicly-local" / name, "" if name == "skills/empty" else f"text of {name}\n")
        self.commit(self.project)
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        for tool in TOOLS:
            with self.subTest(tool):
                resource.setrlimit(resource.RLIMIT_NOFILE, (128, hard))
                self.assertEqual(self.run_in_wall(tool, "git status --porcelain; find .basicly-local/skills -type f -print0 | tr -dc '\\0' | wc -c; cat .basicly-local/skills/line*"), "406\ntext of skills/line\nbreak.md\n")

    def test_a_committed_file_that_git_lost_stops_the_start(self):
        blob = git(self.project, "rev-parse", "HEAD:.basicly-local/agents/tester.yaml").strip()
        (self.project / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
        self.refused("cannot show the committed files")

    def test_more_files_than_bubblewrap_takes_stop_the_start(self):
        with mock.patch.object(repository, "MOST", 3 * len(CATALOG) - 1):
            self.refused("Remove worktrees")

    def test_the_check_runs_no_program_that_the_repository_names(self):
        marker, program = self.root / "ran", self.root / "program"
        put(program, f'#!/bin/sh\ntouch "{marker}"\ncat\n')
        program.chmod(0o755)
        put(self.project / ".git" / "info" / "attributes", "* filter=plum diff=plum\n")
        for name in ("core.fsmonitor", "core.pager", "diff.external", "filter.plum.clean", "filter.plum.smudge", "filter.plum.process", "diff.plum.textconv", "diff.plum.command", "core.sshCommand", "gpg.program"):
            git(self.project, "config", name, str(program))
        git(self.project, "config", "core.hooksPath", str(self.root))
        marker.unlink(missing_ok=True)
        for tool in TOOLS:
            wall.around("sh", "dash", tool)
        self.assertFalse(marker.exists())
        for name in ("core.fsmonitor", "filter.plum.clean", "filter.plum.smudge", "filter.plum.process"):
            git(self.project, "config", "--unset", name)
        put(self.project / ".orchestrator" / "orders", "private")
        self.commit(self.project)
        git(self.project, "config", "core.fsmonitor", str(program))
        marker.unlink(missing_ok=True)
        self.refused("private files")
        self.assertFalse(marker.exists())

    def test_a_git_variable_of_the_caller_does_not_change_which_repository_is_checked(self):
        put(self.project / ".orchestrator" / "orders", "private")
        self.commit(self.project)
        other = self.root / "other"
        git(self.root, "init", "-q", str(other))
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}):
            self.refused("private files.*first .orchestrator/orders")

    def test_each_worktree_of_the_repository_keeps_its_own_committed_files(self):
        lane = self.root / "lanes" / "one"
        git(self.project, "worktree", "add", "-q", str(lane), "-b", "one")
        put(lane / ".basicly-local" / "agents" / "tester.yaml", "lane\n")
        self.commit(lane)
        put(lane / ".basicly-local" / "orchestrator" / "memory.md", "private")
        for start, other, text in ((self.project, lane, "lane"), (lane, self.project, "tester")):
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(start=start.name, tool=tool):
                    script = 'git -C "$1" status --porcelain; git -C "$1" commit -qam more > /dev/null; git -C "$1" log --format=%s -1; cat "$1/.basicly-local/agents/tester.yaml"; cat "$1"/.basicly-local/orchestrator/* 2>/dev/null; git status --porcelain'
                    self.assertEqual(self.run_in_wall(tool, script, other), f"more\n{text}\n")

    def test_git_data_that_cannot_be_checked_stops_the_start(self):
        git(self.project, "tag", "tree", "HEAD^{tree}")
        self.refused("refs/tags/tree .* names no commit")
        git(self.project, "tag", "-d", "tree")
        git(self.project, "worktree", "add", "-q", str(self.root / "one"), "-b", "one")
        git(self.project, "worktree", "add", "-q", str(self.root / "two"), "-b", "two")
        listed = self.project / ".git" / "worktrees"
        (listed / "one" / "gitdir").write_text((listed / "two" / "gitdir").read_text())
        self.refused("belongs to another worktree")

    def test_a_staged_change_of_the_catalog_stops_the_start_and_names_the_way_out(self):
        put(self.project / ".basicly-local" / "agents" / "tester.yaml", "secret")
        git(self.project, "add", "--force", ".basicly-local")
        self.refused("staged changes")

    def test_a_fresh_workspace_without_private_files_in_git_starts_every_tool(self):
        shutil.rmtree(self.root / ".basicly-local")
        shutil.rmtree(self.root / ".orchestrator")
        put(self.root / ".gitignore", "*\n!.steer-it\n!.steer-it/**\n!.gitignore\n")
        git(self.root, "init", "-q", "-b", "main")
        for commits in (0, 1):
            if commits:
                git(self.root, "add", ".")
                git(self.root, "commit", "-q", "-m", "one")
            for start in (self.root, self.project):
                os.chdir(start)
                for tool in TOOLS:
                    with self.subTest(commits=commits, start=start, tool=tool):
                        self.assertEqual(self.run_in_wall(tool, "git status --porcelain | grep -v '^??'; echo ready"), "ready\n")
                with self.subTest(commits=commits, start=start, tool="claude"), mock.patch.object(claude, "run_as_itself") as run:
                    claude.open_here("orchard")
                    self.assertEqual(run.call_args.args[0], "claude")

    def test_git_works_in_a_project_that_is_a_submodule_of_the_workspace(self):
        source = self.root / "source"
        shutil.copytree(self.project, source)
        self.workspace()
        git(self.root, "submodule", "--quiet", "add", "--force", str(source), "part")
        git(self.root, "commit", "-q", "-m", "part")
        os.chdir(self.root / "part")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'git status --porcelain; git log --format=%s; git --git-dir="$1/.git" log 2>/dev/null', self.root), "more\n")

    def neighbour(self):
        other = self.root / "other"
        git(self.root, "init", "-q", "-b", "main", str(other))
        put(other / ".basicly-local" / "agents" / "theirs.yaml", "private\n")
        self.commit(other)
        return other / ".git"

    def test_git_data_that_lead_to_another_project_stop_the_start(self):
        theirs, mine = self.neighbour(), self.project / ".git"
        git(self.project, "worktree", "add", "-q", str(self.project / "lane"))
        packed = next((mine / "objects").glob("??"))
        for place, source in (
            (mine / "HEAD", theirs / "HEAD"),
            (mine / "index", theirs / "index"),
            (mine / "sharedindex.1", theirs / "index"),
            (mine / "packed-refs", theirs / "HEAD"),
            (mine / "refs", theirs / "refs"),
            (mine / "refs" / "heads" / "deep" / "main", theirs / "refs" / "heads" / "main"),
            (mine / "reftable", theirs),
            (mine / "objects", theirs / "objects"),
            (mine / "objects" / "pack" / "pack-1.pack", theirs / "index"),
            (packed, theirs / "objects"),
            (packed / "more", mine / "hooks"),
            (mine / "worktrees" / "lane" / "HEAD", theirs / "HEAD"),
            (mine / "worktrees" / "lane" / "index", theirs / "index"),
        ):
            before = place.with_name(f"{place.name}.before")
            if there := os.path.lexists(place):
                place.rename(before)
            place.parent.mkdir(parents=True, exist_ok=True)
            place.symlink_to(source)
            with self.subTest(place=place.relative_to(mine)):
                self.refused(f"{place} in the Git data of {self.project.name} is a link.*Do not copy what it names. Remove the link")
            place.unlink()
            if there:
                before.rename(place)
        for tool in TOOLS:
            self.assertEqual(self.run_in_wall(tool, "git log --format=%s -1"), "more\n")

    def test_borrowed_git_objects_stop_the_start(self):
        theirs, mine = self.neighbour(), self.project / ".git"
        alternates = mine / "objects" / "info" / "alternates"
        for text in (f"{theirs / 'objects'}\n", f"{os.path.relpath(theirs / 'objects', mine / 'objects')}\n", f"# mine\n\n{theirs / 'objects'}", f'"{theirs / "objects"}"\n', f"{mine / 'objects' / 'more'}\n"):
            with self.subTest(text=text):
                put(alternates, text)
                self.refused("lets .* use Git objects from another place.*clone it again from its original address, not from this folder, and without this option.*Do not run git repack")
        for text in ("", "# none\n\n"):
            with self.subTest(text):
                put(alternates, text)
                self.assertEqual(self.run_in_wall(TOOLS[0], "git log --format=%s -1"), "more\n")
        alternates.unlink()
        alternates.symlink_to(theirs / "HEAD")
        self.refused("alternates in the Git data of .* is a link")

    def test_branches_in_another_place_stop_the_start(self):
        theirs, config = self.neighbour(), self.project / ".git" / "config"
        before = config.read_text().replace("repositoryformatversion = 0", "repositoryformatversion = 1")
        for value in (f"files://{theirs}", f"reftable://{theirs}", "plum", f'files://{theirs}"\n\trefStorage = "files'):
            with self.subTest(value):
                config.write_text(f'{before}[extensions]\n\trefStorage = "{value}"\n')
                self.refused("extensions.refStorage in .* names another place for the branches")
        config.write_text(f"{before}[extensions]\n\trefStorage = files\n")
        repository.check(self.project)

    def test_a_head_that_is_a_link_to_its_own_branch_starts(self):
        head = self.project / ".git" / "HEAD"
        head.unlink()
        head.symlink_to("refs/heads/main")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, "git log --format=%s -1"), "more\n")

    def test_git_data_that_cannot_be_read_stop_the_start(self):
        folder = self.project / ".git" / "refs" / "tags"
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)
        self.refused("cannot read the Git data of .*PermissionError")

    def test_no_message_sends_control_characters_to_the_terminal(self):
        escape = chr(27)
        self.assertEqual(str(SourceError(f"a{escape}]0;b{chr(7)}{chr(0x9B)}1m\tc\nd{chr(0xDCFF)}")), "a?]0;b??1m\tc\nd?")
        (self.project / ".git" / "refs" / "heads" / f"{escape}[31m\nnext").symlink_to(self.neighbour())
        with self.assertRaises(SourceError) as error:
            repository.check(self.project)
        self.assertIn("heads/?[31m?next in the Git data", str(error.exception))

    def test_git_that_cannot_answer_stops_the_start(self):
        for error, text in ((subprocess.TimeoutExpired("git", 1), "did not end"), (FileNotFoundError(), "cannot check the Git history")):
            with self.subTest(text), mock.patch.object(repository.subprocess, "run", side_effect=error):
                self.refused(text)

    def test_the_codex_profile_denies_git_above_and_leaves_the_committed_catalog_to_the_wall(self):
        self.workspace()
        for committed in (True, False):
            if not committed:
                git(self.project, "rm", "-q", "-r", "--cached", ".basicly-local")
                git(self.project, "commit", "-q", "-m", "less")
            with self.subTest(committed=committed):
                profile = codex._limits("workspace-write")[-1]
                for folder in (self.root / ".git", self.root / ".basicly-local", self.root / ".orchestrator"):
                    self.assertIn(f'"{folder}"="deny"', profile)
                self.assertEqual(f'"{self.project / ".basicly-local"}"="deny"' in profile, not committed)


if __name__ == "__main__":
    unittest.main()
