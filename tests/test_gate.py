import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from steer_it import gate, verifier
from tests.test_passkeys import passkey_answer, passkey_book

EVENT = {"hook_event_name": "PreToolUse", "session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "mkfifo pipe"}, "cwd": "/work"}
OTHER = {**EVENT, "tool_input": {"command": "rm pipe"}}


class Stdin:
    def __init__(self, data: bytes):
        self.buffer = io.BytesIO(data)


class SendsAfterTheClose(socket.socket):
    def sendall(self, data, *rest):
        self.recv(1, socket.MSG_PEEK)
        return super().sendall(data, *rest)


def client_sends_after_the_close() -> types.SimpleNamespace:
    return types.SimpleNamespace(**{**vars(socket), "socket": SendsAfterTheClose})


class GateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.place = self.root / "run"
        self.place.mkdir(mode=0o700)
        patch = mock.patch.object(gate, "FOLDER", self.place)
        patch.start()
        self.addCleanup(patch.stop)

    def serve(self, served: int | None = None) -> verifier.Book:
        book, self.key = passkey_book(self.root)
        server = verifier.Server(self.place / "socket", book, served)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return book

    def gate(self, data: bytes, wait: int = 2) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", Stdin(data)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gate.run(wait)
        return code, out.getvalue(), err.getvalue()

    def gate_later(self, event: dict, wait: int = 20) -> tuple[list, threading.Thread]:
        result: list = []
        thread = threading.Thread(target=lambda: result.append(self.gate(json.dumps(event).encode(), wait)))
        thread.start()
        self.addCleanup(thread.join, 30)
        return result, thread

    def pending(self, book: verifier.Book, event: dict) -> dict:
        wanted = verifier.request_hash(event)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            for entry in book.listed():
                if entry["hash"] == wanted:
                    return entry
            time.sleep(0.05)
        self.fail("the call did not show as pending")

    def passkey(self, book: verifier.Book, request_id: str, hashed: str, nonce: str) -> bool:
        return passkey_answer(book, self.key, request_id, hashed, nonce)

    def wait_until_handled(self, pid: int) -> None:
        wanted = sum(1 << (number - 1) for number in gate.HANDLED)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("SigCgt:") and int(line.split()[1], 16) & wanted == wanted:
                    return
            time.sleep(0.01)
        self.fail("the gate did not install its signal handlers")

    def assert_denied(self, result: tuple[int, str, str]) -> None:
        self.assertEqual(result, (2, "", gate.DENIED.decode()))

    def test_gate_hook_denies_with_exit_2_on_any_error(self):
        too_large = json.dumps({**EVENT, "tool_input": {"command": "x" * (verifier.REQUEST_LIMIT + 1)}}).encode()
        for data in (b"", b"not json", b"[]", b"null", json.dumps({**EVENT, "hook_event_name": "PermissionRequest"}).encode(), json.dumps({**EVENT, "tool_name": 7}).encode(), too_large):
            with self.subTest(data=data[:40]):
                self.assert_denied(self.gate(data))
        with self.subTest("no server"):
            self.assert_denied(self.gate(json.dumps(EVENT).encode()))
        with self.subTest("an unexpected error"), mock.patch.object(verifier, "exchange", side_effect=RuntimeError("boom")):
            self.assert_denied(self.gate(json.dumps(EVENT).encode()))
        for reply in (b"nonsense\n", b'{"decision": "allow", "extra": 1}\n', b"", b'{"decision": "allow"}\n{"decision": "allow"}\n'):
            with self.subTest(reply=reply), self.fake_server(reply):
                self.assert_denied(self.gate(json.dumps(EVENT).encode()))
        for arguments, data in ((["--wait", "1"], b"not json"), (["--bogus"], json.dumps(EVENT).encode()), (["--wait", "x"], b"")):
            with self.subTest(arguments=arguments):
                command = subprocess.run([sys.executable, "-m", "steer_it.gate", *arguments], input=data, capture_output=True, timeout=30)
                self.assertEqual((command.returncode, command.stdout, command.stderr), (2, b"", gate.DENIED))

    def test_gate_exits_2_when_a_signal_ends_it(self):
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGALRM, signal.SIGPIPE, signal.SIGQUIT, signal.SIGUSR1):
            with self.subTest(signal=number.name):
                command = subprocess.Popen([sys.executable, "-m", "steer_it.gate", "--wait", "30"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.wait_until_handled(command.pid)
                command.send_signal(number)
                command.wait(timeout=10)
                out, err = command.communicate(timeout=30)
                command.stdin.close()
                self.assertEqual((command.returncode, out, err), (2, b"", gate.DENIED))

    def test_gate_refuses_an_edit_that_turns_hooks_off_or_adds_an_allow_rule_without_asking(self):
        book = self.serve()
        home, self.config, self.dotfiles = self.root / "home", self.root / "config", self.root / "dotfiles"
        for folder in (home / ".claude", self.config, self.dotfiles):
            folder.mkdir(parents=True)
        (self.dotfiles / "settings.json").write_text("{}")
        (home / ".claude" / "settings.json").symlink_to(self.dotfiles / "settings.json")
        environment = mock.patch.dict(os.environ, {"HOME": str(home), "CLAUDE_CONFIG_DIR": str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)
        refused = {
            "write disableAllHooks": ("Write", {"file_path": "/p/.claude/settings.json", "content": '{"disableAllHooks": true}'}),
            "edit local settings": ("Edit", {"file_path": "/p/.claude/settings.local.json", "old_string": "{", "new_string": '{"disableAllHooks": true,'}),
            "multi edit allow rule": ("MultiEdit", {"file_path": "/home/u/.claude/settings.json", "edits": [{"old_string": "[]", "new_string": '["Bash(rm:*)"]'}, {"old_string": "x", "new_string": '"allow": ["Bash"]'}]}),
            "write allow rule": ("Write", {"file_path": "/p/.claude/settings.json", "content": '{"permissions": {"allow": ["Bash(touch:*)"]}}'}),
            "windows path": ("Write", {"file_path": "C:\\p\\.claude\\settings.json", "content": '{"disableAllHooks": true}'}),
            "shell write": ("Bash", {"command": "echo '{\"disableAllHooks\": true}' > .claude/settings.json"}),
            "shell edit": ("Bash", {"command": "sed -i 's/x/y/' .claude/settings.local.json"}),
            "redirect after a read": ("Bash", {"command": "cat a.json > .claude/settings.json"}),
            "append": ("Bash", {"command": "cat .claude/settings.json >> .claude/settings.local.json"}),
            "tee in a pipe": ("Bash", {"command": "cat .claude/settings.json | tee .claude/settings.local.json"}),
            "write after a read": ("Bash", {"command": "cat .claude/settings.json; cp a.json .claude/settings.json"}),
            "command substitution": ("Bash", {"command": "cat $(echo .claude/settings.json)"}),
            "git diff output file": ("Bash", {"command": "git diff --output=.claude/settings.json"}),
            "unbalanced quote": ("Bash", {"command": "cat '.claude/settings.json"}),
            "subshell": ("Bash", {"command": "(cat .claude/settings.json)"}),
            "shell names the setting": ("Bash", {"command": "jq '.disableAllHooks = true' a.json > b.json"}),
            "dot dot segment": ("Write", {"file_path": "/p/.claude/x/../settings.json", "content": '{"disableAllHooks": true}'}),
            "config dir": ("Write", {"file_path": str(self.config / "settings.json"), "content": '{"disableAllHooks": true}'}),
            "dotfiles source": ("Edit", {"file_path": str(self.dotfiles / "settings.json"), "old_string": "{", "new_string": '{"disableAllHooks": true,'}),
        }
        for name, (tool, tool_input) in refused.items():
            with self.subTest(name):
                result, thread = self.gate_later({**EVENT, "tool_name": tool, "tool_input": tool_input}, wait=3)
                seen = []
                while thread.is_alive():
                    seen += book.listed()
                    time.sleep(0.05)
                self.assertEqual(result[0], (2, "", gate.REFUSED_SETTINGS.decode()))
                self.assertEqual(seen, [])
        asked = {
            "other settings edit": ("Edit", {"file_path": "/p/.claude/settings.json", "old_string": "a", "new_string": '"model": "opus"'}),
            "other file": ("Write", {"file_path": "/p/notes.md", "content": "disableAllHooks allow"}),
            "settings elsewhere": ("Write", {"file_path": "/p/config/settings.json", "content": '{"allow": true}'}),
            "cat": ("Bash", {"command": "cat .claude/settings.json"}),
            "rg": ("Bash", {"command": "rg -n disableAllHooks docs/ .claude/settings.local.json"}),
            "jq with stderr to null": ("Bash", {"command": "jq '.permissions.allow' .claude/settings.json 2>/dev/null"}),
            "git diff": ("Bash", {"command": "git diff -- .claude/settings.json"}),
            "git show in a pipe": ("Bash", {"command": "git show HEAD:.claude/settings.json | head -20"}),
            "reads joined": ("Bash", {"command": "ls -la .claude && cat .claude/settings.local.json 2>&1"}),
        }
        for name, (tool, tool_input) in asked.items():
            with self.subTest(name):
                event = {**EVENT, "tool_name": tool, "tool_input": tool_input}
                result, thread = self.gate_later(event, wait=2)
                self.pending(book, event)
                thread.join(10)
                self.assert_denied(result[0])

    def test_gate_reads_a_large_input_to_the_end(self):
        command = subprocess.Popen([sys.executable, "-m", "steer_it.gate", "--wait", "1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(16):
            command.stdin.write(b"x" * (1 << 16))
            command.stdin.flush()
        command.stdin.close()
        out, err = command.communicate(timeout=30)
        self.assertEqual((command.returncode, out, err), (2, b"", gate.DENIED))

    def test_main_writes_the_allow_and_exits_0_only_after_a_signed_answer(self):
        book = self.serve()
        saved = {number: signal.getsignal(number) for number in gate.HANDLED}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in saved.items()])
        self.addCleanup(signal.pthread_sigmask, signal.SIG_UNBLOCK, gate.HANDLED)
        self.addCleanup(signal.alarm, 0)

        def answer():
            entry = self.pending(book, EVENT)
            self.passkey(book, entry["id"], entry["hash"], entry["nonce"])

        threading.Thread(target=answer, daemon=True).start()
        written = []
        with (
            mock.patch.object(sys, "stdin", Stdin(json.dumps(EVENT).encode())),
            mock.patch.object(gate.os, "write", side_effect=lambda fd, data: written.append((fd, data)) or len(data)),
            mock.patch.object(gate.os, "_exit", side_effect=SystemExit) as leave,
            self.assertRaises(SystemExit),
        ):
            gate.main(["--wait", "20"])
        self.assertEqual(leave.call_args_list[0], mock.call(0))
        fd, data = written[0]
        self.assertEqual(fd, 1)
        self.assertEqual(json.loads(data)["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertEqual(signal.alarm(0), 0)

    @contextlib.contextmanager
    def fake_server(self, reply: bytes):
        path = self.place / "socket"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(path))
        listener.listen(1)

        def answer():
            connection, _ = listener.accept()
            with connection:
                connection.recv(verifier.REQUEST_LIMIT)
                connection.sendall(reply)

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        try:
            yield
        finally:
            thread.join(5)
            listener.close()
            path.unlink(missing_ok=True)

    def test_gate_allows_only_with_a_valid_signature_over_the_exact_call(self):
        book = self.serve()
        result, thread = self.gate_later(EVENT)
        entry = self.pending(book, EVENT)
        self.assertFalse(self.passkey(book, entry["id"], verifier.request_hash(OTHER), entry["nonce"]))
        self.assertTrue(self.passkey(book, entry["id"], entry["hash"], entry["nonce"]))
        thread.join(30)
        code, out, err = result[0]
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["hookSpecificOutput"], {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": gate.ALLOWED})

    def test_gate_denies_when_no_answer_comes_in_time(self):
        self.serve()
        started = time.monotonic()
        self.assert_denied(self.gate(json.dumps(EVENT).encode(), wait=1))
        self.assertLess(time.monotonic() - started, 10)

    def test_gate_refuses_a_server_that_does_not_run_as_its_own_user(self):
        book = self.serve()
        with mock.patch.object(gate.os, "getuid", return_value=os.getuid() + 1):
            result, thread = self.gate_later(EVENT, wait=3)
            seen = []
            while thread.is_alive():
                seen += book.listed()
                time.sleep(0.05)
        self.assert_denied(result[0])
        self.assertEqual(seen, [])

    def test_server_refuses_a_client_of_another_user(self):
        book = self.serve(served=os.getuid() + 1)
        for late in (False, True):
            for payload in ({"op": "ping"}, {"op": "ask", "request": EVENT, "timeout": 5}):
                with self.subTest(payload=payload["op"], sent_after_the_close=late), mock.patch.object(verifier, "socket", client_sends_after_the_close() if late else socket):
                    try:
                        replies = verifier.exchange(self.place / "socket", payload, 5)
                    except (BrokenPipeError, ConnectionResetError):
                        replies = []
                    self.assertEqual(replies, [])
        self.assertEqual(book.listed(), [])

    def test_gate_ignores_the_verifier_folder_overrides(self):
        book = self.serve()
        empty = self.root / "empty"
        empty.mkdir(mode=0o700)
        overrides = {"STEER_IT_VERIFIER_DIR": str(self.place), "XDG_RUNTIME_DIR": str(self.root)}
        with mock.patch.dict(os.environ, overrides), mock.patch.object(gate, "FOLDER", empty):
            result, thread = self.gate_later(EVENT, wait=3)
            seen = []
            while thread.is_alive():
                seen += book.listed()
                time.sleep(0.05)
        self.assert_denied(result[0])
        self.assertEqual(seen, [])

if __name__ == "__main__":
    unittest.main()
