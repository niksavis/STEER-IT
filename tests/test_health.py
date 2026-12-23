import contextlib
import io
import json
import os
import re
import shutil
import signal
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, consent, health, hook, needs, processes, seen, start_values, turn_end
from steer_it.session import Group, Kind, Session

TICKS = os.sysconf("SC_CLK_TCK")
IDENTITY = "0a1b2c3d-0000-4000-8000-000000000001"
WRITTEN = "the text of the conversation"


class Machine(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config"), "XDG_STATE_HOME": str(self.root / "state"), "CLAUDE_CONFIG_DIR": str(self.root / "claude")}))
        self.enterContext(mock.patch.object(processes, "PROCESSES", self.proc))
        self.enterContext(mock.patch.object(health.time, "sleep", self.passes))
        self.now = time.time()
        self.spends = {}
        consent.save(True)

    def passes(self, seconds):
        for pid, ticks in self.spends.items():
            self.process(pid, ticks=ticks)

    def process(self, pid, parent=1, name="node", state="S", ticks=0, waited=0, mb=100):
        place = self.proc / str(pid)
        place.mkdir(exist_ok=True)
        fields = [state, str(parent), *["0"] * 9, str(ticks), "0", str(waited), "0", *["0"] * 4, "77", "0"]
        (place / "stat").write_text(f"{pid} ({name}) {' '.join(fields)}\n")
        (place / "smaps_rollup").write_text(f"Rss: 9 kB\nPss: {mb * 1000 * 1000 // 1024} kB\n")

    def session(self, group=Group.IDLE, name="plum", pid=50, tool="claude", since=None, identity=IDENTITY):
        return Session(group, tool, name, "work", "", self.now - 3600 if since is None else since, id=identity, pid=pid)

    def wrote(self, *records, minutes_ago=0.0):
        place = self.root / "claude" / "projects" / "work" / f"{IDENTITY}.jsonl"
        place.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(self.now - minutes_ago * 60, UTC).isoformat()
        with place.open("a") as lines:
            lines.writelines(json.dumps({"timestamp": stamp, **record}) + "\n" for record in records)

    def ended(self, minutes_ago, pid=50):
        with mock.patch.object(seen, "vendor_process", return_value=(pid, 77, "claude")), mock.patch.object(turn_end.time, "time", return_value=self.now - minutes_ago * 60):
            self.hears("Stop")

    def hears(self, name):
        event = json.dumps({"hook_event_name": name, "session_id": IDENTITY, "cwd": str(self.root), "prompt": WRITTEN}).encode()
        with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(event))), mock.patch.object(seen, "vendor_process", return_value=(50, 77, "claude")) if name != "Stop" else contextlib.nullcontext(), mock.patch.object(signal, "signal"):
            self.assertEqual(hook.run(state=True), 0)

    def said(self, *sessions, every=False, as_json=False):
        told = io.StringIO()
        with mock.patch.object(needs, "collect", return_value=(list(sessions), [])), contextlib.redirect_stdout(told):
            self.assertEqual(health.run(every, as_json), 0)
        return told.getvalue()


def answer(tokens=1000, **more):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": WRITTEN}], "usage": {"input_tokens": 2, "cache_read_input_tokens": tokens - 12, "cache_creation_input_tokens": 0, "output_tokens": 10, "speed": "x"}}, **more}


def calls(identity):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": identity, "name": "Bash", "input": {}}]}}


def result(identity):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": identity, "content": WRITTEN}]}}


class Healthy(Machine):
    def test_sessions_below_each_limit_are_one_line(self):
        self.process(50)
        self.wrote(answer())
        self.ended(11)
        self.assertEqual(self.said(self.session()), "Each running session that STEER-IT found (1) is below each limit.\n")

    def test_a_program_of_a_hidden_session_is_not_named(self):
        self.process(50)
        self.process(51, parent=50, name="secret-tool", mb=2000)
        for as_json in (False, True):
            said = self.said(self.session(tool="codex", name="secret-name"), as_json=as_json)
            self.assertIn("Look at one of its programs, which holds 2.0 GB", said)
            for private in ("secret-tool", "51", "secret-name"):
                self.assertNotIn(private, said)

    def test_a_restart_that_stopped_half_way_is_no_running_session(self):
        lost = replace(self.session(Group.WAITING, pid=None), resume_with="steer restart plum")
        self.assertEqual(self.said(lost), self.said())

    def test_what_it_could_not_measure_is_never_called_fine(self):
        self.process(50)
        consent.save(False)
        said = self.said(self.session())
        self.assertIn("No running session that STEER-IT found (1) is over a limit in what it could measure.", said)
        self.assertIn("Not known: context of claude plum: STEER-IT may not read the session files; to allow it: steer activity on.", said)
        self.assertIn("Not known: processor of claude plum: no end of a turn was seen by steer hook --state in this process.", said)

    def test_without_a_process_list_all_of_it_is_not_known(self):
        self.wrote(answer())
        said = self.said(self.session())
        for what in ("memory", "processor", "hang"):
            self.assertIn(f"Not known: {what} of claude plum: STEER-IT reads processes only on Linux.", said)

    def test_no_text_of_a_conversation_is_shown(self):
        self.process(50)
        self.wrote(answer(400_000))
        for as_json in (False, True):
            self.assertNotIn(WRITTEN, self.said(self.session(), every=True, as_json=as_json))


class Context(Machine):
    def started(self, *given, **about):
        place = self.root / "claude" / "sessions" / "50.json"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps({"pid": 50, "sessionId": IDENTITY, "cwd": str(self.root), "procStart": "77", **about}))
        self.enterContext(mock.patch.object(start_values, "words", return_value=list(given)))

    def test_a_long_context_is_named_with_its_next_step(self):
        self.process(50)
        self.started("--autocompact", "300k")
        self.wrote(answer(200_001))
        self.assertIn("claude plum: context 200,001 tokens (limit 200,000). Type /compact in it when its step is done.\n", self.said(self.session()))

    def test_a_long_context_without_an_autocompact_size_names_the_command_that_gives_one(self):
        self.process(50)
        self.started("--model", "opus")
        self.wrote(answer(200_001))
        self.assertIn("Type /compact in it when its step is done. It has no autocompact size; to give it one: steer move plum.\n", self.said(self.session()))

    def test_a_background_session_without_an_autocompact_size_says_that_no_command_gives_one(self):
        self.process(50)
        self.started(jobId="abcd1234")
        job = self.root / "claude" / "jobs" / "abcd1234"
        job.mkdir(parents=True)
        (job / "state.json").write_text(json.dumps({"respawnFlags": ["--model", "opus"]}))
        self.wrote(answer(200_001))
        self.assertIn("It has no autocompact size, and a restart in the background cannot give it one.\n", self.said(self.session()))

    def test_a_window_that_was_in_the_background_is_not_sent_to_a_move_that_always_refuses(self):
        self.process(50)
        self.started("--model", "opus")
        job = self.root / "claude" / "jobs" / "abcd1234"
        job.mkdir(parents=True)
        (job / "state.json").write_text(json.dumps({"sessionId": IDENTITY}))
        self.wrote(answer(200_001))
        said = self.said(self.session())
        self.assertIn("It has no autocompact size; to see the command that gives it one: steer restart plum.\n", said)
        self.assertNotIn("steer move", said)

    def test_an_autocompact_size_that_cannot_be_read_is_not_known(self):
        self.process(50)
        self.wrote(answer(200_001))
        self.assertIn("Not known: autocompact size of claude plum: STEER-IT cannot read the options of its start.", self.said(self.session()))

    def test_the_size_after_a_compaction_counts_and_a_subagent_does_not(self):
        self.process(50)
        self.wrote(answer(300_000), {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 300_000, "postTokens": 35_000}}, answer(900_000, isSidechain=True))
        self.assertIn("claude plum: context 35,000 tokens", self.said(self.session(), every=True))

    def test_a_text_in_place_of_a_number_gives_no_size_and_is_not_shown(self):
        self.process(50)
        for name in claude.CONTEXT:
            with self.subTest(name):
                damaged = answer(300_000)
                damaged["message"]["usage"][name] = WRITTEN
                self.wrote(answer(250_000), damaged)
                self.assertIsNone(claude.context(IDENTITY))
                for as_json in (False, True):
                    said = self.said(self.session(), every=True, as_json=as_json)
                    self.assertNotIn(WRITTEN, said)
                    self.assertNotIn("250", said)
        with self.subTest("postTokens"):
            self.wrote(answer(250_000), {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"postTokens": WRITTEN}})
            self.assertIsNone(claude.context(IDENTITY))
            self.assertNotIn(WRITTEN, self.said(self.session(), every=True))

    def test_a_codex_session_says_that_its_context_is_not_read(self):
        self.process(50)
        said = self.said(self.session(tool="codex"))
        self.assertIn("Not known: context of codex ?: STEER-IT reads it only for Claude Code.", said)
        self.assertNotIn("plum", said)


class Memory(Machine):
    def test_the_programs_of_a_session_count_and_the_largest_is_named(self):
        self.process(50, mb=600)
        self.process(51, parent=50, name="serve (dev)", mb=100)
        self.process(52, parent=51, name="tests", mb=900)
        self.process(60, mb=5000)
        self.assertIn("claude plum: memory 1.6 GB with its programs (limit 1.5 GB). Look at tests (process 52), which holds 0.9 GB.\n", self.said(self.session()))

    def test_a_large_session_itself_needs_a_restart(self):
        self.process(50, mb=1600)
        self.assertIn("memory 1.6 GB with its programs (limit 1.5 GB). It needs a restart when its step is done: steer restart plum.", self.said(self.session()))

    def test_a_process_of_two_sessions_is_named_as_shared(self):
        self.process(50, mb=1600)
        said = self.said(self.session(), self.session(name="pear", identity="other"))
        self.assertEqual(said.count("memory 1.6 GB with its programs, one process of 2 sessions (limit 1.5 GB)"), 2)


class Processor(Machine):
    def test_an_idle_session_that_uses_a_core_is_named(self):
        self.process(50, ticks=1200 * TICKS)
        self.ended(20)
        self.process(51, parent=50, name="loop", ticks=600 * TICKS)
        self.assertIn("claude plum: idle, but it used 50% of a core on average since its last turn ended 20m ago (limit 25%). Look at loop (process 51): it, or a program of it that ended, used the most.", self.said(self.session()))

    def test_after_a_program_ended_no_other_one_is_blamed(self):
        self.process(50)
        self.process(51, parent=50, name="build", ticks=1200 * TICKS)
        self.ended(20)
        shutil.rmtree(self.proc / "51")
        self.process(50, waited=1200 * TICKS)
        self.process(52, parent=50, name="loop", ticks=600 * TICKS)
        said = self.said(self.session())
        self.assertIn("it used 50% of a core on average", said)
        self.assertIn("Look at its programs. STEER-IT cannot say which one used the most, because one of them ended.", said)

    def test_the_hook_that_wrote_the_count_and_ended_hides_no_program(self):
        self.process(50, ticks=300 * TICKS)
        self.process(60, parent=50, name="sh", ticks=1)
        self.process(61, parent=60, name="steer", ticks=TICKS // 5)
        self.ended(20)
        for pid in ("60", "61"):
            shutil.rmtree(self.proc / pid)
        self.process(50, ticks=300 * TICKS, waited=1 + TICKS // 5)
        self.process(51, parent=50, name="loop", ticks=600 * TICKS)
        self.assertIn("Look at loop (process 51): it, or a program of it that ended, used the most.", self.said(self.session()))

    def test_a_damaged_count_is_not_known_and_stops_nothing(self):
        self.process(50)
        self.ended(20)
        place = next((self.root / "state").rglob("turn-ends/*"))
        place.write_text(json.dumps(json.loads(place.read_text()) | {"ticks": {"x": [1, 1]}}))
        self.assertIn("Not known: processor of claude plum: no end of a turn was seen", self.said(self.session()))

    def test_a_codex_helper_that_may_run_in_the_process_is_said(self):
        self.process(50, mb=1600)
        helper = replace(self.session(Group.WORKING, tool="codex", name="pear", pid=None, identity="other"), kind=Kind.STARTED)
        said = self.said(self.session(tool="codex"), helper)
        self.assertIn("with its programs, and a helper session may run in it (limit 1.5 GB)", said)
        self.assertRegex(said, "Not known: processor of codex .*: a helper session may run in its process.")

    def test_a_session_that_is_not_idle_or_shares_its_process_is_not_known(self):
        self.process(50)
        self.ended(20)
        self.process(50, ticks=1200 * TICKS)
        for sessions, reason in (
            ([self.session(Group.WAITING)], "it waits for an answer, and STEER-IT counts only after the end of a turn"),
            ([self.session(Group.UNKNOWN)], "its tool does not say if it works, or since when"),
            ([self.session(), self.session(Group.WORKING, name="pear", since=self.now, identity="other")], "it shares one process with other sessions"),
        ):
            with self.subTest(reason):
                said = self.said(*sessions)
                self.assertIn(f"Not known: processor of claude plum: {reason}.", said)
                self.assertNotIn("of a core", said)
                self.assertNotIn("below each limit", said)

    def test_a_short_idle_time_and_a_working_session_are_not_judged(self):
        self.process(50)
        self.ended(5)
        self.process(50, ticks=600 * TICKS)
        said = self.said(self.session())
        self.assertNotIn("of a core", said)
        self.assertIn("Not known: processor of claude plum: too early to say, its last turn ended a short time ago.", said)
        self.process(50)
        self.ended(20)
        self.process(50, ticks=600 * TICKS)
        self.assertNotIn("of a core", self.said(self.session(Group.WORKING, since=self.now)))

    def test_a_turn_that_ended_without_a_stop_is_not_judged(self):
        self.process(50)
        self.ended(20)
        self.hears("UserPromptSubmit")
        self.process(50, ticks=600 * TICKS)
        self.assertIn("Not known: processor of claude plum", self.said(self.session()))

    def test_a_count_of_another_process_is_not_used(self):
        self.process(49)
        self.ended(20, pid=49)
        self.process(50, ticks=600 * TICKS)
        self.assertIn("Not known: processor of claude plum", self.said(self.session()))

    def test_a_count_that_fails_does_not_stop_the_other_hook_steps(self):
        self.process(50)
        with mock.patch.object(turn_end, "at_event", side_effect=OSError("no room")) as failed:
            self.hears("Stop")
        failed.assert_called_once()
        self.assertEqual(seen.read(seen.path("", "claude", IDENTITY))["state"], "idle")


class Hang(Machine):
    def working(self):
        return self.session(Group.WORKING)

    def test_a_silent_session_without_a_tool_and_without_work_may_hang(self):
        self.process(50, ticks=40)
        self.wrote(calls("a"), result("a"), minutes_ago=15)
        self.assertIn("claude plum: may hang: it works, but it wrote nothing for 15 minutes, waits for no tool and uses no processor time.", self.said(self.working()))

    def test_a_running_tool_a_new_entry_and_processor_time_are_no_hang(self):
        self.process(50, ticks=40)
        self.wrote(calls("a"), minutes_ago=15)
        said = self.said(self.working(), every=True)
        self.assertNotIn("may hang", said)
        self.assertIn("waits for a tool, last entry 15 minutes ago", said)
        self.wrote(result("a"), minutes_ago=15)
        self.spends = {50: 90}
        said = json.loads(self.said(self.working(), as_json=True))["sessions"][0]
        self.assertEqual((said["over"], said["values"]["busy_minutes"], "silent_minutes" in said["values"]), ([], 15, False))
        self.spends = {}
        self.wrote(answer(), minutes_ago=1)
        self.assertNotIn("may hang", self.said(self.working()))

    def test_a_session_that_ends_during_the_measurement_is_not_called_silent(self):
        self.process(50, ticks=40)
        self.wrote(calls("a"), result("a"), minutes_ago=15)
        with mock.patch.object(health.time, "sleep", side_effect=lambda _: shutil.rmtree(self.proc / "50")):
            said = self.said(self.working(), every=True)
        self.assertIn("Not known: hang of claude plum: its process ended while STEER-IT measured.", said)
        self.assertNotIn("last entry", said)

    def test_a_suspended_process_is_named(self):
        self.process(50, state="T")
        for kind, step in ((Kind.WINDOW, "In its terminal, type fg."), (Kind.BACKGROUND, "Let it go on: kill -CONT 50.")):
            self.assertIn(f"claude plum: its process is suspended, so it does nothing. {step}", self.said(replace(self.working(), kind=kind)))

    def test_without_a_state_or_its_time_a_hang_is_not_known(self):
        self.process(50)
        for session in (self.session(Group.UNKNOWN), Session(Group.WORKING, "claude", "plum", "work", "", None, id=IDENTITY, pid=50)):
            with self.subTest(session.group):
                self.assertIn("Not known: hang of claude plum: its tool does not say if it works, or since when.", self.said(session))

    def test_without_the_session_file_a_hang_is_not_known(self):
        self.process(50)
        self.assertIn("Not known: hang of claude plum: its session file shows no time.", self.said(self.working()))


class Limits(Machine):
    def config(self, text):
        consent.config_path().write_text(text)

    def test_a_person_can_change_a_limit(self):
        self.process(50, mb=600)
        self.config("read_sessions = true\n[health]\nmemory_gb = 0.5\n")
        self.assertIn("memory 0.6 GB with its programs (limit 0.5 GB)", self.said(self.session()))
        self.assertEqual(json.loads(self.said(self.session(), as_json=True))["limits"]["memory_gb"], 0.5)

    def test_a_wrong_limit_is_refused_by_name(self):
        for text, reason in (("[health]\nmemory = 1\n", "has no limit 'memory'"), ("[health]\nmemory_gb = 0\n", "needs a number above 0"), ("[health]\nmemory_gb = true\n", "needs a number above 0"), ("health = 1\n", "must be a table"), ("[health\n", "cannot read")):
            with self.subTest(text):
                self.config(text)
                told = io.StringIO()
                with contextlib.redirect_stderr(told):
                    self.assertEqual(health.run(), 1)
                self.assertRegex(told.getvalue(), f"^steer: .*{re.escape(reason)}")


if __name__ == "__main__":
    unittest.main()
