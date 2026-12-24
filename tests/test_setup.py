import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cli, engine, goal, resolver, setup, workspace
from tests.test_engine import Hosting

PLACES = ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR")
ALL_TOOLS = ("tmux", "bwrap", "claude", "codex", "copilot", "apt")
AGENTS_TEXT = "made-up rules\n"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Person(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "HOME"
        self.code = self.home / "code"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.git_calls = self.base / "git-calls"
        for name in PLACES:
            (self.base / name).mkdir(mode=0o700)
        self.code.mkdir()
        self.program("git", f'printf "%s|%s\\n" "$PWD" "$*" >> "{self.git_calls}"\nexec "{shutil.which("git")}" "$@"')
        self.program("tmux", "echo tmux 3.4")
        for name in ALL_TOOLS[1:]:
            self.program(name, "exit 9")
        kept = {name: value for name, value in os.environ.items() if name in ("LANG", "LC_ALL", "PYTHONPATH", "TMPDIR")}
        environment = mock.patch.dict(os.environ, {**kept, **{name: str(self.base / name) for name in PLACES}, "PATH": f"{self.bin}:/usr/bin:/bin"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        which = mock.patch.object(shutil, "which", side_effect=lambda name, **_: str(self.bin / name) if (self.bin / name).exists() else None)
        which.start()
        self.addCleanup(which.stop)
        self.addCleanup(os.chdir, Path.cwd())

    def program(self, name: str, text: str) -> None:
        (self.bin / name).write_text(f"#!/bin/sh\n{text}\n")
        (self.bin / name).chmod(0o755)

    def project(self, place: Path, agents: bool = False) -> Path:
        (place / ".git").mkdir(parents=True)
        (place / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        if agents:
            (place / "AGENTS.md").write_text(AGENTS_TEXT)
        return place

    def run_setup(self, folder: Path | str, *answers: str, terminal: bool = True) -> tuple[int, str, list[Path]]:
        opened: list[Path] = []
        said = Terminal() if terminal else io.StringIO()
        given = (Terminal if terminal else io.StringIO)("".join(f"{answer}\n" for answer in answers))
        with (
            mock.patch.object(sys, "argv", ["steer", "setup", str(folder)]),
            mock.patch.object(sys, "stdin", given),
            mock.patch.object(setup.home, "host", side_effect=lambda: opened.append(Path.cwd()) or 0),
            mock.patch.object(setup, "_end_other_cockpit", return_value=""),
            contextlib.redirect_stdout(said),
            contextlib.redirect_stderr(said),
        ):
            code = cli.main()
        self.unread = given.read()
        return code, said.getvalue(), opened

    def files(self, root: Path) -> dict[str, tuple[int, bytes]]:
        return {
            str(place.relative_to(root)): (place.lstat().st_mtime_ns, place.read_bytes() if place.is_file() and not place.is_symlink() else b"")
            for place in sorted(root.rglob("*"))
        }

    def orchestration_record(self, root: Path) -> str:
        return workspace.orchestration_record(goal.Ledger(root), root.name)


class SetupTest(Person):
    def test_a_folder_with_projects_becomes_a_workspace_and_the_cockpit_opens(self):
        self.project(self.code / "fig", agents=True)
        self.project(self.code / "plum")
        code, said, opened = self.run_setup(self.code, "y", "y", "", "")
        self.assertEqual((code, opened, self.unread), (0, [self.code], ""), said)
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])
        self.assertTrue(self.orchestration_record(self.code))
        self.assertTrue((self.code / ".git" / "HEAD").is_file())
        written = self.code / "fig" / ".claude" / "CLAUDE.md"
        target = next(line[1:] for line in written.read_text().splitlines() if line.startswith("@"))
        self.assertEqual((written.parent / target).resolve(), self.code / "fig" / "AGENTS.md")
        self.assertFalse((self.code / "plum" / ".claude").exists())

    def test_the_first_question_names_everything_and_a_no_writes_nothing(self):
        self.project(self.code / "fig", agents=True)
        for answer in ("n", "", "yes please", "\x04"):
            with self.subTest(answer):
                before = self.files(self.home)
                code, said, opened = self.run_setup(self.code, answer)
                self.assertEqual((code, opened), (0, []), said)
                self.assertIn("Nothing was written", said)
                self.assertEqual(self.files(self.home), before)
        shown = said.partition("STEER-IT writes in this folder:")[2].partition("[y/N]")[0]
        named = {line.split()[0] for line in shown.splitlines() if line.startswith("  ")} - {"fig"}
        self.assertIn("fig", shown)
        self.run_setup(self.code, "y", "n", "")
        self.assertEqual({entry.name for entry in self.code.iterdir()} - {"fig"}, {Path(name).parts[0] for name in named})
        self.assertEqual([entry.name for entry in (self.code / ".basicly").iterdir()], ["ledger"])
        self.assertIn(".basicly/ledger", named)

    def test_the_end_of_the_input_at_the_first_question_writes_nothing(self):
        self.project(self.code / "fig")
        before = self.files(self.home)
        code, _, opened = self.run_setup(self.code)
        self.assertEqual((code, opened, self.files(self.home)), (0, [], before))

    def test_a_no_to_the_project_files_leaves_each_project_unchanged(self):
        projects = [self.project(self.code / name, agents=True) for name in ("fig", "plum")]
        before = [self.files(project) for project in projects]
        code, said, opened = self.run_setup(self.code, "y", "n", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        asked = said.partition("Write this in your projects?")[0]
        for name in ("fig", "plum"):
            self.assertIn(f"{name}/.claude/CLAUDE.md", asked)
        self.assertEqual([self.files(project) for project in projects], before)
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])
        again = self.run_setup(self.code, "y")
        self.assertIn("fig/.claude/CLAUDE.md", again[1])
        self.assertTrue(all((project / ".claude" / "CLAUDE.md").is_file() for project in projects))

    def test_trust_names_the_workspace_and_only_the_chosen_projects(self):
        for name in ("fig", "pear", "plum"):
            self.project(self.code / name)
        code, said, _ = self.run_setup(self.code, "y", "4 x", "1, 3", "")
        self.assertEqual((code, self.unread), (0, ""), said)
        lines = re.findall(r"cd \S+ && claude", said)
        self.assertEqual(lines, [f"cd {place} && claude" for place in (self.code, self.code / "fig", self.code / "plum")])
        self.assertIn("Type numbers from 1 to 3", said)
        self.assertIn("/exit", said)
        self.assertEqual([entry.name for entry in self.home.iterdir()], ["code"])

    def test_without_claude_code_nothing_is_said_about_trust(self):
        self.project(self.code / "fig")
        (self.bin / "claude").unlink()
        code, said, opened = self.run_setup(self.code, "y")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertNotIn("&& claude", said)

    def test_a_second_run_changes_no_file_and_opens_the_cockpit(self):
        self.project(self.code / "fig", agents=True)
        self.run_setup(self.code, "y", "y", "")
        before = self.files(self.home)
        for start in (self.code, self.code / "fig"):
            code, said, opened = self.run_setup(start)
            self.assertEqual((code, opened), (0, [self.code]), said)
            self.assertIn("nothing to change", said)
            self.assertNotIn("[y/N]", said)
            self.assertEqual(self.files(self.home), before)

    def test_a_new_project_is_offered_and_a_no_still_opens_the_cockpit(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        self.project(self.code / "plum")
        before = self.files(self.home)
        code, said, opened = self.run_setup(self.code, "n")
        self.assertEqual((code, opened, self.files(self.home)), (0, [self.code], before), said)
        self.assertNotIn("nothing to change", said)
        self.run_setup(self.code, "y", "", "")
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])

    def test_a_run_that_stopped_half_way_is_completed_by_the_next_one(self):
        self.project(self.code / "fig")
        steps = ("ledger_write", "_listed", "add")
        for step in steps:
            with self.subTest(step), mock.patch.object(workspace, step, side_effect=KeyboardInterrupt):
                code, said, opened = self.run_setup(self.code, "y")
                self.assertEqual((code, opened), (1, []))
                self.assertIn("Run steer setup again", said)
        with mock.patch.object(resolver, "make_private_folder", side_effect=workspace.SourceError("a made-up refusal")):
            shutil.rmtree(self.code / ".steer-it-private")
            code, said, opened = self.run_setup(self.code, "y")
            self.assertEqual((code, opened), (1, []))
            self.assertIn("a made-up refusal. Run steer setup again", said)
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertEqual(resolver.projects(self.code), ["fig"])
        self.assertTrue(self.orchestration_record(self.code))
        self.assertTrue(resolver.has_private_folder(self.code))
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def test_a_tracker_that_stopped_before_its_first_record_is_completed(self):
        self.project(self.code / "fig")
        (self.code / workspace.LEDGER).mkdir(parents=True)
        (self.code / workspace.LEDGER / ".events.lock").touch()
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertTrue(self.orchestration_record(self.code))

    def test_a_printed_command_quotes_the_folder_for_the_shell(self):
        odd = self.home / "my 'code'; echo $HOME \"x\" && `false`"
        project = self.project(odd / "a b;$PATH'\"")
        code, said, opened = self.run_setup(odd, "y", "")
        self.assertEqual((code, opened), (0, [odd]), said)
        lines = [line.strip().removesuffix("claude") + "pwd" for line in said.splitlines() if line.endswith("&& claude")]
        self.assertEqual(len(lines), 2)
        for line, place in zip(lines, (odd, project), strict=True):
            self.assertEqual(subprocess.run(["/bin/sh", "-c", line], capture_output=True, text=True, check=True).stdout, f"{place}\n")

    def test_nothing_is_added_or_committed_and_plain_folders_are_named(self):
        self.project(self.code / "fig")
        (self.code / "notes").mkdir()
        (self.code / "to\x1bdo").write_text("made-up")
        code, said, _ = self.run_setup(self.code, "y", "")
        self.assertEqual(code, 0, said)
        asked = said.partition("[y/N]")[0]
        self.assertIn("commits nothing", asked)
        self.assertIn("notes, to\\x1bdo", asked)
        self.assertNotIn("\x1b", said)
        verbs = [line.partition("|")[2].split()[0] for line in self.git_calls.read_text().splitlines()]
        self.assertNotIn("add", verbs)
        self.assertNotIn("commit", verbs)
        self.assertFalse((self.code / ".git" / "index").exists())
        self.assertEqual(list((self.code / ".git" / "refs" / "heads").iterdir()), [])

    def test_no_git_command_runs_inside_a_project(self):
        self.project(self.code / "fig", agents=True)
        self.run_setup(self.code, "n")
        self.assertFalse(self.git_calls.exists())
        self.run_setup(self.code, "y", "y", "")
        self.run_setup(self.code)
        calls = [line.split("|") for line in self.git_calls.read_text().splitlines()]
        self.assertIn([str(self.code), "init -q"], calls)
        self.assertEqual({place for place, _ in calls}, {str(self.code)}, calls)

    def test_what_is_no_project_of_this_folder_is_left_out_with_its_reason(self):
        self.project(self.code / "fig")
        outside = self.project(self.base / "outside")
        (self.code / "linked").symlink_to(outside)
        self.project(self.code / "bad\x1b[2Jname")
        tree = self.code / "tree"
        tree.mkdir()
        (self.code / "fig" / ".git" / "worktrees" / "tree").mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {self.code / 'fig' / '.git' / 'worktrees' / 'tree'}\n")
        (self.code / "empty" / ".git").mkdir(parents=True)
        code, said, _ = self.run_setup(self.code, "y", "")
        self.assertEqual(code, 0, said)
        self.assertEqual(resolver.projects(self.code), ["fig"])
        for name, reason in (("linked", "a link"), ("bad\\x1b[2Jname", "cannot be printed"), ("tree", "a git worktree"), ("empty", "no git repository")):
            self.assertRegex(said, f"left out: {re.escape(name)}, because .*{reason}")
        self.assertNotIn("\x1b", said)

    def test_no_project_file_is_written_through_a_link(self):
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        for name in ("fig", "pear", "plum"):
            self.project(self.code / name, agents=True)
        (self.code / "fig" / ".claude").symlink_to(elsewhere)
        (self.code / "pear" / ".claude").mkdir()
        (self.code / "pear" / ".claude" / "CLAUDE.md").symlink_to(elsewhere / "CLAUDE.md")
        (self.code / "plum" / "CLAUDE.md").symlink_to(elsewhere / "CLAUDE.md")
        code, said, _ = self.run_setup(self.code, "y", "", "")
        self.assertEqual((code, self.unread), (0, ""), said)
        self.assertNotIn("Write this in your projects?", said)
        self.assertEqual(list(elsewhere.iterdir()), [])


class PlaceTest(Person):
    def test_inside_a_project_the_folder_above_it_is_offered(self):
        inside = self.project(self.code / "fig") / "src"
        inside.mkdir()
        self.project(self.code / "plum")
        code, said, opened = self.run_setup(inside, "y", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])

    def test_a_project_directly_in_the_home_folder_is_the_workspace_itself(self):
        alone = self.project(self.home / "fig")
        code, said, opened = self.run_setup(alone, "y", "")
        self.assertEqual((code, opened), (0, [alone]), said)
        self.assertEqual(resolver.projects(alone), [])
        self.assertFalse((self.home / ".git").exists())
        self.assertIn("nothing to change", self.run_setup(alone)[1])

    def test_a_folder_in_a_workspace_uses_that_workspace(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        plain = self.code / "notes"
        plain.mkdir()
        code, said, opened = self.run_setup(plain)
        self.assertEqual((code, opened), (0, [self.code]), said)

    def test_each_folder_that_cannot_be_a_workspace_is_refused_and_unchanged(self):
        self.project(self.home / "fig")
        (self.home / "empty").mkdir()
        outer = self.project(self.home / "outer")
        self.project(outer / "deep" / "pear")
        self.project(self.home / "odd\x1bname" / "plum")
        before = self.files(self.base)
        for folder, told in (
            (self.home, "your home folder"),
            (self.base, "your home folder"),
            (Path("/"), "your home folder"),
            (self.home / "empty", "no Git project directly in"),
            (self.home / "missing", "finds no folder"),
            (outer / "deep", "inside the Git repository"),
            (self.home / "odd\x1bname", "cannot be printed"),
        ):
            with self.subTest(folder):
                code, said, opened = self.run_setup(folder, "y", "y", "y")
                self.assertEqual((code, opened), (1, []), said)
                self.assertIn(told, said)
                self.assertNotIn("\x1b", said)
                self.assertNotIn("[y/N]", said)
        self.assertEqual(self.files(self.base), before)


class ToolsTest(Person):
    def test_each_missing_tool_names_what_to_run(self):
        self.project(self.code / "fig")
        for name in ALL_TOOLS[:-1] + ("git",):
            (self.bin / name).unlink()
        for manager, line in (("apt", "sudo apt install"), ("dnf", "sudo dnf install"), ("pacman", "sudo pacman -S"), ("", "")):
            with self.subTest(manager):
                for other in ("apt", "dnf", "pacman"):
                    (self.bin / other).unlink(missing_ok=True)
                if manager:
                    self.program(manager, f'touch "{self.base}/installed"')
                code, said, opened = self.run_setup(self.code, "y")
                self.assertEqual((code, opened), (1, []))
                for package in ("git", "tmux", "bubblewrap"):
                    told = next(text for text in said.splitlines() if text.startswith(f"  {package}: "))
                    self.assertIn(f"{line} {package}" if line else f"Install the package {package}", told)
                for page in ("code.claude.com", "developers.openai.com/codex", "docs.github.com/en/copilot"):
                    self.assertIn(f"https://{page}", said)
        self.assertFalse((self.base / "installed").exists())

    def test_only_git_and_one_agent_tool_are_needed(self):
        for gone, code in ((("git",), 1), (("claude", "codex", "copilot"), 1), (("claude", "codex", "tmux", "bwrap"), 0)):
            with self.subTest(gone), mock.patch.object(shutil, "which", side_effect=lambda name, gone=gone, **_: None if name in gone else str(self.bin / name) if (self.bin / name).exists() else None):
                shutil.rmtree(self.code)
                self.project(self.code / "fig")
                before = self.files(self.code)
                self.assertEqual(self.run_setup(self.code, "y")[0], code)
                self.assertEqual(self.files(self.code) == before, code == 1)

    def test_an_old_tmux_is_named_with_the_version_that_tabs_need(self):
        self.program("tmux", "echo tmux 3.1c")
        self.project(self.code / "fig")
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]))
        self.assertRegex(said, r"tmux: 3\.1 is older than 3\.2.*sudo apt install tmux")


class RefusalTest(Person):
    def test_an_agent_or_an_input_that_is_no_terminal_writes_nothing(self):
        self.project(self.code / "fig", agents=True)
        before = self.files(self.base)
        for variable in setup.consent.tracker.AGENTS:
            with self.subTest(variable), mock.patch.dict(os.environ, {variable: "1"}):
                code, said, opened = self.run_setup(self.code, "y", "y", "")
                self.assertEqual((code, opened), (1, []))
                self.assertIn("only a person in a terminal", said)
        code, said, opened = self.run_setup(self.code, "y", "y", "", terminal=False)
        self.assertEqual((code, opened), (1, []))
        self.assertIn("only a person in a terminal", said)
        self.assertEqual(self.files(self.base), before)


class AddTest(Person):
    def test_add_writes_the_claude_file_only_beside_an_agents_file(self):
        self.project(self.code / "fig", agents=True)
        plum = self.project(self.code / "plum")
        with contextlib.redirect_stdout(io.StringIO()):
            workspace.init(self.code)
            workspace.add(self.code / "fig", self.code)
            said = workspace.add(plum, self.code)
        self.assertTrue((self.code / "fig" / ".claude" / "CLAUDE.md").is_file())
        self.assertFalse((plum / ".claude").exists())
        self.assertIn("plum has no AGENTS.md", said[1])
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])


class CockpitTest(Hosting):
    def setUp(self):
        super().setUp()
        self.place = (self.root / "work").resolve()
        (self.place / ".steer-it").mkdir(parents=True)
        (self.place / resolver.FILE).write_text(resolver.EMPTY)
        self.addCleanup(os.chdir, Path.cwd())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(engine, "folder", return_value=self.hosting.folder).start()

    def runs_in(self, folder: Path) -> engine.Cockpit:
        os.chdir(folder)
        self.hosting.start(["sh", "-c", "exec sleep 600"], "0.0.5")
        return self.hosting.cockpit()

    def test_a_cockpit_of_another_folder_ends_and_its_sessions_keep_their_process(self):
        self.runs_in(self.root)
        self._hosted("fig", "exec sleep 600")
        pids = {window.name: window.pane_pid for window in self.hosting.windows()}
        self.assertEqual(setup._end_other_cockpit(self.place, fresh=False), "")
        self.assertIsNone(self.hosting.cockpit())
        self.assertEqual({window.name: window.pane_pid for window in self.hosting.windows()}, pids)

    def test_a_cockpit_of_this_workspace_ends_only_when_the_workspace_is_new(self):
        before = self.runs_in(self.place)
        self.assertEqual(setup._end_other_cockpit(self.place, fresh=False), "")
        self.assertEqual(self.hosting.cockpit(), before)
        self.assertEqual(setup._end_other_cockpit(self.place, fresh=True), "")
        self.assertIsNone(self.hosting.cockpit())

    def test_a_cockpit_that_another_terminal_shows_stays(self):
        before = self.runs_in(self.root)
        self._attach_client()
        self.assertEqual(setup._end_other_cockpit(self.place, fresh=True), setup.OTHER_COCKPIT)
        self.assertEqual(self.hosting.cockpit(), before)


if __name__ == "__main__":
    unittest.main()
