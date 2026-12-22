import contextlib
import io
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from steer_it import control, facts, herdr, home_view, tracker, wall
from steer_it.session import FULL_ACCESS, SourceError
from tests.test_repository import clean, git, put
from tests.test_wall import Workspace

TOOLS = (facts.FROM_CODEX, facts.FROM_COPILOT)
SHAPE = "ghp_" + "plum" * 9
CERTIFICATE = "-----BEGIN CERTIFICATE-----\nplum\n"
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
        put(bad, f"{CERTIFICATE}-----BEGIN PLUM {'PRIVATE'} KEY-----\n")
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": str(good), "NODE_EXTRA_CA_CERTS": str(bad), "PIP_CERT": str(self.home / "notes" / "one")}):
            for tool in TOOLS:
                with self.subTest(tool):
                    self.assertEqual(self.readable(tool, good, bad, self.home / "notes" / "one"), [str(good)])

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
        for text in ("GOPROXY=direct\n", "GOFLAGS=-ldflags=token\n"):
            with self.subTest(text):
                self.assertIsNone(home_view._clean_go(text))
        for text in ("[registries.x]\n", '[env]\nKEY = "x"\n', "[source.x]\n", "[http]\nproxy = 'x'\n"):
            with self.subTest(text):
                self.assertIsNone(home_view._clean_cargo(text))

    def test_a_folder_around_or_in_a_closed_place_never_opens(self):
        home = Path("/plum")
        for name, opens in (("", False), (".config", False), (".local", False), (".local/share", False), (".ssh/x", False), (".local/bin", True), ("work", True), (".config/nvim", True)):
            with self.subTest(name):
                self.assertEqual(home_view.may_open(home / name, home), opens)
        self.assertFalse(home_view.may_open(Path("/"), home))
