import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from steer_it.session import SourceError

LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RANDOM = 24
CHECK = 4
GROUP = 4
MISREAD = str.maketrans("OIL", "011")
MOST_BYTES = 4_000_000
GPG = ("gpg", "--no-options", "--batch", "--no-tty", "--quiet", "--pinentry-mode", "loopback", "--no-symkey-cache", "--no-autostart")
SEAL = ("--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none", "--s2k-mode", "3", "--s2k-digest-algo", "SHA512", "--s2k-count", "65011712")
OPEN = ("--max-output", str(MOST_BYTES), "--decrypt")
PROOF = ["BEGIN_DECRYPTION", "PLAINTEXT", "DECRYPTION_OKAY", "GOODMDC", "END_DECRYPTION"]
STEPS = {*PROOF, "DECRYPTION_FAILED"}
NO_GPG = "the program gpg is missing"


def available() -> bool:
    return shutil.which("gpg") is not None


def works(folder: Path, deadline: float) -> bool:
    if not available():
        return False
    given, tried = new_key(), b"a first try"
    try:
        return unseal(seal(tried, given, folder, deadline), given, folder, deadline) == tried
    except SourceError:
        return False


def new_key() -> str:
    drawn = "".join(secrets.choice(LETTERS) for _ in range(RANDOM))
    return drawn + _check(drawn)


def shown(key: str) -> str:
    return "-".join(key[at : at + GROUP] for at in range(0, len(key), GROUP))


def typed(words: str) -> str:
    key = re.sub(r"[\s-]", "", words).upper().translate(MISREAD)
    return key if fits(key) else ""


def fits(key: object) -> bool:
    return isinstance(key, str) and len(key) == RANDOM + CHECK and set(key) <= set(LETTERS) and _check(key[:RANDOM]) == key[RANDOM:]


def seal(content: bytes, key: str, folder: Path, deadline: float) -> bytes:
    code, said, _ = _gpg(content, key, folder, deadline, *SEAL)
    if code or not said:
        raise SourceError("gpg could not encrypt the private notes")
    return said


def unseal(content: bytes, key: str, folder: Path, deadline: float) -> bytes | None:
    code, said, steps = _gpg(content, key, folder, deadline, *OPEN)
    return said if code == 0 and steps == PROOF else None


def _check(drawn: str) -> str:
    return "".join(LETTERS[byte % len(LETTERS)] for byte in sha256(f"steer-it {drawn}".encode()).digest()[:CHECK])


def _gpg(content: bytes, key: str, folder: Path, deadline: float, *words: str) -> tuple[int, bytes, list[str]]:
    if not available():
        raise SourceError(NO_GPG)
    if (left := deadline - time.monotonic()) <= 0:
        raise SourceError("the time was over before gpg ended")
    with tempfile.TemporaryDirectory(prefix="gpg-", dir=folder, ignore_cleanup_errors=True) as home, tempfile.TemporaryFile(dir=home) as status:
        given, giving = os.pipe()
        try:
            with os.fdopen(giving, "wb") as pipe:
                pipe.write(key[:RANDOM].encode())
            done = subprocess.run(
                [*GPG, "--homedir", home, "--passphrase-fd", str(given), "--status-fd", str(status.fileno()), *words],
                input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pass_fds=(given, status.fileno()),
                env={"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "LC_ALL": "C"}, timeout=left, check=False,
            )
        except subprocess.TimeoutExpired:
            raise SourceError("the time was over before gpg ended") from None
        except OSError:
            raise SourceError("gpg does not run here") from None
        finally:
            os.close(given)
        status.seek(0)
        lines = status.read().split(b"\n")
    return done.returncode, done.stdout, [step for line in lines if line.startswith(b"[GNUPG:] ") and (step := line.split(b" ")[1].decode("ascii", "replace")) in STEPS]
