import json
import re
import secrets
import time
from hashlib import sha256
from pathlib import Path

from steer_it import facts, note_files, note_lines, sealed
from steer_it.session import SourceError

STORE, SUFFIX = "facts-private", ".gpg"
FILE, NUMBER = "private.json", "private-number.json"
FORM = "steer-it private notes 1"
NAME = re.compile(r"[0-9a-f]{16}")
NEW_KEY = "to use another key: keep the key of this computer first (steer facts key), delete {file}, then run steer setup FOLDER --share {address}"
CLOSED = "{count} there with private notes {do} not open with the key of this computer. Another key locked {them}, or somebody changed {them}. Nothing from {them} was taken. If your other computer has another key and you want " + NEW_KEY
OTHER_KEY = "the key of this computer opens none of the private notes there. If you want " + NEW_KEY
OWN_CLOSED = "the file with the private notes of this computer in the shared repository does not open with the key here, so another key locked it or somebody changed it. No private note goes there now. If you want " + NEW_KEY
OLDER = "Not read: {place} is older than the private notes that this computer already has from there. They stay as they are."
ROLLED_BACK = "The file with the private notes of this computer in the shared repository was missing or older than before. Nothing changed on this computer, and the newest notes go there again."
DAMAGED = "Not read: {place}, because the copy on this computer is damaged. To fetch it again, delete {copy}"
LOST = "the shared repository holds {count} of this computer, or a change to them, that the files on this computer do not hold. So no private note goes there now, and what is there stays. To get this back as notes of another computer, keep the key first (steer facts key), delete {file}, then run steer setup FOLDER --share {address}"
STAY = "{count} on this computer, because a line is damaged, or it holds a path, a web address, an order or something that looks like a secret."


def key(address: str = "") -> str:
    return held_key() if _settings().get("address") == (address or note_files.address()) else ""


def held_key() -> str:
    given = _settings().get("key")
    return given if sealed.fits(given) and NAME.fullmatch(str(_settings().get("name"))) else ""


def answered() -> bool:
    return note_files.address() in (_settings().get("address"), _settings().get("declined"))


def choose(given: str) -> None:
    if not given:
        note_files.replace(note_files.place(FILE), json.dumps({**_settings(), "declined": note_files.address()}))
        return
    note_files.place(NUMBER).unlink(missing_ok=True)
    note_files.replace(note_files.place("sent.json"), json.dumps(sorted(sent() - facts.own_ids(facts.PRIVATE))))
    note_files.replace(note_files.place(FILE), json.dumps({"key": given, "name": secrets.token_hex(8), "address": note_files.address()}))


def sent() -> set[str]:
    held = note_files.held("sent.json")
    return {each for each in held if isinstance(each, str)} if isinstance(held, list) else set()


def went(number: int) -> None:
    if number != note_files.held(NUMBER):
        note_files.replace(note_files.place(NUMBER), json.dumps(number))


def opens(files: dict[str, bytes], given: str, deadline: float) -> bool:
    return any(_open(place, content, given, deadline) for place, content in files.items())


def known() -> set[str]:
    return {f"{STORE}/{other}{SUFFIX}" for other in facts.others(facts.PRIVATE)}


def own() -> str:
    return f"{STORE}/{_settings()['name']}{SUFFIX}"


def take(files: dict[str, bytes], address: str, deadline: float, told: list[str], speaks: bool) -> tuple[dict[str, bytes], set[str], int]:
    given, mine = key(), own()
    way = {"file": note_files.place(FILE), "address": address}
    closed = 0
    for place, content in files.items():
        if place != mine:
            said = _keep(place, content, given, deadline)
            closed += said is None
            told.extend([said] if said else [])
    if closed:
        told.append(CLOSED.format(count=_count(closed, "file"), do="does" if closed == 1 else "do", them="it" if closed == 1 else "them", **way))
    there = _open(mine, files[mine], given, deadline) if mine in files else (0, "")
    if there is None:
        raise SourceError(OWN_CLOSED.format(**way))
    number, text = there
    events = facts.own_events(facts.PRIVATE)
    if lost := note_lines.lost(facts.checked(facts.PRIVATE, text), events):
        raise SourceError(LOST.format(count=_count(lost, "private note"), **way))
    before = held if isinstance(held := note_files.held(NUMBER), int) else 0
    if number < before:
        if not speaks:
            raise SourceError(ROLLED_BACK)
        told.append(ROLLED_BACK)
    lines, stay = note_lines.outgoing(events, facts._known(facts.PRIVATE), lambda fields: not facts._problem(fields, facts.PRIVATE))
    if stay:
        told.append(STAY.format(count=f"{_count(stay, 'private note')} {'stays' if stay == 1 else 'stay'}"))
    goes = {event["id"] for event in map(json.loads, lines) if "text" in event}
    now = "".join(f"{line}\n" for line in lines)
    if now == text:
        return {mine: files[mine]} if mine in files else {}, goes, number
    number = max(time.time_ns(), number + 1, before + 1)
    head = json.dumps({"form": FORM, "name": Path(mine).stem, "number": number})
    return {mine: sealed.seal(f"{head}\n{now}".encode(), given, note_files.folder(), deadline)}, goes, number


def _keep(place: str, content: bytes, given: str, deadline: float) -> str | None:
    copy = facts.copies(facts.PRIVATE) / f"{Path(place).stem}.jsonl"
    seen = sha256(content).hexdigest()
    try:
        number, was = _head(copy)
    except (ValueError, KeyError, TypeError):
        return DAMAGED.format(place=place, copy=copy)
    if was == seen:
        return ""
    if (there := _open(place, content, given, deadline)) is None:
        return None
    if there[0] <= number:
        return OLDER.format(place=place)
    if len(there[1].splitlines()) > note_lines.MOST_LINES:
        return f"Not read: {place} has more than {note_lines.MOST_LINES} lines."
    clean = "".join(f"{note_lines.line(event)}\n" for event in facts.checked(facts.PRIVATE, there[1]))
    copy.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    note_files.replace(copy, json.dumps({"number": there[0], "seen": seen}) + "\n" + clean)
    return ""


def _head(copy: Path) -> tuple[int, str]:
    try:
        with open(copy, encoding="utf-8") as file:
            head = json.loads(file.readline())
    except FileNotFoundError:
        return 0, ""
    return int(head["number"]), str(head["seen"])


def _open(place: str, content: bytes, given: str, deadline: float) -> tuple[int, str] | None:
    if (plain := sealed.unseal(content, given, note_files.folder(), deadline)) is None:
        return None
    first, _, text = plain.decode("utf-8", "replace").partition("\n")
    try:
        head = json.loads(first)
    except ValueError:
        return None
    if not isinstance(head, dict) or (head.get("form"), head.get("name")) != (FORM, Path(place).stem) or type(head.get("number")) is not int:
        return None
    return head["number"], text


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def _settings() -> dict[str, object]:
    held = note_files.held(FILE)
    return held if isinstance(held, dict) else {}
