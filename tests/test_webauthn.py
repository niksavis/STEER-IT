import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import passkeys, verifier, webauthn

REQUEST = {"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "mkfifo pipe"}, "cwd": "/work"}
OTHER = {**REQUEST, "tool_input": {"command": "rm pipe"}}
ORIGIN = "http://localhost:8443"
RP_ID = "localhost"


def openssl(*arguments: str) -> None:
    subprocess.run(["openssl", *arguments], check=True, capture_output=True)


class WebAuthnTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.keys = self.root / "keys"
        self.keys.mkdir(mode=0o700)
        self.secret = self.root / "secret.pem"
        openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(self.secret))
        openssl("ec", "-in", str(self.secret), "-pubout", "-out", str(self.keys / "phone.pem"))
        self.hashed, self.nonce = verifier.request_hash(REQUEST), "ab" * 16

    def assertion(self, hashed=None, nonce=None, kind="webauthn.get", origin=ORIGIN, rp_id=RP_ID, flags=0x05, cross=None, key=None) -> dict:
        about = {"type": kind, "challenge": webauthn.encode(webauthn.challenge(hashed or self.hashed, nonce or self.nonce)), "origin": origin}
        if cross is not None:
            about["crossOrigin"] = cross
        client = json.dumps(about).encode()
        data = hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + (0).to_bytes(4, "big")
        signed, signature = self.root / "signed", self.root / "signature"
        signed.write_bytes(data + hashlib.sha256(client).digest())
        openssl("dgst", "-sha256", "-sign", str(key or self.secret), "-out", str(signature), str(signed))
        return {"authenticatorData": webauthn.encode(data), "clientDataJSON": webauthn.encode(client), "signature": webauthn.encode(signature.read_bytes())}

    def check(self, assertion: dict) -> bool:
        return webauthn.checked_with(assertion, webauthn.challenge(self.hashed, self.nonce), (self.keys / "phone.pem").read_bytes(), ORIGIN, RP_ID)

    def test_a_valid_assertion_over_the_exact_request_passes(self):
        self.assertTrue(self.check(self.assertion()))

    def test_the_check_of_an_approval_puts_no_file_where_another_program_finds_it(self):
        assertion = self.assertion()
        with mock.patch.dict(os.environ, {"TMPDIR": "/dev/null/none"}), mock.patch.object(tempfile, "tempdir", "/dev/null/none"):
            self.assertTrue(self.check(assertion))

    def test_an_assertion_with_one_wrong_part_is_refused(self):
        stranger = self.root / "stranger.pem"
        openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(stranger))
        cases = {
            "another request": self.assertion(hashed=verifier.request_hash(OTHER)),
            "another nonce": self.assertion(nonce="cd" * 16),
            "a create ceremony": self.assertion(kind="webauthn.create"),
            "another origin": self.assertion(origin="http://localhost:9999"),
            "another rp id": self.assertion(rp_id="example.com"),
            "no user verification": self.assertion(flags=0x01),
            "no user presence": self.assertion(flags=0x04),
            "a cross-origin frame": self.assertion(cross=True),
            "a key that is not listed": self.assertion(key=stranger),
        }
        for name, assertion in cases.items():
            with self.subTest(name):
                self.assertFalse(self.check(assertion))

    def test_a_changed_or_malformed_assertion_is_refused(self):
        good = self.assertion()
        data = bytearray(webauthn.decode(good["authenticatorData"]))
        data[-1] ^= 1
        cases = {
            "changed authenticator data": {**good, "authenticatorData": webauthn.encode(bytes(data))},
            "not base64url": {**good, "signature": "!!!"},
            "a missing field": {key: value for key, value in good.items() if key != "signature"},
            "client data that is not json": {**good, "clientDataJSON": webauthn.encode(b"not json")},
            "a number for a field": {**good, "signature": 7},
            "short authenticator data": {**good, "authenticatorData": webauthn.encode(webauthn.decode(good["authenticatorData"])[:36])},
            "padded base64": {**good, "signature": good["signature"] + "="},
            "standard base64 letters": {**good, "signature": good["signature"].replace("-", "+").replace("_", "/") + ("+" if "-" not in good["signature"] and "_" not in good["signature"] else "")},
            "deeply nested client data": {**good, "clientDataJSON": webauthn.encode(b"[" * 4000)},
            "a request id that is not text": None,
        }
        for name, assertion in cases.items():
            with self.subTest(name):
                if assertion is None:
                    self.assertFalse(verifier.Book(origin=ORIGIN, rp_id=RP_ID).answer_assertion(["not", "text"], good))
                else:
                    self.assertFalse(self.check(assertion))

    def test_the_verifier_allows_once_and_refuses_a_reused_nonce(self):
        store = self.root / "passkeys"
        credential = webauthn.encode(b"phone")
        passkeys.store(store, {"id": credential, "alg": passkeys.ES256, "curve": "P-256", "pem": (self.keys / "phone.pem").read_text()})
        book = verifier.Book(origin=ORIGIN, rp_id=RP_ID, store=store)
        decided: list[str] = []
        thread = threading.Thread(target=lambda: decided.append(book.ask(REQUEST, 20)))
        thread.start()
        self.addCleanup(thread.join, 30)
        deadline = time.monotonic() + 10
        while not book.listed() and time.monotonic() < deadline:
            time.sleep(0.02)
        entry = book.listed()[0]
        answer = {**self.assertion(hashed=entry["hash"], nonce=entry["nonce"]), "id": credential}
        self.assertFalse(book.answer_assertion(entry["id"], {**answer, "id": webauthn.encode(b"other")}))
        self.assertTrue(book.answer_assertion(entry["id"], answer))
        thread.join(30)
        self.assertEqual(decided, ["allow"])
        self.assertFalse(book.answer_assertion(entry["id"], answer))
        again: list[str] = []
        second = threading.Thread(target=lambda: again.append(book.ask(REQUEST, 2)))
        second.start()
        while not book.listed() and time.monotonic() < deadline + 10:
            time.sleep(0.02)
        later = book.listed()[0]
        self.assertNotEqual(later["nonce"], entry["nonce"])
        self.assertFalse(book.answer_assertion(later["id"], answer))
        second.join(30)
        self.assertEqual(again, ["deny"])

    def test_a_verifier_without_origin_and_rp_id_refuses_assertions(self):
        book = verifier.Book()
        self.assertFalse(book.answer_assertion("any", self.assertion()))


if __name__ == "__main__":
    unittest.main()
