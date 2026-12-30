import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import facts, hook, lifecycle, seat, seen

NOW = datetime(2026, 12, 16, 9, 23, 58, tzinfo=UTC)
AT = "2026-12-16T09:23:58+00:00"
ORCHESTRATOR = "Orchestrator"


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.root = self.top / "state" / "steer-it"
        self.repo = self.top / "grove" / "orchard"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "src").mkdir()
        self.transcript = self.top / "t.jsonl"
        self.transcript.write_text('{"type": "custom-title", "customTitle": "plum"}\n{"type": "agent-name", "agentName": "pear"}\n')
        (self.top / "config" / "steer-it").mkdir(parents=True)
        (self.top / "config" / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        kept = {name: value for name, value in os.environ.items() if name not in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "HERDR_ENV")}
        self.now = NOW
        self.process = (77, 4242, "claude")
        self.alive = {77: 4242}
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": str(self.top / "state"), "XDG_CONFIG_HOME": str(self.top / "config")}, clear=True),
            mock.patch.object(seen, "vendor_process", side_effect=lambda start: self.process),
            mock.patch.object(seen, "host", return_value="machine-1"),
            mock.patch.object(seen, "started", side_effect=lambda pid: self.alive.get(pid)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def event(self, name, session="s1", **fields):
        return {"hook_event_name": name, "session_id": session, "cwd": str(self.repo / "src"), "transcript_path": str(self.transcript), **fields}

    def send(self, name, session="s1", **fields):
        seen.write(self.event(name, session, **fields), lambda: self.now)
        return self.saved(session)

    def saved(self, session="s1", store="", tool="claude"):
        path = self.root / store / "seen" / f"{tool}-{session}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def common(self, **fields):
        return {
            "v": 1, "id": "s1", "platform": sys.platform, "host": "machine-1", "pid": 77, "pid_start": 4242, "vendor": "claude", "project": "orchard",
            "cwd": str(self.repo / "src"), "transcript": str(self.transcript), "name": "pear", "state_at": AT, "updated_at": AT, **fields,
        }


class Record(Case):
    def test_each_event_writes_the_fields_and_values_of_the_orch_hook(self):
        start = {"started_at": AT, "restarted_at": AT, "started_by": "startup"}
        for number, (name, extra, expected) in enumerate((
            ("SessionStart", {"source": "startup"}, {"state": "idle", **start}),
            ("UserPromptSubmit", {}, {"state": "working", "request_at": AT}),
            ("PreToolUse", {}, {"state": "working"}),
            ("PostToolUse", {}, {"state": "working", "request_at": AT}),
            ("PermissionRequest", {}, {"state": "needs-you"}),
            ("Stop", {}, {"state": "idle", "request_at": AT}),
            ("Notification", {"notification_type": "permission_prompt"}, {"state": "needs-you"}),
            ("Notification", {"notification_type": "elicitation_dialog"}, {"state": "needs-you"}),
        )):
            with self.subTest(event=name, extra=extra):
                self.assertEqual(self.send(name, f"e{number}", **extra), self.common(id=f"e{number}", **expected))

    def test_other_events_write_nothing(self):
        for name, extra in (("SubagentStop", {}), ("Notification", {"notification_type": "idle_prompt"}), (3, {})):
            self.assertIsNone(self.send(name, **extra))
        seen.write({**self.event("Stop"), "session_id": ""}, lambda: self.now)
        self.assertFalse((self.root / "seen").exists())

    def test_a_later_event_keeps_the_start_and_the_last_prompt_and_takes_a_new_title(self):
        self.send("SessionStart", source="startup")
        self.now = NOW + timedelta(minutes=1)
        self.assertEqual(self.send("UserPromptSubmit", session_title="dev")["name"], "dev")
        self.now = NOW + timedelta(minutes=2)
        found = self.send("SessionStart", source="resume")
        self.assertEqual(
            {key: found[key] for key in ("name", "state", "started_at", "restarted_at", "started_by", "request_at")},
            {"name": "dev", "state": "idle", "started_at": AT, "restarted_at": "2026-12-16T09:25:58+00:00", "started_by": "resume", "request_at": "2026-12-16T09:24:58+00:00"},
        )

    def test_a_session_id_with_other_characters_gets_a_safe_file_name(self):
        seen.write(self.event("Stop", "a/b"), lambda: self.now)
        self.assertEqual(self.saved("a_b")["id"], "a/b")

    def test_a_codex_or_copilot_session_writes_in_its_own_store(self):
        for tool, store in (("codex", facts.FROM_CODEX), ("copilot", facts.FROM_COPILOT)):
            self.process = (77, 4242, tool)
            self.send("Stop")
            self.assertEqual(self.saved(store=store, tool=tool)["vendor"], tool)
        self.assertFalse((self.root / "seen").exists())

    def test_a_session_variable_with_this_session_id_wins_over_an_outer_process(self):
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": "s1", "CLAUDE_CODE_SESSION_ID": "outer"}):
            self.send("Stop")
        found = self.saved(store=facts.FROM_COPILOT, tool="copilot")
        self.assertEqual((found["vendor"], "pid" in found), ("copilot", False))
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": "outer"}):
            self.assertEqual(self.send("Stop", "s2")["vendor"], "claude")

    def test_the_files_stay_out_of_the_session_register_of_steer_it_stop(self):
        self.send("Stop")
        with lifecycle.book() as book:
            self.assertEqual(book.reap(mock.Mock()), [])

    def test_a_parallel_event_that_lands_during_the_hook_keeps_its_values(self):
        self.transcript.write_text("")
        seen.write(self.event("Stop", "s1"), lambda: self.now)

        def meanwhile(place):
            with mock.patch.object(seen, "transcript_name", return_value=None):
                seen.write(self.event("UserPromptSubmit", session_title="dev"), lambda: self.now + timedelta(minutes=1))

        with mock.patch.object(seen, "transcript_name", side_effect=meanwhile):
            found = self.send("PreToolUse")
        self.assertEqual((found["name"], found["request_at"]), ("dev", "2026-12-16T09:24:58+00:00"))

    def test_long_names_and_sources_are_cut_and_an_old_title_far_up_is_not_read(self):
        found = self.send("SessionStart", session_title="x" * 50, source="y" * 30)
        self.assertEqual((found["name"], found["started_by"]), ("x" * 40, "y" * 20))
        title = '{"type": "custom-title", "customTitle": "plum"}\n'
        for filler, expected in ((200_000, "plum"), (300_000, None)):
            self.transcript.write_text(title + "z" * filler + "\n")
            self.assertEqual(self.send("Stop", f"f{filler}").get("name"), expected)

    def test_a_deeply_nested_title_hides_no_title_before_it_and_the_state_is_saved(self):
        title = '{"type": "custom-title", "customTitle": "plum"}\n'
        self.transcript.write_text(title + '{"type": "custom-title", "x": ' + "[" * 200_000 + "\n")
        found = self.send("Stop")
        self.assertEqual((found["name"], found["state"]), ("plum", "idle"))

    def test_without_a_vendor_process_the_session_variable_names_the_store(self):
        self.process = None
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t1", "CLAUDE_CODE_SESSION_ID": "outer"}):
            self.send("Stop")
        found = self.saved(store=facts.FROM_CODEX, tool="codex")
        self.assertEqual((found["state"], found["host"]), ("idle", "machine-1"))
        self.assertNotIn("pid", found)

    def test_a_worktree_names_the_project_of_its_main_checkout(self):
        lane = self.top / "lanes" / "plum"
        lane.mkdir(parents=True)
        (lane / ".git").write_text(f"gitdir: {self.repo / '.git' / 'worktrees' / 'plum'}\n")
        self.assertEqual(self.send("Stop", cwd=str(lane))["project"], "orchard")
        (lane / ".git").write_text(f"gitdir: {self.top / 'bare' / '.bare' / 'worktrees' / 'plum'}\n")
        self.assertEqual(self.send("Stop", cwd=str(lane))["project"], "bare")
        broken = self.top / "worktrees" / "w"
        broken.mkdir(parents=True)
        (broken / ".git").write_text("junk")
        self.assertEqual(self.send("Stop", cwd=str(broken))["project"], "w")
        (self.top / "link").symlink_to(self.repo)
        self.assertEqual(self.send("Stop", cwd=str(self.top / "link"))["project"], "link")

    def test_the_file_is_private_and_the_session_state_of_steer_it_state_stays(self):
        states = self.root / "states"
        states.mkdir(parents=True)
        (states / "claude-s1.json").write_text("{}")
        self.send("Stop")
        self.assertEqual((self.root / "seen" / "claude-s1.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual((states / "claude-s1.json").read_text(), "{}")

    def test_every_folder_that_the_hook_makes_is_private(self):
        self.process = (77, 4242, "codex")
        self.send("Stop")
        for place in (self.root, self.root / facts.FROM_CODEX, self.root / facts.FROM_CODEX / "seen"):
            self.assertEqual(place.stat().st_mode & 0o777, 0o700, place.name)

    def test_the_hook_command_writes_the_state_and_only_with_the_flag(self):
        for flags, written in (([], False), (["--state"], True)):
            done = self.command(json.dumps(self.event("UserPromptSubmit", "c1")), *flags)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
            found = [json.loads(path.read_text()) for path in self.root.rglob("seen/*-c1.json")]
            self.assertEqual([(each["state"], each["name"], each["project"]) for each in found], [("working", "pear", "orchard")] if written else [])

    def command(self, text, *flags):
        return subprocess.run([sys.executable, "-m", "steer_it", "hook", *flags], input=text, capture_output=True, text=True, timeout=30)


class Broken(Case):
    def test_broken_input_and_a_folder_that_cannot_be_written_exit_0_and_print_nothing(self):
        (self.top / "state").mkdir()
        (self.top / "state" / "steer-it").write_text("a file, not a folder")
        for text in ("", "not json", "[1, 2]", '{"hook_event_name": 3}', json.dumps(self.event("Stop"))):
            with self.subTest(text=text[:20]):
                done = subprocess.run([sys.executable, "-m", "steer_it", "hook", "--state"], input=text, capture_output=True, text=True, timeout=30)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_a_damaged_state_file_is_written_again(self):
        place = self.root / "seen"
        place.mkdir(parents=True)
        for text in ("{", "[]"):
            (place / "claude-s1.json").write_text(text)
            self.assertEqual(self.send("Stop")["state"], "idle")

    def test_a_write_that_fails_keeps_the_old_file_and_leaves_no_part(self):
        self.send("Stop")
        with mock.patch.object(seen.json, "dump", side_effect=OSError), self.assertRaises(OSError):
            seen.write(self.event("UserPromptSubmit"), lambda: self.now)
        self.assertEqual(self.saved()["state"], "idle")
        self.assertEqual([each.name for each in (self.root / "seen").iterdir()], ["claude-s1.json"])

    def test_the_old_file_stays_until_the_new_one_takes_its_place(self):
        self.send("Stop")
        with mock.patch.object(seen.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            seen.write(self.event("UserPromptSubmit"), lambda: self.now)
        self.assertEqual(self.saved()["state"], "idle")

    def test_a_state_that_fails_does_not_stop_the_permission_record(self):
        read = mock.Mock(buffer=io.BytesIO(json.dumps(self.event("PermissionRequest")).encode()))
        with mock.patch("sys.stdin", read), mock.patch.object(hook.signal, "signal"), mock.patch.object(hook.signal, "alarm"), mock.patch.object(seen, "write", side_effect=OSError), mock.patch.object(hook, "_record") as record:
            self.assertEqual(hook.run(state=True), 0)
        record.assert_called_once()


class Reserved(Case):
    def lines(self, name):
        path = self.root / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_a_second_live_orchestrator_gets_no_name_and_is_logged(self):
        self.assertEqual(self.send("SessionStart", "o1", session_title=ORCHESTRATOR)["name"], ORCHESTRATOR)
        self.assertNotIn("name", self.send("SessionStart", "o2", session_title=ORCHESTRATOR))
        self.assertEqual([entry["session"] for entry in self.lines("starts.jsonl")], ["o1"])
        self.assertEqual(
            self.lines("relay-calls.jsonl"),
            [{"accepted": False, "at": AT, "group": "session-start", "name": ORCHESTRATOR, "reason": "second Orchestrator refused", "session": "o2"}],
        )

    def test_the_name_is_free_again_when_the_process_ended(self):
        self.send("SessionStart", "o1", session_title=ORCHESTRATOR)
        self.process, self.alive = (78, 5000, "claude"), {78: 5000}
        self.assertEqual(self.send("SessionStart", "o2", session_title=ORCHESTRATOR)["name"], ORCHESTRATOR)

    def test_the_name_is_free_again_when_another_process_got_the_same_number(self):
        self.send("SessionStart", "o1", session_title=ORCHESTRATOR)
        self.process, self.alive = (77, 9000, "claude"), {77: 9000}
        self.assertEqual(self.send("SessionStart", "o2", session_title=ORCHESTRATOR)["name"], ORCHESTRATOR)

    def test_a_codex_or_copilot_session_never_gets_the_name(self):
        self.send("SessionStart", "o1", session_title=ORCHESTRATOR)
        for tool, store in (("codex", facts.FROM_CODEX), ("copilot", facts.FROM_COPILOT)):
            self.process = (79, 1, tool)
            self.send("SessionStart", "o2", session_title=ORCHESTRATOR)
            self.assertNotIn("name", self.saved("o2", store, tool))
        self.assertEqual([entry["session"] for entry in self.lines("starts.jsonl")], ["o1"])
        self.assertEqual([entry["reason"] for entry in self.lines("relay-calls.jsonl")], ["only a Claude Code session can be the Orchestrator"] * 2)

    def test_only_a_start_gives_the_name_and_no_later_title_takes_it(self):
        self.assertNotIn("name", self.send("UserPromptSubmit", "w", session_title=ORCHESTRATOR))
        self.send("SessionStart", "o1", session_title=ORCHESTRATOR)
        self.assertEqual(self.send("UserPromptSubmit", "o1", session_title="renamed")["name"], ORCHESTRATOR)

    def test_the_hook_never_gives_the_overseer_name(self):
        self.assertEqual(self.send("UserPromptSubmit", session_title="dev")["name"], "dev")
        self.assertEqual(self.send("SessionStart", session_title="overseer")["name"], "dev")

    def test_each_orchestrator_start_is_logged_also_after_a_torn_line(self):
        self.send("SessionStart", "o1", session_title=ORCHESTRATOR)
        with open(self.root / "starts.jsonl", "a") as log:
            log.write('{"at": ')
        self.now = NOW + timedelta(minutes=5)
        self.send("SessionStart", "o1", source="compact")
        lines = (self.root / "starts.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(lines[0]), json.loads(lines[-1])], [{"at": "2026-12-16T09:23:58.000000+00:00", "session": "o1"}, {"at": "2026-12-16T09:28:58.000000+00:00", "session": "o1"}])


class Process(unittest.TestCase):
    def test_the_nearest_vendor_is_found_by_process_name_or_program_name(self):
        with tempfile.TemporaryDirectory() as folder:
            shell = Path(os.path.realpath("/bin/sh"))
            for tool in ("claude", "codex", "copilot"):
                program = Path(folder) / tool
                program.write_bytes(shell.read_bytes())
                program.chmod(0o755)
                with self.subTest(tool=tool), subprocess.Popen([program, "-c", "read line"], executable=program, stdin=subprocess.PIPE) as running:
                    try:
                        self.assertEqual(self.until_named(running.pid, tool), (running.pid, seen.started(running.pid), tool))
                        self.assertEqual(seen._vendor(running.pid, "MainThread"), tool)
                        program.unlink()
                        self.assertEqual(seen._vendor(running.pid, "MainThread"), tool)
                    finally:
                        running.kill()

    def test_claude_is_found_by_its_process_name_when_the_program_has_a_version_as_name(self):
        with tempfile.TemporaryDirectory() as folder:
            program, link = Path(folder) / "2.1.348", Path(folder) / "claude"
            program.write_bytes(Path(os.path.realpath("/bin/sh")).read_bytes())
            program.chmod(0o755)
            link.symlink_to(program)
            with subprocess.Popen([link, "-c", "read line"], executable=link, stdin=subprocess.PIPE) as running:
                try:
                    self.assertEqual(self.until_named(running.pid, "claude")[2], "claude")
                finally:
                    running.kill()

    def test_a_session_that_the_background_service_starts_from_the_program_file_is_found_and_not_the_service(self):
        with tempfile.TemporaryDirectory() as folder:
            shell = Path(os.path.realpath("/bin/sh")).read_bytes()
            for holder, own in (("claude", True), ("other", False)):
                program, service = Path(folder) / holder / "versions" / "2.1.357", Path(folder) / holder / "claude"
                program.parent.mkdir(parents=True)
                for place in (program, service):
                    place.write_bytes(shell)
                    place.chmod(0o755)
                started = [service, "-c", '"$0" -c "echo \\$\\$; read line; true"; true', program]
                with self.subTest(holder=holder), subprocess.Popen(started, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as running:
                    try:
                        session = int(running.stdout.readline())
                        wanted = session if own else running.pid
                        self.assertNotEqual(session, running.pid)
                        self.assertEqual(seen.vendor_process(session), (wanted, seen.started(wanted), "claude"))
                        self.assertEqual(seat.claude_process(session), {"pid": wanted, "pid_start": seen.started(wanted)})
                    finally:
                        running.communicate("\n", timeout=10)

    def until_named(self, pid, tool):
        for _ in range(200):
            if (found := seen.vendor_process(pid)) and found[2] == tool:
                return found
            time.sleep(0.01)
        return found

    def test_the_process_of_this_test_has_a_start_time_and_an_ended_one_has_none(self):
        self.assertIsInstance(seen.started(os.getpid()), int)
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        self.assertIsNone(seen.started(ended.pid))


if __name__ == "__main__":
    unittest.main()
