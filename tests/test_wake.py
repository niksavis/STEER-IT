import io
import contextlib
import json
import os
import stat
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import claude, delivery, herdr, seat, wake

NOW = datetime(2026, 12, 10, 21, 0, tzinfo=UTC)
ME = "s-pear"
ORCH = {"pid": 10, "name": "Orchestrator", "sessionId": "0rch0000-made-up"}
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
FAKE = """#!/bin/sh
printf '%s\\n' "${0##*/} $*" >> "$CALLS"
exit "${FAKE_EXIT:-0}"
"""


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("systemd-run", "systemctl", "steer-it", "herdr"):
            path = self.bin / name
            path.write_text(FAKE)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.calls = self.root / "calls"
        workspace = self.root / "work"
        (workspace / ".basicly-local" / "overseer").mkdir(parents=True)
        (workspace / ".steer-it").mkdir()
        (workspace / ".steer-it" / "workspace.toml").write_text("")
        self.rules = workspace / ".basicly-local" / "overseer" / "rules.md"
        self.rules.write_text("---\ncadence: 2h\n---\nmade-up rules\n")
        self.workspace = workspace
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state"), "PATH": str(self.bin), "CALLS": str(self.calls), "HERDR_PANE_ID": "w1:p2", "CLAUDE_CODE_SESSION_ID": ME, "XDG_RUNTIME_DIR": str(self.root / "run")})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "HERDR_SOCKET_PATH", "FAKE_EXIT"):
            os.environ.pop(variable, None)
        self.entries = [ORCH, {"pid": 11, "name": "pear", "sessionId": ME}]
        for patch in (
            mock.patch.object(seat, "here", return_value="machine-1"),
            mock.patch.object(seat, "_now", return_value=NOW),
            mock.patch.object(claude, "_entries", side_effect=lambda: self.entries),
            mock.patch.object(wake.resolver, "workspace", side_effect=lambda _start: self.workspace),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def logged(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def held(self):
        seat._claim(ME, NOW, {})


class Sleep(Base):
    def run_sleep(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wake.sleep()
        return code, out.getvalue(), err.getvalue()

    def test_sleep_renews_for_the_cadence_plus_15_minutes_and_arms_one_wake(self):
        self.held()
        code, out, _ = self.run_sleep()
        self.assertEqual(code, 0)
        self.assertEqual(seat.read()["lease_until"], "2026-12-10T23:15:00+00:00")
        self.assertIn("Wake at 2026-12-10T23:00:00+00:00", out)
        self.assertIn("Wake armed: systemd user timer steer-it-overseer-wake", out)
        stop, run = self.logged()
        self.assertEqual(stop, "systemctl --user stop steer-it-overseer-wake.timer")
        self.assertEqual(
            run,
            f"systemd-run --user --collect --quiet --unit steer-it-overseer-wake --on-active=7200 --timer-property=AccuracySec=1s --setenv=PATH={self.bin} --setenv=XDG_STATE_HOME={self.root / 'state'} --setenv=XDG_RUNTIME_DIR={self.root / 'run'} {self.bin / 'steer-it'} overseer wake --session {ME}",
        )

    def test_nothing_is_armed_or_renewed_without_the_seat(self):
        code, _, err = self.run_sleep()
        self.assertEqual(code, 1)
        self.assertIn("holds no STEER-IT Overseer seat; sleep arms nothing", err)
        seat._claim("an0ther0", NOW, {})
        code, _, err = self.run_sleep()
        self.assertEqual(code, 1)
        self.assertEqual(seat.read()["lease_until"], "2026-12-10T21:15:00+00:00")
        self.assertEqual(self.logged(), [])

    def test_the_cadence_comes_from_the_private_folder_when_no_earlier_folder_is_there(self):
        (self.workspace / ".basicly-local").rename(self.workspace / ".steer-it-private")
        self.rules = self.workspace / ".steer-it-private" / "overseer" / "rules.md"
        self.rules.write_text("---\ncadence: 45m\n---\n")
        self.assertEqual(wake.cadence(self.workspace), timedelta(minutes=45))
        self.rules.unlink()
        self.assertEqual(wake.cadence(self.workspace), wake.CADENCE_UNSET)

    def test_a_codex_or_copilot_session_and_a_missing_cadence_are_refused(self):
        self.held()
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "x"}):
            code, _, err = self.run_sleep()
        self.assertEqual(code, 1)
        self.assertIn("does not run in a Codex or Copilot session", err)
        for text in ("no front matter", "---\ncadence: 0h\n---\n", "---\ncadence: soon\n---\n"):
            self.rules.write_text(text)
            code, _, err = self.run_sleep()
            self.assertEqual(code, 1)
            self.assertIn("has no cadence in its front matter", err)
        self.rules.unlink()
        self.assertEqual(self.run_sleep()[0], 0)
        self.assertIn("--on-active=7200", self.logged()[-1])
        self.rules.write_text("---\ncadence: 30m\n---\n")
        self.assertEqual(self.run_sleep()[0], 0)
        self.assertIn("--on-active=1800", self.logged()[-1])
        self.assertEqual(self.logged().count("systemctl --user stop steer-it-overseer-wake.timer"), 2)
        self.assertEqual(self.logged()[-2], "systemctl --user stop steer-it-overseer-wake.timer")

    def test_a_session_in_a_steer_it_tab_arms_the_wake_without_herdr(self):
        self.held()
        (self.bin / "herdr").unlink()
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": ""}), mock.patch.object(wake.own_delivery, "hosts", return_value=True) as hosts:
            code, out, _ = self.run_sleep()
        self.assertEqual(code, 0)
        self.assertIn("Wake armed", out)
        hosts.assert_called_once_with(ME)

    def test_outside_herdr_or_when_arming_fails_it_prints_the_cron_step(self):
        self.held()
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": ""}):
            code, out, _ = self.run_sleep()
        self.assertEqual(code, 0)
        self.assertIn("Nothing armed: no STEER-IT tab and no Herdr pane shows this session", out)
        self.assertIn("recurring false, prompt 'steer-it overseer: cadence tick'", out)
        self.assertEqual(self.logged(), [])
        with mock.patch.dict(os.environ, {"FAKE_EXIT": "3"}):
            code, out, _ = self.run_sleep()
        self.assertIn("Nothing armed: systemd-run exited 3", out)
        (self.bin / "systemd-run").unlink()
        self.assertIn("Nothing armed: systemd-run is not on PATH", self.run_sleep()[1])


class Wake(Base):
    def setUp(self):
        super().setUp()
        self.agents = [{"agent": "claude", "agent_status": "idle", "agent_session": {"value": ME}, "pane_id": "w1:p2"}]
        self.screens = "claude-empty-named"
        self.prompts = []
        for patch in (
            mock.patch.object(herdr, "agents", side_effect=lambda: self.agents),
            mock.patch.object(herdr, "screen", side_effect=lambda _pane, form: (FIXTURES / f"{self.screens}.{'txt' if form == 'text' else 'ansi'}").read_text()),
            mock.patch.object(herdr, "prompt", side_effect=lambda pane, text: self.prompts.append((pane, text))),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_wake(self, session=ME):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wake.wake(session)
        return code, out.getvalue() + err.getvalue()

    def test_the_tick_goes_only_to_the_pane_of_the_seat_session(self):
        self.held()
        self.assertEqual(self.run_wake(), (0, "wake sent to Herdr pane w1:p2: 'steer-it overseer: cadence tick'\n"))
        self.assertEqual(self.prompts, [("w1:p2", wake.TICK)])

    def test_no_tick_when_the_seat_moved_or_was_released(self):
        self.held()
        code, said = self.run_wake("an0ther0")
        self.assertEqual(code, 1)
        self.assertIn("no longer holds the seat", said)
        seat._end(ME, NOW, "released_at")
        code, said = self.run_wake()
        self.assertIn("no wake sent: the seat was released", said)
        self.assertEqual(self.prompts, [])

    def test_no_tick_when_the_pane_belongs_to_another_session_or_shows_a_dialog(self):
        self.held()
        self.agents[0]["agent_session"]["value"] = "s-plum"
        code, said = self.run_wake()
        self.assertEqual(code, 1)
        self.assertIn("0 Herdr panes show the session pear", said)
        self.agents[0]["agent_session"]["value"] = ME
        self.screens = "claude-permission"
        code, said = self.run_wake()
        self.assertEqual(code, 1)
        self.assertIn("may be a dialog that only the person answers", said)
        self.agents[0]["agent_status"] = "blocked"
        self.assertIn("STEER-IT delivers only to an idle pane", self.run_wake()[1])
        self.assertEqual(self.prompts, [])

    def test_no_tick_without_exactly_one_named_claude_session_for_the_seat(self):
        self.held()
        self.entries = [ORCH]
        code, said = self.run_wake()
        self.assertEqual(code, 1)
        self.assertIn("0 running Claude sessions with a name have the id of Overseer s-pear", said)
        self.assertEqual(self.prompts, [])

    def test_an_unclear_prompt_says_so(self):
        self.held()
        with mock.patch.object(herdr, "prompt", side_effect=wake.SourceError("timeout")):
            code, said = self.run_wake()
        self.assertEqual(code, 1)
        self.assertIn("wake typed, not confirmed", said)


class Name(unittest.TestCase):
    def test_a_named_session_resolves_by_its_pinned_id(self):
        with mock.patch.object(claude, "_entries", side_effect=AssertionError("no name lookup")), mock.patch.object(herdr, "agents", return_value=[{"agent": "claude", "agent_status": "idle", "agent_session": {"value": "s-x"}, "pane_id": "w1:p9"}]):
            self.assertEqual(delivery._agent("pear", "s-x")["pane_id"], "w1:p9")


if __name__ == "__main__":
    unittest.main()
