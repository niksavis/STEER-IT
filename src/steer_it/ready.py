import hmac
import secrets
import sys
import time
from pathlib import Path

from steer_it import caller, entries, seen
from steer_it.session import SourceError

FOLDER = "ready"
WITHIN = 900


def ask(name: str, conversation: str, process: tuple[int, int]) -> str:
    code = secrets.token_hex(4)
    seen._replace(_place(name), {"code": code, "conversation": conversation, "process": [*process], "at": time.time(), "answered": False})
    return code


def answer(code: str) -> int:
    try:
        process = caller.find().process
        for place in sorted(_folder().glob("*.json")):
            asked = seen.read(place)
            if process and _fresh(asked) and asked.get("process") == [*process] and hmac.compare_digest(str(asked.get("code")).encode(), code.encode()):
                if not asked.get("answered"):
                    seen._replace(place, asked | {"answered": True, "at": time.time()})
                print("STEER-IT knows that this session is ready. End your turn now and start nothing else.")
                return 0
        raise SourceError("nobody asked this session with this code in the last 15 minutes, so nothing changed")
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1


def use(name: str) -> dict:
    place = _place(name)
    asked = seen.read(place)
    if asked.get("answered") is not True:
        return {}
    try:
        place.unlink()
    except FileNotFoundError:
        return {}
    return asked


def given(answer: dict, conversation: str, process: tuple[int, int]) -> bool:
    return _fresh(answer) and answer.get("answered") is True and (answer.get("conversation"), answer.get("process")) == (conversation, [*process])


def _fresh(asked: dict) -> bool:
    at = asked.get("at")
    return isinstance(at, int | float) and 0 <= time.time() - at < WITHIN


def _folder() -> Path:
    return entries.folder().parent / FOLDER


def _place(name: str) -> Path:
    return _folder() / entries.place(name).name
