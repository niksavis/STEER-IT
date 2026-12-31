import json
import os
import shlex
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from steer_it import doctor, gate, own_scope, verifier

REAL_INSTALLED_INTERPRETER = doctor.installed_interpreter
REAL_STARTED = doctor._started


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.home, self.config, self.project = self.root / "home", self.root / "config", self.root / "work" / "project"
        for folder in (self.home, self.config, self.project / ".git", self.project / "sub"):
            folder.mkdir(parents=True)
        self.place = self.root / "run"
        self.place.mkdir(mode=0o700)
        self.interpreter = sys.executable
        for patch in (
            mock.patch.dict(os.environ, {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config)}),
            mock.patch.object(gate, "FOLDER", self.place),
            mock.patch.object(doctor, "MANAGED", self.root / "managed-settings.json"),
            mock.patch.object(doctor, "installed_interpreter", side_effect=lambda: self.interpreter),
            mock.patch.object(doctor, "_passkeys", return_value=[]),
            mock.patch.object(own_scope, "told", return_value=[]),
            mock.patch.object(doctor, "_started", side_effect=lambda pid: sys.executable if pid == os.getpid() else REAL_STARTED(pid)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def settings(self, path: Path, data: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def gate_entry(self, command: str, on_failure: str | None = "block", matcher_on_failure: str | None = None) -> dict:
        hook = {"type": "command", "command": command, "timeout": 330}
        if on_failure is not None:
            hook["onFailure"] = on_failure
        matcher = {"matcher": "*", "hooks": [hook]}
        if matcher_on_failure is not None:
            matcher["onFailure"] = matcher_on_failure
        return {"hooks": {"PreToolUse": [matcher]}}

    def good_entry(self) -> dict:
        return self.gate_entry(shlex.join([self.interpreter, "-I", "-m", "steer_it.gate", "--wait", "300"]))

    def serve(self) -> None:
        server = verifier.Server(self.place / "socket", verifier.Book())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def warnings(self) -> list[str]:
        return [line for line in doctor.check([self.project / "sub"]) if line.startswith("warning:")]

    def test_doctor_finds_nothing_when_the_gate_is_installed_right(self):
        self.settings(self.config / "settings.json", self.good_entry())
        self.settings(self.project / ".claude" / "settings.json", {"permissions": {"allow": ["Bash(ls:*)"]}})
        self.serve()
        self.assertEqual(doctor.check([self.project / "sub"]), [])
        with mock.patch("builtins.print") as printed:
            self.assertEqual(doctor.run([str(self.project / "sub")]), 0)
        printed.assert_called_once_with(doctor.FINE)

    def test_doctor_warns_when_the_user_settings_have_no_gate_entry(self):
        self.serve()
        for name, data in (("missing", None), ("empty", {}), ("other hook", self.gate_entry("/usr/bin/true"))):
            with self.subTest(name):
                path = self.config / "settings.json"
                path.unlink(missing_ok=True)
                if data is not None:
                    self.settings(path, data)
                found = self.warnings()
                self.assertEqual(len(found), 1)
                self.assertIn(str(path), found[0])
                self.assertIn("no PreToolUse hook runs steer-it-gate", found[0])
                self.assertIn(shlex.join([self.interpreter, "-I", "-m", "steer_it.gate"]), found[0])

    def test_doctor_warns_when_the_gate_command_is_not_the_installed_tool_with_isolation(self):
        self.serve()
        for command in ("python3 -I -m steer_it.gate", shlex.join([self.interpreter, "-m", "steer_it.gate"]), "/home/x/checkout/.venv/bin/python -I -m steer_it.gate", "steer-it-gate"):
            with self.subTest(command):
                self.settings(self.config / "settings.json", self.gate_entry(command))
                found = self.warnings()
                self.assertEqual(len(found), 1)
                self.assertIn("not the installed STEER-IT tool with -I", found[0])
                self.assertIn(repr(command), found[0])

    def test_doctor_warns_when_the_gate_hook_does_not_block_on_failure(self):
        self.serve()
        command = shlex.join([self.interpreter, "-I", "-m", "steer_it.gate", "--wait", "300"])
        cases = (
            ("no onFailure", self.gate_entry(command, on_failure=None)),
            ("onFailure continue", self.gate_entry(command, on_failure="continue")),
            ("onFailure only on the matcher", self.gate_entry(command, on_failure=None, matcher_on_failure="block")),
        )
        for name, data in cases:
            with self.subTest(name):
                path = self.settings(self.config / "settings.json", data)
                found = self.warnings()
                self.assertEqual(len(found), 1, found)
                self.assertIn(str(path), found[0])
                self.assertIn('onFailure "block"', found[0])
                self.assertIn("hook object", found[0])
                self.assertIn("call runs", found[0])

    def test_doctor_warns_when_a_settings_file_sets_disable_all_hooks(self):
        self.settings(self.config / "settings.json", {**self.good_entry(), "disableAllHooks": False})
        self.serve()
        places = [
            self.project / ".claude" / "settings.json",
            self.project / "sub" / ".claude" / "settings.local.json",
            self.config / "settings.local.json",
            doctor.MANAGED,
        ]
        for path in places:
            self.settings(path, {"disableAllHooks": True, "permissions": {"allow": ["Bash(touch:*)"]}})
        outside = self.settings(self.root / "work" / ".claude" / "settings.json", {"disableAllHooks": True})
        found = self.warnings()
        self.assertEqual(len(found), len(places))
        for path in places:
            self.assertTrue(any(str(path) in line and "sets disableAllHooks" in line for line in found), path)
        self.assertFalse(any(str(outside) in line for line in found))

    def test_doctor_warns_when_a_settings_file_cannot_be_read(self):
        self.settings(self.config / "settings.json", self.good_entry())
        self.serve()
        broken = self.project / ".claude" / "settings.json"
        broken.parent.mkdir(parents=True)
        for text in ("{not json", '{"hooks": ' + "[" * 200_000):
            with self.subTest(text[:10]):
                broken.write_text(text)
                found = self.warnings()
                self.assertEqual(len(found), 1)
                self.assertIn(str(broken), found[0])

    def test_doctor_warns_when_the_server_does_not_run_from_the_installed_tool(self):
        self.interpreter = "/opt/other/bin/python"
        self.settings(self.config / "settings.json", self.good_entry())
        self.serve()
        found = self.warnings()
        self.assertEqual(len(found), 1)
        self.assertIn(f"pid {os.getpid()}", found[0])
        self.assertIn("not from the installed STEER-IT tool", found[0])

    def test_doctor_notes_a_missing_server_without_a_warning(self):
        self.settings(self.config / "settings.json", self.good_entry())
        found = doctor.check([self.project / "sub"])
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("note: no STEER-IT server answers"))
        with mock.patch("builtins.print"):
            self.assertEqual(doctor.run([str(self.project / "sub")]), 0)

    def shadow_entry(self) -> dict:
        return self.gate_entry(shlex.join([self.interpreter, "-I", "-m", "steer_it.shadow"]))

    def test_doctor_in_shadow_mode_ends_with_the_shadow_line_and_no_denied_note(self):
        self.settings(self.config / "settings.json", self.shadow_entry())
        found = doctor.check([self.project / "sub"])
        self.assertEqual([line for line in found if line.startswith("warning:")], [])
        self.assertFalse(any("denied" in line for line in found), found)
        self.assertTrue(any(line.startswith("note: no STEER-IT server answers") and "shadow mode needs none" in line for line in found), found)
        with mock.patch("builtins.print") as printed:
            self.assertEqual(doctor.run([str(self.project / "sub")]), 0)
        printed.assert_called_with(doctor.SHADOW_FINE)
        self.assertNotIn(mock.call(doctor.FINE), printed.call_args_list)

    def test_doctor_keeps_the_gate_lines_when_gate_and_shadow_are_both_installed(self):
        both = self.good_entry()
        both["hooks"]["PreToolUse"] += self.shadow_entry()["hooks"]["PreToolUse"]
        self.settings(self.config / "settings.json", both)
        found = doctor.check([self.project / "sub"])
        self.assertTrue(any("every gated call is denied" in line for line in found), found)
        with mock.patch("builtins.print") as printed:
            self.assertEqual(doctor.run([str(self.project / "sub")]), 0)
        printed.assert_called_with(doctor.FINE)

    def test_installed_interpreter_reads_the_first_line_of_steer_it_on_path(self):
        bin_folder = self.root / "bin"
        bin_folder.mkdir()
        script = bin_folder / "steer-it"
        script.write_text("#!/x/tools/steer-it/bin/python\nimport steer_it\n")
        script.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(bin_folder)}):
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), "/x/tools/steer-it/bin/python")
        script.write_text("#!/bin/sh\nexec python3 -m steer_it\n")
        with mock.patch.dict(os.environ, {"PATH": str(bin_folder)}):
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), "/bin/sh")
        with mock.patch.dict(os.environ, {"PATH": str(self.root / "nowhere")}):
            self.assertIsNone(REAL_INSTALLED_INTERPRETER())

    def test_installed_interpreter_is_beside_the_program_that_the_link_names(self):
        bin_folder, tool = self.root / "bin", self.root / "tools" / "steer-it" / "bin"
        for folder in (bin_folder, tool):
            folder.mkdir(parents=True)
        (tool / "python").symlink_to(sys.executable)
        (tool / "steer").write_text(f"#!/bin/sh\n'''exec' '{tool}/python' \"$0\" \"$@\"\n")
        (tool / "steer").chmod(0o755)
        (tool.parent / "pyvenv.cfg").touch()
        (bin_folder / "steer").symlink_to(tool / "steer")
        (bin_folder / "python").symlink_to(sys.executable)
        own = self.root / "own"
        own.mkdir()
        (own / "steer").symlink_to(bin_folder / "steer")
        for folder in (bin_folder, own):
            with mock.patch.dict(os.environ, {"PATH": str(folder)}):
                os.environ.pop("VIRTUAL_ENV", None)
                self.assertEqual(REAL_INSTALLED_INTERPRETER(), str(tool / "python"))

    def test_installed_interpreter_reads_steer_before_steer_it(self):
        bin_folder = self.root / "bin"
        bin_folder.mkdir()
        for name, python in (("steer", "/x/tools/steer-it/bin/python"), ("steer-it", "/x/old/bin/python")):
            script = bin_folder / name
            script.write_text(f"#!{python}\nimport steer_it\n")
            script.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(bin_folder)}):
            os.environ.pop("VIRTUAL_ENV", None)
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), "/x/tools/steer-it/bin/python")
            (bin_folder / "steer").unlink()
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), "/x/old/bin/python")

    def test_doctor_names_steer_when_no_installed_tool_is_on_path(self):
        self.interpreter = None
        found = doctor.check([self.project / "sub"])
        self.assertIn("warning: steer is not on PATH, so doctor cannot name the installed tool. Fix: install steer-it with uv tool install.", found)

    def test_installed_interpreter_skips_the_active_virtual_environment(self):
        venv, tool = self.root / "checkout" / ".venv", self.root / "tool"
        for folder, python in ((venv / "bin", f"{venv}/bin/python"), (tool, "/x/tools/steer-it/bin/python")):
            folder.mkdir(parents=True)
            script = folder / "steer-it"
            script.write_text(f"#!{python}\nimport steer_it\n")
            script.chmod(0o755)
        both = os.pathsep.join([str(venv / "bin"), str(tool)])
        with mock.patch.dict(os.environ, {"PATH": both, "VIRTUAL_ENV": str(venv)}):
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), "/x/tools/steer-it/bin/python")
        with mock.patch.dict(os.environ, {"PATH": str(venv / "bin"), "VIRTUAL_ENV": str(venv)}):
            self.assertIsNone(REAL_INSTALLED_INTERPRETER())
        with mock.patch.dict(os.environ, {"PATH": both}):
            os.environ.pop("VIRTUAL_ENV", None)
            self.assertEqual(REAL_INSTALLED_INTERPRETER(), f"{venv}/bin/python")


if __name__ == "__main__":
    unittest.main()
