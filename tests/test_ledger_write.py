import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, goal, goal_set, ledger, report, session, workspace
from steer_it.session import SourceError

FAKE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STEER_IT_TEST_ARGV"], "a") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
print('{"record": "acme-1", "records": []}')
"""
VARIABLES = ("XDG_STATE_HOME", "BASICLY_TRACKER_STATE")


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.scratch, self.other, self.home, self.calls = base / "tmp", base / "other-tmp", base / "home", base / "calls"
        tool = base / "bin" / "basicly"
        tool.parent.mkdir()
        tool.write_text(FAKE)
        tool.chmod(0o755)
        kept = {name: value for name, value in os.environ.items() if name not in VARIABLES and not name.startswith("GIT_")}
        for patch in (
            mock.patch.dict(os.environ, {**kept, "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}", "STEER_IT_TEST_ARGV": str(self.calls)}, clear=True),
            mock.patch.object(session.tempfile, "gettempdir", return_value=str(self.scratch)),
            mock.patch.object(session, "TEMPORARY", str(base / "other-tmp")),
            mock.patch.object(bundle, "tracker", lambda verb, *rest: ["basicly", "tracker", verb, *rest]),
            mock.patch.object(report, "_scanner", return_value=lambda line: None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.real = self.repository(self.home / "acme")
        self.trial = self.repository(self.scratch / "acme")
        self.attached = self.repository(self.scratch / "clone")
        (self.attached / ".basicly-tracker.toml").write_text('prefix = "acme"\n')

    def repository(self, root):
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True, env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")})
        return root

    def redirect(self, root, target):
        marker = root / ".basicly" / "ledger" / "redirect"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{target}\n")

    def written(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def writes(self):
        return sum(call[1] in bundle.WRITES for call in self.written())

    def writers(self, root):
        def told():
            said = io.StringIO()
            with contextlib.chdir(root), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
                if report.write("acme-1", "working", "made-up", None) != 0:
                    raise SourceError(said.getvalue())

        return {
            "a note of decide, void, accept, send or goal": lambda: goal.Ledger(root).comment("acme-1", "made-up"),
            "report": told,
            "workspace init": lambda: workspace.init(root),
        }


class Help(unittest.TestCase):
    def test_the_help_of_a_verb_prints_its_options_and_runs_nothing(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder), mock.patch.object(bundle, "answer") as asked:
            for verb, word, option in (("list", "--help", "--query"), ("create", "-h", "--title"), ("close", "--help", "--reason")):
                said, failed = io.StringIO(), io.StringIO()
                with self.subTest(verb=verb), mock.patch("sys.argv", ["steer", "ledger", verb, word]), contextlib.redirect_stdout(said), contextlib.redirect_stderr(failed):
                    self.assertEqual((cli.main(), failed.getvalue()), (0, ""))
                    self.assertTrue(said.getvalue().startswith(f"usage: steer ledger {verb} [-h]"), said.getvalue())
                    self.assertIn(f"\n  {option} ", said.getvalue())
                    self.assertNotIn("cli.py", said.getvalue())
            self.assertEqual(asked.call_count, 0)

    def test_help_after_two_dashes_belongs_to_the_command_that_the_check_runs(self):
        with mock.patch.object(ledger, "ledger_write"), mock.patch.object(ledger, "_holder", return_value={}), mock.patch.object(bundle, "help_of") as helped, mock.patch.object(bundle, "answer", return_value={}) as asked, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ledger.run("finish", ["acme-1", "--result", "ok", "--", "tool", "--help"]), 0)
        self.assertEqual((helped.call_count, asked.call_count), (0, 1))


class Refused(Case):
    def test_a_temporary_state_folder_with_a_real_ledger_writes_nothing(self):
        for variable in VARIABLES:
            for root in (self.real, self.attached):
                for name, write in self.writers(root).items():
                    with self.subTest(variable=variable, root=root.name, writer=name), mock.patch.dict(os.environ, {variable: str(self.scratch / "state")}):
                        with self.assertRaisesRegex(SourceError, f"does not write to the ledger of {root.name}: {variable} names a temporary folder"):
                            write()
        self.assertEqual(self.written(), [])

    def test_workspace_init_changes_nothing_on_the_disk_before_it_refuses(self):
        empty = self.home / "empty"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}):
            held = self.home / "held"
            (held / ".basicly" / "ledger").mkdir(parents=True)
            for folder in (empty, self.home / "missing", held):
                with self.subTest(folder=folder.name), self.assertRaises(SourceError):
                    workspace.init(folder)
        self.assertEqual(list(empty.iterdir()), [])
        self.assertEqual([each.name for each in held.iterdir()], [".basicly"])
        self.assertFalse((self.home / "missing").exists())

    def test_a_workspace_inside_an_attached_clone_has_a_real_ledger(self):
        inner = self.attached / "inner"
        inner.mkdir()
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}), self.assertRaises(SourceError):
            goal.Ledger(inner).comment("acme-1", "made-up")
        self.assertEqual(self.written(), [])

    def test_a_scratch_repository_inside_an_attached_clone_is_no_real_ledger(self):
        inner = self.repository(self.attached / "own")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}):
            goal.Ledger(inner).comment("acme-1", "made-up")
        self.assertEqual(len(self.written()), 1)

    def test_a_redirect_to_a_real_ledger_is_refused(self):
        for target in (self.real, self.attached):
            self.redirect(self.trial, target)
            for name, write in self.writers(self.trial).items():
                with self.subTest(target=target.name, writer=name), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}), self.assertRaisesRegex(SourceError, "XDG_STATE_HOME names a temporary folder"):
                    write()
        self.assertEqual([call for call in self.written() if call[:2] != ["tracker", "list"]], [])

    def test_each_temporary_place_counts(self):
        for place in (self.scratch, self.other):
            with self.subTest(place=place.name), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(place / "state")}), self.assertRaises(SourceError):
                goal.Ledger(self.real).comment("acme-1", "made-up")
        self.assertEqual(self.written(), [])

    def test_a_link_to_a_temporary_folder_is_refused_too(self):
        link = self.home / "state"
        link.symlink_to(self.scratch)
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(link / "state")}), self.assertRaises(SourceError):
            goal.Ledger(self.real).comment("acme-1", "made-up")
        self.assertEqual(self.written(), [])

    def test_the_owner_is_not_asked_for_a_goal_that_cannot_be_written(self):
        said = io.StringIO()
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}), mock.patch.object(goal_set, "_prepare", return_value=mock.Mock(root=self.real)), mock.patch.object(goal_set, "_confirmed") as asked, contextlib.redirect_stderr(said):
            self.assertEqual(goal_set.put("orchard", "made-up", "made-up", False, False), 1)
        asked.assert_not_called()
        self.assertIn("XDG_STATE_HOME names a temporary folder", said.getvalue())


class Passed(Case):
    def test_each_writer_writes_when_both_or_neither_are_temporary(self):
        state = {"XDG_STATE_HOME": str(self.home / "state")}
        for label, changes, root in (
            ("no variable", {}, self.real),
            ("an empty variable", {"XDG_STATE_HOME": ""}, self.real),
            ("a state folder in the home", state, self.real),
            ("a temporary clone with a state folder in the home", state, self.attached),
            ("all temporary", {"XDG_STATE_HOME": str(self.scratch / "state")}, self.trial),
        ):
            for name, write in self.writers(root).items():
                with self.subTest(case=label, writer=name), mock.patch.dict(os.environ, changes):
                    before = self.writes()
                    write()
                    self.assertEqual(self.writes(), before + 1)


    def test_a_redirect_to_a_scratch_ledger_or_one_that_names_nothing_is_no_real_ledger(self):
        other = self.repository(self.scratch / "other")
        for target in (other, ""):
            self.redirect(self.trial, target)
            with self.subTest(target=target), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}):
                before = len(self.written())
                goal.Ledger(self.trial).comment("acme-1", "made-up")
                self.assertEqual(len(self.written()), before + 1)


class Reads(Case):
    def test_a_read_runs_with_either_state_folder(self):
        for state in (self.scratch / "state", self.home / "state"):
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state)}):
                self.assertEqual(goal.Ledger(self.real).active(), [])
                self.assertEqual(goal.Ledger(self.real).show("acme-1")["record"], "acme-1")
        self.assertEqual(len(self.written()), 4)

    def test_workspace_init_returns_the_record_that_exists(self):
        (self.real / ".basicly" / "ledger").mkdir(parents=True)
        tracker = mock.Mock()
        tracker.unclosed.return_value = [{"record": "acme-7", "status": "open", "fields": {"title": "orchestration-record: acme"}}]
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.scratch)}):
            self.assertEqual(workspace.init(self.real, ledger=lambda root: tracker), "acme-7")
        self.assertEqual(self.written(), [])


if __name__ == "__main__":
    unittest.main()
