import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, caller, cli, engine, goal, resolver, setup, workspace
from tests import person, tool_settings
from tests.test_engine import Hosting

PLACES = ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR")
ALL_TOOLS = ("tmux", "bwrap", "claude", "codex", "copilot", "apt")
AGENTS_TEXT = "made-up rules\n"


class Replaced(BaseException):
    pass


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True

    def readline(self, *size: int) -> str:
        line = super().readline(*size)
        if line == "\x03\n":
            raise KeyboardInterrupt
        return line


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

    def run_setup(self, folder: Path | str, *answers: str, typed: bool = True, shown: bool = True, share: str = "", earlier: bool = False) -> tuple[int, str, list[Path]]:
        opened: list[Path] = []
        self.command_line: list[str] = []

        def replaced(_: str, words: list[str]) -> None:
            opened.append(Path.cwd())
            self.command_line = words
            raise Replaced

        said = Terminal() if shown else io.StringIO()
        given = (Terminal if typed else io.StringIO)("".join(f"{answer}\n" for answer in answers))
        with (
            mock.patch.object(sys, "argv", ["steer", "setup", str(folder), *(["--share", share] if share else []), *(["--earlier"] if earlier else [])]),
            mock.patch.object(sys, "stdin", given),
            mock.patch.object(os, "execv", side_effect=replaced),
            mock.patch.object(setup, "_end_other_cockpit", return_value="") as ended,
            contextlib.redirect_stdout(said),
            contextlib.redirect_stderr(said),
        ):
            try:
                code = cli.main()
            except Replaced:
                code = 0
        self.unread = given.read()
        self.ended = [call.args for call in ended.call_args_list]
        return code, said.getvalue(), opened

    def files(self, root: Path) -> dict[str, tuple[int, bytes]]:
        return {
            str(place.relative_to(root)): (place.lstat().st_mtime_ns, place.read_bytes() if place.is_file() and not place.is_symlink() else b"")
            for place in sorted(root.rglob("*"))
        }

    def repository(self, root: Path) -> None:
        subprocess.run(["git", "init", "-q", str(root)], env=self.clean(), check=True)

    def clean(self) -> dict[str, str]:
        return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}

    def orchestration_record(self, root: Path) -> str:
        return workspace.orchestration_record(goal.Ledger(root), root.name)


class SetupTest(Person):
    def test_a_folder_with_projects_becomes_a_workspace_and_the_cockpit_opens(self):
        self.project(self.code / "fig", agents=True)
        self.project(self.code / "plum")
        code, said, opened = self.run_setup(self.code, "y", "y", "", "")
        self.assertEqual((code, opened, self.unread), (0, [self.code], ""), said)
        self.assertEqual(self.ended, [(self.code,)])
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])
        self.assertTrue(self.orchestration_record(self.code))
        self.assertTrue((self.code / ".git" / "HEAD").is_file())
        written = self.code / "fig" / ".claude" / "CLAUDE.md"
        target = next(line[1:] for line in written.read_text().splitlines() if line.startswith("@"))
        self.assertEqual((written.parent / target).resolve(), self.code / "fig" / "AGENTS.md")
        self.assertFalse((self.code / "plum" / ".claude").exists())

    def test_no_settings_hook_or_config_file_of_a_tool_changes(self):
        fig, plum = self.project(self.code / "fig", agents=True), self.project(self.code / "plum")
        tool_settings.put(self.home, fig, plum)
        before = tool_settings.held(self.home, self.code, fig, plum)
        code, said, opened = self.run_setup(self.code, "y", "y", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        after = tool_settings.held(self.home, self.code, fig, plum)
        self.assertEqual(set(after) - set(before), {str(fig / ".claude" / "CLAUDE.md")})
        self.assertEqual({name: after.get(name) for name in before}, before)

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
        again = self.run_setup(self.code, "y", "", "")
        self.assertEqual((again[0], again[2]), (0, [self.code]))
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
            with mock.patch.object(goal, "Ledger", side_effect=AssertionError("the tracker ran")):
                code, said, opened = self.run_setup(start)
            self.assertEqual((code, opened, self.ended), (0, [self.code], [(self.code,)]), said)
            self.assertIn("nothing to change", said)
            self.assertNotIn("[y/N]", said)
            self.assertEqual(self.files(self.home), before)

    def test_a_workspace_without_the_rules_for_git_is_offered_them_once(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        rules = [self.code / workspace.LEDGER / name for name in (".gitattributes", ".gitignore")]
        for rule in rules:
            rule.unlink()
        code, said, _ = self.run_setup(self.code, "n")
        self.assertEqual((code, [rule.exists() for rule in rules]), (0, [False, False]), said)
        self.assertIn("join the tasks of two computers", said.partition("Write this?")[0])
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened, [rule.is_file() for rule in rules]), (0, [self.code], [True, True]), said)
        self.assertIn(f"Commit the folder {workspace.LEDGER}", said)
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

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

    def test_a_stop_at_a_later_question_leaves_the_rest_to_the_next_run(self):
        self.project(self.code / "fig", agents=True)
        code, said, opened = self.run_setup(self.code, "y", "\x03")
        self.assertEqual((code, opened), (1, []))
        self.assertIn("Run steer setup again", said)
        self.assertEqual(resolver.projects(self.code), ["fig"])
        code, said, opened = self.run_setup(self.code, "y", "\x03")
        self.assertEqual((code, opened), (1, []))
        self.assertIn(f"cd {self.code} && claude", said)
        code, said, opened = self.run_setup(self.code)
        self.assertEqual((code, opened, self.ended), (0, [self.code], [(self.code,)]), said)
        self.assertIn(f"cd {self.code} && claude", said)

    def test_an_empty_ledger_and_an_empty_git_folder_are_completed(self):
        self.project(self.code / "fig")
        (self.code / workspace.LEDGER).mkdir(parents=True)
        (self.code / ".git").mkdir()
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertTrue(self.orchestration_record(self.code))
        self.assertTrue((self.code / ".git" / "HEAD").is_file())
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def test_a_ledger_folder_without_a_tracker_file_is_completed(self):
        for name, text in ((".events.lock", ""), ("README.md", "made-up"), ("events-0001.jsonl", ""), ("events.jsonl", "{}\n"), ("notes.jsonl", "made-up")):
            with self.subTest(name):
                shutil.rmtree(self.code)
                self.project(self.code / "fig")
                (self.code / workspace.LEDGER).mkdir(parents=True)
                (self.code / workspace.LEDGER / name).write_text(text)
                code, said, opened = self.run_setup(self.code, "y", "")
                self.assertEqual((code, opened), (0, [self.code]), said)
                self.assertTrue(self.orchestration_record(self.code))
                self.assertEqual((self.code / workspace.LEDGER / name).read_text()[: len(text)], text)
                self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def tracked(self, *words: str) -> None:
        done = subprocess.run(bundle.tracker(*words), cwd=self.code, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_record_that_only_names_the_words_is_no_orchestration_record(self):
        self.project(self.code / "fig")
        self.repository(self.code)
        self.tracked("create", "--prefix", "ws", "--title", "made-up", "--description", f"about the {goal.RECORD_PREFIX} title")
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertIn(str(workspace.LEDGER), said.partition("[y/N]")[0])
        self.assertTrue(self.orchestration_record(self.code))
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def test_a_deleted_orchestration_record_is_named_and_made_again(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        first = self.orchestration_record(self.code)
        self.tracked("delete", first)
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertIn(str(workspace.LEDGER), said.partition("[y/N]")[0])
        self.assertNotIn(self.orchestration_record(self.code), ("", first))
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def test_a_closed_record_or_a_checkpoint_is_read_as_the_tracker_writes_it(self):
        ledger = self.code / workspace.LEDGER
        ledger.mkdir(parents=True)
        title = f"{goal.RECORD_PREFIX} made-up"

        def event(kind: str, seq: int, record: str = "ws-1", **payload: str) -> dict:
            return {"id": f"ev-{seq}", "kind": kind, "record": record, "seq": seq, "payload": payload}

        created, closed, reopened = event("created", 1, title=title), event("status", 3, status="closed"), event("status", 4, status="open")
        folded = {"record": "ws-1", "status": "open", "tombstoned": False, "fields": {"title": title}, "max_seq": 2}
        for lines, there in (
            ([], False),
            ([created], True),
            ([created, event("status", 2, status="open"), closed], False),
            ([created, closed, reopened], True),
            ([reopened, closed, created], True),
            ([closed, created], False),
            ([created, closed, event("created", 1, "ws-2", title=title)], True),
            ([created, event("tombstone", 2)], False),
            ([event("created", 1, title="made-up"), event("field", 2, name="title", value=title)], True),
            ([created, event("field", 2, name="title", value="made-up")], False),
            ([created, event("field", 2, name="notes", value="made-up"), event("comment", 3, text=title)], True),
            ([event("created", 1, title="made-up"), event("comment", 2, text=title)], False),
            ([folded], True),
            ([closed, folded], False),
            ([{**folded, "status": "closed"}], False),
            ([{**folded, "tombstoned": True}], False),
            ([[], 7, {"record": 7}, {"record": "ws-1"}, {"record": "ws-1", "seq": 1, "payload": "made-up"}, {**created, "seq": "1"}], False),
        ):
            for names in (("events-0001.jsonl",), ("checkpoint-0001.jsonl", "pending-main.jsonl")):
                with self.subTest(lines=lines, names=names):
                    for number, name in enumerate(names):
                        (ledger / name).write_text("no json\n" + "".join(json.dumps(line) + "\n" for line in lines[number :: len(names)]))
                    self.assertEqual(setup._has_record(ledger), there)
                    for name in names:
                        (ledger / name).unlink()

    def test_a_line_above_the_limit_is_not_kept_whole_and_the_lines_after_it_count(self):
        ledger = self.code / workspace.LEDGER
        ledger.mkdir(parents=True)
        created = {"id": "ev-1", "kind": "created", "record": "ws-1", "seq": 1, "payload": {"title": f"{goal.RECORD_PREFIX} made-up"}}
        long = json.dumps({**created, "id": "x" * 3000}) + "\n"
        with mock.patch.object(setup, "MOST_LINE", 1000):
            (ledger / "events-0001.jsonl").write_text(long)
            self.assertFalse(setup._has_record(ledger))
            (ledger / "events-0001.jsonl").write_text(long + json.dumps(created) + "\n")
            self.assertTrue(setup._has_record(ledger))

    def test_a_record_that_two_branches_wrote_is_read_in_the_order_of_the_tracker(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        first = self.orchestration_record(self.code)
        self.branch("zz")
        self.tracked("close", first, "--resolution", "cancelled", "--reason", "made-up")
        self.branch("aa")
        self.tracked("update", first, "--status", "open")
        self.assertEqual(self.orchestration_record(self.code), first)
        self.assertIn("nothing to change", self.run_setup(self.code)[1])

    def test_changes_with_the_same_number_count_in_the_order_of_their_ids(self):
        ledger = self.code / workspace.LEDGER
        ledger.mkdir(parents=True)
        created = {"id": "ev-1", "kind": "created", "record": "ws-1", "seq": 1, "payload": {"title": f"{goal.RECORD_PREFIX} made-up"}}
        for first, last in (("closed", "open"), ("open", "closed")):
            with self.subTest(last=last):
                for branch, name, status in (("aa", "ev-3", last), ("zz", "ev-2", first)):
                    change = {"id": name, "kind": "status", "record": "ws-1", "seq": 2, "payload": {"status": status}}
                    (ledger / f"events-{branch}.jsonl").write_text(f"{json.dumps(created)}\n{json.dumps(change)}\n")
                self.assertEqual(setup._has_record(ledger), last == "open")

    def test_a_title_or_an_id_that_is_no_text_is_no_orchestration_record(self):
        ledger = self.code / workspace.LEDGER
        ledger.mkdir(parents=True)
        (ledger / "events-0001.jsonl").write_text("{}\n")

        class TooDeep(list):
            def __repr__(self) -> str:
                raise RecursionError

        for name in ("id", "title"):
            with self.subTest(name):
                values = {"id": "ev-1", "title": "made-up", name: TooDeep()}
                event = {"id": values["id"], "kind": "created", "record": "ws-1", "seq": 1, "payload": {"title": values["title"]}}
                with mock.patch.object(json, "loads", return_value=event):
                    self.assertFalse(setup._has_record(ledger))

    def branch(self, name: str) -> None:
        subprocess.run(["git", "symbolic-ref", "HEAD", f"refs/heads/{name}"], cwd=self.code, env=self.clean(), check=True)

    def test_a_tracker_that_answered_counts_as_there(self):
        self.project(self.code / "fig")
        with mock.patch.object(setup, "_has_record", return_value=False):
            code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertNotIn("still missing", said)

    def test_a_disk_that_keeps_no_mode_does_not_ask_for_a_new_run(self):
        self.project(self.code / "fig")
        with mock.patch.object(Path, "chmod"), mock.patch.object(resolver.Path, "mkdir", lambda place, mode=0o777, parents=False, exist_ok=False: os.makedirs(place, 0o755, exist_ok=exist_ok)):
            code, said, opened = self.run_setup(self.code, "y", "")
            self.assertEqual((code, opened), (0, [self.code]), said)
            self.assertNotEqual((self.code / ".steer-it-private").stat().st_mode & 0o777, 0o700)
            code, said, opened = self.run_setup(self.code)
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertIn("nothing to change", said)

    def test_a_no_to_the_project_file_alone_still_gives_the_trust_step(self):
        fig = self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        (fig / "AGENTS.md").write_text(AGENTS_TEXT)
        code, said, opened = self.run_setup(self.code, "n", "")
        self.assertEqual((code, opened, self.unread), (0, [self.code], ""), said)
        self.assertIn("Press Enter to open the cockpit", said)
        self.assertFalse((fig / ".claude").exists())

    def test_the_mark_of_a_cockpit_is_new_when_the_list_is_made_again(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        mark = self.code / ".steer-it-private" / ".gitignore"
        os.utime(mark, (1, 1))
        self.project(self.code / "plum")
        self.run_setup(self.code, "y", "")
        self.assertEqual(mark.stat().st_mtime, 1)
        shutil.rmtree(self.code / ".steer-it")
        self.run_setup(self.code, "y", "")
        self.assertGreater(mark.stat().st_mtime, 1)

    def test_a_no_with_a_ledger_that_exists_changes_no_file_and_runs_no_tracker(self):
        self.project(self.code / "fig")
        workspace.init(self.code)
        shutil.rmtree(self.code / ".steer-it-private")
        before = self.files(self.home)
        with mock.patch.object(goal, "Ledger", side_effect=AssertionError("the tracker ran")):
            code, said, opened = self.run_setup(self.code, "n")
        self.assertEqual((code, opened, self.files(self.home)), (0, [], before), said)
        self.assertIn(".steer-it-private", said)

    def test_a_changed_private_folder_and_an_older_list_are_named_before_they_change(self):
        self.project(self.code / "fig")
        workspace.init(self.code)
        (self.code / ".steer-it").rename(self.code / ".steerly")
        ignore = self.code / ".steer-it-private" / ".gitignore"
        ignore.write_text("made-up\n")
        code, said, _ = self.run_setup(self.code, "y", "")
        self.assertEqual(code, 0, said)
        asked = said.partition("[y/N]")[0]
        named = {line.split()[0] for line in asked.partition("STEER-IT writes in this folder:")[2].splitlines() if line.startswith("  ")}
        self.assertEqual(named, {".steerly", ".steer-it-private", "fig"})
        self.assertEqual(ignore.read_bytes(), resolver.IGNORE_ALL)
        self.assertFalse((self.code / ".steer-it").exists())
        self.assertEqual(resolver.projects(self.code), ["fig"])

    def test_one_project_that_cannot_be_written_does_not_stop_the_others(self):
        for name in ("fig", "plum"):
            self.project(self.code / name, agents=True)
        (self.code / "fig").chmod(0o555)
        self.addCleanup((self.code / "fig").chmod, 0o755)
        code, said, opened = self.run_setup(self.code, "y", "y", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertIn("cannot write .claude/CLAUDE.md in fig", said)
        self.assertTrue((self.code / "plum" / ".claude" / "CLAUDE.md").is_file())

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
        (self.code / "broken" / ".git").mkdir(parents=True)
        (self.code / "linked").symlink_to(self.code / "fig")
        code, said, _ = self.run_setup(self.code, "y", "")
        self.assertEqual(code, 0, said)
        asked = said.partition("[y/N]")[0]
        self.assertIn("commits nothing", asked)
        self.assertIn("broken, linked, notes, to\\x1bdo", asked)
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

    def test_a_project_with_a_submodule_is_a_project_and_not_the_workspace(self):
        fig = self.project(self.code / "fig")
        self.project(self.code / "plum")
        module = fig / ".git" / "modules" / "lib"
        module.mkdir(parents=True)
        (fig / "lib").mkdir()
        (fig / "lib" / ".git").write_text("gitdir: ../.git/modules/lib\n")
        code, said, opened = self.run_setup(fig, "y", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)
        self.assertEqual(resolver.projects(self.code), ["fig", "plum"])
        self.assertEqual({entry.name for entry in fig.iterdir()}, {".git", "lib"})

    def test_a_repository_that_holds_other_projects_says_how_to_use_the_folder_above_it(self):
        self.project(self.project(self.code / "fig") / "lib")
        before = self.files(self.home)
        code, said, opened = self.run_setup(self.code / "fig", "n")
        self.assertEqual((code, opened, self.files(self.home)), (0, [], before), said)
        self.assertIn(f"run: steer setup {self.code}\n", said.partition("[y/N]")[0])
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened, resolver.projects(self.code)), (0, [self.code], ["fig"]), said)

    def test_a_folder_above_that_cannot_be_written_leaves_the_project_as_the_workspace(self):
        fig = self.project(self.code / "fig")
        self.code.chmod(0o555)
        self.addCleanup(self.code.chmod, 0o755)
        code, said, opened = self.run_setup(fig, "y", "")
        self.assertEqual((code, opened), (0, [fig]), said)
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (1, []), said)
        self.assertNotIn("[y/N]", said)

    def test_a_folder_that_holds_a_workspace_is_refused_and_the_workspace_still_works(self):
        fig = self.project(self.code / "fig")
        self.project(self.code / "plum")
        workspace.init(fig)
        before = self.files(self.home)
        for start in (self.code, self.code / "plum"):
            code, said, opened = self.run_setup(start, "y", "y", "")
            self.assertEqual((code, opened, self.files(self.home)), (1, [], before), said)
            self.assertIn(f"run steer setup {fig}", said)
        self.assertEqual(self.run_setup(fig)[::2], (0, [fig]))
        deep = self.project(self.home / "all" / "big" / "group" / "deep")
        workspace.init(deep)
        self.project(self.home / "all" / "pear")
        code, said, opened = self.run_setup(self.home / "all", "y", "y", "")
        self.assertEqual((code, opened), (1, []), said)
        self.assertIn("big/group/deep in it is a workspace of its own", said)
        self.assertEqual(self.run_setup(deep)[::2], (0, [deep]))

    def test_the_home_folder_is_known_also_when_the_variable_names_another_or_none(self):
        self.project(self.home / "fig")
        before = self.files(self.base)
        person = mock.Mock(pw_dir=str(self.home))
        for named in ("", str(self.base / "elsewhere")):
            with self.subTest(named), mock.patch.dict(os.environ, {"HOME": named}), mock.patch.object(setup.pwd, "getpwuid", return_value=person):
                code, said, opened = self.run_setup(self.home, "y", "y")
                self.assertEqual((code, opened), (1, []), said)
                self.assertIn("your home folder", said)
        with mock.patch.dict(os.environ), mock.patch.object(setup.pwd, "getpwuid", side_effect=KeyError):
            del os.environ["HOME"]
            code, said, opened = self.run_setup(self.code, "y", "y")
            self.assertEqual((code, opened), (1, []), said)
            self.assertIn("Set HOME", said)
        self.assertEqual(self.files(self.base), before)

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
        for typed, shown in ((False, False), (False, True), (True, False)):
            with self.subTest(typed=typed, shown=shown):
                code, said, opened = self.run_setup(self.code, "y", "y", "", typed=typed, shown=shown)
                self.assertEqual((code, opened), (1, []))
                self.assertIn("only a person in a terminal", said)
        self.assertEqual(self.files(self.base), before)

    def refused(self, folder: Path, told: str) -> None:
        before = self.files(self.base)
        with mock.patch.object(goal, "Ledger", side_effect=AssertionError("the tracker ran")):
            code, said, opened = self.run_setup(folder, "y", "y", "")
        self.assertEqual((code, opened), (1, []), said)
        self.assertIn(told, said)
        self.assertNotIn("[y/N]", said)
        self.assertNotIn("\x1b", said)
        self.assertNotIn("Traceback", said)
        self.assertEqual(self.files(self.base), before)

    def test_a_link_out_of_the_workspace_is_refused_before_the_first_question(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "workspace.toml").write_text(resolver.EMPTY)
        for name, target in (
            (".git", outside / "none"),
            (".basicly", outside),
            (".basicly/ledger", outside),
            (".basicly/ledger/made-up.jsonl", outside / "none"),
            (".steer-it", outside),
            (".steer-it", outside / "none"),
            (".steer-it/workspace.toml", outside / "none"),
            (".steer-it/workspace.toml", outside / "workspace.toml"),
            (".steer-it/workspace.toml.new", outside / "none"),
            (".steerly/workspace.toml", outside / "workspace.toml"),
            (".steer-it-private", outside),
            (".steer-it-private/lessons", outside),
        ):
            with self.subTest(name, target=target.name):
                shutil.rmtree(self.code)
                self.project(self.code / "fig")
                (self.code / name).parent.mkdir(parents=True, exist_ok=True)
                (self.code / name).symlink_to(target)
                self.refused(self.code, "is no Git repository" if name == ".git" else "it is a link")

    def test_a_file_in_the_place_of_a_folder_is_refused_before_the_first_question(self):
        for name in (".git", ".basicly", ".steer-it", ".steer-it-private"):
            with self.subTest(name):
                shutil.rmtree(self.code)
                self.project(self.code / "fig")
                (self.code / name).write_text("made-up")
                self.refused(self.code, "Move it away")

    def test_a_tracker_in_another_place_is_refused_and_not_asked(self):
        self.project(self.code / "fig")
        (self.code / ".basicly" / "ledger").mkdir(parents=True)
        for name in (".basicly-tracker.toml", ".basicly/.basicly-tracker.toml", ".basicly/ledger/.basicly-tracker.toml", ".basicly/ledger/redirect"):
            with self.subTest(name):
                (self.code / name).write_text("made-up")
                self.refused(self.code, f"run steer workspace init {self.code}, then")
                (self.code / name).unlink()

    def test_a_tracker_that_a_folder_above_sends_elsewhere_is_refused_and_not_asked(self):
        self.project(self.code / "fig")
        (self.home / ".basicly-tracker.toml").write_text("made-up")
        self.refused(self.code, f"{self.home / '.basicly-tracker.toml'} sends its tracker to another place")
        (self.code / workspace.LEDGER).mkdir(parents=True)
        (self.code / workspace.LEDGER / "events-0001.jsonl").write_text("{}\n")
        self.refused(self.code, f"{self.home / '.basicly-tracker.toml'} sends its tracker to another place")
        shutil.rmtree(self.code / ".basicly")
        self.repository(self.code)
        code, said, opened = self.run_setup(self.code, "y", "")
        self.assertEqual((code, opened), (0, [self.code]), said)

    def test_an_empty_git_folder_above_is_named_before_the_first_question(self):
        self.project(self.code / "fig")
        (self.home / ".git").mkdir()
        self.refused(self.code, f"it is below {self.home / '.git'}")

    def test_two_folders_for_the_same_notes_are_told_before_the_first_question(self):
        self.project(self.code / "fig")
        (self.code / ".steer-it-private" / "overseer").mkdir(parents=True)
        (self.code / ".basicly-local" / "overseer").mkdir(parents=True)
        self.refused(self.code, "both exist")

    def test_a_link_beside_the_list_is_refused_also_when_only_a_project_is_new(self):
        self.project(self.code / "fig")
        self.run_setup(self.code, "y", "")
        plum = self.project(self.code / "plum")
        link = self.code / ".steer-it" / "workspace.toml.new"
        link.symlink_to(self.base / "none")
        self.refused(self.code, "it is a link")
        link.unlink()
        (self.code / ".steer-it-private" / "mine").symlink_to(plum)
        code, said, opened = self.run_setup(self.code, "y", "", "")
        self.assertEqual((code, opened), (0, [self.code]), said)

    def test_a_pipe_or_a_huge_file_does_not_hold_the_command(self):
        self.project(self.code / "fig")
        (self.code / ".steer-it-private").mkdir()
        os.mkfifo(self.code / ".steer-it-private" / ".gitignore")
        self.refused(self.code, "neither a file nor a folder")
        shutil.rmtree(self.code / ".steer-it-private")
        (self.code / workspace.LEDGER).mkdir(parents=True)
        with open(self.code / workspace.LEDGER / "events-0001.jsonl", "wb") as file:
            file.truncate(setup.MOST_BYTES + 1)
        with mock.patch.object(Person, "files", lambda _, root: {place: place.lstat().st_mtime_ns for place in root.rglob("*")}):
            self.refused(self.code, "too large")

    def test_a_git_file_that_names_an_unprintable_project_prints_no_raw_letter(self):
        fig = self.code / "fig"
        fig.mkdir()
        (fig / ".git").write_text("gitdir: ../pl\x1b[2Jum/.git/worktrees/fig\n")
        self.refused(fig, "cannot be printed")

    def test_a_ledger_that_cannot_be_read_is_told_in_one_line(self):
        self.project(self.code / "fig")
        ledger = self.code / workspace.LEDGER
        ledger.mkdir(parents=True)
        ledger.chmod(0)
        self.addCleanup(ledger.chmod, 0o755)
        self.refused(self.code, f"steer setup cannot use {ledger}: Permission denied")

    def test_the_process_that_setup_becomes_counts_as_the_cockpit_of_a_person(self):
        self.project(self.code / "fig")
        for tmux in (True, False):
            with self.subTest(tmux=tmux):
                if not tmux:
                    (self.bin / "tmux").unlink()
                self.assertEqual(self.run_setup(self.code, *(("y", "") if tmux else ()))[2], [self.code])
                stand_in = self.base / "stand-in" / "steer_it"
                stand_in.mkdir(parents=True, exist_ok=True)
                (stand_in / "__init__.py").touch()
                (stand_in / "__main__.py").write_text("print('ready', flush=True)\ninput()\n")
                with person.terminal() as terminal, subprocess.Popen(self.command_line, stdin=terminal, stdout=subprocess.PIPE, cwd=self.code, env={**os.environ, "PYTHONPATH": str(stand_in.parent)}) as process:
                    try:
                        self.assertEqual(process.stdout.readline(), b"ready\n")
                        self.assertTrue(caller.is_cockpit(process.pid))
                    finally:
                        process.kill()

    def test_a_printed_command_keeps_a_folder_name_with_shell_letters_in_one_word(self):
        odd = self.code / "a;touch MARK #"
        odd.mkdir()
        lane = self.code / "lane"
        self.project(lane / "fig")
        (odd / ".git").mkdir()
        (lane / ".git").write_text(f"gitdir: {odd}/.git/worktrees/lane\n")
        self.project(odd / "fig")
        for folder, before in ((lane, lambda: None), (odd, lambda: ((odd / ".scripts").mkdir(), (odd / resolver.OLD_FILE).write_text("")))):
            with self.subTest(folder):
                before()
                _, said, opened = self.run_setup(folder, "y", "")
                self.assertEqual(opened, [])
                self.assertIn(f"steer workspace init {shlex.quote(str(odd))}", said)

    def test_the_cockpit_never_runs_a_module_of_the_folder_it_starts_in(self):
        ran = self.base / "ran"
        (self.code / "json").mkdir()
        (self.code / "json" / "__init__.py").write_text(f"open({str(ran)!r}, 'w').close()\n")
        for words, runs in ((("-m", "steer_it"), True), (setup.home.PROGRAM, False)):
            with self.subTest(words):
                ran.unlink(missing_ok=True)
                subprocess.run([sys.executable, "-B", *words, "--version"], cwd=self.code, env={**os.environ, "PYTHONPATH": str(Path(setup.__file__).parents[1])}, capture_output=True, check=False)
                self.assertEqual(ran.exists(), runs)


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
        resolver.make_private_folder(self.place)
        self.mark = self.place / ".steer-it-private" / ".gitignore"
        os.utime(self.mark, (1, 1))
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
        self.assertEqual(setup._end_other_cockpit(self.place), "")
        self.assertIsNone(self.hosting.cockpit())
        self.assertEqual({window.name: window.pane_pid for window in self.hosting.windows()}, pids)

    def test_a_cockpit_of_this_workspace_ends_only_when_it_started_before_the_workspace(self):
        before = self.runs_in(self.place)
        self.assertEqual(setup._end_other_cockpit(self.place), "")
        self.assertEqual(self.hosting.cockpit(), before)
        shutil.rmtree(self.place / ".steer-it-private")
        resolver.make_private_folder(self.place)
        for _ in range(2):
            self.assertEqual(setup._end_other_cockpit(self.place), "")
            self.assertIsNone(self.hosting.cockpit())

    def test_a_cockpit_of_another_workspace_ends_also_when_it_is_younger(self):
        other = (self.root / "other").resolve()
        (other / ".steer-it").mkdir(parents=True)
        (other / resolver.FILE).write_text(resolver.EMPTY)
        self.runs_in(other)
        self.assertEqual(setup._end_other_cockpit(self.place), "")
        self.assertIsNone(self.hosting.cockpit())

    def test_a_mark_with_a_time_in_the_future_ends_no_cockpit(self):
        before = self.runs_in(self.place)
        later = time.time() + 86400
        os.utime(self.mark, (later, later))
        self.assertEqual(setup._end_other_cockpit(self.place), "")
        self.assertEqual(self.hosting.cockpit(), before)

    def test_a_cockpit_that_another_terminal_shows_stays(self):
        before = self.runs_in(self.root)
        self._attach_client()
        self.assertEqual(setup._end_other_cockpit(self.place), setup.OTHER_COCKPIT)
        self.assertEqual(self.hosting.cockpit(), before)


if __name__ == "__main__":
    unittest.main()
