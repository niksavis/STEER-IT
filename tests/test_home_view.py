import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from collections import Counter
from itertools import pairwise
from pathlib import Path
from unittest import mock

from steer_it import control, facts, herdr, home_view, tracker, wall
from steer_it.session import FULL_ACCESS, SourceError
from tests.test_repository import clean, git, put
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)
SHAPE = "ghp_" + "plum" * 9
CERTIFICATE = "-----BEGIN CERTIFICATE-----\nplum\n-----END CERTIFICATE-----\n"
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

    def test_a_start_asks_once_if_a_step_of_the_path_is_a_link(self):
        above = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "drive"
        folders = [above / "programs" / str(number) for number in range(20)]
        for folder in folders:
            folder.mkdir(parents=True)
        looks = Counter()

        def counted(real):
            def look(place, *words, **named):
                looks[str(place)] += str(place).startswith(str(above))
                return real(place, *words, **named)

            return look

        with mock.patch.dict(os.environ, {"PATH": ":".join([os.environ["PATH"], *map(str, folders)])}), mock.patch("os.lstat", counted(os.lstat)), mock.patch("os.readlink", counted(os.readlink)):
            wall.around("sh", "dash", facts.FROM_CODEX)
        self.assertEqual({place: count for place, count in looks.items() if count}, {str(place): 1 for place in (above, above / "programs", *folders)})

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
                self.assertEqual(self.run_in_wall(tool, 'cat "$@"', *(self.home / name for name in texts)).stdout, '"link-mode" = "copy"\nGOFLAGS=-mod=mod\n"build" = { "jobs" = 2 }\n')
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

    def repository(self, place, *files):
        for name in files:
            put(place / name, "invented\n")
        git(place, "init", "-q", "-b", "main")
        git(place, "add", "--force", ".")
        git(place, "commit", "-q", "-m", "one")

    def touched(self, tool, *places):
        return self.run_in_wall(tool, 'for file; do cat "$file" >/dev/null 2>&1 && echo "read $file"; (echo x >>"$file") 2>/dev/null && echo "wrote $file"; done; echo end', *places)

    def test_a_start_at_the_workspace_opens_nothing_beside_it(self):
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        large, solo, lane = self.home / "large", self.home / "solo", self.home / "lanes" / "one"
        put(large / "inner" / ".steer-it" / "workspace.toml", "")
        put(large / "inner" / "plain" / "code", "")
        self.repository(large, "neighbour/.env")
        put(solo / ".steer-it" / "workspace.toml", '[[project]]\nname = "deep"\npath = "deep"\n')
        self.repository(solo, "deep/code", "plain/code")
        git(solo, "worktree", "add", "-q", str(lane))
        put(lane / ".env", "invented\n")
        for start in (large / "inner", large / "inner" / "plain", solo, solo / "plain"):
            os.chdir(start)
            for tool in TOOLS:
                with self.subTest(tool, start=start.relative_to(self.home)):
                    done = self.touched(tool, large / "neighbour" / ".env", lane / ".env", lane / "deep" / "code", large / ".git" / "HEAD")
                    self.assertEqual((done.stdout, done.stderr), ("end\n", ""))

    def test_the_git_folder_of_the_workspace_is_read_only_beside_it(self):
        store = self.home / "stores" / "work"
        store.parent.mkdir()
        git(self.home / "work", "init", "-q", "--separate-git-dir", str(store))
        git(self.home / "work", "config", "core.worktree", str(self.home / "work"))
        os.chdir(self.home / "work")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.touched(tool, store / "HEAD").stdout, f"read {store / 'HEAD'}\nend\n")

    def test_a_workspace_above_the_home_folder_shows_the_project_and_the_programs(self):
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        put(self.home.parent / ".steer-it" / "workspace.toml", "")
        put(self.home / ".local" / "bin" / "plum", "#!/bin/sh\necho plum\n")
        (self.home / ".local" / "bin" / "plum").chmod(0o755)
        for tool in TOOLS:
            with self.subTest(tool), mock.patch.dict(os.environ, {"PATH": f"{self.home / '.local' / 'bin'}:{os.environ['PATH']}"}):
                self.assertEqual(self.run_in_wall(tool, 'plum; echo x > new && cat new').stdout, "plum\nx\n")
                self.assertEqual(self.readable(tool, *(self.home / name for name in CLOSED), self.project / "code"), [str(self.project / "code")])

    def test_a_git_setting_shows_no_other_file_as_a_list_of_ignored_files(self):
        secret, usual = self.home / ".ssh" / "ignore", self.home / ".config" / "git" / "ignore"
        put(secret, INVENTED)
        put(self.home / "notes" / "plum", INVENTED)
        put(self.home / ".gitignore_all", "*.tmp\n")
        for given, reads in ((secret, ""), (self.home / "notes" / "plum", ""), ("~/.gitignore_all", "*.tmp\n")):
            put(self.home / ".gitconfig", f"[core]\n\texcludesfile = {given}\n")
            for tool in TOOLS:
                with self.subTest(tool, given=given), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                    wall._say.cache_clear()
                    wall.around("sh", "dash", tool)
                    self.assertEqual("cannot read" in said.getvalue(), not reads)
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1"', usual).stdout, reads)
        put(self.home / ".gitconfig", "")
        usual.parent.mkdir(parents=True, exist_ok=True)
        usual.symlink_to(self.home / ".ssh" / "id_plum")
        for tool in TOOLS:
            self.assertEqual(self.run_in_wall(tool, 'cat "$1"', usual).stdout, "")

    def test_a_variable_of_the_tool_opens_no_private_folder(self):
        (self.home / ".copilot" / "a" / "pkg").mkdir(parents=True)
        (self.home / ".copilot" / "b").symlink_to(self.home / ".ssh")
        for tool, name, given, why in (
            (TOOLS[0], "CODEX_HOME", ".config", "holds or belongs to private data"),
            (TOOLS[0], "CODEX_HOME", ".", "is your home folder"),
            (TOOLS[1], "COPILOT_HOME", ".config", "holds or belongs to private data"),
            (TOOLS[1], "COPILOT_CACHE_HOME", ".cache", "holds or belongs to private data"),
            (TOOLS[1], "COPILOT_PKG_CACHE_HOME", ".ssh", "holds or belongs to private data"),
            (TOOLS[1], "COPILOT_PKG_CACHE_HOME", ".copilot/b", "goes through the link"),
        ):
            with self.subTest(name, given=given), mock.patch.dict(os.environ, {name: str(self.home / given)}), self.assertRaisesRegex(SourceError, why):
                wall.around("sh", "dash", tool)
        for name, given in (("COPILOT_CACHE_HOME", ".copilot/a"), ("COPILOT_PKG_CACHE_HOME", ".cache/copilot-more"), ("COPILOT_HOME", "tools/copilot")):
            with self.subTest(name, given=given), mock.patch.dict(os.environ, {name: str(self.home / given)}):
                self.assertEqual(self.run_in_wall(TOOLS[1], 'echo more > "$1/new" && cat "$1/new"', self.home / given).stdout, "more\n")

    def test_no_token_in_a_command_or_a_comment_can_be_read(self):
        put(self.home / ".gitconfig", f'[filter "clean"]\n\tclean = "sed s/{SHAPE}/x/"\n[filter "lfs"]\n\tclean = git-lfs clean -- %f\n[diff "x"]\n\ttextconv = "echo {SHAPE}"\n[user]\n\tname = {SHAPE}\n[merge]\n\tconflictStyle = zdiff3\n')
        put(self.home / ".config" / "uv" / "uv.toml", f'# {SHAPE}\nlink-mode = "copy"\n')
        put(self.home / ".cargo" / "config.toml", f"# {SHAPE}\n[build]\njobs = 2\n")
        put(self.home / ".config" / "go" / "env", f"GOFLAGS={SHAPE}\n")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'grep -rlF "$1" "$2" 2>/dev/null; git config filter.lfs.clean; git config merge.conflictstyle; cat "$2/.config/uv/uv.toml"', SHAPE, self.home).stdout, 'git-lfs clean -- %f\nzdiff3\n"link-mode" = "copy"\n')

    def test_links_in_the_home_folder_lead_to_what_is_open(self):
        real = self.home / "dotfiles"
        put(real / "codex" / "one", "one\n")
        put(real / "copilot" / "one", "one\n")
        put(real / "local" / "bin" / "plum", "#!/bin/sh\necho plum\n")
        (real / "local" / "bin" / "plum").chmod(0o755)
        put(real / "local" / "private", "private\n")
        shutil.rmtree(self.home / ".local")
        for name in (".codex", ".copilot"):
            shutil.rmtree(self.home / name, ignore_errors=True)
            (self.home / name).symlink_to(real / name[1:])
        (self.home / ".local").symlink_to("dotfiles/local")
        (self.home / "current").symlink_to(self.home / ".local")
        with mock.patch.dict(os.environ, {"PATH": f"{self.home / 'current' / 'bin'}:{os.environ['PATH']}"}):
            for tool, name in zip(TOOLS, (".codex", ".copilot")):
                with self.subTest(tool):
                    done = self.run_in_wall(tool, 'plum; cat "$1/one"; echo two > "$1/two" && echo wrote; cat "$2" 2>/dev/null; true', self.home / name, self.home / ".local" / "private")
                    self.assertEqual((done.stdout, done.stderr), ("plum\none\nwrote\n", ""))

    def test_node_of_a_version_manager_finds_npm_and_shows_no_npm_settings(self):
        fnm, nvm = self.home / ".local" / "share" / "fnm" / "node-versions" / "v1" / "installation", self.home / ".nvm" / "versions" / "node" / "v1"
        shell = self.away / "multishell"
        shell.symlink_to(fnm)
        for place in (fnm, nvm):
            put(place / "lib" / "node_modules" / "npm" / "npm.sh", "#!/bin/sh\necho npm\n")
            (place / "lib" / "node_modules" / "npm" / "npm.sh").chmod(0o755)
            put(place / "etc" / "npmrc", INVENTED)
            (place / "bin").mkdir()
            (place / "bin" / "npm").symlink_to("../lib/node_modules/npm/npm.sh")
        for folder, place in ((shell / "bin", fnm), (nvm / "bin", nvm)):
            with mock.patch.dict(os.environ, {"PATH": f"{folder}:{os.environ['PATH']}"}):
                for tool in TOOLS:
                    with self.subTest(tool, folder=folder):
                        self.assertEqual(self.run_in_wall(tool, 'npm; cat "$1"', place / "etc" / "npmrc").stdout, "npm\n")

    def test_build_tools_with_a_folder_elsewhere_work(self):
        cargo, uv = self.away / "cargo", self.away / "new" / "uv"
        put(cargo / "bin" / "plum-cargo", "#!/bin/sh\necho plum\n")
        (cargo / "bin" / "plum-cargo").chmod(0o755)
        put(cargo / "credentials.toml", INVENTED)
        with mock.patch.dict(os.environ, {"CARGO_HOME": str(cargo), "UV_CACHE_DIR": str(uv), "GOPATH": str(self.home / "gopath"), "PATH": f"{cargo / 'bin'}:{os.environ['PATH']}"}):
            for tool in TOOLS:
                with self.subTest(tool):
                    done = self.run_in_wall(tool, 'plum-cargo; cat "$1/credentials.toml" 2>/dev/null; for place in "$1" "$2" "$3/gopath/pkg/mod" "$3/.gradle" "$3/.m2/repository" "$3/.nuget/packages" "$3/.local/share/pnpm/store"; do echo x > "$place/new" || echo "$place"; done', cargo, uv, self.home)
                    self.assertEqual((done.stdout, done.stderr), ("plum\n", ""))
        self.assertEqual([[*uv.iterdir()], sorted(place.name for place in cargo.iterdir())], [[], ["bin", "credentials.toml"]])

    def test_a_session_leaves_no_cargo_settings_for_the_next_one(self):
        place = self.home / ".cargo"
        for tool in TOOLS:
            for left in ('echo x > "$1/config"', 'ln -sf /etc/passwd "$1/config"', 'rm -f "$1/bin"; ln -s /etc "$1/bin"'):
                with self.subTest(tool, left=left):
                    self.run_in_wall(tool, left, place)
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1/config" "$1/config.toml" "$1/bin/passwd" 2>/dev/null; (echo x > "$1/config.toml") 2>/dev/null || echo refused', place).stdout, "refused\n")

    def test_a_certificate_that_a_variable_names_is_shown_without_a_key(self):
        good, bad = self.home / "certs" / "good.pem", self.home / "certs" / "bad.pem"
        put(good, CERTIFICATE)
        put(bad, f"{INVENTED}\n{CERTIFICATE}-----BEGIN PLUM {'PRIVATE'} KEY-----\n{INVENTED}\n")
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": str(good), "NODE_EXTRA_CA_CERTS": str(bad), "PIP_CERT": str(self.home / "notes" / "one")}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, good, bad, self.home / "notes" / "one"), [str(good), str(bad)])
                    self.assertEqual(self.run_in_wall(tool, 'cat "$1"', bad).stdout, CERTIFICATE)

    def path(self, *places):
        return mock.patch.dict(os.environ, {"PATH": ":".join([*map(str, places), os.environ["PATH"]])})

    def program(self, place):
        put(place, "#!/bin/sh\necho plum\n")
        place.chmod(0o755)
        return place

    def test_a_link_that_a_tool_could_change_opens_no_folder(self):
        private = self.program(self.home / "other" / "tools" / "plum")
        link = self.project / "tools"
        link.symlink_to(private.parent)
        with self.path(link):
            for tool in TOOLS:
                wall._say.cache_clear()
                with self.subTest(tool), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                    command = wall.around("sh", "dash", tool)
                    self.assertNotIn(str(private.parent), command)
                    self.assertIn(f"does not see the programs in {link}, because the way there goes through the link {link}", said.getvalue())
                    self.assertNotIn(str(private.parent), said.getvalue())
                    self.assertEqual(self.readable(tool, private, link / "plum"), [])

    def test_a_link_beside_the_programs_opens_no_folder(self):
        base = self.home / "tools"
        self.program(base / "bin" / "plum")
        put(self.home / "other" / "packages" / "one", "private\n")
        (base / "lib").mkdir()
        (base / "lib" / "node_modules").symlink_to(self.home / "other" / "packages")
        with self.path(base / "bin"):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, base / "bin" / "plum", self.home / "other" / "packages" / "one"), [str(base / "bin" / "plum")])

    def test_a_program_place_that_leads_into_a_project_is_no_reason_to_trust_its_links(self):
        private = self.program(self.home / "other" / "plum")
        dotfiles = self.home / "dotfiles"
        put(dotfiles / "skills" / "one", "one\n")
        (self.home / ".agents").mkdir()
        (self.home / ".agents" / "skills").symlink_to(dotfiles / "skills")
        self.program(dotfiles / "bin" / "plum")
        shutil.rmtree(self.home / ".local" / "bin", ignore_errors=True)
        (self.home / ".local" / "bin").symlink_to(dotfiles / "bin")
        open_ones = [str(self.home / ".agents" / "skills" / "one"), str(self.home / ".local" / "bin" / "plum")]
        self.assertEqual(self.readable(TOOLS[0], *open_ones), open_ones)
        shutil.rmtree(dotfiles / "bin")
        (dotfiles / "bin").symlink_to(private.parent)
        shutil.rmtree(dotfiles / "skills")
        (dotfiles / "skills").symlink_to("../other")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.readable(tool, private, self.home / "other" / "code", self.home / ".agents" / "skills" / "code"), [])

    def test_no_session_starts_where_a_link_leads_the_programs_of_all_sessions(self):
        dotfiles = self.home / "dotfiles"
        put(dotfiles / "nvm" / "code", "one\n")
        put(dotfiles / "skills" / "one", "one\n")
        put(dotfiles / "notes" / "one", "one\n")
        git(dotfiles, "init", "-q", "-b", "main")
        put(dotfiles / ".steer-it" / "workspace.toml", "")
        shutil.rmtree(self.home / ".nvm", ignore_errors=True)
        (self.home / ".nvm").symlink_to(dotfiles / "nvm")
        for start, wrong in ((dotfiles, ".nvm"), (dotfiles / "nvm", ".nvm")):
            for tool in TOOLS:
                with self.subTest(tool, start=start.name), self.assertRaisesRegex(SourceError, f"cannot open {start}, .* in {self.home / wrong}, "):
                    home_view.refuse_shared(tool, [start], self.home)
        os.chdir(dotfiles)
        with self.assertRaisesRegex(SourceError, "every session uses the programs or skills in"):
            wall.around("sh", "dash", TOOLS[0])
        self.assertIsNone(home_view.refuse_shared("Codex", [dotfiles / "notes"], self.home))
        (self.home / ".agents").mkdir()
        (self.home / ".agents" / "skills").symlink_to(self.home / ".codex" / "skills")
        self.assertIsNone(home_view.refuse_shared("Codex", [self.home / ".codex"], self.home))

    def test_the_copilot_folders_and_an_opened_vault_hold_no_shared_programs(self):
        place = self.home / ".agents"
        place.mkdir()
        for name in wall.COPILOT_CACHES:
            with self.subTest(name), mock.patch.dict(os.environ, {name: str(place)}), self.assertRaisesRegex(SourceError, "every session uses the programs or skills in"):
                wall.around("sh", "dash", TOOLS[1])
        with mock.patch.object(tracker, "opened", return_value=place), self.assertRaisesRegex(SourceError, "every session uses the programs or skills in"):
            wall.around("sh", "dash", TOOLS[0])

    def test_a_closed_folder_behind_a_link_never_opens(self):
        keys = self.program(self.home / "keys" / "plum")
        shutil.rmtree(self.home / ".ssh")
        (self.home / ".ssh").symlink_to("keys")
        with self.path(keys.parent):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, keys), [])

    def test_a_cargo_folder_that_a_session_could_link_shows_no_programs(self):
        private = self.program(self.home / "other" / "bin" / "plum")
        (self.project / "cargo").symlink_to(private.parent.parent)
        with mock.patch.dict(os.environ, {"CARGO_HOME": str(self.project / "cargo")}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertNotIn(("--ro-bind", str(private.parent)), list(pairwise(wall.around("sh", "dash", tool))))

    def test_no_session_starts_where_the_programs_of_all_sessions_lie(self):
        for name, wrong in ((".agents", ".agents/skills"), ("go", "go/bin"), (".nvm", ".nvm"), (".asdf/plugins/plum", ".asdf")):
            place = self.home / name
            put(place / "code", "one\n")
            git(place, "init", "-q", "-b", "main")
            put(place / ".steer-it" / "workspace.toml", "")
            os.chdir(place)
            for tool in TOOLS:
                with self.subTest(tool, start=name), self.assertRaisesRegex(SourceError, f"every session uses the programs or skills in .*/{wrong}, "):
                    wall.around("sh", "dash", tool)
        for place in (self.home / ".agents" / "skills", self.home / ".agents" / "skills" / "one"):
            with self.subTest(place.name), self.assertRaisesRegex(SourceError, "use Claude Code there"):
                home_view.refuse_shared("Codex", [place], self.home)
        self.assertIsNone(home_view.refuse_shared("Codex", [self.project], self.home))

    def test_no_session_writes_above_the_programs_from_a_worktree_or_a_subfolder(self):
        place, lane = self.home / ".agents", self.home / "lanes" / "agents"
        put(place / "notes" / "one", "one\n")
        git(place, "init", "-q", "-b", "main")
        git(place, "add", ".")
        git(place, "commit", "-q", "-m", "one")
        git(place, "worktree", "add", "-q", str(lane))
        for is_home in (False, True):
            (self.home / "work" / ".steer-it" / "workspace.toml").unlink(missing_ok=True)
            put((self.home if is_home else place) / ".steer-it" / "workspace.toml", "")
            for start in (place / "notes", lane):
                os.chdir(start)
                for tool in TOOLS:
                    with self.subTest(tool, start=start.name, is_home=is_home):
                        if start != lane and not is_home:
                            self.assertEqual(self.run_in_wall(tool, '(echo x > "$1/new") 2>/dev/null || echo closed; (rm "$1/skills") 2>/dev/null || echo closed; echo x > "$1/notes/new" && echo open', place).stdout, "closed\nclosed\nopen\n")
                            continue
                        with self.assertRaisesRegex(SourceError, "every session uses the programs or skills in"):
                            wall.around("sh", "dash", tool)
            ((self.home if is_home else place) / ".steer-it" / "workspace.toml").unlink()
        os.chdir(self.project)
        put(self.home / "work" / ".steer-it" / "workspace.toml", "")
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(place)}), self.assertRaisesRegex(SourceError, "every session uses the programs or skills in"):
            wall.around("sh", "dash", TOOLS[0])

    def test_a_cargo_folder_of_programs_that_changed_during_the_start_stops_it(self):
        place = self.program(self.home / "tools" / "cargo" / "bin" / "plum")
        moved, caches = self.home / "tools" / "moved", home_view.caches

        def then_moved(*words):
            found = caches(*words)
            place.parent.rename(moved)
            place.parent.symlink_to(moved)
            return found

        with mock.patch.dict(os.environ, {"CARGO_HOME": str(place.parent.parent)}), mock.patch.object(home_view, "caches", then_moved), self.assertRaisesRegex(SourceError, "cargo/bin changed while STEER-IT prepared the session"):
            wall.around("sh", "dash", TOOLS[0])

    def test_programs_of_pipx_and_of_npm_in_the_shared_folder_run_without_their_settings(self):
        share = self.home / ".local" / "share"
        tool_of_pipx = self.program(share / "pipx" / "venvs" / "plum" / "bin" / "plum-pipx")
        put(share / "pipx" / "venvs" / "plum" / "pip.conf", INVENTED)
        put(share / "pipx" / "venvs" / "plum" / "pipx_metadata.json", INVENTED)
        (self.home / ".local" / "bin").mkdir(exist_ok=True)
        (self.home / ".local" / "bin" / "plum-pipx").symlink_to(tool_of_pipx)
        package = self.program(share / "npm" / "lib" / "node_modules" / "plum" / "plum.sh")
        (share / "npm" / "bin").mkdir()
        (share / "npm" / "bin" / "plum-npm").symlink_to("../lib/node_modules/plum/plum.sh")
        with self.path(self.home / ".local" / "bin", share / "npm" / "bin"):
            for tool in TOOLS:
                with self.subTest(tool, package=package.name):
                    self.assertEqual(self.run_in_wall(tool, 'plum-pipx; plum-npm; cat "$1/pip.conf" "$1/pipx_metadata.json"', share / "pipx" / "venvs" / "plum").stdout, "plum\nplum\n")

    def test_no_settings_file_beside_the_programs_can_be_read(self):
        patterns = (*home_view.NPM, *home_view.PIP, *home_view.PIPX, *home_view.RECEIPTS)
        places = [self.home / pattern.replace("*", "plum") for pattern in patterns]
        for place in places:
            put(place, INVENTED)
            self.program(place.parent / "open")
        os.environ["PATH"] += "".join(f":{place.parent}" for place in places)
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'for file; do [ -f "${file%/*}/open" ] || echo "no $file"; cat "$file"; done', *places).stdout, "")

    def test_steer_runs_in_a_session_after_an_update(self):
        share = self.home / ".local" / "share"
        new = share / "steer-it" / "versions" / "plum" / "steer-it"
        self.program(new / "bin" / "steer")
        put(new / "lib" / "steer_it" / "home_view.py", "one\n")
        put(new.parent / "note", "private\n")
        tools = share / "uv" / "tools"
        tools.mkdir(parents=True, exist_ok=True)
        (tools / "steer-it").symlink_to(new)
        (self.home / ".local" / "bin").mkdir(exist_ok=True)
        (self.home / ".local" / "bin" / "steer").symlink_to(tools / "steer-it" / "bin" / "steer")
        with self.path(self.home / ".local" / "bin"), mock.patch.object(home_view.sys, "prefix", str(tools / "steer-it")), mock.patch.object(home_view, "__file__", str(new / "lib" / "steer_it" / "home_view.py")):
            for tool in TOOLS:
                with self.subTest(tool), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                    self.assertEqual(self.run_in_wall(tool, 'steer; cat "$1" 2>/dev/null; true', new.parent / "note").stdout, "plum\n")
                    wall.around("sh", "dash", tool)
                    self.assertNotIn("steer does not work", said.getvalue())

    def test_the_start_says_when_steer_is_missing_in_the_session(self):
        cache = self.away / "cache"
        for place in (cache / "archive" / "plum", self.home / ".cache" / "uv" / "archive" / "plum"):
            put(place / "bin" / "python", "one\n")
            wall._say.cache_clear()
            with self.subTest(place), mock.patch.dict(os.environ, {"UV_CACHE_DIR": str(cache)}), mock.patch.object(home_view.sys, "prefix", str(place)), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                wall.around("sh", "dash", TOOLS[0])
                self.assertIn("the command steer does not work in this session", said.getvalue())
        wall._say.cache_clear()
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            wall.around("sh", "dash", TOOLS[0])
            self.assertNotIn("steer does not work", said.getvalue())

    def test_a_computer_without_git_shows_no_git_settings_and_starts(self):
        self.settings()
        which = shutil.which
        with mock.patch.object(home_view.shutil, "which", lambda name, *rest, **more: None if name == "git" else which(name, *rest, **more)):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertNotIn("Plum", self.run_in_wall(tool, 'cat "$1"', self.home / ".gitconfig").stdout)

    def test_a_tool_behind_a_link_that_it_could_change_stops_the_start(self):
        real = self.program(self.home / "other" / "tools" / "plum")
        link = self.project / "plum"
        link.symlink_to(real)
        with mock.patch.object(wall, "check"), mock.patch.object(home_view.shutil, "which", return_value=str(link)), self.assertRaisesRegex(SourceError, "a folder that STEER-IT does not show"):
            wall.around("plum", "plum", TOOLS[0])

    def test_a_folder_of_programs_that_changed_during_the_start_stops_it(self):
        place = self.program(self.home / "tools" / "bin" / "plum")
        moved, shown = self.home / "tools" / "moved", home_view.shown

        def then_moved(*words):
            found = shown(*words)
            place.parent.rename(moved)
            place.parent.symlink_to(moved)
            return found

        with self.path(place.parent), mock.patch.object(home_view, "shown", then_moved), self.assertRaisesRegex(SourceError, "tools/bin changed while STEER-IT prepared the session"):
            wall.around("sh", "dash", TOOLS[0])

    def test_the_shared_data_folder_opens_only_for_programs(self):
        share = self.home / ".local" / "share"
        put(share / "plum" / "store", "private\n")
        inside = self.program(share / "tool" / "bin" / "plum")
        put(share / "pnpm" / "pnpm-file", "open\n")
        with self.path(share / "plum", inside.parent):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, share / "plum" / "store", share / "keyrings" / "plum", inside, share / "pnpm" / "pnpm-file"), [str(inside), str(share / "pnpm" / "pnpm-file")])

    def test_the_system_settings_of_git_are_shown_without_their_secrets(self):
        system = self.away / "gitconfig"
        put(system, f'[credential]\n\thelper = "!echo password={INVENTED}"\n[pull]\n\tff = only\n')
        asked = home_view._git
        with mock.patch.object(home_view, "_git", lambda *words: f"{system}\n" if words[0] == "var" else asked(*words)):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'grep -c "$1" "$2"; git config --file "$2" pull.ff', INVENTED, system).stdout, "0\nonly\n")
        self.assertIn(INVENTED, system.read_text())

    def test_no_program_outside_answers_a_password_question(self):
        named = dict.fromkeys(wall.ASKING, "/plum")
        with mock.patch.dict(os.environ, named):
            wall.around("sh", "dash", TOOLS[0])
            self.assertEqual([name for name in named if name in os.environ], [])
            self.assertEqual(os.environ["GIT_TERMINAL_PROMPT"], "0")

    def test_a_session_leaves_no_gradle_start_script_and_keeps_its_downloads(self):
        place = self.home / ".gradle"
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'mkdir "$1/init.d" && echo x > "$1/init.d/one" && echo x > "$1/caches/one" && echo wrote', place).stdout, "wrote\n")
                self.assertEqual(self.readable(tool, place / "init.d" / "one", place / "caches" / "one"), [str(place / "caches" / "one")])

    def test_the_checksums_of_go_are_writable_and_not_those_of_the_person(self):
        put(self.home / "go" / "pkg" / "sumdb" / "one", "private\n")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'cat "$1/one" 2>/dev/null; echo x > "$1/two" && cat "$1/two"', self.home / "go" / "pkg" / "sumdb").stdout, "x\n")

    def test_a_loose_file_beside_the_programs_of_a_version_manager_is_empty(self):
        rust = self.home / ".asdf" / "installs" / "rust" / "1"
        put(rust / "credentials.toml", INVENTED)
        put(rust / "env", "open\n")
        put(rust / "settings.toml", "open\n")
        inside = self.program(rust / "bin" / "plum")
        for tool in TOOLS:
            with self.subTest(tool):
                self.assertEqual(self.run_in_wall(tool, 'cat "$@"', rust / "credentials.toml", rust / "env", rust / "settings.toml", inside).stdout, "open\nopen\n#!/bin/sh\necho plum\n")

    def test_a_start_through_a_link_in_the_home_folder_keeps_the_path(self):
        (self.home / "current").symlink_to("work/apple")
        with mock.patch.dict(os.environ, {"PWD": str(self.home / "current")}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, self.home / "current" / "code"), [str(self.home / "current" / "code")])

    def test_a_kept_settings_file_is_removed_after_a_day(self):
        self.run_in_wall(TOOLS[0], "true")
        folder = home_view._own("codex") / "files"
        self.assertTrue([*folder.iterdir()])
        old = folder / "old"
        put(old, "one\n")
        os.utime(old, (1, 1))
        kept = {place.name for place in folder.iterdir()} - {"old"}
        self.run_in_wall(TOOLS[0], "true")
        self.assertEqual({place.name for place in folder.iterdir()}, kept)

    def test_a_program_folder_in_the_own_project_stays_writable(self):
        put(self.home / ".steer-it" / "workspace.toml", "")
        (self.home / "work" / ".steer-it" / "workspace.toml").unlink()
        binaries = self.project / ".venv" / "bin"
        binaries.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"PATH": f"{binaries}:{os.environ['PATH']}"}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.run_in_wall(tool, 'echo x > "$1/new" && echo wrote', binaries).stdout, "wrote\n")

    def test_codex_does_not_start_in_the_home_folder_also_with_full_access(self):
        put(self.home / ".steer-it" / "workspace.toml", "")
        os.chdir(self.home)
        for name in tracker.AGENTS:
            os.environ.pop(name, None)
        with mock.patch.object(herdr, "inside", return_value=True), mock.patch.object(herdr, "open_tab") as opened, contextlib.redirect_stderr(io.StringIO()) as said:
            for access in (None, FULL_ACCESS):
                self.assertEqual(control.start(None, "codex", access), 1)
        opened.assert_not_called()
        self.assertEqual(said.getvalue().count("top of the home folder"), 2)


class Checks(unittest.TestCase):
    def test_a_value_that_can_be_a_password_closes_the_file(self):
        for text in ('[[index]]\nurl = "https://example.com"\n', 'link-mode = "copy"\ntoken = "x"\n', "not toml [", 'exclude-newer = "https://a:b@example.com"\n'):
            with self.subTest(text):
                self.assertIsNone(home_view._clean_uv(text))
        self.assertEqual(home_view._clean_go("GOPRIVATE=example.com/plum/token-*,*.example.com\nGOFLAGS=-mod=mod\n"), "GOPRIVATE=example.com/plum/token-*,*.example.com\nGOFLAGS=-mod=mod\n")
        for text in ("GOPROXY=direct\n", "GOFLAGS=-ldflags=token\n", "GOPRIVATE=https://a:b@example.com\n", f"GOPRIVATE={SHAPE}\n"):
            with self.subTest(text):
                self.assertIsNone(home_view._clean_go(text))
        for text in ("[registries.x]\n", '[env]\nKEY = "x"\n', "[source.x]\n", "[http]\nproxy = 'x'\n"):
            with self.subTest(text):
                self.assertIsNone(home_view._clean_cargo(text))

    def test_a_folder_around_or_in_a_closed_place_never_opens(self):
        home = Path("/plum")
        for name, opens in (("", False), (".config", False), (".local", False), (".local/share", False), (".ssh/x", False), (".local/bin", True), ("work", True), (".config/nvim", True), (".local/share/plum", False), (".local/share/pnpm", True), (".local/share/pnpm/bin", True)):
            with self.subTest(name):
                self.assertEqual(home_view.may_open(home / name, home), opens)
        self.assertTrue(home_view.may_open(home / ".local/share/plum", home, True))
        self.assertFalse(home_view.may_open(home / ".local/share", home, True))
        self.assertFalse(home_view.may_open(home / ".ssh", home, True))
        self.assertFalse(home_view.may_open(Path("/"), home))

    def test_a_key_between_two_broken_certificates_is_no_part_of_one(self):
        begin = CERTIFICATE.partition("plum")[0]
        text = f"{begin}plum\n-----BEGIN PLUM {'PRIVATE'} KEY-----\n{INVENTED}\n-----END PLUM {'PRIVATE'} KEY-----\n{CERTIFICATE}"
        self.assertEqual([part.group(0) for part in home_view.CERTIFICATE.finditer(text)], [CERTIFICATE.strip()])

    def test_a_cleaned_file_keeps_each_character_and_is_still_toml(self):
        text = f'exclude-newer = "p{chr(228)}rchen {chr(92)}u007f {chr(92) * 2}"\n'
        self.assertEqual(tomllib.loads(home_view._clean_uv(text) or ""), tomllib.loads(text))
        self.assertIn(chr(228), home_view._clean_uv(text) or "")
