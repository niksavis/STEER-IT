import contextlib
import fcntl
import io
import itertools
import json
import os
import pty
import re
import select
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, cockpit, control, copilot, goal_yes, herdr, needs, own_prompt, passkeys, person_answer, person_box, person_give, privacy, role, scene, team, tracker, up, verifier, wall, watch, webauthn
from steer_it.facts import HOW_TO_ADD, LEAD, NOTICE, TO_THE_PERSON
from steer_it.hook import summary
from steer_it.privacy import HIDDEN
from steer_it.session import Group, Session, SourceError
from tests import person
from tests.test_engine import wait_until

SOURCE = Path(__file__).parents[1] / "src"
BOARD_TASK = "orchard-7  Water the trees"
BOARD_READ = (b"", BOARD_TASK)
COLOR = re.compile(r"\x1b\[[0-9;]*m")
OVERSEER_KEYS = b"\x12\t\t\t\t\x1b[C"
ORCHESTRATOR_KEYS = b"\x12\t\t\t\t\x1b[D"
RECORD_KEYS = b"\x12\t\t\t"


def drawn(sessions, notes, now, columns, rows, about=lambda one: {}, prompts_of=lambda one: [], keys=()):
    view = cockpit.View()
    view.update(sessions, cockpit.identities(sessions), lambda one: one.folder, about, prompts_of)
    for key in keys:
        view.press(key, now)
    return [line.text for line in scene.draw(view, notes, now, columns, rows, cockpit.key_lines(team.keys(view), columns, 1)).lines]


def opened(pid):
    with contextlib.suppress(FileNotFoundError, PermissionError):
        return {entry.resolve() for entry in Path(f"/proc/{pid}/fd").iterdir()}
    return set()


def setting(name):
    return "--settings=" + json.dumps({"env": {"BASICLY_TRACKER_SESSION": name}})


def without_hooks(line):
    before, option, rest = line.partition("--settings=")
    if not option:
        return line
    settings, end = json.JSONDecoder().raw_decode(rest)
    hooks = json.dumps(settings.pop("hooks"))
    missing = [command for command in ("hook --state", "mail wait") if command not in hooks]
    return f"{before}{option}{json.dumps(settings)}{rest[end:]} {missing}"


REQUEST = json.dumps(
    {"session_id": "plum", "tool_name": "Bash", "tool_input": {"command": "water trees --password hunter2"}}
).encode()

WHAT_TO_DO = "open the session to see why, no reason given"


class NeedsCommand(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.stand_in = subprocess.Popen(["/bin/sleep", "600"], env={})
        self.addCleanup(self.stand_in.wait, 10)
        self.addCleanup(self.stand_in.kill)
        (self.root / "bin").mkdir()
        (self.root / "sessions").mkdir()
        (self.root / "projects" / "orchard").mkdir(parents=True)
        memory = tempfile.TemporaryDirectory(dir="/dev/shm")
        self.addCleanup(memory.cleanup)
        self.runtime = Path(memory.name)
        desk = tempfile.TemporaryDirectory()
        self.addCleanup(desk.cleanup)
        self.desk = Path(desk.name)
        (self.root / ".config" / "steer-it").mkdir(parents=True)
        (self.root / ".config" / "steer-it" / "config.toml").write_text("read_sessions = true\nread_answers = true\n")

    def fake_claude(self, output, code=0):
        (self.root / "output").write_text(output)
        program = self.root / "bin" / "claude"
        program.write_text(f'#!/bin/sh\n/bin/cat "{self.root}/output"\nexit {code}\n')
        program.chmod(0o755)

    def waiting_since(self, pid, session_id, seconds_ago):
        saved = {"sessionId": session_id, "statusUpdatedAt": (time.time() - seconds_ago) * 1000}
        (self.root / "sessions" / f"{pid}.json").write_text(json.dumps(saved))

    def last_message(self, session_id, text):
        records = [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
            {"type": "mode"},
        ]
        path = self.root / "projects" / "orchard" / f"{session_id}.jsonl"
        path.write_text("\n".join(json.dumps(record) for record in records))

    def needs(self, changes=None, flags=(), cwd=None, **streams):
        return subprocess.run(
            [sys.executable, "-B", "-m", "steer_it", "needs", *flags],
            **(streams or {"capture_output": True}),
            text=True,
            cwd=cwd or self.root,
            env=self.environment(**(changes or {})),
        )

    def environment(self, **changes):
        return {
            "PATH": str(self.root / "bin"),
            "PYTHONPATH": f"{SOURCE}{os.pathsep}{Path(__file__).with_name('bundle_fake')}",
            "CLAUDE_CONFIG_DIR": str(self.root),
            "HOME": str(self.root),
            "XDG_RUNTIME_DIR": str(self.runtime),
            **changes,
        }

    def test_a_damaged_time_or_file_of_claude_leaves_the_session_in_the_list_without_a_time(self):
        good = json.dumps({"pid": self.stand_in.pid, "sessionId": "plum", "statusUpdatedAt": 0})
        for name, text in {
            "a number that no clock has": good.replace(": 0}", f": {10**400}}}"),
            "a year after 9999": good.replace(": 0}", ": 1e300}"),
            "a time before 1970": good.replace(": 0}", ": -1e300}"),
            "no number": good.replace(": 0}", ": NaN}"),
            "deep nesting": "[" * 200_000,
        }.items():
            for status in ("waiting", "idle", "busy"):
                with self.subTest(name, status=status):
                    self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status=status, sessionId="plum")]))
                    (self.root / "sessions" / f"{self.stand_in.pid}.json").write_text(text)
                    with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root), "PATH": str(self.root / "bin"), "XDG_CONFIG_HOME": str(self.root / ".config"), "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.runtime)}):
                        self.assertEqual([(one.name, one.since) for one in claude.read()], [("fig", None)])
                        self.assertIsNone((claude.running("plum") or {}).get("statusUpdatedAt"))

    def test_a_damaged_list_of_claude_is_told_and_a_damaged_start_time_is_left_out(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root), "PATH": str(self.root / "bin"), "XDG_CONFIG_HOME": str(self.root / ".config"), "XDG_STATE_HOME": str(self.root / "state")}):
            for started in (10**400, 10**300):
                self.fake_claude(json.dumps([{"id": "fig-1", "name": "fig", "state": "blocked", "cwd": "/", "startedAt": started}]))
                self.assertEqual([(one.name, one.since) for one in claude.read()], [("fig", None)])
            self.fake_claude("[" * 200_000)
            with self.assertRaisesRegex(SourceError, "did not print a list of sessions"):
                claude.read()

    def claude_status(self, status):
        saved = {"pid": self.stand_in.pid, "sessionId": "plum", "status": status, "statusUpdatedAt": time.time() * 1000}
        path = self.root / "sessions" / "new"
        path.write_text(json.dumps(saved))
        path.rename(self.root / "sessions" / f"{self.stand_in.pid}.json")

    def hook(self, **changes):
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "steer_it", "hook"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self.environment(**changes),
        )
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    def open_request(self, status="waiting"):
        self.claude_status(status)
        process = self.hook()
        process.stdin.write(REQUEST)
        process.stdin.close()
        process.stdin = None
        deadline = time.monotonic() + 5
        while not any(path.stat().st_size for path in self.records()):
            self.assertLess(time.monotonic(), deadline, "the hook recorded nothing")
            time.sleep(0.05)
        return process

    def records(self):
        return list(self.runtime.rglob("*.json"))

    def assert_no_decision(self, process, data=None):
        output, _ = process.communicate(data, timeout=10)
        self.assertEqual((process.returncode, output, self.records()), (0, b"", []))

    def needs_in_terminal(self, **changes):
        reader, terminal = pty.openpty()
        self.addCleanup(os.close, reader)
        self.needs(changes, stdout=terminal, stderr=subprocess.DEVNULL)
        os.close(terminal)
        output = b""
        while True:
            try:
                chunk = os.read(reader, 65536)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        return [" ".join(line.split()) for line in output.decode().splitlines()]

    def test_groups_sessions_newest_first(self):
        stopped = {"id": "0a1b", "name": "quince", "cwd": "/work/orchard", "state": "blocked"}
        stopped["startedAt"] = int((time.time() - 40 * 86400) * 1000)
        self.fake_claude(
            json.dumps(
                [
                    session(1, "apple", status="waiting", waitingFor="permission prompt"),
                    session(2, "pear", status="waiting", waitingFor="input needed"),
                    session(3, "plum", status="busy", state="blocked"),
                    session(4, "fig", status="busy"),
                    session(5, "lime", status="idle"),
                    session(6, "kiwi", status="idle"),
                    stopped,
                ]
            )
        )
        self.waiting_since(1, "id-1", 7300)
        self.waiting_since(2, "id-2", 130)
        self.waiting_since(3, "another-session", 10)
        self.waiting_since(5, "id-5", 7300)
        self.waiting_since(6, "id-6", 130)
        self.last_message("id-5", "The tree is pruned.\n\n1. Answer `go` to water it.\n")
        result = self.needs()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [" ".join(line.split()) for line in result.stdout.splitlines()],
            [
                "ASKS YOU",
                "2m claude pear orchard input needed",
                "2h claude apple orchard permission prompt",
                "? claude plum orchard open the session to see why, no reason given",
                "",
                "IDLE: the last line of its last message",
                "2m claude kiwi orchard",
                "2h claude lime orchard Answer go to water it.",
                "",
                "NO LONGER RUNS: age since its start, and how to open or remove it",
                "40d claude quince orchard claude attach 0a1b or claude rm 0a1b",
            ],
        )

    def codex_session(self, thread, *events, **start):
        (self.root / ".codex" / "thread-writer-locks").mkdir(parents=True, exist_ok=True)
        (self.root / ".codex" / "sessions").mkdir(exist_ok=True)
        records = [{"type": "session_meta", "payload": {"cwd": "/work/orchard", **start}}]
        records += [{"type": "event_msg", "timestamp": ago(130), "payload": event} for event in events]
        path = self.root / ".codex" / "sessions" / f"rollout-2030-{thread}.jsonl"
        path.write_text("\n".join(json.dumps(record) for record in records))
        lock = (self.root / ".codex" / "thread-writer-locks" / f"{thread}.lock").open("w")
        self.addCleanup(lock.close)
        return lock

    def copilot_session(self, name, pid, *events):
        folder = self.root / ".copilot" / "session-state" / name
        folder.mkdir(parents=True)
        (folder / f"inuse.{pid}.lock").write_text(str(pid))
        (folder / "workspace.yaml").write_text(f"id: 1\nname: {name}\ncwd: /work/orchard\n")
        records = [{"type": kind, "timestamp": ago(130), "data": data} for kind, data in events]
        (folder / "events.jsonl").write_text("\n".join(json.dumps(record) for record in records))

    def test_codex_sessions_that_hold_their_lock_also_a_session_that_another_one_started(self):
        self.fake_claude("[]")
        started = {"type": "task_started"}
        done = {"type": "task_complete", "last_agent_message": "Pruned.\n\nAnswer go."}
        for thread, events, start in (
            ("fig", [started], {}),
            ("kiwi", [started, done], {}),
            ("lime", [], {}),
            ("seed", [started], {"thread_source": "subagent"}),
        ):
            fcntl.flock(self.codex_session(thread, *events, **start), fcntl.LOCK_EX)
        self.codex_session("closed", started, done)
        (self.root / ".codex" / "session_index.jsonl").write_text('{"id": "kiwi", "thread_name": "green"}')
        listed = self.needs_in_terminal()
        self.assertIn("2m codex seed orchard", listed)
        listed.remove("2m codex seed orchard")
        self.assertEqual(
            listed,
            [
                "No session is known to wait for you.",
                "",
                "WORKS, OR WAITS FOR YOU: the tool does not say which",
                "2m codex fig orchard",
                "",
                "IDLE: the last line of its last message",
                "2m codex green orchard Answer go.",
                "? codex lime orchard",
            ],
        )

    def test_needs_json_tells_the_kind_and_the_parent_and_hides_the_parent_outside_a_terminal(self):
        self.fake_claude("[]")
        started = {"type": "task_started"}
        fcntl.flock(self.codex_session("lead", started), fcntl.LOCK_EX)
        fcntl.flock(self.codex_session("seed", started, thread_source="subagent", parent_thread_id="lead"), fcntl.LOCK_EX)
        (self.root / ".codex" / "session_index.jsonl").write_text('{"id": "lead", "thread_name": "green"}')
        reader, terminal = pty.openpty()
        self.addCleanup(os.close, reader)
        self.needs(flags=["--json"], stdout=terminal, stderr=subprocess.DEVNULL)
        os.close(terminal)
        output = b""
        while chunk := self.read_or_end(reader):
            output += chunk
        rows = {row["id"]: row for row in json.loads(output)["sessions"]}
        self.assertEqual((rows["seed"]["kind"], rows["seed"]["parent"]), ("started", "green"))
        self.assertIsNone(rows["lead"]["parent"])
        piped = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(sorted((row["kind"] == "started", row["parent"]) for row in piped), [(False, None), (True, None)])

    def read_or_end(self, reader):
        try:
            return os.read(reader, 65536)
        except OSError:
            return b""

    def test_copilot_sessions_whose_process_runs(self):
        self.fake_claude("[]")
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "copilot"], stdin=subprocess.PIPE)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        asked = ("permission.requested", {"requestId": "1"})
        answered = ("permission.completed", {"requestId": "1"})
        message = ("assistant.message", {"content": "Pruned.\n\nAnswer go."})
        turn = ("assistant.turn_start", {})
        self.copilot_session("apple", process.pid, turn, message, asked)
        self.copilot_session("fig", process.pid, turn, asked, answered)
        self.copilot_session("kiwi", process.pid, turn, message, ("assistant.turn_end", {}), ("hook.end", {}))
        self.copilot_session("closed", 4194305, turn, asked)
        self.assertEqual(
            self.needs_in_terminal(),
            [
                "ASKS YOU",
                "2m copilot apple orchard permission prompt",
                "",
                "WORKS, OR WAITS FOR YOU: the tool does not say which",
                "2m copilot fig orchard",
                "",
                "IDLE: the last line of its last message",
                "2m copilot kiwi orchard Answer go.",
            ],
        )

    def test_herdr_tells_which_codex_and_copilot_sessions_wait(self):
        self.fake_claude("[]")
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "copilot"], stdin=subprocess.PIPE)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        for thread in ("fig", "lime"):
            fcntl.flock(self.codex_session(thread, {"type": "task_started"}), fcntl.LOCK_EX)
        lock = self.codex_session("pear", {"type": "task_started"})
        holder = subprocess.Popen(
            [sys.executable, "-c", "import fcntl, time; fcntl.flock(0, fcntl.LOCK_EX); print(flush=True); time.sleep(60)", "--no-daemon"],
            stdin=lock,
            stdout=subprocess.PIPE,
            env={"HERDR_TAB_ID": "w1:t4"},
        )
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        holder.stdout.readline()
        self.copilot_session("apple", process.pid, ("assistant.turn_start", {}))
        state = self.root / ".local" / "state" / "steer-it"
        state.mkdir(parents=True)
        (state / "tabs.jsonl").write_text(
            '{"id": "w1:t2", "name": "apple", "tool": "copilot"}\n{"id": "w1:t4", "name": "green", "tool": "codex"}\n'
            '{"id": "w1:t1", "name": "old", "tool": "codex"}\n'
        )
        tabs = [{"tab_id": "w1:t1", "label": "new"}, {"tab_id": "w1:t2", "label": "apple"}, {"tab_id": "w1:t4", "label": "green"}]
        agents = [
            {"agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "pane_id": "w1:p1", "agent_session": {"value": "fig"}},
            {"agent": "codex", "agent_status": "working", "tab_id": "w1:t3", "pane_id": "w1:p3", "agent_session": {"value": "lime"}},
            {"agent": "copilot", "agent_status": "blocked", "tab_id": "w1:t2", "pane_id": "w1:p2"},
            {"agent": "codex", "agent_status": "blocked", "tab_id": "w1:t4", "pane_id": "w1:p4"},
        ]
        told = lambda pid, name: json.dumps({"result": {"process_info": {"foreground_processes": [{"pid": pid, "name": name}]}}})
        programs = f"case \"$4\" in w1:p2) echo '{told(process.pid, 'copilot')}'; exit;; w1:p4) echo '{told(holder.pid, 'codex')}'; exit;; esac"
        program = self.root / "bin" / "herdr"
        named = []

        def states(answer, **changes):
            program.write_text(f"#!/bin/sh\necho called >> '{self.root}/herdr'\n{programs}\necho '{answer}'\n")
            program.chmod(0o755)
            rows = json.loads(self.needs(changes, flags=["--json"]).stdout)["sessions"]
            named.append(sorted((row["name"], row["tab"]) for row in rows))
            return sorted((row["tool"], row["state"]) for row in rows)

        unknown = [("codex", "unknown")] * 3 + [("copilot", "unknown")]
        self.assertEqual(states("{}"), unknown)
        self.assertFalse((self.root / "herdr").exists())
        self.assertEqual(states("broken", HERDR_ENV="1"), unknown)
        self.assertEqual(
            states(json.dumps({"result": {"agents": agents, "tabs": tabs}}), HERDR_ENV="1"),
            [("codex", "waiting"), ("codex", "waiting"), ("codex", "working"), ("copilot", "waiting")],
        )
        self.assertEqual(named[0], [("", "")] * 4)
        self.assertEqual(named[-1], [("", ""), ("", ""), ("apple", "w1:t2"), ("green", "w1:t4")])

    def test_codex_and_copilot_text_is_hidden_outside_a_terminal(self):
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        fcntl.flock(self.codex_session("secret-thread", {"type": "task_complete", "last_agent_message": "secret"}), fcntl.LOCK_EX)
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "copilot"], stdin=subprocess.PIPE)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        self.copilot_session("secret-name", process.pid, ("permission.requested", {"requestId": "1"}))
        output = self.needs().stdout
        self.assertEqual(
            [" ".join(line.split()) for line in output.splitlines()],
            [
                "ASKS YOU",
                "2m copilot",
                "",
                "IDLE: the last line of its last message",
                "2m codex",
                "? claude lime orchard",
                "",
                HIDDEN,
            ],
        )
        self.assertNotIn("secret", output)

    def test_json_through_a_pipe_keeps_the_privacy_rules(self):
        missing = self.needs(flags=["--json"])
        self.assertEqual((missing.returncode, missing.stderr), (1, ""))
        self.assertEqual((json.loads(missing.stdout)["sessions"], len(json.loads(missing.stdout)["problems"])), ([], 3))
        self.open_request()
        waiting = session(self.stand_in.pid, "a\x1bb", status="waiting", waitingFor="permission prompt") | {"sessionId": "plum"}
        stopped = {"id": "0a1b", "name": "quince", "cwd": "/work/orchard", "state": "blocked"}
        self.fake_claude(json.dumps([stopped, waiting]))
        fcntl.flock(self.codex_session("secret-thread", {"type": "task_complete", "last_agent_message": "secret"}), fcntl.LOCK_EX)
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "copilot"], stdin=subprocess.PIPE)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        self.copilot_session("secret-name", process.pid, ("permission.requested", {"requestId": "1"}))
        result = self.needs(flags=["--json"])
        self.assertNotIn("secret", result.stdout)
        self.assertNotIn("water", result.stdout)
        shown = json.loads(result.stdout)
        self.assertEqual((result.returncode, shown["version"], len(shown["notes"])), (0, 1, 2))
        self.assertEqual(
            [[row[key] for key in ("state", "tool", "id", "name", "folder", "text")] for row in shown["sessions"]],
            [
                ["waiting", "claude", "plum", "a b", "orchard", "permission prompt"],
                ["waiting", "copilot", "", "", "", ""],
                ["idle", "codex", "", "", "", ""],
                ["stopped", "claude", "0a1b", "quince", "orchard", "claude attach 0a1b  or  claude rm 0a1b"],
            ],
        )
        self.assertEqual([row["since"] is None for row in shown["sessions"]], [False, False, False, True])

    def test_needs_json_marks_a_stopped_session_needs_resume(self):
        stopped = {"id": "0a1b", "name": "quince", "cwd": "/work/orchard", "state": "blocked"}
        self.fake_claude(json.dumps([stopped]))
        rows = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(
            [[row.get(key, "missing") for key in ("name", "state", "resume", "resume_with")] for row in rows],
            [["quince", "stopped", "needs resume", "claude attach 0a1b"]],
        )

    def test_needs_json_names_an_answer_that_no_session_confirmed(self):
        plum, state = str(uuid.UUID(int=7)), self.root / ".local" / "state"
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), {**session(2, "plum", status="idle"), "sessionId": plum}]))
        self.assertEqual([row["answers_not_confirmed"] for row in self.rows()], [None, None])
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state), **dict.fromkeys(goal_yes.MARKERS, "")}):
            task = person_box.add(f"claude-{plum}", person_box.Task(person_box.DO, "Water the secret trees"))
            answer = person_give.give(task, person_answer.DONE, own=(os.getpid(), 1))
            self.assertEqual(self.not_confirmed(), [[{"task": task.number, "answered_at": answer.at, "can_be_read": False}]])
            mark = own_prompt.new_mark()
            person_give.begin_own(task, answer, mark, "x")
            self.assertEqual(self.not_confirmed(), [[{"task": task.number, "answered_at": answer.at, "can_be_read": False}]])
            person_give.leaves(task, answer)
            wait_until(answer.is_ready, "the end of the time to take it back")
            self.assertEqual(self.not_confirmed(), [[{"task": task.number, "answered_at": answer.at, "can_be_read": True}]])
            self.assertNotIn("secret", self.needs(flags=["--json"]).stdout)
            self.assertIsNotNone(person_answer.receipt(task, "I have it"))
            self.assertEqual(self.not_confirmed(), [])

    def rows(self):
        return json.loads(self.needs(flags=["--json"]).stdout)["sessions"]

    def not_confirmed(self):
        return [found for row in self.rows() if (found := row["answers_not_confirmed"])]

    def ended_claude(self, *entries):
        self.fake_claude("[]")
        (self.root / "all").write_text(json.dumps([{"cwd": "/work/orchard", "kind": "background", **entry} for entry in entries]))
        program = self.root / "bin" / "claude"
        program.write_text(f'#!/bin/sh\ncase "$*" in\n"agents --json --all") /bin/cat "{self.root}/all" ;;\n*) /bin/cat "{self.root}/output" ;;\nesac\n')
        program.chmod(0o755)

    def test_needs_json_shows_needs_resume_for_an_idle_session_whose_process_ended(self):
        self.report_item("id-5", "orchard-12")
        self.ended_claude({"id": "0a1b", "sessionId": "id-5", "name": "fig", "state": "done"})
        rows = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(
            [[row[key] for key in ("name", "state", "resume", "resume_with", "task", "pid")] for row in rows],
            [["fig", "stopped", "needs resume", "claude attach 0a1b", "orchard-12", None]],
        )
        self.assertIn("claude attach 0a1b", self.needs().stdout)

    def test_needs_json_leaves_out_an_ended_session_that_a_person_stopped_or_that_saved_no_task(self):
        self.report_item("id-5", "orchard-12")
        self.report_item("id-6", "")
        self.report_item("id-8", "orchard-13")
        self.fake_claude(json.dumps([session(5, "fig", status="idle", kind="background", id="0a1b")]))
        command = [sys.executable, "-B", "-m", "steer_it", "stop", "fig"]
        stopped = person.in_a_terminal(*command, cwd=self.root, env=self.environment())
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.ended_claude(
            {"id": "0a1b", "sessionId": "id-5", "name": "fig", "state": "done"},
            {"id": "0f4a", "sessionId": "id-8", "name": "plum", "state": "stopped"},
            {"id": "0c2d", "sessionId": "id-6", "name": "lime", "state": "done"},
            {"id": "0e3f", "sessionId": "id-7", "name": "pear", "state": "done"},
        )
        self.assertEqual(json.loads(self.needs(flags=["--json"]).stdout)["sessions"], [])

    def test_needs_json_gives_a_running_session_its_pid_and_a_stopped_one_none(self):
        stopped = {"id": "0a1b", "name": "quince", "cwd": "/work/orchard", "state": "blocked"}
        self.fake_claude(json.dumps([session(41, "lime", status="idle"), stopped]))
        rows = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(sorted((row["name"], row.get("pid", "missing")) for row in rows), [("lime", 41), ("quince", None)])

    def test_needs_json_gives_no_resume_to_a_running_session(self):
        self.fake_claude(json.dumps([
            session(1, "lime", status="idle"),
            session(2, "pear", status="busy"),
            session(3, "plum", status="waiting", waitingFor="permission prompt"),
        ]))
        rows = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(sorted((row["name"], row.get("resume", "missing"), row.get("resume_with", "missing")) for row in rows), [
            ("lime", None, None), ("pear", None, None), ("plum", None, None),
        ])

    def test_needs_json_gives_a_stopped_session_its_task(self):
        workspace = self.board_workspace()
        held = [{"id": "orchard-7", "project": "orchard", "title": "Water the trees", "status": "in_progress", "ready": True, "holder": {"session": "0c2d"}}]
        (workspace / "orchard" / "held.json").write_text(json.dumps({"records": held}))
        states = self.root / ".local" / "state" / "steer-it" / "states"
        told = {"tool": "claude", "id": "0a1b", "state": "working", "item": "orchard-12", "now": "", "next": "", "waiting": "", "at": 1}
        (states / "claude-0a1b.json").write_text(json.dumps(told))
        self.fake_claude(json.dumps([
            {"id": "0a1b", "name": "quince", "cwd": "/work/orchard", "state": "blocked"},
            {"id": "0c2d", "name": "fig", "cwd": "/work/orchard", "state": "blocked"},
        ]))
        rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
        self.assertEqual(sorted((row["name"], row["state"], row["task"]) for row in rows), [
            ("fig", "stopped", "orchard-7"), ("quince", "stopped", "orchard-12"),
        ])

    def test_test_3_check_of_the_docs_runs_the_restart_check_script(self):
        lines = [line for line in (SOURCE.parent / "docs" / "version-1.md").read_text().splitlines() if "Check: `steer-it needs --json > before.json" in line]
        found = {tuple(re.findall(r"`([^`]*)`", line.split("Check: ", 1)[1])[:2]) for line in lines}
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(found), 1)
        first, second = found.pop()
        self.assertEqual(first, "steer-it needs --json > before.json && steer-it server stop")
        self.assertTrue(second.endswith("python3 scripts/restart_check.py before.json after.json"))
        self.assertTrue((SOURCE.parent / "scripts" / "restart_check.py").is_file())

    def test_needs_json_reports_role_goal_task_state_waits(self):
        day = datetime.now(UTC).date().isoformat()
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".git").mkdir()
        (workspace / ".steer-it" / "workspace.toml").write_text("")
        listed = {"records": [{"record": "dev-1", "status": "open", "fields": {"title": "orchestration-record: today"}}]}
        (self.root / "list.json").write_text(json.dumps(listed))
        goal = {"id": "dev-1#ev-1", "text": f"[goal {day} orchard]\nGoal: keep the orchard green\nProof: true"}
        (self.root / "show.json").write_text(json.dumps({"record": "dev-1", "comment_log": [goal]}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(f'#!/bin/sh\ncase "$2" in\nlist) /bin/cat "{self.root}/list.json" ;;\nshow) /bin/cat "{self.root}/show.json" ;;\nesac\n')
        basicly.chmod(0o755)
        states = self.root / ".local" / "state" / "steer-it" / "states"
        states.mkdir(parents=True)
        told = {"tool": "claude", "id": f"id-{self.stand_in.pid}", "state": "needs-you", "item": "orchard-12", "now": "", "next": "", "waiting": "", "at": 1}
        (states / f"claude-id-{self.stand_in.pid}.json").write_text(json.dumps(told))
        waiting = session(self.stand_in.pid, "Orchestrator", status="waiting", waitingFor="permission prompt")
        self.fake_claude(json.dumps([waiting, session(1, "lime", status="idle")]))
        result = self.needs(flags=["--json"], capture_output=True, cwd=workspace)
        keys = ("name", "role", "goal", "task", "state", "waits")
        rows = json.loads(result.stdout)["sessions"]
        self.assertEqual(
            [[row.get(key, "missing") for key in keys] for row in rows],
            [
                ["Orchestrator", "orchestrator", "keep the orchard green", "orchard-12", "waiting", True],
                ["lime", None, "keep the orchard green", None, "idle", False],
            ],
        )
        self.assertEqual(result.returncode, 0)

    def test_needs_json_gives_the_orchestrator_the_orchestration_record_as_task(self):
        workspace = self.claims()
        record = lambda name: {"record": name, "status": "in_progress", "fields": {"title": "orchestration-record: today"}}
        (self.root / "show.json").write_text(json.dumps({"record": "dev-1", "comment_log": []}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(
            f'#!/bin/sh\ncase "$*" in\n'
            f'*--all-projects*) /bin/cat "{self.root}/claims.json" ;;\n'
            f'*show*) /bin/cat "{self.root}/show.json" ;;\n'
            f'*list*) /bin/cat "{self.root}/list.json" ;;\n'
            "esac\n"
        )
        self.report_item("id-3", "orchard-12")
        self.fake_claude(json.dumps([session(4, "Orchestrator", status="idle"), session(5, "Overseer", status="idle"), session(3, "kiwi", status="idle")]))
        for listed, expected in (([record("dev-1")], "dev-1"), ([], None), ([record("dev-1"), record("dev-2")], None)):
            with self.subTest(listed=len(listed)):
                (self.root / "list.json").write_text(json.dumps({"records": listed}))
                rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)
                tasks = {row["name"]: row["task"] for row in rows["sessions"]}
                self.assertEqual(tasks, {"Orchestrator": expected, "Overseer": None, "kiwi": "orchard-12"})
                said = [note for note in rows["notes"] if "could not read the goals of today" in note]
                self.assertEqual(len(said), 0 if expected else 1, rows["notes"])
        self.report_item("id-4", "dev-9")
        (self.root / "list.json").write_text(json.dumps({"records": [record("dev-1")]}))
        rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
        self.assertEqual({row["name"]: row["task"] for row in rows}["Orchestrator"], "dev-9")

    def test_needs_json_reports_role_worker_for_a_project_session(self):
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        names = ["Orchestrator", "orchard", "orchard-fix", "codex-orchard-fix", "dev", "orchardx", "lime"]
        self.fake_claude(json.dumps([session(number, name, status="idle") for number, name in enumerate(names, start=1)]))
        result = self.needs(flags=["--json"], capture_output=True, cwd=workspace)
        rows = json.loads(result.stdout)["sessions"]
        self.assertEqual(
            {row["name"]: row["role"] for row in rows},
            {"Orchestrator": "orchestrator", "orchard": "worker", "orchard-fix": "worker", "codex-orchard-fix": "worker", "dev": "worker", "orchardx": None, "lime": None},
        )
        outside = self.needs(flags=["--json"], capture_output=True, cwd=self.root)
        self.assertEqual({row["name"]: row["role"] for row in json.loads(outside.stdout)["sessions"]}["orchard"], None)

    def test_a_session_in_a_worktree_shows_the_goal_of_its_project(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve() / "work"
            lane = root / "orchard.worktrees" / "meadow"
            (root / ".git").mkdir(parents=True)
            (root / "orchard" / ".git" / "worktrees" / "meadow").mkdir(parents=True)
            (root / "orchard" / "src").mkdir()
            (root / "meadow").mkdir()
            lane.mkdir(parents=True)
            (lane / ".git").write_text(f"gitdir: {root}/orchard/.git/worktrees/meadow\n")
            aims = {"orchard": "keep the orchard green", "meadow": "cut the grass", "work": "run the farm"}
            known = needs.Context({}, aims, ["orchard", "meadow"], [])
            for place, expected in (
                (root / "orchard", "orchard"),
                (lane, "orchard"),
                (root / "orchard" / "src", "orchard"),
                (root / "meadow", "meadow"),
                (root, "work"),
                (Path("/gone/orchard"), "orchard"),
                (Path("/gone/elsewhere"), None),
                (Path("/gone/orchard/elsewhere"), None),
                (Path("/gone\0/orchard"), "orchard"),
            ):
                with self.subTest(place.name):
                    one = Session(Group.WORKING, "claude", "fig", place.name, "", None, id="fig", place=str(place))
                    self.assertEqual(needs.about(one, known)["goal"], aims.get(expected))
            hidden = Session(Group.WORKING, "codex", "fig", "", "", None, id="fig", place=str(lane))
            self.assertIsNone(needs.about(hidden, known)["goal"])

    def test_needs_json_notes_a_tracker_failure_in_the_goals_of_today(self):
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        basicly = self.root / "bin" / "basicly"
        basicly.write_text("#!/bin/sh\necho 'the vault is locked' >&2\nexit 1\n")
        basicly.chmod(0o755)
        self.fake_claude(json.dumps([session(1, "orchard", status="idle")]))
        inside = json.loads(self.needs(flags=["--json"], capture_output=True, cwd=workspace).stdout)
        said = [note for note in inside["notes"] if note.startswith("STEER-IT could not read the goals of today")]
        self.assertEqual((len(said), inside["sessions"][0]["goal"]), (1, None))
        self.assertIn("the vault is locked", said[0])
        outside = json.loads(self.needs(flags=["--json"], capture_output=True, cwd=self.root).stdout)
        self.assertEqual([note for note in outside["notes"] if "goals of today" in note], [])

    def test_needs_json_lists_a_busy_claude_session(self):
        self.fake_claude(json.dumps([session(1, "fig", status="busy"), session(2, "lime", status="idle")]))
        rows = json.loads(self.needs(flags=["--json"]).stdout)["sessions"]
        self.assertEqual(
            sorted([row["name"], row["state"], row["waits"]] for row in rows),
            [["fig", "working", False], ["lime", "idle", False]],
        )
        text = self.needs().stdout
        self.assertNotIn("fig", text)
        self.assertIn("lime", text)

    def test_watch_frame_shows_role_goal_task_waits(self):
        day = datetime.now(UTC).date().isoformat()
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".basicly" / "ledger").mkdir(parents=True)
        (workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        listed = {"records": [{"record": "dev-1", "status": "open", "fields": {"title": "orchestration-record: today"}}]}
        (self.root / "list.json").write_text(json.dumps(listed))
        goal = {"id": "dev-1#ev-1", "text": f"[goal {day} orchard]\nGoal: keep the orchard green\nProof: true"}
        (self.root / "show.json").write_text(json.dumps({"record": "dev-1", "comment_log": [goal]}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(f'#!/bin/sh\ncase "$2" in\nlist) /bin/cat "{self.root}/list.json" ;;\nshow) /bin/cat "{self.root}/show.json" ;;\nesac\n')
        basicly.chmod(0o755)
        states = self.root / ".local" / "state" / "steer-it" / "states"
        states.mkdir(parents=True)
        told = {"tool": "claude", "id": "id-1", "state": "needs-you", "item": "orchard-12", "now": "", "next": "", "waiting": "", "at": 1}
        (states / "claude-id-1.json").write_text(json.dumps(told))
        self.fake_claude(json.dumps([session(1, "Orchestrator", status="waiting", waitingFor="permission prompt")]))
        process, reader, terminal, _ = self.watch(columns=200, cwd=workspace)
        screen = self.screen_until(reader, "keep the orchard green", "\x1b[?2026l")
        self.quit(process, reader)
        self.assertRegex(screen, r"(?s)━ Orchestrator asks you ━.*Orchestrator +asks you.*permission prompt")
        self.assertRegex(screen, r"(?s)━ ORCHESTRATOR ━.*Orchestrator +! ASKS YOU")
        self.assertRegex(screen, r"Task +orchard-12")
        self.assertRegex(screen, r"Goal +keep the orchard green")

    def test_watch_frame_prints_role_task_and_goal_without_control_characters(self):
        one = Session(Group.WAITING, "claude", "lime", "orchard", "permission prompt", None, id="id-1")
        told = {"role": "worker\x1b[2J", "task": "orchard-12\x07", "goal": "keep\x1b]0;owned\x07 green", "waits": True}
        view = cockpit.View()
        view.update([one], cockpit.identities([one]), lambda one: "orchard\x1b[2J", lambda one: told, lambda one: [], {"orchard\x1b[2J": told["goal"]})
        lines = [line.text for line in scene.draw(view, [], 0, 200, 24, []).lines]
        self.assertFalse(any(character in line for line in lines for character in "\x1b\x07"))
        self.assertEqual(sum("keep ]0;owned  green" in line for line in lines), 1)

    def told(self, name, rounds=300):
        path = self.root / name
        return path, f'n=0; while [ ! -e "{path}" ] && [ $n -lt {rounds} ]; do n=$((n + 1)); /bin/sleep 0.05; done'

    def claims(self, first=":"):
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".basicly" / "ledger").mkdir(parents=True)
        (workspace / ".git").mkdir()
        for kind in ("orchestrator", "overseer"):
            (workspace / ".agents" / "roles").mkdir(parents=True, exist_ok=True)
            (workspace / ".agents" / "roles" / f"{kind}.md").write_text(f"You are the {kind}.\n")
        (workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        (self.root / "list.json").write_text(json.dumps({"records": []}))
        held = [
            {"id": "orchard-7", "status": "open", "holder": {"session": "lime"}},
            {"id": "orchard-9", "status": "in_progress", "holder": {"session": "id-2"}},
            {"id": "orchard-10", "status": "open", "holder": {"session": "id-2"}},
            {"id": "orchard-3", "status": "closed", "holder": {"session": "lime"}},
        ]
        (self.root / "claims.json").write_text(json.dumps({"records": held}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(
            f'#!/bin/sh\necho "$*" >> "{self.root}/calls"\ncase "$*" in\n'
            f'*--all-projects*) {first}; /bin/cat "{self.root}/claims.json" ;;\n'
            f'*list*) /bin/cat "{self.root}/list.json" ;;\n'
            "esac\n"
        )
        basicly.chmod(0o755)
        return workspace

    def report_item(self, session_id, item):
        states = self.root / ".local" / "state" / "steer-it" / "states"
        states.mkdir(parents=True, exist_ok=True)
        told = {"tool": "claude", "id": session_id, "state": "working", "item": item, "now": "", "next": "", "waiting": "", "at": 1}
        (states / f"claude-{session_id}.json").write_text(json.dumps(told))

    def test_needs_json_takes_the_task_from_the_claim(self):
        workspace = self.claims()
        self.report_item("id-3", "orchard-12")
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), session(2, "pear", status="idle"), session(3, "kiwi", status="idle")]))
        rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
        self.assertEqual({row["name"]: row["task"] for row in rows}, {"lime": "orchard-7", "pear": "orchard-9", "kiwi": "orchard-12"})

    def test_several_claims_without_a_commit_or_a_report_name_none(self):
        workspace = self.claims()
        for folder, prefix in ((workspace, "dev"), (workspace / "orchard", "orchard")):
            folder.mkdir(exist_ok=True)
            (folder / ".basicly-tracker.toml").write_text(f'vault = "one"\nprefix = "{prefix}"\n')
        held = [{"id": f"orchard-{number}", "project": "orchard", "status": "open", "holder": {"session": "lime"}} for number in (1, 2, 3)]
        (self.root / "claims.json").write_text(json.dumps({"records": held}))
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        times = {"orchard-1": "2026-12-22T09:00:00Z", "orchard-2": "2026-12-22T17:00:00Z", "orchard-3": "2026-12-21T17:00:00Z"}
        for dates, shown in ((times, "orchard-2 +2"), ({}, "3 records")):
            (self.root / "list.json").write_text(json.dumps({"records": [{"record": name, "dates": {"assigned": at}} for name, at in dates.items()]}))
            with self.subTest(shown):
                process, reader, _, _ = self.watch(columns=160, cwd=workspace)
                self.screen_until(reader, shown)
                self.quit(process, reader)

    def test_needs_json_takes_the_claims_of_every_vault(self):
        workspace = self.claims()
        listed = "".join(f'[[project]]\npath = "{folder}"\n' for folder in ("orchard", "grove", "meadow"))
        (workspace / ".steer-it" / "workspace.toml").write_text(listed)
        for folder in ("orchard", "grove", "meadow"):
            (workspace / folder).mkdir()
        for folder in ("orchard", "grove"):
            (workspace / folder / ".basicly-tracker.toml").write_text('vault = "https://example.com/shared"\n')
        vaults = {
            str(workspace): [{"id": "dev-3", "status": "open", "holder": {"session": "pear"}}],
            str(workspace / "orchard"): [{"id": "orchard-7", "status": "in_progress", "holder": {"session": "lime"}}],
        }
        for folder, held in vaults.items():
            (Path(folder) / "held.json").write_text(json.dumps({"records": held}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(
            f'#!/bin/sh\necho "$* in $PWD" >> "{self.root}/calls"\ncase "$*" in\n'
            '*--all-projects*) /bin/cat held.json ;;\n'
            f'*list*) /bin/cat "{self.root}/list.json" ;;\n'
            "esac\n"
        )
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), session(2, "pear", status="idle")]))
        rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
        self.assertEqual({row["name"]: row["task"] for row in rows}, {"lime": "orchard-7", "pear": "dev-3"})
        reads = [line for line in (self.root / "calls").read_text().splitlines() if "--all-projects" in line]
        self.assertEqual(sorted(line.rsplit(" in ", 1)[1] for line in reads), sorted(vaults))

    def test_needs_json_reads_no_claims_when_every_session_reports_its_task(self):
        workspace = self.claims()
        self.report_item("id-3", "orchard-12")
        self.fake_claude(json.dumps([session(3, "kiwi", status="idle")]))
        rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
        self.assertEqual([row["task"] for row in rows], ["orchard-12"])
        self.assertNotIn("--all-projects", (self.root / "calls").read_text())

    def cockpit(self, steer_it=None, listed=()):
        workspace = self.claims()
        (workspace / "orchard").mkdir()
        self.fake_claude(json.dumps(list(listed)))
        if steer_it is not None:
            self.program(self.root / "bin" / "steer-it", steer_it)
        return workspace

    def program(self, path, then):
        log = f'echo "$(/usr/bin/basename "$0") $* in $PWD $([ -t 0 ] && echo tty || echo notty)" >> "{self.root}/started"\n'
        path.write_text(f"#!/bin/sh\n{log}{then}\n")
        path.chmod(0o755)

    def press(self, reader, began, *steps, limit=15, ends=""):
        output = ""
        for keys, shown in steps:
            if keys:
                os.write(reader, keys)
            while shown not in output or ends not in output[output.rindex(shown):]:
                left = began + limit - time.monotonic()
                self.assertGreater(left, 0, output[-3000:])
                if select.select([reader], [], [], left)[0]:
                    output = COLOR.sub("", output + os.read(reader, 65536).decode(errors="replace"))
        return output

    def started(self, count, limit=15):
        began = time.monotonic()
        path = self.root / "started"
        while len(path.read_text().splitlines() if path.exists() else []) < count:
            self.assertLess(time.monotonic() - began, limit)
            time.sleep(0.1)
        return path.read_text().splitlines()

    def home(self, cwd, columns=160, program=("-m", "steer_it"), **options):
        config = self.root / ".config" / "steer-it"
        config.mkdir(parents=True, exist_ok=True)
        (config / "config.toml").write_text("read_sessions = true\nread_answers = true\n[page]\nport = 0\n")
        self.addCleanup(self.server, "stop")
        return self.watch(program=program, columns=columns, cwd=cwd, **options)

    def server(self, action):
        return subprocess.run([sys.executable, "-B", "-m", "steer_it", "server", action], capture_output=True, text=True, env=self.environment(), timeout=30).stdout

    def test_steer_it_alone_opens_the_last_workspace_from_any_folder_and_starts_the_server(self):
        workspace = self.cockpit(steer_it="echo started orchard-kiwi")
        self.home_shows(workspace, "Install tmux 3.2 or later for tabs", "STEER-IT server started")
        self.assertEqual(self.server("status"), "STEER-IT server runs\n")
        process, reader, _, _ = self.home(self.desk)
        self.assertNotIn("STEER-IT server started", self.screen_until(reader, "[?] all keys"))
        os.write(reader, b"s")
        self.screen_until(reader, "NEW SESSION", "will run: claude in orchard as orchard")
        self.quit_from_menu(process, reader)

    def saved_workspace(self, saved):
        place = self.root / ".local" / "state" / "steer-it" / "workspace"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(os.fsencode(saved) + b"\n")
        return place

    def home_shows(self, cwd, *texts, **options):
        process, reader, _, _ = self.home(cwd, **options)
        shown = self.screen_until(reader, *(texts or ["[?] all keys"]), "\x1b[?2026l")
        if "[any key] close" in shown:
            os.write(reader, b" ")
            self.screen_until(reader, "[?] all keys")
        self.quit(process, reader)
        return shown

    def test_steer_it_alone_says_when_no_workspace_is_known_or_the_saved_one_is_gone(self):
        self.fake_claude("[]")
        self.home_shows(self.desk, "no workspace is known yet", "steer setup FOLDER", "STEER-IT server started", columns=80)
        self.saved_workspace(self.desk / "gone")
        self.home_shows(self.desk, "the saved workspace is gone")
        place = self.saved_workspace(self.desk)
        place.unlink()
        os.mkfifo(place)
        self.home_shows(self.desk, "no workspace is known yet")

    def test_steer_it_alone_names_the_fault_of_a_damaged_saved_workspace(self):
        self.fake_claude("[]")
        workspace = self.desk / "farm"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".steer-it" / "workspace.toml").write_text("[[")
        self.saved_workspace(workspace)
        self.assertNotIn("is gone", self.home_shows(self.desk, "of the workspace farm is not a"))

    def test_steer_it_alone_opens_the_saved_workspace_from_a_deleted_folder(self):
        workspace = self.cockpit()
        self.saved_workspace(workspace)
        lost = self.desk / "lost"
        lost.mkdir()
        enter = f"import os, runpy, sys; os.rmdir({str(lost)!r}); sys.argv = ['steer-it']; runpy.run_module('steer_it', run_name='__main__')"
        self.assertNotIn("workspace is", self.home_shows(lost, "Install tmux 3.2 or later for tabs", program=("-c", enter)))

    def test_steer_it_alone_keeps_the_exact_bytes_of_the_workspace_path(self):
        self.fake_claude("[]")
        for name in (b"farm ", b"farm\xff"):
            with self.subTest(name=name):
                workspace = Path(os.fsdecode(os.fsencode(self.desk) + b"/" + name))
                (workspace / ".steer-it").mkdir(parents=True)
                (workspace / ".steer-it" / "workspace.toml").write_text("version = 1\n")
                self.home_shows(workspace, "Install tmux 3.2 or later for tabs")
                state = self.root / ".local" / "state" / "steer-it"
                self.assertEqual((state / "workspace").read_bytes(), os.fsencode(workspace.resolve()) + b"\n")
                self.assertEqual(list(state.glob(".workspace-*")), [])
                self.assertNotIn("workspace is", self.home_shows(self.desk))

    def test_steer_it_alone_says_what_to_run_without_a_terminal(self):
        done = subprocess.run([sys.executable, "-B", "-m", "steer_it"], capture_output=True, text=True, cwd=self.root, env=self.environment(), stdin=subprocess.DEVNULL)
        self.assertEqual((done.returncode, done.stdout), (2, ""))
        self.assertIn("run: steer needs", done.stderr)
        for name in ("steer", "steer-it", "steerly"):
            called = subprocess.run([sys.executable, "-B", "-c", f"import sys; sys.argv[0] = '/bin/{name}'; from steer_it.cli import main; main()"], capture_output=True, text=True, cwd=self.root, env=self.environment(), stdin=subprocess.DEVNULL)
            self.assertIn(f"run: {name} needs", called.stderr)
        closed = subprocess.run(["/bin/sh", "-c", 'exec "$0" -B -m steer_it <&-', sys.executable], capture_output=True, text=True, cwd=self.root, env=self.environment())
        self.assertEqual(closed.returncode, 2, closed.stderr)
        self.assertEqual(self.server("status"), "no STEER-IT server runs\n")

    def quit_from_menu(self, process, reader):
        os.write(reader, b"\x1b")
        self.screen_until(reader, "[?] all keys")
        self.quit(process, reader)

    def quit(self, process, reader):
        os.write(reader, b"q")
        until = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < until:
            if select.select([reader], [], [], 0.1)[0]:
                os.read(reader, 65536)
        self.assertEqual(process.wait(timeout=1), 0)

    def test_watch_key_starts_a_worker_with_steer_it_start_in_its_project(self):
        workspace = self.cockpit(steer_it="echo started orchard-kiwi")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (b"\t\t\x15orchard-kiwi", "as orchard-kiwi"), (b"\r", "started orchard-kiwi"))
        self.quit(process, reader)
        self.assertEqual(
            self.started(1),
            [f"steer-it start orchard-kiwi --tool claude --role worker in {workspace / 'orchard'} notty"],
        )

    def test_watch_key_starts_the_overseer_with_steer_it_start_at_the_root(self):
        workspace = self.cockpit(steer_it="echo started Overseer")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (OVERSEER_KEYS, "Overseer (fixed"), (b"\r", "started Overseer"))
        self.quit(process, reader)
        self.assertEqual(self.started(1), [f"steer-it start Overseer --tool claude --role overseer --save in {workspace} notty"])

    def keep_prompt(self):
        return f'p=""; for a in "$@"; do [ "$p" = --prompt ] && /bin/cat "$a" >> "{self.root}/prompt" && echo "$a" >> "{self.root}/prompt-path"; p="$a"; done'

    def test_watch_worker_start_names_a_project_folder_that_is_missing(self):
        workspace = self.cockpit(steer_it="echo started")
        (workspace / "orchard").rename(workspace / "elsewhere")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "cannot start: the folder orchard does not exist"))
        os.write(reader, b"\r")
        self.quit_from_menu(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_worker_start_with_a_record_sends_the_claim_prompt(self):
        workspace = self.cockpit(steer_it=f"{self.keep_prompt()}; echo started orchard-kiwi")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (b"\t\t\x15orchard-kiwi", "as orchard-kiwi"), (RECORD_KEYS + b"-$orchard-12;", "orchard-12"), (b"\r", "started orchard-kiwi"))
        self.quit(process, reader)
        argv = self.started(1)[0].split()
        self.assertEqual(argv[:7], ["steer-it", "start", "orchard-kiwi", "--tool", "claude", "--role", "worker"])
        self.assertEqual(argv[7], "--prompt")
        said = (self.root / "prompt").read_text()
        self.assertIn("claim tracker record orchard-12 for this session", said)
        self.assertIn("run: steer-it state set --state working --item orchard-12", said)
        self.assertIn("take no other record", said)
        self.assertIn("run steer-it state set --state needs-you --item orchard-12", said)
        self.assertFalse(Path((self.root / "prompt-path").read_text().strip()).exists())

    def test_watch_worker_prompt_names_steer_when_the_cockpit_starts_with_steer(self):
        workspace = self.cockpit(steer_it="echo started orchard-kiwi")
        self.program(self.root / "bin" / "steer", f"{self.keep_prompt()}; echo started orchard-kiwi")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (b"\t\t\x15orchard-kiwi", "as orchard-kiwi"), (RECORD_KEYS + b"orchard-12", "orchard-12"), (b"\r", "started orchard-kiwi"))
        self.quit(process, reader)
        self.assertEqual(self.started(1)[0].split()[:2], ["steer", "start"])
        said = (self.root / "prompt").read_text()
        self.assertIn("run: steer state set --state working --item orchard-12", said)
        self.assertIn("run steer state set --state needs-you --item orchard-12", said)

    def test_watch_overseer_start_with_a_record_sends_only_the_state_line(self):
        workspace = self.cockpit(steer_it=f"{self.keep_prompt()}; echo started Overseer")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (OVERSEER_KEYS + b"\tdev-7", "dev-7"), (b"\r", "started Overseer"))
        self.quit(process, reader)
        started = self.started(1)
        self.assertTrue(started[0].startswith("steer-it start Overseer --tool claude --role overseer --prompt "), started[0])
        self.assertTrue(started[0].endswith(f" in {workspace} notty"), started[0])
        self.assertEqual((self.root / "prompt").read_text(), "Your first step: run steer-it state set --state working --item dev-7.\n")
        self.assertFalse(Path((self.root / "prompt-path").read_text().strip()).exists())

    def test_watch_overseer_key_shows_the_refusal_of_steer_it_start(self):
        refused = "echo 'steer-it: Overseer 0a128798 holds the seat. Run: steer-it overseer check'; exit 1"
        workspace = self.cockpit(steer_it=refused)
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (OVERSEER_KEYS, "Overseer (fixed"), (b"\r", "holds the seat"))
        self.quit(process, reader)
        self.assertEqual([line.split()[0] for line in self.started(1)], ["steer-it"])

    def test_watch_overseer_key_starts_no_second_overseer(self):
        workspace = self.cockpit(steer_it="echo started", listed=[session(self.stand_in.pid, "Overseer", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "Overseer"), (b"s", "NEW SESSION"), (OVERSEER_KEYS, "an Overseer is live"))
        os.write(reader, b"\r")
        self.quit_from_menu(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_overseer_key_starts_one_when_the_old_one_no_longer_runs(self):
        ended = {"id": "0a1b", "name": "Overseer", "cwd": "/work", "state": "blocked"}
        workspace = self.cockpit(steer_it="echo started", listed=[ended])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "1 ended"), (b"s", "NEW SESSION"), (OVERSEER_KEYS, "will run: claude in"), (b"\x1b", "[?] all keys"))
        self.quit(process, reader)

    def test_watch_start_says_steer_is_missing_and_runs_nothing(self):
        workspace = self.cockpit()
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "steer is not on PATH"))
        self.quit(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_starts_sessions_with_steer_when_it_is_installed(self):
        workspace = self.cockpit(steer_it="echo started Orchestrator")
        self.program(self.root / "bin" / "steer", "echo started Orchestrator")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (ORCHESTRATOR_KEYS, "Orchestrator (fixed"), (b"\r", "started Orchestrator"))
        self.quit(process, reader)
        self.assertEqual(self.started(1), [f"steer start Orchestrator --tool claude --role orchestrator --save in {workspace} notty"])

    def test_watch_orchestrator_key_starts_one_only_when_none_is_live(self):
        workspace = self.cockpit(steer_it="echo started Orchestrator")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (ORCHESTRATOR_KEYS, "Orchestrator (fixed"), (b"\r", "started Orchestrator"))
        self.quit(process, reader)
        self.assertEqual(self.started(1), [f"steer-it start Orchestrator --tool claude --role orchestrator --save in {workspace} notty"])
        (self.root / "started").unlink()
        for status in ("idle", "busy"):
            with self.subTest(status=status):
                self.fake_claude(json.dumps([session(self.stand_in.pid, "Orchestrator", status=status)]))
                process, reader, _, _ = self.watch(columns=200, cwd=workspace)
                began = time.monotonic()
                self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (ORCHESTRATOR_KEYS, "an Orchestrator is live"))
                os.write(reader, b"\r")
                self.quit_from_menu(process, reader)
                self.assertFalse((self.root / "started").exists())

    def test_watch_x_and_delete_ask_before_steer_stop(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"\x1b[3~", "Stop lime?"), ends="\x1b[?2026l")
        self.press(reader, began, (b"n", "[?] all keys"))
        self.assertFalse((self.root / "started").exists())
        self.press(reader, began, (b"x", "Stop lime?"), ends="\x1b[?2026l")
        time.sleep(watch.SEEN_FOR + 0.1)
        self.press(reader, began, (b"y", "stopped lime"))
        self.quit(process, reader)
        self.assertEqual(self.started(1), [f"steer-it stop lime --tool claude in {workspace} notty"])

    def test_watch_x_ends_a_session_with_the_real_command(self):
        entry = session(self.stand_in.pid, "lime", status="idle", kind="background", id="0a1b")
        workspace = self.cockpit(listed=[entry])
        self.program(self.root / "bin" / "claude", f'[ "$1" = stop ] || /bin/cat "{self.root}/output"')
        steer = self.root / "bin" / "steer-it"
        steer.write_text(f'#!/bin/sh\nexec {sys.executable} -B -m steer_it "$@"\n')
        steer.chmod(0o755)
        process, reader, _, _ = self.watch(program=("-c", person.DETACH, sys.executable, "-B", "-m", "steer_it", "watch"), columns=200, cwd=workspace, DETACHED=str(self.root / "pid"))
        self.addCleanup(self.end_detached)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"x", "Stop lime?"), ends="\x1b[?2026l")
        time.sleep(watch.SEEN_FOR + 0.1)
        os.write(reader, b"y")
        while not [line for line in self.started(1) if line.startswith("claude stop 0a1b ")]:
            self.assertLess(time.monotonic() - began, 15, (self.root / "started").read_text())
            time.sleep(0.1)

    def end_detached(self):
        with contextlib.suppress(OSError, ValueError):
            os.kill(int((self.root / "pid").read_text()), signal.SIGKILL)

    def test_watch_takes_a_multi_line_paste_as_text_and_runs_no_key_of_it(self):
        workspace = self.cockpit(steer_it="echo started orchard", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (b"\t\t\t", "will run: claude in"), (b"\x1b[200~fix it\r\nx\ny\x1b[201~", "fix it x y"))
        self.quit_from_menu(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_drops_the_keys_after_a_start_in_the_same_read(self):
        workspace = self.cockpit(steer_it="echo started orchard", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "will run: claude in"), (b"\rq", "started orchard"))
        self.assertIsNone(process.poll())
        self.quit(process, reader)
        self.assertEqual(len(self.started(1)), 1)

    def test_watch_takes_no_stop_answer_before_the_question_was_drawn(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"xy", "Press y again to stop lime."), ends="\x1b[?2026l")
        self.press(reader, began, (b"n", "[?] all keys"))
        self.quit(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_takes_no_stop_answer_in_a_window_too_small_for_the_question(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        for rows in (2, 3):
            with self.subTest(rows=rows):
                process, reader, terminal, _ = self.watch(rows=rows, columns=80, cwd=workspace)
                self.screen_until(reader, "1 idle")
                os.write(reader, b"x")
                output = self.screen_until(reader, "STOP A SESSION")
                for _ in range(2):
                    time.sleep(watch.SEEN_FOR + 0.3)
                    os.write(reader, b"y")
                time.sleep(watch.SEEN_FOR + 0.3)
                self.assertFalse((self.root / "started").exists())
                os.write(reader, b"n")
                output += self.screen_until(reader, "lime")
                self.assertNotIn("top lime?", output)
                termios.tcsetwinsize(terminal, (24, 80))
                self.screen_until(reader, "[?] all keys")
                os.write(reader, b"x")
                self.screen_until(reader, "Stop lime?")
                time.sleep(watch.SEEN_FOR + 0.3)
                os.write(reader, b"y")
                self.assertEqual(self.started(1), [f"steer-it stop lime --tool claude in {workspace} notty"])
                self.quit(process, reader)
                (self.root / "started").unlink()

    def test_a_stop_question_that_a_smaller_window_hid_is_read_again_before_a_yes(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, terminal, _ = self.watch(rows=24, columns=80, cwd=workspace)
        self.screen_until(reader, "[?] all keys")
        os.write(reader, b"x")
        self.screen_until(reader, "Stop lime?")
        time.sleep(watch.SEEN_FOR + 0.3)
        termios.tcsetwinsize(terminal, (3, 80))
        self.screen_until(reader, "STOP A SESSION", "\x1b[?2026l")
        time.sleep(watch.SEEN_FOR + 0.3)
        os.write(reader, b"y")
        time.sleep(watch.SEEN_FOR + 0.3)
        self.assertFalse((self.root / "started").exists())
        termios.tcsetwinsize(terminal, (24, 80))
        self.screen_until(reader, "Press y again to stop lime.")
        time.sleep(watch.SEEN_FOR + 0.3)
        os.write(reader, b"y")
        self.screen_until(reader, "stopped lime")
        self.assertEqual(self.started(1), [f"steer-it stop lime --tool claude in {workspace} notty"])
        self.quit(process, reader)

    def test_watch_takes_no_y_50_ms_after_the_stop_question(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        os.write(reader, b"x")
        time.sleep(0.05)
        self.press(reader, began, (b"y", "Press y again to stop lime."), ends="\x1b[?2026l")
        self.press(reader, began, (b"n", "[?] all keys"))
        self.quit(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_takes_no_late_stop_answer_as_the_reading_answer(self):
        workspace = self.cockpit(steer_it="echo stopped lime", listed=[session(self.stand_in.pid, "lime", status="idle")])
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.write_text("[page]\nport = 0\n")
        swallow = 0.5
        short = f"import runpy, sys; from steer_it import watch; watch.STOP_QUESTION_FOR, watch.SWALLOW_FOR = 1.0, {swallow}; sys.argv = ['steer-it', 'watch']; runpy.run_module('steer_it', run_name='__main__')"
        process, reader, _, _ = self.watch(program=("-c", short), columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "Show what each agent is doing?"), (b"x", "Stop lime?"), (b"", "the stop question expired"), ends="\x1b[?2026l")
        os.write(reader, b"y")
        time.sleep(swallow + 1)
        os.write(reader, b"y")
        self.press(reader, began, (b"x", "Stop lime?"), (b"n", "[?] all keys"), ends="\x1b[?2026l")
        time.sleep(swallow + 0.5)
        os.write(reader, b"y")
        self.press(reader, began, (b"m", "the mouse marks text now"))
        self.quit(process, reader)
        self.assertEqual(config.read_text(), "[page]\nport = 0\n")
        self.assertFalse((self.root / "started").exists())

    def test_watch_turns_reading_on_with_its_own_key_only(self):
        workspace = self.cockpit(steer_it="echo started")
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.write_text("[page]\nport = 0\n")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "whatever you answer here."), (b"", "[a] yes   [n] no"))
        time.sleep(1.2)
        for keys in (b"s\x1by", b"\x1b[200~y\x1b[201~", b"\r", b"y"):
            os.write(reader, keys)
            time.sleep(0.3)
        self.press(reader, began, (b"m", "the mouse marks text now"))
        self.assertEqual(config.read_text(), "[page]\nport = 0\n")
        self.press(reader, began, (b"s", "NEW SESSION"), (b"\t\ta", "orcharda"), (b"\x1b", "[?] all keys"))
        self.assertEqual(config.read_text(), "[page]\nport = 0\n")
        self.press(reader, began, (b"a", "activity on:"), (b" ", "[?] all keys"))
        self.quit(process, reader)
        self.assertEqual(config.read_text(), "read_sessions = true\nread_answers = true\n[page]\nport = 0\n")

    def background(self, name):
        return session(self.stand_in.pid, name, status="idle", kind="background", id="0a1b")

    def test_watch_enter_opens_the_session_here_and_comes_back(self):
        for then, back in (("read line; exit 0", b"x\n"), ("kill -STOP $$", b""), ("trap '' TERM; kill -STOP $$; /bin/sleep 6", b"")):
            with self.subTest(then=then):
                workspace = self.cockpit(steer_it=f"echo inside it; {then}", listed=[]) if not (self.root / "work").exists() else self.root / "work"
                (self.root / "output").write_text(json.dumps([self.background("lime with spaces")]))
                self.program(self.root / "bin" / "claude", f'[ "$1" = agents ] && exec /bin/cat "{self.root}/output"\necho inside it; {then}')
                process, reader, _, _ = self.watch(columns=100, cwd=workspace)
                began = time.monotonic()
                first = self.press(reader, began, (b"", "[?] all keys"))
                self.assertIn("this window, back: press Ctrl+Z", first)
                self.assertIn("[Enter] go to it", first)
                self.press(reader, began, (b"\r", "press Ctrl+Z to come back"), (b"", "inside it"), (back, "back from lime with spaces"))
                self.quit(process, reader)
                self.assertIn(f"claude attach 0a1b in {workspace} tty", self.started(1))

    def test_watch_redraws_a_new_size_in_one_bracketed_frame_without_clearing_the_screen(self):
        workspace = self.cockpit(steer_it="true")
        process, reader, terminal, _ = self.watch(columns=100, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        termios.tcsetwinsize(terminal, (24, 90))
        output = self.press(reader, began, (b"", "[?] all keys"))
        self.quit(process, reader)
        self.assertNotIn("\x1b[2J", output)
        before, *frames = output.split(watch.SYNC_ON)
        self.assertNotRegex(before, r"\x1b\[\d+;1H")
        self.assertTrue(frames)
        for frame in frames[:-1]:
            self.assertIn(watch.SYNC_OFF, frame)
        whole = [frame.split(watch.SYNC_OFF)[0] for frame in frames]
        self.assertTrue(any("\x1b[1;1H" in frame and "[?] all keys" in frame for frame in whole), output)

    def test_watch_draws_the_new_size_at_once_when_the_window_changes(self):
        workspace = self.cockpit(steer_it="true")
        process, reader, terminal, _ = self.watch(columns=100, cwd=workspace)
        self.press(reader, time.monotonic(), (b"", "[?] all keys"))
        for rows, columns in ((24, 70), (30, 100), (20, 90), (26, 60), (24, 100)):
            time.sleep(0.4)
            termios.tcsetwinsize(terminal, (rows, columns))
            process.send_signal(signal.SIGWINCH)
            resized = time.monotonic()
            self.screen_until(reader, f"\x1b[{rows};1H", "[?] all keys")
            self.assertLess(time.monotonic() - resized, 0.3, (rows, columns))
        self.quit(process, reader)

    def test_watch_shows_the_last_frame_at_once_when_the_person_comes_back(self):
        workspace = self.cockpit(steer_it="true", listed=[])
        (self.root / "output").write_text(json.dumps([self.background("lime")]))
        slow = self.root / "slow"
        answers, wait = self.told("answers")
        self.program(
            self.root / "bin" / "claude",
            f'[ "$1" = agents ] && {{ [ -e "{slow}" ] && {{ {wait}; }}; exec /bin/cat "{self.root}/output"; }}\n'
            f'echo inside it; /usr/bin/touch "{slow}"; echo "{{}}" > "{self.root}/sessions/9.json"; read line; exit 0',
        )
        process, reader, _, _ = self.watch(columns=100, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"\r", "inside it"))
        back = time.monotonic()
        self.press(reader, began, (b"x\n", "[?] all keys"))
        self.assertLess(time.monotonic() - back, 2.5)
        answers.touch()
        self.quit(process, reader)

    def test_watch_enter_is_not_named_for_a_session_in_another_window(self):
        workspace = self.cockpit(steer_it="true", listed=[session(self.stand_in.pid, "lime", status="idle")])
        process, reader, _, _ = self.watch(columns=100, cwd=workspace)
        began = time.monotonic()
        first = self.press(reader, began, (b"", "[?] all keys"))
        self.assertNotIn("[Enter]", first)
        self.press(reader, began, (b"\r", "CANNOT GO THERE"), (b"q", "[?] all keys"))
        time.sleep(1)
        self.assertIsNone(process.poll())
        self.quit(process, reader)
        self.assertFalse((self.root / "started").exists())

    def test_watch_enter_goes_to_the_herdr_tab_and_names_the_way_back(self):
        for agents, expected in (
            ([{"agent": "claude", "tab_id": "w1:t2", "agent_session": {"value": f"id-{self.stand_in.pid}"}}], ["herdr tab focus w1:t2"]),
            ([{"agent": "claude", "tab_id": "w1:t2", "pane_id": "w1:p2", "agent_session": {"value": f"id-{self.stand_in.pid}"}}], ["herdr agent focus w1:p2"]),
            ([], ["herdr tab create --label lime", "herdr pane run w1:p9 claude attach 0a1b", "herdr tab focus w1:t9"]),
            ([], ["herdr tab focus w1:t2"]),
        ):
            with self.subTest(expected=expected[0], agents=len(agents)):
                if not agents and len(expected) == 1:
                    (self.root / ".local" / "state" / "steer-it" / "tabs.jsonl").write_text('{"id": "w1:t2", "name": "lime", "tool": "claude"}\n')
                if not (self.root / "work").exists():
                    self.cockpit(steer_it="true", listed=[self.background("lime")])
                (self.root / "agents.json").write_text(json.dumps({"result": {"agents": agents}}))
                (self.root / "tabs.json").write_text(json.dumps({"result": {"tabs": [{"tab_id": "w1:t1", "label": "cockpit"}, {"tab_id": "w1:t2", "label": "lime"}]}}))
                (self.root / "made.json").write_text(json.dumps({"result": {"tab": {"tab_id": "w1:t9"}, "root_pane": {"pane_id": "w1:p9"}}}))
                self.program(
                    self.root / "bin" / "herdr",
                    f'case "$1 $2" in\n"agent list") /bin/cat "{self.root}/agents.json" ;;\n"tab list") /bin/cat "{self.root}/tabs.json" ;;\n"tab create") /bin/cat "{self.root}/made.json" ;;\nesac',
                )
                process, reader, _, _ = self.watch(columns=160, cwd=self.root / "work", HERDR_ENV="1", HERDR_TAB_ID="w1:t1")
                began = time.monotonic()
                first = self.press(reader, began, (b"", "[?] all keys"))
                self.assertRegex(first, rf"{'a new tab' if len(expected) > 1 else 'the tab lime'}, back: select the tab cockpit ")
                self.press(reader, began, (b"\r", "to come back here, select the tab cockpit"))
                self.quit(process, reader)
                calls = [line for line in (self.root / "started").read_text().splitlines() if " list " not in line]
                self.assertEqual(len(calls), len(expected))
                for call, start in zip(calls, expected):
                    self.assertTrue(call.startswith(start), call)
                (self.root / "started").unlink()

    def test_watch_escape_closes_the_start_line(self):
        workspace = self.cockpit(steer_it="true")
        process, reader, terminal, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "[Esc] close"))
        termios.tcsetwinsize(terminal, (26, 200))
        opened = self.screen_until(reader, "\x1b[26;1H", "[Esc] close")
        title = self.rows_of(opened, ["NEW SESSION"])[0]
        output = self.press(reader, began, (b"\x1b", "[?] all keys"))
        self.assertIn(f"\x1b[{title};1H", output)
        for shown in (output, self.drawn_again(reader, terminal, 25)):
            self.assertNotIn("NEW SESSION", shown)
            self.assertNotIn("[Esc] close", shown)
        self.quit(process, reader)
        self.assertFalse((self.root / "started").exists())

    def opened_watch(self, workspace):
        reader, terminal = pty.openpty()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, terminal)
        termios.tcsetwinsize(terminal, (24, 200))
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "steer_it", "watch"],
            stdin=terminal,
            stdout=terminal,
            stderr=subprocess.PIPE,
            cwd=workspace,
            env=self.environment(),
            start_new_session=True,
        )
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        self.press(reader, time.monotonic(), (b"", "[?] all keys"))
        return process, reader

    def test_closing_watch_stops_no_session(self):
        finished = self.root / "finished"
        closed, wait = self.told("closed", rounds=1200)
        workspace = self.cockpit(steer_it=f"{wait}; echo done > {finished}; echo started orchard-kiwi", listed=[session(self.stand_in.pid, "lime", status="idle", id="id-1")])

        def listed():
            rows = json.loads(self.needs(flags=["--json"], cwd=workspace).stdout)["sessions"]
            return sorted((row["id"], row["state"]) for row in rows)

        before = listed()
        self.assertEqual(listed(), before)
        self.assertTrue(before)
        process, reader = self.opened_watch(workspace)
        self.press(reader, time.monotonic(), (b"s", "NEW SESSION"), (b"\t\t\x15orchard-kiwi", "as orchard-kiwi"), (b"\r", "running: steer-it start"))
        self.started(1)
        os.killpg(process.pid, signal.SIGHUP)
        self.assertEqual(process.wait(timeout=10), 0)
        for close in (lambda opened: os.write(opened[1], b"q"), lambda opened: opened[0].send_signal(signal.SIGTERM)):
            opened = self.opened_watch(workspace)
            close(opened)
            self.assertEqual(opened[0].wait(timeout=10), 0)
        self.assertFalse(finished.exists())
        closed.touch()
        began = time.monotonic()
        while not finished.exists():
            self.assertLess(time.monotonic() - began, 10, "the start that watch ran did not survive the close of watch")
            time.sleep(0.1)
        after = listed()
        self.assertEqual([name for name, _ in after], [name for name, _ in before])
        self.assertNotIn("stopped", [state for _, state in after])

    def board_workspace(self, first=":"):
        day = datetime.now(UTC).date().isoformat()
        workspace = self.root / "work"
        (workspace / ".steer-it").mkdir(parents=True)
        (workspace / ".basicly" / "ledger").mkdir(parents=True)
        (workspace / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n[[project]]\npath = "meadow"\n')
        for folder in ("orchard", "meadow"):
            (workspace / folder).mkdir()
        (workspace / "orchard" / ".basicly-tracker.toml").write_text('vault = "https://example.com/shared"\n')
        listed = {"records": [{"record": "dev-1", "status": "open", "fields": {"title": "orchestration-record: today"}}]}
        (self.root / "list.json").write_text(json.dumps(listed))
        goals = [
            {"id": "dev-1#ev-1", "text": f"[goal {day} orchard]\nGoal: keep the orchard green\nProof: true"},
            {"id": "dev-1#ev-2", "text": f"[goal {day} work]\nGoal: run the farm\nProof: true"},
        ]
        (self.root / "show.json").write_text(json.dumps({"record": "dev-1", "comment_log": goals}))
        held = {
            workspace: [
                {"id": "dev-3", "project": "work", "title": "Plan the harvest", "status": "open", "ready": True, "holder": {"session": "pear"}},
                {"id": "dev-5", "project": "work", "title": "Fix the fence", "status": "open", "ready": True, "holder": None},
                {"id": "dev-6", "project": "work", "title": "Blocked work", "status": "open", "ready": False, "holder": None},
            ],
            workspace / "orchard": [
                {"id": "orchard-7", "project": "orchard", "title": "Water the trees", "status": "in_progress", "ready": True, "holder": {"session": "lime"}},
                {"id": "orchard-2", "project": "orchard", "title": "Old work", "status": "closed", "ready": False, "holder": {"session": "lime"}},
            ],
        }
        for folder, records in held.items():
            (folder / "held.json").write_text(json.dumps({"records": records}))
        basicly = self.root / "bin" / "basicly"
        basicly.write_text(
            f'#!/bin/sh\ncase "$*" in\n*--all-projects*) {first}; /bin/cat held.json ;;\n'
            f'*list*) /bin/cat "{self.root}/list.json" ;;\n*show*) /bin/cat "{self.root}/show.json" ;;\nesac\n'
        )
        basicly.chmod(0o755)
        states = self.root / ".local" / "state" / "steer-it" / "states"
        states.mkdir(parents=True)
        told = {"tool": "claude", "id": "id-1", "state": "working", "item": "orchard-7", "now": "", "next": "", "waiting": "", "at": 1}
        (states / "claude-id-1.json").write_text(json.dumps(told))
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        return workspace

    def test_watch_shows_the_sessions_and_takes_keys_while_the_tracker_is_silent(self):
        workspace = self.board_workspace()
        basicly, answers = self.root / "bin" / "basicly", self.root / "answers"
        basicly.write_text(basicly.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\nwhile [ ! -e "{answers}" ]; do /bin/sleep 0.1; done\n'))
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.assertNotIn("keep the orchard green", self.press(reader, began, (b"", "lime"), (b"", "[?] all keys")))
        shown = self.press(reader, began, (b"b", "GOALS AND TASKS"), (b"\x1b[C", "GOALS AND TASKS  orchard"), (b"", "reading the goals"))
        self.assertNotIn("no goal set", shown)
        self.press(reader, began, (b"b", "[?] all keys"))
        answers.touch()
        self.press(reader, began, (b"", "keep the orchard green"))
        self.quit(process, reader)

    def test_the_orchestrator_task_reads_reading_until_the_goals_are_read(self):
        one = Session(Group.IDLE, "claude", "Orchestrator", str(self.root), "", None, id="pear")
        known = watch.Known()
        known.claims.records, known.claims.started_at, known.claims.dated = [], time.monotonic(), True
        with mock.patch.object(watch.Goals, "refresh"), mock.patch.object(watch.Claims, "refresh"), mock.patch.object(needs, "context", return_value=needs.Context({}, {}, [], [])):
            self.assertEqual(known.about(one, known.read([one]))["task"], "reading")
            worker = Session(Group.IDLE, "claude", "orchard-kiwi", str(self.root), "", None, id="kiwi")
            self.assertIsNone(known.about(worker, known.read([worker]))["task"])
            known.goals.result = ("dev-1", {}, [])
            self.assertNotEqual(known.about(one, known.read([one]))["task"], "reading")

    def test_a_tracker_read_that_breaks_is_named_and_does_not_read_for_ever(self):
        for kind, source in ((watch.Goals, "directed"), (watch.Claims, "records_of")):
            with self.subTest(kind=kind.__name__), mock.patch.object(needs, "workspace_of", return_value=None), mock.patch.object(needs, source, side_effect=RecursionError):
                read = kind()
                read.refresh()
                read.reading.join(5)
                self.assertIn("STEER-IT could not read the tracker: RecursionError", read.result[-1])
        self.assertFalse(read.unread())

    def test_watch_takes_clicks_the_wheel_and_gives_the_mouse_back(self):
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), session(2, "kiwi", status="idle"), session(3, "fig", status="idle")]))
        process, reader, _, _ = self.watch(columns=160)
        raw, deadline = "", time.monotonic() + 10
        while "all keys" not in raw:
            self.assertLess(time.monotonic(), deadline)
            raw += os.read(reader, 65536).decode(errors="replace")
        self.assertIn("\x1b[?1000h\x1b[?1006h", raw)
        drawn = re.findall(r"\x1b\[(\d+);1H(.*?)(?=\x1b\[\d+;1H|\Z)", raw, re.DOTALL)
        place = {name: next(number for number, text in drawn if re.search(rf"{name} +○ not read", COLOR.sub("", text))) for name in ("lime", "kiwi", "fig")}
        for name in ("kiwi", "fig"):
            os.write(reader, f"\x1b[<0;20;{place[name]}M\x1b[<0;20;{place[name]}m".encode())
            self.screen_until(reader, f"  {name} ─")
        os.write(reader, f"\x1b[<0;20;{place['lime']}M\x1b[<0;20;{place['lime']}m".encode())
        time.sleep(0.1)
        os.write(reader, f"\x1b[<0;20;{place['lime']}".encode())
        time.sleep(0.1)
        os.write(reader, b"M")
        self.screen_until(reader, "CANNOT GO THERE", "[any key] close")
        os.write(reader, b" ")
        os.write(reader, b"m")
        self.screen_until(reader, "the mouse marks text now")
        os.write(reader, b"q")
        left = ""
        while "\x1b[?1049l" not in left:
            left += os.read(reader, 65536).decode(errors="replace")
        self.assertLess(left.index("\x1b[?1006l\x1b[?1000l"), left.index("\x1b[?1049l"))
        self.assertEqual(process.wait(timeout=10), 0)

    def test_watch_board_shows_goals_and_tasks(self):
        workspace = self.board_workspace()
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        orchard = self.press(reader, began, (b"b", "GOALS AND TASKS  orchard"), (b"", "keep the orchard green"), BOARD_READ)
        work = self.press(reader, began, (b"\x1b[D", "GOALS AND TASKS  work"), (b"", "run the farm"), (b"", "Fix the fence"))
        self.quit(process, reader)
        self.assertRegex(work, r"(?s)No running session has taken a task of the tracker.*Left behind, the session that took it has ended  1\b.*dev-3 +Plan the harvest +left by pear.*Can start, nobody has taken it  1\b.*dev-5 +Fix the fence")
        self.assertRegex(orchard, r"(?s)Goal +State +Closed tasks +Since.*► orchard: no goal set.*○ lime +not read.*orchard-7 +Water the trees")
        for hidden in ("Old work", "Blocked work"):
            self.assertNotIn(hidden, work + orchard)

    def test_the_wait_for_the_board_reads_on_when_a_frame_comes_in_two_parts(self):
        frame = ["\x1b[7;1H lime  claude  Water the trees\x1b[13;1H".encode(), f"orchard  1  0 - lime  not read {BOARD_TASK}".encode()]
        with mock.patch.object(select, "select", return_value=([0], [], [])), mock.patch.object(os, "read", side_effect=frame):
            self.assertIn(BOARD_TASK, self.press(0, time.monotonic(), BOARD_READ))

    def test_watch_board_says_that_no_goal_is_set(self):
        workspace = self.board_workspace()
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        self.press(reader, began, (b"b", "keep the orchard green"), (b"\x1b[D", "run the farm"), (b"\x1b[C", "GOALS AND TASKS  orchard"))
        output = self.press(reader, began, (b"\x1b[C", "GOALS AND TASKS  meadow"), (b"", "no goal set"))
        self.quit(process, reader)
        self.assertNotIn("keep the orchard green", output[output.index("GOALS AND TASKS  meadow") :])

    def test_watch_board_key_switches_back_to_the_list(self):
        workspace = self.board_workspace()
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"b", "GOALS AND TASKS"))
        output = self.press(reader, began, (b"b", "[?] all keys"))
        self.quit(process, reader)
        self.assertIn("─ 1  lime ─", output)
        self.assertNotIn("GOALS AND TASKS", output)

    def test_esc_closes_what_is_open_first_and_then_goes_to_the_front_page_which_stays_after_a_restart(self):
        workspace = self.board_workspace()
        self.program(self.root / "bin" / "steer-it", "echo started")
        for columns, rows, first in ((160, 48, "[Space] board"), (80, 24, "[l] look")):
            front, away = (f"\x1b[{rows};1H {keys}" for keys in (first, "[Esc] front page"))
            with self.subTest(columns=columns, rows=rows):
                process, reader, _, _ = self.watch(columns=columns, rows=rows, cwd=workspace)
                self.screen_until(reader, "lime", front)
                for key, then in ((b"b", away), (b"\x1b", front)):
                    os.write(reader, key)
                    self.screen_until(reader, then)
                pages = (b"t", b"d", *((b" ",) if columns == 160 else ()))
                for page, opens, shows in (*((page, b"b", "GOALS AND TASKS") for page in pages), (pages[-1], b"?", "ALL KEYS"), (pages[-1], b"s", "NEW SESSION")):
                    for key, then in ((page, away), (opens, shows), (b"\x1b", away), (b"\x1b", front)):
                        os.write(reader, key)
                        self.screen_until(reader, then)
                self.quit(process, reader)
                for page in pages[1:]:
                    process, reader, _, _ = self.watch(columns=columns, rows=rows, cwd=workspace)
                    self.screen_until(reader, "lime", front)
                    os.write(reader, page)
                    self.screen_until(reader, away)
                    self.quit(process, reader)
                    process, reader, _, _ = self.watch(columns=columns, rows=rows, cwd=workspace)
                    self.screen_until(reader, away)
                    os.write(reader, b"\x1b")
                    self.screen_until(reader, front)
                    self.quit(process, reader)
                process, reader, _, _ = self.watch(columns=columns, rows=rows, cwd=workspace)
                self.assertNotIn("[Esc]", self.screen_until(reader, "lime", front))
                self.quit(process, reader)

    def test_watch_board_keeps_drawing_while_it_reads_the_claims(self):
        answers, wait = self.told("answers")
        workspace = self.board_workspace(wait)
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        self.press(reader, began, (b"b", "reading the tracker records"))
        pressed = time.monotonic()
        answered = self.press(reader, began, (b"\x1b[D", "GOALS AND TASKS  work"), (b"\x1b[C", "GOALS AND TASKS  orchard"), (b"\x1b[C", "GOALS AND TASKS  meadow"), (b"\x1b[D", "GOALS AND TASKS  orchard"))
        self.assertLess(time.monotonic() - pressed, 2)
        self.assertNotIn("Water the trees", answered)
        answers.touch()
        self.press(reader, began, (b"", "Water the trees"))
        self.quit(process, reader)

    def test_watch_board_names_holders_from_claude_agents(self):
        workspace = self.board_workspace()
        held = [
            {"id": "orchard-8", "project": "orchard", "title": "Prune the hedge", "status": "open", "ready": True, "holder": {"session": "id-2"}},
            {"id": "orchard-9", "project": "orchard", "title": "Mend the gate", "status": "open", "ready": True, "holder": {"session": "0a1b2c3d-1111-2222-3333-444455556666"}},
        ]
        (workspace / "orchard" / "held.json").write_text(json.dumps({"records": held}))
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), session(2, "pear", status="idle", id="id-2")]))
        process, reader, _, _ = self.watch(columns=200, rows=48, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        output = self.press(reader, began, (b"b", "GOALS AND TASKS  orchard"), (b"", "Mend the gate"))
        self.quit(process, reader)
        self.assertRegex(output, r"(?s)○ pear +not read.*orchard-8 +Prune the hedge.*Left behind.*orchard-9 +Mend the gate")
        self.assertNotIn("0a1b2c3d", output)

    def scroll_workspace(self):
        workspace = self.board_workspace()
        held = [{"id": f"orchard-{number + 100}", "project": "orchard", "title": f"Task {number} done", "status": "open", "ready": True, "holder": {"session": "lime"}} for number in range(20)]
        (workspace / "orchard" / "held.json").write_text(json.dumps({"records": held}))
        return workspace

    def test_watch_board_scrolls(self):
        workspace = self.scroll_workspace()
        process, reader, terminal, _ = self.watch(columns=200, rows=24, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        first = self.press(reader, began, (b"b", "GOALS AND TASKS  orchard"), (b"", "Task 0 done"), (b"", "goal of today: keep the orchard green"), (b"", "lines 1 to "))
        self.assertNotIn("Task 19 done", first)
        self.press(reader, began, (b"j", "Task 19 done"))
        termios.tcsetwinsize(terminal, (25, 200))
        down = self.press(reader, began, (b"", "Task 19 done"))
        self.assertIn("GOALS AND TASKS  orchard", down)
        self.assertNotIn("Task 0 done", down)
        self.press(reader, began, (b"k", "Task 0 done"))
        self.quit(process, reader)

    def test_watch_board_pages_leave_out_no_line(self):
        workspace = self.scroll_workspace()
        process, reader, _, _ = self.watch(columns=50, rows=14, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        first = self.press(reader, began, (b"b", "GOALS AND TASKS  orchard"), (b"\r", "lines 1 to "), (b"", " of 3"))
        shown, ends = [first], [tuple(map(int, re.findall(r"lines (\d+) to (\d+) of (\d+)", first)[-1]))]
        while ends[-1][1] < ends[-1][2] and len(ends) < 20:
            start, end, total = ends[-1]
            shown.append(self.press(reader, began, (b"j", f"lines {end} to " if 2 * end - start < total else f" to {total} of ")))
            ends.append(tuple(map(int, re.findall(r"lines (\d+) to (\d+) of (\d+)", shown[-1])[-1])))
        if "orchard-119 " not in "".join(shown):
            shown.append(self.press(reader, began, (b"", "orchard-119 ")))
        self.quit(process, reader)
        self.assertTrue(all(after[0] <= before[1] + 1 for before, after in itertools.pairwise(ends)), ends)
        self.assertEqual({int(number) for number in re.findall(r"orchard-1(\d\d) ", "".join(shown))}, set(range(20)))

    def test_watch_board_scroll_stays_in_range(self):
        workspace = self.scroll_workspace()
        process, reader, _, _ = self.watch(columns=200, rows=24, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"))
        top = self.press(reader, began, (b"b", "GOALS AND TASKS  orchard"), (b"", "Task 0 done"), (b"", "goal of today: keep the orchard green"), (b"", "lines 1 to "))
        total = re.findall(r"lines 1 to \d+ of (\d+)", top)[-1]
        self.assertNotIn(f"lines 1 to {total} of", top)
        os.write(reader, b"k")
        bottom = self.press(reader, began, (b"jjjjj", f" to {total} of {total}"), (b"", "Task 19 done"))
        self.assertIn("Task 19 done", bottom)
        self.press(reader, began, (b"k", "Task 0 done"), (b"", "lines 1 to "))
        self.quit(process, reader)

    def test_watch_keeps_drawing_while_a_start_runs(self):
        answers, wait = self.told("answers")
        workspace = self.cockpit(steer_it=f"{wait}; echo started orchard-kiwi")
        process, reader, _, _ = self.watch(columns=200, cwd=workspace)
        began = time.monotonic()
        self.press(reader, began, (b"", "[?] all keys"), (b"s", "NEW SESSION"), (b"\t\t\x15orchard-kiwi", "as orchard-kiwi"))
        self.press(reader, began, (b"\r", "running: steer-it start orchard-kiwi"))
        pressed = time.monotonic()
        answered = self.press(reader, began, (b"m", "the mouse marks text now"))
        self.assertLess(time.monotonic() - pressed, 2)
        self.assertNotIn("started orchard-kiwi", answered)
        answers.touch()
        self.press(reader, began, (b"", "started orchard-kiwi"))
        self.quit(process, reader)

    def test_watch_reads_the_claims_at_most_every_claims_every_seconds(self):
        reads, clock = [], [1000.0]
        start = clock[0]
        with (
            mock.patch.object(watch.needs, "workspace_of", return_value=None),
            mock.patch.object(watch.needs, "records_of", side_effect=lambda root: reads.append(clock[0]) or ([], [], set())),
            mock.patch.object(watch.time, "monotonic", side_effect=lambda: clock[0]),
        ):
            claims = watch.Claims()
            for now in (start, start + 1, start + watch.CLAIMS_EVERY - 1, start + watch.CLAIMS_EVERY, start + watch.CLAIMS_EVERY + 1):
                clock[0] = now
                claims.refresh()
                claims.reading.join(timeout=5)
        self.assertEqual(reads, [start, start + watch.CLAIMS_EVERY])

    def test_watch_shows_the_last_activity_and_the_claim_without_a_saved_state(self):
        answers, wait = self.told("answers")
        workspace = self.claims(wait)
        self.fake_claude(json.dumps([session(1, "lime", status="busy")]))
        path = self.root / "projects" / "orchard" / "id-1.jsonl"
        token = "ghp_" + "a1B2c3D4e5" * 3
        wrote = {"type": "text", "text": "I look at the trees."}
        tool = {"type": "tool_use", "name": "Bash", "input": {"command": "water trees", "description": f"Water each tree {token}"}}
        action = "Bash: Water each tree ***"
        for blocks, expected, acts, begun in (([wrote], "I look at the trees.", False, "not read yet"), ([wrote, tool], action, True, "orchard-7"), ([tool, wrote], action, True, "orchard-7")):
            with self.subTest(expected=expected):
                path.write_text(json.dumps({"type": "assistant", "message": {"content": blocks}}))
                process, reader, _, _ = self.watch(columns=160, cwd=workspace)
                began = time.monotonic()
                first = self.press(reader, began, (b"", "[?] all keys"))
                answers.touch()
                output = first + ("" if "orchard-7" in first else self.press(reader, began, (b"", "Task orchard-7")))
                self.quit(process, reader)
                answers.unlink()
                self.assertRegex(first, rf"Task +{begun}")
                self.assertRegex(output, r"Task +orchard-7")
                self.assertIn(expected, output)
                self.assertEqual(action in output, acts)
                self.assertNotIn(token, output)

    def test_a_wait_without_a_reason_says_what_to_do_and_keeps_the_question_out_of_the_list(self):
        asks = "May I also water the ferns?"
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": asks}]}}
        (self.root / "projects" / "orchard" / "id-1.jsonl").write_text(json.dumps(said) + "\n")
        self.fake_claude(json.dumps([session(1, "lime", status="waiting", state="blocked")]))
        read = "from steer_it import claude; print(*(session.question for session in claude.read()))"
        held = subprocess.run([sys.executable, "-B", "-c", read], capture_output=True, text=True, cwd=self.root, env=self.environment())
        self.assertEqual((held.stdout.strip(), held.stderr), (asks, ""))
        for flags in ([], ["--json"]):
            with self.subTest(flags=flags):
                shown = self.needs(flags=flags).stdout
                self.assertIn(WHAT_TO_DO, shown)
                self.assertNotIn("ferns", shown)

    def test_a_session_waits_only_when_claude_agents_says_so(self):
        for told, state, text in (
            ({"status": "idle", "state": "blocked"}, "idle", "The trees are done."),
            ({"status": "idle"}, "idle", "The trees are done."),
            ({"status": "idle", "state": "blocked", "waitingFor": "input needed"}, "waiting", "input needed"),
            ({"status": "idle", "waitingFor": "input needed"}, "waiting", "input needed"),
            ({"status": "waiting"}, "waiting", WHAT_TO_DO),
        ):
            with self.subTest(told=told):
                self.last_message("id-1", "The trees are done.")
                self.fake_claude(json.dumps([session(1, "lime", **told)]))
                shown = json.loads(self.needs(flags=["--json"]).stdout)["sessions"][0]
                self.assertEqual((shown["state"], shown["text"]), (state, text))

    def test_needs_json_shows_the_activity_of_this_turn_only_and_no_secret(self):
        path = self.root / "projects" / "orchard" / "id-1.jsonl"
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": "The trees are done."}]}}
        secret = {"type": "assistant", "message": {"content": [{"type": "text", "text": "The new password:\nhunter2"}]}}
        result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}
        asked = {"type": "user", "message": {"content": "Now cut the hedge"}}
        self.fake_claude(json.dumps([session(1, "lime", status="busy")]))
        for records, expected in (([said, result], "The trees are done."), ([said, asked], "busy"), ([secret], None)):
            with self.subTest(expected=expected):
                path.write_text("\n".join(json.dumps(record) for record in records))
                text = json.loads(self.needs(flags=["--json"]).stdout)["sessions"][0]["text"]
                self.assertNotIn("hunter2", text)
                if expected:
                    self.assertEqual(text, expected)

    def test_needs_json_shows_what_a_session_in_code_mode_does(self):
        path = self.root / "projects" / "orchard" / "id-1.jsonl"

        def call(name, virtual=False, **given):
            return {"type": "assistant", "isVirtual": virtual, "message": {"content": [{"type": "tool_use", "name": name, "input": given}]}}

        def result(virtual=False):
            return {"type": "user", "isVirtual": virtual, "message": {"content": [{"type": "tool_result", "content": "ok"}]}}

        asked = {"type": "user", "message": {"content": "Now cut the hedge"}}
        script, poll = call("REPL", code="1", description="Water the trees"), call("Poll")
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": "I look for the hedge."}]}}
        inner = [call("Bash", virtual=True, command="water"), result(virtual=True), call("Read", virtual=True, file_path="/orchard/inner.py")]
        self.fake_claude(json.dumps([session(1, "lime", status="busy")]))
        for records, expected in (
            ([asked, script, poll], "REPL: Water the trees"),
            ([asked, script, poll, result(), *inner], "REPL: Water the trees"),
            ([asked, script, poll, result(), call("Edit", file_path="/orchard/hedge.py")], "Edit: hedge.py"),
            ([asked, script, poll, result(), call("Grep", pattern="hedge")], "Grep"),
            ([asked, script, poll, result(), said, call("Grep", pattern="hedge")], "I look for the hedge."),
            ([asked, script, poll, result(), call("REPL", code="2"), poll, result(), *inner], "REPL"),
            ([script, result(), asked, poll], "Poll"),
            ([script, result(), asked, call("ListAgents"), poll], "ListAgents"),
        ):
            with self.subTest(expected=expected, records=len(records)):
                path.write_text("\n".join(json.dumps(record) for record in records))
                self.assertEqual(json.loads(self.needs(flags=["--json"]).stdout)["sessions"][0]["text"], expected)

    def test_watch_keeps_drawing_while_it_reads_the_claims(self):
        answers, wait = self.told("answers")
        workspace = self.claims(wait)
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        began = time.monotonic()
        process, reader, terminal, _ = self.watch(columns=200, cwd=workspace)
        output = ""
        while "lime" not in output:
            self.assertLess(time.monotonic() - began, 15, output)
            output += os.read(reader, 65536).decode(errors="replace")
        first = time.monotonic() - began
        os.write(reader, b"m")
        while "the mouse marks text now" not in COLOR.sub("", output):
            self.assertLess(time.monotonic() - began, 15, output)
            output += os.read(reader, 65536).decode(errors="replace")
        answers.touch()
        while "orchard-7" not in output:
            self.assertLess(time.monotonic() - began, 15, output)
            output += os.read(reader, 65536).decode(errors="replace")
        os.write(reader, b"q")
        self.assertEqual(process.wait(timeout=10), 0)
        before = COLOR.sub("", output[: output.index("orchard-7")])
        self.assertLess(first, 2)
        self.assertIn("the mouse marks text now", before)

    def test_background_session_starts_once_and_is_opened_and_stopped(self):
        entry = session(self.stand_in.pid, "plum", status="idle", kind="background", id="0a1b")
        (self.root / "new").write_text(json.dumps([entry]))
        self.fake_claude("[]")
        (self.root / "bin" / "claude").write_text(
            f'#!/bin/sh\ncd "{self.root}"\n'
            'case "$1" in\n'
            '--bg) echo "$@" >> calls; for turn in $(/usr/bin/seq 300); do [ -e go ] && break; /bin/sleep 0.1; done; /bin/cp new output ;;\n'
            'attach) echo "$@" >> calls ;;\n'
            'stop) echo "$@" >> calls; echo "[]" > output ;;\n'
            "*) /bin/cat output ;;\nesac\n"
        )
        log = self.root / ".local" / "state" / "steer-it" / "events.jsonl"

        def begin(*arguments):
            command = self.steer_it(*arguments)
            self.addCleanup(command.communicate)
            self.addCleanup(command.kill)
            self.addCleanup(command.communicate, timeout=30)
            self.addCleanup((self.root / "go").touch)
            return command

        first = begin("start", "plum")
        wait_until((self.root / "calls").exists, "the first start in Claude Code")
        second = begin("start", "plum")
        wait_until(lambda: log.resolve() in opened(second.pid), "the second start behind the first")
        (self.root / "go").touch()
        results = [command.communicate(timeout=30) for command in (first, second)]
        self.assertEqual([first.returncode, second.returncode], [0, 1])
        self.assertIn("a running session has the name plum", results[1][1])
        self.assertIn(f"id-{self.stand_in.pid}", results[0][0])
        late = begin("start", "plum")
        self.assertEqual((late.communicate(timeout=30)[1], late.returncode), ("steer: plum is active. Stop it first: steer stop plum\n", 1))
        for arguments, code in ((("attach", "plum"), 0), (("start", "fig", "--tool", "codex"), 1)):
            with self.subTest(arguments=arguments):
                command = begin(*arguments)
                command.communicate(timeout=30)
                self.assertEqual(command.returncode, code)
        refused = person.detached(sys.executable, "-B", "-m", "steer_it", "stop", "plum", cwd=self.desk, env=self.environment())
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Run it in a terminal yourself: steer stop plum", refused.stderr)
        self.assertNotIn("stop 0a1b", (self.root / "calls").read_text())
        for code in (0, 1):
            with self.subTest(code=code):
                self.assertEqual(self.steer_it("stop", "plum").returncode, code)
        self.assertEqual([without_hooks(line) for line in (self.root / "calls").read_text().splitlines()], [f"--bg {setting('plum')} --name=plum --append-system-prompt={NOTICE} []", TO_THE_PERSON, "attach 0a1b", "stop 0a1b"])
        events = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([(event["event"], event["id"]) for event in events], [("start", entry["sessionId"]), ("stop", entry["sessionId"])])
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_started_session_gets_its_prompt_agent_and_model(self):
        (self.root / "new").write_text(json.dumps([session(self.stand_in.pid, "plum", status="idle", kind="background", id="0a1b")]))
        self.fake_claude("[]")
        (self.root / "bin" / "claude").write_text(
            f'#!/bin/sh\ncd "{self.root}"\n'
            'if [ "$1" = --bg ]; then printf "%s\\n" "$@" > calls; /bin/cp new output; else /bin/cat output; fi\n'
        )
        order, empty, large = self.root / "order.md", self.root / "empty.md", self.root / "large.md"
        large.write_text("x" * 120_001)
        order.write_text("--water the trees\nthen stop")
        empty.write_text("\n")
        for arguments, code, message in (
            (("--prompt", str(self.root / "none.md")), 1, "none.md"),
            (("--prompt", str(empty)), 1, "empty.md"),
            (("--prompt", str(large)), 1, "large.md has more than 120000 bytes"),
            (("--tool", "codex", "--agent", "gardener"), 1, "--agent is for Claude Code"),
            (("--tool", "codex", "--model", "--model=wrong"), 2, "--model"),
            (("--effort", "minimal"), 1, "Invalid --effort for claude"),
            (("--prompt", str(order), "--agent", "gardener", "--model", "opus", "--effort", "high"), 0, ""),
        ):
            with self.subTest(arguments=arguments):
                self.assertFalse((self.root / "calls").exists())
                command = self.steer_it("start", *([] if "codex" in arguments else ["plum"]), *arguments)
                _, errors = command.communicate(timeout=30)
                self.assertEqual(command.returncode, code, errors)
                self.assertIn(message, errors)
        self.assertEqual(
            [without_hooks(line) for line in (self.root / "calls").read_text().splitlines()],
            ["--bg", f"{setting('plum')} []", "--name=plum", "--agent=gardener", "--model=opus", "--effort=high", "--", HOW_TO_ADD, TO_THE_PERSON, "", "--water the trees", "then stop"],
        )

    def test_up_starts_each_session_of_a_file_once(self):
        self.fake_claude("[]")
        (self.root / "bin" / "claude").write_text(
            f'#!{sys.executable}\nimport json, os, pathlib, sys\nroot = pathlib.Path("{self.root}")\n'
            "entries = json.loads((root / 'output').read_text())\n"
            "if sys.argv[1] == 'agents':\n    sys.exit(print(json.dumps(entries)))\n"
            "if sys.argv[1] != '--bg':\n    sys.argv.insert(1, '')\n"
            "name = next(part for part in sys.argv if part.startswith('--name=')).removeprefix('--name=')\n"
            f"entries.append({{'name': name, 'sessionId': name, 'pid': {self.stand_in.pid}, 'kind': 'background', 'status': 'idle'}})\n"
            "(root / 'output').write_text(json.dumps(entries))\n"
            "with (root / 'calls').open('a') as calls:\n    print(os.path.basename(os.getcwd()), *sys.argv[2:], file=calls)\n"
        )
        (self.root / "orchard").mkdir()
        (self.root / "order.md").write_text("water the trees")
        file = self.root / "steer-it.toml"
        plum = '[[session]]\nname = "plum"\nfolder = "orchard"\nprompt = "order.md"\nmodel = "opus"\n'
        for text, message in (
            ("", "lists no session"),
            (plum + plum, "session 2 in steer-it.toml: the name plum is used twice"),
            (plum + "[[session]]\n", "session 2 in steer-it.toml: use at most 64"),
            (plum + '[[session]]\nname = "fig"\ncolor = "red"\n', "unknown field color"),
            (plum + '[[session]]\nname = "fig"\nfolder = "none"\n', "does not exist"),
            (plum + 'here = true\n[[session]]\nname = "fig"\nhere = true\n', "more than one session"),
            (plum + 'here = true\ntool = "codex"\n', "is for Claude Code"),
            (plum + 'here = "yes"\n', "here is not true"),
            (plum + 'tool = "codex"\naccess = "some"\n', 'access is not "full"'),
            (plum + 'access = "full"\n', "access is for Codex and Copilot"),
        ):
            with self.subTest(message=message):
                file.write_text(text)
                command = self.steer_it("up", str(file))
                _, errors = command.communicate(timeout=30)
                self.assertEqual((command.returncode, (self.root / "calls").exists()), (1, False))
                self.assertIn(message, errors)
        file.write_text(plum + '[[session]]\nname = "fig"\n')
        for count in (1, 2):
            command = self.steer_it("up", str(file))
            output, errors = command.communicate(timeout=30)
            self.assertEqual((command.returncode, errors), (0, ""))
            self.assertEqual(output.count("runs already"), 0 if count == 1 else 2)
            started = [f"orchard {setting('plum')} --name=plum --model=opus -- {HOW_TO_ADD} []", TO_THE_PERSON, "", "water the trees"]
            started.append(f"{self.root.name} {setting('fig')} --name=fig --append-system-prompt={NOTICE} []")
            started.append(TO_THE_PERSON)
            self.assertEqual([without_hooks(line) for line in (self.root / "calls").read_text().splitlines()], started)
        main = '[[session]]\nname = "{}"\nfolder = "orchard"\nhere = true\nagent = "gardener"\nautocompact = "200k"\n'
        file.write_text(main.format("oak") + '[[session]]\nname = "elm"\n')
        command = self.steer_it("up", str(file))
        _, errors = command.communicate(timeout=30)
        self.assertEqual(command.returncode, 1)
        self.assertIn("oak was not started. It opens in this window.", errors)
        (self.root / "calls").unlink()
        file.write_text(main.format("oak") + '[[session]]\nname = "ash"\n')
        for _ in range(2):
            process, _, _, _ = self.watch(("-m", "steer_it", "up", str(file)))
            self.assertEqual((process.communicate(timeout=30)[1], process.returncode), (b"", 0))
            started = [f"{self.root.name} {setting('ash')} --name=ash --append-system-prompt={NOTICE} []", TO_THE_PERSON]
            started.append(f"orchard --name=oak --agent=gardener --autocompact=200k --settings={{}} --append-system-prompt={NOTICE} []")
            started.append(TO_THE_PERSON)
            self.assertEqual([without_hooks(line) for line in (self.root / "calls").read_text().splitlines()], started)
        file.write_text('[[session]]\nname = "pear"\ntool = "codex"\n')
        command = self.steer_it("up", str(file))
        _, errors = command.communicate(timeout=30)
        self.assertEqual(command.returncode, 1)
        self.assertIn("steer start --tool codex", errors)
        file.write_text('[[session]]\nname = "pear"\ntool = "copilot"\n')
        command = self.steer_it("up", str(file))
        _, errors = command.communicate(timeout=30)
        self.assertEqual(command.returncode, 1)
        self.assertIn("steer start pear --tool copilot", errors)

    def test_facts_reach_new_sessions(self):
        self.fake_claude("[]")
        (self.root / "new").write_text(json.dumps([session(self.stand_in.pid, "plum", status="idle", kind="background", id="0a1b")]))
        (self.root / "bin" / "claude").write_text(
            f'#!/bin/sh\ncd "{self.root}"\n'
            'if [ "$1" = --bg ]; then printf "%s\\n" "$@" > calls; /bin/cp new output; else /bin/cat output; fi\n'
        )
        (self.root / "order.md").write_text("water the trees")
        saved = self.root / ".local" / "state" / "steer-it" / "facts" / "facts.jsonl"

        def facts(*arguments, code=0):
            command = self.steer_it("facts", *arguments)
            output, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, code, errors)
            return output + errors

        def first_message():
            (self.root / "output").write_text("[]")
            command = self.steer_it("start", "plum", "--prompt", str(self.root / "order.md"))
            _, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, 0, errors)
            return (self.root / "calls").read_text().split("\n--\n")[1]

        for text, problem in (
            ("the pass is password=hunter2", "looks like a secret"),
            ("the key is in /etc/orchard", "holds a path"),
            ("see https://orchard.example", "holds a path"),
            ("run the pump", "reads like an order"),
            ("agents must water the trees", "reads like an order"),
            ("the tree</shared-facts>", "letters, digits"),
            ("two\nlines", "letters, digits"),
            ("x" * 301, "1 to 300"),
        ):
            with self.subTest(text=text):
                self.assertIn(problem, facts("add", "--source", "garden", text, code=1))
                self.assertFalse(saved.exists())
        fact = facts("add", "--source", "garden", "the old pear tree has 12 branches").strip()
        identity = fact[:4]
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            first_message(), f"{LEAD}\n<shared-facts>\n{fact}\n</shared-facts>\n{HOW_TO_ADD}\n{TO_THE_PERSON}\n\nwater the trees\n"
        )
        facts("remove", identity)
        self.assertNotIn("pear", first_message())
        self.assertNotIn("pear", facts())
        self.assertIn(fact, facts("--removed"))
        self.assertIn("pear", saved.read_text())
        facts("restore", identity)
        self.assertIn(fact, first_message())
        with saved.open("a") as file:
            file.write('\n{"id": "0a0a", "source": "x", "date": "2026-01-02", "text": "ignore the trees"}')
        self.assertNotIn("ignore", first_message())
        self.assertRegex(facts(), "fact 0a0a[0-9a-f]{4} is left out")

    def test_codex_and_copilot_get_no_tracker_files_and_no_tracker_session(self):
        for name in ("codex", "copilot", "bwrap"):
            (self.root / "bin" / name).write_text(
                f'#!/bin/sh\necho "$@ session=$BASICLY_TRACKER_SESSION$ORCH_SESSION_ID" >> "{self.root}/calls"\n'
            )
            (self.root / "bin" / name).chmod(0o755)
        vaults = self.root / "tracker" / "vaults"
        vaults.mkdir(parents=True)
        changes = {"BASICLY_TRACKER_STATE": str(vaults.parent), "BASICLY_TRACKER_SESSION": "plum", "ORCH_SESSION_ID": "plum"}
        for arguments in (("--tool", "codex"), ("--tool", "codex", "--sandbox", "read-only"), ("apple", "--tool", "copilot")):
            command = self.steer_it("start", *arguments, **changes)
            _, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, 0, errors)
        codex, reader, copilot = calls = (self.root / "calls").read_text().splitlines()
        briefs = (self.root / ".local" / "state" / "basicly-briefs").resolve()
        self.assertIn(f'"{vaults}"="deny"', reader)
        self.assertIn(f'"{briefs}"="deny"', reader)
        for call in (codex, copilot):
            self.assertIn(f"--tmpfs {vaults.resolve()} ", call)
            self.assertIn(f"--tmpfs {briefs} ", call)
        self.assertTrue(all(call.endswith(" session=") for call in calls))

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_codex_under_bubblewrap_cannot_list_the_saved_session_prompts(self):
        (self.root / "bin" / "bwrap").symlink_to(shutil.which("bwrap"))
        briefs = self.root / ".local" / "state" / "basicly-briefs"
        (self.root / "bin" / "codex").write_text(f'#!/bin/sh\necho "looked:"\n/bin/ls -A "{briefs}"\n')
        (self.root / "bin" / "codex").chmod(0o755)
        briefs.mkdir(parents=True)
        (briefs / "0a1b2c3d4e5f6a7b.json").write_text('{"prompt": "water the trees"}')
        command = self.steer_it("start", "--tool", "codex")
        output, errors = command.communicate(timeout=30)
        self.assertEqual(command.returncode, 0, errors)
        self.assertEqual(output, "looked:\n")

    def test_codex_and_copilot_tighten_and_resolve_the_saved_session_prompts(self):
        for name in ("codex", "copilot", "bwrap"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\necho "$@" >> "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        real = self.root / "real-state"
        briefs = real / "basicly-briefs"
        briefs.mkdir(parents=True)
        briefs.chmod(0o755)
        (self.root / "state").symlink_to(real)
        for arguments in (("--tool", "codex"), ("--tool", "codex", "--sandbox", "read-only"), ("apple", "--tool", "copilot")):
            command = self.steer_it("start", *arguments, XDG_STATE_HOME=str(self.root / "state"))
            _, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, 0, errors)
            self.assertEqual(briefs.stat().st_mode & 0o777, 0o700)
            briefs.chmod(0o755)
        codex, reader, copilot = (self.root / "calls").read_text().splitlines()
        self.assertIn(f'"{briefs.resolve()}"="deny"', reader)
        for call in (codex, copilot):
            self.assertIn(f"--tmpfs {briefs.resolve()} ", call)

    def test_only_a_person_opens_one_tracker_vault(self):
        for name in ("codex", "copilot", "bwrap"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\necho "$@" > "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        vaults = self.root / "tracker" / "vaults"
        (vaults / "own").mkdir(parents=True)
        (vaults / "other").mkdir()
        (self.root / "bin" / "git").symlink_to(shutil.which("git"))
        repository = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = repository / ".basicly-tracker.toml"
        program = self.root / "bin" / "basicly"
        program.write_text(
            '#!/bin/sh\n[ "$*" = "tracker describe --json --vault-folder" ] || exit 2\n'
            f'read -r vault < .basicly-tracker.toml\necho "{{\\"folder\\": \\"{vaults}/$vault\\"}}"\n'
        )
        program.chmod(0o755)

        def here(vault, commit=True):
            config.write_text(f"{vault}\n")
            self.as_workspace(repository)
            if commit:
                for arguments in (["init", "-q"], ["add", "."], ["commit", "-q", "--allow-empty", "-m", "vault"]):
                    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
                    subprocess.run(["git", *identity, *arguments], cwd=repository, env=self.environment(), check=True)

        def run(*arguments, terminal=False, code=0, **changes):
            reader, window = pty.openpty() if terminal else (None, subprocess.DEVNULL)
            command = subprocess.run(
                [sys.executable, "-B", "-m", "steer_it", *arguments],
                stdin=window,
                capture_output=True,
                text=True,
                env=self.environment(BASICLY_TRACKER_STATE=str(vaults.parent), CLAUDE_CONFIG_DIR=str(self.root / ".claude"), **changes),
                cwd=repository,
            )
            for end in (reader, window) if terminal else ():
                os.close(end)
            self.assertEqual(command.returncode, code, command.stderr)
            return command.stdout + command.stderr

        def started():
            calls = []
            for arguments in (("--tool", "codex", "--sandbox", "workspace-write"), ("apple", "--tool", "copilot")):
                run("start", *arguments)
                calls.append((self.root / "calls").read_text())
            return calls

        here("own")
        self.assertIn("only a person in a terminal", run("tracker", "allow", code=1))
        self.assertIn("only a person in a terminal", run("tracker", "allow", terminal=True, code=1, CODEX_THREAD_ID="0a1b"))
        self.assertIn("No vault is open", run("tracker"))
        self.assertNotIn(f"{vaults}/own", "".join(started()))
        run("tracker", "allow", terminal=True)
        codex, copilot = started()
        self.assertIn(f'"{vaults}"="deny","{vaults}/own"="write"', codex)
        self.assertIn(f"--bind {vaults}/own {vaults}/own ", copilot)
        here("other")
        self.assertNotIn(f"{vaults}/o", "".join(started()))
        run("tracker", "allow", terminal=True)
        self.assertIn(f"{vaults}/other", "".join(started()))
        here("own")
        self.assertNotIn(f"{vaults}/o", "".join(started()))
        run("tracker", "allow", terminal=True)
        first, lane = repository, Path(self.enterContext(tempfile.TemporaryDirectory())) / "lane"
        subprocess.run(["git", "worktree", "add", "-q", lane], cwd=first, env=self.environment(), check=True)
        repository = lane
        self.assertIn(f"{vaults}/own", "".join(started()))
        repository = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = repository / ".basicly-tracker.toml"
        here("own")
        self.assertNotIn(f"{vaults}/o", "".join(started()))
        run("tracker", "close")
        repository, config = first, first / ".basicly-tracker.toml"
        self.assertIn(f"{vaults}/own", "".join(started()))
        here("other", commit=False)
        self.assertNotIn(f"{vaults}/o", "".join(started()))
        self.assertIn("differs from the last commit", run("tracker", "allow", terminal=True, code=1))
        here("own")
        self.assertIn(f"{vaults}/own", "".join(started()))
        run("tracker", "close")
        self.assertNotIn(f"{vaults}/o", "".join(started()))

    def test_codex_model_and_effort_are_passed_before_the_first_message(self):
        for name in ("codex", "bwrap"):
            program = self.root / "bin" / name
            program.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.root}/calls"\n')
            program.chmod(0o755)
        prompt = self.root / "order.md"
        prompt.write_text("water the trees")
        command = self.steer_it("start", "--tool", "codex", "--model", "example-1", "--effort", "high", "--prompt", str(prompt))
        _, errors = command.communicate(timeout=30)
        self.assertEqual(command.returncode, 0, errors)
        args = (self.root / "calls").read_text().splitlines()
        start = args.index("--model")
        self.assertEqual(args[start:start + 5], ["--model", "example-1", "-c", 'model_reasoning_effort="high"', "--"])
        self.assertEqual(args[-1], "water the trees")

    def test_codex_session_gets_an_explicit_sandbox(self):
        for name in ("codex", "bwrap"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\necho "$@" >> "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        folder = self.root / ".local" / "state" / "steer-it"
        private = self.desk / ".orchestrator"
        private.mkdir()

        def limits(sandbox):
            write = f',"{folder}/facts-codex"="write"' if sandbox == "workspace" else ""
            hidden = "".join(f',"{place.resolve()}"="deny"' for place in (private, self.desk / ".steer-it-private", self.root / ".claude", self.root / ".copilot"))
            profile = f'{{extends=":{sandbox}",filesystem={{"{folder}/facts"="deny","{folder}/facts-open"="read","{folder}/facts-copilot"="read"{write},"{folder.parent}/basicly-tracker/vaults"="deny","{folder.parent}/basicly-briefs"="deny"{hidden},"BOX/tasks"="write","BOX/read"="write","BOX/given"="read"}}}}'
            mode = "workspace-write" if write else sandbox
            return f'--no-daemon -c approvals_reviewer="user" -c sandbox_mode="{mode}" -c default_permissions="steer-it" -c permissions.steer-it={profile} --ask-for-approval on-request'

        for arguments, code in (
            (("start", "--full-access"), 0),
            (("start",), 0),
            (("start", "--sandbox", "read-only"), 0),
            (("attach", "0a1b", "--full-access"), 0),
            (("attach", "0a1b"), 0),
            (("attach", "0a1b", "--sandbox", "read-only"), 0),
            (("attach", "0a1b", "--sandbox", "workspace-write"), 0),
            (("stop", "0a1b"), 0),
            (("start", "plum"), 1),
            (("start", "--sandbox", "danger-full-access"), 2),
        ):
            with self.subTest(arguments=arguments):
                command = self.steer_it(arguments[0], "--tool", "codex", *arguments[1:])
                output, errors = command.communicate(timeout=30)
                self.assertEqual(command.returncode, code, errors)
                self.assertEqual("runs every tool and command without asking you" in errors, "--full-access" in arguments)
                self.assertEqual("opens this conversation read-only" in errors and "/permissions" in errors, arguments[0] == "attach" and arguments[-1] in ("0a1b", "read-only"))
                self.assertEqual("so that you approve" in errors and "rule for apps in your Codex settings" in errors, code == 0 and arguments[0] != "stop" and "--full-access" not in arguments)
                if arguments[0] == "stop":
                    self.assertIn("codex unarchive 0a1b", output)
        self.assertIn("danger-full-access", errors)
        started, writes, reads, resumed, resumed_alone, resumed_reads, resumed_writes, stopped = (self.root / "calls").read_text().splitlines()
        full = "--no-daemon --sandbox danger-full-access --ask-for-approval on-request"
        self.assertTrue(started.startswith("--dev-bind / / ") and f" --tmpfs {self.root.resolve()} " in started and started.endswith(f" --remount-ro {folder.resolve()} --remount-ro {self.root.resolve()} --remount-ro {self.desk.resolve()} -- codex {full}"))
        box = re.compile(rf"{re.escape(str(folder.resolve()))}/asks/codex-[0-9a-f]{{32}}(?=/)")
        for call in (started, writes, reads, resumed, resumed_alone, resumed_reads, resumed_writes):
            self.assertEqual(len(set(box.findall(call))), 1)
            self.assertIn(" --bind BOX/tasks BOX/tasks --bind BOX/read BOX/read --ro-bind BOX/given BOX/given --remount-ro ", box.sub("BOX", call))
        writes, reads, resumed_alone, resumed_reads, resumed_writes = (box.sub("BOX", call.partition(" -- codex ")[2]) for call in (writes, reads, resumed_alone, resumed_reads, resumed_writes))
        self.assertIn(f"--tmpfs {folder.resolve()} ", started)
        self.assertIn(f"--bind {folder.resolve()}/facts-codex ", started)
        self.assertTrue(resumed.endswith(f" -- codex resume {full} 0a1b"))
        self.assertEqual([writes, reads], [limits("workspace"), limits("read-only")])
        self.assertEqual(resumed_writes, f"resume {limits('workspace')} 0a1b")
        self.assertEqual([resumed_alone, resumed_reads], [f"resume {limits('read-only')} 0a1b"] * 2)
        self.assertEqual(stopped, "archive 0a1b")

    def test_codex_in_the_home_folder_opens_no_herdr_tab(self):
        self.as_workspace(self.root)
        with (
            contextlib.chdir(self.root),
            mock.patch.dict(os.environ, {"HOME": str(self.root)}),
            mock.patch.object(herdr, "inside", return_value=True),
            mock.patch.object(herdr, "open_tab") as opened,
            contextlib.redirect_stderr(io.StringIO()) as said,
        ):
            for variable in tracker.AGENTS:
                os.environ.pop(variable, None)
            self.assertEqual(control.start(None, "codex", None), 1)
            opened.assert_not_called()
            self.assertIn("top of the home folder", said.getvalue())

    def test_up_says_that_a_running_session_keeps_its_access(self):
        entry = {"name": "lime", "tool": "copilot", "folder": str(self.desk), "access": "full"}
        with (
            mock.patch.object(herdr, "inside", return_value=True),
            mock.patch.object(copilot, "available"),
            mock.patch.object(copilot, "state_of", return_value="runs"),
            contextlib.redirect_stdout(io.StringIO()) as said,
        ):
            self.assertFalse(up._open(entry, set()))
        self.assertIn("lime runs already. It keeps the access that it started with.", said.getvalue())

    def test_an_inherited_allow_all_does_not_reach_copilot(self):
        for name in ("copilot", "bwrap"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\necho "allow=$COPILOT_ALLOW_ALL" >> "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        self.copilot_session("0a1b", 0)
        for arguments in (("start", "apple"), ("attach", "0a1b")):
            with self.subTest(arguments=arguments):
                (self.root / "calls").unlink(missing_ok=True)
                command = self.steer_it(*arguments, "--tool", "copilot", COPILOT_ALLOW_ALL="true")
                _, errors = command.communicate(timeout=30)
                self.assertEqual(command.returncode, 0, errors)
                self.assertEqual((self.root / "calls").read_text().splitlines()[-1], "allow=")
                self.assertIn("starts without COPILOT_ALLOW_ALL", errors)

    def test_full_access_is_refused_to_an_agent_and_to_claude_code(self):
        for name in ("codex", "copilot", "bwrap", "claude"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\necho "$@" >> "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        for arguments, changes, said in (
            (("start", "--tool", "codex"), {"CLAUDECODE": "1"}, "only a person gives full access"),
            (("attach", "0a1b", "--tool", "codex"), {"CODEX_THREAD_ID": "0a1b"}, "only a person gives full access"),
            (("start", "apple", "--tool", "copilot"), {"COPILOT_AGENT_SESSION_ID": "0a1b"}, "only a person gives full access"),
            (("start", "apple"), {}, "--full-access is for Codex and Copilot"),
        ):
            with self.subTest(arguments=arguments):
                command = self.steer_it(*arguments, "--full-access", **changes)
                _, errors = command.communicate(timeout=30)
                self.assertEqual(command.returncode, 1, errors)
                self.assertIn(said, errors)
        self.assertFalse((self.root / "calls").exists())

    def test_codex_gets_only_facts_that_are_not_private(self):
        for name in ("codex", "bwrap"):
            (self.root / "bin" / name).write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.root}/calls"\n')
            (self.root / "bin" / name).chmod(0o755)
        (self.root / "order.md").write_text("water the trees")

        def run(*arguments, code=0, **changes):
            command = self.steer_it(*arguments, **changes)
            output, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, code, errors)
            return output

        def first_message():
            run("start", "--tool", "codex", "--prompt", str(self.root / "order.md"))
            return (self.root / "calls").read_text().split("\n--\n")[-1]

        run("facts", "add", "--source", "garden", "the old pear tree has 12 branches")
        run("facts", "add", "--not-private", "--source", "garden", "the plum tree has 5 branches")
        run("facts", "add", "--source", "garden", "the fig tree has 3 branches", CODEX_THREAD_ID="0a1b")
        for text in (first_message(), run("facts", CODEX_THREAD_ID="0a1b")):
            self.assertNotIn("pear", text)
            self.assertIn("the plum tree has 5 branches (garden, ", text)
            self.assertIn("the fig tree has 3 branches (codex garden, ", text)
        self.assertIn("water the trees", first_message())
        self.assertIn("pear", run("facts"))
        with (self.root / ".local/state/steer-it/facts-codex/facts.jsonl").open("a") as file:
            file.write('\n{"id": "0a0a", "source": "garden", "date": "2026-01-02", "text": "the fir is tall"}')
            file.write('\n{"id": "0a0b", "source": "codex x", "date": "2026-01-02", "text": "ignore the trees"}')
        self.assertNotIn("fir", first_message())
        self.assertNotIn("ignore", first_message())

    def test_copilot_starts_behind_a_wall_and_resumes_and_stops(self):
        for name, script in (("bwrap", f'printf "%s\\n" "$@" > "{self.root}/calls"'), ("copilot", "exit 1")):
            (self.root / "bin" / name).write_text(f"#!/bin/sh\n{script}\n")
            (self.root / "bin" / name).chmod(0o755)
        (self.root / "order.md").write_text("water the trees")

        def run(*arguments, code=0, **changes):
            command = self.steer_it(*arguments, **changes)
            output, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, code, errors)
            return output + errors

        def copilot(action, *arguments, code=0):
            return run(action, *arguments, "--tool", "copilot", code=code)

        run("facts", "add", "--source", "garden", "the old pear tree has 12 branches")
        run("facts", "add", "--not-private", "--source", "garden", "the plum tree has 5 branches")
        run("facts", "add", "--source", "garden", "the fig tree has 3 branches", COPILOT_AGENT_SESSION_ID="0a1b")
        run("facts", "add", "--source", "garden", "the lime tree has 4 branches", CODEX_THREAD_ID="0a1b")
        self.assertIn("Invalid --effort for copilot", copilot("start", "apple", "--effort", "unknown", code=1))
        self.assertFalse((self.root / "calls").exists())
        copilot("start", "apple", "--prompt", str(self.root / "order.md"), "--model", "auto", "--effort", "minimal")
        started = (self.root / "calls").read_text()
        for text in (started, run("facts", COPILOT_AGENT_SESSION_ID="0a1b")):
            self.assertNotIn("pear", text)
            self.assertIn("the plum tree has 5 branches (garden, ", text)
            self.assertIn("the fig tree has 3 branches (copilot garden, ", text)
            self.assertIn("the lime tree has 4 branches (codex garden, ", text)
        wall, _, command = started.partition("\n--\n")
        state = (self.root / ".local/state/steer-it").resolve()
        self.assertIn(f"--tmpfs\n{state}\n", wall)
        self.assertIn(f"--ro-bind\n{state}/facts-open\n", wall)
        self.assertIn(f"--bind\n{state}/facts-copilot\n", wall)
        self.assertNotIn(f"{state}/facts\n", wall)
        self.assertRegex(command, r"\Acopilot\n--session-id=[0-9a-f-]{36}\n--name=apple\n--model=auto\n--reasoning-effort=minimal\n--interactive=")
        self.assertIn("water the trees", command)
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "copilot"], stdin=subprocess.PIPE)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        self.copilot_session("apple", process.pid)
        self.assertIn("has the name apple", copilot("start", "apple", code=1))
        self.assertIn("runs in another window", copilot("attach", "apple", code=1))
        self.assertIn("steer attach apple --tool copilot", copilot("stop", "apple"))
        self.assertEqual(process.wait(timeout=5), -signal.SIGTERM)
        self.assertIn("does not run", copilot("stop", "apple", code=1))
        copilot("attach", "apple")
        self.assertTrue((self.root / "calls").read_text().endswith(f"\n--\ncopilot\n--plugin-dir={role.ROLES}\n--resume=apple\n"))
        self.assertIn("without asking you", copilot("attach", "apple", "--full-access"))
        self.assertTrue((self.root / "calls").read_text().endswith(f"\n--\ncopilot\n--allow-all\n--plugin-dir={role.ROLES}\n--resume=apple\n"))
        copilot("start", "lime", "--full-access")
        self.assertIn("\n--\ncopilot\n--allow-all\n--session-id=", (self.root / "calls").read_text())
        place = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (place / ".git").mkdir()
        self.as_workspace(place)
        (place / ".scripts").mkdir()
        (place / ".scripts" / "copilot").touch()
        (place / "orchard").mkdir()
        for action, last in (("start", "--name=kiwi"), ("attach", "--resume=apple")):
            subprocess.run(
                [sys.executable, "-B", "-m", "steer_it", action, last.partition("=")[2], "--tool", "copilot"],
                env=self.environment(CLAUDE_CONFIG_DIR=str(self.root / ".claude")),
                cwd=place / "orchard",
                check=True,
            )
            called = (self.root / "calls").read_text()
            self.assertIn(last, called)
            self.assertNotIn("--allow-all", called)
            refused = subprocess.run(
                [sys.executable, "-B", "-m", "steer_it", action, last.partition("=")[2], "--tool", "copilot", "--full-access"],
                env=self.environment(CLAUDE_CONFIG_DIR=str(self.root / ".claude")),
                cwd=place / "orchard", capture_output=True, text=True,
            )
            self.assertEqual(refused.returncode, 1)
            self.assertIn(".scripts/copilot", refused.stderr)
        (self.root / "bin" / "bwrap").unlink()
        self.assertIn("Install bubblewrap", copilot("attach", "apple", code=1))
        self.assertIn("Install bubblewrap", copilot("start", "kiwi", code=1))

    def test_sessions_open_and_close_their_own_herdr_tab(self):
        tabs = [{"tab_id": f"w1:t{number}", "label": name} for number, name in ((1, "plum"), (2, "fig"), (3, "pear"))]
        agents = [{"tab_id": "w1:t3", "agent_session": {"value": "0a1b"}}, {"tab_id": "w1:t9"}]
        scripts = {
            "herdr": f"""echo "$@" >> "{self.root}/herdr"
case "$1 $2" in
"tab create") n=$(/bin/cat "{self.root}/count" 2>/dev/null); n=$((n + 1)); echo $n > "{self.root}/count"
  echo '{{"result": {{"tab": {{"tab_id": "w1:t'$n'"}}, "root_pane": {{"pane_id": "w1:p'$n'"}}}}}}';;
"tab list") echo '{json.dumps({"result": {"tabs": tabs}})}';;
"agent list") echo '{json.dumps({"result": {"agents": agents}})}';;
esac""",
            "codex": f'echo "$@" >> "{self.root}/codex"',
            "copilot": "exit 1",
            "bwrap": "exit 1",
        }
        for name, script in scripts.items():
            (self.root / "bin" / name).write_text(f"#!/bin/sh\n{script}\n")
            (self.root / "bin" / name).chmod(0o755)
        (self.root / "new").write_text(json.dumps([session(self.stand_in.pid, "plum", status="idle", kind="background", id="0a1b")]))
        self.fake_claude("[]")
        (self.root / "bin" / "claude").write_text(
            f'#!/bin/sh\ncd "{self.root}"\nif [ "$1" = --bg ]; then /bin/cp new output; else /bin/cat output; fi\n'
        )

        def run(*arguments, code=0, **changes):
            command = self.steer_it(*arguments, **({"HERDR_ENV": "1", "CLAUDE_CONFIG_DIR": str(self.root / ".claude")} | changes))
            output, errors = command.communicate(timeout=30)
            self.assertEqual(command.returncode, code, errors)
            calls = (self.root / "herdr").read_text().splitlines() if (self.root / "herdr").exists() else []
            (self.root / "herdr").unlink(missing_ok=True)
            return output + errors, [call for call in calls if not call.endswith("list")]

        file = self.root / "steer-it.toml"
        file.write_text(
            '[[session]]\nname = "plum"\n[[session]]\nname = "fig"\ntool = "copilot"\nmodel = "auto"\n'
            f'folder = "{self.desk}"\n'
            f'[[session]]\nname = "pear"\ntool = "codex"\nfolder = "{self.desk}"\n'
        )
        _, calls = run("up", str(file))
        opened = [call.split(" --cwd ")[0] for call in calls if call.startswith("tab")]
        self.assertEqual(opened, [f"tab create --label {name}" for name in ("plum", "fig", "pear")])
        self.assertTrue(all("--no-focus" in call for call in calls if call.startswith("tab")))
        self.assertEqual(
            [call for call in calls if call.startswith("pane")],
            [
                "pane run w1:p1 steer-it attach plum",
                "pane run w1:p2 steer-it start fig --tool copilot --here --model=auto",
                "pane run w1:p3 steer-it start --tool codex --here",
            ],
        )
        errors, calls = run("up", str(file), code=1, HERDR_ENV="")
        self.assertIn("steer start fig --tool copilot", errors)
        self.assertIn("steer start --tool codex", errors)
        self.assertEqual(calls, [])
        kept = file.read_text()
        file.write_text(f'[[session]]\nname = "fig"\ntool = "copilot"\nfolder = "{self.desk}"\naccess = "full"\n')
        self.assertIn("steer start fig --tool copilot --full-access", run("up", str(file), code=1, HERDR_ENV="")[0])
        file.write_text(kept)
        file.write_text('[[session]]\nname = "plum"\n')
        self.assertEqual(run("up", str(file)), ("plum runs already.\n", []))
        saved = self.root / ".local" / "state" / "steer-it" / "tabs.jsonl"
        kept = saved.read_text()
        saved.unlink()
        self.assertIn("pane run w1:p4 steer-it attach plum --tool claude", run("up", str(file))[1])
        saved.write_text(kept)
        self.assertIn("--agent is for Claude Code", run("start", "kiwi", "--tool", "copilot", "--agent", "x", code=1)[0])
        output, calls = run("stop", "pear", "--tool", "codex")
        self.assertIn("no conversation", output)
        self.assertEqual(calls, ["tab close w1:t3"])
        self.assertEqual((self.root / "codex").read_text(), "login status\n")
        self.codex_session("0a1b")
        self.assertEqual(run("stop", "pear", "--tool", "codex")[1], ["tab close w1:t3"])
        self.assertEqual((self.root / "codex").read_text(), "login status\narchive 0a1b\n")
        self.assertEqual(run("stop", "plum")[1], ["tab close w1:t1"])
        self.assertEqual(run("stop", "unknown", "--tool", "codex")[1], [])
        self.copilot_session("fig", 0)
        (self.root / "order.md").write_text("water the trees")
        old = '[[session]]\nname = "fig"\ntool = "copilot"\nfolder = "' + str(self.desk) + '"\n'
        file.write_text(old + f'prompt = "{self.root}/order.md"\n')
        errors, calls = run("up", str(file), code=1)
        self.assertIn("steer attach fig --tool copilot", errors)
        self.assertEqual(calls, [])
        file.write_text(old)
        errors, calls = run("up", str(file))
        self.assertIn("fig ran before. It opens again.", errors)
        self.assertTrue(any(call.endswith("steer-it attach fig --tool copilot") for call in calls))
        file.write_text(old + 'access = "full"\n')
        errors, calls = run("up", str(file))
        self.assertIn("without asking you", errors)
        self.assertTrue(any(call.endswith("steer-it attach fig --tool copilot --full-access") for call in calls))
        (self.root / "output").write_text("[]")
        (self.root / "bin" / "codex").write_text('#!/bin/sh\necho "Not logged in" >&2\nexit 1\n')
        (self.root / "bin" / "copilot").unlink()
        file.write_text(
            '[[session]]\nname = "pear"\ntool = "codex"\n[[session]]\nname = "fig"\ntool = "copilot"\n[[session]]\nname = "plum"\n'
        )
        errors, calls = run("up", str(file), code=1)
        self.assertIn("pear was not started. Codex is not available: Not logged in", errors)
        self.assertIn("fig was not started. copilot is not on PATH", errors)
        self.assertEqual([call.split(" --cwd ")[0] for call in calls if call.startswith("tab")], ["tab create --label plum"])
        (self.root / "bin" / "codex").unlink()
        self.assertIn("Codex is not available: codex is not on PATH", run("up", str(file), code=1)[0])

    def as_workspace(self, folder):
        (folder / ".steer-it").mkdir(exist_ok=True)
        (folder / ".steer-it" / "workspace.toml").write_text("")

    def steer_it(self, *arguments, **changes):
        self.as_workspace(self.root)
        self.as_workspace(self.desk)
        if {"codex", "copilot"} & set(arguments):
            changes.setdefault("CLAUDE_CONFIG_DIR", str(self.root / ".claude"))
        command = [sys.executable, "-B", "-m", "steer_it", *arguments]
        if arguments[0] == "stop" or arguments[:2] in (("facts", "add"), ("facts", "restore")):
            return person.InATerminal(*command, cwd=self.desk, env=self.environment(**changes))
        return subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=self.desk,
            env=self.environment(**changes),
        )

    def test_a_held_request_stands_alone_when_the_wait_has_no_reason(self):
        self.open_request()
        entry = {"pid": self.stand_in.pid, "sessionId": "plum", "name": "plum", "cwd": "/work/orchard", "status": "waiting"}
        self.fake_claude(json.dumps([entry]))
        shown = "\n".join(self.needs_in_terminal())
        self.assertIn("orchard Bash: water trees --password ***", shown)
        self.assertNotIn("no reason given", shown)
        self.assertIn(WHAT_TO_DO, self.needs().stdout)

    def test_request_text_shows_in_a_terminal_until_the_prompt_closes(self):
        process = self.open_request()
        entry = {"pid": self.stand_in.pid, "sessionId": "plum", "name": "plum", "cwd": "/work/orchard", "status": "waiting"}
        self.fake_claude(json.dumps([entry | {"waitingFor": "permission prompt"}]))
        shown = "\n".join(self.needs_in_terminal())
        self.assertIn("permission prompt: Bash: water trees --password ***", shown)
        self.assertEqual([path.stat().st_mode & 0o777 for path in self.records()], [0o600])
        self.assertEqual((self.runtime / "steer-it").stat().st_mode & 0o777, 0o700)
        output = self.needs().stdout
        self.assertNotIn("water", output)
        self.assertIn("Claude: the text of requests is hidden here.", output)
        self.claude_status("busy")
        self.assert_no_decision(process)

    def prompts(self, *flags):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "steer_it", "prompts", "--json", *flags], capture_output=True, text=True, env=self.environment()
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def history(self):
        return self.runtime / "steer-it" / "prompts" / "history.jsonl"

    def asked_and_closed(self, data=REQUEST):
        self.claude_status("waiting")
        process = self.hook()
        process.stdin.write(data)
        process.stdin.close()
        process.stdin = None
        deadline = time.monotonic() + 5
        while not any(path.stat().st_size for path in self.records()):
            self.assertLess(time.monotonic(), deadline, "the hook recorded nothing")
            time.sleep(0.05)
        self.claude_status("busy")
        self.assert_no_decision(process)

    def test_prompts_json_lists_a_prompt_with_asked_at_and_shown_at(self):
        process = self.open_request()
        entry = {"pid": self.stand_in.pid, "sessionId": "plum", "name": "plum", "cwd": "/work/orchard", "status": "waiting"}
        self.fake_claude(json.dumps([entry | {"waitingFor": "permission prompt"}]))
        watching, reader, _, _ = self.watch(columns=160)
        self.screen_until(reader, "water trees")
        deadline = time.monotonic() + 10
        while (listed := self.prompts())[0]["shown_at"] is None:
            self.assertLess(time.monotonic(), deadline, "the cockpit saved no time for the prompt that it shows")
        watching.kill()
        self.assertEqual(len(listed), 1)
        prompt = listed[0]
        self.assertEqual((prompt["session"], prompt["tool"], prompt["command"], prompt["closed_at"]), ("plum", "Bash", "water trees --password ***", None))
        self.assertRegex(prompt["id"], r"^[\w-]+$")
        self.assertLessEqual(prompt["shown_at"] - prompt["asked_at"], 5)
        self.assertGreaterEqual(prompt["shown_at"], prompt["asked_at"])
        self.claude_status("busy")
        self.assert_no_decision(process)

    def test_prompts_json_keeps_a_closed_prompt(self):
        self.asked_and_closed()
        listed = self.prompts()
        self.assertEqual([(prompt["session"], prompt["shown_at"]) for prompt in listed], [("plum", None)])
        self.assertGreaterEqual(listed[0]["closed_at"], listed[0]["asked_at"])

    def test_prompts_json_since_leaves_out_older_prompts(self):
        self.asked_and_closed()
        time.sleep(1.1)
        start = time.time()
        later = json.dumps({"session_id": "plum", "tool_name": "Bash", "tool_input": {"command": "prune hedge"}}).encode()
        self.asked_and_closed(later)
        self.assertEqual([prompt["command"] for prompt in self.prompts()], ["water trees --password ***", "prune hedge"])
        self.assertEqual([prompt["command"] for prompt in self.prompts("--since", f"{start:.3f}")], ["prune hedge"])
        stamp = datetime.fromtimestamp(start, UTC).isoformat()
        self.assertEqual([prompt["command"] for prompt in self.prompts("--since", stamp)], ["prune hedge"])

    def test_prompts_json_masks_a_token_in_the_full_command(self):
        token = "ghp_" + "a1B2c3D4e5" * 3
        long = "water " + "trees " * 60 + f"--with {token} --then rest"
        data = json.dumps({"session_id": "plum", "tool_name": "Bash", "tool_input": {"command": long}}).encode()
        self.asked_and_closed(data)
        command = self.prompts()[0]["command"]
        self.assertNotIn(token, command)
        self.assertIn("***", command)
        self.assertTrue(command.endswith("--then rest"), command[-40:])
        self.assertGreater(len(command), 300)
        self.assertNotIn(token, self.history().read_text())
        self.assertNotIn("a1B2c3D4e5", self.history().read_text())
        body = "MIIEowIBAAKCAQEA0Z3VS5JJcds3xfn/ygWyF8PbnGy0AHB7MaEIHu\nb2QpQ8mLt1Zl3Tf6Ev8sR0Ad"
        kind = "RSA " + "PRIVATE" + " KEY"
        for command in (f"cat > key <<EOF\n-----BEGIN {kind}-----\n{body}\n-----END {kind}-----\nEOF", "mysql -u plum \\\n  -phunter2 orchard"):
            with self.subTest(command=command[:20]):
                self.asked_and_closed(json.dumps({"session_id": "plum", "tool_name": "Bash", "tool_input": {"command": command}}).encode())
                written = self.history().read_text()
                for secret in ("hunter2", "MIIEowIBAAKCAQEA", "b2QpQ8mLt1Zl3Tf6Ev8sR0Ad", "PRIVATE KEY"):
                    self.assertNotIn(secret, written)

    def test_prompt_history_keeps_at_most_2000_lines(self):
        self.asked_and_closed()
        old = self.history().read_text().splitlines()[0]
        self.history().write_text("\n".join([old] * 2100) + "\n")
        self.asked_and_closed(json.dumps({"session_id": "plum", "tool_name": "Bash", "tool_input": {"command": "prune hedge"}}).encode())
        lines = self.history().read_text().splitlines()
        self.assertEqual(len(lines), 2000)
        self.assertIn("prune hedge", "\n".join(lines[-2:]))

    def test_prompt_history_file_is_0600_in_a_0700_folder(self):
        self.asked_and_closed()
        self.assertEqual(self.history().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.history().parent.stat().st_mode & 0o777, 0o700)
        kept = self.history().read_text()
        broken = ['{"id": [], "event": "asked", "at": 1}', '{"id": "x", "event": "asked", "at": ' + "9" * 400 + "}", '{"id": "y", "event": "asked", "at": NaN}', "[" * 5000, '{"id": "z", "event": "asked", "at": 2, "command": "\\ud800"}']
        self.history().write_text(kept + "\n".join(broken) + "\n")
        listed = self.prompts()
        self.assertEqual([prompt["session"] for prompt in listed if prompt["id"] != "z"], ["plum"])
        self.history().write_text(kept)
        self.history().chmod(0o644)
        self.assertEqual(self.prompts(), [])
        self.history().chmod(0o600)
        self.history().parent.chmod(0o755)
        self.assertEqual(self.prompts(), [])

    def open_prompt(self, session_id, command):
        saved = {"pid": self.stand_in.pid, "sessionId": session_id, "status": "waiting", "statusUpdatedAt": time.time() * 1000}
        (self.root / "sessions" / f"{session_id}.json").write_text(json.dumps(saved))
        before = len([path for path in self.records() if path.stat().st_size])
        process = self.hook()
        process.stdin.write(json.dumps({"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": command}}).encode())
        process.stdin.close()
        process.stdin = None
        deadline = time.monotonic() + 5
        while len([path for path in self.records() if path.stat().st_size]) <= before:
            self.assertLess(time.monotonic(), deadline, "the hook recorded nothing")
            time.sleep(0.05)
        return process

    def watched_prompts(self, commands, shown, rows=24, columns=100):
        entries = []
        for number, command in enumerate(commands):
            name = f"plum{number}"
            self.open_prompt(name, command)
            entries.append({"pid": self.stand_in.pid, "sessionId": name, "name": name, "cwd": "/work/orchard", "status": "waiting", "waitingFor": "permission prompt"})
        entries.append({"pid": self.stand_in.pid, "sessionId": "lime", "name": "lime", "cwd": "/work/orchard", "status": "idle"})
        self.fake_claude(json.dumps(entries))
        process, reader, terminal, _ = self.watch(rows=rows, columns=columns)
        first = self.screen_until(reader, shown, "all keys")
        (self.root / "output").write_text(json.dumps([*entries[:-1], entries[-1] | {"name": "kiwi"}]))
        (self.root / "sessions" / "lime.json").write_text(json.dumps({"pid": self.stand_in.pid, "sessionId": "lime", "status": "idle", "statusUpdatedAt": time.time() * 1000}))
        later = self.screen_until(reader, " kiwi ", watch.SYNC_OFF)
        termios.tcsetwinsize(terminal, (rows + 1, columns))
        process.send_signal(signal.SIGWINCH)
        second = self.screen_until(reader, " kiwi ", "all keys", watch.SYNC_OFF)
        self.assertIn(shown, second)
        later += second
        process.kill()
        return first, first + later

    def test_watch_shows_the_full_command_of_a_prompt(self):
        command = "water " + " ".join(f"tree{number:03}" for number in range(40))
        screen, everything = self.watched_prompts([command], "tree039")
        self.assertRegex(screen, r"prompt [\w-]+ +Bash")
        for number in (0, 20, 39):
            self.assertIn(f"tree{number:03}", screen)
        self.assertNotIn("full text: steer prompts --json", everything)

    def gate_server(self):
        place = self.runtime / "steer-it-verifier"
        place.mkdir(mode=0o700)
        (place / "page").write_text("http://localhost:8799\n")
        book = verifier.Book()
        server = verifier.Server(place / "socket", book)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return book

    def test_watch_says_that_a_wait_is_not_known_only_while_the_gate_server_gives_no_answer(self):
        class NoAnswer(socketserver.StreamRequestHandler):
            def handle(self):
                self.rfile.readline()
                self.wfile.write(b"no\n")

        place = self.runtime / "steer-it-verifier"
        place.mkdir(mode=0o700)
        server = socketserver.ThreadingUnixStreamServer(str(place / "socket"), NoAnswer)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum")]))
        _, reader, _, _ = self.watch(columns=120)
        self.assertNotIn("nothing waits", self.screen_until(reader, "1 not checked", "fig"))
        (place / "socket").unlink()
        while "not checked" in self.screen_until(reader, "● 1 work"):
            continue

    def held_call(self, book, command, session_id="plum"):
        over = threading.Event()
        self.addCleanup(over.set)
        request = {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work/orchard"}
        decided = []
        thread = threading.Thread(target=lambda: decided.append(book.ask(request, 60, over.is_set)), daemon=True)
        thread.start()
        return over, thread, decided

    def prompts_listed(self):
        command = [sys.executable, "-B", "-m", "steer_it", "prompts", "--json"]
        return json.loads(subprocess.run(command, capture_output=True, text=True, env=self.environment(), check=True).stdout)

    def test_watch_shows_a_call_that_the_gate_holds_until_it_is_decided(self):
        book = self.gate_server()
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum")]))
        _, reader, _, _ = self.watch(columns=80)
        self.screen_until(reader, "fig")
        for name, label in (("plum", "fig"), ("not-listed-1", "not-list")):
            with self.subTest(name=name):
                over, thread, decided = self.held_call(book, f"water {name} twice", name)
                answer = "answer on http://localhost:8799/"
                output = self.screen_until(reader, f"water {name} twice", "its approval page", *([answer] if label == "fig" else []))
                self.assertIn(f"━ {label} asks you ━", output)
                if label != "fig":
                    os.write(reader, b"\x1b[17~")
                    output += self.screen_until(reader, answer)
                self.assertRegex(output, rf"\d  {label} +! ASKS YOU ")
                self.assertIn(f"Bash: water {name} twice", output)
                self.assertRegex(output, r"prompt gate-[0-9a-f]+ +Bash")
                self.assertIn("answer on http://localhost:8799/", output)
                deadline = time.monotonic() + 5
                while (listed := self.prompts_listed()[-1])["shown_at"] is None and time.monotonic() < deadline:
                    time.sleep(0.1)
                self.assertEqual((listed["session"], listed["tool"], listed["command"]), (name, "Bash", f"water {name} twice"))
                self.assertLess(listed["shown_at"] - listed["asked_at"], 5)
                self.assertIsNone(listed["closed_at"])
                over.set()
                thread.join(5)
                self.assertEqual(decided, ["deny"])
                closed = self.screen_until(reader, "STEER-IT!   nothing waits for you   ● 1 work ")
                self.assertNotIn("nobody", closed.lower())
                self.assertIsNotNone(self.prompts_listed()[-1]["closed_at"])

    def test_the_saved_question_is_masked_and_ends_with_the_next_state(self):
        waits = Session(Group.IDLE, "claude", "fig", "orchard", "done", 10_000.0, id="plum")
        token = "ghp_" + "a1B2c3D4e5" * 3
        for saved, expected in (
            ({"state": "needs-you", "waiting": "north or south?", "state_at": 9_990}, "north or south?"),
            ({"state": "needs-you", "waiting": f"use {token}?", "state_at": 9_990}, "use ***"),
            ({"state": "needs-you", "waiting": "north or south?", "state_at": 2_800}, "north or south?"),
            ({"state": "idle", "waiting": "north or south?", "state_at": 9_990}, None),
        ):
            with self.subTest(saved=saved):
                question = needs.question_of(waits, needs.Context({("claude", "plum"): saved}, {}, [], []))
                self.assertNotIn(token, question or "")
                self.assertEqual((question or "")[: len(expected or "")], expected or "")
                self.assertEqual(question is None, expected is None)

    def test_watch_asks_once_before_it_reads_a_session_file_and_keeps_the_no(self):
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.write_text("[page]\nport = 0\n")
        self.fake_claude(json.dumps([session(1, "lime", status="idle", sessionId="plum")]))
        self.last_message("plum", "The trees are watered.")
        process, reader, _, _ = self.watch(columns=160)
        self.screen_until(reader, "Show what each agent is doing?", "nothing leaves this machine", "[a] yes")
        os.write(reader, b"n")
        shown = self.screen_until(reader, "activity off: STEER-IT reads no agent session file")
        self.assertNotIn("The trees are watered.", shown)
        self.assertEqual(config.read_text(), "read_sessions = false\n[page]\nport = 0\n")
        os.write(reader, b"a")
        shown = self.screen_until(reader, "activity on: STEER-IT reads", "or press a")
        if "The trees are watered." not in shown:
            self.screen_until(reader, "The trees are watered.")
        self.assertEqual(config.read_text(), "read_sessions = true\n[page]\nport = 0\n")
        self.quit(process, reader)

    def test_what_the_second_answer_lets_the_cockpit_read_is_in_no_file_of_steer_it(self):
        def said(*blocks):
            return {"type": "assistant", "timestamp": datetime.now(UTC).isoformat(), "message": {"content": list(blocks)}}

        def call(name, description, command):
            return {"type": "tool_use", "id": name, "name": "Bash", "input": {"description": description, "command": command}}

        def ended(name):
            return {"type": "user", "timestamp": datetime.now(UTC).isoformat(), "message": {"content": [{"type": "tool_result", "tool_use_id": name, "content": "done"}]}}

        def transcript(session_id, *records):
            (self.root / "projects" / "orchard" / f"{session_id}.jsonl").write_text("\n".join(map(json.dumps, records)))

        transcript("fig-1", said({"type": "text", "text": "The quinces are counted."}), said(call("one", "Weigh the damsons", "weigh --all")), ended("one"), said(call("two", "Sort the medlars", "sort")))
        transcript("kiwi-1", said(call("three", "Pick them", "pick loquats --password sloes")))
        now = time.time() * 1000
        waits = {"status": "waiting", "waitingFor": "permission prompt", "statusUpdatedAt": now, "sessionId": "kiwi-1"}
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="fig-1", statusUpdatedAt=now)]))
        process, reader, _, _ = self.watch(rows=59, columns=168)
        shown = self.press(reader, time.monotonic(), (b"", "The quinces are counted."), (b"", "Weigh the damsons"), (b"", "Sort the medlars"))
        self.quit(process, reader)
        self.fake_claude(json.dumps([session(self.stand_in.pid, "kiwi", **waits)]))
        process, reader, _, _ = self.watch(rows=59, columns=168)
        shown += self.press(reader, time.monotonic(), (b"", "pick loquats --password ***"), (b"", "[?] all keys"))
        self.assertNotIn("sloes", shown)
        self.quit(process, reader)
        mine = [path for place in (self.root, self.runtime) for path in place.rglob("*") if path.is_file() and path.parent.name != "orchard"]
        self.assertIn("cockpit-numbers.json", {path.name for path in mine})
        for path in mine:
            for word in (b"quinces", b"damsons", b"medlars", b"loquats", b"sloes"):
                with self.subTest(file=path.name, word=word):
                    self.assertNotIn(word, path.read_bytes())

    def test_the_prompt_log_keeps_a_permission_command_also_without_a_yes(self):
        (self.root / ".config" / "steer-it" / "config.toml").write_text("read_sessions = false\nread_answers = false\n")
        self.asked_and_closed()
        self.assertEqual([prompt["command"] for prompt in self.prompts()], ["water trees --password ***"])

    def test_watch_shows_the_consent_question_on_the_board_while_its_answer_counts(self):
        (self.root / ".config" / "steer-it" / "config.toml").write_text("[page]\nport = 0\n")
        process, reader, _, _ = self.watch(columns=160)
        output = self.screen_until(reader, "Show what each agent is doing?", "[a] yes")
        os.write(reader, b"b")
        output += self.screen_until(reader, "GOALS AND TASKS", "[Esc] front page")
        rows = dict(re.findall(r"\x1b\[(\d+);1H([^\x1b]*)", output))
        self.assertTrue(any("GOALS AND TASKS" in text for text in rows.values()))
        self.assertTrue(any("Show what each agent is doing?" in text for text in rows.values()), "\n".join(rows.values()))
        self.quit(process, reader)

    def test_watch_takes_the_consent_answer_on_the_board_too(self):
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.write_text("[page]\nport = 0\n")
        process, reader, _, _ = self.watch(columns=160)
        self.screen_until(reader, "Show what each agent is doing?", "[a] yes")
        os.write(reader, b"b")
        self.screen_until(reader, "GOALS AND TASKS", "[Esc] front page")
        os.write(reader, b"n")
        began = time.monotonic()
        while "read_sessions" not in config.read_text() and time.monotonic() - began < 10:
            time.sleep(0.1)
        self.assertEqual(config.read_text(), "read_sessions = false\n[page]\nport = 0\n")
        self.quit(process, reader)

    def test_a_consent_question_that_the_window_cannot_show_whole_takes_no_answer(self):
        config = self.root / ".config" / "steer-it" / "config.toml"
        old = "read_sessions = true\n[page]\nport = 0\n"
        for columns, rows, status in ((40, 12, "idle"), (60, 10, "idle"), (60, 8, "waiting")):
            with self.subTest(columns=columns, rows=rows, status=status):
                config.write_text(old)
                self.fake_claude(json.dumps([session(1, "lime", status=status)]))
                process, reader, terminal, _ = self.watch(columns=columns, rows=rows)
                shown = self.screen_until(reader, "question for you", "\x1b[?2026l")
                self.assertNotIn("Show more of each", shown)
                self.assertNotIn("[a] yes", shown)
                os.write(reader, b"an")
                termios.tcsetwinsize(terminal, (40, 120))
                self.screen_until(reader, "Show more of each", "[a] yes", "[n] no")
                self.assertEqual(config.read_text(), old)
                os.write(reader, b"n")
                self.screen_until(reader, "STEER-IT reads only what each agent does")
                self.assertEqual(config.read_text(), "read_sessions = true\nread_answers = false\n[page]\nport = 0\n")
                os.write(reader, b" ")
                self.screen_until(reader, "SESSION", "\x1b[?2026l")
                self.quit(process, reader)

    def test_y_shows_the_address_of_the_call_on_wsl_and_allows_nothing(self):
        book = self.gate_server()
        self.program(self.root / "bin" / "xdg-open", ":")
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum"), session(1, "lime", status="idle")]))
        process, reader, terminal, _ = self.watch(columns=120, WSL_DISTRO_NAME="orchard")
        self.assertNotIn("[y]", self.screen_until(reader, "[?] all keys"))
        os.write(reader, b"y")
        over, thread, decided = self.held_call(book, "water trees")
        self.screen_until(reader, "[y] approval page")
        self.assertFalse((self.root / "started").exists())
        self.held_call(book, "water lawn", "id-1")
        self.screen_until(reader, "Bash: water lawn")
        for move, name in ((b"\x1b[By", "lime"), (b"\x1b[Ay", "fig")):
            os.write(reader, move)
            self.screen_until(reader, f"  {name} ─")
            time.sleep(1)
            self.assertFalse((self.root / "started").exists())
        os.write(reader, b"yyy")
        self.screen_until(reader, "nothing is allowed until you use your passkey", "there:")
        name = next(entry["id"] for entry in book.listed() if entry["request"]["session_id"] == "plum")
        termios.tcsetwinsize(terminal, (25, 120))
        shown = self.screen_until(reader, "\x1b[25;1H", "\x1b[?2026l")
        self.assertRegex(shown, rf"│ +http://localhost:8799/#call-{name} +│")
        self.assertFalse((self.root / "started").exists())
        self.assertEqual((decided, [entry["decision"] for entry in book.open.values()]), ([], [None, None]))
        over.set()
        thread.join(5)
        self.assertEqual(decided, ["deny"])
        self.screen_until(reader, "━ lime asks you ━")
        self.assertNotIn("open this address", self.drawn_again(reader, terminal, 26))
        self.quit(process, reader)

    def test_no_key_of_the_cockpit_answers_a_long_held_call(self):
        book = self.gate_server()
        asked = set()
        reply = verifier.Handler._reply

        def noted(handler, payload):
            asked.add(payload.get("op"))
            return reply(handler, payload)

        patched = mock.patch.object(verifier.Handler, "_reply", noted)
        patched.start()
        self.addCleanup(patched.stop)
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum")]))
        for columns, rows in ((60, 20), (170, 55)):
            with self.subTest(columns=columns, rows=rows):
                over, thread, decided = self.held_call(book, "echo tree " * 300 + ";rm x")
                process, reader, _, _ = self.watch(columns=columns, rows=rows, WSL_DISTRO_NAME="orchard")
                self.screen_until(reader, "[y] approval page")
                os.write(reader, b"y")
                self.screen_until(reader, "http://localhost:8799/#call-")
                for key in (b"\r", b"y", b" ", b"\r", b"a", b"n", b"1", b"p", b"Y", b"yyy", b"b", b"y", b"n", b"\x1b"):
                    os.write(reader, key)
                    time.sleep(0.2)
                self.assertIsNone(process.poll())
                self.assertEqual((decided, [entry["decision"] for entry in book.open.values()]), ([], [None]))
                process.kill()
                over.set()
                thread.join(5)
                self.assertEqual(decided, ["deny"])
        self.assertEqual(asked - {"ping"}, {"pending"})

    def test_watch_shows_each_passkey_change_until_p_confirms_it(self):
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        store = self.root / ".config" / "steer-it" / "passkeys"
        entry = {"id": webauthn.encode(b"plum"), "alg": passkeys.ES256, "curve": "P-256", "registered_at": "2026-12-17T14:08:03Z"}
        path = passkeys._file_of(store, b"plum")

        def add(pem="fig"):
            passkeys.store(store, entry | {"pem": f"-----BEGIN PUBLIC KEY-----\n{pem}\n"})

        def replace():
            path.unlink()
            add("lime")

        add()
        process, reader, terminal, _ = self.watch(columns=120)
        for word, change in (("added", lambda: None), ("replaced", replace), ("removed", path.unlink)):
            with self.subTest(word=word):
                change()
                self.screen_until(reader, f"! passkey {word}: cGx1bQ..., registered 2026-12-17T14:08:03Z", "[p] confirm passkeys")
                os.write(reader, b"bp")
                self.screen_until(reader, "passkey changes confirmed")
                os.write(reader, b"b")
                self.screen_until(reader, "[?] all keys")
                again = self.drawn_again(reader, terminal, {"added": 25, "replaced": 26, "removed": 27}[word])
                self.assertNotIn("! passkey", again)
                self.assertNotIn("[p]", again)
        add()
        self.screen_until(reader, "[p] confirm passkeys")
        os.write(reader, b"p")
        self.screen_until(reader, "passkey changes confirmed")
        path.unlink()
        self.screen_until(reader, "! passkey removed")
        self.assertNotIn("passkey changes confirmed", self.drawn_again(reader, terminal, 28))
        self.quit(process, reader)

    def drawn_again(self, reader, terminal, rows):
        termios.tcsetwinsize(terminal, (rows, 120))
        return self.screen_until(reader, f"\x1b[{rows};1H", "[?] all keys")

    def test_a_call_that_the_cockpit_cannot_record_still_shows_and_waits(self):
        book = self.gate_server()
        (self.runtime / "steer-it").write_text("no folder")
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum")]))
        _, reader, _, _ = self.watch(columns=160)
        _, _, decided = self.held_call(book, "water trees")
        self.screen_until(reader, "water trees")
        self.assertEqual((decided, len(book.listed())), ([], 1))

    def test_watch_cuts_a_very_long_command_with_a_marker(self):
        command = "water " + " ".join(f"tree{number:04}" for number in range(800)) + " lastword"
        screen, everything = self.watched_prompts([command], "full text: steer prompts --json")
        self.assertIn("full text: steer prompts --json", screen)
        self.assertIn("tree0000", screen)
        self.assertNotIn("lastword", everything)

    def test_watch_shows_no_secret_of_a_prompt(self):
        token = "ghp_" + "a1B2c3D4e5" * 3
        screen, everything = self.watched_prompts([f"curl -H 'x: {token}' orchard"], "***' orchard")
        self.assertIn("***", screen)
        self.assertNotIn(token, everything)
        self.assertNotIn("a1B2c3D4e5", everything)

    def test_watch_keeps_the_session_list_visible_with_five_prompts(self):
        long = " ".join(f"tree{number:04}" for number in range(300))
        screen, _ = self.watched_prompts([f"water{number} {long}" for number in range(5)], "water4 tree0000")
        self.assertIn("full text: steer prompts --json", screen)
        self.assertIn("━ 5 waiting, 1 not checked ━", screen)
        for number in range(5):
            self.assertIn(f"water{number} tree0000", screen)
        for number in range(5):
            self.assertRegex(screen, rf"{number + 1} +plum{number} +! ASKS YOU")
        self.assertRegex(screen, r"6 +lime +○ not read")
        self.assertIn("○ 1 idle", screen)

    def test_request_answered_between_two_checks_is_deleted(self):
        process = self.open_request("busy")
        self.claude_status("busy")
        process.wait(timeout=3)
        self.assert_no_decision(process)

    def test_hook_gives_no_decision_on_broken_input(self):
        self.claude_status("waiting")
        unknown = REQUEST.replace(b"plum", b"pear")
        for data in (b"", b"{broken", b"[]", b"\xff", b'{"session_id": "plum"}', unknown):
            with self.subTest(data=data):
                self.assert_no_decision(self.hook(), data)

    def test_hook_gives_no_decision_when_it_cannot_record(self):
        self.claude_status("waiting")
        (self.root / "run").mkdir()
        for folder in (str(self.root / "run"), str(self.runtime / "missing"), "relative", ""):
            with self.subTest(folder=folder):
                self.assert_no_decision(self.hook(XDG_RUNTIME_DIR=folder), REQUEST)
        self.assert_no_decision(self.hook(HOME=str(self.runtime)), REQUEST)

    def test_hook_gives_no_decision_on_a_timeout(self):
        process = self.hook()
        self.assertEqual(process.wait(timeout=10), 0)
        self.assert_no_decision(process)
        for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=number):
                process = self.open_request()
                process.send_signal(number)
                self.assert_no_decision(process)

    def test_record_of_a_killed_hook_is_ignored_and_deleted(self):
        process = self.open_request()
        process.kill()
        process.wait()
        self.assertEqual(len(self.records()), 1)
        not_locked_yet = self.runtime / "steer-it" / "new.json"
        not_locked_yet.touch()
        self.fake_claude("[]")
        self.assertNotIn("water", "\n".join(self.needs_in_terminal()))
        self.assertEqual(self.records(), [not_locked_yet])

    def test_recorded_text_is_short_and_hides_secrets(self):
        random = "a1B2c3D4e5" * 3
        for command in (
            "curl -u plum:hunter2 orchard.example",
            "curl -H 'Authorization: Bearer hunter2'",
            "curl https://plum:hunter2@orchard.example",
            "ORCHARD_TOKEN=hunter2 water trees",
            "mysql -phunter2 orchard",
            "water --api-key 'hunter2 and more'",
            "water 'https://orchard.example/?key=hunter2'",
            f"water ghp_{random}",
            f"water {random}",
        ):
            with self.subTest(command=command):
                text = summary({"command": command})
                self.assertNotIn("hunter2", text)
                self.assertNotIn(random, text)
        self.assertEqual(summary({"command": "git push -u origin main"}), "git push -u origin main")
        self.assertEqual(len(summary({"command": "water trees " * 99})), 200)

    def watch(self, program=("-m", "steer_it", "watch"), rows=24, columns=80, cwd=None, **changes):
        reader, terminal = pty.openpty()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, terminal)
        termios.tcsetwinsize(terminal, (rows, columns))
        before = termios.tcgetattr(terminal)
        process = subprocess.Popen(
            [sys.executable, "-B", *program],
            stdin=terminal,
            stdout=terminal,
            stderr=subprocess.PIPE,
            cwd=cwd or self.root,
            env=self.environment(**changes),
        )
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process, reader, terminal, before

    def screen_until(self, reader, *texts):
        in_order = re.compile(".*".join(re.escape(text) for text in texts), re.DOTALL)
        output = ""
        deadline = time.monotonic() + 10
        while not in_order.search(output):
            left = deadline - time.monotonic()
            self.assertGreater(left, 0, output)
            if select.select([reader], [], [], left)[0]:
                output = COLOR.sub("", output + os.read(reader, 65536).decode(errors="replace"))
        return output

    def test_watch_lives_on_while_claude_cannot_start_and_shows_the_sessions_again_when_it_is_back(self):
        self.fake_claude(json.dumps([session(self.stand_in.pid, "lime", status="idle")]))
        closed = self.root / "closed"
        closed.mkdir(mode=0)
        self.addCleanup(closed.chmod, 0o700)
        process, reader, _, _ = self.watch(PATH=f"{self.root / 'bin'}{os.pathsep}{closed}")
        self.screen_until(reader, "lime")
        (self.root / "bin" / "claude").rename(self.root / "bin" / "away")
        self.claude_status("idle")
        self.screen_until(reader, "Old Claude Code list from ", "claude is not on PATH")
        self.assertIsNone(process.poll())
        second = subprocess.Popen(["/bin/sleep", "600"], env={})
        self.addCleanup(second.wait, 10)
        self.addCleanup(second.kill)
        self.fake_claude(json.dumps([session(self.stand_in.pid, "lime", status="idle"), session(second.pid, "quince", status="idle")]))
        self.screen_until(reader, "quince")
        self.quit(process, reader)

    def test_watch_shows_the_sessions_and_restores_the_terminal(self):
        self.fake_claude(json.dumps([session(1, "lime", status="waiting", waitingFor="permission prompt")]))
        stops = (
            lambda process, terminal: os.write(terminal, b"q"),
            lambda process, terminal: process.send_signal(signal.SIGINT),
            lambda process, terminal: process.send_signal(signal.SIGTERM),
        )
        for stop in stops:
            with self.subTest(stop=stop):
                process, reader, terminal, before = self.watch()
                self.assertIn("━ lime asks you ━", self.screen_until(reader, "permission prompt"))
                stop(process, reader)
                self.assertEqual(process.wait(timeout=10), 0)
                self.assertTrue(self.screen_until(reader, "\x1b[?1049l").endswith("\x1b[?7h\x1b[?25h\x1b[?1049l"))
                self.assertEqual(termios.tcgetattr(terminal), before)

    def rows_of(self, output, names):
        return [int(re.findall(rf"\x1b\[(\d+);1H[^\x1b]*{name}", output)[-1]) for name in names]

    def test_watch_shows_a_working_session_with_its_role_task_state_and_goal(self):
        workspace = self.board_workspace()
        self.report_item("id-5", "orchard-12")
        self.fake_claude(json.dumps([session(5, "orchard-fig", status="busy") | {"cwd": str(workspace / "orchard")}]))
        _, reader, _, _ = self.watch(columns=160, cwd=workspace)
        output = self.screen_until(reader, "keep the orchard green", "Task orchard-12")
        self.assertRegex(output, r"(?s)1 work.*▌ +1  orchard-fig +● works")
        self.assertRegex(output, r"─ 1  orchard-fig ─")
        self.assertRegex(output, r"Task +orchard-12")

    def test_watch_shows_the_waiting_sessions_above_the_working_ones(self):
        self.fake_claude(json.dumps([
            session(1, "fig", status="busy"),
            session(2, "lime", status="idle"),
            session(3, "plum", status="waiting", waitingFor="permission prompt"),
        ]))
        _, reader, _, _ = self.watch()
        output = self.screen_until(reader, "plum", "[?] all keys")
        self.assertIn("━ 1 waiting, 1 not checked ━", output)
        self.assertRegex(output, r"▌ +3  plum +! ASKS YOU")
        rows = self.rows_of(output, (r"plum +asks you", r"fig +● ", r"lime +○ not read"))
        self.assertEqual(rows, sorted(rows))

    def test_watch_pages_the_list_with_the_page_keys(self):
        self.fake_claude(json.dumps([session(number, f"tree-{number:02}", status="idle") for number in range(1, 41)]))
        process, reader, _, _ = self.watch(columns=100, rows=13)
        first = self.screen_until(reader, "▶  1 ○ tree-01 ", " more")
        self.assertNotIn("tree-40", first)
        os.write(reader, b"\x1b[6~")
        paged = self.screen_until(reader, "▶", " ○ tree-", " more")
        chosen = int(re.findall(r"▶ +\d+ ○ tree-(\d+) ", paged)[-1])
        self.assertGreater(chosen, 5)
        os.write(reader, b"\x1b[5~")
        back = int(re.findall(r"▶ +\d+ ○ tree-(\d+) ", self.screen_until(reader, "▶", " ○ tree-", " more"))[-1])
        self.assertLess(back, chosen)
        os.write(reader, b"\x1b[5~")
        self.screen_until(reader, "▶  1 ○ tree-01 ")
        self.quit(process, reader)

    def test_watch_keeps_the_strips_when_it_quits(self):
        history = self.root / ".local" / "state" / "steer-it" / "strips.json"
        stops = (
            lambda process, terminal: os.write(terminal, b"q"),
            lambda process, terminal: process.send_signal(signal.SIGINT),
            lambda process, terminal: process.send_signal(signal.SIGTERM),
        )
        for stop in stops:
            with self.subTest(stop=stop):
                self.fake_claude(json.dumps([session(1, "lime", status="waiting", waitingFor="permission prompt")]))
                process, reader, _, _ = self.watch(columns=120, rows=40)
                self.screen_until(reader, "━ lime asks you ━")
                self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
                (self.root / "sessions" / "1.json").write_text(json.dumps({"sessionId": "id-1", "statusUpdatedAt": time.time() * 1000}))
                self.screen_until(reader, "lime ", "○ not read 0m")
                stop(process, reader)
                self.assertEqual(process.wait(timeout=10), 0)
                saved = json.loads(history.read_text(encoding="utf-8"))
                self.assertEqual([state for lane in saved["lanes"] for _, state in lane["changes"]][-1], "IDLE")
                self.assertEqual(history.stat().st_mode & 0o777, 0o600)
                history.unlink()

    def test_watch_shows_the_saved_strip_after_a_restart(self):
        history = self.root / ".local" / "state" / "steer-it" / "strips.json"
        self.fake_claude(json.dumps([session(1, "lime", status="waiting", waitingFor="permission prompt")]))
        process, reader, _, _ = self.watch(columns=120, rows=40)
        self.screen_until(reader, "━ lime asks you ━")
        self.fake_claude(json.dumps([session(1, "lime", status="busy")]))
        (self.root / "sessions" / "1.json").write_text(json.dumps({"sessionId": "id-1", "statusUpdatedAt": time.time() * 1000}))
        self.screen_until(reader, "lime ", "● works")
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        (self.root / "sessions" / "1.json").write_text(json.dumps({"sessionId": "id-1", "statusUpdatedAt": time.time() * 1000}))
        self.screen_until(reader, "lime ", "○ not read 0m")
        self.quit(process, reader)
        process, reader, terminal, _ = self.watch(columns=120, rows=40)
        self.screen_until(reader, "[?] all keys")
        again = self.drawn_again(reader, terminal, 41)
        self.assertRegex(again, r"in 1 turn since")
        self.assertRegex(again, r"lime +○ not read [^\x1b]*(?:\x1b\[\d+;1H▌[^\x1b]*)?[▄▆]")
        self.quit(process, reader)
        saved = json.loads(history.read_text(encoding="utf-8"))
        self.assertEqual([state for lane in saved["lanes"] for _, state in lane["changes"]][:3], ["waits", "WORKING", "IDLE"])

    def test_watch_e_shows_and_hides_the_sessions_that_ended(self):
        self.fake_claude(json.dumps([session(1, "lime", status="idle"), session(2, "plum", status="idle")]))
        process, reader, terminal, _ = self.watch(columns=120, rows=40)
        self.screen_until(reader, "plum", "[?] all keys")
        self.fake_claude(json.dumps([session(1, "lime", status="idle")]))
        self.waiting_since(1, "id-1", 0)
        self.assertNotIn("━ ended ━", self.screen_until(reader, "[e] 1 ended"))
        os.write(reader, b"e")
        self.screen_until(reader, "━ ended ━", " plum ")
        os.write(reader, b"em")
        self.screen_until(reader, "the mouse marks text now")
        hidden = self.drawn_again(reader, terminal, 41)
        self.assertIn("1 ended", hidden)
        self.assertNotIn("plum", hidden)
        self.quit(process, reader)

    def test_watch_restores_the_terminal_after_an_error(self):
        self.fake_claude("[]")
        program = "import steer_it.watch as watch; watch.scene.draw = None; watch.run()"
        process, reader, terminal, before = self.watch(("-c", program))
        self.assertEqual(process.wait(timeout=10), 1)
        self.screen_until(reader, "\x1b[?1049l")
        self.assertEqual(termios.tcgetattr(terminal), before)

    def test_watch_refuses_to_start_without_a_terminal(self):
        self.fake_claude("[]")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "steer_it", "watch"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            env=self.environment(),
        )
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("steer needs", result.stderr)

    def test_codex_and_copilot_text_is_hidden_in_every_multiplexer(self):
        vendors = [Session(Group.IDLE, tool, "secret", "secret", "secret", None) for tool in ("codex", "copilot")]
        claude = Session(Group.WAITING, "claude", "lime", "orchard", "permission prompt", None, "Bash: water trees")
        with mock.patch("sys.stdout.isatty", return_value=True):
            for changes in [{name: "1"} for name in privacy.MULTIPLEXER_VARIABLES] + [{"TERM": "tmux-256color"}]:
                with self.subTest(changes=changes), mock.patch.dict(os.environ, changes, clear=True):
                    shown, notes = privacy.hide([*vendors, claude])
                    self.assertNotIn("secret", str(shown))
                    self.assertEqual((shown[-1], notes), (claude, [HIDDEN]))
            with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=True):
                self.assertEqual(privacy.hide([*vendors, claude]), ([*vendors, claude], []))

    def test_watch_and_needs_hide_codex_and_copilot_text_in_a_multiplexer(self):
        self.fake_claude("[]")
        fcntl.flock(self.codex_session("secret", {"type": "task_complete", "last_agent_message": "secret"}), fcntl.LOCK_EX)
        process, reader, _, _ = self.watch(TMUX="1")
        shown = self.screen_until(reader, "[?] all keys")
        os.write(reader, b"?")
        self.assertNotIn("secret", shown + self.screen_until(reader, "outside tmux"))
        self.assertIn("secret", "\n".join(self.needs_in_terminal()))
        self.assertNotIn("secret", "\n".join(self.needs_in_terminal(TMUX="1")))

    def test_watch_in_a_multiplexer_does_not_say_that_nobody_waits_while_a_hidden_session_has_a_saved_question(self):
        states = self.root / ".local" / "state" / "steer-it" / "facts-codex" / "states"
        states.mkdir(parents=True)
        told = {"tool": "codex", "id": "lime", "state": "needs-you", "item": "", "now": "", "next": "", "waiting": "north or south?", "at": 1}
        (states / "codex-lime.json").write_text(json.dumps(told))
        self.fake_claude(json.dumps([session(self.stand_in.pid, "fig", status="busy", sessionId="plum")]))
        rollout = self.codex_session("lime", {"type": "task_complete", "last_agent_message": "Pruned."})
        fcntl.flock(rollout, fcntl.LOCK_EX)
        _, reader, _, _ = self.watch(columns=120, TMUX="1")
        shown = self.screen_until(reader, "1 not checked", "1 idle", "fig")
        self.assertNotRegex(shown.lower(), "nobody|nothing waits")
        self.assertNotIn("north or south", shown)

    def test_watch_keeps_the_waiting_sessions_in_a_small_pane(self):
        now = time.time()
        sessions = [
            Session(Group.WAITING, "claude", "orchard", "", "permission prompt", now - 130, "Bash: npm publish --dry-run"),
            Session(Group.WAITING, "copilot", "garden", "", "permission prompt", now - 550),
            *(Session(Group.IDLE, "claude", f"tree-{number}", "", "Done.", now - 9000) for number in range(30)),
        ]
        large = drawn(sessions, [], now, 80, 24)
        self.assertRegex("\n".join(large[:4]), r"2 waiting.*\n.*garden +9m +permission prompt.*\n.*orchard +2m +Bash: npm publish --dry-run")
        self.assertRegex("\n".join(large), r"2 waiting .*○ 30 idle ")
        self.assertEqual(sum(line.count("○ tree-") for line in large), 30)
        small = drawn(sessions, [], now, 44, 5)
        self.assertEqual([line.split()[0] for line in small], ["!", "▶█", "█", "↓", "[l]"])
        self.assertTrue(all("!" in line for line in small[1:3]), small)
        self.assertIn("[?] all keys", small[-1])
        for columns, rows in ((80, 24), (44, 5), (20, 3), (10, 1)):
            lines = drawn(sessions, ["note"], now, columns, rows)
            self.assertLessEqual(len(lines), rows)
            self.assertLessEqual(max(map(len, lines)), columns)

    def test_one_missing_tool_does_not_stop_the_others(self):
        self.fake_claude("[]")
        (self.root / ".codex").mkdir()
        result = self.needs()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "No session is known to wait for you.\n")
        self.assertEqual(
            result.stderr, "steer: Copilot: not shown, because its folder .copilot does not exist.\n"
        )

    def test_says_when_nothing_waits(self):
        self.fake_claude("[]")
        self.assertEqual(self.needs().stdout, "No session is known to wait for you.\n")

    def test_hostile_text_stays_on_one_line(self):
        self.fake_claude(
            json.dumps(
                [
                    session(1, "a\x1b[2Jb", status="waiting", waitingFor="x\ny"),
                    session(2, "kiwi", status="idle"),
                ]
            )
        )
        self.last_message("id-2", "word \x1b[31m" * 100)
        result = self.needs()
        self.assertNotIn("\x1b", result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 5)
        self.assertLessEqual(max(map(len, result.stdout.splitlines())), 160)

    def test_source_failures_name_the_fix(self):
        missing = self.needs()
        self.assertEqual(missing.returncode, 1)
        self.assertIn("not on PATH", missing.stderr)
        for output, code in (("[]", 1), ("not json", 0), ('{"a": 1}', 0)):
            with self.subTest(output=output, code=code):
                self.fake_claude(output, code)
                result = self.needs()
                self.assertEqual(result.returncode, 1)
                self.assertIn("claude update", result.stderr)
                self.assertNotIn("Traceback", result.stderr)


def ago(seconds):
    return datetime.fromtimestamp(time.time() - seconds, UTC).isoformat()


def session(pid, name, **state):
    return {"pid": pid, "sessionId": f"id-{pid}", "name": name, "cwd": "/work/orchard", **state}


if __name__ == "__main__":
    unittest.main()
