import contextlib
import io
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, cli, herdr, keepalive, seen, state
from steer_it.session import Group, Session

NOW = 1_800_000_000
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"


def session(name, minutes, group=Group.IDLE):
    return Session(group, "claude", name, "orchard", "", NOW - minutes * 60 if minutes is not None else None, id=f"s-{name}")


class Keepalive(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name, "XDG_RUNTIME_DIR": f"{folder.name}/run"})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)
        self.sessions, self.agents, self.prompts, self.screens = [], [], [], "claude-empty-named"
        for patch in (
            mock.patch.object(keepalive.time, "time", return_value=NOW),
            mock.patch.object(claude, "read", side_effect=lambda: self.sessions),
            mock.patch.object(herdr, "agents", side_effect=lambda: self.agents),
            mock.patch.object(herdr, "screen", side_effect=lambda _pane, form: (FIXTURES / f"{self.screens}.{'txt' if form == 'text' else 'ansi'}").read_text()),
            mock.patch.object(herdr, "prompt", side_effect=lambda pane, text: self.prompts.append((pane, text))),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def add(self, name, minutes, group=Group.IDLE, mark="needed", status="idle"):
        self.sessions.append(session(name, minutes, group))
        self.agents.append({"agent": "claude", "agent_status": status, "agent_session": {"value": f"s-{name}"}, "pane_id": f"w1:{name}"})
        if mark:
            self.mark(name, mark)

    def mark(self, name, mark=None, said=None):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(state.save(said, None, None, None, None, f"s-{name}", after_reset=mark), 0)

    def ping(self, dry_run=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = keepalive.run(dry_run)
        return code, out.getvalue(), err.getvalue()

    def test_only_a_needed_idle_session_of_40_to_55_minutes_gets_the_fixed_text(self):
        for name, minutes, mark in (("early", 39, "needed"), ("pear", 40, "needed"), ("late", 56, "needed"), ("spare", 45, "close"), ("plain", 45, None)):
            self.add(name, minutes, mark=mark)
        self.add("busy", 45, Group.WORKING)
        self.add("ends", 45, Group.WORKING, mark="close")
        self.add("asks", 45, Group.WAITING)
        self.add("gone", 45, Group.STOPPED)
        self.add("unknown", None)
        code, out, err = self.ping()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.prompts, [("w1:pear", keepalive.TEXT)])
        self.assertEqual(out.splitlines(), [
            "pinged: pear",
            "past 55 minutes, the cache is likely cold: late (last prompt 56m ago)",
            "not due: early (last prompt 39m ago), busy (working), asks (waits for you), unknown (no prompt time)",
            "marked to close: spare, ends",
        ])

    def test_55_minutes_is_still_due(self):
        self.add("pear", 55)
        self.assertEqual(self.ping()[1], "pinged: pear\n")

    def test_a_dry_run_names_the_due_sessions_and_sends_nothing(self):
        self.add("pear", 45)
        self.add("early", 5)
        self.assertEqual(self.ping(dry_run=True), (0, "due for a ping: pear\nnot due: early (last prompt 5m ago)\n", ""))
        self.assertEqual(self.prompts, [])

    def test_the_newest_of_the_hook_time_and_the_idle_time_counts(self):
        for hook, idle, said in (
            (10, 45, "not due: pear (last prompt 10m ago)"),
            (300, 45, "due for a ping: pear"),
            (45, 2, "not due: pear (last prompt 2m ago)"),
            (-120, 45, "due for a ping: pear"),
            (45, float("nan"), "due for a ping: pear"),
        ):
            with self.subTest(hook=hook, idle=idle):
                self.sessions.clear()
                self.add("pear", idle)
                seen._replace(seen.path("", "claude", "s-pear"), {"id": "s-pear", "request_at": datetime.fromtimestamp(NOW - hook * 60, UTC).isoformat()})
                self.assertIn(said, self.ping(dry_run=True)[1].splitlines())

    def test_a_session_without_a_visible_name_is_named_by_its_id(self):
        self.add("pear", 45)
        self.sessions[0] = replace(self.sessions[0], name=chr(0x200B))
        self.assertEqual(self.ping(dry_run=True)[1], "due for a ping: s-pear\n")

    def test_the_command_line_marks_and_runs_dry(self):
        self.add("pear", 45, mark=None)
        out = io.StringIO()
        for words in (("state", "set", "--after-reset", "needed", "--session", "s-pear"), ("keepalive", "--dry-run")):
            with mock.patch.object(sys, "argv", ["steer-it", *words]), mock.patch.object(cli.start_steps, "refusal", return_value=""), contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(), 0)
        self.assertIn("due for a ping: pear", out.getvalue())
        self.assertEqual(self.prompts, [])

    def test_a_mark_alone_does_not_renew_the_time_of_the_last_report(self):
        with mock.patch.object(state.time, "time", return_value=NOW - 9000):
            self.mark("pear", said="working")
        self.mark("pear", "needed")
        self.assertEqual(state.reported()[("claude", "s-pear")]["at"], NOW - 9000)

    def test_the_mark_stays_when_the_session_reports_another_state_and_can_change(self):
        self.add("pear", 45)
        self.mark("pear", said="idle")
        self.assertIn("pinged: pear", self.ping()[1])
        self.mark("pear", "close")
        code, _, err = self.ping()
        self.assertEqual(code, 1)
        self.assertIn("--after-reset needed", err)

    def test_a_dialog_a_working_pane_and_a_missing_pane_get_nothing_and_are_named(self):
        self.add("pear", 45)
        self.screens = "claude-permission"
        code, out, err = self.ping()
        self.assertEqual((code, out), (1, "pinged: none\n"))
        self.assertIn("no ping sent to pear: the screen of pear shows", err)
        self.agents[0]["agent_status"] = "working"
        self.assertIn("no ping sent to pear: Herdr reports pear as working", self.ping()[2])
        self.agents.clear()
        self.assertIn("no ping sent to pear: 0 Herdr panes show", self.ping()[2])
        self.assertEqual(self.prompts, [])

    def test_one_refused_session_does_not_stop_the_next(self):
        self.add("plum", 45, status="working")
        self.add("pear", 45)
        code, out, err = self.ping()
        self.assertEqual((code, out), (1, "pinged: pear\n"))
        self.assertIn("no ping sent to plum", err)

    def test_an_unclear_prompt_says_so(self):
        self.add("pear", 45)
        with mock.patch.object(herdr, "prompt", side_effect=keepalive.SourceError("timeout")):
            code, out, err = self.ping()
        self.assertEqual((code, out), (1, "pinged: none\n"))
        self.assertIn("ping to pear typed, not confirmed", err)

    def test_a_codex_or_copilot_session_is_refused(self):
        self.add("pear", 45)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with mock.patch.dict(os.environ, {variable: "t1"}):
                code, _, err = self.ping()
            self.assertEqual(code, 1)
            self.assertIn(keepalive.NOT_IN_CODEX_OR_COPILOT, err)
        self.assertEqual(self.prompts, [])

    def test_a_wrong_mark_is_refused(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(state.save(None, None, None, None, None, "s-pear", after_reset="maybe"), 1)
        self.assertIn("is not one of needed, close", err.getvalue())


if __name__ == "__main__":
    unittest.main()
