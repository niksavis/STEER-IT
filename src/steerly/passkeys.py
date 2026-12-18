import binascii
import hashlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import time
from pathlib import Path

from steerly import webauthn

ES256 = -7
P256_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
COSE_P256 = bytes.fromhex("a5010203262001")
CREATE = "webauthn.create"
USER_PRESENT = 0x01
USER_VERIFIED = 0x04
BACKUP_ELIGIBLE = 0x08
BACKUP_STATE = 0x10
ATTESTED = 0x40
ID_LIMIT = 1023
DATA_LIMIT = 4096
TRANSPORTS = ("usb", "nfc", "ble", "hybrid", "internal", "smart-card")


class Refused(Exception):
    pass


def folder() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "steerly" / "passkeys"


def _private(place: Path) -> bool:
    about = place.lstat()
    return stat.S_ISDIR(about.st_mode) and about.st_uid == os.getuid() and not about.st_mode & 0o077


def _file_of(place: Path, raw_id: bytes) -> Path:
    return place / (hashlib.sha256(raw_id).hexdigest() + ".json")


def stored(place: Path) -> list[dict]:
    try:
        return checked_store(place)
    except Refused:
        return []


def checked_store(place: Path) -> list[dict]:
    try:
        if not place.exists() and not place.is_symlink():
            return []
        if not _private(place):
            raise Refused("the passkey folder must be a folder of this user with mode 0700")
        files = sorted(place.iterdir())
    except OSError as error:
        raise Refused(f"the passkey folder cannot be read: {type(error).__name__}") from None
    found = []
    for path in files:
        if path.suffix != ".json":
            continue
        try:
            entry = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and not path.is_symlink() else None
            good = _valid(entry) and path == _file_of(place, webauthn.decode(entry["id"]))
        except (OSError, ValueError, RecursionError, binascii.Error):
            good = False
        if not good:
            raise Refused(f"the passkey folder holds a file STEER-IT cannot read: {path.name}; fix it or move it out by hand")
        found.append(entry)
    return found


def key_for(place: Path, credential_id: object) -> bytes | None:
    try:
        raw_id = webauthn.decode(credential_id)
        if not 0 < len(raw_id) <= ID_LIMIT or not _private(place):
            return None
        path = _file_of(place, raw_id)
        if path.is_symlink() or not path.is_file():
            return None
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, binascii.Error):
        return None
    if not _valid(entry) or entry["id"] != credential_id or not entry["pem"].isascii():
        return None
    return entry["pem"].encode("ascii")


def _valid(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and entry.get("alg") == ES256
        and entry.get("curve") == "P-256"
        and isinstance(entry.get("pem"), str)
        and entry["pem"].startswith("-----BEGIN PUBLIC KEY-----")
    )


def registered(registration: object, expected: bytes, origin: str, rp_id: str) -> dict:
    if not isinstance(registration, dict):
        raise Refused("the registration is not readable")
    try:
        raw_id = webauthn.decode(registration["id"])
        client = webauthn.decode(registration["clientDataJSON"])
        data = webauthn.decode(registration["authenticatorData"])
        spki = webauthn.decode(registration["publicKey"])
    except (KeyError, TypeError, ValueError, binascii.Error):
        raise Refused("the registration is not readable") from None
    if not 0 < len(raw_id) <= ID_LIMIT or len(client) > webauthn.CLIENT_LIMIT or len(data) > DATA_LIMIT:
        raise Refused("the registration is too large")
    try:
        about = json.loads(client)
    except (ValueError, RecursionError):
        raise Refused("the registration is not readable") from None
    if not isinstance(about, dict) or about.get("type") != CREATE:
        raise Refused("the client data is not a WebAuthn registration")
    if about.get("challenge") != webauthn.encode(expected):
        raise Refused("the registration answers another challenge")
    if about.get("origin") != origin or about.get("crossOrigin", False) is not False:
        raise Refused(f"the registration comes from another origin than {origin}")
    algorithm = registration.get("publicKeyAlgorithm")
    if algorithm != ES256 or isinstance(algorithm, bool) or len(spki) != 91 or spki[:26] != P256_PREFIX or spki[26] != 4 or not _loads(spki):
        raise Refused("the passkey is not an ES256 key on the P-256 curve")
    x, y = spki[27:59], spki[59:91]
    if len(data) < 55 or data[:32] != hashlib.sha256(rp_id.encode("utf-8")).digest():
        raise Refused(f"the authenticator data is not for {rp_id}")
    flags = data[32]
    if flags & (USER_PRESENT | USER_VERIFIED | ATTESTED) != USER_PRESENT | USER_VERIFIED | ATTESTED:
        raise Refused("the authenticator did not verify the person")
    if flags & BACKUP_STATE and not flags & BACKUP_ELIGIBLE:
        raise Refused("the authenticator data shows a backup without backup eligibility")
    length = int.from_bytes(data[53:55], "big")
    if data[55 : 55 + length] != raw_id:
        raise Refused("the authenticator data names another credential")
    if not data[55 + length :].startswith(COSE_P256 + b"\x21\x58\x20" + x + b"\x22\x58\x20" + y):
        raise Refused("the authenticator data holds another key")
    transports = registration.get("transports")
    attachment = registration.get("attachment")
    return {
        "id": webauthn.encode(raw_id),
        "alg": ES256,
        "curve": "P-256",
        "pem": _pem(spki),
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "aaguid": data[37:53].hex(),
        "transports": [item for item in transports if item in TRANSPORTS] if isinstance(transports, list) else [],
        "attachment": attachment if attachment in ("platform", "cross-platform") else None,
        "backup_eligible": bool(flags & BACKUP_ELIGIBLE),
        "backup_state": bool(flags & BACKUP_STATE),
    }


def store(place: Path, entry: dict) -> None:
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _private(place):
        raise Refused("the passkey folder must be a folder of this user with mode 0700")
    path = _file_of(place, webauthn.decode(entry["id"]))
    temporary = place / f".{secrets.token_hex(8)}.tmp"
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as written:
            json.dump(entry, written, indent=2)
            written.flush()
            os.fsync(written.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise Refused("this passkey is registered already") from None
    finally:
        temporary.unlink(missing_ok=True)


def _loads(spki: bytes) -> bool:
    openssl = shutil.which("openssl", path="/usr/bin:/bin")
    if openssl is None:
        return False
    try:
        loaded = subprocess.run([openssl, "pkey", "-pubin", "-inform", "DER", "-noout"], input=spki, capture_output=True, timeout=10, check=False, env={"PATH": "/usr/bin:/bin"})
    except (OSError, subprocess.SubprocessError):
        return False
    return loaded.returncode == 0


def _pem(spki: bytes) -> str:
    text = binascii.b2a_base64(spki, newline=False).decode("ascii")
    return "-----BEGIN PUBLIC KEY-----\n" + "\n".join(text[start : start + 64] for start in range(0, len(text), 64)) + "\n-----END PUBLIC KEY-----\n"
