import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import answer, page, verifier
from tests.test_passkeys import SoftKey, passkey_answer, passkey_book

REQUEST = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "mkfifo pipe"}, "cwd": "/work"}


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.env = {"STEER_IT_VERIFIER_DIR": str(self.root / "run")}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)

    def steer_it(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "steer_it", *arguments], capture_output=True, text=True, env={**os.environ, **self.env}, timeout=30)

    def open_request(self) -> dict:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if found := verifier.pending():
                return found[0]
            time.sleep(0.05)
        self.fail("the request did not show as pending")

    def serve(self) -> verifier.Book:
        place = self.root / "run"
        place.mkdir(mode=0o700)
        book, self.key = passkey_book(self.root)
        self.stranger = SoftKey(self.root, "stranger")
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
                refused = self.steer_it("answer", entry["id"], choice)
                self.assertEqual((refused.returncode, refused.stdout, refused.stderr.strip()), (1, "", answer.REFUSED))
        self.assertEqual([found["id"] for found in verifier.pending()], [entry["id"]])
        for _ in range(verifier.FAILED_LIMIT - 1):
            self.assertFalse(passkey_answer(book, self.key, entry["id"], entry["hash"], entry["nonce"], signer=self.stranger))
        self.assertTrue(passkey_answer(book, self.key, entry["id"], entry["hash"], entry["nonce"]))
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
        missing = self.steer_it("answer", "abc")
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--allow", missing.stderr)


if __name__ == "__main__":
    unittest.main()
