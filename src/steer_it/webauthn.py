import base64
import binascii
import hashlib
import json
import re

from steer_it import verifier

USER_PRESENT = 0x01
USER_VERIFIED = 0x04
DATA_LIMIT = 1024
CLIENT_LIMIT = 4096
SIGNATURE_LIMIT = 256
GET = "webauthn.get"
BASE64URL = re.compile(r"[A-Za-z0-9_-]*")


def challenge(hashed: str, nonce: str) -> bytes:
    return hashlib.sha256(verifier.message(hashed, nonce)).digest()


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode(text: object) -> bytes:
    if not isinstance(text, str) or len(text) > 2 * CLIENT_LIMIT or not BASE64URL.fullmatch(text):
        raise ValueError("not a base64url text")
    standard = text.replace("-", "+").replace("_", "/")
    data = base64.b64decode(standard + "=" * (-len(standard) % 4), validate=True)
    if encode(data) != text:
        raise ValueError("not a canonical base64url text")
    return data


def checked_with(assertion: dict, expected: bytes, public: bytes, origin: str, rp_id: str) -> bool:
    return verdict(assertion, expected, public, origin, rp_id) is True


def verdict(assertion: object, expected: bytes, public: bytes, origin: str, rp_id: str) -> bool | None:
    try:
        return _checked(assertion, expected, lambda signed, signature: verifier.verified_by_pem(signed, signature, [public]), origin, rp_id)
    except Exception:
        return None


def _checked(assertion, expected: bytes, verify, origin: str, rp_id: str) -> bool | None:
    try:
        data = decode(assertion["authenticatorData"])
        client = decode(assertion["clientDataJSON"])
        signature = decode(assertion["signature"])
    except (KeyError, TypeError, ValueError, binascii.Error):
        return None
    if not 37 <= len(data) <= DATA_LIMIT or len(client) > CLIENT_LIMIT or not 0 < len(signature) <= SIGNATURE_LIMIT:
        return None
    about = json.loads(client)
    if not isinstance(about, dict) or about.get("type") != GET or about.get("origin") != origin:
        return None
    if about.get("challenge") != encode(expected) or about.get("crossOrigin", False) is not False:
        return None
    if data[:32] != hashlib.sha256(rp_id.encode("utf-8")).digest():
        return None
    if data[32] & (USER_PRESENT | USER_VERIFIED) != USER_PRESENT | USER_VERIFIED:
        return None
    outcome = verify(data + hashlib.sha256(client).digest(), signature)
    return None if outcome is None else outcome is True
