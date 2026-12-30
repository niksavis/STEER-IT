import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, control, guard, lessons, needs, order, resolver, up, wall, workspace
from steer_it.session import SourceError
from tests.test_workspace import FakeTools

SOURCE = Path(__file__).resolve().parents[1] / "src"
COMMENT = 'python3 .basicly/core/kit/tracker/cli.py comment .basicly/ledger plum-1 "made-up"'


class Place(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / "acme"
        self.project = self.repository(self.root / "orchard")
        self.repository(self.root)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.base / "state"), "BASICLY_TRACKER_STATE": str(self.base / "tracker")})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in (claude.TRACKER_SESSION, lessons.ROOT_ENV, "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)
        self.addCleanup(os.chdir, Path.cwd())

    def repository(self, folder):
        (folder / ".git").mkdir(parents=True)
        (folder / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        return folder

    def listed(self, *paths):
        (self.root / ".steer-it").mkdir(exist_ok=True)
        (self.root / ".steer-it" / "workspace.toml").write_text("".join(f"[[project]]\npath = {json.dumps(path)}\n" for path in paths))

    def private(self, folder):
        found = [folder / name for name in (".basicly-local", ".orchestrator")]
        for each in found:
            each.mkdir()
        return found


class Projects(Place):
    def test_the_projects_come_from_the_steer_it_file_and_not_from_the_old_one(self):
        (self.root / ".scripts").mkdir()
        (self.root / ".scripts" / "projects.toml").write_text('[[project]]\npath = "meadow"\n')
        self.listed("orchard")
        (self.project / ".basicly-tracker.toml").write_text('prefix = "plum"\n')
        self.assertEqual(resolver.workspace(self.project), self.root)
        self.assertEqual(resolver.projects(self.root), ["orchard"])
        self.assertEqual(order.ledgers(self.root), {"plum": self.project})

    def test_the_lessons_folder_is_the_one_of_the_workspace(self):
        self.listed("orchard")
        folder = self.root / ".orchestrator" / "lessons"
        folder.mkdir(parents=True)
        (folder / lessons.MARKER).touch()
        self.assertEqual(lessons._root(self.project), folder)

    def test_private_files_are_in_the_new_folder_until_an_earlier_one_is_there(self):
        self.listed("orchard")
        for name, earlier in ((resolver.LESSONS, ".orchestrator/lessons"), (resolver.OVERSEER, ".basicly-local/overseer")):
            with self.subTest(name):
                self.assertEqual(resolver.private_folder(self.root, name), self.root / ".steer-it-private" / name)
                (self.root / earlier).mkdir(parents=True)
                (self.root / earlier / lessons.MARKER).touch()
                self.assertEqual(resolver.private_folder(self.root, name), self.root / earlier)
                (self.root / ".steer-it-private" / name).mkdir(parents=True)
                self.assertEqual(resolver.private_folder(self.root, name), self.root / ".steer-it-private" / name)

    def test_lessons_work_in_a_workspace_with_the_folder_and_name_the_way_to_make_it(self):
        self.listed("orchard")
        with contextlib.chdir(self.project), mock.patch.dict(os.environ, {"ORCH_MEMBER": "fig"}):
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(lessons.show([]), 1)
            self.assertIn("steer workspace init", said.getvalue())
            (self.root / ".steer-it-private" / "lessons").mkdir(parents=True)
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(lessons.add("a made-up lesson", "a rule", "a test", "plum-1", "local"), 0)
                self.assertEqual(lessons.show(["made-up"]), 0)
            self.assertIn("what: a made-up lesson", shown.getvalue())

    def test_a_workspace_inside_a_workspace_is_refused(self):
        self.listed("orchard")
        (self.project / ".steer-it").mkdir()
        (self.project / ".steer-it" / "workspace.toml").write_text("")
        with self.assertRaisesRegex(SourceError, "two STEER-IT workspaces"):
            resolver.workspace(self.project)

    def test_a_list_in_a_project_opens_no_workspace_for_a_worktree_outside(self):
        self.listed("orchard")
        away = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, away)
        entry = self.project / ".git" / "worktrees" / "lane"
        entry.mkdir(parents=True)
        (away / ".git").write_text(f"gitdir: {entry}\n")
        with self.assertRaisesRegex(SourceError, "no STEER-IT workspace"):
            resolver.workspace(away)
        (self.project / ".steer-it").mkdir()
        (self.project / ".steer-it" / "workspace.toml").write_text("")
        with self.assertRaisesRegex(SourceError, f"two STEER-IT workspaces hold .*{self.project}.*{self.root}"):
            resolver.workspace(away)
        shutil.rmtree(self.project / ".steer-it")
        (away / "sub" / ".steer-it").mkdir(parents=True)
        (away / "sub" / ".steer-it" / "workspace.toml").write_text("")
        with self.assertRaisesRegex(SourceError, "two STEER-IT workspaces hold"):
            resolver.workspace(away / "sub")
        with self.assertRaisesRegex(SourceError, "no STEER-IT workspace"):
            resolver.workspace(away)

    def test_a_file_that_is_no_list_of_projects_is_refused(self):
        self.listed()
        for text in (b"[[project", b"\xff\xfe", b'project = "orchard"', b'[[project]]\nname = "orchard"'):
            with self.subTest(text=text):
                (self.root / resolver.FILE).write_bytes(text)
                with self.assertRaisesRegex(SourceError, "workspace.toml"):
                    resolver.workspace(self.root)


class Start(Place):
    def start(self, folder):
        os.chdir(folder)
        said = io.StringIO()
        with mock.patch.object(control, "_start") as started, mock.patch.object(control.herdr, "inside", return_value=False), contextlib.redirect_stderr(said):
            code = control.start("plum", "claude", None)
        return code, said.getvalue(), started.called

    def test_a_start_outside_a_workspace_names_the_file_and_the_command_that_makes_it(self):
        code, said, started = self.start(self.project)
        self.assertEqual((code, started), (1, False))
        self.assertIn(".steer-it/workspace.toml", said)
        self.assertIn("steer workspace init", said)
        self.assertNotIn("projects.toml", said)

    def test_a_workspace_with_only_the_old_file_is_told_that_it_is_no_longer_read(self):
        (self.root / ".scripts").mkdir()
        (self.root / ".scripts" / "projects.toml").write_text('[[project]]\npath = "orchard"\n')
        code, said, started = self.start(self.project)
        self.assertEqual((code, started), (1, False))
        self.assertIn("no longer reads .scripts/projects.toml", said)
        self.assertIn(f"steer workspace init {self.root}", said)
        self.assertIn(".steer-it/workspace.toml", said)

    def test_a_message_quotes_the_folder_in_its_command(self):
        odd = self.root / "a b;c"
        lane = self.root.parent / "odd.worktrees" / "fig"
        (lane / resolver.FILE).parent.mkdir(parents=True)
        (lane / resolver.FILE).write_text(resolver.EMPTY)
        (odd / ".git" / "worktrees" / "fig").mkdir(parents=True)
        (lane / ".git").write_text(f"gitdir: {odd}/.git/worktrees/fig\n")
        inner = odd / "docs"
        commands = {
            "a worktree": lambda: resolver.workspace(lane),
            "a folder inside": lambda: workspace.init(inner),
            "a worktree for init": lambda: workspace.init(lane),
            "no lessons": lambda: lessons._root(odd),
        }
        for name, run in commands.items():
            with self.subTest(name):
                if name == "no lessons":
                    (odd / ".steer-it").mkdir()
                    (odd / resolver.FILE).write_text(resolver.EMPTY)
                with self.assertRaises(SourceError) as caught:
                    run()
                self.assertIn(f"steer workspace init {shlex.quote(str(odd))}", str(caught.exception))

    def test_a_start_in_a_project_of_the_workspace_goes_on(self):
        self.listed("orchard")
        self.assertEqual(self.start(self.project), (0, "", True))

    def test_steer_it_up_reopens_no_ended_session_outside_a_workspace(self):
        entry = {"name": "plum", "tool": "copilot", "folder": str(self.project)}
        with mock.patch.object(up.herdr, "inside", return_value=True), mock.patch.object(up.copilot, "available"), mock.patch.object(up.copilot, "state_of", return_value="ended"), mock.patch.object(control, "open_again") as opened, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(resolver.NoWorkspace):
                up._open(entry, set())
        opened.assert_not_called()

    def test_the_window_start_of_steer_it_up_needs_the_workspace_too(self):
        os.chdir(self.base)
        with mock.patch.object(up.sys, "stdin") as stdin, mock.patch.object(up.sys, "stdout") as stdout, mock.patch.object(up.claude, "open_here") as opened:
            stdin.isatty.return_value = stdout.isatty.return_value = True
            with self.assertRaises(resolver.NoWorkspace):
                up._open_here({"name": "plum", "folder": str(self.project)}, False)
        opened.assert_not_called()


class Outside(Place):
    def setUp(self):
        super().setUp()
        self.outside = self.repository(self.base / "meadow")

    def comment(self, folder):
        return guard.refusal({"tool_name": "Bash", "tool_input": {"command": COMMENT}, "cwd": str(folder)})

    def test_a_project_outside_the_workspace_is_refused_by_name(self):
        (self.root / "link").symlink_to(self.outside)
        for path in ("../meadow", str(self.outside), "link", "."):
            with self.subTest(path=path):
                self.listed("orchard", path)
                with self.assertRaises(SourceError) as caught:
                    resolver.workspace(self.project)
                self.assertIn(f"the project {path} in .steer-it/workspace.toml", str(caught.exception))

    def test_the_guard_refuses_a_tracker_write_in_a_project_outside_the_workspace(self):
        self.listed("orchard")
        self.assertIsNone(self.comment(self.root))
        self.assertIsNotNone(self.comment(self.project))
        self.assertIsNotNone(self.comment(self.outside))

    def test_the_guard_refuses_a_listed_project_that_has_no_repository_of_its_own(self):
        (self.root / "pond").mkdir()
        self.listed("pond")
        self.assertFalse(guard.at_root(self.root / "pond"))
        self.assertTrue(guard.at_root(self.root))

    def test_the_wall_of_codex_and_copilot_refuses_a_project_outside_the_workspace(self):
        self.listed("orchard")
        os.chdir(self.outside)
        with mock.patch.object(wall, "check"):
            for tool, build in (("codex", lambda: codex._limits("read-only")), ("copilot", lambda: wall.around("copilot", "Copilot", "facts-copilot"))):
                with self.subTest(tool=tool), self.assertRaises(resolver.NoWorkspace):
                    build()


class Worktrees(Place):
    def setUp(self):
        super().setUp()
        self.hidden = self.private(self.root)

    def lane(self, folder, file=resolver.FILE):
        marker = self.root / ".git" / "worktrees" / folder.name
        marker.mkdir(parents=True)
        (folder / file).parent.mkdir(parents=True)
        (folder / file).write_text('[[project]]\npath = "orchard"\n')
        (folder / ".git").write_text(f"gitdir: {marker}\n")
        return folder

    def test_a_worktree_of_the_workspace_belongs_to_the_main_checkout(self):
        self.listed("orchard")
        for lane in (self.lane(self.base / "acme.worktrees" / "fig"), self.lane(self.root / ".claude" / "worktrees" / "pear")):
            with self.subTest(lane=lane.name):
                self.assertEqual(resolver.workspace(lane), self.root)
                self.assertLessEqual(set(self.hidden), set(wall.private_folders(lane)))
                self.assertFalse(guard.at_root(lane))

    def test_a_worktree_of_a_workspace_with_only_the_old_file_names_the_main_checkout(self):
        (self.root / ".scripts").mkdir()
        (self.root / resolver.OLD_FILE).write_text("")
        lane = self.lane(self.base / "acme.worktrees" / "fig", resolver.OLD_FILE)
        with self.assertRaises(resolver.OldWorkspace) as caught:
            resolver.workspace(lane)
        self.assertIn(f"steer workspace init {self.root},", str(caught.exception))
        tools = FakeTools()
        with self.assertRaisesRegex(SourceError, "git worktree of"):
            workspace.init(lane, run=tools.run, ledger=tools.ledger)
        workspace.init(self.root, run=tools.run, ledger=tools.ledger)
        self.assertEqual(resolver.workspace(lane), self.root)

    def test_a_far_worktree_hides_the_private_folders_above_the_main_checkout(self):
        self.listed("orchard")
        (self.base / ".orchestrator").mkdir()
        far = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.assertIn(self.base / ".orchestrator", wall.private_folders(self.lane(far / "fig")))

    def test_a_project_whose_main_checkout_is_not_found_stays_in_the_workspace(self):
        self.listed("orchard")
        lane = self.root / "pond"
        lane.mkdir()
        (lane / ".git").write_text(f"gitdir: {self.base}/pond.git/worktrees/fig\n")
        self.assertEqual(resolver.workspace(lane), self.root)

    def test_a_submodule_below_a_folder_named_worktrees_is_no_worktree(self):
        module = self.root / ".git" / "modules" / "worktrees" / "fig"
        (module / "objects").mkdir(parents=True)
        sub = self.base / "fig"
        sub.mkdir()
        (sub / ".git").write_text(f"gitdir: {module}\n")
        self.assertEqual(resolver.checkout(sub), sub)

    def test_a_worktree_whose_main_checkout_has_no_file_or_is_not_found_is_refused(self):
        lane = self.lane(self.base / "acme.worktrees" / "fig")
        with self.assertRaisesRegex(resolver.NoWorkspace, f"has no .steer-it/workspace.toml. Make it with: steer workspace init {self.root}"):
            wall.private_folders(lane)
        (lane / ".git").write_text(f"gitdir: {self.base}/bare/worktrees/fig\n")
        with self.assertRaisesRegex(SourceError, "no main checkout"):
            wall.private_folders(lane)


class WallFolders(Place):
    def test_the_wall_hides_the_folders_of_the_resolved_workspace_whatever_the_session_sets(self):
        self.listed("orchard")
        private = self.private(self.root)
        os.chdir(self.project)
        changed = {name: str(self.base) for name in (lessons.ROOT_ENV, "ORCH_STATE_ROOT", "STEER_IT_WORKSPACE", "PWD", "HOME")}
        with mock.patch.dict(os.environ, changed | {"XDG_RUNTIME_DIR": str(self.base), "XDG_CONFIG_HOME": str(self.base)}), mock.patch.multiple(wall, LOGIN=self.base, TEMPORARY=self.base, check=mock.DEFAULT), mock.patch.object(wall.tempfile, "gettempdir", return_value=str(self.base)):
            command = wall.around("copilot", "Copilot", "facts-copilot")
        pairs = list(zip(command, command[1:]))
        for folder in private:
            self.assertIn(("--tmpfs", str(folder)), pairs)


class Goals(Place):
    def test_needs_shows_the_goals_of_a_workspace_made_by_init(self):
        tools = FakeTools()
        record = workspace.init(self.base / "new", run=tools.run, ledger=tools.ledger)
        day = datetime.now(UTC).date().isoformat()
        shown = {"record": record, "comment_log": [{"id": f"{record}#ev-1", "text": f"[goal {day} orchard]\nGoal: keep the orchard green\nProof: true"}]}
        sessions = [{"pid": os.getpid(), "sessionId": "s1", "name": "orchard", "status": "idle", "cwd": "/work/orchard", "kind": "interactive"}]
        programs = self.base / "bin"
        programs.mkdir()
        for name, answers in (("basicly", {"list": {"records": tools.records}, "show": shown}), ("claude", {"": sessions})):
            cases = ""
            for key, value in answers.items():
                (self.base / f"{name}{key}.json").write_text(json.dumps(value))
                cases += f'{key or "*"}) /bin/cat "{self.base}/{name}{key}.json" ;;\n'
            (programs / name).write_text(f'#!/bin/sh\ncase "$2" in\n{cases}esac\n')
            (programs / name).chmod(0o755)
        environment = {"PATH": str(programs), "PYTHONPATH": f"{SOURCE}{os.pathsep}{Path(__file__).with_name('bundle_fake')}", "HOME": str(self.base), "CLAUDE_CONFIG_DIR": str(self.base)}
        done = subprocess.run([sys.executable, "-B", "-m", "steer_it", "needs", "--json"], cwd=self.base / "new", env=environment, capture_output=True, text=True, timeout=30)
        self.assertEqual([row["goal"] for row in json.loads(done.stdout)["sessions"]], ["keep the orchard green"], done.stdout + done.stderr)

    def test_needs_says_why_a_broken_workspace_file_gives_no_goals(self):
        self.listed("../meadow")
        found = needs.context(self.project)
        self.assertTrue(any("the project ../meadow" in note for note in found.missed), found)


    def test_needs_says_why_a_workspace_with_only_the_old_file_gives_no_goals(self):
        (self.root / ".scripts").mkdir()
        (self.root / resolver.OLD_FILE).write_text("")
        self.assertTrue(any("no longer reads" in note for note in needs.context(self.project).missed))


class Init(Place):
    def test_init_refuses_a_project_of_a_workspace_with_only_the_old_file(self):
        (self.root / ".scripts").mkdir()
        (self.root / resolver.OLD_FILE).write_text("")
        tools = FakeTools()
        with self.assertRaisesRegex(SourceError, "inside the workspace"):
            workspace.init(self.project, run=tools.run, ledger=tools.ledger)

    def test_the_resolver_finds_a_workspace_made_by_init(self):
        made, tools = self.base / "new", FakeTools()
        workspace.init(made, run=tools.run, ledger=tools.ledger)
        project = self.repository(made / "orchard")
        self.assertEqual([resolver.workspace(folder) for folder in (made, project)], [made, made])
        self.assertEqual(resolver.projects(made), [])

    def test_a_second_init_keeps_the_listed_projects(self):
        made, tools = self.base / "new", FakeTools()
        workspace.init(made, run=tools.run, ledger=tools.ledger)
        (made / resolver.FILE).write_text('version = 1\n[[project]]\npath = "orchard"\n')
        workspace.init(made, run=tools.run, ledger=tools.ledger)
        self.assertEqual(resolver.projects(made), ["orchard"])

    def test_init_refuses_a_folder_inside_a_workspace(self):
        self.listed("orchard")
        tools = FakeTools()
        with self.assertRaisesRegex(SourceError, "inside the workspace"):
            workspace.init(self.project, run=tools.run, ledger=tools.ledger)
        self.assertFalse((self.project / ".steer-it").exists())


if __name__ == "__main__":
    unittest.main()
