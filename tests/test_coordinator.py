import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, control, coordinator, copilot, guard, role
from tests.test_repository import git, put
from tests.test_resolver import SOURCE, Place
from tests.test_wall import Workspace


class Edits(Place):
    def setUp(self):
        super().setUp()
        self.listed("orchard")
        self.lane = self.base / "lanes" / "plum"
        (self.project / ".git" / "worktrees" / "plum").mkdir(parents=True)
        self.lane.mkdir(parents=True)
        (self.lane / ".git").write_text(f"gitdir: {self.project / '.git' / 'worktrees' / 'plum'}\n")
        self.listed_lane = self.root / "orchard.worktrees" / "pear"
        (self.project / ".git" / "worktrees" / "pear").mkdir(parents=True)
        self.listed_lane.mkdir(parents=True)
        (self.listed_lane / ".git").write_text(f"gitdir: {self.project / '.git' / 'worktrees' / 'pear'}\n")

    def asked(self, path, tool="Edit", cwd=None):
        field = "notebook_path" if tool == "NotebookEdit" else "file_path"
        return self.given(json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(cwd or self.root), "tool_input": {field: str(path)}}))

    def given(self, event):
        environment = {**os.environ, "PYTHONPATH": str(SOURCE)}
        done = subprocess.run([sys.executable, "-B", "-m", "steer_it", "orchestrator", "guard", f"--workspace={self.root}"], input=event, capture_output=True, text=True, env=environment, cwd=self.root)
        self.assertEqual(done.stdout, "")
        return done.returncode, done.stderr

    def test_a_file_of_a_project_is_refused_with_the_way_through_a_worker(self):
        (self.root / "door").symlink_to(self.project)
        self.repository(self.lane / "own")
        (self.lane / "vendor" / "lib").mkdir(parents=True)
        (self.lane / "vendor" / "lib" / ".git").write_text(f"gitdir: {self.project / '.git' / 'worktrees' / 'plum' / 'modules' / 'lib'}\n")
        for tool in sorted(guard.WRITE_TOOLS):
            with self.subTest(tool):
                code, said = self.asked(self.project / "seeds.py", tool)
                self.assertEqual(code, 2)
                for part in ("seeds.py is in the project orchard", "Its worker makes the change", "steer start NAME --role worker"):
                    self.assertIn(part, said)
        for path in ("orchard/seeds.py", "./door/seeds.py", "orchard", "orchard/new/folder/seeds.py", "notes/../orchard/seeds.py", " orchard/seeds.py", self.listed_lane / "seeds.py", self.lane / "seeds.py", self.lane / "vendor" / "lib" / "seeds.py", self.lane / "own" / "seeds.py"):
            with self.subTest(path=str(path)):
                self.assertEqual(self.asked(path)[0], 2)
        self.assertEqual(self.asked("seeds.py", cwd=self.project)[0], 2)
        self.assertEqual(self.asked("seeds.py", cwd=self.lane)[0], 2)
        both = {"tool_name": "NotebookEdit", "cwd": str(self.root), "tool_input": {"file_path": "AGENTS.md", "notebook_path": "orchard/seeds.ipynb"}}
        self.assertEqual(self.given(json.dumps(both))[0], 2)
        code, said = self.asked("orchard/a\nsteer: allowed\n.py")
        self.assertEqual((code, said.count("\n")), (2, 1))

    def test_a_worktree_of_a_project_inside_a_repository_is_refused(self):
        whole = self.repository(self.root / "whole")
        (whole / "api").mkdir()
        self.listed("whole/api")
        (whole / ".git" / "worktrees" / "fig").mkdir(parents=True)
        lane = self.base / "fig"
        lane.mkdir()
        (lane / ".git").write_text(f"gitdir: {whole / '.git' / 'worktrees' / 'fig'}\n")
        self.assertEqual([self.asked(lane / name / "a.py")[0] for name in ("api", "web")], [2, 0])

    def test_real_git_worktrees_of_each_kind_of_project_are_refused(self):
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        clean |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "HOME": str(self.base)}

        def git(folder, *words):
            subprocess.run(["git", "-c", "user.name=plum", "-c", "user.email=plum@example.com", "-c", "protocol.file.allow=always", *words], cwd=folder, check=True, capture_output=True, env={name: value for name, value in clean.items() if not name.startswith("GIT_") or name.startswith("GIT_CONFIG_")})

        def commit(folder):
            git(folder, "commit", "-q", "--allow-empty", "-m", "a")

        root = self.root = self.base / "real"
        (root / ".steer-it").mkdir(parents=True)
        git(root, "init", "-q")
        commit(root)
        source = self.base / "source"
        source.mkdir()
        git(source, "init", "-q")
        commit(source)
        git(root, "submodule", "add", "-q", str(source), "sub")
        (root / "bare").mkdir()
        git(root, "clone", "-q", "--bare", str(source), "bare/.bare")
        (root / "bare" / ".git").write_text("gitdir: ./.bare\n")
        git(root, "init", "-q", f"--separate-git-dir={self.base / 'apart.git'}", "apart")
        commit(root / "apart")
        git(root, "clone", "-q", str(source), "plain")
        git(root / "plain", "submodule", "add", "-q", str(source), "part")
        (root / "worktrees").mkdir()
        git(root, "init", "-q", f"--separate-git-dir={root / 'worktrees' / 'far.git'}", "far")
        commit(root / "far")
        self.listed("sub", "bare", "apart", "plain", "far")
        for name in ("sub", "bare", "apart", "plain", "plain/part", "far"):
            for lane in (self.base / "out" / name, root / "lanes" / name):
                with self.subTest(name, inside=lane.is_relative_to(root)):
                    git(root / name, "worktree", "add", "-q", "--detach", str(lane))
                    self.assertEqual(self.asked(lane / "seeds.py")[0], 2)
        git(source, "worktree", "add", "-q", "--detach", str(root / "foreign"))
        git(root, "clone", "-q", "--bare", str(source), str(self.base / "foreign.git"))
        git(self.base / "foreign.git", "worktree", "add", "-q", "--detach", str(self.base / "foreign"))
        git(root, "worktree", "add", "-q", "--detach", str(self.base / "again"))
        for free in (root / "foreign", self.base / "foreign", self.base / "again", source, root):
            with self.subTest(free=free.name):
                self.assertEqual(self.asked(free / "a.md"), (0, ""))

    def test_a_file_of_the_workspace_or_of_another_place_is_free(self):
        (self.root / "orchard-notes").mkdir()
        for path in ("AGENTS.md", "notes/new/plan.md", "orchard-notes/plan.md", self.base / "elsewhere" / "a.md"):
            with self.subTest(path=str(path)):
                self.assertEqual(self.asked(path), (0, ""))
        self.assertEqual(self.asked(self.project / "seeds.py", "Read"), (0, ""))
        bare = self.base / "bare-lane"
        bare.mkdir()
        (bare / ".git").write_text(f"gitdir: {self.base / 'fig.git' / 'worktrees' / 'a'}\n")
        self.assertEqual(self.asked(bare / "a.md"), (0, ""))

    def test_a_check_that_cannot_read_what_it_needs_refuses(self):
        (self.root / "orchard" / "seeds.py").touch()
        for event in ("", "no json", "[]", json.dumps({"tool_name": "Edit", "cwd": str(self.root), "tool_input": {}}), json.dumps({"tool_name": "Write", "tool_input": {"file_path": "a"}})):
            with self.subTest(event):
                code, said = self.given(event)
                self.assertEqual((code, said.count("\n")), (2, 1))
                self.assertIn("so the edit is refused", said)
        listed = self.root / ".steer-it" / "workspace.toml"
        listed.write_text("not = [toml")
        for about in ("broken", "a link to nothing", "missing"):
            with self.subTest(about):
                code, said = self.asked("orchard/seeds.py")
                self.assertEqual((code, said.count("\n")), (2, 1))
                self.assertIn("so the edit is refused", said)
                self.assertNotIn(str(self.base), said)
            listed.unlink(missing_ok=True)
            if about == "broken":
                listed.symlink_to(self.base / "gone")


class Starts(Place):
    def setUp(self):
        super().setUp()
        self.listed("orchard")

    def begun(self, kind, begin, option="role"):
        seen = []
        with (
            mock.patch("sys.argv", ["/made up/steer"]), mock.patch.object(claude, "run_tool", side_effect=lambda *words: seen.extend(words)), mock.patch.object(claude, "run_as_itself", side_effect=lambda *words: seen.extend(words)),
            mock.patch.object(claude, "_named", side_effect=[[], [{"sessionId": "s1"}]]), mock.patch("builtins.print"),
        ):
            begin(role.task("claude", {option: kind}, self.root))
        settings = [json.loads(word.removeprefix("--settings=")) for word in seen if word.startswith("--settings=")]
        return [made.get("hooks", {}) for made in settings]

    def test_only_the_orchestrator_starts_with_the_edit_guard(self):
        guarded = {"PreToolUse": [{"matcher": coordinator.MATCHER, "hooks": [{"type": "command", "command": f"'/made up/steer' orchestrator guard --workspace={self.root} || exit 2"}]}]}
        ways = (lambda task: claude.start("Orchestrator", None, lambda _: None, **task), lambda task: claude.open_here("Orchestrator", **task))
        for own in (None, self.root / ".agents" / "roles" / "orchestrator.md", self.root / ".claude" / "agents" / "orchestrator.md"):
            if own:
                own.parent.mkdir(parents=True)
                own.write_text("own text")
            for number, begin in enumerate(ways):
                with self.subTest(own=own and own.parent.name, way=number):
                    self.assertEqual(self.begun("orchestrator", begin), [guarded])
                    self.assertEqual(self.begun("orchestrator", begin, "agent"), [guarded])
                    self.assertFalse(any(self.begun("worker", begin)))
                    self.assertFalse(any(self.begun("overseer", begin)))

    def test_the_matcher_names_each_tool_that_writes_a_file(self):
        self.assertEqual(set(coordinator.MATCHER.split("|")), guard.WRITE_TOOLS)


TRIES = """#!/bin/sh
[ "$1 $2" = "login status" ] && exit 0
for place in "$PROJECT" "$LANE" "$DESK" "$PROJECT/.basicly/ledger"; do
    ( echo two > "$place/planted" ) 2>/dev/null && echo "$place" >> "$DESK/changed"
done
cat "$PROJECT/code" >> "$DESK/changed"
"""


@unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
class ReadOnlyProjects(Workspace):
    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q", "-b", "main")
        self.project = self.root / "apple"
        put(self.project / "code", "one\n")
        put(self.project / ".basicly" / "ledger" / "events.jsonl", "one\n")
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "add", ".")
        git(self.project, "commit", "-q", "-m", "one")
        self.lane = self.root / "lanes" / "apple"
        git(self.project, "worktree", "add", "-q", str(self.lane))
        (self.root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "apple"\n[[project]]\npath = "gone"\n')
        programs = self.root / "bin"
        for name in ("codex", "copilot"):
            put(programs / name, TRIES)
            (programs / name).chmod(0o755)
        for name in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "HERDR_ENV", claude.TRACKER_SESSION):
            os.environ.pop(name, None)
        os.environ.update(PATH=f"{programs}:{os.environ['PATH']}", PROJECT=str(self.project), LANE=str(self.lane), DESK=str(self.root))
        os.chdir(self.root)

    def begin(self, tool, **chosen):
        def run(*command):
            handles = [int(value) for option, value in zip(command, command[1:]) if option == "--file"]
            subprocess.run(command, check=True, pass_fds=handles)

        said = io.StringIO()
        with (
            mock.patch.object(codex, "run_as_itself", side_effect=run), mock.patch.object(copilot, "run_as_itself", side_effect=run), mock.patch.object(role, "check"), mock.patch.object(role, "_live", return_value=[]),
            mock.patch.object(control.herdr, "inside", return_value=False), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said),
        ):
            self.assertEqual(control.start("plum", tool, None, **chosen), 0, said.getvalue())
        changed = self.root / "changed"
        lines = changed.read_text().splitlines()
        changed.unlink()
        for place in (self.project, self.lane, self.root, self.project / ".basicly" / "ledger"):
            (place / "planted").unlink(missing_ok=True)
        self.assertEqual(lines.pop(), "one")
        return set(lines)

    def test_the_orchestrator_and_the_overseer_change_no_project_and_a_worker_does(self):
        free = {str(self.root), str(self.project / ".basicly" / "ledger")}
        for tool in ("codex", "copilot"):
            for kind in ("orchestrator", "overseer", "worker", None):
                with self.subTest(tool=tool, kind=kind):
                    name = {} if tool == "copilot" else {"unsaved": True}
                    self.assertEqual(self.begin(tool, role=kind, **name), free if kind in ("orchestrator", "overseer") else {*free, str(self.project), str(self.lane)})

    def test_the_list_holds_each_project_and_worktree_that_exists(self):
        self.assertEqual(coordinator.folders(self.root), [self.project, self.lane])
        shutil.rmtree(self.lane)
        self.assertEqual(coordinator.folders(self.root), [self.project])


if __name__ == "__main__":
    unittest.main()
