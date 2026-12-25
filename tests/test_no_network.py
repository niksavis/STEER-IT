import ast
import contextlib
import fcntl
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import cockpit, codex, consent, control, copilot, live, needs, page, privacy, scene, seen, up, watch
from steer_it.session import Group, Session, SourceError

SOURCE = Path(steer_it.__file__).parent
LOOPBACK = "127.0.0.1"
NETWORK_MODULES = (
    "aiohttp",
    "asyncio",
    "ftplib",
    "http.client",
    "http.cookiejar",
    "httpx",
    "imaplib",
    "nntplib",
    "poplib",
    "requests",
    "smtplib",
    "ssl",
    "telnetlib",
    "urllib.request",
    "urllib3",
    "websocket",
    "websockets",
    "xmlrpc",
)
NETWORK_NAMES = frozenset({
    "AF_INET",
    "AF_INET6",
    "create_connection",
    "create_server",
    "getaddrinfo",
    "gethostbyname",
    "gethostbyname_ex",
    "open_connection",
    "start_server",
    "TCPServer",
    "UDPServer",
    "ThreadingTCPServer",
    "ThreadingUDPServer",
    "ForkingTCPServer",
    "ForkingUDPServer",
    "HTTPServer",
    "ThreadingHTTPServer",
})
LOCAL_FAMILY = "AF_UNIX"
DYNAMIC_IMPORTS = ("import_module", "__import__")
LOCAL_FAMILY_REASON = "an AF_UNIX socket is a file on this machine: the gate talks to the STEER-IT server through it, and no data leaves the machine"
ALLOWED = {
    "page.py": (
        frozenset({"http.server", "ThreadingHTTPServer"}),
        "the passkey page serves the browser of this person on 127.0.0.1 only",
    ),
}


def _imported(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    base = node.module or ""
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def _network_module(name: str) -> bool:
    return any(name == module or name.startswith(f"{module}.") for module in (*NETWORK_MODULES, "http.server"))


def _family_of(call: ast.Call) -> ast.expr | None:
    given = [keyword.value for keyword in call.keywords if keyword.arg == "family"]
    return call.args[0] if call.args else given[0] if given else None


def _local(family: ast.expr | None) -> bool:
    return (isinstance(family, ast.Attribute) and family.attr == LOCAL_FAMILY) or (isinstance(family, ast.Name) and family.id == LOCAL_FAMILY)


def _socket_names(tree: ast.AST) -> tuple[set[str], set[str]]:
    modules, classes = {"socket"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.asname or alias.name for alias in node.names if alias.name == "socket"}
        elif isinstance(node, ast.ImportFrom) and node.module == "socket":
            classes |= {alias.asname or alias.name for alias in node.names if alias.name == "socket"}
    return modules, classes


def _socket_call(call: ast.Call, modules: set[str], classes: set[str]) -> bool:
    called = call.func
    if isinstance(called, ast.Name):
        return called.id in classes
    return isinstance(called, ast.Attribute) and called.attr == "socket" and isinstance(called.value, ast.Name) and called.value.id in modules


def _loaded(call: ast.Call) -> str | None:
    called = call.func
    name = called.id if isinstance(called, ast.Name) else called.attr if isinstance(called, ast.Attribute) else ""
    first = call.args[0] if call.args else None
    if name in DYNAMIC_IMPORTS and isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return None


def network_uses(text: str) -> list[tuple[int, str]]:
    found = []
    tree = ast.parse(text)
    modules, classes = _socket_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            found += [(node.lineno, name) for name in _imported(node) if _network_module(name)]
            found += [(node.lineno, alias.name) for alias in node.names if alias.name in NETWORK_NAMES]
        elif isinstance(node, ast.Attribute) and node.attr in NETWORK_NAMES:
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Name) and node.id in NETWORK_NAMES:
            found.append((node.lineno, node.id))
        elif isinstance(node, ast.Call) and (loaded := _loaded(node)) is not None and _network_module(loaded):
            found.append((node.lineno, loaded))
        elif isinstance(node, ast.Call) and _socket_call(node, modules, classes) and not _local(_family_of(node)):
            found.append((node.lineno, "socket.socket without AF_UNIX"))
    return found


class NoNetworkInTheSource(unittest.TestCase):
    def test_no_module_imports_a_network_client_or_opens_a_network_socket(self):
        modules = sorted(SOURCE.rglob("*.py"))
        self.assertGreater(len(modules), 10)
        found = []
        for path in modules:
            allowed, _ = ALLOWED.get(path.name, (frozenset(), ""))
            found += [f"{path.name}:{line}: {name}" for line, name in network_uses(path.read_text(encoding="utf-8")) if name not in allowed]
        self.assertEqual(found, [], "STEER-IT sends no telemetry and calls no server; a module uses the network")

    def test_the_scan_finds_each_form_of_network_use(self):
        for text in (
            "import urllib.request",
            "from urllib import request",
            "from http import client",
            "import http.client",
            "import requests",
            "import httpx",
            "from aiohttp import ClientSession",
            "import smtplib",
            "import xmlrpc.client",
            "import websocket",
            "import ssl",
            "import asyncio",
            "from socket import create_connection",
            "import socket\nsocket.create_connection(('example.org', 443))",
            "import socket\nsocket.socket(socket.AF_INET)",
            "import socket\nsocket.socket(socket.AF_INET6, socket.SOCK_STREAM)",
            "import socket\nsocket.socket()",
            "import socket\nsocket.getaddrinfo('example.org', 443)",
            "import socketserver\nsocketserver.TCPServer(('', 0), None)",
            "import http.server",
            "import importlib\nimportlib.import_module('urllib.request')",
            "from importlib import import_module\nimport_module('http.client')",
            "__import__('requests')",
            "__import__('http.client')",
            "import socket as raw\nraw.socket()",
            "from socket import socket\nsocket()",
            "from socket import socket as plug\nplug()",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(network_uses(text), [])

    def test_the_scan_lets_a_local_socket_pass(self):
        for text in (
            "import socket\nsocket.socket(socket.AF_UNIX, socket.SOCK_STREAM)",
            "import socket\nsocket.socket(family=socket.AF_UNIX)",
            "import socketserver\nsocketserver.ThreadingUnixStreamServer",
            "import urllib.parse",
            "import socket as raw\nraw.socket(raw.AF_UNIX)",
            "from socket import AF_UNIX, socket\nsocket(AF_UNIX)",
            "import importlib\nimportlib.import_module('local_runs')",
        ):
            with self.subTest(text=text):
                self.assertEqual(network_uses(text), [])

    def test_the_passkey_page_listens_on_the_loopback_address_only(self):
        self.assertEqual(page.HOST, LOOPBACK)
        with tempfile.TemporaryDirectory() as store:
            served = page.Page(None, 0, Path(store))
            try:
                self.assertEqual(served.server_address[0], LOOPBACK)
            finally:
                served.server_close()


class Attempts:
    def __init__(self) -> None:
        self.made: list[str] = []
        self.connect = socket.socket.connect
        self.connect_ex = socket.socket.connect_ex

    def _refused(self, what: str) -> OSError:
        self.made.append(what)
        return OSError(f"the test refuses a network connection: {what}")

    def patches(self) -> list:
        attempts = self

        def connect(own: socket.socket, address: object) -> None:
            if own.family != socket.AF_UNIX:
                raise attempts._refused(f"connect {address!r}")
            attempts.connect(own, address)

        def connect_ex(own: socket.socket, address: object) -> int:
            if own.family != socket.AF_UNIX:
                raise attempts._refused(f"connect_ex {address!r}")
            return attempts.connect_ex(own, address)

        def create_connection(address: object, *_: object, **__: object) -> socket.socket:
            raise attempts._refused(f"create_connection {address!r}")

        def getaddrinfo(host: object, *_: object, **__: object) -> list:
            raise attempts._refused(f"getaddrinfo {host!r}")

        return [
            mock.patch.object(socket.socket, "connect", connect),
            mock.patch.object(socket.socket, "connect_ex", connect_ex),
            mock.patch.object(socket, "create_connection", create_connection),
            mock.patch.object(socket, "getaddrinfo", getaddrinfo),
        ]


class Opened:
    recording = False
    paths: list[str] = []

    @classmethod
    def hook(cls, event: str, arguments: tuple) -> None:
        if event == "open" and cls.recording and isinstance(arguments[0], str | bytes | os.PathLike):
            cls.paths.append(os.fsdecode(arguments[0]))

    @classmethod
    @contextlib.contextmanager
    def recorded(cls) -> Iterator[list[str]]:
        cls.paths = []
        cls.recording = True
        try:
            yield cls.paths
        finally:
            cls.recording = False


sys.addaudithook(Opened.hook)


class Agents:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.claude = root / "claude-home"
        self.codex = root / "codex-home"
        self.copilot = root / "copilot-home"
        self.config = root / "home" / ".config"
        self.day = datetime.now(UTC)
        self.stamp = self.day.isoformat()
        self.session = "11111111-2222-3333-4444-555555555555"
        self.transcript = self.claude / "projects" / "plum" / f"{self.session}.jsonl"
        self.thread = "019b0000-0000-7000-8000-000000000001"
        self.rollout = self.codex / "sessions" / self.day.strftime("%Y/%m/%d") / f"rollout-2026-12-18T00-00-00-{self.thread}.jsonl"
        self.copilot_folder = self.copilot / "session-state" / "22222222-3333-4444-5555-666666666666"
        for folder in (self.bin, self.claude / "sessions", self.transcript.parent, self.codex / "thread-writer-locks", self.rollout.parent, self.copilot_folder, self.config, self.root / "state", self.root / "run"):
            folder.mkdir(parents=True, exist_ok=True)

    def session_files(self) -> list[Path]:
        return [self.transcript, self.rollout, self.codex / "session_index.jsonl", self.copilot_folder / "events.jsonl", self.copilot_folder / "workspace.yaml"]

    def environment(self) -> dict[str, str]:
        return {
            "PATH": str(self.bin),
            "HOME": str(self.root / "home"),
            "CLAUDE_CONFIG_DIR": str(self.claude),
            "CODEX_HOME": str(self.codex),
            "COPILOT_HOME": str(self.copilot),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_CONFIG_HOME": str(self.config),
        }

    def allowed(self) -> None:
        (self.config / "steer-it").mkdir(exist_ok=True)
        (self.config / "steer-it" / "config.toml").write_text("read_sessions = true\nread_answers = true\n")

    def with_claude(self, pid: int) -> None:
        listed = self.root / "agents.json"
        listed.write_text(json.dumps([{"pid": pid, "sessionId": self.session, "id": "bg1", "name": "plum", "status": "idle", "cwd": str(self.root)}]))
        stub = self.bin / "claude"
        stub.write_text(f"#!/bin/sh\nexec /bin/cat '{listed}'\n")
        stub.chmod(0o755)
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": self.session, "statusUpdatedAt": 1}))
        named = {"type": "custom-title", "customTitle": "plum"}
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": "the secret plan"}]}}
        self.transcript.write_text(json.dumps(named) + "\n" + json.dumps(said) + "\n")

    def with_codex(self) -> int:
        first = {"payload": {"cwd": str(self.root)}}
        limits = {"type": "event_msg", "timestamp": self.stamp, "payload": {"rate_limits": {"primary": {"window_minutes": 300, "used_percent": 5, "resets_at": 2000000000}}}}
        done = {"type": "event_msg", "timestamp": self.stamp, "payload": {"type": "task_complete", "last_agent_message": "the secret plan"}}
        self.rollout.write_text("".join(json.dumps(line) + "\n" for line in (first, limits, done)))
        (self.codex / "session_index.jsonl").write_text(json.dumps({"id": self.thread, "thread_name": "the secret plan"}) + "\n")
        lock = os.open(self.codex / "thread-writer-locks" / f"{self.thread}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def with_copilot(self, pid: int) -> None:
        (self.copilot_folder / f"inuse.{pid}.lock").write_text("")
        (self.copilot_folder / "workspace.yaml").write_text(f"name: fig\ncwd: {self.root}\n")
        used = {"type": "session.usage_checkpoint", "timestamp": self.stamp, "data": {"totalNanoAiu": 3_000_000_000}}
        said = {"type": "assistant.message", "timestamp": self.stamp, "data": {"content": "the secret plan"}}
        ended = {"type": "assistant.turn_end", "timestamp": self.stamp, "data": {}}
        (self.copilot_folder / "events.jsonl").write_text("".join(json.dumps(line) + "\n" for line in (used, said, ended)))


class CockpitRead(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.agents = Agents(Path(folder.name))
        self.copilot_process = subprocess.Popen(["copilot-stub", "60"], executable="/bin/sleep", cwd=self.agents.root)
        self.addCleanup(self.copilot_process.wait)
        self.addCleanup(self.copilot_process.kill)
        shown = Path(f"/proc/{self.copilot_process.pid}/cmdline")
        until = time.monotonic() + 10
        while b"copilot-stub" not in shown.read_bytes():
            self.assertLess(time.monotonic(), until, "the stand-in for Copilot did not show its command line")
            time.sleep(0.001)
        self.agents.with_claude(os.getpid())
        self.addCleanup(os.close, self.agents.with_codex())
        self.agents.with_copilot(self.copilot_process.pid)

    def read(self) -> tuple[list[Session], list[str], live.Feed]:
        with mock.patch.dict(os.environ, self.agents.environment(), clear=True):
            sessions, problems = watch.ClaudeSessions().read()
            others, other_problems = needs.collect((codex, copilot))
            privacy.hide(sessions + others)
            now = time.time()
            feed = live.Feed(now)
            feed.refresh(now)
            seen.write({"hook_event_name": "SessionStart", "session_id": self.agents.session, "cwd": str(self.agents.root), "transcript_path": str(self.agents.transcript)})
        self.assertEqual(problems + other_problems, [])
        return sessions + others, problems + other_problems, feed


class NoNetworkAtRuntime(CockpitRead):
    def setUp(self):
        super().setUp()
        self.attempts = Attempts()

    def guarded(self) -> None:
        for patch in self.attempts.patches():
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_guard_records_a_network_connection(self):
        self.guarded()
        with self.assertRaises(OSError):
            socket.create_connection(("192.0.2.1", 9))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as attempt, self.assertRaises(OSError):
            attempt.connect(("192.0.2.1", 9))
        self.assertEqual(len(self.attempts.made), 2)

    def test_the_full_read_of_the_cockpit_opens_no_network_connection(self):
        self.agents.allowed()
        self.guarded()
        sessions, _, feed = self.read()
        self.assertEqual(self.attempts.made, [])
        self.assertEqual(sorted(session.tool for session in sessions), ["claude", "codex", "copilot"])
        self.assertIsNotNone(feed.codex)
        self.assertIsNotNone(feed.copilot)


class SessionFilesNeedTheYes(CockpitRead):
    def opened(self) -> tuple[list[Session], set[Path], live.Feed]:
        with Opened.recorded() as paths:
            sessions, _, feed = self.read()
        files = {path.resolve() for path in self.agents.session_files()}
        return sessions, {Path(path).resolve() for path in paths} & files, feed

    def test_without_the_yes_no_session_file_is_opened(self):
        sessions, opened, feed = self.opened()
        self.assertEqual(opened, set())
        self.assertIsNone(feed.codex)
        self.assertIsNone(feed.copilot)
        shown = {session.tool: session for session in sessions}
        self.assertEqual(sorted(shown), ["claude", "codex", "copilot"])
        self.assertEqual(shown["claude"].name, "plum")
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                self.assertEqual(shown[tool].group, Group.UNKNOWN)
                self.assertEqual(shown[tool].text, "")
        self.assertEqual(shown["codex"].place, os.getcwd())
        self.assertEqual(shown["copilot"].place, str(self.agents.root.resolve()))
        self.assertTrue(all("secret" not in f"{session.text} {session.name}" for session in sessions))
        cells = {tool: f"{first} {second}" for tool, first, second in feed.tools(120, time.time())}
        self.assertIn("steer activity on", cells["codex"])
        self.assertIn("steer activity on", cells["copilot"])
        rows = [line.text for line in scene.draw(cockpit.View(), [], time.time(), 120, 45, [], feed).lines]
        for tool in ("codex", "copilot"):
            self.assertTrue(any(re.search(rf"\b{tool} +off, .*steer activity on", row) for row in rows), rows)

    def test_after_the_yes_the_session_files_are_read(self):
        self.agents.allowed()
        sessions, opened, feed = self.opened()
        self.assertEqual(opened, {path.resolve() for path in self.agents.session_files()})
        self.assertIsNotNone(feed.codex)
        self.assertIsNotNone(feed.copilot)
        self.assertIn("the secret ***", [session.text for session in sessions])

    def test_off_stops_the_reads_at_the_next_refresh(self):
        self.agents.allowed()
        files = {path.resolve() for path in self.agents.session_files()}
        with mock.patch.dict(os.environ, self.agents.environment(), clear=True):
            claude_sessions = watch.ClaudeSessions()
            now = time.time()
            feed = live.Feed(now)
            first, _ = claude_sessions.read()
            feed.refresh(now)
            self.assertIn("the secret ***", [session.text for session in first])
            self.assertIsNotNone(feed.codex)
            consent.save(False)
            with Opened.recorded() as paths:
                again, _ = claude_sessions.read()
                others, _ = needs.collect((codex, copilot))
                feed.refresh(now + 1)
        self.assertEqual({Path(path).resolve() for path in paths} & files, set())
        self.assertTrue(all("secret" not in session.text for session in again + others))
        self.assertIsNone(feed.codex)
        self.assertIsNone(feed.copilot)

    def test_the_copilot_commands_open_no_session_file_without_the_yes(self):
        for program in ("bwrap", "copilot"):
            (self.agents.bin / program).write_text("#!/bin/sh\n")
            (self.agents.bin / program).chmod(0o755)
        identity = uuid.UUID(self.agents.copilot_folder.name)
        files = {path.resolve() for path in self.agents.session_files()}
        with (
            mock.patch.dict(os.environ, self.agents.environment(), clear=True),
            mock.patch.object(copilot, "_hidden_from_copilot", return_value=["true"]),
            mock.patch.object(copilot, "run_as_itself") as opened,
            mock.patch.object(copilot.uuid, "uuid4", return_value=identity),
            mock.patch.object(up.herdr, "inside", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
            Opened.recorded() as paths,
        ):
            copilot.check("plum", None)
            control._start("fig", "copilot", None, {})
            runs = copilot.state_of("fig")
            up_started = up._open({"name": "fig", "tool": "copilot", "folder": str(self.agents.root)}, set())
            with self.assertRaisesRegex(SourceError, "runs in another window"):
                copilot.attach("fig", None)
            stopped = copilot.stop("fig")
            ended = copilot.state_of("fig")
        self.assertEqual({Path(path).resolve() for path in paths} & files, set())
        self.assertEqual(opened.call_count, 1)
        self.assertEqual((runs, up_started, stopped, ended), ("runs", False, self.agents.copilot_folder.name, "ended"))

    def test_steer_up_does_not_start_a_copilot_session_it_cannot_tell_apart(self):
        for program in ("bwrap", "copilot"):
            (self.agents.bin / program).write_text("#!/bin/sh\n")
            (self.agents.bin / program).chmod(0o755)
        entry = {"name": "fig", "tool": "copilot", "folder": str(self.agents.root)}
        with (
            mock.patch.dict(os.environ, self.agents.environment(), clear=True),
            mock.patch.object(up.herdr, "inside", return_value=True),
            mock.patch.object(up.control, "start") as started,
        ):
            self.assertEqual(copilot.state_of("fig"), "unknown")
            with self.assertRaises(SourceError) as caught:
                up._open(entry, set())
            events = self.agents.root / "state" / "steer-it" / "events.jsonl"
            events.parent.mkdir(parents=True, exist_ok=True)
            events.write_text(json.dumps({"event": "start", "tool": "copilot", "id": self.agents.copilot_folder.name, "name": "fig"}) + "\n")
            known = (copilot.state_of("fig"), copilot.state_of("plum"))
        started.assert_not_called()
        self.assertIn("session id", str(caught.exception))
        self.assertIn("steer activity on", str(caught.exception))
        self.assertEqual(known, ("runs", "new"))

    def test_the_recorder_sees_a_pathlib_open(self):
        with Opened.recorded() as paths:
            self.agents.transcript.read_text()
        self.assertIn(str(self.agents.transcript), paths)


if __name__ == "__main__":
    unittest.main()
