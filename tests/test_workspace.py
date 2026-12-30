import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, goal, lessons, resolver, workspace
from steer_it.session import SourceError


class FakeLedger:
    def __init__(self, records: list[dict]) -> None:
        self.records = records

    def active(self) -> list[dict]:
        return [entry for entry in self.records if entry["status"] in goal.ACTIVE]

    def unclosed(self) -> list[dict]:
        return [entry for entry in self.records if entry["status"] in goal.UNCLOSED]


class FakeTools:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path]] = []
        self.records: list[dict] = []
        self.fail: str | None = None

    def run(self, argv: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, folder))
        if self.fail and self.fail in argv:
            if argv[0] == "git":
                return subprocess.CompletedProcess(argv, 128, "", "made-up git refusal")
            return subprocess.CompletedProcess(argv, 2, "", "the made-up tool refused")
        if argv[:2] == ["git", "init"]:
            (folder / ".git").mkdir()
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "create" in argv:
            (folder / workspace.LEDGER).mkdir(parents=True, exist_ok=True)
            (folder / workspace.LEDGER / "events-main.jsonl").write_text("\n")
            record = f"{argv[argv.index('--prefix') + 1]}-r{len(self.records) + 1}"
            self.records.append({"record": record, "status": "open", "fields": {"title": argv[argv.index("--title") + 1]}})
            return subprocess.CompletedProcess(argv, 0, json.dumps({"record": record}), "")
        raise AssertionError(argv)

    def ledger(self, root: Path) -> FakeLedger:
        if not (root / workspace.LEDGER).exists():
            raise AssertionError(f"no ledger in {root}")
        return FakeLedger(self.records)


class WorkspaceInitTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "acme"
        self.tools = FakeTools()

    def init(self, **given):
        return workspace.init(self.folder, run=self.tools.run, ledger=self.tools.ledger, **given)

    def test_init_in_an_empty_folder_creates_one_orchestration_record(self):
        record = self.init()
        self.assertTrue((self.folder / ".git").is_dir())
        self.assertEqual(goal.find(self.tools.ledger(self.folder)), record)
        create = next(argv for argv, _ in self.tools.calls if "create" in argv)
        self.assertEqual(create[create.index("create") + 1], str(workspace.LEDGER))
        self.assertEqual(create[create.index("--title") + 1], "orchestration-record: acme")
        self.assertTrue(create[create.index("--description") + 1].startswith("## Context"))
        self.assertTrue(all(folder == self.folder.resolve() for _, folder in self.tools.calls))

    def repository(self, name):
        folder = Path(self.temp.name).resolve() / name
        folder.mkdir()
        subprocess.run(["git", "init", "-q", str(folder)], check=True, env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")})
        return folder, FakeTools()

    def seen_by_git(self, folder):
        return subprocess.run(["git", "-C", str(folder), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True, check=True, env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")}).stdout

    def test_git_never_sees_the_private_folder_that_init_makes_and_the_ignore_file_of_the_person_stays(self):
        files = ("lessons/lessons.jsonl", "overseer/memory.md", "overseer/rules.md", "overseer/state.json")
        for number, before in enumerate((None, "", "*.log", "*\n!*/\n!*.md\n!.gitignore\n", "/.steer-it-private/lessons/\n", "/.steer-it-private/\n*\n!*/\n!*.jsonl\n", "!/.steer-it-private/\n!.steer-it-private/**\n")):
            with self.subTest(before=before):
                folder, tools = self.repository(f"w{number}")
                if before is not None:
                    (folder / ".gitignore").write_text(before)
                private = folder / resolver.PRIVATE
                (private / "lessons").mkdir(mode=0o755, parents=True)
                for _ in range(2):
                    workspace.init(folder, run=tools.run, ledger=tools.ledger)
                self.assertEqual({entry.name for entry in private.iterdir()}, {".gitignore", "lessons", "overseer"})
                self.assertEqual({place.stat().st_mode & 0o777 for place in (private, private / "lessons", private / "overseer")}, {0o700})
                for name in files:
                    (private / name).write_text("made-up")
                self.assertNotIn(str(resolver.PRIVATE), self.seen_by_git(folder))
                self.assertEqual((folder / ".gitignore").read_text() if before is not None else (folder / ".gitignore").exists(), before if before is not None else False)

    def test_init_refuses_a_private_folder_that_leads_elsewhere(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        for number, name in enumerate((resolver.PRIVATE, resolver.PRIVATE / "lessons", resolver.PRIVATE / "overseer")):
            for target in (outside, outside / "gone"):
                with self.subTest(name, target=target):
                    folder, tools = self.repository(f"link{number}{target.name}")
                    (folder / name).parent.mkdir(exist_ok=True)
                    (folder / name).symlink_to(target)
                    with self.assertRaisesRegex(SourceError, "not a folder of its own"):
                        workspace.init(folder, run=tools.run, ledger=tools.ledger)
        folder, tools = self.repository("ignore")
        (folder / resolver.PRIVATE).mkdir()
        (outside / "rules").write_text("mine")
        (folder / resolver.PRIVATE / ".gitignore").symlink_to(outside / "rules")
        workspace.init(folder, run=tools.run, ledger=tools.ledger)
        self.assertEqual(((outside / "rules").read_text(), (folder / resolver.PRIVATE / ".gitignore").read_bytes()), ("mine", resolver.IGNORE_ALL))
        self.assertEqual([entry.name for entry in outside.iterdir()], ["rules"])
        (folder / resolver.PRIVATE / ".gitignore").write_text("")
        workspace.init(folder, run=tools.run, ledger=tools.ledger)
        self.assertEqual((folder / resolver.PRIVATE / ".gitignore").read_bytes(), resolver.IGNORE_ALL)

    def test_two_starts_at_the_same_moment_both_find_the_private_folder(self):
        folder, _ = self.repository("same")
        made = Path.mkdir

        def after_the_other(place, *given, **named):
            made(place, mode=0o700)
            made(place, *given, **named)

        with mock.patch.object(Path, "mkdir", autospec=True, side_effect=after_the_other):
            resolver.make_private_folder(folder)
        self.assertTrue((folder / resolver.PRIVATE / "overseer").is_dir())

    def test_a_private_folder_that_is_complete_is_not_written_again(self):
        folder, _ = self.repository("complete")
        resolver.make_private_folder(folder)
        with mock.patch.object(Path, "chmod", side_effect=OSError(30, "Read-only file system")), mock.patch.object(Path, "mkdir", side_effect=OSError(30, "Read-only file system")):
            resolver.make_private_folder(folder)
            (folder / resolver.PRIVATE / "lessons").rmdir()
            with self.assertRaisesRegex(SourceError, "cannot make the private folder .*Read-only file system"):
                resolver.make_private_folder(folder)

    def test_init_names_two_folders_that_hold_the_same_files(self):
        folder, tools = self.repository("twice")
        for name in (".orchestrator/lessons", ".steer-it-private/lessons"):
            (folder / name).mkdir(parents=True)
        (folder / ".orchestrator/lessons" / resolver.LESSONS_MARKER).touch()
        environment = {name: value for name, value in os.environ.items() if name != lessons.ROOT_ENV}
        with mock.patch.dict(os.environ, environment, clear=True):
            for use in (lambda: workspace.init(folder, run=tools.run, ledger=tools.ledger), lambda: lessons._root(folder)):
                with self.assertRaisesRegex(SourceError, "orchestrator/lessons and .*steer-it-private/lessons both exist, and STEER-IT uses only the second"):
                    use()
            (folder / ".orchestrator").rename(folder.parent / "away")
            (folder / ".basicly-local" / "overseer").mkdir(parents=True)
            self.assertEqual(lessons._root(folder), folder / resolver.PRIVATE / "lessons")

    def test_init_keeps_an_earlier_folder_in_use_and_makes_only_the_other_part(self):
        for number, (earlier, made) in enumerate(((".orchestrator/lessons", "overseer"), (".basicly-local/overseer", "lessons"))):
            with self.subTest(earlier):
                folder, tools = self.repository(f"earlier{number}")
                (folder / earlier).mkdir(parents=True)
                (folder / earlier / resolver.LESSONS_MARKER).touch()
                workspace.init(folder, run=tools.run, ledger=tools.ledger)
                self.assertEqual({entry.name for entry in (folder / resolver.PRIVATE).iterdir()}, {".gitignore", made})
                self.assertEqual(resolver.private_folder(folder, Path(earlier).name), folder / earlier)

    def test_a_second_init_creates_no_second_orchestration_record(self):
        first = self.init()
        second = self.init()
        self.assertEqual(first, second)
        self.assertEqual(len(self.tools.records), 1)
        self.assertEqual(goal.find(self.tools.ledger(self.folder)), first)
        self.assertEqual(sum(argv[:2] == ["git", "init"] for argv, _ in self.tools.calls), 1)

    def test_init_finds_the_record_of_a_ledger_that_a_vault_file_sends_elsewhere(self):
        self.enterContext(mock.patch.dict(os.environ, {"HOME": self.enterContext(tempfile.TemporaryDirectory())}))
        os.environ.pop("XDG_STATE_HOME", None)
        for number, place in enumerate((Path(), workspace.LEDGER.parent, workspace.LEDGER)):
            with self.subTest(place):
                folder, tools = self.repository(f"vault{number}")
                (folder / workspace.LEDGER).mkdir(parents=True)
                (folder / workspace.LEDGER / ".gitkeep").touch()
                (folder / place / bundle.CONFIG).write_text('vault = "made-up"\nprefix = "ws"\n')
                first = workspace.init(folder, run=tools.run, ledger=tools.ledger)
                self.assertEqual(workspace.init(folder, run=tools.run, ledger=tools.ledger), first)
                self.assertEqual(len(tools.records), 1)

    def test_init_takes_the_prefix_and_refuses_a_bad_one(self):
        self.assertEqual(self.init(prefix="acme"), "acme-r1")
        for bad in ("Acme", "a-b", "", "1x"):
            with self.subTest(bad), self.assertRaises(SourceError) as caught:
                self.init(prefix=bad)
            self.assertIn("--prefix", str(caught.exception))

    def test_init_refuses_when_the_ledger_holds_two_orchestration_records(self):
        self.init()
        self.tools.records.append({"record": "ws-r9", "status": "open", "fields": {"title": "orchestration-record: other"}})
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertIn("ws-r1", str(caught.exception))
        self.assertIn("ws-r9", str(caught.exception))
        self.assertEqual(len(self.tools.records), 2)

    def test_init_names_the_tool_that_failed(self):
        self.tools.fail = "create"
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertEqual(str(caught.exception), "the tracker failed: the made-up tool refused")
        self.assertEqual(self.tools.records, [])

    def test_a_failed_git_init_is_named_and_creates_no_record(self):
        self.tools.fail = "git"
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertEqual(str(caught.exception), "git init failed: made-up git refusal")
        self.assertEqual(self.tools.records, [])

    def test_a_folder_that_is_its_own_repository_inside_another_is_accepted(self):
        outer = Path(self.temp.name) / "outer"
        (outer / ".git").mkdir(parents=True)
        inner = outer / "inner"
        (inner / ".git").mkdir(parents=True)
        self.assertEqual(workspace.init(inner, run=self.tools.run, ledger=self.tools.ledger), "ws-r1")

    def test_a_blocked_or_deferred_orchestration_record_gets_no_second_one(self):
        first = self.init()
        for state in ("blocked", "deferred"):
            self.tools.records[0]["status"] = state
            with self.subTest(state), self.assertRaises(SourceError) as caught:
                self.init()
            self.assertIn(f"{first} ({state}) is not active", str(caught.exception))
            self.assertIn(f"steer ledger update {first} --status open", str(caught.exception))
            self.assertEqual(len(self.tools.records), 1)

    def test_the_command_that_reopens_the_orchestration_record_holds_its_id_as_one_word(self):
        self.init()
        name = "ws-1;touch MARK #"
        self.tools.records[0] |= {"record": name, "status": "blocked"}
        with self.assertRaises(SourceError) as caught:
            self.init()
        self.assertEqual(shlex.split(str(caught.exception).partition("Reopen it with: ")[2]), ["steer", "ledger", "update", name, "--status", "open"])

    def test_a_closed_orchestration_record_gets_a_new_one(self):
        first = self.init()
        self.tools.records[0]["status"] = "closed"
        self.assertNotEqual(self.init(), first)
        self.assertEqual(goal.find(self.tools.ledger(self.folder.resolve())), "ws-r2")

    def test_a_folder_inside_a_repository_is_refused_with_its_root(self):
        outer = Path(self.temp.name) / "outer"
        (outer / ".git").mkdir(parents=True)
        inner = outer / "docs"
        with self.assertRaises(SourceError) as caught:
            workspace.init(inner, run=self.tools.run, ledger=self.tools.ledger)
        self.assertIn(f"inside the git repository {outer.resolve()}", str(caught.exception))
        self.assertIn(f"steer workspace init {outer.resolve()}", str(caught.exception))
        self.assertFalse(inner.exists())
        self.assertEqual(self.tools.calls, [])


class WorkspaceCommandTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tools = FakeTools()

    def command(self, *given: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["steer-it", "workspace", "init", *given]),
            mock.patch.object(workspace, "_run", self.tools.run),
            mock.patch.object(workspace.goal, "Ledger", self.tools.ledger),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    def refused(self, *given: str) -> str:
        code, out, err = self.command(*given)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertTrue(err.startswith("steer: "), err)
        return err

    def test_the_command_prints_the_record_id_alone_and_then_the_next_command(self):
        place = Path(self.temp.name).resolve() / "acme's; $(orchard)"
        code, out, err = self.command(str(place))
        self.assertEqual((code, out), (0, "ws-r1\n"))
        entered = f"cd {shlex.quote(str(place))} && "
        self.assertEqual(err, f"Next, for each Git project in this workspace:\n  {entered}steer workspace add PROJECT\nThen open the cockpit:\n  {entered}steer\n")
        self.assertEqual(shlex.split(err.splitlines()[1])[:3], ["cd", str(place), "&&"])

    def test_the_next_command_of_a_workspace_with_projects_opens_the_cockpit(self):
        place = Path(self.temp.name).resolve() / "acme"
        self.command(str(place))
        (place / resolver.FILE).write_text('version = 1\n\n[[project]]\npath = "orchard"\n')
        self.assertEqual(self.command(str(place)), (0, "ws-r1\n", f"Next, open the cockpit:\n  cd {place} && steer\n"))
        with contextlib.chdir(place):
            self.assertEqual(self.command("."), (0, "ws-r1\n", "Next, open the cockpit:\n  steer\n"))

    def test_a_shell_in_a_removed_or_closed_folder_still_gets_the_next_command(self):
        for case, spoil, told in (("removed", Path.rmdir, "ws-r1\n"), ("closed", lambda folder: folder.chmod(0), "ws-r2\n")):
            with self.subTest(case):
                place, here = Path(self.temp.name).resolve() / f"acme-{case}", Path(self.temp.name).resolve() / case
                here.mkdir()
                with contextlib.chdir(here):
                    spoil(here)
                    code, out, err = self.command(str(place))
                self.assertEqual((code, out), (0, told))
                self.assertEqual(err, f"Next, for each Git project in this workspace:\n  cd {place} && steer workspace add PROJECT\nThen open the cockpit:\n  cd {place} && steer\n")
                if here.exists():
                    here.chmod(0o700)

    def test_the_next_command_prints_no_control_character_of_a_folder_name(self):
        code, out, err = self.command(str(Path(self.temp.name) / "ac\x1b[2Jme"))
        self.assertEqual((code, out), (0, "ws-r1\n"))
        self.assertNotIn("\x1b", err)
        self.assertIn("cd FOLDER && steer workspace add PROJECT", err)

    def test_each_refusal_is_one_plain_line_with_exit_1(self):
        place = Path(self.temp.name)
        self.assertIn("--prefix 'Bad'", self.refused(str(place / "acme"), "--prefix", "Bad"))
        (place / "note").write_text("made-up")
        self.assertIn("it is a file", self.refused(str(place / "note")))
        self.command(str(place / "acme"))
        self.tools.records.append({"record": "ws-r9", "status": "open", "fields": {"title": "orchestration-record: other"}})
        self.assertIn("ws-r1 (open), ws-r9 (open)", self.refused(str(place / "acme")))
        self.assertIn("cannot make the folder", self.refused(str(place / "note" / "sub")))
        self.assertIn("cannot make the folder", self.refused("~nosuchuser-made-up/ws"))


class Add(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "acme"
        tools = FakeTools()
        workspace.init(self.root, run=tools.run, ledger=tools.ledger)
        self.file = self.root / resolver.FILE

    def repository(self, folder: Path) -> Path:
        (folder / ".git").mkdir(parents=True)
        (folder / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        (folder / "AGENTS.md").write_text("made-up rules\n")
        return folder

    def add(self, path: Path) -> tuple[int, str]:
        out = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["steer-it", "workspace", "add", str(path)]),
            mock.patch.object(workspace.Path, "cwd", return_value=self.root),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = cli.main()
        return code, out.getvalue()

    def test_add_lists_a_project_once(self):
        names = ["orchard", "fruit/pear tree", 'plüm"s']
        for name in names:
            self.repository(self.root / name)
            for _ in range(2):
                code, said = self.add(self.root / name)
                self.assertEqual(code, 0, said)
        self.assertEqual(resolver.projects(self.root), names)
        self.assertIn("already", self.add(self.root / "fruit" / ".." / "orchard")[1])
        self.assertEqual(resolver.projects(self.root), names)
        self.assertEqual([path.name for path in self.file.parent.iterdir()], [self.file.name])

    def test_add_keeps_the_text_of_the_file(self):
        self.repository(self.root / "orchard")
        self.file.write_text('version = 1 # made-up note\n[[project]]\npath = "pear"')
        self.assertEqual(self.add(self.root / "orchard")[0], 0)
        self.assertTrue(self.file.read_text().startswith('version = 1 # made-up note\n[[project]]\npath = "pear"\n'))
        self.assertEqual(resolver.projects(self.root), ["pear", "orchard"])

    def test_add_refuses_a_path_outside_or_without_a_repository(self):
        before = self.file.read_bytes()
        outside = self.repository(self.base / "meadow")
        (self.root / "link").symlink_to(outside)
        (self.root / "pond").mkdir()
        (self.root / "empty" / ".git").mkdir(parents=True)
        (self.root / "junk").mkdir()
        (self.root / "junk" / ".git").write_text("made-up")
        (self.root / "copied").mkdir()
        (self.root / "copied" / ".git").write_text("gitdir: ../.git/modules/made-up\n")
        other = self.repository(self.root / "other")
        (other / ".steer-it").mkdir()
        (other / resolver.FILE).touch()
        lane = self.root / "lane"
        lane.mkdir()
        (self.root / "orchard" / ".git" / "worktrees" / "lane").mkdir(parents=True)
        (lane / ".git").write_text(f"gitdir: {self.root}/orchard/.git/worktrees/lane\n")
        for name in ("pond", "empty", "junk", "copied", "lane"):
            (self.root / name / "AGENTS.md").write_text("made-up rules\n")
        for path, named in ((outside, outside), (self.root / "link", outside), (self.root, self.root), (self.root / "pond", self.root / "pond"), (self.root / "none", self.root / "none"), (self.root / "empty", self.root / "empty"), (self.root / "junk", self.root / "junk"), (self.root / "copied", self.root / "copied"), (other, other), (lane, self.root / "orchard")):
            with self.subTest(path=path.name):
                code, said = self.add(path)
                self.assertEqual(code, 1)
                self.assertIn(str(named), said)
                self.assertEqual(self.file.read_bytes(), before)
                self.assertFalse((path / ".claude").exists())

    def test_add_refuses_a_file_that_takes_no_new_entry(self):
        self.repository(self.root / "orchard")
        self.file.write_text('project = [{path = "pear"}]\n')
        before = self.file.read_bytes()
        self.assertEqual(self.add(self.root / "orchard")[0], 1)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertFalse((self.root / "orchard" / ".claude").exists())

    def test_add_keeps_the_mode_and_the_line_ends_and_writes_no_read_only_file(self):
        self.repository(self.root / "orchard")
        self.repository(self.root / "pear")
        self.file.write_bytes(b"version = 1\r\n")
        self.file.chmod(0o600)
        self.assertEqual(self.add(self.root / "orchard")[0], 0)
        self.assertEqual(self.file.read_bytes(), b'version = 1\r\n\r\n[[project]]\r\npath = "orchard"\r\n')
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        for blocked in (self.file, self.file.parent):
            with self.subTest(blocked=blocked.name), mock.patch.object(workspace.os, "access", side_effect=lambda path, _mode, blocked=blocked: path != blocked):
                self.assertIn("read-only", self.add(self.root / "pear")[1])
                self.assertFalse((self.root / "pear" / ".claude").exists())
        self.assertEqual(resolver.projects(self.root), ["orchard"])

    def test_adds_at_the_same_time_lose_no_project(self):
        names = [f"tree{number}" for number in range(8)]
        for name in names:
            self.repository(self.root / name)
        environment = {**os.environ, "PYTHONPATH": str(Path(workspace.__file__).parents[1])}
        running = [subprocess.Popen([sys.executable, "-B", "-m", "steer_it", "workspace", "add", name], cwd=self.root, env=environment, stdout=subprocess.DEVNULL) for name in names]
        self.assertEqual([process.wait(timeout=60) for process in running], [0] * len(names))
        self.assertEqual(sorted(resolver.projects(self.root)), names)

    def test_add_writes_the_claude_file_only_when_the_project_has_none(self):
        fresh = self.repository(self.root / "orchard")
        self.add(fresh)
        written = fresh / ".claude" / "CLAUDE.md"
        target = next(line[1:] for line in written.read_text().splitlines() if line.startswith("@"))
        self.assertEqual((written.parent / target).resolve(), fresh / "AGENTS.md")
        for place in ("CLAUDE.md", ".claude/CLAUDE.md"):
            with self.subTest(place=place):
                project = self.repository(self.root / f"pear{len(place)}")
                (project / place).parent.mkdir(exist_ok=True)
                (project / place).write_text("made-up rules\n")
                self.assertEqual(self.add(project)[0], 0)
                self.assertEqual((project / place).read_text(), "made-up rules\n")
                self.assertEqual(len([name for name in ("CLAUDE.md", ".claude/CLAUDE.md") if (project / name).exists()]), 1)

    def test_add_writes_nothing_through_a_link_that_leaves_the_project(self):
        project = self.repository(self.root / "orchard")
        (self.base / "elsewhere").mkdir()
        (project / ".claude").symlink_to(self.base / "elsewhere")
        self.assertEqual(self.add(project)[0], 1)
        self.assertEqual(list((self.base / "elsewhere").iterdir()), [])
        self.assertEqual(resolver.projects(self.root), [])


class LedgerStatusTest(unittest.TestCase):
    def listed(self, method: str, printed: str = '{"records": []}') -> list[str]:
        done = subprocess.CompletedProcess([], 0, printed, "")
        with mock.patch.object(goal.bundle.subprocess, "run", return_value=done) as ran:
            getattr(goal.Ledger(Path(".")), method)()
        argv = ran.call_args.args[0]
        return [argv[index + 1] for index, part in enumerate(argv) if part == "--status"]

    def test_active_lists_open_and_in_progress_only(self):
        self.assertEqual(self.listed("active"), ["open", "in_progress"])

    def test_unclosed_lists_every_status_but_closed(self):
        self.assertEqual(self.listed("unclosed"), ["open", "in_progress", "blocked", "deferred"])

    def test_bad_tracker_json_is_a_plain_refusal(self):
        with self.assertRaises(SourceError) as caught:
            self.listed("active", "{not json}")
        self.assertEqual(str(caught.exception), "the tracker printed JSON that STEER-IT cannot read")


class ProgramName(unittest.TestCase):
    def run_cli(self, argv: list[str]) -> tuple[int, str]:
        err = io.StringIO()
        tools = FakeTools()
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(workspace, "_run", tools.run),
            mock.patch.object(workspace.goal, "Ledger", tools.ledger),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        return code, err.getvalue()

    def test_a_refusal_names_the_program_steer(self):
        with tempfile.TemporaryDirectory() as folder:
            for typed in ("steer", "steer-it", "steerly"):
                with self.subTest(typed):
                    code, err = self.run_cli([typed, "workspace", "init", str(Path(folder) / "acme"), "--prefix", "Bad"])
                    self.assertEqual(code, 1)
                    self.assertTrue(err.startswith("steer: steer workspace init refuses --prefix 'Bad'"), err)

    def test_a_usage_line_names_the_alias_that_was_typed(self):
        for typed in ("steer", "steer-it", "steerly"):
            with self.subTest(typed):
                code, err = self.run_cli([typed, "workspace", "made-up"])
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith(f"usage: {typed} workspace "), err)


if __name__ == "__main__":
    unittest.main()
