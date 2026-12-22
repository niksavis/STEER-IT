import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import asked, consent, passkeys, resolver, session, shadow, verifier


class Migration(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / "config"
        self.state = self.root / "state"
        variables = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config), "XDG_STATE_HOME": str(self.state), "XDG_RUNTIME_DIR": str(self.root)})
        variables.start()
        self.addCleanup(variables.stop)

    def test_saved_data_moves_once_and_keeps_its_contents(self):
        for base, filename in ((self.config, "config.toml"), (self.state, "gate-shadow.jsonl")):
            old = base / "steerly"
            old.mkdir(parents=True)
            (old / filename).write_text("saved")
        for _ in range(2):
            self.assertEqual(consent.config_path(), self.config / "steer-it" / "config.toml")
            self.assertEqual(consent.config_path().read_text(), "saved")
            self.assertEqual(passkeys.folder(), consent.config_path().parent / "passkeys")
            self.assertEqual(shadow.log_path().read_text(), "saved")
            self.assertEqual(session.state_folder(), self.state / "steer-it")
            self.assertTrue((self.state / "steerly").samefile(session.state_folder()))
            self.assertTrue((self.config / "steerly").samefile(consent.config_path().parent))

    def test_running_verifier_and_hook_paths_survive_an_upgrade(self):
        old = self.config / "steerly" / "passkeys"
        old.mkdir(parents=True)
        place = self.root / "steerly-verifier"
        place.mkdir(mode=0o700)
        endpoint = place / "socket"
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(endpoint))
            self.assertEqual(passkeys.folder(), old)
        endpoint.unlink()
        self.assertTrue(passkeys.folder().samefile(old))
        pending = self.root / "steerly"
        pending.mkdir(mode=0o700)
        with mock.patch.object(asked, "_in_memory", return_value=True):
            self.assertEqual(asked.folder(), pending)

    def test_the_new_name_wins_over_a_folder_with_the_old_name(self):
        for base in (self.config, self.root):
            for name in ("steerly", "steer-it"):
                (base / name).mkdir(mode=0o700, parents=True)
        (self.root / "steerly-verifier").mkdir(mode=0o700)
        with socket.socket(socket.AF_UNIX) as server, mock.patch.object(asked, "_in_memory", return_value=True):
            server.bind(str(self.root / "steerly-verifier" / "socket"))
            self.assertEqual(passkeys.folder(), self.config / "steer-it" / "passkeys")
            self.assertEqual(asked.folder(), self.root / "steer-it")

    def test_existing_folders_are_never_overwritten(self):
        for name in ("steerly", "steer-it"):
            place = self.state / name
            place.mkdir(parents=True)
            (place / "workspace").write_text(name)
        self.assertEqual((session.state_folder() / "workspace").read_text(), "steer-it")
        self.assertEqual((self.state / "steerly" / "workspace").read_text(), "steerly")

    def test_existing_workspaces_still_resolve(self):
        old = self.root / ".steerly"
        old.mkdir()
        (old / "workspace.toml").write_text('[[project]]\npath = "orchard"\n')
        self.assertEqual(resolver.projects(resolver.workspace(self.root / "orchard")), ["orchard"])

    def test_verifier_accepts_old_environment_and_prefers_new(self):
        with mock.patch.dict(os.environ, {"STEERLY_VERIFIER_DIR": str(self.root / "old")}, clear=True):
            self.assertEqual(verifier.folder(), self.root / "old")
            os.environ["STEER_IT_VERIFIER_DIR"] = str(self.root / "new")
            self.assertEqual(verifier.folder(), self.root / "new")
