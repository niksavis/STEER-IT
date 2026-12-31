import base64
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import verifier, webauthn
from tests.test_passkeys import PAGE_ORIGIN, SoftKey, passkey_answer, passkey_book

REQUEST = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "mkfifo pipe"}, "cwd": "/work"}
OTHER = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "rm pipe"}, "cwd": "/work"}


def openssl(*arguments: str) -> None:
    subprocess.run(["openssl", *arguments], check=True, capture_output=True)


class VerifierTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.place = self.root / "run"
        self.secret = self.root / "secret.pem"
        openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(self.secret))
        config = self.root / "config" / "steer-it"
        config.mkdir(parents=True)
        (config / "config.toml").write_text("[page]\nport = 0\n")
        self.env = {"STEER_IT_VERIFIER_DIR": str(self.place), "XDG_CONFIG_HOME": str(self.root / "config")}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.server, "stop")

    def server(self, action: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "steer_it", "server", action], capture_output=True, text=True, env={**os.environ, **self.env}, timeout=30)

    def start(self) -> None:
        started = self.server("start")
        log = self.place / "server.log"
        told = log.read_text(errors="replace") if log.exists() else ""
        self.assertEqual(started.returncode, 0, f"stdout: {started.stdout} stderr: {started.stderr} server.log: {told}")

    def sign(self, key: Path, hashed: str, nonce: str) -> bytes:
        data, signature = self.root / "data", self.root / "signature"
        data.write_bytes(verifier.message(hashed, nonce))
        openssl("dgst", "-sha256", "-sign", str(key), "-out", str(signature), str(data))
        return signature.read_bytes()

    def asking(self, request: dict, timeout: float = 20) -> tuple[list[str], threading.Thread]:
        answer: list[str] = []
        thread = threading.Thread(target=lambda: answer.append(verifier.ask(request, timeout)))
        thread.start()
        self.addCleanup(thread.join, 30)
        return answer, thread

    def asking_book(self, book: verifier.Book, request: dict, timeout: float = 20) -> tuple[list[str], threading.Thread]:
        answer: list[str] = []
        thread = threading.Thread(target=lambda: answer.append(book.ask(request, timeout)))
        thread.start()
        self.addCleanup(thread.join, 30)
        return answer, thread

    def book_entry(self, book: verifier.Book, request: dict) -> dict:
        wanted = verifier.request_hash(request)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            for entry in book.listed():
                if entry["hash"] == wanted:
                    return entry
            time.sleep(0.05)
        self.fail("the request did not show as pending")

    def open_request(self, request: dict) -> dict:
        wanted = verifier.request_hash(request)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            for entry in verifier.pending():
                if entry["hash"] == wanted:
                    return entry
            time.sleep(0.05)
        self.fail("the request did not show as pending")

    def test_server_socket_has_no_answer_operation_for_a_raw_signature(self):
        self.start()
        answer, thread = self.asking(REQUEST, timeout=4)
        entry = self.open_request(REQUEST)
        raw = {"op": "answer", "id": entry["id"], "signature": base64.b64encode(self.sign(self.secret, entry["hash"], entry["nonce"])).decode("ascii")}
        self.assertNotEqual(verifier.exchange(self.place / "socket", raw, 30), [{"ok": True}])
        self.assertEqual([found["id"] for found in verifier.pending()], [entry["id"]])
        thread.join(10)
        self.assertEqual(answer, ["deny"])

    def test_request_hash_is_stable_and_changes_with_one_character(self):
        same = {"cwd": "/work", "tool_input": {"command": "mkfifo pipe"}, "tool_name": "Bash", "session_id": "s-1"}
        self.assertEqual(verifier.request_hash(REQUEST), verifier.request_hash(same))
        changed = {**REQUEST, "tool_input": {"command": "mkfifo pipf"}}
        self.assertNotEqual(verifier.request_hash(REQUEST), verifier.request_hash(changed))
        self.assertRegex(verifier.request_hash(REQUEST), r"^[0-9a-f]{64}$")

    def test_verifier_allows_only_a_valid_passkey_answer_over_the_exact_request(self):
        book, key = passkey_book(self.root)
        stranger = SoftKey(self.root, "stranger")
        answer, thread = self.asking_book(book, REQUEST)
        entry = self.book_entry(book, REQUEST)
        self.assertEqual(sorted(entry["request"]), ["cwd", "session_id", "tool_input", "tool_name"])
        self.assertFalse(passkey_answer(book, key, entry["id"], entry["hash"], entry["nonce"], signer=stranger))
        self.assertFalse(passkey_answer(book, key, entry["id"], verifier.request_hash(OTHER), entry["nonce"]))
        good = key.assertion(webauthn.challenge(entry["hash"], entry["nonce"]), PAGE_ORIGIN, credential=key.id)
        self.assertFalse(book.answer_assertion(entry["id"], {**good, "signature": webauthn.encode(b"not a signature")}))
        self.assertEqual(answer, [])
        self.assertTrue(passkey_answer(book, key, entry["id"], entry["hash"], entry["nonce"]))
        thread.join(10)
        self.assertEqual(answer, ["allow"])

    def test_verifier_refuses_another_request_a_reused_nonce_and_an_expired_request(self):
        book, key = passkey_book(self.root)
        first, first_thread = self.asking_book(book, REQUEST)
        second, second_thread = self.asking_book(book, OTHER)
        one, two = self.book_entry(book, REQUEST), self.book_entry(book, OTHER)
        self.assertFalse(passkey_answer(book, key, two["id"], one["hash"], one["nonce"]))
        self.assertTrue(passkey_answer(book, key, one["id"], one["hash"], one["nonce"]))
        self.assertFalse(passkey_answer(book, key, one["id"], one["hash"], one["nonce"]))
        first_thread.join(10)
        self.assertEqual(first, ["allow"])
        self.assertEqual(second, [])
        late, late_thread = self.asking_book(book, {**REQUEST, "cwd": "/late"}, timeout=1)
        entry = self.book_entry(book, {**REQUEST, "cwd": "/late"})
        late_thread.join(10)
        self.assertEqual(late, ["deny"])
        self.assertFalse(passkey_answer(book, key, entry["id"], entry["hash"], entry["nonce"]))
        book.store.chmod(0o770)
        self.assertFalse(passkey_answer(book, key, two["id"], two["hash"], two["nonce"]))
        book.store.chmod(0o700)
        self.assertTrue(passkey_answer(book, key, two["id"], two["hash"], two["nonce"]))
        second_thread.join(10)
        self.assertEqual(second, ["allow"])

    def test_server_start_stop_and_an_ask_with_no_server(self):
        self.assertEqual(verifier.ask(REQUEST, 2), "deny")
        self.start()
        again = self.server("start")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("runs already", again.stdout + again.stderr)
        self.assertEqual(self.server("status").returncode, 0)
        self.assertEqual(verifier.ask({**REQUEST, "tool_input": {"command": "x" * 100000}}, 20), "deny")
        self.assertEqual(oct(self.place.stat().st_mode & 0o777), "0o700")
        self.assertEqual(self.server("stop").returncode, 0)
        self.assertFalse((self.place / "socket").exists())
        self.assertNotEqual(self.server("status").returncode, 0)
        self.assertEqual(verifier.ask(REQUEST, 2), "deny")
        self.start()
        self.assertEqual(self.server("status").returncode, 0)


    def in_process(self) -> verifier.Book:
        self.place.mkdir(mode=0o700, exist_ok=True)
        book = verifier.Book()
        server = verifier.Server(self.place / "socket", book)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return book

    def test_a_client_that_sends_slowly_is_cut_off_at_the_read_deadline(self):
        self.in_process()
        with mock.patch.object(verifier, "READ_TIMEOUT", 1), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(self.place / "socket"))
            started = time.monotonic()
            reply = b""
            client.settimeout(0.3)
            while not reply.endswith(b"\n") and time.monotonic() - started < 8:
                try:
                    client.sendall(b"{")
                except OSError:
                    pass
                try:
                    reply += client.recv(1024)
                except TimeoutError:
                    continue
            elapsed = time.monotonic() - started
        self.assertEqual(json.loads(reply), {"decision": "deny", "ok": False})
        self.assertLess(elapsed, 3)

    def test_held_asks_up_to_the_open_limit_make_a_new_ask_deny_and_free_their_slots(self):
        book = verifier.Book()
        done = threading.Event()
        threads = [threading.Thread(target=book.ask, args=({**REQUEST, "cwd": f"/work/{number}"}, 30, done.is_set)) for number in range(verifier.OPEN_LIMIT)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 10
        while len(book.listed()) < verifier.OPEN_LIMIT and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(book.listed()), verifier.OPEN_LIMIT)
        started = time.monotonic()
        self.assertEqual(book.ask(OTHER, 30), "deny")
        self.assertLess(time.monotonic() - started, 1)
        done.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(book.listed(), [])

    def test_a_symlinked_passkey_entry_is_not_used_for_a_check(self):
        book, key = passkey_book(self.root)
        answer, thread = self.asking_book(book, REQUEST)
        entry = self.book_entry(book, REQUEST)
        stored = next(book.store.glob("*.json"))
        outside = self.root / "outside.json"
        stored.rename(outside)
        stored.symlink_to(outside)
        self.assertFalse(passkey_answer(book, key, entry["id"], entry["hash"], entry["nonce"]))
        stored.unlink()
        stored.write_bytes(outside.read_bytes())
        self.assertTrue(passkey_answer(book, key, entry["id"], entry["hash"], entry["nonce"]))
        thread.join(10)
        self.assertEqual(answer, ["allow"])

    def test_server_start_keeps_server_log_under_its_size_limit(self):
        self.place.mkdir(mode=0o700)
        log = self.place / "server.log"
        log.write_bytes(b"x" * (verifier.LOG_LIMIT + 1))
        self.start()
        self.assertLess(log.stat().st_size, verifier.LOG_LIMIT)
        self.assertEqual((self.place / "server.log.1").stat().st_size, verifier.LOG_LIMIT + 1)

    def test_a_server_that_stops_at_start_names_the_full_path_of_its_log(self):
        (self.root / "config" / "steer-it" / "config.toml").write_text('[page]\nport = "made-up"\n')
        started = self.server("start")
        self.assertEqual(started.returncode, 1)
        self.assertEqual(started.stderr, f"STEER-IT server stopped at start; see {self.place / 'server.log'}\n")
        self.assertIn("cannot serve the page", (self.place / "server.log").read_text())

    def test_a_log_that_cannot_be_opened_is_named_with_its_full_path(self):
        (self.place / "server.log").mkdir(parents=True)
        self.place.chmod(0o700)
        started = self.server("start")
        self.assertEqual(started.returncode, 1)
        self.assertEqual(started.stderr, f"STEER-IT server cannot open its log {self.place / 'server.log'}: Is a directory\n")

    def test_a_server_that_does_not_answer_names_the_full_path_of_its_log(self):
        said = io.StringIO()
        with mock.patch.object(verifier, "START_WAIT", 0), mock.patch.object(verifier.subprocess, "Popen"), contextlib.redirect_stderr(said):
            self.assertEqual(verifier.start(), 1)
        self.assertEqual(said.getvalue(), f"STEER-IT server did not answer within 10 s; see {self.place / 'server.log'}\n")

    def told_at_start(self, codes: list[int | None], own: bool) -> str:
        said, left = io.StringIO(), list(codes)
        child = mock.Mock(poll=lambda: left.pop(0) if len(left) > 1 else left[0])
        with (
            mock.patch.object(verifier.subprocess, "Popen", return_value=child),
            mock.patch.object(verifier, "_alive", return_value=False),
            mock.patch.object(verifier, "_port", return_value=9123),
            mock.patch.object(verifier, "_own_server", return_value=own),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(verifier.start(), 1)
        return said.getvalue()

    def test_a_server_that_ends_between_two_looks_gives_the_message_of_its_code(self):
        own = "a STEER-IT server runs already on port 9123\n"
        other = "STEER-IT server: port 9123 is taken. Stop that program, then run steer server start\n"
        stopped = f"STEER-IT server stopped at start; see {self.place / 'server.log'}\n"
        for before in range(4):
            for code, is_own, message in ((verifier.PORT_TAKEN, True, own), (verifier.PORT_TAKEN, False, other), (1, True, stopped), (0, True, stopped)):
                with self.subTest(before=before, code=code, own=is_own):
                    self.assertEqual(self.told_at_start([None] * before + [code], is_own), message)


if __name__ == "__main__":
    unittest.main()
