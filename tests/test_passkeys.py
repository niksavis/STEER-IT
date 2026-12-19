import hashlib
import http.client
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import doctor, page, passkeys, verifier, webauthn

RP_ID = "localhost"


def openssl(*arguments: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["openssl", *arguments], check=True, capture_output=True, input=data).stdout


class SoftKey:
    def __init__(self, folder: Path, name: str, curve: str = "prime256v1"):
        self.secret = folder / f"{name}.key"
        openssl("ecparam", "-name", curve, "-genkey", "-noout", "-out", str(self.secret))
        self.spki = openssl("ec", "-in", str(self.secret), "-pubout", "-outform", "DER")
        self.raw_id = hashlib.sha256(name.encode() + self.spki).digest()
        self.id = webauthn.encode(self.raw_id)

    def cose(self) -> bytes:
        x, y = self.spki[27:59], self.spki[59:91]
        return bytes.fromhex("a5010203262001") + b"\x21\x58\x20" + x + b"\x22\x58\x20" + y

    def registration(self, challenge: str, origin: str, flags: int = 0x45, rp_id: str = RP_ID, **changes) -> dict:
        client = json.dumps({"type": "webauthn.create", "challenge": challenge, "origin": origin}).encode()
        data = hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + (0).to_bytes(4, "big") + bytes(16) + len(self.raw_id).to_bytes(2, "big") + self.raw_id + self.cose()
        found = {"id": self.id, "clientDataJSON": webauthn.encode(client), "authenticatorData": webauthn.encode(data), "publicKey": webauthn.encode(self.spki), "publicKeyAlgorithm": -7, "transports": ["hybrid", "internal"], "attachment": "cross-platform"}
        return {**found, **changes}

    def assertion(self, challenge: bytes, origin: str, flags: int = 0x05, credential: str | None = None) -> dict:
        client = json.dumps({"type": "webauthn.get", "challenge": webauthn.encode(challenge), "origin": origin}).encode()
        data = hashlib.sha256(RP_ID.encode()).digest() + bytes([flags]) + (1).to_bytes(4, "big")
        signed = self.secret.with_suffix(".signed")
        signed.write_bytes(data + hashlib.sha256(client).digest())
        signature = openssl("dgst", "-sha256", "-sign", str(self.secret), str(signed))
        return {"id": credential or self.id, "authenticatorData": webauthn.encode(data), "clientDataJSON": webauthn.encode(client), "signature": webauthn.encode(signature)}


PAGE_ORIGIN = "http://localhost:8799"


def passkey_book(root: Path, name: str = "person") -> tuple[verifier.Book, SoftKey]:
    key = SoftKey(root, name)
    store = root / "passkeys"
    pem = openssl("ec", "-in", str(key.secret), "-pubout").decode("ascii")
    passkeys.store(store, {"id": key.id, "alg": passkeys.ES256, "curve": "P-256", "pem": pem})
    return verifier.Book(origin=PAGE_ORIGIN, rp_id=RP_ID, store=store), key


def passkey_answer(book: verifier.Book, key: SoftKey, request_id: str, hashed: str, nonce: str, signer: SoftKey | None = None) -> bool:
    return book.answer_assertion(request_id, (signer or key).assertion(webauthn.challenge(hashed, nonce), PAGE_ORIGIN, credential=key.id))


class PasskeyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.store = self.root / "config" / "steer-it" / "passkeys"
        self.page = page.Page(verifier.Book(), 0, self.store)
        threading.Thread(target=self.page.serve_forever, daemon=True).start()
        self.addCleanup(self.page.server_close)
        self.addCleanup(self.page.shutdown)
        self.phone = SoftKey(self.root, "phone")

    def post(self, path: str, data: object, origin: str | None = None, host: str | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        self.addCleanup(connection.close)
        body = json.dumps(data).encode()
        headers = {"Host": host or f"localhost:{self.page.port}", "Origin": origin or self.page.origin, "Content-Type": "application/json"}
        connection.request("POST", path, body=body, headers=headers)
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def register(self, key: SoftKey, authorizer: SoftKey | None = None, claimed: str | None = None, **changes) -> tuple[int, dict]:
        status, options = self.post("/register/options", {})
        self.assertEqual(status, 200)
        authorization = None
        if options["authorize"] and authorizer:
            authorization = authorizer.assertion(webauthn.decode(options["authorize"]), self.page.origin, credential=claimed)
        registration = key.registration(options["challenge"], self.page.origin, **changes)
        return self.post("/register", {"challenge": options["challenge"], "registration": registration, "authorization": authorization})

    def test_first_registration_stores_the_key_by_its_credential_id(self):
        status, answer = self.register(self.phone)
        self.assertEqual((status, answer["ok"], answer["id"]), (200, True, self.phone.id))
        path = self.store / (hashlib.sha256(self.phone.raw_id).hexdigest() + ".json")
        entry = json.loads(path.read_text())
        self.assertEqual((entry["id"], entry["alg"], entry["curve"], entry["attachment"], entry["transports"]), (self.phone.id, -7, "P-256", "cross-platform", ["hybrid", "internal"]))
        self.assertEqual(openssl("pkey", "-pubin", "-outform", "DER", data=entry["pem"].encode()), self.phone.spki)
        self.assertEqual((self.store.stat().st_mode & 0o777, path.stat().st_mode & 0o777), (0o700, 0o600))
        self.assertEqual(passkeys.key_for(self.store, self.phone.id), entry["pem"].encode())
        self.assertIsNone(passkeys.key_for(self.store, SoftKey(self.root, "other").id))

    def test_registration_refuses_a_wrong_or_unverified_registration(self):
        other = SoftKey(self.root, "other")
        p384 = SoftKey(self.root, "p384", "secp384r1")
        cases = {
            "another origin": {"origin": "http://localhost:1"},
            "no user verification": {"flags": 0x41},
            "no attested data": {"flags": 0x05},
            "another relying party": {"rp_id": "example.com"},
            "RS256": {"publicKeyAlgorithm": -257},
            "key not in the authenticator data": {"publicKey": webauthn.encode(other.spki)},
            "P-384 key": {"publicKey": webauthn.encode(p384.spki)},
            "id not in the authenticator data": {"id": other.id},
            "bad encoding": {"clientDataJSON": "a+b"},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                origin = changes.pop("origin", None)
                status, options = self.post("/register/options", {})
                registration = self.phone.registration(options["challenge"], origin or self.page.origin, **changes)
                status, answer = self.post("/register", {"challenge": options["challenge"], "registration": registration})
                self.assertEqual((status, answer["ok"]), (400, False), answer)
        self.assertEqual(passkeys.stored(self.store), [])

    def test_registration_refuses_a_reused_or_unknown_challenge_and_a_foreign_origin_or_host(self):
        status, options = self.post("/register/options", {})
        registration = self.phone.registration(options["challenge"], self.page.origin)
        self.assertEqual(self.post("/register", {"challenge": options["challenge"], "registration": registration}, origin="http://evil.example")[0], 403)
        self.assertEqual(self.post("/register", {"challenge": options["challenge"], "registration": registration}, host=f"127.0.0.1:{self.page.port}")[0], 403)
        self.assertEqual(self.post("/register/options", {}, origin="null")[0], 403)
        other_challenge = self.phone.registration(webauthn.encode(b"x" * 32), self.page.origin)
        self.assertEqual(self.post("/register", {"challenge": options["challenge"], "registration": other_challenge})[0], 400)
        self.assertEqual(self.post("/register", {"challenge": options["challenge"], "registration": registration})[1]["ok"], False)
        self.assertEqual(passkeys.stored(self.store), [])
        fresh = self.post("/register/options", {})[1]
        later = page.time.monotonic() + page.CHALLENGE_SECONDS + 1
        with mock.patch.object(page.time, "monotonic", return_value=later):
            expired = self.post("/register", {"challenge": fresh["challenge"], "registration": self.phone.registration(fresh["challenge"], self.page.origin)})[1]
        self.assertEqual((expired["ok"], expired["error"]), (False, "the registration challenge is unknown or expired; start again"))
        self.assertEqual(passkeys.stored(self.store), [])

    def test_a_second_passkey_needs_an_answer_from_a_registered_one(self):
        self.assertTrue(self.register(self.phone)[1]["ok"])
        laptop, stranger = SoftKey(self.root, "laptop"), SoftKey(self.root, "stranger")
        self.assertEqual(self.register(laptop)[1]["error"], "a new passkey needs an answer from a registered passkey first")
        self.assertFalse(self.register(laptop, authorizer=stranger)[1]["ok"])
        self.assertFalse(self.register(laptop, authorizer=stranger, claimed=self.phone.id)[1]["ok"])
        self.assertFalse(self.register(self.phone, authorizer=self.phone)[1]["ok"])
        self.assertEqual([entry["id"] for entry in passkeys.stored(self.store)], [self.phone.id])
        self.assertTrue(self.register(laptop, authorizer=self.phone)[1]["ok"])
        self.assertEqual(sorted(entry["id"] for entry in passkeys.stored(self.store)), sorted([self.phone.id, laptop.id]))

    def test_registration_fails_closed_when_the_store_holds_a_file_it_cannot_read(self):
        self.assertTrue(self.register(self.phone)[1]["ok"])
        stored = next(self.store.glob("*.json"))
        stored.write_text('{"id": "trunc')
        status, answer = self.post("/register/options", {})
        self.assertEqual(status, 400)
        self.assertIn(stored.name, answer["error"])
        self.assertEqual(len(list(self.store.glob("*.json"))), 1)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}):
            self.assertTrue(any(line.startswith("warning:") and stored.name in line for line in doctor._passkeys()))

    def test_registration_refuses_a_key_off_the_curve_and_backup_state_without_eligibility(self):
        status, options = self.post("/register/options", {})
        broken = bytearray(self.phone.spki)
        broken[-1] ^= 1
        registration = self.phone.registration(options["challenge"], self.page.origin, publicKey=webauthn.encode(bytes(broken)))
        data = bytearray(webauthn.decode(registration["authenticatorData"]))
        data[-1] ^= 1
        registration["authenticatorData"] = webauthn.encode(bytes(data))
        answer = self.post("/register", {"challenge": options["challenge"], "registration": registration})[1]
        self.assertEqual((answer["ok"], answer["error"]), (False, "the passkey is not an ES256 key on the P-256 curve"))
        self.assertEqual(self.register(self.phone, flags=0x55)[1]["ok"], False)
        self.assertEqual(passkeys.stored(self.store), [])

    def test_post_needs_the_exact_origin_and_survives_a_hostile_body(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        self.addCleanup(connection.close)
        connection.request("POST", "/register/options", body=b"{}", headers={"Host": f"localhost:{self.page.port}", "Content-Type": "application/json"})
        answer = connection.getresponse()
        self.assertEqual(answer.status, 403)
        answer.read()
        status, options = self.post("/register/options", {})
        body = b'{"challenge": "' + options["challenge"].encode() + b'", "registration": ' + b"[" * 50000 + b"]" * 50000 + b"}"
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=30)
        self.addCleanup(connection.close)
        connection.request("POST", "/register", body=body, headers={"Host": f"localhost:{self.page.port}", "Origin": self.page.origin, "Content-Type": "application/json"})
        answer = connection.getresponse()
        self.assertIn(answer.status, (400, 500))
        self.assertFalse(json.loads(answer.read())["ok"])
        self.assertTrue(self.register(self.phone)[1]["ok"])

    def test_the_registration_page_is_escaped_static_html_with_its_script(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", "/register", headers={"Host": f"localhost:{self.page.port}"})
        answer = connection.getresponse()
        text = answer.read().decode()
        self.assertEqual(answer.status, 200)
        self.assertIn('<script src="/register.js"></script>', text)
        self.assertNotIn("<script>", text)
        self.assertIn(b"navigator.credentials.create", page.REGISTER_SCRIPT)
        self.assertNotIn(b"innerHTML", page.REGISTER_SCRIPT)

    def test_doctor_lists_the_stored_passkeys(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config"), "XDG_STATE_HOME": str(self.root / "state")}):
            self.assertIn("no passkey is registered", doctor._passkeys()[0])
            self.register(self.phone)
            found = doctor._passkeys()
        self.assertEqual(len(found), 2)
        self.assertIn(f"passkey added: {self.phone.id[:12]}...", found[0])
        self.assertIn(f"note: passkey {self.phone.id[:12]}...", found[1])
        self.assertIn("attachment cross-platform", found[1])


if __name__ == "__main__":
    unittest.main()
