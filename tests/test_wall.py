import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import codex, copilot, facts, wall
from steerly.session import SourceError


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.memory = self.root / ".basicly-local" / "orchestrator" / "memory.md"
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text("private")
        self.store = self.root / ".orchestrator" / "orders.jsonl"
        self.store.parent.mkdir()
        self.store.write_text("private")
        (self.root / ".steerly").mkdir()
        (self.root / ".steerly" / "workspace.toml").write_text("")
        project = self.root / "project" / "lane"
        project.mkdir(parents=True)
        state = self.root / "state"
        state.mkdir()
        before = Path.cwd()
        os.chdir(project)
        self.addCleanup(os.chdir, before)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state), "BASICLY_TRACKER_STATE": str(state / "tracker")})
        environment.start()
        self.addCleanup(environment.stop)
        self.private = [self.root / ".basicly-local", self.root / ".orchestrator"]


class Wall(Workspace):
    def test_private_folders_above_the_start_folder_are_found(self):
        self.assertEqual(sorted(wall.private_folders()), sorted(self.private))

    def test_the_wall_puts_an_empty_folder_over_each_private_folder(self):
        with mock.patch.object(wall, "check"):
            command = wall.around("copilot", "Copilot", facts.FROM_COPILOT)
        pairs = list(zip(command, command[1:]))
        for folder in self.private:
            with self.subTest(folder=folder):
                self.assertIn(("--tmpfs", str(folder)), pairs)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_file_in_a_private_folder_cannot_be_read_inside_the_wall(self):
        command = wall.around("test", "coreutils", facts.FROM_COPILOT)
        for path in (self.memory, self.store):
            with self.subTest(path=path):
                self.assertEqual(subprocess.run(["test", "-r", str(path)]).returncode, 0)
                self.assertNotEqual(subprocess.run([*command, "-r", str(path)]).returncode, 0)


class Homes(Workspace):
    def setUp(self):
        super().setUp()
        self.home = self.root / "person"
        self.kept = self.home / ".codex" / "config.toml"
        self.files = [self.home / ".claude" / "memory.md", self.home / ".copilot" / "events.jsonl", self.root / "other-claude" / "memory.md", self.root / "other-copilot" / "events.jsonl"]
        for path in (self.kept, *self.files):
            path.parent.mkdir(parents=True)
            path.write_text("private")
        named = {"CLAUDE_CONFIG_DIR": str(self.root / "other-claude"), "COPILOT_HOME": str(self.root / "other-copilot")}
        environment = mock.patch.dict(os.environ, {"HOME": str(self.home), **named})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("CODEX_HOME", None)

    def opened(self, sandbox):
        with mock.patch.object(wall, "check"), mock.patch.object(codex, "run_as_itself") as run:
            codex._open(sandbox, [])
        return list(run.call_args.args)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_codex_worker_behind_the_wall_reads_no_other_home(self):
        command = self.opened(None)
        command = command[: command.index("--") + 1]
        self.assertEqual(subprocess.run([*command, "test", "-r", str(self.kept)]).returncode, 0)
        for path in self.files:
            with self.subTest(path=path):
                self.assertNotEqual(subprocess.run([*command, "test", "-r", str(path)]).returncode, 0)

    def test_the_codex_profile_denies_each_other_home(self):
        for sandbox in ("workspace-write", "read-only"):
            profile = next(part for part in self.opened(sandbox) if part.startswith("permissions.steerly="))
            for path in self.files:
                with self.subTest(sandbox=sandbox, path=path):
                    self.assertIn(f'"{path.parent}"="deny"', profile)
            self.assertNotIn(str(self.kept.parent), profile)

    def test_the_codex_profile_denies_a_home_that_does_not_exist_yet(self):
        os.environ["COPILOT_HOME"] = str(self.root / "later")
        profile = next(part for part in self.opened("read-only") if part.startswith("permissions.steerly="))
        self.assertIn(f'"{self.root / "later"}"="deny"', profile)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_home_behind_a_link_is_hidden(self):
        linked = self.root / "linked"
        linked.symlink_to(self.root / "other-claude")
        os.environ["CLAUDE_CONFIG_DIR"] = str(linked)
        command = self.opened(None)
        command = command[: command.index("--") + 1]
        for path in (linked / "memory.md", self.files[2]):
            self.assertNotEqual(subprocess.run([*command, "test", "-r", str(path)]).returncode, 0)
        self.assertIn(f'"{self.root / "other-claude"}"="deny"', " ".join(self.opened("read-only")))

    def test_a_tool_does_not_start_with_its_home_inside_a_hidden_home(self):
        os.environ["CODEX_HOME"] = str(self.home / ".claude" / "codex")
        for sandbox in (None, "read-only"):
            with self.subTest(sandbox=sandbox), self.assertRaisesRegex(SourceError, "Set CODEX_HOME"):
                self.opened(sandbox)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_copilot_keeps_its_own_home_and_reads_no_other_home(self):
        with mock.patch.object(wall, "check"):
            command = copilot._hidden_from_copilot()[:-1]
        self.assertEqual(subprocess.run([*command, "test", "-r", str(self.files[3])]).returncode, 0)
        for path in (self.kept, self.files[0], self.files[2]):
            with self.subTest(path=path):
                self.assertNotEqual(subprocess.run([*command, "test", "-r", str(path)]).returncode, 0)


class CodexProfile(Workspace):
    def test_the_codex_profile_denies_each_private_folder(self):
        for sandbox in ("workspace-write", "read-only"):
            profile = codex._limits(sandbox)[-1]
            for folder in self.private:
                with self.subTest(sandbox=sandbox, folder=folder):
                    self.assertIn(f'"{folder}"="deny"', profile)


if __name__ == "__main__":
    unittest.main()
