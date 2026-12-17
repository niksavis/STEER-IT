import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from steerly import passkeys
from steerly.session import private, state_folder

ADDED, REMOVED, REPLACED = "added", "removed", "replaced"
KEY = "p"
LABEL = "confirm passkeys"
CONFIRMED = "passkey changes confirmed"
SHOWN_AT_MOST = 2
ID_SHOWN = 12
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
KEY_ID = re.compile(r"[A-Za-z0-9_-]+")
KINDS = (ADDED, REMOVED, REPLACED)

Change = dict[str, str]


def _file() -> Path:
    return state_folder() / "passkeys-known.json"


def _stored() -> dict[str, dict[str, str]]:
    found = {}
    for entry in passkeys.checked_store(passkeys.folder()):
        stamp = entry.get("registered_at")
        found[entry["id"]] = {"key": hashlib.sha256(entry["pem"].encode()).hexdigest(), "at": stamp if isinstance(stamp, str) and STAMP.fullmatch(stamp) else ""}
    return found


def _read() -> tuple[dict[str, dict[str, str]], list[Change]]:
    try:
        saved = json.loads(_file().read_text(encoding="utf-8"))
        known = {str(name): {"key": str(one["key"]), "at": str(one["at"])} for name, one in saved["known"].items()}
        changes = [{field: str(one[field]) for field in ("what", "id", "key", "at")} for one in saved["changes"]]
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


def unconfirmed() -> list[Change]:
    known, changes = _read()
    return changes + [one for one in _new(known, _stored()) if one not in changes]


def noticed() -> list[Change]:
    known, _ = _read()
    if not _new(known, _stored()):
        return unconfirmed()
    with contextlib.suppress(OSError), _alone():
        stored = _stored()
        known, changes = _read()
        changes += [one for one in _new(known, stored) if one not in changes]
        _save(stored, changes)
        return changes
    return unconfirmed()


def confirm(shown: list[Change]) -> str:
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


def line(changes: list[Change]) -> str:
    if not changes:
        return ""
    newest = changes[: -SHOWN_AT_MOST - 1 : -1]
    more = f"; {len(changes) - len(newest)} more: steerly doctor" if len(changes) > len(newest) else ""
    return f"! {'; '.join(told(one) for one in newest)}{more}"


class Notice:
    def __init__(self) -> None:
        self.changes: list[Change] = []
        self.text = ""
        self.checked_at: float | None = None

    def refresh(self, every: float) -> None:
        if self.checked_at is not None and time.monotonic() - self.checked_at < every:
            return
        self.checked_at = time.monotonic()
        try:
            self.changes = noticed()
            self.text = line(self.changes)
        except passkeys.Refused as refused:
            self.changes = []
            self.text = f"! passkeys cannot be checked: {refused}"

    def confirm(self) -> str:
        said = confirm(self.changes)
        self.checked_at = None
        return said
