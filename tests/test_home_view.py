import contextlib
import io
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from steer_it import facts, home_view, wall
from steer_it.session import SourceError
from tests.test_repository import clean, git, put
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)
INVENTED = "plum-orchard-4711"
CLOSED = (".ssh/id_plum", ".gnupg/plum", ".aws/credentials", ".netrc", ".git-credentials", ".npmrc", ".pypirc", ".bashrc", ".zshrc", ".zshenv", ".profile", ".zsh_history", ".kube/config", ".docker/config.json", ".config/gh/hosts.yml", ".config/gcloud/plum", ".local/share/keyrings/plum", ".cargo/credentials.toml", ".local/share/uv/credentials/plum", ".cache/uv/wheel", ".npm/index", "go/pkg/mod/plum", "notes/one", "other/code")


@unittest.skipUnless(shutil.which("bwrap") and shutil.which("git"), "bubblewrap or git is not installed")
class HomeView(Workspace):
    def setUp(self):
        super().setUp()
        self.project = self.home / "work" / "apple"
        put(self.home / "work" / ".steer-it" / "workspace.toml", "")
        put(self.project / "code", "one\n")
        git(self.project, "init", "-q", "-b", "main")
        git(self.project, "add", ".")
        git(self.project, "commit", "-q", "-m", "apple")
        (self.root / ".steer-it" / "workspace.toml").unlink()
        os.chdir(self.project)
        for name in CLOSED:
            put(self.home / name, "private\n")
        for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "BASICLY_TRACKER_STATE", "CARGO_HOME", "GIT_CONFIG_GLOBAL"):
            os.environ.pop(name, None)
        wall._say.cache_clear()

    def run_in_wall(self, tool, script, *words, home_program="sh"):
        command = wall.around(home_program, "dash", tool)
        environment = clean() | {"GIT_TERMINAL_PROMPT": "0"}
        for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            environment.pop(name, None)
        with contextlib.redirect_stderr(io.StringIO()):
            return subprocess.run([*command, "-c", script, "sh", *map(str, words)], env=environment, capture_output=True, text=True)

    def readable(self, tool, *places):
        return self.run_in_wall(tool, 'for file; do (cat "$file" >/dev/null) 2>/dev/null && echo "$file"; done; true', *places).stdout.split()

    def test_a_session_reads_no_private_file_of_the_home_folder(self):
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *(self.home / name for name in CLOSED), self.project / "code"), [str(self.project / "code")])

    def test_a_file_that_appears_later_stays_closed(self):
        late = [self.home / name for name in (".ssh/late", ".late", "late/one", ".config/late/key", "work/late/code")]
        for tool in TOOLS:
            with self.subTest(tool):
                command = wall.around("sh", "dash", tool)
                worker = subprocess.Popen([*command, "-c", 'echo ready; read go; for file; do [ -e "$file" ] && echo "$file"; done; echo end', "sh", *map(str, late)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                self.assertEqual(worker.stdout.readline(), "ready\n")
                for place in late:
                    put(place, "private\n")
                self.assertEqual(worker.communicate("go\n", timeout=20)[0], "end\n")

    def settings(self):
        inner = self.home / "dotfiles" / "inner"
        put(inner, f'[user]\n\temail = plum@example.com\n[http "https://example.com"]\n\textraHeader = "Authorization: Bearer {INVENTED}"\n[url "https://x:{INVENTED}@example.com/"]\n\tinsteadOf = https://example.com/\n')
        put(self.home / ".gitconfig", f'[user]\n\tname = Plum\n\tsigningkey = {INVENTED}\n[include]\n\tpath = {inner}\n[credential]\n\thelper = "!echo password={INVENTED}"\n[remote "x"]\n\turl = https://{INVENTED}@example.com/x\n[alias]\n\tx = "!echo {INVENTED}"\n[init]\n\tdefaultBranch = main\n')
        put(self.home / ".config" / "git" / "config", f'[credential "https://example.com"]\n\tusername = {INVENTED}\n[pull]\n\trebase = true\n')
        put(self.home / ".config" / "git" / "ignore", "*.tmp\n")
        put(self.home / ".config" / "uv" / "uv.toml", f'[[index]]\nurl = "https://x:{INVENTED}@example.com/simple"\n')
        put(self.home / ".config" / "go" / "env", f"GOPROXY=https://x:{INVENTED}@example.com\n")
        put(self.home / ".cargo" / "config.toml", f'[registries.plum]\nindex = "https://x:{INVENTED}@example.com/index"\n')

    def test_no_token_in_a_settings_file_can_be_read(self):
        self.settings()
        for tool in TOOLS:
            with self.subTest(tool):
                done = self.run_in_wall(tool, 'grep -rlF "$1" "$2" 2>/dev/null; git config --list | grep -cF "$1"; git config user.email; git config user.name; git config pull.rebase; cat "$2/.config/uv/uv.toml"', INVENTED, self.home)
                self.assertEqual(done.stdout.splitlines()[:4], ["0", "plum@example.com", "Plum", "true"])
                self.assertIn("STEER-IT does not show uv.toml", done.stdout)

    def test_a_settings_file_that_git_cannot_read_stops_the_start(self):
        put(self.away / "broken", "[user\n")
        for tool in TOOLS:
            with self.subTest(tool), mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.away / "broken")}), self.assertRaisesRegex(SourceError, "Git cannot read .*/broken, so STEER-IT cannot take the passwords out"):
                wall.around("sh", "dash", tool)

    def test_the_start_names_a_settings_file_that_stays_closed(self):
        self.settings()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            wall.around("sh", "dash", TOOLS[0])
        for name in (".config/uv/uv.toml", ".config/go/env", ".cargo/config.toml"):
            self.assertIn(f"cannot read {self.home / name}, because it can hold a password or a token", said.getvalue())
        self.assertNotIn(INVENTED, said.getvalue())

    def test_a_settings_file_without_a_token_is_shown(self):
        texts = {".config/uv/uv.toml": 'link-mode = "copy"\n', ".config/go/env": "GOFLAGS=-mod=mod\n", ".cargo/config.toml": "[build]\njobs = 2\n"}
        for name, text in texts.items():
            put(self.home / name, text)
        for tool in TOOLS:
            with self.subTest(tool), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                self.assertEqual(self.run_in_wall(tool, 'cat "$@"', *(self.home / name for name in texts)).stdout, "".join(texts.values()))
                self.assertEqual(said.getvalue(), "")

    def test_git_commits_with_the_name_and_the_ignore_file_of_the_person(self):
        self.settings()
        put(self.project / "one.tmp", "one\n")
        for tool in TOOLS:
            with self.subTest(tool):
                done = self.run_in_wall(tool, 'echo "$1" >> code; git add . && git commit -qm "$1" && git log -1 --format="%an %ae"; git ls-files', tool)
                self.assertEqual((done.stdout, done.stderr), ("Plum plum@example.com\ncode\n", ""))

    def test_a_password_or_a_signature_is_refused_with_the_reason(self):
        self.settings()
        with (self.home / ".gitconfig").open("a") as store:
            store.write("[commit]\n\tgpgsign = true\n")
        for tool in TOOLS:
            with self.subTest(tool):
                signed = self.run_in_wall(tool, "git commit -q --allow-empty -m one")
                self.assertNotEqual(signed.returncode, 0)
                self.assertIn(home_view.NO_SIGNING, signed.stderr)
                asked = self.run_in_wall(tool, "printf 'protocol=https\\nhost=example.com\\n\\n' | git credential fill")
                self.assertIn(home_view.NO_PASSWORD, asked.stderr)
                self.assertNotIn(INVENTED, asked.stdout + asked.stderr)
                pushed = self.run_in_wall(tool, "git push ssh://git@localhost/x main")
                self.assertIn(home_view.NO_PASSWORD, pushed.stderr)

    def test_a_program_in_the_home_folder_runs_and_cannot_be_changed(self):
        place = self.home / "tools" / "bin" / "plum"
        put(place, "#!/bin/sh\necho plum\n")
        place.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{place.parent}:{os.environ['PATH']}"}):
            for tool in TOOLS:
                with self.subTest(tool):
                    done = self.run_in_wall(tool, 'plum; (echo more >> "$1") 2>/dev/null || echo refused; ls -A "$2"', place, place.parent.parent)
                    self.assertEqual(done.stdout, "plum\nrefused\nbin\n")

    def test_no_folder_of_programs_opens_a_closed_place(self):
        for name in (".", ".config", ".local", ".ssh", ".ssh/bin", ".cache/bin", "work", "work/other"):
            private = self.home / name / "plum"
            put(private, "private\n")
            with self.subTest(name), mock.patch.dict(os.environ, {"PATH": f"{private.parent}:{os.environ['PATH']}"}):
                for tool in TOOLS:
                    self.assertEqual(self.readable(tool, private), [])
        link = self.home / "bin"
        link.symlink_to(self.home / ".ssh")
        with mock.patch.dict(os.environ, {"PATH": f"{link}:{os.environ['PATH']}"}):
            for tool in TOOLS:
                self.assertEqual(self.readable(tool, link / "id_plum"), [])

    def test_a_tool_that_npm_installed_in_the_home_folder_finds_its_package(self):
        modules = self.home / ".npm-global" / "lib" / "node_modules"
        put(modules / "plum" / "bin" / "plum.sh", '#!/bin/sh\ncat "$(dirname "$(readlink -f "$0")")/../lib/data" "$(dirname "$(readlink -f "$0")")/../../peer/data"\n')
        (modules / "plum" / "bin" / "plum.sh").chmod(0o755)
        put(modules / "plum" / "lib" / "data", "one\n")
        put(modules / "peer" / "data", "two\n")
        put(self.home / ".npm-global" / "etc" / "npmrc", "private\n")
        binaries = self.home / ".npm-global" / "bin"
        binaries.mkdir()
        (binaries / "plum").symlink_to("../lib/node_modules/plum/bin/plum.sh")
        with mock.patch.dict(os.environ, {"PATH": f"{binaries}:{os.environ['PATH']}"}):
            for tool in TOOLS:
                with self.subTest(tool), mock.patch.object(wall, "check"):
                    command = wall.around("plum", "plum", tool)
                    self.assertEqual(subprocess.run(command, capture_output=True, text=True).stdout, "one\ntwo\n")
                    self.assertNotIn(str(self.home / ".npm-global" / "etc"), command)

    def test_a_tool_in_a_closed_folder_stops_the_start(self):
        place = self.home / ".local" / "state" / "plum"
        put(place, "#!/bin/sh\n")
        place.chmod(0o755)
        with mock.patch.object(wall, "check"), mock.patch.object(home_view.shutil, "which", return_value=str(place)), self.assertRaisesRegex(SourceError, "plum is in .*/.local/state, a folder that STEER-IT does not show"):
            wall.around("plum", "plum", TOOLS[0])

    def test_a_start_in_the_home_folder_or_beside_private_data_is_refused(self):
        put(self.home / ".steer-it" / "workspace.toml", "")
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        for name in (".", ".config", ".local", ".ssh", ".local/share"):
            os.chdir(self.home / name)
            for tool in TOOLS:
                with self.subTest(tool, start=name), self.assertRaisesRegex(SourceError, "this folder is your home folder, or it holds or belongs to private data"):
                    wall.around("sh", "dash", tool)

    def test_a_home_folder_that_is_the_workspace_shows_only_the_project(self):
        put(self.home / ".steer-it" / "workspace.toml", "")
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, *(self.home / name for name in CLOSED), self.project / "code"), [str(self.project / "code")])

    def test_a_worktree_outside_the_workspace_keeps_its_repository(self):
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        put(self.project / ".steer-it" / "workspace.toml", "")
        lane = self.home / "lanes" / "one"
        git(self.project, "worktree", "add", "-q", str(lane))
        put(self.home / "lanes" / "note", "private\n")
        os.chdir(lane)
        for tool in TOOLS:
            with self.subTest(tool):
                done = self.run_in_wall(tool, 'echo "$1" >> code; git -c user.name=a -c user.email=a@example.com commit -qam "$1" && git log -1 --format=%s; cat ../note 2>/dev/null; true', tool)
                self.assertEqual(done.stdout, f"{tool}\n")

    def test_a_program_of_the_person_gets_nothing_from_the_cache_of_a_session(self):
        cache = self.home / ".cache" / "uv"
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'echo planted > "$1/new" && echo planted > "$1/wheel"; cat "$1/wheel"', cache).stdout, "planted\n")
                self.assertEqual(self.run_in_wall(tool, 'cat "$1/new"', cache).stdout, "planted\n")
        self.assertEqual({place.name: place.read_text() for place in cache.iterdir()}, {"wheel": "private\n"})

    def test_a_cache_that_a_variable_names_is_not_the_one_of_the_person(self):
        chosen = self.away / "cache"
        put(chosen / "wheel", "private\n")
        with mock.patch.dict(os.environ, {"UV_CACHE_DIR": str(chosen)}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1/wheel" 2>/dev/null; echo more > "$1/new" && echo written', chosen).stdout, "written\n")
        self.assertEqual([place.name for place in chosen.iterdir()], ["wheel"])

    def test_the_two_tools_share_no_cache(self):
        cache = self.home / ".cache" / "uv"
        self.run_in_wall(TOOLS[0], 'echo one > "$1/new"', cache)
        self.assertEqual(self.readable(TOOLS[1], cache / "new"), [])

    def test_a_temporary_folder_in_the_home_folder_is_left_out(self):
        for place, kept in ((self.home / "tmp", False), (self.project / "tmp", True)):
            place.mkdir()
            with self.subTest(place.name, kept=kept), mock.patch.dict(os.environ, {"TMPDIR": str(place)}):
                wall.around("sh", "dash", TOOLS[0])
                self.assertEqual("TMPDIR" in os.environ, kept)

    def test_a_settings_file_that_a_variable_names_is_cleaned_too(self):
        chosen = self.away / "gitconfig"
        put(chosen, f"[user]\n\tname = Plum\n[credential]\n\tusername = {INVENTED}\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(chosen)}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'grep -c "$2" "$1"; git config --file "$1" user.name', chosen, INVENTED).stdout, "0\nPlum\n")


class Checks(unittest.TestCase):
    def test_a_value_that_can_be_a_password_closes_the_file(self):
        for text in ('[[index]]\nurl = "https://example.com"\n', 'link-mode = "copy"\ntoken = "x"\n', "not toml [", 'exclude-newer = "https://a:b@example.com"\n'):
            with self.subTest(text):
                self.assertFalse(home_view._is_safe_uv(text))
        for text in ("GOPROXY=direct\n", "GOFLAGS=-ldflags=token\n"):
            with self.subTest(text):
                self.assertFalse(home_view._is_safe_go(text))
        for text in ("[registries.x]\n", '[env]\nKEY = "x"\n', "[source.x]\n", "[http]\nproxy = 'x'\n"):
            with self.subTest(text):
                self.assertFalse(home_view._is_safe_cargo(text))

    def test_a_folder_around_or_in_a_closed_place_never_opens(self):
        home = Path("/plum")
        for name, opens in (("", False), (".config", False), (".local", False), (".local/share", False), (".ssh/x", False), (".local/bin", True), ("work", True), (".config/nvim", True)):
            with self.subTest(name):
                self.assertEqual(home_view.may_open(home / name, home), opens)
        self.assertFalse(home_view.may_open(Path("/"), home))
