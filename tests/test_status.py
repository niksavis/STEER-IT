import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

from steer_it import claude, facts, half_way, needs, seen, state, status
from steer_it.session import Group, Session

NOW = 1_800_000_000


def session(tool, group, identity, name="plum"):
    return Session(group, tool, name, "orchard", "text", NOW - 60, id=identity)


class Status(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)
        tracker = mock.patch.object(status.deferred, "lines", return_value=[])
        tracker.start()
        self.addCleanup(tracker.stop)

    def save(self, identity, the_state, variable=None, **texts):
        environment = {variable: identity} if variable else {}
        with mock.patch.dict(os.environ, environment), mock.patch("sys.stdout"):
            state.save(the_state, **{"item": "", "now": "", "next": "", "waiting": "", **texts}, session=None if variable else identity)

    def test_both_states_show_and_the_vendor_wins_when_they_differ(self):
        self.save("0a1b", "working", item="demo-51ij3", now="building")
        self.save("0c0d", "needs-you")
        sessions = [session("claude", Group.IDLE, "0a1b"), session("claude", Group.WAITING, "0c0d", name="pear")]
        lines = status.report([(one, one) for one in sessions], status.reported(), NOW).splitlines()
        self.assertIn("claude plum: vendor idle; reported working", lines[0])
        self.assertIn("(item demo-51ij3; now building)", lines[0])
        self.assertIn("differs, the vendor state wins", lines[0])
        self.assertEqual(lines[1].split("; reported needs-you")[0], "claude pear: vendor needs-you")
        self.assertNotIn("differs", lines[1])

    def test_a_session_whose_restart_stopped_half_way_names_the_command_that_goes_on(self):
        place = state.state_folder() / half_way.FOLDER / "0a1b.json"
        place.parent.mkdir(parents=True)
        place.write_text(json.dumps(half_way.note("0a1b", "red plum", "/orchard", [1, "1"]) | {"by": None}))
        with mock.patch.object(claude, "running", return_value=None):
            left = half_way.with_waiting([session("claude", Group.IDLE, "0c0d", name="pear")])
        lines = status.report([(one, one) for one in left], {}, NOW).splitlines()
        self.assertNotIn("half way", lines[0])
        self.assertIn("claude red plum: vendor needs-you; its restart stopped half way and the conversation is saved, go on in a terminal with: steer restart 'red plum'; reported nothing", lines[1])

    def test_a_session_without_a_report_and_a_report_without_a_session(self):
        self.save("gone", "idle", waiting="nothing")
        lines = status.report([(session("claude", Group.WORKING, "0a1b"),) * 2], status.reported(), NOW)
        self.assertIn("claude plum: vendor working; reported nothing", lines)
        self.assertIn("Reported by sessions that STEER-IT does not see running:\nclaude gone: reported idle", lines)

    def test_hidden_codex_and_copilot_texts_stay_hidden_and_a_forged_tool_is_ignored(self):
        self.save("t1", "working", variable="CODEX_THREAD_ID", now="secret plan")
        forged = state.folder(facts.FROM_CODEX) / "claude-0a1b.json"
        forged.write_text('{"tool": "claude", "id": "0a1b", "state": "idle", "at": 1}')
        codex = session("codex", Group.WORKING, "t1")
        hidden = Session(Group.WORKING, "codex", "", "", "", NOW - 60)
        text = status.report([(codex, hidden), (session("claude", Group.WORKING, "0a1b"),) * 2], status.reported(), NOW)
        self.assertIn("codex ?: vendor working; reported working", text)
        self.assertNotIn("secret", text)
        self.assertIn("claude plum: vendor working; reported nothing", text)

    def test_run_lists_the_sessions_of_each_tool_newest_first(self):
        self.save("0a1b", "working")
        older, newer = session("claude", Group.WORKING, "0a1b", name="old"), session("claude", Group.IDLE, "0c0d", name="new")
        newer = Session(Group.IDLE, "claude", "new", "orchard", "text", NOW, id="0c0d")
        printed = io.StringIO()
        with mock.patch.object(status.needs, "collect", return_value=([older, newer], [])), mock.patch.object(status.overload, "line", return_value="Computer: load 42.0"), contextlib.redirect_stdout(printed):
            self.assertEqual(status.run(), 0)
        lines = printed.getvalue().splitlines()
        self.assertEqual(lines[-1], "Computer: load 42.0")
        self.assertEqual(lines[0], "claude new: vendor idle; reported nothing; vendor state since 0m")
        self.assertTrue(lines[1].startswith("claude old: vendor working; reported working"))


class LastResult(Status):
    def line(self, the_state=None, **texts):
        self.save("0a1b", the_state, **texts)
        return status.report([(session("claude", Group.WORKING, "0a1b"),) * 2], status.reported(), NOW)

    def test_the_last_result_shows_as_ok_or_failed_and_stays_after_the_next_state(self):
        self.assertIn("last ok: checks green", self.line(last="checks green"))
        self.assertIn("last failed: checks red", self.line(last="checks red", failed=True))
        self.assertIn("last failed: checks red", self.line("working", now="repair"))

    def test_a_report_without_a_state_does_not_differ_from_the_vendor(self):
        text = self.line(last="checks green")
        self.assertIn("reported no state", text)
        self.assertNotIn("differs", text)

    def test_control_characters_do_not_reach_the_terminal(self):
        text = self.line(last="\x1b[31mred\x07", refusal="\x1b[2Jhook")
        self.assertTrue(text.isprintable(), repr(text))

    def test_the_age_is_that_of_the_state_and_not_of_a_later_call(self):
        with mock.patch.object(state.time, "time", return_value=NOW - 5 * 3600):
            self.line("working")
        with mock.patch.object(state.time, "time", return_value=NOW):
            self.assertIn("reported working 5h ago", self.line(last="done"))

    def test_a_refusal_shows_until_the_next_state(self):
        self.assertIn("refused: the commit hook", self.line(refusal="the commit hook"))
        self.assertNotIn("refused", self.line("working"))

    def test_the_texts_of_a_hidden_codex_session_stay_hidden(self):
        self.save("t1", "working", variable="CODEX_THREAD_ID", last="secret plan", refusal="secret hook")
        codex = session("codex", Group.WORKING, "t1")
        for pairs in ([(codex, Session(Group.WORKING, "codex", "", "", "", NOW - 60))], []):
            text = status.report(pairs, status.reported(), NOW)
            self.assertIn("reported working", text)
            self.assertNotIn("secret", text)


class LastPrompt(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        environment = mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def hook(self, tool, identity, name, ago):
        event = {"hook_event_name": name, "session_id": identity, "cwd": "/"}
        with mock.patch.object(seen, "vendor_process", return_value=(1, 1, tool)):
            seen.write(event, lambda: datetime.fromtimestamp(NOW, UTC) - timedelta(minutes=ago))

    def report(self, tool, identity):
        return status.report([(session(tool, Group.WORKING, identity),) * 2], {}, NOW, status.prompted())

    def test_the_age_of_the_last_prompt_shows_for_each_tool(self):
        for tool in ("claude", "codex", "copilot"):
            self.hook(tool, "0a1b", "UserPromptSubmit", 12)
            self.assertIn("; last prompt 12m ago", self.report(tool, "0a1b"))

    def test_without_a_prompt_or_with_a_damaged_time_no_age_shows(self):
        self.hook("claude", "0a1b", "SessionStart", 5)
        self.assertNotIn("last prompt", self.report("claude", "0a1b"))
        place = seen.path("", "claude", "0a1b")
        for value in ("soon", 5, "2026-12-16T09:00:00"):
            place.write_text(json.dumps({"id": "0a1b", "request_at": value}))
            self.assertNotIn("last prompt", self.report("claude", "0a1b"))

    def test_status_run_reads_the_hook_files(self):
        self.hook("claude", "0a1b", "UserPromptSubmit", 0)
        printed = io.StringIO()
        with mock.patch.object(status.needs, "collect", return_value=([session("claude", Group.WORKING, "0a1b")], [])), mock.patch.object(status.deferred, "lines", return_value=[]), contextlib.redirect_stdout(printed):
            self.assertEqual(status.run(), 0)
        self.assertIn("last prompt", printed.getvalue().splitlines()[0])


class BusyClaude(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name, "CLAUDE_CONFIG_DIR": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        entries = [
            {"pid": 11, "kind": "interactive", "status": "idle", "sessionId": "0a1b", "name": "Overseer", "cwd": "/w", "startedAt": 1},
            {"pid": 12, "kind": "interactive", "status": "busy", "sessionId": "0c0d", "name": "Orchestrator", "cwd": "/w", "startedAt": 2},
        ]
        for patch in (mock.patch.object(claude, "_entries", return_value=entries), mock.patch.object(claude, "_last_message", return_value="done")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_steer_it_needs_leaves_a_busy_claude_session_out(self):
        sessions, problems = needs.collect((claude,))
        self.assertEqual([(one.name, one.group) for one in sessions], [("Overseer", Group.IDLE)])
        self.assertNotIn("Orchestrator", needs.report(sessions, NOW, 160))

    def test_steer_it_status_shows_a_busy_interactive_session_as_working(self):
        sessions, _ = needs.collect((claude,), every=True)
        self.assertIn(("Orchestrator", Group.WORKING, "0c0d"), [(one.name, one.group, one.id) for one in sessions])
        text = status.report([(one, one) for one in sessions], status.reported(), NOW)
        self.assertIn("claude Orchestrator: vendor working; reported nothing", text)


class Quiet(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)

    def line(self, group, since, reported_at=None):
        states = {}
        if reported_at is not None:
            states[("claude", "0a1b")] = {"tool": "claude", "id": "0a1b", "state": "working", "at": reported_at}
        one = Session(group, "claude", "plum", "orchard", "text", since, id="0a1b")
        return status.report([(one, one)], states, NOW)

    def test_a_session_quiet_over_an_hour_is_marked_nudge(self):
        text = self.line(Group.WORKING, NOW - 2 * 3600, reported_at=NOW - 90 * 60)
        self.assertTrue(text.endswith("; vendor state since 2h; nudge, quiet 1h"), text)
        self.assertTrue(self.line(Group.IDLE, NOW - 61 * 60).endswith("reported nothing; vendor state since 1h; nudge, quiet 1h"))

    def test_a_recent_change_of_either_state_is_no_nudge(self):
        self.assertTrue(self.line(Group.WORKING, NOW - 2 * 3600, reported_at=NOW - 5 * 60).endswith("; vendor state since 2h"))
        self.assertTrue(self.line(Group.IDLE, NOW - 59 * 60).endswith("; vendor state since 59m"))

    def test_a_session_that_waits_for_you_or_stopped_is_no_nudge(self):
        self.assertNotIn("nudge", self.line(Group.WAITING, NOW - 3 * 3600))
        self.assertNotIn("nudge", self.line(Group.STOPPED, NOW - 3 * 3600))


if __name__ == "__main__":
    unittest.main()
