import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import update
from tests import tool_settings

SOURCE = Path(steer_it.__file__).resolve().parent
WAIT = 120
PROGRAMS = ("steer", "steer-it", "steer-it-gate")
CHECK = "import sys; from pathlib import Path; from steer_it import doctor; print(doctor._gate_entry(Path(sys.argv[1]), doctor.installed_interpreter()))"
LAZY = "import steer_it, sys; print('ready', flush=True); sys.stdin.readline(); import steer_it.privacy; print(steer_it.privacy.__file__)"

OF_A_SESSION = ("CLAUDE", "CODEX", "COPILOT", "HERDR", "TMUX", "STEER", "ORCH_", "BASICLY_")
STARTS = """case "$1" in
agents) cat "$HOME/listed" 2>/dev/null || echo '[]' ;;
--bg) echo "$*" > "$HOME/started"; printf '[{"pid": %s, "sessionId": "11111111-1111-4111-8111-111111111111", "name": "plum", "cwd": "%s", "status": "idle", "kind": "background", "id": "bg1"}]' $PPID "$PWD" > "$HOME/listed" ;;
esac
exit 0"""

UPDATE_BETWEEN = """
import os, subprocess, sys
from steer_it import cli

listed, words = os.listdir, sys.argv[1:]


def update_after(place="."):
    names = listed(place)
    if words and any(name.endswith(".dist-info") for name in names):
        command = list(words)
        words.clear()
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    return names


os.listdir = update_after
print(cli._version(), len(words))
"""


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("uv"), "steer update needs Linux and uv")
class Update(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin, self.tools = self.home / ".local" / "bin", self.home / ".local" / "share" / "uv" / "tools"
        self.versions = self.home / ".local" / "share" / "steer-it" / "versions"
        self.uv = shutil.which("uv")
        kept = {name: value for name, value in os.environ.items() if not name.startswith(("UV_", "XDG_", "PYTHON", "GIT_", "VIRTUAL_ENV"))}
        self.environment = kept | {
            "HOME": str(self.home),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "UV_OFFLINE": "1",
            "UV_NO_CONFIG": "1",
            "UV_PYTHON": sys.executable,
            "UV_CACHE_DIR": str(self.root / "cache"),
        }
        self.fakes = f"{self.root / 'fake'}{os.pathsep}{self.environment['PATH']}"
        self.run_program(self.uv, "tool", "install", "--compile-bytecode", str(self.wheel("9.0.1")))

    def wheel(self, version: str, programs: tuple[str, ...] = PROGRAMS, broken: bool = False) -> Path:
        files = {f"steer_it/{place.relative_to(SOURCE)}": place.read_bytes() for place in SOURCE.rglob("*") if place.is_file() and "__pycache__" not in place.parts}
        if broken:
            files["steer_it/cli.py"] = b"import steer_it.not_there\n"
        about = f"steer_it-{version}.dist-info"
        points = {"steer-it-gate": "steer_it.gate:main"}
        files |= {
            f"{about}/METADATA": f"Metadata-Version: 2.1\nName: steer-it\nVersion: {version}\n".encode(),
            f"{about}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
            f"{about}/entry_points.txt": ("[console_scripts]\n" + "".join(f"{name} = {points.get(name, 'steer_it.cli:main')}\n" for name in programs)).encode(),
        }
        rows = [f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}" for name, data in files.items()]
        files[f"{about}/RECORD"] = "\n".join([*rows, f"{about}/RECORD,,", ""]).encode()
        place = self.root / f"steer_it-{version}-py3-none-any.whl"
        with zipfile.ZipFile(place, "w") as packed:
            for name, data in files.items():
                packed.writestr(name, data)
        return place

    def run_program(self, *words: str, code: int = 0, **extra: str) -> str:
        done = subprocess.run(words, env=self.environment | extra, cwd=self.root, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=WAIT)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def steer(self, *words: str, code: int = 0, **extra: str) -> str:
        return self.run_program(str(self.bin / "steer"), *words, code=code, **extra)

    def fake_uv(self, install: str) -> None:
        self.fake("uv", f'if [ "$2" = install ]; then {install}; fi\nexec {self.uv} "$@"')

    def fake(self, name: str, script: str) -> None:
        program = self.root / "fake" / name
        program.parent.mkdir()
        program.write_text(f"#!/bin/sh\n{script}\n")
        program.chmod(0o755)

    def files(self) -> set[str]:
        return {str(place) for place in (self.tools / "steer-it").resolve().rglob("*")}

    def test_the_command_and_the_hook_program_work_at_each_moment_of_two_updates(self):
        ended, failed, seen = threading.Event(), [], []

        def call(*words: str) -> None:
            while not ended.is_set():
                try:
                    done = subprocess.run([*words, "--version"], env=self.environment, cwd=self.root, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=WAIT)
                except OSError as error:
                    failed.append(str(error))
                    continue
                (failed if done.returncode else seen).append(done.stdout.strip() + done.stderr.strip())

        callers = [
            threading.Thread(target=call, args=(str(self.bin / "steer"),)),
            threading.Thread(target=call, args=(str(self.tools / "steer-it" / "bin" / "python"), "-I", "-m", "steer_it")),
        ]
        for caller in callers:
            caller.start()
        try:
            for version in ("9.0.2", "9.0.3"):
                self.assertIn(f"Updated to STEER-IT {version}.", self.steer("update", str(self.wheel(version))))
        finally:
            ended.set()
            for caller in callers:
                caller.join()
        self.assertEqual(failed, [])
        self.assertEqual(set(seen) - {"STEER-IT 9.0.1", "STEER-IT 9.0.2", "STEER-IT 9.0.3"}, set())
        self.assertIn("STEER-IT 9.0.2", seen)
        for program in ("steer", "steer-it"):
            self.assertEqual(self.run_program(str(self.bin / program), "--version").strip(), "STEER-IT 9.0.3")

    def test_a_program_names_its_own_version_when_an_update_ends_while_it_looks(self):
        python = str(self.tools / "steer-it" / "bin" / "python")
        for before, after in (("9.0.1", "9.0.2"), ("9.0.2", "9.0.3")):
            with self.subTest(before):
                said = self.run_program(python, "-I", "-c", UPDATE_BETWEEN, str(self.bin / "steer"), "update", str(self.wheel(after)))
                self.assertEqual(said.strip(), f"STEER-IT {before} 0")
                self.assertEqual(self.steer("--version").strip(), f"STEER-IT {after}")

    def test_a_program_that_runs_loads_the_rest_of_its_own_version(self):
        self.steer("update", str(self.wheel("9.0.2")))
        own = (self.tools / "steer-it").resolve()
        python = str(self.tools / "steer-it" / "bin" / "python")
        with subprocess.Popen([python, "-I", "-c", LAZY], env=self.environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as running:
            self.assertEqual(running.stdout.readline(), "ready\n")
            self.steer("update", str(self.wheel("9.0.3")))
            loaded = Path(running.communicate("\n", timeout=WAIT)[0].strip())
        self.assertEqual(running.returncode, 0)
        self.assertTrue(loaded.is_relative_to(own), loaded)
        self.assertFalse(own.samefile(self.tools / "steer-it"))

    def test_a_program_writes_nothing_into_the_installed_folder(self):
        self.steer("update", str(self.wheel("9.0.2")))
        self.fake("claude", "echo '[]'")
        before = self.files()
        self.steer("--version")
        self.steer("needs", PATH=self.fakes)
        self.assertEqual(self.files(), before)

    def test_an_update_that_is_killed_leaves_a_command_that_works_and_repairs_it(self):
        wheel = str(self.wheel("9.0.2"))
        self.fake_uv("kill -9 $PPID; exit 1")
        self.steer("update", wheel, code=-9, PATH=self.fakes)
        self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.1")
        self.steer("update", wheel)
        self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.2")

    def test_a_version_that_cannot_be_installed_or_does_not_run_changes_nothing(self):
        for source in (str(self.root / "not-there.whl"), str(self.wheel("9.0.2", broken=True))):
            with self.subTest(source=source):
                said = self.steer("update", source, code=1)
                self.assertTrue(said.endswith(f"The command steer still works. Run this again: steer update {source}\n"), said)
                self.assertNotIn("Traceback", said)
                self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.1")
                self.assertEqual([place.name for place in self.versions.iterdir()], ["lock"])

    def test_an_update_that_the_person_stops_names_the_command_that_repairs_it(self):
        wheel = str(self.wheel("9.0.2"))
        self.fake_uv("kill -INT $PPID; sleep 5; exit 1")
        said = self.steer("update", wheel, code=1, PATH=self.fakes)
        self.assertEqual(said, f"steer: the update was stopped\nThe command steer still works. Run this again: steer update {wheel}\n")

    @unittest.skipIf(os.getuid() == 0, "a folder without write permission does not stop root")
    def test_an_error_after_the_switch_names_the_command_that_repairs_it(self):
        wheel = str(self.wheel("9.0.2", (*PROGRAMS, "steer-new")))
        self.bin.chmod(0o500)
        self.addCleanup(self.bin.chmod, 0o700)
        said = self.steer("update", wheel, code=1)
        self.assertIn(f"Run this again: steer update {wheel}\n", said)
        self.assertIn("Start each STEER-IT program that runs again now", said)
        self.bin.chmod(0o700)
        self.steer("update", wheel)
        self.assertEqual(self.run_program(str(self.bin / "steer-new"), "--version").strip(), "STEER-IT 9.0.2")

    def test_the_first_update_after_an_install_with_uv_says_to_start_programs_again(self):
        first = self.steer("update", str(self.wheel("9.0.2")))
        second = self.steer("update", str(self.wheel("9.0.3")))
        self.assertIn("Start each STEER-IT program that runs again now", first)
        self.assertIn("keeps its version until you start it again", second)
        for said in (first, second):
            self.assertIn("press q in it, then run steer again", said)

    def test_an_update_in_another_tools_folder_leaves_the_versions_of_the_first(self):
        self.steer("update", str(self.wheel("9.0.2")))
        active = (self.tools / "steer-it").resolve().parent
        os.utime(active, (time.time() - 2 * update.KEEP_SECONDS,) * 2)
        other = {"UV_TOOL_DIR": str(self.root / "other"), "UV_TOOL_BIN_DIR": str(self.root / "other-bin")}
        self.run_program(self.uv, "tool", "install", str(self.wheel("9.0.1")), **other)
        self.steer("update", str(self.wheel("9.0.3")), **other)
        self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.2")

    def test_programs_follow_the_new_version_and_a_file_of_the_person_stays(self):
        self.steer("update", str(self.wheel("9.0.2", ("steer", "steer-it", "steer-new"))))
        self.assertEqual(self.run_program(str(self.bin / "steer-new"), "--version").strip(), "STEER-IT 9.0.2")
        self.assertFalse((self.bin / "steer-it-gate").is_symlink())
        (self.bin / "steer-own").write_text("mine")
        (self.bin / "steer-link").symlink_to(self.root / "nowhere")
        said = self.steer("update", str(self.wheel("9.0.3", ("steer", "steer-own", "steer-link"))))
        for name in ("steer-own", "steer-link"):
            self.assertIn(f"Not changed, because it is not from STEER-IT: {self.bin / name}", said)
        self.assertEqual((self.bin / "steer-own").read_text(), "mine")
        self.assertEqual(os.readlink(self.bin / "steer-link"), str(self.root / "nowhere"))

    def test_an_old_version_goes_after_an_hour_when_no_program_uses_it(self):
        folders = []
        for number in (2, 3, 4):
            self.steer("update", str(self.wheel(f"9.0.{number}")))
            folders.append((self.tools / "steer-it").resolve().parent)
        self.assertTrue(all(folder.is_dir() for folder in folders))
        for folder in folders:
            os.utime(folder, (time.time() - 2 * update.KEEP_SECONDS,) * 2)
        with subprocess.Popen([str(folders[0] / "steer-it" / "bin" / "python"), "-I", "-c", LAZY], env=self.environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as running:
            running.stdout.readline()
            self.steer("update", str(self.wheel("9.0.5")))
            self.assertTrue(folders[0].is_dir())
            running.communicate("\n", timeout=WAIT)
        self.assertFalse(folders[1].exists())
        self.assertTrue(folders[2].is_dir())

    def test_doctor_accepts_the_same_hook_command_before_and_after_an_update(self):
        settings = self.home / "settings.json"
        hook = {"type": "command", "command": f"{self.tools / 'steer-it' / 'bin' / 'python'} -I -m steer_it.gate --wait 300", "timeout": 330, "onFailure": "block"}
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}))
        asked = (str(self.tools / "steer-it" / "bin" / "python"), "-I", "-c", CHECK, str(settings))
        self.assertEqual(self.run_program(*asked).strip(), "[]")
        self.steer("update", str(self.wheel("9.0.2")))
        self.assertEqual(self.run_program(*asked).strip(), "[]")

    def test_uv_removes_the_programs_after_an_update(self):
        self.steer("update", str(self.wheel("9.0.2")))
        self.run_program(self.uv, "tool", "uninstall", "steer-it")
        self.assertEqual([place.name for place in self.bin.iterdir()], [])
        self.assertFalse((self.tools / "steer-it").is_symlink())

    def test_no_settings_hook_or_config_file_of_a_tool_changes_from_the_install_to_the_uninstall(self):
        self.run_program(self.uv, "tool", "uninstall", "steer-it")
        self.environment = {name: value for name, value in self.environment.items() if not name.startswith(OF_A_SESSION)} | {"XDG_RUNTIME_DIR": str(self.root / "run")}
        (self.root / "run").mkdir(mode=0o700)
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").touch()
        tool_settings.put(self.home, self.root)
        self.fake("claude", STARTS)
        before = tool_settings.held(self.home, self.root)
        steps = {
            "install": lambda: self.run_program(self.uv, "tool", "install", str(self.wheel("9.0.1"))),
            "start": lambda: self.steer("start", "plum", PATH=self.fakes),
            "update": lambda: self.steer("update", str(self.wheel("9.0.2"))),
            "list after the update": lambda: self.steer("status", PATH=self.fakes),
            "uninstall": lambda: self.run_program(self.uv, "tool", "uninstall", "steer-it"),
        }
        for name, step in steps.items():
            with self.subTest(name):
                step()
                self.assertEqual(tool_settings.held(self.home, self.root), before)
        self.assertIn("plum", (self.home / "started").read_text())

    def test_uv_can_still_install_over_an_update(self):
        self.steer("update", str(self.wheel("9.0.2")))
        self.run_program(self.uv, "tool", "install", "--force", str(self.wheel("9.0.3")))
        self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.3")
        self.steer("update", str(self.wheel("9.0.4")))
        self.assertEqual(self.steer("--version").strip(), "STEER-IT 9.0.4")


class Refused(unittest.TestCase):
    def test_another_system_gets_the_command_of_uv(self):
        with mock.patch.object(update.sys, "platform", "darwin"), self.assertRaisesRegex(update.SourceError, "uv tool install --compile-bytecode --force new.whl"):
            update._update("new.whl")

    def test_a_computer_that_cannot_exchange_folders_gets_only_the_command_of_uv(self):
        with tempfile.TemporaryDirectory() as folder:
            tools = Path(folder).resolve() / "tools"
            (tools / update.TOOL).mkdir(parents=True)
            with (
                mock.patch.object(update, "_uv", side_effect=lambda *words: str(tools if len(words) == 1 else tools.parent)),
                mock.patch.object(update, "_versions", return_value=tools.parent / "versions"),
                mock.patch.object(update, "_replace", side_effect=update.NoExchange("no exchange")),
                mock.patch.object(update.sys, "platform", "linux"),
                self.assertRaises(update.SourceError) as refused,
            ):
                update._update("new.whl")
        self.assertEqual(str(refused.exception), "no exchange. Nothing changed. Stop your sessions and run: uv tool install --compile-bytecode --force new.whl")

    def test_an_option_is_no_source(self):
        with self.assertRaisesRegex(update.SourceError, "steer update SOURCE"):
            update._update("--editable")


if __name__ == "__main__":
    unittest.main()
