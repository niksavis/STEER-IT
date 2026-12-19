import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import passkeys
from steer_it.session import private, state_folder

ADDED, REMOVED, REPLACED = "added", "removed", "replaced"
KEY = "p"
LABEL = "confirm passkeys"
CONFIRMED = "passkey changes confirmed"
SHOWN_AT_MOST = 2
ID_SHOWN = 12
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
KEY_ID = re.compile(r"[A-Za-z0-9_-]*")
KINDS = (ADDED, REMOVED, REPLACED)

Change = dict[str, str]


def _file() -> Path:
    return state_folder() / "passkeys-known.json"


def _stored() -> dict[str, dict[str, str]]:
    found = {}
    for entry in passkeys.checked_store(passkeys.folder()):
        stamp = entry.get("registered_at")
        found[entry["id"]] = {"key": hashlib.sha256(entry["pem"].encode(errors="backslashreplace")).hexdigest(), "at": stamp if isinstance(stamp, str) and STAMP.fullmatch(stamp) else ""}
    return found


def _read() -> tuple[dict[str, dict[str, str]], list[Change]]:
    try:
        saved = json.loads(_file().read_text(encoding="utf-8"))
        known = {str(name): {"key": str(one["key"]), "at": str(one["at"])} for name, one in saved["known"].items()}
        changes = [{field: str(one[field]) for field in ("what", "id", "key", "at", "seen")} for one in saved["changes"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}, []
    good = all(KEY_ID.fullmatch(one["id"]) and one["what"] in KINDS and (not one["at"] or STAMP.fullmatch(one["at"])) for one in changes)
    good = good and all(KEY_ID.fullmatch(name) and (not one["at"] or STAMP.fullmatch(one["at"])) for name, one in known.items())
    return (known, changes) if good else ({}, [])


def _new(known: dict[str, dict[str, str]], stored: dict[str, dict[str, str]]) -> list[Change]:
    found = [{"what": REMOVED, "id": name, **one} for name, one in known.items() if name not in stored]
    for name, one in stored.items():
        if name not in known:
            found.append({"what": ADDED, "id": name, **one})
        elif known[name]["key"] != one["key"]:
            found.append({"what": REPLACED, "id": name, **one})
    return found


def _joined(changes: list[Change], new: list[Change], seen: str) -> list[Change]:
    again = [{**one, "seen": ""} for one in new]
    return [one for one in changes if {**one, "seen": ""} not in again] + [{**one, "seen": seen} for one in new]


def unconfirmed() -> list[Change]:
    known, changes = _read()
    return _joined(changes, _new(known, _stored()), "")


def noticed() -> list[Change]:
    known, _ = _read()
    if not _new(known, _stored()):
        return unconfirmed()
    with contextlib.suppress(OSError), _alone():
        stored = _stored()
        known, changes = _read()
        changes = _joined(changes, _new(known, stored), str(time.time_ns()))
        _save(stored, changes)
        return changes
    return unconfirmed()


def confirm(shown: list[Change]) -> str:
    if not all(one["seen"] for one in shown):
        return "the passkey notice cannot be confirmed yet, because STEER-IT could not save it"
    try:
        with _alone():
            known, changes = _read()
            _save(known, [one for one in changes if one not in shown])
    except OSError as error:
        return f"the passkey notice cannot be confirmed: {type(error).__name__}"
    return CONFIRMED


@contextlib.contextmanager
def _alone() -> Iterator[None]:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(state_folder() / "passkeys-known.lock", "ab", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _save(known: dict[str, dict[str, str]], changes: list[Change]) -> None:
    handle, name = tempfile.mkstemp(dir=state_folder(), prefix=".passkeys-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump({"known": known, "changes": changes}, file, sort_keys=True)
        os.replace(name, _file())
    finally:
        Path(name).unlink(missing_ok=True)


def told(change: Change) -> str:
    when = f"registered {change['at']}" if change["at"] else "registration time unknown"
    return f"passkey {change['what']}: {change['id'][:ID_SHOWN]}..., {when}"


def line(shown: list[Change], more: int) -> str:
    return f"! {'; '.join(told(one) for one in shown)}" + (f"; {more} more" if more else "")


class Notice:
    def __init__(self) -> None:
        self.changes: list[Change] = []
        self.problem = ""
        self.checked_at: float | None = None

    def refresh(self, every: float) -> None:
        if self.checked_at is not None and time.monotonic() - self.checked_at < every:
            return
        self.checked_at = time.monotonic()
        try:
            self.changes, self.problem = noticed(), ""
        except passkeys.Refused as refused:
            self.changes, self.problem = [], f"! passkeys cannot be checked: {refused}"

    def shown(self, fits: Callable[[str], bool]) -> tuple[str, list[Change]]:
        if self.problem or not self.changes:
            return self.problem, []
        text = ""
        for count in range(min(SHOWN_AT_MOST, len(self.changes)), 0, -1):
            newest = self.changes[: -count - 1 : -1]
            text = line(newest, len(self.changes) - count)
            if fits(text):
                return text, newest
        return text, []

    def confirm(self, shown: list[Change]) -> str:
        said = confirm(shown)
        self.checked_at = None
        return said
