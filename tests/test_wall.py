import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import codex, copilot, facts, herdr, wall
from steer_it.session import SourceError

TRACKER = Path(__file__).resolve().parents[1] / ".basicly" / "core" / "kit" / "tracker"
HOOK_ENDS_WITHIN = 10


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
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("")
        project = self.root / "project" / "lane"
        project.mkdir(parents=True)
        state = self.root / "state"
        self.home = self.root / "person"
        self.run = self.root / "run"
        self.temporary = self.root / "tmp"
        for folder in (state, self.home, self.run, self.temporary, self.root / "login"):
            folder.mkdir()
        self.login = self.root / "login"
        for name, folder in (("TEMPORARY", self.temporary), ("LOGIN", self.login)):
            place = mock.patch.object(wall, name, folder)
            place.start()
            self.addCleanup(place.stop)
        before = Path.cwd()
        os.chdir(project)
        self.addCleanup(os.chdir, before)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state), "BASICLY_TRACKER_STATE": str(state / "tracker"), "HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.run)})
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
        command = [*wall.around("sh", "dash", facts.FROM_COPILOT)[:-1], "test"]
        for path in (self.memory, self.store):
            with self.subTest(path=path):
                self.assertEqual(subprocess.run(["test", "-r", str(path)]).returncode, 0)
                self.assertNotEqual(subprocess.run([*command, "-r", str(path)]).returncode, 0)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_only_an_open_vault_can_be_written(self):
        vaults = self.root / "state" / "tracker" / "vaults"
        own, other = vaults / "own", vaults / "other"
        for vault in (own, other):
            vault.mkdir(parents=True)
            (vault / "records").write_text("private")
        script = 'for vault; do mkdir -p "$vault" && echo more >> "$vault/records" && cat "$vault/records"; done'
        for tool in (facts.FROM_CODEX, facts.FROM_COPILOT):
            for opened, shown in ((None, []), (own, ["private", "more"])):
                with self.subTest(tool, opened=opened), mock.patch.object(wall.tracker, "opened", return_value=opened):
                    (own / "records").write_text("private\n")
                    command = wall.around("sh", "dash", tool)
                    seen = subprocess.run([*command, "-c", script, "sh", *map(str, (own, other, vaults / "fresh"))], capture_output=True, text=True)
                    self.assertEqual(seen.stdout.split(), shown)
                    self.assertEqual((own / "records").read_text().split(), shown or ["private"])

    @unittest.skipUnless(shutil.which("bwrap") and TRACKER.is_dir() and sys.version_info >= (3, 14), "bubblewrap, the tracker kit or Python 3.14 is missing")
    def test_the_tracker_start_of_a_session_makes_no_copy_of_a_closed_vault(self):
        vaults = self.root / "state" / "tracker" / "vaults"
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {f"GIT_{who}_{what}": "test@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        for arguments in (["init", "-q", "--bare", str(self.root / "remote.git")], ["init", "-q", "."]):
            subprocess.run(["git", *arguments], check=True, env=clean)
        subprocess.run([sys.executable, "-B", str(TRACKER / "cli.py"), "vault-init", "--vault", str(self.root / "remote.git"), "--prefix", "plum", "--yes"], check=True, env=clean, capture_output=True)
        starts = [sys.executable, "-B", str(TRACKER / "bootstrap.py"), "--repository", "."]
        self.assertEqual(subprocess.run(starts, env=clean, capture_output=True).returncode, 0)
        own = next(place for place in vaults.iterdir() if place.is_dir())
        script = 'vaults=$1; shift; "$@" >/dev/null 2>&1; echo "$?"; find "$vaults" -type f | wc -l'
        for tool in (facts.FROM_CODEX, facts.FROM_COPILOT):
            for state in ("open", "closed", "no vault on this computer"):
                with self.subTest(state, tool=tool), mock.patch.object(wall.tracker, "opened", return_value=own if state == "open" else None):
                    kept = vaults.rename(self.root / "kept") if state == "no vault on this computer" else None
                    command = wall.around("sh", "dash", tool)
                    code, files = subprocess.run([*command, "-c", script, "sh", str(vaults), *starts], capture_output=True, text=True, timeout=HOOK_ENDS_WITHIN, env=clean).stdout.split()
                    self.assertEqual((code == "0", files != "0"), (state == "open", state == "open"))
                    if kept:
                        self.assertEqual(list(vaults.iterdir()), [])
                        vaults.rmdir()
                        kept.rename(vaults)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_vault_behind_a_link_is_hidden_and_opens(self):
        real = self.root / "disk" / "own"
        real.mkdir(parents=True)
        (real / "records").write_text("private")
        vaults = self.root / "state" / "tracker" / "vaults"
        for linked in ("the vault", "the folder of the vaults"):
            (vaults if linked == "the vault" else vaults.parent).mkdir(parents=True, exist_ok=True)
            (vaults / "own" if linked == "the vault" else vaults).symlink_to(real if linked == "the vault" else real.parent)
            for opened in (None, vaults / "own"):
                with self.subTest(linked, opened=opened), mock.patch.object(wall.tracker, "opened", return_value=opened):
                    command = [*wall.around("cat", "coreutils", facts.FROM_COPILOT), str(vaults / "own" / "records"), *([] if opened else [str(real / "records")])]
                    self.assertEqual(subprocess.run(command, capture_output=True, text=True).stdout, "private" if opened else "")
            shutil.rmtree(vaults) if linked == "the vault" else vaults.unlink()

    def test_vaults_that_are_no_folder_stop_the_start_with_the_right_advice(self):
        vaults = self.root / "state" / "tracker" / "vaults"
        vaults.parent.mkdir(parents=True)
        vaults.symlink_to(self.root / "nowhere")
        with mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, "Remove it"):
            wall.around("copilot", "Copilot", facts.FROM_COPILOT)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_herdr_socket_in_a_shared_folder_is_hidden_and_the_folder_stays_usable(self):
        for shared in (self.temporary, self.run):
            with self.subTest(shared=shared), contextlib.closing(socket.socket(socket.AF_UNIX)) as listener:
                listener.bind(str(shared / "plum.sock"))
                with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": str(shared / "plum.sock")}):
                    command = wall.around("sh", "dash", facts.FROM_COPILOT, herdr.folders())
                seen = subprocess.run([*command, "-c", 'test -S "$1/plum.sock" && echo open; echo more > "$1/new" && cat "$1/new"', "sh", str(shared)], capture_output=True, text=True).stdout
                self.assertEqual(seen, "more\n")

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_the_home_of_another_tool_stays_hidden_with_a_temporary_folder_and_a_socket_in_it(self):
        other = self.root / "other"
        (other / "tmp").mkdir(parents=True)
        (other / "history").write_text("private")
        for name in ("TMPDIR", "HERDR_SOCKET_PATH"):
            with self.subTest(name), mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(other), "TMPDIR": str(other / "tmp")} | ({name: str(other / "plum.sock")} if name == "HERDR_SOCKET_PATH" else {})):
                command = wall.around("cat", "coreutils", facts.FROM_COPILOT, (*wall.other_homes("copilot"), *herdr.folders()))
                self.assertEqual(subprocess.run([*command, str(other / "history")], capture_output=True, text=True).stdout, "")


class Homes(Workspace):
    def setUp(self):
        super().setUp()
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
            profile = next(part for part in self.opened(sandbox) if part.startswith("permissions.steer-it="))
            for path in self.files:
                with self.subTest(sandbox=sandbox, path=path):
                    self.assertIn(f'"{path.parent}"="deny"', profile)
            self.assertNotIn(str(self.kept.parent), profile)

    def test_the_codex_profile_denies_a_home_that_does_not_exist_yet(self):
        os.environ["COPILOT_HOME"] = str(self.root / "later")
        profile = next(part for part in self.opened("read-only") if part.startswith("permissions.steer-it="))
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


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
class OtherData(Workspace):
    def setUp(self):
        super().setUp()
        hidden = (".claude.json", ".claude.json.tmp.1", ".claude-other/memory.md", ".config/anthropic/key", ".config/claude-other/key", ".cache/claude-cli/log", ".local/share/claude-other/job", ".local/state/claude/lock")
        kept = (".gitconfig", ".config/git/ignore", ".cache/uv/wheel", ".local/share/claude/versions/1", "orchard/tree")
        self.hidden = [self.home / name for name in hidden] + [self.run / "cc-socks" / "1.sock", self.run / "bus", self.temporary / "claude-7" / "task", self.root / "more" / "claude-7" / "task"]
        os.environ["CLAUDE_CODE_TMPDIR"] = str(self.root / "more")
        self.kept = [self.home / name for name in kept] + [self.run / "other"]
        for path in (*self.hidden, *self.kept):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("private")
        (self.home / "link").symlink_to("orchard")
        for name, target in ((".claude-work", "dotfiles/work"), (".claude-gone", "dotfiles/gone")):
            (self.home / name).symlink_to(target)
        self.hidden += [self.home / "dotfiles" / "work" / "memory.md", self.home / ".claude-work" / "memory.md"]
        self.hidden[-2].parent.mkdir(parents=True)
        self.hidden[-2].write_text("private")

    def commands(self):
        for tool, sandbox in (("codex", None), ("codex", "read-only"), ("codex", "workspace-write"), ("copilot", None)):
            with mock.patch.object(wall, "check"), mock.patch.object(codex, "run_as_itself") as run:
                command = copilot._hidden_from_copilot() if tool == "copilot" else codex._open(sandbox, []) or list(run.call_args.args)
            yield f"{tool} {sandbox}", command[: command.index("--") + 1]

    def reads(self, command, *paths):
        script = 'for path; do [ -s "$path" ] && cat "$path" >/dev/null 2>&1 && echo "$path"; done'
        return subprocess.run([*command, "sh", "-c", script, "sh", *map(str, paths)], capture_output=True, text=True).stdout.split()

    def test_a_worker_reads_no_claude_code_data_and_keeps_the_rest(self):
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(self.reads(command, *self.hidden, *self.kept, self.home / "link" / "tree"), [*map(str, self.kept), str(self.home / "link" / "tree")])
                names = subprocess.run([*command, "ls", "-A", str(self.home)], capture_output=True, text=True).stdout.split()
                self.assertEqual([name for name in names if name.startswith(".claude.json")], [])

    def test_a_worker_writes_in_no_hidden_folder(self):
        for name, command in self.commands():
            with self.subTest(name):
                places = [command[at + 1] for at, option in enumerate(command) if option == "--tmpfs"]
                self.assertGreater(len(places), 8)
                script = 'for place; do ( : > "$place/new" ) 2>/dev/null && echo "$place"; done; true'
                self.assertEqual(subprocess.run([*command, "sh", "-c", script, "sh", *places], capture_output=True, text=True).stdout.split(), [])

    def test_a_worker_reads_and_reaches_nothing_in_the_runtime_folders_of_steer_it(self):
        named = self.root / "named"
        os.environ["STEER_IT_VERIFIER_DIR"] = str(named)
        os.environ["TMPDIR"] = str(self.root / "more")
        own = ("steer-it", "steer-it-verifier", "steerly", "steerly-verifier")
        places = [named, self.root / "more" / "steer-it-7", *(folder / name for folder in (self.run, self.login) for name in own)]
        script = "import socket, sys\nfor place in sys.argv[1:]:\n    try:\n        socket.socket(socket.AF_UNIX).connect(place + '/socket')\n        print(place)\n    except OSError:\n        pass\n"
        reach = [sys.executable, "-c", script, *map(str, places)]
        with contextlib.ExitStack() as after:
            for place in places:
                place.mkdir()
                (place / "asked.json").write_text("private")
                listener = after.enter_context(socket.socket(socket.AF_UNIX))
                listener.bind(str(place / "socket"))
                listener.listen(9)
            self.assertEqual(subprocess.run(reach, capture_output=True, text=True).stdout.split(), [*map(str, places)])
            for name, command in self.commands():
                with self.subTest(name):
                    self.assertEqual(self.reads(command, *(place / "asked.json" for place in places)), [])
                    self.assertEqual(subprocess.run([*command, *reach], capture_output=True, text=True).stdout, "")

    def test_the_wall_makes_the_folder_that_the_verifier_and_the_engine_use(self):
        for variables, made in (({}, [self.run / "steer-it", self.run / "steer-it-verifier"]), ({"XDG_RUNTIME_DIR": ""}, [self.temporary / f"steer-it-{os.getuid()}"])):
            with self.subTest(variables), mock.patch.dict(os.environ, variables), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(self.temporary)):
                next(self.commands())
                self.assertEqual([(place.is_dir(), place.stat().st_mode & 0o777) for place in made], [(True, 0o700)] * len(made))
        (self.run / "steer-it-verifier").rmdir()
        (self.run / "steerly-verifier").mkdir()
        with contextlib.closing(socket.socket(socket.AF_UNIX)) as listener:
            listener.bind(str(self.run / "steerly-verifier" / "socket"))
            next(self.commands())
        self.assertFalse((self.run / "steer-it-verifier").exists())

    def test_a_worker_gets_no_temporary_folder_that_is_hidden(self):
        for place, kept in ((self.temporary / "claude-7", False), (self.root / "more" / "claude-7" / "deep", False), (self.home / ".claude-late" / "tmp", False), (self.root / "more", True)):
            with self.subTest(place=place):
                os.environ["TMPDIR"] = str(place)
                next(self.commands())
                self.assertEqual("TMPDIR" in os.environ, kept)

    def test_a_file_or_home_that_comes_later_stays_hidden_from_a_running_worker(self):
        late = [self.home / ".claude.json", self.home / ".claude.json.tmp.2", self.home / ".claude" / "memory.md", self.home / ".claude-late" / "memory.md", self.run / "cc-socks" / "2.sock", self.run / "steer-it" / "asked.json", self.run / "steer-it-verifier" / "server.log", self.temporary / f"claude-{os.getuid()}" / "task"]
        for name, command in self.commands():
            with self.subTest(name):
                script = 'echo ready; read go; for path; do [ -s "$path" ] && echo "$path"; done; echo end'
                worker = subprocess.Popen([*command, "sh", "-c", script, "sh", *map(str, late)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                self.assertEqual(worker.stdout.readline(), "ready\n")
                for path in late:
                    path.parent.mkdir(exist_ok=True)
                    (self.home / "fresh").write_text("new")
                    os.replace(self.home / "fresh", path)
                self.assertEqual(worker.communicate("go\n", timeout=20)[0], "end\n")

    def test_a_worker_writes_in_its_folders_and_gets_an_error_at_the_top_of_the_home_folder(self):
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(subprocess.run([*command, "sh", "-c", f'echo more > "{self.home}/orchard/new"']).returncode, 0)
                self.assertEqual((self.home / "orchard" / "new").read_text(), "more\n")
                self.assertNotEqual(subprocess.run([*command, "sh", "-c", f'echo more > "{self.home}/lost"'], stderr=subprocess.DEVNULL).returncode, 0)

    def test_the_state_of_steer_it_stays_hidden_below_a_home_that_is_bound_again(self):
        os.environ["XDG_STATE_HOME"] = str(self.home / ".local" / "state")
        private, shared = (self.home / ".local" / "state" / "steer-it" / name / "facts.jsonl" for name in (facts.PRIVATE, facts.OPEN))
        for path in (private, shared):
            path.parent.mkdir(parents=True)
            path.write_text("fact")
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(self.reads(command, private, shared), [str(shared)])

    def test_a_second_mount_of_the_same_disk_shows_no_hidden_data(self):
        copy = self.root / "copy"
        copy.mkdir()
        outer = ["bwrap", "--dev-bind", "/", "/", "--ro-bind", str(self.root), str(copy)]
        paths = [copy / path.relative_to(self.root) for path in (*self.hidden, self.memory)]
        self.assertTrue(self.reads([*outer, "--"], *paths))
        script = (
            "import json, sys; from unittest import mock; from pathlib import Path; from steer_it import codex, wall; wall.TEMPORARY = wall.LOGIN = Path(sys.argv[1]);"
            "run = mock.patch.object(codex, 'run_as_itself').start(); mock.patch.object(wall, 'check').start(); codex._open(None, []);"
            "print(json.dumps(run.call_args.args))"
        )
        planned = subprocess.run(
            [*outer, "--", sys.executable, "-c", script, str(self.temporary)],
            capture_output=True, text=True, env=os.environ | {"PYTHONPATH": str(Path(wall.__file__).parents[1])},
        )
        command = json.loads(planned.stdout)
        self.assertEqual(command[:4], outer[:4])
        worker = [*outer, *command[4 : command.index("--") + 1]]
        self.assertEqual(self.reads(worker, *paths, *self.kept), [*map(str, self.kept)])

    def test_a_worker_does_not_start_where_its_folder_is_hidden(self):
        (self.home / ".claude-other" / "project").mkdir()
        os.chdir(self.home / ".claude-other" / "project")
        with self.assertRaisesRegex(SourceError, "cannot open this folder"):
            next(self.commands())
        os.chdir(self.home)
        with mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, "Start it in a project folder"):
            codex._open("read-only", [])

    def test_a_link_in_place_of_the_temporary_folder_stops_the_start_without_a_traceback(self):
        place = self.temporary / f"claude-{os.getuid()}"
        place.symlink_to(self.root / "nowhere")
        with self.assertRaisesRegex(SourceError, "Remove it"):
            next(self.commands())

    def test_a_worker_gets_no_secret_of_a_claude_code_session(self):
        names = ("CLAUDE_CODE_MESSAGING_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        os.environ.update(dict.fromkeys(names, "private"))
        next(self.commands())
        self.assertEqual([name for name in names if name in os.environ], [])


class CodexProfile(Workspace):
    def test_the_codex_profile_denies_each_private_folder(self):
        for sandbox in ("workspace-write", "read-only"):
            profile = codex._limits(sandbox)[-1]
            for folder in self.private:
                with self.subTest(sandbox=sandbox, folder=folder):
                    self.assertIn(f'"{folder}"="deny"', profile)


if __name__ == "__main__":
    unittest.main()
