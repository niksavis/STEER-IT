import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import brief, cli, decision, hook, overload, question, report, role_holder, seat, seen, send, status
from steer_it.session import SourceError

NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
DECIDE = ("decide", *(part for flag in ("item", "repo", "action", "rule", "rule-date", "reason", "condition", "proof", "if-proof-fails") for part in (f"--{flag}", "x")))
GATED = {
    "decide": DECIDE,
    "void": ("void", "--stamp", "x", "--reason", "x"),
    "send": ("send", "--order", "--to", "plum", "--record", "ws-1", "--repo", "orchard"),
    "report": ("report", "ws-1", "--state", "done", "--summary", "x"),
    "start": ("start", "plum"),
    "up": ("up",),
}
OPEN = {
    "status": ("status",),
    "ask": ("ask", "--record", "ws-1", "--question", "x"),
    "accept": ("accept", "--record", "ws-1", "--repo", "x", "--action", "x", "--file", "-"),
}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "steer-it"
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        self.entries = [self.entry("o1", "Orchestrator"), self.entry("w1", "plum")]
        self.now = NOW
        self.ran = []
        self.overload = ""
        self.title = "orchestration-record: the work of a day"
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name, "CLAUDE_CODE_SESSION_ID": "o1"}, clear=True),
            mock.patch("sys.argv", ["/venv/bin/steer"]),
            mock.patch.object(seen, "now", side_effect=lambda: self.now),
            mock.patch.object(seen, "vendor_process", return_value=None),
            mock.patch("steer_it.claude._entries", side_effect=self.listed),
            mock.patch.object(brief.bundle.subprocess, "run", side_effect=lambda *_, **__: mock.Mock(returncode=0, stderr="", stdout=json.dumps({"fields": {"title": self.title}, "comment_log": []}))),
            mock.patch.object(status, "lines", return_value=("", [])),
            mock.patch.object(overload, "at_prompt", side_effect=lambda *_: self.overload),
            *(mock.patch.object(place, name, side_effect=lambda *_, _name=f"{place.__name__}.{name}", **__: self.ran.append(_name) or 0) for place, name in (
                (decision, "decide"), (decision, "void"), (decision, "accept"), (send, "run"), (report, "write"), (cli.control, "start"), (cli.up, "run"), (status, "run"), (question, "run"),
            )),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def entry(self, session, name, ago=60):
        return {"sessionId": session, "name": name, "pid": 1, "startedAt": int((NOW - timedelta(minutes=ago)).timestamp() * 1000)}

    def listed(self, timeout=20):
        self.waits = timeout
        if isinstance(self.entries, Exception):
            raise self.entries
        return self.entries

    def steer_it(self, *argv, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["steer", *argv]), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), code, errors.getvalue())
        return errors.getvalue()

    def brief(self, after=0, record="ws-1"):
        self.now = NOW + timedelta(minutes=after)
        self.steer_it("brief", record)

    def started(self, after=0, source="startup", session="o1", title="Orchestrator"):
        seen.write({"hook_event_name": "SessionStart", "session_id": session, "session_title": title, "source": source, "cwd": "/"}, lambda: NOW + timedelta(minutes=after))

    def refused(self, *argv):
        self.ran.clear()
        said = self.steer_it(*argv, code=1)
        self.assertEqual(self.ran, [])
        self.assertIn("steer brief", said)
        return said

    def prompt(self, session="o1", name="UserPromptSubmit", tool=None):
        event = json.dumps({"hook_event_name": name, "session_id": session, "cwd": "/"}).encode()
        output = io.StringIO()
        with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(event))), mock.patch.object(hook.signal, "signal"), contextlib.redirect_stdout(output):
            self.assertEqual(hook.run(state=True), 0)
        return output.getvalue()

    def passes(self, *argv):
        self.ran.clear()
        self.assertEqual(self.steer_it(*argv), "")
        self.assertEqual(len(self.ran), 1)


class Refused(Case):
    def test_each_command_that_decides_sends_reports_or_starts_is_refused_before_the_brief(self):
        for name, argv in GATED.items():
            with self.subTest(command=name):
                self.assertIn(f"steer {name} refuses", self.refused(*argv))
        self.started()
        for argv in GATED.values():
            self.refused(*argv)

    def test_a_new_start_after_the_brief_asks_for_it_again_and_names_the_start_and_the_record(self):
        self.started()
        self.brief(after=1)
        self.passes(*DECIDE)
        self.started(after=2, source="compact")
        said = self.refused(*DECIDE)
        self.assertIn("compact at 2026-12-16T09:02:00+00:00", said)
        self.assertIn("steer brief ws-1", said)
        self.brief(after=3)
        self.passes(*DECIDE)

    def test_a_compaction_in_the_second_of_the_brief_asks_for_it_again(self):
        self.started()
        self.brief(after=1.005)
        self.passes(*DECIDE)
        self.started(after=1.01, source="compact")
        self.assertIn("compact at 2026-12-16T09:01:00+00:00", self.refused(*DECIDE))
        self.brief(after=1.02)
        self.passes(*DECIDE)

    def test_a_resumed_session_counts_as_a_new_start_without_the_hook(self):
        self.brief()
        self.passes(*DECIDE)
        self.entries = [self.entry("o1", "Orchestrator", ago=-5)]
        self.refused(*DECIDE)

    def test_a_brief_of_another_record_or_another_session_does_not_count(self):
        self.title = "Build the shed"
        self.brief()
        self.refused(*DECIDE)
        self.title = "orchestration-record: the work of a day"
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "w1"}):
            self.brief()
        self.refused(*DECIDE)

    def test_a_brief_that_failed_does_not_count(self):
        with mock.patch.object(brief.bundle.subprocess, "run", side_effect=FileNotFoundError):
            self.steer_it("brief", "ws-1", code=1)
        self.refused(*DECIDE)

    def test_a_start_during_the_brief_asks_for_it_again(self):
        self.started()
        with mock.patch.object(status, "lines", side_effect=lambda: self.started(after=2) or ("", [])):
            self.brief(after=1)
        self.refused(*DECIDE)

    def test_a_damaged_brief_is_refused_and_a_damaged_start_time_asks_for_no_second_brief(self):
        self.started()
        self.brief(after=1)
        place = next((self.root / "briefed").glob("*.json"))
        good = place.read_text()
        for text in ("{", "[]", "{}", '{"at": 5}', '{"at": "soon"}', '{"at": "2026-12-16T09:01:00"}'):
            place.write_text(text)
            self.refused(*DECIDE)
        place.write_text(good)
        self.passes(*DECIDE)
        record = seen.path("", "claude", "o1")
        record.write_text(json.dumps({**json.loads(record.read_text()), "restarted_at": "soon"}))
        for since in ("soon", None, float("nan"), 10**30):
            self.entries[0]["startedAt"] = since
            self.passes(*DECIDE)

    def test_the_hook_record_names_the_orchestrator_when_claude_does_not_answer(self):
        self.started()
        for answer in (SourceError("no answer"), [], [self.entry("w1", "plum")], *([self.entry("o1", name)] for name in (None, "", " ", 5))):
            with self.subTest(answer=answer):
                self.entries = answer
                self.refused(*DECIDE)

    def test_the_name_that_claude_gives_is_asked_for_the_brief_whatever_the_hook_record_says(self):
        self.started(title="plum")
        self.refused(*DECIDE)
        self.entries = [self.entry("o1", "plum"), self.entry("o1", " orchestrator ")]
        self.refused(*DECIDE)


class Passed(Case):
    def test_each_command_passes_after_the_brief(self):
        self.started()
        self.brief(after=1)
        for name, argv in GATED.items():
            with self.subTest(command=name):
                self.passes(*argv)

    def test_the_other_commands_run_before_the_brief(self):
        for name, argv in OPEN.items():
            with self.subTest(command=name):
                self.passes(*argv)

    def test_another_session_or_no_session_is_not_asked_for_the_brief(self):
        for changes in ({"CLAUDE_CODE_SESSION_ID": "w1"}, {"CLAUDE_CODE_SESSION_ID": "unknown"}, {"CLAUDE_CODE_SESSION_ID": ""}, {"CODEX_THREAD_ID": "t1"}, {"COPILOT_AGENT_SESSION_ID": "t1"}):
            with self.subTest(changes=changes), mock.patch.dict(os.environ, changes):
                self.passes(*GATED["report"])

    def test_a_session_that_claude_gives_another_name_is_not_asked_for_the_brief(self):
        self.started()
        self.refused(*DECIDE)
        self.entries = [self.entry("o1", "pear")]
        self.passes(*DECIDE)

    def test_a_proven_orchestrator_with_another_name_is_asked_for_the_brief(self):
        own = [os.getpid(), seat.started(os.getpid())]
        for kept, answer in (({"id": "w1", "process": []}, None), ({"id": "", "process": own}, None), ({"id": "w1", "process": own}, SourceError("no answer"))):
            with self.subTest(kept=kept, answer=answer), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "w1"}):
                seen._replace(role_holder._place(), kept)
                self.entries = answer or [self.entry("w1", "plum") | {"pid": own[0]}]
                self.refused(*DECIDE)
                self.assertIn("Start steps not done", self.prompt("w1"))
        seen._replace(role_holder._place(), {"id": "other", "process": [1, seat.started(1)]})
        self.entries = [self.entry("w1", "plum") | {"pid": own[0]}]
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "w1"}):
            self.passes(*DECIDE)

    def test_a_damaged_file_of_the_orchestrator_stops_no_other_session(self):
        role_holder._place().parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "w1"}):
            for text in ("{", "[" * 200_000):
                with self.subTest(length=len(text)):
                    role_holder._place().write_text(text)
                    self.passes(*GATED["void"])

    def test_a_worker_goes_on_with_a_note_when_claude_does_not_answer(self):
        self.entries = SourceError("no answer")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "w1"}):
            self.assertIn("could not check", self.steer_it(*GATED["report"]))
        self.assertEqual(len(self.ran), 1)

    def test_a_brief_that_cannot_be_noted_still_prints_and_warns(self):
        with mock.patch.object(seen, "_replace", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.steer_it("brief", "ws-1"))


class Reminder(Case):
    def test_each_prompt_names_the_missing_brief_until_it_ran(self):
        self.started()
        for _ in range(2):
            said = self.prompt()
            self.assertEqual(said.count("\n"), 1)
            self.assertIn("steer brief", said)
        self.assertEqual(self.prompt(name="PreToolUse"), "")
        self.brief(after=1)
        self.assertEqual(self.prompt(), "")
        self.started(after=2, source="compact")
        self.assertIn("steer brief", self.prompt())

    def test_a_session_that_takes_the_name_after_its_start_gets_the_reminder(self):
        self.entries = [self.entry("o1", "plum")]
        self.started(title="plum")
        self.assertEqual(self.prompt(), "")
        self.entries = [self.entry("o1", "Orchestrator")]
        self.assertIn("steer brief", self.prompt())
        self.assertLessEqual(self.waits, 2)
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t1"}):
            self.assertEqual(self.prompt(), "")
        self.brief(after=1)
        self.assertEqual(self.prompt(), "")

    def test_the_reminder_names_the_program_that_runs_the_hook(self):
        self.started()
        with mock.patch("sys.argv", ["/venv/bin/steer-it"]):
            said = self.prompt()
        self.assertIn("run steer-it brief RECORD", said)
        self.assertIn("steer-it decide, report", said)

    def test_the_hook_record_gives_the_reminder_when_claude_does_not_answer(self):
        self.started()
        self.entries = SourceError("no answer")
        self.assertIn("steer brief", self.prompt())

    def test_another_session_gets_no_reminder(self):
        self.started(session="w1", title="plum")
        self.started()
        self.entries = [self.entry("o1", "pear"), self.entry("w1", "plum")]
        self.assertEqual(self.prompt(), "")
        self.assertEqual(self.prompt("w1"), "")
        self.assertEqual(self.prompt("new"), "")

    def test_the_orchestrator_alone_hears_at_each_prompt_that_the_computer_is_overloaded(self):
        self.started()
        self.started(session="w1", title="plum")
        self.overload = "Computer: load 42.0"
        self.assertEqual([line.split(":")[0].split(" ")[0] for line in self.prompt().splitlines()], ["Start", "Computer"])
        self.brief(after=1)
        for _ in range(2):
            self.assertEqual(self.prompt(), "Computer: load 42.0\n")
        self.assertEqual(self.prompt("w1"), "")
        self.assertEqual(self.prompt(name="Stop"), "")

    def test_a_reading_that_fails_keeps_the_reminder_and_never_blocks_the_prompt(self):
        self.started()
        with mock.patch.object(overload, "at_prompt", side_effect=RuntimeError("broken")):
            self.assertIn("steer brief", self.prompt())

    def test_without_the_state_flag_the_hook_prints_nothing(self):
        self.started()
        self.overload = "Computer: load 42.0"
        event = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "o1", "cwd": "/"}).encode()
        output = io.StringIO()
        with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(event))), mock.patch.object(hook.signal, "signal"), contextlib.redirect_stdout(output):
            hook.run()
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
