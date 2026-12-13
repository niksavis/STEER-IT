import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steerly import answer, page, verifier

REQUEST = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "mkfifo pipe"}, "cwd": "/work"}


def openssl(*arguments: str) -> None:
    subprocess.run(["openssl", *arguments], check=True, capture_output=True)


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.keys = self.root / "keys"
        self.keys.mkdir(mode=0o700)
        self.secret = self.root / "secret.pem"
        openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(self.secret))
        openssl("ec", "-in", str(self.secret), "-pubout", "-out", str(self.keys / "person.pem"))
        self.env = {"STEERLY_VERIFIER_DIR": str(self.root / "run"), "STEERLY_VERIFIER_KEYS": str(self.keys)}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)

    def steerly(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "steerly", *arguments], capture_output=True, text=True, env={**os.environ, **self.env}, timeout=30)

    def sign(self, hashed: str, nonce: str) -> bytes:
        data, signature = self.root / "data", self.root / "signature"
        data.write_bytes(verifier.message(hashed, nonce))
        openssl("dgst", "-sha256", "-sign", str(self.secret), "-out", str(signature), str(data))
        return signature.read_bytes()

    def open_request(self) -> dict:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if found := verifier.pending():
                return found[0]
            time.sleep(0.05)
        self.fail("the request did not show as pending")

    def signed_answer(self, book: verifier.Book, request_id: str, signature: bytes) -> bool:
        return book._answer(request_id, lambda hashed, nonce: verifier.signed(hashed, nonce, signature, self.keys))

    def serve(self) -> verifier.Book:
        place = self.root / "run"
        place.mkdir(mode=0o700)
        book = verifier.Book(self.keys)
        server = verifier.Server(place / "socket", book)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return book

    def test_answer_refuses_every_caller_and_leaves_the_prompt_answerable(self):
        book = self.serve()
        decided: list[str] = []
        thread = threading.Thread(target=lambda: decided.append(verifier.ask(REQUEST, 30)))
        thread.start()
        self.addCleanup(thread.join, 30)
        entry = self.open_request()
        for choice in ("--allow", "--deny"):
            with self.subTest(choice=choice):
                refused = self.steerly("answer", entry["id"], choice)
                self.assertEqual((refused.returncode, refused.stdout, refused.stderr.strip()), (1, "", answer.REFUSED))
        self.assertEqual([found["id"] for found in verifier.pending()], [entry["id"]])
        for _ in range(verifier.FAILED_LIMIT - 1):
            self.assertFalse(self.signed_answer(book, entry["id"], b"not a signature"))
        self.assertTrue(self.signed_answer(book, entry["id"], self.sign(entry["hash"], entry["nonce"])))
        thread.join(30)
        self.assertEqual(decided, ["allow"])

    def test_answer_sends_nothing_to_the_verifier(self):
        with mock.patch.object(verifier, "exchange") as exchanged:
            self.assertEqual(answer.run("abc", allow=True), 1)
        exchanged.assert_not_called()

    def test_answer_names_the_passkey_page(self):
        self.assertIn(f"http://localhost:{page.DEFAULT_PORT}/", answer.REFUSED)
        self.assertNotIn("not built", answer.REFUSED)

    def test_answer_needs_a_choice(self):
        missing = self.steerly("answer", "abc")
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--allow", missing.stderr)


if __name__ == "__main__":
    unittest.main()
