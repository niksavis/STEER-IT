import http.client
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steerly import gate, page, verifier, webauthn
from tests.test_passkeys import SoftKey

EVENT = {"hook_event_name": "PreToolUse", "session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "echo allowed by the phone"}, "cwd": "/work"}
OTHER = {**EVENT, "tool_input": {"command": "rm -r /work"}}


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.place = self.root / "run"
        self.place.mkdir(mode=0o700)
        self.keys = self.root / "keys"
        self.keys.mkdir(mode=0o700)
        self.store = self.root / "passkeys"
        self.book = verifier.Book(self.keys)
        self.page = page.Page(self.book, 0, self.store)
        self.book.origin, self.book.rp_id, self.book.store = self.page.origin, page.RP_ID, self.store
        server = verifier.Server(self.place / "socket", self.book)
        for serving in (self.page, server):
            threading.Thread(target=serving.serve_forever, daemon=True).start()
            self.addCleanup(serving.server_close)
            self.addCleanup(serving.shutdown)
        self.events: dict[int, bytes] = {}
        reader = mock.patch.object(gate, "_read", side_effect=lambda: self.events[threading.get_ident()])
        for patch in (mock.patch.object(gate, "FOLDER", self.place), mock.patch.object(gate.sys, "stderr", io.StringIO()), reader):
            patch.start()
            self.addCleanup(patch.stop)
        self.phone = SoftKey(self.root, "phone")
        self.stranger = SoftKey(self.root, "stranger")
        options = self.post("/register/options", {})[1]
        self.assertTrue(self.post("/register", {"challenge": options["challenge"], "registration": self.phone.registration(options["challenge"], self.page.origin)})[1]["ok"])

    def post(self, path: str, data: object, origin: str | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        self.addCleanup(connection.close)
        connection.request("POST", path, body=json.dumps(data).encode(), headers={"Host": f"localhost:{self.page.port}", "Origin": origin or self.page.origin, "Content-Type": "application/json"})
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def get(self, path: str) -> bytes:
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={"Host": f"localhost:{self.page.port}"})
        return connection.getresponse().read()

    def stranger_pem(self) -> bytes:
        import subprocess

        return subprocess.run(["openssl", "ec", "-in", str(self.stranger.secret), "-pubout"], check=True, capture_output=True).stdout

    def gate_later(self, event: dict, wait: int = 30) -> tuple[list, threading.Thread]:
        result: list = []

        allowed: list[str] = []

        def run():
            self.events[threading.get_ident()] = json.dumps(event).encode()
            code = gate.run(wait, allowed.append)
            result.append((code, allowed[0] if allowed else "", ""))

        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 60)
        self.open_call(event)
        return result, thread

    def open_call(self, event: dict) -> str:
        wanted = verifier.request_hash(event)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            for entry in json.loads(self.get("/pending")):
                if entry["hash"] == wanted:
                    return entry["id"]
            time.sleep(0.05)
        self.fail("the call did not show on the page")

    def answer(self, request_id: str, key: SoftKey, credential: str | None = None, challenge: bytes | None = None) -> tuple[int, dict]:
        status, options = self.post("/answer/options", {"id": request_id})
        self.assertEqual((status, options["allow"]), (200, [self.phone.id]))
        signed = key.assertion(challenge or webauthn.decode(options["challenge"]), self.page.origin, credential=credential)
        return self.post("/answer", {"id": request_id, "assertion": signed})

    def assert_allowed(self, result: list, thread: threading.Thread) -> None:
        thread.join(30)
        code, out, err = result[0]
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_the_phone_allows_one_gated_call_end_to_end(self):
        result, thread = self.gate_later(EVENT)
        request_id = self.open_call(EVENT)
        self.assertIn(f'data-id="{request_id}"'.encode(), self.get("/"))
        status, answer = self.answer(request_id, self.phone)
        self.assertEqual((status, answer), (200, {"ok": True}))
        self.assert_allowed(result, thread)
        self.assertEqual(json.loads(self.get("/pending")), [])
        self.assertEqual(self.post("/answer/options", {"id": request_id})[0], 404)

    def test_the_route_refuses_another_key_another_call_and_a_key_outside_the_passkey_folder(self):
        result, thread = self.gate_later(EVENT)
        other_result, other_thread = self.gate_later(OTHER, wait=3)
        request_id, other_id = self.open_call(EVENT), self.open_call(OTHER)
        (self.keys / "stranger.pem").write_bytes(self.stranger_pem())
        self.assertFalse(self.answer(request_id, self.stranger, credential=self.phone.id)[1]["ok"])
        self.assertFalse(self.answer(request_id, self.stranger)[1]["ok"])
        other_options = self.post("/answer/options", {"id": other_id})[1]
        self.assertFalse(self.answer(request_id, self.phone, challenge=webauthn.decode(other_options["challenge"]))[1]["ok"])
        self.assertEqual(self.post("/answer", {"id": request_id, "assertion": self.phone.assertion(webauthn.challenge(verifier.request_hash(EVENT), "0" * 32), self.page.origin)})[1]["ok"], False)
        self.assertEqual(self.post("/answer", {"id": request_id, "assertion": self.phone.assertion(b"x", "http://localhost:1")}, origin="http://evil.example")[0], 403)
        self.assertTrue(self.answer(request_id, self.phone)[1]["ok"])
        self.assert_allowed(result, thread)
        other_thread.join(30)
        self.assertEqual(other_result[0][0], 2)

    def test_junk_answers_do_not_lock_out_the_real_answer(self):
        result, thread = self.gate_later(EVENT)
        request_id = self.open_call(EVENT)
        challenge = webauthn.decode(self.post("/answer/options", {"id": request_id})[1]["challenge"])
        junk = [
            self.stranger.assertion(challenge, self.page.origin),
            self.phone.assertion(b"another challenge", self.page.origin),
            self.phone.assertion(challenge, "http://localhost:1"),
            self.phone.assertion(challenge, self.page.origin, flags=0x01),
            {**self.phone.assertion(challenge, self.page.origin), "signature": "a+b"},
            "not an assertion",
            {"id": 7},
        ]
        for _ in range(3):
            for assertion in junk:
                self.assertFalse(self.post("/answer", {"id": request_id, "assertion": assertion})[1]["ok"])
        self.assertTrue(self.answer(request_id, self.phone)[1]["ok"])
        self.assert_allowed(result, thread)

    def test_bad_signatures_of_the_registered_id_count_toward_the_limit(self):
        result, thread = self.gate_later(EVENT, wait=5)
        request_id = self.open_call(EVENT)
        for _ in range(verifier.FAILED_LIMIT):
            self.assertFalse(self.answer(request_id, self.stranger, credential=self.phone.id)[1]["ok"])
        self.assertFalse(self.answer(request_id, self.phone)[1]["ok"])
        thread.join(30)
        self.assertEqual(result[0][0], 2)

    def test_a_check_that_cannot_run_does_not_count_toward_the_limit(self):
        result, thread = self.gate_later(EVENT)
        request_id = self.open_call(EVENT)
        with mock.patch.object(verifier, "OPENSSL_PATH", str(self.root / "nothing")):
            for _ in range(verifier.FAILED_LIMIT + 1):
                self.assertFalse(self.answer(request_id, self.phone)[1]["ok"])
        self.assertTrue(self.answer(request_id, self.phone)[1]["ok"])
        self.assert_allowed(result, thread)

    def test_parallel_bad_answers_check_at_most_the_limit(self):
        result, thread = self.gate_later(EVENT, wait=20)
        request_id = self.open_call(EVENT)
        challenge = webauthn.decode(self.post("/answer/options", {"id": request_id})[1]["challenge"])
        bad = self.stranger.assertion(challenge, self.page.origin, credential=self.phone.id)
        checked = []
        real = webauthn.verdict
        counting = lambda *arguments: checked.append(1) or real(*arguments)
        with mock.patch.object(webauthn, "verdict", side_effect=counting):
            senders = [threading.Thread(target=self.post, args=("/answer", {"id": request_id, "assertion": bad})) for _ in range(24)]
            for sender in senders:
                sender.start()
            for sender in senders:
                sender.join(60)
        self.assertLessEqual(len(checked), verifier.FAILED_LIMIT)
        self.assertFalse(self.answer(request_id, self.phone)[1]["ok"])

    def test_answer_options_refuse_a_public_passkey_folder_without_its_path(self):
        result, thread = self.gate_later(EVENT, wait=3)
        request_id = self.open_call(EVENT)
        self.store.chmod(0o755)
        self.addCleanup(self.store.chmod, 0o700)
        status, answer = self.post("/answer/options", {"id": request_id})
        self.assertEqual(status, 400)
        self.assertNotIn(str(self.root), answer["error"])
        self.assertIn("passkey folder", answer["error"])

    def test_the_page_script_answers_with_textcontent_only(self):
        self.assertIn(b"navigator.credentials.get", page.PAGE_SCRIPT)
        self.assertNotIn(b"innerHTML", page.PAGE_SCRIPT)
        self.assertIn(b'<script src="/page.js"></script>', self.get("/"))


if __name__ == "__main__":
    unittest.main()
