import ast
import fcntl
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import steerly
from steerly import codex, copilot, needs, page, privacy, watch

SOURCE = Path(steerly.__file__).parent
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


def _socket_call(call: ast.Call) -> bool:
    called = call.func
    return isinstance(called, ast.Attribute) and called.attr == "socket" and isinstance(called.value, ast.Name) and called.value.id == "socket"


def network_uses(text: str) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import | ast.ImportFrom):
            found += [(node.lineno, name) for name in _imported(node) if _network_module(name)]
            found += [(node.lineno, alias.name) for alias in node.names if alias.name in NETWORK_NAMES]
        elif isinstance(node, ast.Attribute) and node.attr in NETWORK_NAMES:
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Name) and node.id in NETWORK_NAMES:
            found.append((node.lineno, node.id))
        elif isinstance(node, ast.Call) and _socket_call(node) and not _local(_family_of(node)):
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
        ):
            with self.subTest(text=text):
                self.assertNotEqual(network_uses(text), [])

    def test_the_scan_lets_a_local_socket_pass(self):
        for text in (
            "import socket\nsocket.socket(socket.AF_UNIX, socket.SOCK_STREAM)",
            "import socket\nsocket.socket(family=socket.AF_UNIX)",
            "import socketserver\nsocketserver.ThreadingUnixStreamServer",
            "import urllib.parse",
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


class Agents:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.claude = root / "claude-home"
        self.codex = root / "codex-home"
        self.copilot = root / "copilot-home"
        for folder in (self.bin, self.claude / "sessions", self.claude / "projects" / "plum", self.codex / "thread-writer-locks", self.codex / "sessions" / "2026" / "12" / "18", self.root / "home", self.root / "state", self.root / "run"):
            folder.mkdir(parents=True)

    def environment(self) -> dict[str, str]:
        return {
            "PATH": str(self.bin),
            "HOME": str(self.root / "home"),
            "CLAUDE_CONFIG_DIR": str(self.claude),
            "CODEX_HOME": str(self.codex),
            "COPILOT_HOME": str(self.copilot),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_CONFIG_HOME": str(self.root / "home" / ".config"),
        }

    def with_claude(self, pid: int) -> None:
        session = "11111111-2222-3333-4444-555555555555"
        listed = self.root / "agents.json"
        listed.write_text(json.dumps([{"pid": pid, "sessionId": session, "id": "bg1", "name": "plum", "status": "idle", "cwd": str(self.root)}]))
        stub = self.bin / "claude"
        stub.write_text(f"#!/bin/sh\nexec /bin/cat '{listed}'\n")
        stub.chmod(0o755)
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": session, "statusUpdatedAt": 1}))
        record = {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}}
        (self.claude / "projects" / "plum" / f"{session}.jsonl").write_text(json.dumps(record) + "\n")

    def with_codex(self) -> int:
        thread = "019b0000-0000-7000-8000-000000000001"
        rollout = self.codex / "sessions" / "2026" / "12" / "18" / f"rollout-2026-12-18T00-00-00-{thread}.jsonl"
        first = {"payload": {"cwd": str(self.root)}}
        done = {"type": "event_msg", "timestamp": "2026-12-18T00:00:00+00:00", "payload": {"type": "task_complete", "last_agent_message": "done"}}
        rollout.write_text(json.dumps(first) + "\n" + json.dumps(done) + "\n")
        lock = os.open(self.codex / "thread-writer-locks" / f"{thread}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def with_copilot(self, pid: int) -> None:
        folder = self.copilot / "session-state" / "22222222-3333-4444-5555-666666666666"
        folder.mkdir(parents=True)
        (folder / f"inuse.{pid}.lock").write_text("")
        (folder / "workspace.yaml").write_text(f"name: fig\ncwd: {self.root}\n")
        (folder / "events.jsonl").write_text(json.dumps({"type": "assistant.turn_end", "timestamp": "2026-12-18T00:00:00+00:00", "data": {}}) + "\n")


class NoNetworkAtRuntime(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.agents = Agents(Path(folder.name))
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

    def test_the_data_read_of_the_cockpit_opens_no_network_connection(self):
        process = subprocess.Popen(["copilot-stub", "60"], executable="/bin/sleep")
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.agents.with_claude(os.getpid())
        lock = self.agents.with_codex()
        self.addCleanup(os.close, lock)
        self.agents.with_copilot(process.pid)
        with mock.patch.dict(os.environ, self.agents.environment(), clear=True):
            self.guarded()
            sessions, problems = watch.ClaudeSessions().read()
            others, other_problems = needs.collect((codex, copilot))
            privacy.hide(sessions + others)
        self.assertEqual(self.attempts.made, [])
        self.assertEqual(problems + other_problems, [])
        self.assertEqual(sorted(session.tool for session in sessions + others), ["claude", "codex", "copilot"])


if __name__ == "__main__":
    unittest.main()
