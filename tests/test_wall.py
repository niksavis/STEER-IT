import contextlib
import io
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

from steer_it import asked, codex, copilot, engine, facts, herdr, home_view, migration, notes, passkeys, private_notes, resolver, sealed, wall
from steer_it.session import SourceError, state_folder
from tests.test_engine import stop_and_wait

TRACKER = Path(__file__).resolve().parents[1] / ".basicly" / "core" / "kit" / "tracker"
HOOK_ENDS_WITHIN = 10


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        away = tempfile.TemporaryDirectory()
        self.addCleanup(away.cleanup)
        self.away = Path(away.name).resolve()
        self.memory = self.root / ".basicly-local" / "orchestrator" / "memory.md"
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text("private")
        self.store = self.root / ".orchestrator" / "orders.jsonl"
        self.store.parent.mkdir()
        self.store.write_text("private")
        self.rules = self.root / ".steer-it-private" / "overseer" / "rules.md"
        self.rules.parent.mkdir(parents=True)
        self.rules.write_text("private")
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
        place = mock.patch.object(wall.tempfile, "gettempdir", return_value=str(self.temporary))
        place.start()
        self.addCleanup(place.stop)
        before = Path.cwd()
        os.chdir(project)
        self.addCleanup(os.chdir, before)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state), "BASICLY_TRACKER_STATE": str(state / "tracker"), "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_RUNTIME_DIR": str(self.run)})
        environment.start()
        self.addCleanup(environment.stop)
        for name, _ in home_view.CACHES:
            os.environ.pop(name, None)
            os.environ.pop(name.upper(), None)
        self.private = [self.root / ".basicly-local", self.root / ".orchestrator", self.root / ".steer-it-private"]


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
        for path in (self.memory, self.store, self.rules):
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
        for arguments in (["init", "-q", "--bare", str(self.away / "remote.git")], ["init", "-q", "."]):
            subprocess.run(["git", *arguments], check=True, env=clean)
        subprocess.run([sys.executable, "-B", str(TRACKER / "cli.py"), "vault-init", "--vault", str(self.away / "remote.git"), "--prefix", "plum", "--yes"], check=True, env=clean, capture_output=True)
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
        vaults.mkdir(parents=True)
        (vaults / "own").symlink_to(real)
        for opened in (None, vaults / "own"):
            with self.subTest(opened=opened), mock.patch.object(wall.tracker, "opened", return_value=opened):
                command = [*wall.around("cat", "coreutils", facts.FROM_COPILOT), str(vaults / "own" / "records"), *([] if opened else [str(real / "records")])]
                self.assertEqual(subprocess.run(command, capture_output=True, text=True).stdout, "private" if opened else "")

    def test_a_linked_vault_that_a_worker_could_redirect_stops_the_start(self):
        disk, vaults = self.root / "disk", self.root / "state" / "tracker" / "vaults"
        (disk / "own").mkdir(parents=True)
        (disk / "now").symlink_to(disk / "own")
        vaults.mkdir(parents=True)
        for target, advice in ((disk / "now", "goes through the link .*now"), (disk / "missing", "link to nothing")):
            (vaults / "own").symlink_to(target)
            for tool in (facts.FROM_CODEX, facts.FROM_COPILOT):
                with self.subTest(target=target.name, tool=tool), mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, advice):
                    wall.around("sh", "dash", tool)
            (vaults / "own").unlink()

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_closed_vault_is_hidden_where_the_tracker_puts_it_with_a_relative_state_folder(self):
        records = self.home / ".local" / "state" / "basicly-tracker" / "vaults" / "own" / "records"
        records.parent.mkdir(parents=True)
        records.write_text("private")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "relative", "BASICLY_TRACKER_STATE": ""}):
            command = [*wall.around("cat", "coreutils", facts.FROM_COPILOT), str(records)]
        self.assertEqual(subprocess.run(command, capture_output=True, text=True).stdout, "")

    def test_vaults_that_are_no_folder_stop_the_start_with_the_right_advice(self):
        vaults = self.root / "state" / "tracker" / "vaults"
        vaults.parent.mkdir(parents=True)
        for make, advice in ((lambda: vaults.write_text(""), "Remove it"), (lambda: vaults.symlink_to(self.root / "nowhere"), "in the place of the link")):
            make()
            with self.subTest(advice), mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, advice):
                wall.around("copilot", "Copilot", facts.FROM_COPILOT)
            vaults.unlink()

    def test_a_herdr_socket_in_a_shared_folder_stops_the_start_and_names_the_way_out(self):
        for shared, name in ((shared, name) for shared in (self.temporary, self.run, self.home, self.root) for name in herdr.SOCKETS):
            with self.subTest(shared=shared, name=name), mock.patch.dict(os.environ, {name: str(shared / "plum.sock")}), mock.patch.object(wall, "check"):
                with self.assertRaisesRegex(SourceError, name):
                    wall.around("copilot", "Copilot", facts.FROM_COPILOT, herdr.folders())

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_herdr_socket_in_its_own_folder_stays_hidden_after_herdr_starts_again(self):
        script = 'echo ready; read go; for path; do [ -e "$path" ] && echo "$path"; done; echo end'
        places = (self.run / "herdr", self.home / ".config" / "herdr", self.root / "more", self.temporary / "not made yet")
        for place in places[:-1]:
            place.mkdir(parents=True)
        for place, name in ((place, name) for place in reversed(places) for name in herdr.SOCKETS):
            late = [place / "plum.sock", place / "plum-client.sock", place / "session.json"]
            with self.subTest(place=place, name=name), mock.patch.dict(os.environ, {name: str(late[0]), "TMPDIR": str(place)}):
                command = wall.around("sh", "dash", facts.FROM_COPILOT, herdr.folders())
                worker = subprocess.Popen([*command, "-c", script, "sh", *map(str, late)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                self.assertEqual(worker.stdout.readline(), "ready\n")
                for path in late:
                    path.write_text("private")
                self.assertEqual(worker.communicate("go\n", timeout=20)[0], "end\n")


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
        hidden = (".claude.json", ".claude.json.tmp.1", ".claude-other/memory.md", ".config/anthropic/key", ".config/claude-other/key", ".cache/claude-cli/log", ".local/share/claude-other/job", ".local/state/claude/lock", ".cache/uv/wheel", ".local/share/claude/versions/1", "orchard/tree")
        kept = (".gitconfig", ".config/git/ignore")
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
                self.assertEqual(self.reads(command, *self.hidden, *self.kept, self.home / "link" / "tree"), [*map(str, self.kept)])
                names = subprocess.run([*command, "ls", "-A", str(self.home)], capture_output=True, text=True).stdout.split()
                self.assertEqual([name for name in names if name.startswith(".claude.json")], [])

    def test_a_worker_cannot_read_move_or_replace_the_private_folder(self):
        private = self.root / ".steer-it-private"
        script = 'cat "$1/overseer/rules.md"; mv "$1" "$1-moved" && mkdir -p "$1/overseer" && echo planted > "$1/overseer/rules.md"; rm -rf "$1"; mkdir -p "$1/overseer" && echo planted > "$1/overseer/rules.md"; true'
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(subprocess.run([*command, "sh", "-c", script, "sh", str(private)], capture_output=True, text=True).stdout, "")
                self.assertEqual((self.rules.read_text(), Path(f"{private}-moved").exists()), ("private", False))

    def test_a_worker_cannot_send_the_private_files_to_a_folder_of_its_own(self):
        earlier = {"lessons": self.root / ".orchestrator" / "lessons", "overseer": self.root / ".basicly-local" / "overseer"}
        script = 'mkdir -p "$1/.orchestrator/lessons" "$1/.basicly-local/overseer" "$1/.steer-it-private/lessons" "$1/.steer-it-private/overseer"; : > "$1/.orchestrator/lessons/orch-lessons-root"; echo planted > "$1/.steer-it-private/overseer/rules.md"; true'
        for age in ("older", "no folder", "fresh"):
            for number in range(4):
                for name in (".steer-it-private", ".orchestrator", ".basicly-local"):
                    shutil.rmtree(self.root / name, ignore_errors=True)
                if age == "older":
                    for folder in earlier.values():
                        folder.mkdir(parents=True)
                    (earlier["lessons"] / resolver.LESSONS_MARKER).touch()
                if age == "fresh":
                    resolver.make_private_folder(self.root)
                name, command = list(self.commands())[number]
                with self.subTest(name, age=age):
                    before = {part: resolver.private_folder(self.root, part) for part in earlier}
                    subprocess.run([*command, "sh", "-c", script, "sh", str(self.root)], capture_output=True)
                    self.assertEqual({part: resolver.private_folder(self.root, part) for part in earlier}, before)
                    self.assertEqual(before, earlier if age == "older" else {part: self.root / ".steer-it-private" / part for part in earlier})
                    self.assertFalse((self.root / ".steer-it-private" / "overseer" / "rules.md").exists())

    def test_a_worker_writes_in_no_hidden_folder(self):
        for name, command in self.commands():
            with self.subTest(name):
                places = [command[at + 1] for at, option in enumerate(command) if option == "--tmpfs"]
                for forgotten in (".cache", ".cargo", ".gradle"):
                    places.remove(str(self.home / forgotten))
                self.assertGreater(len(places), 8)
                script = 'for place; do ( : > "$place/new" ) 2>/dev/null && echo "$place"; done; true'
                self.assertEqual(subprocess.run([*command, "sh", "-c", script, "sh", *places], capture_output=True, text=True).stdout.split(), [])

    def test_a_worker_reads_and_reaches_nothing_in_the_runtime_folders_of_steer_it(self):
        named = self.root / "named"
        os.environ["STEER_IT_VERIFIER_DIR"] = str(named)
        os.environ["TMPDIR"] = str(self.root / "more")
        own = ("steer-it", "steer-it/cockpit", "steer-it-verifier", "steerly", "steerly-verifier")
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

    @unittest.skipUnless(shutil.which("tmux"), "tmux is not on PATH")
    def test_a_worker_cannot_list_the_engine_folder_or_ask_the_engine_for_its_windows(self):
        hosting = engine.TmuxEngine(engine.folder())
        self.assertTrue(hosting.socket.is_relative_to(self.run))
        hosting.start(["sleep", "600"])
        self.addCleanup(stop_and_wait, hosting, self.root)
        listed = ["ls", "-A", str(hosting.folder)]
        asked_for = ["tmux", "-S", str(hosting.socket), "-f", os.devnull, "list-windows", "-a"]
        for question in (listed, asked_for):
            self.assertIn({"ls": hosting.socket.name, "tmux": "cockpit"}[question[0]], subprocess.run(question, capture_output=True, text=True).stdout)
        for name, command in self.commands():
            for question in (listed, asked_for):
                with self.subTest(name, asks=question[0]):
                    answer = subprocess.run([*command, *question], capture_output=True, text=True)
                    self.assertNotEqual(answer.returncode, 0)
                    self.assertEqual(answer.stdout, "")

    def test_the_folder_that_the_verifier_or_the_engine_uses_later_stays_hidden(self):
        own = ("steer-it", "steer-it-verifier")
        cases = (
            ({}, [*(self.run / name for name in own), *(self.login / name for name in own), self.temporary / f"steer-it-{os.getuid()}"]),
            ({"XDG_RUNTIME_DIR": ""}, [self.root / "x" / f"steer-it-{os.getuid()}", *(self.login / name for name in own)]),
            ({"STEER_IT_VERIFIER_DIR": str(self.root / "x" / "named")}, [self.root / "x" / "named"]),
        )
        (self.root / "x").mkdir()
        for variables, places in cases:
            with self.subTest(variables), mock.patch.dict(os.environ, variables), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(self.root / "x")):
                commands = list(self.commands())
                self.assertEqual([(place.is_dir(), place.stat().st_mode & 0o777) for place in places], [(True, 0o700)] * len(places))
                for place in places:
                    (place / "asked.json").write_text("private")
                for name, command in commands:
                    self.assertEqual(self.reads(command, *(place / "asked.json" for place in places)), [], name)

    def test_a_verifier_folder_that_cannot_be_hidden_stops_the_start_with_the_right_advice(self):
        (self.root / "file").write_text("")
        for place, advice in ((self.root / "missing" / "named", "parent folder"), (self.root / "file", "Remove it")):
            for name in ("STEER_IT_VERIFIER_DIR", "STEERLY_VERIFIER_DIR"):
                with self.subTest(place=place, name=name), mock.patch.dict(os.environ, {name: str(place)}), self.assertRaisesRegex(SourceError, advice):
                    next(self.commands())
        with mock.patch.dict(os.environ, {"STEER_IT_VERIFIER_DIR": str(self.root / "named"), "STEERLY_VERIFIER_DIR": str(self.root / "missing" / "named")}):
            next(self.commands())

    def test_a_worker_reads_no_passkey_and_changes_no_setting_and_steer_still_works_there(self):
        settings = self.home / ".config" / "steer-it"
        os.environ["XDG_CONFIG_HOME"] = str(settings.parent)
        commands = list(self.commands())
        (settings / "config.toml").write_text("read_sessions = true\n")
        (settings / "passkeys" / "phone.json").write_text("private")
        script = 'for place in "$1/passkeys/new.json" "$1/passkeys/phone.json" "$1/config.toml" "$1/new"; do ( echo more > "$place" ) 2>/dev/null && echo "$place"; done; mv "$1" "$1-moved" 2>/dev/null && echo moved; mv "$1/passkeys" "$1/other" 2>/dev/null && echo moved; true'
        source = {name: value for name, value in os.environ.items() if name not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID")} | {"PYTHONPATH": str(Path(wall.__file__).parents[1])}
        for name, command in commands:
            with self.subTest(name):
                self.assertEqual(self.reads(command, settings / "passkeys" / "phone.json", settings / "config.toml"), [str(settings / "config.toml")])
                self.assertEqual(subprocess.run([*command, "sh", "-c", script, "sh", str(settings)], capture_output=True, text=True).stdout, "")
                session = {"CODEX_THREAD_ID" if name.startswith("codex") else "COPILOT_AGENT_SESSION_ID": "0199f4c0-0000-7000-8000-000000000001"}
                for words in (["facts"], ["state", "set", "--state", "working"]):
                    done = subprocess.run([*command, sys.executable, "-B", "-m", "steer_it", *words], capture_output=True, text=True, env=source | session)
                    self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual([place.name for place in (settings / "passkeys").iterdir()], ["phone.json"])

    def test_a_worker_cannot_put_another_folder_in_the_place_of_one_that_steer_it_trusts(self):
        places = {"usual": self.home / ".config", "deeper": self.home / "a" / "b", "beside the home": self.root / "x" / "y", "in the project": Path.cwd() / "settings"}
        for case, base in places.items():
            base.mkdir(parents=True, exist_ok=True)
            changed = {"XDG_CONFIG_HOME": str(base), "XDG_STATE_HOME": str(base / "state")}
            with mock.patch.dict(os.environ, changed), mock.patch.object(asked, "_in_memory", return_value=True):
                for name, command in self.commands():
                    with self.subTest(case, name=name):
                        trusted = {"passkeys": passkeys.folder(), "state": state_folder(), "requests": asked.folder(), "socket": migration.verifier_folder(self.run)}
                        script = 'for place in "$@"; do mkdir -p -m 700 "$place" && echo planted > "$place/planted"; done'
                        old = [base / "steerly" / "passkeys", base / "state" / "steerly", self.run / "steerly", self.run / "steerly-verifier"]
                        subprocess.run([*command, "sh", "-c", script, "sh", *map(str, old)], capture_output=True)
                        with socket.socket(socket.AF_UNIX) as server, contextlib.chdir(self.run / "steerly-verifier"):
                            Path("socket").unlink(missing_ok=True)
                            server.bind("socket")
                        above = [place for folder in (base / "steer-it", base / "state" / "steer-it") for place in folder.parents if place.is_relative_to(self.root) and place != self.root]
                        moving = 'for place; do mv "$place" "$place-moved" 2>/dev/null && echo "$place"; done; true'
                        self.assertEqual(subprocess.run([*command, "sh", "-c", moving, "sh", *map(str, above)], capture_output=True, text=True).stdout, "")
                        self.assertEqual({"passkeys": passkeys.folder(), "state": state_folder(), "requests": asked.folder(), "socket": migration.verifier_folder(self.run)}, trusted)
                        self.assertEqual([place for place in trusted.values() if (place / "planted").exists()], [])

    def test_a_link_that_a_worker_could_replace_stops_the_start(self):
        for variable, name in (("XDG_CONFIG_HOME", "settings folder"), ("XDG_STATE_HOME", "state folder"), ("XDG_RUNTIME_DIR", "runtime folder"), ("STEER_IT_VERIFIER_DIR", "folder of STEER_IT"), ("STEERLY_VERIFIER_DIR", "folder of STEERLY"), ("BASICLY_TRACKER_STATE", "vaults")):
            for linked in ("itself", "above") if name in ("settings folder", "state folder") else ("above",):
                with self.subTest(name, linked=linked):
                    base = self.root / f"{variable}-{linked}"
                    real = self.root / f"{variable}-{linked}-real"
                    (real / "steer-it").mkdir(parents=True)
                    if linked == "above":
                        base.symlink_to(real)
                    else:
                        base.mkdir()
                        (base / "steer-it").symlink_to(real / "steer-it")
                    with mock.patch.dict(os.environ, {variable: str(base)}), mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, f"{name}.*link"):
                        wall.around("sh", "dash", facts.FROM_CODEX)
        (self.root / "saved").mkdir()
        (self.root / "state" / "basicly-briefs").symlink_to(self.root / "saved")
        with mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, "saved session prompts.*link"):
            wall.around("sh", "dash", facts.FROM_CODEX)
        (self.root / "state" / "basicly-briefs").unlink()
        with mock.patch.object(wall, "check"), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(self.root / "XDG_STATE_HOME-above")), self.assertRaisesRegex(SourceError, "temporary folder.*link"):
            wall.around("sh", "dash", facts.FROM_CODEX)
        settings = self.home / ".config" / "steer-it"
        (self.root / "keys").mkdir()
        settings.mkdir(parents=True, exist_ok=True)
        if (settings / "passkeys").is_dir():
            (settings / "passkeys").rmdir()
        (settings / "passkeys").symlink_to(self.root / "keys")
        with mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, "passkeys.*link"):
            wall.around("sh", "dash", facts.FROM_CODEX)

    def test_the_settings_can_be_a_linked_folder_when_no_link_can_be_replaced(self):
        dotfiles = self.home / "dotfiles"
        for case, folder, refused in (("a folder", dotfiles / "config", False), ("another link", dotfiles / "now" / "config", True), ("a link in a closed folder", dotfiles / "closed" / "now" / "config", True)):
            with self.subTest(case):
                (dotfiles / "v1" / "config").mkdir(parents=True, exist_ok=True)
                if refused:
                    folder.parent.parent.mkdir(exist_ok=True)
                    folder.parent.symlink_to(dotfiles / "v1")
                    if folder.parent.parent != dotfiles:
                        folder.parent.parent.chmod(0o500)
                        self.addCleanup(folder.parent.parent.chmod, 0o700)
                else:
                    folder.mkdir()
                linked = self.home / f".config-{case.replace(' ', '-')}"
                linked.symlink_to(folder)
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(linked)}), mock.patch.object(wall, "check"):
                    if refused:
                        self.assertRaisesRegex(SourceError, "settings folder.*link.*now", wall.around, "sh", "dash", facts.FROM_CODEX)
                    else:
                        wall.around("sh", "dash", facts.FROM_CODEX)

    def test_a_worker_cannot_open_a_closed_parent_folder_and_move_what_is_in_it(self):
        base = self.root / "closed" / "config"
        (base / "steer-it" / "passkeys").mkdir(parents=True)
        base.parent.chmod(0o500)
        self.addCleanup(base.parent.chmod, 0o700)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(base)}):
            for name, command in self.commands():
                with self.subTest(name):
                    moved = subprocess.run([*command, "sh", "-c", 'chmod 700 "$1"; mv "$2" "$2-moved" 2>/dev/null && echo moved; true', "sh", str(base.parent), str(base)], capture_output=True, text=True)
                    self.assertEqual(moved.stdout, "")

    def test_the_wall_never_binds_the_root_folder_again(self):
        with mock.patch.object(wall, "check"), mock.patch.object(home_view, "changeable", return_value=True), mock.patch.object(wall, "_own_paths"):
            command = wall.around("sh", "dash", facts.FROM_CODEX)
        self.assertNotIn(("--bind", "/"), list(zip(command, command[1:])))

    def test_an_approval_server_from_before_the_new_name_stops_the_start(self):
        settings = self.home / ".config" / "steerly"
        settings.mkdir(parents=True)
        for place in (self.run / "steerly-verifier", self.login / "steerly-verifier"):
            place.mkdir(mode=0o700)
            with self.subTest(place=place.parent.name), socket.socket(socket.AF_UNIX) as server, contextlib.chdir(place):
                server.bind("socket")
                for tool in (facts.FROM_CODEX, facts.FROM_COPILOT):
                    with mock.patch.object(wall, "check"), self.assertRaisesRegex(SourceError, "older version"):
                        wall.around("sh", "dash", tool)
                if place.parent == self.run:
                    self.assertFalse(settings.is_symlink())
                self.assertFalse((place.parent / "steer-it-verifier").exists())
            (place / "socket").unlink()
        with mock.patch.object(wall, "check"):
            wall.around("sh", "dash", facts.FROM_CODEX)
        self.assertTrue(settings.is_symlink())

    def test_a_herdr_folder_that_is_made_later_stays_hidden(self):
        with mock.patch.object(wall.shutil, "which", return_value="/usr/bin/herdr"):
            commands = list(self.commands())
        place = self.home / ".config" / "herdr" / "session.json"
        place.write_text("private")
        for name, command in commands:
            with self.subTest(name):
                self.assertEqual(self.reads(command, place), [])
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": str(self.root / "missing" / "herdr" / "plum.sock")}), self.assertRaisesRegex(SourceError, "parent folder"):
            next(self.commands())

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

    def test_a_worker_writes_in_its_project_and_gets_an_error_in_the_rest_of_the_home_folder(self):
        (self.home / "plum").mkdir()
        os.chdir(self.home / "orchard")
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(subprocess.run([*command, "sh", "-c", f'echo more > "{self.home}/orchard/new"']).returncode, 0)
                self.assertEqual((self.home / "orchard" / "new").read_text(), "more\n")
                for place in ("lost", "plum/lost"):
                    self.assertNotEqual(subprocess.run([*command, "sh", "-c", f'echo more > "{self.home}/{place}"'], stderr=subprocess.DEVNULL).returncode, 0)

    def test_a_cache_of_another_tool_that_comes_later_stays_hidden(self):
        shared = self.home / "shared"
        other = {"codex": "copilot", "copilot": "codex"}
        for chosen in (None, shared):
            for name, command in self.cached(chosen):
                cache = chosen or self.home / ".cache"
                late = [cache / "claude-cli-late" / "log", cache / other[name.split()[0]] / "log", self.home / ".cache" / "claude-late" / "log"]
                with self.subTest(name, cache=cache.name):
                    script = 'echo ready; read go; for path; do [ -s "$path" ] && echo "$path"; done; echo end'
                    worker = subprocess.Popen([*command, "sh", "-c", script, "sh", *map(str, late)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                    self.assertEqual(worker.stdout.readline(), "ready\n")
                    for path in late:
                        path.parent.mkdir(exist_ok=True)
                        path.write_text("private")
                    self.assertEqual(worker.communicate("go\n", timeout=20)[0], "end\n")
                    self.assertEqual(self.reads(command, *late), [])
                for path in late:
                    path.unlink()
                    path.parent.rmdir()

    def cached(self, folder):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(folder)} if folder else {}):
            if folder:
                (folder / "uv").mkdir(parents=True)
            for tool, make in (("codex", lambda: codex._command(None)), ("copilot", copilot._hidden_from_copilot)):
                with mock.patch.object(wall, "check"):
                    command = make()
                yield tool, command[: command.index("--") + 1]

    def test_a_worker_keeps_what_it_builds_in_a_cache_of_its_own_and_loses_a_new_one(self):
        for name, command in self.commands():
            with self.subTest(name):
                cache = self.home / ".cache"
                self.assertEqual(subprocess.run([*command, "sh", "-c", f'echo more > "{cache}/uv/kept" && mkdir "{cache}/new" && echo more > "{cache}/new/file" && cat "{cache}/new/file"'], capture_output=True, text=True).stdout, "more\n")
                self.assertEqual(self.reads(command, cache / "uv" / "kept", cache / "new" / "file"), [str(cache / "uv" / "kept")])
                self.assertEqual([place.name for place in (cache / "uv").iterdir()], ["wheel"])
                self.assertFalse((cache / "new").exists())

    def test_a_temporary_or_runtime_folder_in_the_cache_folder_keeps_the_protection(self):
        cache = self.home / ".cache"
        for name in ("TMPDIR", "XDG_RUNTIME_DIR"):
            (cache / name).mkdir()
            with mock.patch.dict(os.environ, {name: str(cache / name)}), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(cache / "TMPDIR")):
                for tool, command in self.commands():
                    with self.subTest(tool, variable=name):
                        late = cache / "claude-cli-late" / "log"
                        late.parent.mkdir()
                        late.write_text("private")
                        self.assertEqual(self.reads(command, late), [])
                        late.unlink()
                        late.parent.rmdir()

    def test_a_cache_folder_that_does_not_exist_yet_is_protected(self):
        cache = self.home / "orchard" / "cache"
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
            commands = [*self.commands()]
        (cache / "claude-cli").mkdir()
        (cache / "claude-cli" / "log").write_text("private")
        for tool, command in commands:
            with self.subTest(tool):
                self.assertEqual(self.reads(command, cache / "claude-cli" / "log"), [])

    def test_a_session_does_not_start_where_its_new_files_are_lost(self):
        os.chdir(self.home / ".cache")
        with self.assertRaisesRegex(SourceError, "is a cache folder, and what a session makes directly in it is lost"):
            next(self.commands())
        os.chdir(self.home / "orchard")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "."}):
            for name, command in self.commands():
                with self.subTest(name):
                    self.assertEqual(subprocess.run([*command, "sh", "-c", "echo more > work"]).returncode, 0)
                    self.assertEqual((self.home / "orchard" / "work").read_text(), "more\n")
                    (self.home / "orchard" / "work").unlink()

    def test_a_cache_folder_that_the_wall_cannot_show_stops_the_start_with_advice(self):
        cache = self.home / "orchard" / "cache"
        cache.mkdir()
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}):
            with mock.patch.object(wall, "_shown", side_effect=lambda folder, hidden: [] if folder != cache else self.fail_to_list()), self.assertRaisesRegex(SourceError, f"cannot read the cache folder {cache} .PermissionError.*Make it readable"):
                next(self.commands())
            for number in range(3000):
                (cache / f"codex{number}").touch()
            with self.assertRaisesRegex(SourceError, f"it takes 8900. Remove old entries directly in .*{cache}"):
                next(self.commands())

    def fail_to_list(self):
        raise PermissionError

    def test_a_cache_folder_that_is_mounted_as_another_one_stays_readable(self):
        cache, other = self.home / ".cache", self.root / "shared"
        other.mkdir()
        copies = {cache: [other], other: [cache]}
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(other)}), mock.patch.object(wall, "_copies", side_effect=lambda place, mounts: copies.get(place, [])):
            for name, command in self.commands():
                with self.subTest(name):
                    for place in (cache / "new", other / "uv" / "new"):
                        self.assertEqual(subprocess.run([*command, "sh", "-c", 'echo more > "$1" && cat "$1"', "sh", str(place)], capture_output=True, text=True).stdout, "more\n")

    def test_a_cache_variable_opens_no_second_mount_of_a_hidden_folder(self):
        second = self.root / "second"
        second.mkdir()
        (second / "memory.md").write_text("private")
        for first in (self.home, self.root / ".basicly-local"):
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(second)}), mock.patch.object(wall, "_copies", side_effect=lambda place, mounts: [second] if place == first else []):
                for name, command in self.commands():
                    with self.subTest(name, first=first.name):
                        self.assertEqual(self.reads(command, second / "memory.md"), [])

    def test_a_cache_folder_that_is_a_link_to_nothing_stops_the_start(self):
        link = self.home / "orchard" / "cache"
        link.symlink_to(self.root / "gone")
        for cache in (link, link / "inner"):
            with self.subTest(cache.name), mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}), self.assertRaisesRegex(SourceError, f"{link} is a link to a folder that does not exist"):
                next(self.commands())

    def test_a_start_in_a_second_mount_that_the_wall_covers_is_refused(self):
        second = self.root / "second"
        (second / "project").mkdir(parents=True)
        os.chdir(second / "project")
        with mock.patch.object(wall, "_copies", side_effect=lambda place, mounts: [second] if place == self.home / ".cache" else []), self.assertRaisesRegex(SourceError, f"because {second} is a second mount"):
            next(self.commands())

    def test_a_cache_folder_that_holds_shared_places_stays_as_it_is(self):
        for folder in (self.home, self.temporary, self.root):
            with self.subTest(folder=folder.name), mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(folder)}):
                self.assertNotIn(str(folder), wall._caches("codex"))

    def test_the_cache_folder_opens_nothing_that_the_wall_hides(self):
        for name in (".claude-other", ".config/anthropic", "dotfiles/work"):
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / name)}):
                for tool, command in self.commands():
                    with self.subTest(tool, folder=name):
                        self.assertEqual(self.reads(command, *self.hidden), [])

    def first_start(self, tool, home, **places):
        home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(self.root / "settings"), **places}):
            return next(command for name, command in self.commands() if name.startswith(tool))

    def test_a_tool_writes_in_its_own_folders_at_the_first_start_in_a_new_home(self):
        for tool, wanted in (("codex", (".codex",)), ("copilot", (".copilot", ".cache/copilot"))):
            for folder in wanted:
                with self.subTest(tool=tool, folder=folder):
                    home = self.root / f"{tool}-{Path(folder).name}"
                    command = self.first_start(tool, home)
                    self.assertEqual(subprocess.run([*command, "sh", "-c", f'mkdir "{home}/{folder}/new"']).returncode, 0)
                    self.assertTrue((home / folder / "new").is_dir())
                    self.assertEqual((home / folder).stat().st_mode & 0o777, 0o700)

    def test_a_first_start_uses_the_folders_that_the_person_chose(self):
        home = self.root / "new"
        own, cache = home / "own" / "copilot", home / "own" / "cache"
        command = self.first_start("copilot", home, COPILOT_HOME=str(own), XDG_CACHE_HOME=str(cache))
        self.assertEqual(subprocess.run([*command, "mkdir", str(own / "new"), str(cache / "copilot" / "new")]).returncode, 0)
        self.assertTrue((own / "new").is_dir() and (cache / "copilot" / "new").is_dir())
        self.assertFalse((home / ".copilot").exists() or (home / ".cache").exists())
        for name in ("COPILOT_CACHE_HOME", "COPILOT_PKG_CACHE_HOME"):
            with self.subTest(name):
                home = self.root / name
                command = self.first_start("copilot", home, **{name: str(home / "chosen")})
                self.assertEqual(subprocess.run([*command, "mkdir", str(home / "chosen" / "new")]).returncode, 0)
                self.assertTrue((home / "chosen" / "new").is_dir())

    def test_a_folder_that_cannot_be_made_for_the_first_start_stops_it_and_is_named(self):
        for tool, folder, wanted in (("codex", ".codex", ".codex"), ("copilot", ".copilot", ".copilot"), ("copilot", ".cache", ".cache/copilot")):
            with self.subTest(tool=tool, folder=folder):
                home = self.root / f"{tool}-{folder}"
                home.mkdir()
                (home / folder).symlink_to(home / "nothing")
                with mock.patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(self.root / "settings")}), self.assertRaisesRegex(SourceError, f"cannot make the folder {home / wanted}, which {tool} needs .*{home / folder} is not a folder. Remove it, then start again"):
                    wall.around("sh", "dash", {"codex": facts.FROM_CODEX, "copilot": facts.FROM_COPILOT}[tool])

    def test_the_state_of_steer_it_stays_hidden_below_a_home_that_is_bound_again(self):
        os.environ["XDG_STATE_HOME"] = str(self.home / ".local" / "state")
        private, shared = (self.home / ".local" / "state" / "steer-it" / name / "facts.jsonl" for name in (facts.PRIVATE, facts.OPEN))
        for path in (private, shared):
            path.parent.mkdir(parents=True)
            path.write_text("fact")
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(self.reads(command, private, shared), [str(shared)])

    def test_a_worker_finds_shared_notes_and_no_private_one_by_file_ref_or_fetch(self):
        state = self.home / ".local" / "state"
        os.environ["XDG_STATE_HOME"] = str(state)
        store = self.root / "project" / "lane" / "store.git"
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(store)], env=clean, check=True)
        notes.choose(str(store))
        key = sealed.new_key()
        private_notes.choose(key)
        with contextlib.redirect_stdout(io.StringIO()):
            facts.add("garden", "the private pear tree", False)
            self.assertEqual(facts.add("garden", "the open fig tree", True), 0)
            self.assertEqual(notes.sync(), 0)
        copied = state / "steer-it" / facts.OTHERS / facts.OPEN / f"{'f' * 16}.jsonl"
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_text("fact")
        private = facts.path(facts.PRIVATE)
        settings, locked = (state / "steer-it" / facts.NOTES / name for name in ("settings.json", private_notes.FILE))
        from_there = facts.copies(facts.PRIVATE) / f"{'f' * 16}.jsonl"
        from_there.parent.mkdir(parents=True)
        from_there.write_text("the private pear tree")
        self.assertIn(key, locked.read_text())
        script = 'cd "$2" && git init -q --bare --template= taken && cd taken && git fetch -q "$1" "+refs/*:refs/*" && git cat-file --batch-all-objects --batch; git -C "$1" for-each-ref --format="%(refname)" | while read -r ref; do git -C "$1" grep -h -e tree "$ref"; done; cat "$3" || true; rm -r "$2/taken"'
        for name, command in self.commands():
            with self.subTest(name):
                self.assertEqual(self.reads(command, private, settings, locked, from_there, copied, facts.path(facts.OPEN)), [str(copied), str(facts.path(facts.OPEN))])
                done = subprocess.run([*command, "sh", "-c", script, "sh", str(store), str(store.parent), str(private)], env=clean, capture_output=True)
                said = done.stdout.decode("utf-8", "replace")
                self.assertGreaterEqual(said.count("the open fig tree"), 2, done.stderr)
                self.assertIn(private_notes.STORE, said)
                for word in ("private pear", key[: sealed.RANDOM], sealed.shown(key)):
                    self.assertNotIn(word, said)
                planted = subprocess.run([*command, "sh", "-c", 'echo planted > "$1"', "sh", str(copied)], capture_output=True)
                self.assertNotEqual(planted.returncode, 0)
        self.assertEqual(copied.read_text(), "fact")

    def test_a_second_mount_of_the_same_disk_shows_no_hidden_data(self):
        copy = self.root.with_name(f"{self.root.name}-copy")
        copy.mkdir()
        self.addCleanup(copy.rmdir)
        outer = ["bwrap", "--dev-bind", "/", "/", "--ro-bind", str(self.root), str(copy)]
        shared = self.root / "shared" / "claude-cli" / "log"
        shared.parent.mkdir(parents=True)
        shared.write_text("private")
        os.environ["XDG_CACHE_HOME"] = str(self.root / "shared")
        paths = [copy / path.relative_to(self.root) for path in (*self.hidden, self.memory, shared)]
        self.assertIn(str(paths[-1]), self.reads([*outer, "--"], *paths))
        script = (
            "import json, sys; from unittest import mock; from pathlib import Path; from steer_it import codex, wall; wall.TEMPORARY = wall.LOGIN = Path(sys.argv[1]); wall.tempfile.tempdir = sys.argv[1];"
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
        other = copy / "project"
        self.assertEqual(self.reads(worker, *paths, *self.kept), [*map(str, self.kept)])
        self.assertEqual(subprocess.run([*worker, "test", "-d", str(other)]).returncode, 1)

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
