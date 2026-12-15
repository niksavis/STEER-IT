import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import codex, facts, wall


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


class CodexProfile(Workspace):
    def test_the_codex_profile_denies_each_private_folder(self):
        for sandbox in ("workspace-write", "read-only"):
            profile = codex._limits(sandbox)[-1]
            for folder in self.private:
                with self.subTest(sandbox=sandbox, folder=folder):
                    self.assertIn(f'"{folder}"="deny"', profile)


if __name__ == "__main__":
    unittest.main()
