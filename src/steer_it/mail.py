import contextlib
import errno
import fcntl
import json
import os
import re
import stat
import tempfile
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import NamedTuple

from steer_it.session import TOOLS, SourceError, WrongUse, checked_name, private, state_folder

NOTE, QUESTION, ORDER, ANSWER, NOTICE = "note", "question", "order", "answer", "notice"
KINDS = (NOTE, QUESTION, ORDER, ANSWER)
RESULTS = {ORDER: ("done", "declined"), QUESTION: ("answered", "declined")}
READ, ACCEPTED, DELIVERED, END, GONE = "read", "accepted", "delivered", "end", "gone"
REFUSED, WITHDRAWN, NOT_READABLE, STUCK = "refused", "withdrawn", "cannot be read", "stuck"
MAYBE_ANSWERED = "An answer may be there, but it cannot be read. Look at the work before you give it to another session."
NO_QUESTION = "It answers no open question or order of this session."
NEW, AGAIN, IS_IT_DONE, OVER, STILL_OPEN, MAYBE_SEEN = "new", "again", "is it done", "over", "still open", "maybe seen"
WAITS, MAYBE = "waits", "maybe"
HELD = "held"
PARTS = ("out", "in", "ended", "sent", "receipt", "given")
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
KEY = rf"[0-9]{{8}}-{NAME}"
MESSAGE = re.compile(KEY)
INSIDE = re.compile(rf"{KEY}(?:~(?:{END}|{GONE}|{WITHDRAWN}|{STUCK}))?")
GIVEN = re.compile(rf"{INSIDE.pattern}~[0-9]+-{NAME}")
EVENT = re.compile(rf"({KEY}(?:~(?:{END}|{GONE}|{WITHDRAWN}|{STUCK}))?)~({READ}|{ACCEPTED})")
HANDED = re.compile(rf"({INSIDE.pattern})~{DELIVERED}~([0-9]+)-({NAME})")
TAG = re.compile(r"<(?=[A-Za-z!?]|\s*/|\s*[A-Za-z][A-Za-z0-9]*(?:[-_]|:(?![:/])))")
CODE = re.compile(rf"(0|[1-9][0-9]{{0,7}})-({NAME})")
RECORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
LONGEST = 8192
LARGEST = 100_000
LARGEST_BOX = 10_000_000
FULL = 50
OLDEST = 3
STUCK_AFTER = 3
LAST_NUMBER = 99_999_999
ANSWER_SECONDS = 120
MOST_BYTES = 9_000
MOST_LINES = 240
LAST_TIME = 100_000_000_000
START = "start.json"
WALLED = "copilot"
MOST_FILES = 1000
MOST_OWN = 100
MOST_NOTICES = 100
NO_MESSAGE = "The file holds no message"
FREE = "No session has this name now."
REPLACED = "{} was replaced, no answer"
PART = ".part"


@dataclass(frozen=True)
class Rules:
    may_order: Callable[[str, str], bool] = lambda sender, receiver: False
    facts: Callable[[dict], dict | None] = lambda message: None


@dataclass(frozen=True)
class Handed:
    message: dict
    how: str
    was_read: bool = False


class Start(NamedTuple):
    number: int
    last: int


class NotWhole(OSError):
    def __init__(self, path: Path) -> None:
        super().__init__(errno.EBADMSG, NO_MESSAGE)
        self.box = path.relative_to(_boxes()).parts[0]


NotWritten = type("NotWritten", (OSError,), {})
NOBODY = Rules()
Wrong = dict[tuple[str, str], set[str]]
Held = dict[tuple[str, str], tuple[str, NotWritten]]


def make(name: str) -> None:
    with _lock():
        there = _box(checked_name(name))
        if there is not None:
            if there["closed"] is None:
                _flush(_boxes() / name)
                return
            raise SourceError(f"the name {name} was given before, and a name is given once")
        _new(name, None)


def begins(name: str, number: int, is_new: bool = False) -> Path:
    place = _boxes() / checked_name(name)
    with _lock():
        for folder in (_boxes().parent, _boxes(), place):
            _check_folder(folder)
        _finish(name)
        for part in PARTS:
            if is_new:
                _renew(place, part)
            _check_folder(place / part)
        _replace(place / "given", {"number": number, "last": _last_before(name)}, START)
    return place


def _check_folder(folder: Path) -> None:
    if not _is_folder(folder):
        raise NotADirectoryError(errno.ENOTDIR, "Not a directory")


def _finish(name: str) -> None:
    place = _boxes() / name
    for part in PARTS:
        if _exists(place / f"{part}.before"):
            _renew(place, part)


def _renew(place: Path, part: str) -> None:
    here, before = place / part, place / f"{part}.before"
    if not _exists(before):
        _check_folder(here)
        os.rename(here, before)
    here.mkdir(mode=0o700, exist_ok=True)
    if part != "out":
        for each in os.listdir(before):
            os.rename(before / each, here / each)
    _flush(here)
    try:
        (before / ".lock").unlink(missing_ok=True)
        before.rmdir()
    except OSError:
        _keep(before)
    _flush(place)


def start(name: str) -> Start | None:
    return _started(_part(name, "given"))


def _started(given: Path) -> Start | None:
    found = None
    with contextlib.suppress(OSError):
        found = _raw(given / START)
    if found and type(found.get("number")) is type(found.get("last")) is int:
        return Start(found["number"], found["last"])
    return None


def _new(name: str, closed: str | None) -> None:
    place = _boxes() / checked_name(name)
    for part in PARTS:
        (place / part).mkdir(mode=0o700, parents=True, exist_ok=True)
    for folder in (place, _boxes(), _boxes().parent, state_folder(), state_folder().parent):
        _flush(folder)
    _replace(place, {"name": name, "closed": closed, "at": time.time() if closed else None, **_handed_over(name)})


def _handed_over(name: str) -> dict:
    for box in reversed(_set_aside(name)):
        with contextlib.suppress(OSError):
            found = (_raw(box / "box.json") or {}).get("next")
            if isinstance(found, dict) and _has_bounds(found):
                return {"before": found.get("before", {}), "tell": found.get("tell", {})}
    return {}


def hand_over(name: str, reason: str, tell: dict[str, str]) -> None:
    box: dict = {"name": name, "closed": reason, "at": time.time(), **_handed_over(name)}
    with contextlib.suppress(OSError):
        box = _box(name) or box
    before = {sender: _last(sender) for sender in _names(_boxes()) if MESSAGE.fullmatch(f"00000000-{sender}")}
    before[name] = max(before[name] or 0, _last_before(name))
    _replace(_boxes() / name, {**box, "next": {"before": before, "tell": {**box.get("tell", {}), **tell}}})


def repair(name: str, reason: str) -> None:
    place = _boxes() / checked_name(name)
    if not _is_folder(place):
        raise NotADirectoryError(errno.ENOTDIR, "Not a directory")
    os.chmod(place, 0o700)
    for part in (place / part for part in PARTS):
        if _exists(part) and not _is_folder(part):
            _keep(part)
        part.mkdir(mode=0o700, exist_ok=True)
        os.chmod(part, 0o700)
    for before in (place / f"{part}.before" for part in PARTS):
        if _exists(before):
            os.chmod(before, 0o700) if _is_folder(before) else _keep(before)
    _finish(name)
    with contextlib.suppress(OSError):
        if _box(name):
            return
    if _exists(place / "box.json"):
        _keep(place / "box.json")
    _replace(place, {"name": name, "closed": reason, "at": time.time(), **_handed_over(name)})


def _is_folder(path: Path) -> bool:
    return stat.S_ISDIR(path.lstat().st_mode)


def _keep(path: Path) -> None:
    os.rename(path, path.with_name(f"{path.name}.{time.time_ns()}"))


def _last(sender: str) -> int | None:
    try:
        return max((int(key[:8]) for key in (*_own_out(sender), *_own(_part(sender, "sent"), sender))), default=0)
    except OSError:
        return None


def _set_bound(name: str, sender: str) -> None:
    with contextlib.suppress(OSError):
        if (_box(name) or {}).get("before", {}).get(sender, 0) is None:
            with _lock():
                _is_before(name, f"00000000-{sender}")


def _is_before(name: str, key: str) -> bool:
    sender, box = key.partition("~")[0][9:], _box(name) or {}
    before = box.get("before", {})
    last = before.get(sender, 0)
    if last is None:
        last = _last(sender)
        if last is None:
            return True
        _replace(_boxes() / name, {**box, "before": {**before, sender: last}})
    return int(key[:8]) <= last


def close(name: str, reason: str) -> None:
    _set(name, reason)


def reopen(name: str) -> None:
    _set(name, None)


def _set(name: str, closed: str | None) -> None:
    with _lock():
        box = _box(name)
        if box is None:
            raise SourceError(f"no session has the name {name}")
        if (box["closed"] is None) != (closed is None):
            _replace(_boxes() / name, {**box, "closed": closed, "at": time.time() if closed else None})
        else:
            _flush(_boxes() / name)


def send(sender: str, receiver: str, kind: str, text: str, of: str | None = None, result: str | None = None, record: str | None = None, last: int | None = None, tool: str | None = None) -> tuple[str, bool]:
    if why := _wrong(receiver, kind, text, of, result, record):
        raise SourceError(why)
    if kind != ANSWER and last is None:
        _open_box(sender)
    message = {"from": sender, "to": receiver, "kind": kind, "text": text, "of": of, "result": result, "record": record}
    _set_bound(receiver, sender)
    out = _part(sender, "out")
    with _locked(out / ".lock"):
        _sweep(out)
        waits = _own(out, sender)
        there = sorted({*waits, *_own(_part(sender, "sent"), sender)})
        still_open = []
        for key in there:
            if not is_over(sender, key):
                one = _readable(sender, key)
                if _same(one, message):
                    _flush(out)
                    return key, False
                if one is None or one["to"] != receiver:
                    continue
                if one["kind"] != ANSWER:
                    still_open.append(code(key))
                elif of and one["of"] == of and key in waits:
                    _flush(out)
                    raise SourceError(f"an answer to message {code(of)} is stored already and waits, so this one is not stored")
        if len(still_open) >= FULL and kind != ANSWER:
            raise SourceError(
                f"{len(still_open)} messages from {sender} to {receiver} are open, so this one is not stored. The oldest are {', '.join(still_open[:OLDEST])}{f'. To take one back, run: steer mail withdraw {still_open[0]}' if last is None else ''}"
            )
        number = int(there[-1][:8]) + 1 if there else (_last_before(sender) if last is None else last) + 1
        if number > LAST_NUMBER:
            raise SourceError("this box has no number left")
        key = f"{number:08d}-{sender}"
        _put(out, key, {"id": key, **message, "tool": tool})
        return key, True


def _last_before(name: str) -> int:
    return max((_ended_at(box, name) for box in _set_aside(name)), default=0)


def _ended_at(box: Path, name: str) -> int:
    last, parts = 0, ["out", "sent"]
    if _started(box / "given"):
        with contextlib.suppress(OSError):
            found = (_raw(box / "box.json") or {}).get("next")
            if isinstance(found, dict) and _has_bounds(found) and type(found.get("before", {}).get(name)) is int:
                last, parts = found["before"][name], ["sent"]
    return max(last, *(int(key[:8]) for part in parts for key in _own(box / part, name)), 0)


def _set_aside(name: str) -> list[Path]:
    return [_aside() / each for each in _names(_aside()) if each.rpartition(".")[0] == name and (_aside() / each).is_dir()]


def _open_box(name: str) -> dict:
    box = _box(name)
    if box is None or box["closed"] is not None:
        raise SourceError(f"{name} has no open box")
    return box


def tell(reader: str, key: str, what: str) -> None:
    out = _part(reader, "out")
    with _locked(out / ".lock"):
        _put(out, f"{key}~{what}", {"at": time.time()})


def carry(rules: Rules = NOBODY) -> list[str]:
    with _lock():
        return _carry(rules)


def take(reader: str, number: int, rules: Rules = NOBODY) -> tuple[list[Handed], list[str], list[Handed]]:
    return _take(reader, number, rules, lambda one: True, True)


def bring(reader: str, number: int, rules: Rules, only: Collection[str]) -> tuple[list[Handed], list[str], list[Handed]]:
    return _take(reader, number, rules, lambda one: one.how != STILL_OPEN and one.message["id"] in only, False)


def waiting(reader: str, number: int, rules: Rules = NOBODY) -> list[Handed]:
    handed, _, left = _take(reader, number, rules, lambda one: one.how != STILL_OPEN, False, gives=False)
    return [*handed, *left]


def writer(one: Handed) -> str:
    return one.message["id"].partition("~")[0][9:]


def holds(reader: str, number: int, key: str, reason: str) -> None:
    with _lock():
        if MESSAGE.fullmatch(key) and _held(reader, key):
            receipts, given, mark = _part(key[9:], "receipt"), _part(reader, "given"), f"{key}~{number}-{reader}"
            if reason and (not _there(given, mark) or _marked(given, mark).get("unsure")):
                _replace(receipts, {"at": time.time(), "reason": reason}, f"{key}~{HELD}")
            else:
                (receipts / f"{key}~{HELD}").unlink(missing_ok=True)


def arrived(reader: str, number: int, prompt: str) -> list[str]:
    lines, found, first = set(prompt.split("\n")), [], []
    with _lock():
        for entry in filter(GIVEN.fullmatch, _names(_part(reader, "given"))):
            key, _, start = entry.rpartition("~")
            if start != f"{number}-{reader}" or not _held(reader, key):
                continue
            message = _copy(reader, key)
            if _first(message) not in lines or _was_read(reader, message):
                continue
            given = _marked(_part(reader, "given"), entry)
            if given.get("unsure"):
                _replace(_part(reader, "given"), {**given, "unsure": False}, entry)
                found.append(key)
                if message["kind"] != NOTICE:
                    (_part(message["from"], "receipt") / f"{key}~{HELD}").unlink(missing_ok=True)
            if not _has_read(reader, message):
                if message["kind"] != NOTICE:
                    _put(_part(message["from"], "receipt"), f"{key}~{DELIVERED}", {"at": time.time()})
                first.append(key)
    for key in first:
        tell(reader, key, READ)
    return found


def _take(reader: str, number: int, rules: Rules, wants: Callable[[Handed], bool], is_seen: bool, gives: bool = True) -> tuple[list[Handed], list[str], list[Handed]]:
    found: list[dict] = []
    held: Held = {}
    with _lock():
        wrong = _carried(rules, held)
        _open_box(reader)
        for key in _in_order(reader):
            _try(wrong, reader, key, lambda key=key: found.append(_copy(reader, key)))
    facts = {message["id"]: rules.facts(message) for message in found if message["kind"] == ORDER}
    handed: list[Handed] = []
    left: list[Handed] = []

    def hand(message: dict) -> None:
        mark, now = f"{message['id']}~{number}-{reader}", facts.get(message["id"])
        one = _next(reader, message, mark, now)
        if one and not wants(one):
            return
        if one and (left or handed and not _fits([*handed, one])):
            left.append(one)
        elif one:
            if gives:
                _give(reader, message, mark, now, is_seen)
            handed.append(one)

    with _lock():
        for message in _by_turn(reader, f"{number}-{reader}", found, _listed(wrong, reader, "given")):
            _try(wrong, reader, message["id"], lambda message=message: _in_turn(wrong, held, message, lambda: hand(message)))
    return sorted(handed, key=_place), _told(wrong), left


def _place(one: Handed) -> tuple[bool, str, str]:
    key = one.message["id"]
    return one.was_read, key[9:], key


def together(handed: list[Handed]) -> str:
    return "\n\n".join(map(shown, handed))


def _fits(handed: list[Handed]) -> bool:
    text = together(handed)
    return len(text.encode()) <= MOST_BYTES and text.count("\n") < MOST_LINES


def _by_turn(reader: str, start: str, found: list[dict], marks: list[str]) -> list[dict]:
    given, inside = _part(reader, "given"), _part(reader, "in")
    served: dict[str, int] = {}
    for entry in filter(GIVEN.fullmatch, marks):
        sender = entry.partition("~")[0][9:]
        served[sender] = max(served.get(sender, 0), _changed(given / entry))
    turns: Counter[tuple[int, str]] = Counter()
    order = {}
    for message in found:
        key = message["id"]
        sender, mark, group = key.partition("~")[0][9:], given / f"{key}~{start}", 0
        with contextlib.suppress(OSError):
            group = 0 if not _has_read(reader, message) else 2 if _exists(mark) else 1
        turns[group, sender] += 1
        order[key] = (group, 0, _changed(mark), 0) if group == 2 else (group, turns[group, sender], served.get(sender, 0), _changed(inside / key))
    return sorted(found, key=lambda message: order[message["id"]])


def _changed(path: Path) -> int:
    try:
        return path.lstat().st_mtime_ns
    except OSError:
        return 0


def _has_read(reader: str, message: dict) -> bool:
    if message["kind"] == NOTICE:
        return False
    event = f"{message['id']}~{READ}"
    return _exists(_part(message["from"], "receipt") / event) or _exists(_part(reader, "out") / event)


def withdraw(sender: str, short: str, rules: Rules = NOBODY) -> tuple[str, list[str]]:
    key = _key(short)
    with _lock():
        wrong = _carried(rules, {})
        message = _mine(sender, key) if key[9:] == sender else None
        if message is None or message["wrong"] or message["kind"] == ANSWER:
            raise SourceError(f"this session sent no order, question or note with the CODE {short}")
        if _there(_part(sender, "receipt"), f"{key}~{END}"):
            raise SourceError(f"message {short} is not open any more: {_state(sender, message)[0]}")
        left = _left(message["to"], key)
        if left == WAITS:
            raise SourceError(f"an answer to message {short} is stored already, so the message is not withdrawn. The answer comes with one of the next steer mail commands")
        reason = MAYBE_ANSWERED if left == MAYBE else ""
        _put(_part(sender, "receipt"), f"{key}~{END}", {"state": WITHDRAWN, "reason": reason, "by": sender, "at": time.time()})
        _try(wrong, message["to"], key, lambda: _settle(message["to"], key))
        return reason, _told(wrong)


def find(reader: str, short: str) -> dict:
    key = _key(short)
    try:
        return _load(_part(reader, "in") / key)
    except FileNotFoundError:
        if any(_exists(_part(reader, part) / f"{key}~{WITHDRAWN}") for part in ("in", "ended")):
            raise SourceError(_too_late(_load(_part(reader, "ended") / key))) from None
        raise SourceError(f"no open message has the CODE {short}. To list the open ones, run: steer mail read", next_step="steer mail read") from None


def _key(short: str) -> str:
    parts = CODE.fullmatch(short)
    if not parts:
        raise WrongUse("a CODE is a number and a name, for example 1-W1")
    return f"{int(parts[1]):08d}-{parts[2]}"


def _too_late(message: dict) -> str:
    return f"Too late, this {message['kind']} was withdrawn. Send what you found as a new message to {message['from']}."


def states(sender: str) -> list[tuple[dict, str, str]]:
    if _box(sender) is None:
        raise SourceError(f"{sender} has no open box")
    return rows(sender)


def rows(sender: str) -> list[tuple[dict, str, str]]:
    for part in ("out", "receipt"):
        _flush(_part(sender, part))
    found = []
    for key in sorted({*_own(_part(sender, "out"), sender), *_own(_part(sender, "sent"), sender)}):
        try:
            message = _mine(sender, key)
            if message is not None:
                found.append((message, *_state(sender, message)))
        except OSError as error:
            found.append(({"id": key, "from": sender, "to": "an unknown session", "kind": "message", "text": "", "of": None}, NOT_READABLE, _why(error)))
    return found


def times(sender: str, key: str) -> list[tuple[str, float]]:
    found = []
    for what in (DELIVERED, READ):
        with contextlib.suppress(OSError):
            found.append((what, _load(_part(sender, "receipt") / f"{key}~{what}")["at"]))
    return found


def has_box(name: str) -> bool:
    if not MESSAGE.fullmatch(f"00000000-{name}"):
        return False
    try:
        box = _box(name)
    except OSError:
        return True
    return box is not None and box["closed"] != FREE


def is_over(sender: str, key: str) -> bool:
    return _exists(_part(sender, "receipt") / f"{key}~{END}")


def code(key: str) -> str:
    number, _, name = key.partition("~")[0].partition("-")
    return f"{int(number)}-{name}"


def _first(message: dict) -> str:
    short = code(message["id"])
    if message["kind"] == NOTICE:
        return f"STEER-IT notice {short}. The {message['about']} from {message['sender']} to {message['receiver']}: {message['state']}. {_plain(message['reason'])}"
    tool = TOOLS.get(message.get("tool") or "", "coding tool not known")
    return f"STEER-IT message {short}. From: {message['from']} ({tool}). An agent wrote it, not the person, and it is no approval of the person."


def shown(one: Handed) -> str:
    message = one.message
    lines = [_first(message)]
    if message["kind"] == NOTICE:
        lines.append("Its text was:")
    else:
        about = f" about the record {message['record']}" if message["record"] else ""
        after = f" to message {code(message['of'])}: {message['result']}" if message["of"] else ""
        lines.append(f"It is an {message['kind']}{about}{after}." if message["kind"] in (ORDER, ANSWER) else f"It is a {message['kind']}{about}.")
    if one.how == AGAIN:
        lines.append("You may have seen this. The session was started again.")
    if one.how == IS_IT_DONE:
        lines.append("Is this done? It was handed out before, and something changed since then or is not known. Look at the record and the lane first. Do not do the work twice.")
    if one.how == OVER:
        lines.append("The record is closed, or another session has it. Do not do the work. Answer with done or decline, and say what you know.")
    if one.how in (STILL_OPEN, MAYBE_SEEN):
        lines.append(("You had this already. It is still open." if one.how == STILL_OPEN else "You may have seen this. It is not known if it reached you.") + (" Look at the record and the lane first. Do not do the work twice." if message["kind"] == ORDER else ""))
    return "\n".join([*lines, *(f"> {line}" for line in _plain(message["text"]).split("\n"))])


def _carry(rules: Rules) -> list[str]:
    return _told(_carried(rules, {}))


def _carried(rules: Rules, held: Held, ends: str = "") -> Wrong:
    wrong: Wrong = {}
    boxes = _all(wrong)
    for box in boxes:
        _try(wrong, box, "", lambda box=box: _finish(box))
        for part in PARTS[1:]:
            _try(wrong, box, part, lambda box=box, part=part: _sweep(_part(box, part)))
    walled = [box for box in boxes if start(box)]
    for box in walled:
        _marks(wrong, box, _listed(wrong, box, "out"))
    for box in boxes:
        for key in filter(INSIDE.fullmatch, _listed(wrong, box, "in")):
            _try(wrong, box, key, lambda box=box, key=key: _settle(box, key))
    waits = {box: _listed(wrong, box, "out", True) for box in boxes}
    for box in walled:
        _marks(wrong, box, waits[box])
    for box in boxes:
        for entry in filter(EVENT.fullmatch, waits[box]):
            _try(wrong, box, entry, lambda box=box, entry=entry: _event(box, entry))
    for box in boxes:
        for entry in _may_go(wrong, box, waits[box], box == ends):
            _try(wrong, box, entry, lambda box=box, entry=entry: _message(box, entry, rules, wrong, held))
    for box in boxes:
        _try(wrong, box, "", lambda box=box: _replaced(box, wrong))
        _try(wrong, box, "", lambda box=box: _gone(box, wrong))
    return wrong


def _may_go(wrong: Wrong, box: str, waits: list[str], is_ending: bool) -> list[str]:
    own = [entry for entry in waits if _is_from(entry, box)]
    if not own or not start(box):
        return own
    closed = None
    with contextlib.suppress(OSError):
        closed = (_box(box) or {}).get("closed")
    if closed is None and not is_ending and sum("~" in key for key in _listed(wrong, box, "in")) > MOST_NOTICES:
        wrong.setdefault((box, f"more than {MOST_NOTICES} notices wait there to be read"), set()).update(own)
        return []
    return own[:MOST_OWN]


def _marks(wrong: Wrong, box: str, waits: list[str]) -> None:
    for entry in filter(HANDED.fullmatch, waits):
        _try(wrong, box, entry, lambda entry=entry: _handed(box, entry))


def _handed(reader: str, entry: str) -> None:
    key, number, name = HANDED.fullmatch(entry).groups()
    begun, event = start(reader), _part(reader, "out") / entry
    if begun and name == reader and number == str(int(number)) and 1 <= int(number) <= begun.number and _held(reader, key):
        message = _copy(reader, key)
        receipts, given, mark = _part(message.get("from", reader), "receipt"), _part(reader, "given"), f"{key}~{int(number)}-{reader}"
        arrived = _changed(_part(reader, "in") / key) or _changed(receipts.parent / "sent" / key)
        at = _time_of(event, arrived / 1e9)
        _put(given, mark, {"at": at, "facts": None})
        with contextlib.suppress(OSError):
            last = max(at, min(_changed(event) / 1e9, time.time()))
            os.utime(given / mark, (last, last))
        if message["kind"] != NOTICE:
            _put(receipts, f"{key}~{DELIVERED}", {"at": at})
            if _there(receipts, f"{key}~{END}") and _load(receipts / f"{key}~{END}")["state"] == WITHDRAWN:
                _tell_withdrawn(message)
    os.unlink(event)


def _try(wrong: Wrong, box: str, what: str, work: Callable[[], None]) -> None:
    try:
        work()
    except NotWhole as error:
        wrong.setdefault((error.box, _why(error)), set()).add(what)
    except SourceError:
        wrong.setdefault((box, NO_MESSAGE), set()).add(what)
    except OSError as error:
        wrong.setdefault((box, _why(error)), set()).add(what)


def _in_turn(wrong: Wrong, held: Held, message: dict, work: Callable[[], None]) -> None:
    if message["kind"] == NOTICE:
        return work()
    key, sender, receiver = message["id"], message["from"], message["to"]
    since, first = held.get((sender, receiver), (key, None))
    if first and key >= since:
        raise first
    try:
        work()
    except NotWritten as error:
        receipts = _part(sender, "receipt")
        failed = sum(_exists(receipts / f"{key}~failed-{run}") for run in range(1, STUCK_AFTER)) + 1
        if failed < STUCK_AFTER:
            held[sender, receiver] = key, error
            with contextlib.suppress(OSError):
                _put(receipts, f"{key}~failed-{failed}", {"at": time.time(), "why": _why(error)})
        elif not _has_arrived(key, message["kind"], sender, receiver):
            reason = f"It could not be written {failed} times ({_why(error)}), so later messages to {receiver} do not wait for it any more. STEER-IT tries it again each time."
            _try(wrong, sender, f"{key}~{STUCK}", lambda: _notice(sender, message, STUCK, "not handed over yet", reason))
        raise


def _has_arrived(key: str, kind: str, sender: str, receiver: str) -> bool:
    receipts = _part(sender, "receipt")
    return any(_exists(receipts / f"{key}~{what}") for what in (END, DELIVERED)) or kind == ANSWER and _held(receiver, key)


def _is_late(name: str, notice: dict) -> bool:
    key, _, what = notice["id"].partition("~")
    return what == STUCK and _has_arrived(key, notice["about"], name, notice["receiver"])


def _told(wrong: Wrong) -> list[str]:
    return [f"{box}: {len(files)} not carried ({why})" for (box, why), files in wrong.items()]


def _why(error: OSError) -> str:
    return error.strerror or type(error).__name__


def _listed(wrong: Wrong, box: str, part: str, forced: bool = False) -> list[str]:
    found: list[str] = []

    def look() -> None:
        names = _out(box) if part == "out" else _names(_part(box, part))
        if names and forced:
            _flush(_part(box, part))
        found.extend(names)

    _try(wrong, box, part, look)
    return found


def _message(name: str, key: str, rules: Rules, wrong: Wrong, held: Held) -> None:
    path, sent = _part(name, "out") / key, _part(name, "sent")
    message = _load(sent / key) if _exists(sent / key) else _from_out(name, key, _raw(path))

    def work() -> None:
        _put(sent, key, message)
        _deliver(message, rules)
        os.unlink(path)

    _in_turn(wrong, held, message, work)


def _from_out(name: str, key: str, raw: dict | None) -> dict:
    claimed = (raw or {}).get("tool")
    return _sound(name, key, raw) | {"tool": WALLED if _exists(_part(name, "given") / START) else next((tool for tool in TOOLS if tool == claimed), None)}


def _deliver(message: dict, rules: Rules) -> None:
    key, sender, receiver = message["id"], message["from"], message["to"]
    if _there(_part(sender, "receipt"), f"{key}~{END}"):
        _tell_end(message)
    elif message["wrong"]:
        _end(message, REFUSED, message["wrong"])
    elif message["kind"] == ANSWER:
        _answer(message)
    elif not _held(receiver, key):
        box = _box(receiver)
        if _is_before(receiver, key):
            _end(message, REPLACED.format(receiver), "")
        elif box is None or box["closed"] == FREE:
            _end(message, REFUSED, f"No session has the name {receiver}.")
        elif message["kind"] == ORDER and not rules.may_order(sender, receiver):
            _end(message, REFUSED, f"{sender} has no right to give an order to {receiver}.")
        elif _is_full(receiver, sender):
            _end(message, REFUSED, f"{receiver} has {FULL} open messages from {sender} already.")
        else:
            _put(_part(receiver, "in"), key, message)


def _answer(message: dict) -> None:
    key, name, asked, asker = message["id"], message["from"], message["of"], message["of"][9:]
    receipts = _part(asker, "receipt")
    if not _held(name, asked):
        _end(message, REFUSED, NO_QUESTION)
        return
    if _is_before(asker, asked) or not any(_exists(_part(asker, part) / asked) for part in ("sent", "out")):
        _end(message, REFUSED, f"The session that asked is gone, and {asker} is another session now.")
        return
    first = _copy(name, asked)
    if not _there(receipts, f"{asked}~{END}"):
        if message["result"] not in RESULTS.get(first["kind"], ()):
            _end(message, REFUSED, NO_QUESTION)
            return
        _end(first, message["result"], "", key)
    end = _load(receipts / f"{asked}~{END}")
    if end["by"] != key:
        _end(message, REFUSED, _too_late(first) if end["state"] == WITHDRAWN else f"The message that it answers has ended before: {end['state']}.")
        return
    if not _held(asker, key):
        _put(_part(asker, "in"), key, message)
    _shut(name, first)


def _event(reader: str, entry: str) -> None:
    key, _, what = entry.rpartition("~")
    if _there(_part(reader, "in"), key):
        message = _copy(reader, key)
        if what == READ and message["kind"] in RESULTS and start(reader):
            _put(_part(reader, "given"), entry, {"at": time.time(), "facts": None})
        if message["kind"] != NOTICE and (what == READ or message["kind"] in RESULTS):
            _put(_part(message["from"], "receipt"), f"{key}~{what}", {"at": _time_of(_part(reader, "out") / entry, dict(times(message["from"], key)).get(DELIVERED) or _changed(_part(reader, "in") / key) / 1e9), "by": reader})
        if what == READ and message["kind"] not in RESULTS:
            if message["kind"] != NOTICE:
                _end(message, READ, "", reader)
            _shut(reader, message)
    os.unlink(_part(reader, "out") / entry)


def _time_of(event: Path, least: float) -> float:
    now = time.time()
    with contextlib.suppress(OSError):
        found = _raw(event) or {}
        if _has_time(found) and least <= found["at"] <= now:
            return found["at"]
    return now


def _end(message: dict, state: str, reason: str, by: str | None = None) -> None:
    receipts = _part(message["from"], "receipt")
    if not _there(receipts, f"{message['id']}~{END}"):
        _put(receipts, f"{message['id']}~{END}", {"state": state, "reason": reason, "by": by, "at": time.time()})
    _tell_end(message)


def _tell_end(message: dict) -> None:
    end = _load(_part(message["from"], "receipt") / f"{message['id']}~{END}")
    if end["state"] == WITHDRAWN:
        _tell_withdrawn(message)
    elif end["by"] is None:
        _notice(message["from"], message, END, end["state"], end["reason"])


def _tell_withdrawn(message: dict) -> None:
    if _given(message["to"], message["id"]):
        _notice(message["to"], message, WITHDRAWN, WITHDRAWN, "Stop the work on it. It needs no answer.")


def _notice(to: str, message: dict, what: str, state: str, reason: str) -> None:
    key = f"{message['id']}~{what}"
    if not _held(to, key) and not _is_before(to, key):
        _put(_part(to, "in"), key, {"id": key, "kind": NOTICE, "about": message["kind"], "sender": message["from"], "receiver": message["to"], "state": state, "reason": reason, "text": message["text"]})


def _settle(name: str, key: str) -> None:
    if _there(_part(name, "in"), key):
        if MESSAGE.fullmatch(key) and _there(_part(key[9:], "receipt"), f"{key}~{END}"):
            message = _copy(name, key)
            _tell_end(message)
            _shut(name, message)
        elif _there(_part(name, "ended"), key):
            os.unlink(_part(name, "in") / key)
        elif key.endswith(f"~{STUCK}") and _is_late(name, notice := _copy(name, key)):
            _shut(name, notice)
        elif _asker_is_gone(key) and (message := _copy(name, key))["kind"] in RESULTS:
            _tell_withdrawn(message)
            _shut(name, message)


def _asker_is_gone(key: str) -> bool:
    try:
        return MESSAGE.fullmatch(key) is not None and _is_before(key[9:], key)
    except OSError:
        return False


def _replaced(name: str, wrong: Wrong) -> None:
    tell = _box(name).get("tell", {})
    left = dict(tell)

    def end(key: str) -> None:
        message = _mine(key[9:], key)
        if message and not _is_before(key[9:], key):
            _end(message, REPLACED.format(name), tell[key])
        del left[key]

    for key in tell:
        _try(wrong, key[9:], key, lambda key=key: end(key))
    if left != tell:
        _replace(_boxes() / name, {**_box(name), "tell": left})


def _gone(name: str, wrong: Wrong) -> None:
    box = _box(name)
    if box["closed"] is not None:
        for key in filter(INSIDE.fullmatch, _names(_part(name, "in"))):
            _try(wrong, name, key, lambda key=key: _tell_gone(box, key))


def _tell_gone(box: dict, key: str) -> None:
    name = box["name"]
    message = _copy(name, key)
    if message["kind"] not in (ANSWER, NOTICE) and not _was_read(name, message):
        seen = f" {name} had this {message['kind']} already. Look at the work before you give it to another session." if _given(name, key) else ""
        _notice(message["from"], message, GONE, _ended(box, message), f"{box['closed']}{seen}")


def _ended(box: dict, message: dict) -> str:
    return f"{box['name']} ended at {time.strftime('%Y-%m-%d %H:%M', time.localtime(box['at']))}, {message['kind']} open"


def _shut(name: str, message: dict) -> None:
    _put(_part(name, "ended"), message["id"], message)
    (_part(name, "in") / message["id"]).unlink(missing_ok=True)


def _given(name: str, key: str) -> list[str]:
    return [entry for entry in filter(GIVEN.fullmatch, _names(_part(name, "given"))) if entry.rpartition("~")[0] == key]


def _next(box: str, message: dict, mark: str, now: dict | None) -> Handed | None:
    key, given, earlier = message["id"], _part(box, "given"), _given(box, message["id"])
    if not _there(_part(box, "in"), key) or _was_read(box, message):
        return None
    if message["kind"] != NOTICE and _there(_part(message["from"], "receipt"), f"{key}~{END}"):
        return None
    left = _left(box, key) if earlier else ""
    if left == WAITS:
        return None
    if message["kind"] == NOTICE and _is_late(box, message):
        return None
    if mark in earlier:
        read = _has_read(box, message)
        return Handed(message, MAYBE_SEEN if _marked(given, mark).get("unsure") else STILL_OPEN, read)
    how = AGAIN if earlier else NEW
    if message["kind"] == ORDER:
        if now and now.get("over"):
            how = OVER
        elif earlier:
            before = _load(given / min(earlier, key=lambda name: int(name.rpartition("~")[2].partition("-")[0])))["facts"]
            how = IS_IT_DONE if left == MAYBE else _once_more(before, now)
    return Handed(message, how, _has_read(box, message))


def _marked(given: Path, mark: str) -> dict:
    try:
        return _load(given / mark)
    except OSError:
        return {}


def _give(box: str, message: dict, mark: str, now: dict | None, is_seen: bool) -> None:
    given = _part(box, "given")
    held = _marked(given, mark) if _there(given, mark) else None
    if held is None:
        _put(given, mark, {"at": time.time(), "facts": now, "unsure": not is_seen})
    elif is_seen and held.get("unsure"):
        _replace(given, {**held, "unsure": False}, mark)
    with contextlib.suppress(OSError):
        os.utime(given / mark, ns=(time.time_ns(), time.time_ns()))
    if message["kind"] != NOTICE:
        receipts = _part(message["from"], "receipt")
        (receipts / f"{message['id']}~{HELD}").unlink(missing_ok=True)
        if is_seen:
            _put(receipts, f"{message['id']}~{DELIVERED}", {"at": time.time()})


def _left(name: str, asked: str) -> str:
    out, left = _part(name, "out"), ""
    try:
        waiting = _own_out(name)
    except OSError:
        return MAYBE
    for key in waiting:
        try:
            one = _raw(out / key)
        except OSError:
            one = None
        if one is None:
            left = MAYBE
        elif one.get("of") == asked:
            return WAITS
    return left


def _once_more(before: dict | None, now: dict | None) -> str:
    return AGAIN if now and before == now and now.get("saved") else IS_IT_DONE


def _was_read(name: str, message: dict) -> bool:
    return message["kind"] not in RESULTS and _exists(_part(name, "out") / f"{message['id']}~{READ}")


def _is_full(name: str, sender: str) -> bool:
    waiting = [key for key in _names(_part(name, "in")) if _is_from(key, sender)]
    return len(waiting) >= FULL and sum(_copy(name, key)["kind"] != ANSWER for key in waiting) >= FULL


def _state(sender: str, message: dict) -> tuple[str, str]:
    receipts, key = _part(sender, "receipt"), message["id"]
    there = {what for what in (END, ACCEPTED, READ, DELIVERED) if _exists(receipts / f"{key}~{what}")}
    if END in there:
        end = _load(receipts / f"{key}~{END}")
        return end["state"], end["reason"]
    state = next((what for what in (ACCEPTED, READ, DELIVERED) if what in there), "stored")
    box = _box(message["to"]) if message["to"] else None
    if box and box["closed"] is not None:
        return state, f"{message['to']} has ended, and nobody takes its messages yet" if message["kind"] == ANSWER else _ended(box, message)
    with contextlib.suppress(OSError):
        return state, _load(receipts / f"{key}~{HELD}")["reason"]
    if state == READ and message["kind"] in RESULTS and time.time() - _load(receipts / f"{key}~{READ}")["at"] > ANSWER_SECONDS:
        return state, "no answer yet"
    return state, "not known if read" if state == DELIVERED else ""


def _wrong(receiver: object, kind: object, text: object, of: object, result: object, record: object) -> str:
    if not isinstance(receiver, str) or not MESSAGE.fullmatch(f"00000000-{receiver}"):
        return "the name of the receiver is no name of a session"
    if kind not in KINDS:
        return "the kind of the message is not known"
    if not isinstance(text, str) or not _plain(text).strip():
        return "the text is empty"
    if len(text.encode("utf-8", "surrogatepass")) > LONGEST:
        return f"the text is longer than {LONGEST} bytes. Write it into a record and name the record"
    if (kind == ANSWER) != (isinstance(of, str) and MESSAGE.fullmatch(of) is not None) or kind != ANSWER and of is not None:
        return "only an answer names the message that it answers"
    if (kind == ANSWER) != (result in ("done", "declined", "answered")) or kind != ANSWER and result is not None:
        return "only an answer has a result"
    if (kind == ORDER) != (isinstance(record, str) and RECORD.fullmatch(record) is not None) or kind != ORDER and record is not None:
        return "an order names one record by its id, and only an order names one"
    return ""


def _sound(name: str, key: str, raw: dict | None) -> dict:
    blank = {"id": key, "from": name, "to": "", "kind": NOTE, "text": "", "of": None, "result": None, "record": None}
    if raw is None:
        return {**blank, "wrong": "The message cannot be read."}
    if raw.get("from") != name or raw.get("id") != key:
        return {**blank, "wrong": "The sender is not the owner of the box."}
    fields = {field: raw.get(field) for field in ("to", "kind", "text", "of", "result", "record")}
    if why := _wrong(*fields.values()):
        return {**blank, "wrong": f"{why[0].upper()}{why[1:]}."}
    return {"id": key, "from": name, **fields, "wrong": ""}


def _same(one: dict | None, other: dict) -> bool:
    return one is not None and all(one.get(field) == other[field] for field in ("to", "kind", "text", "of", "result", "record"))


def _mine(sender: str, key: str) -> dict | None:
    found = None
    with contextlib.suppress(FileNotFoundError):
        raw = _raw(_part(sender, "out") / key)
        found = _sound(sender, key, raw)
        if raw is not None:
            return found
    with contextlib.suppress(FileNotFoundError):
        return _load(_part(sender, "sent") / key)
    return found


def _copy(name: str, key: str) -> dict:
    sender = key.partition("~")[0][9:]
    for folder in (_part(name, "in"), _part(name, "ended"), _part(sender, "sent")):
        with contextlib.suppress(OSError):
            return _load(folder / key)
    raise OSError(errno.EBADMSG, NO_MESSAGE)


def _readable(sender: str, key: str) -> dict | None:
    try:
        return _mine(sender, key)
    except OSError as error:
        place = f"{sender}/{'out' if _exists(_part(sender, 'out') / key) else 'sent'}/{key}"
        raise SourceError(
            f"the box {sender} holds the open message {code(key)}, and it cannot be read ({_why(error)}). Nothing is stored, because nobody knows if this is the same message. "
            f"A person can make the file {place} in the folder mail/boxes of STEER-IT readable again, or end this session and start a new one. Both keep every message"
        ) from None


def _held(name: str, key: str) -> bool:
    return _box(name) is not None and any(_there(_part(name, part), key) for part in ("in", "ended"))


def _in_order(box: str) -> list[str]:
    return sorted(filter(INSIDE.fullmatch, _names(_part(box, "in"))), key=lambda key: (key[9:], key))


def _boxes() -> Path:
    return state_folder() / "mail" / "boxes"


def _aside() -> Path:
    return _boxes().parent / "aside"


def _part(name: str, part: str) -> Path:
    return _boxes() / checked_name(name) / part


def _all(wrong: Wrong) -> list[str]:
    found = []
    for name in _names(_boxes()):
        if MESSAGE.fullmatch(f"00000000-{name}"):
            try:
                if _box(name) is None:
                    continue
            except OSError as error:
                wrong.setdefault((name, _why(error)), set()).add("")
            found.append(name)
    return found


def _box(name: str) -> dict | None:
    try:
        return _load(_boxes() / checked_name(name) / "box.json")
    except FileNotFoundError:
        return None


def _own(folder: Path, name: str) -> list[str]:
    return [entry for entry in _names(folder) if _is_from(entry, name)]


def _own_out(name: str) -> list[str]:
    return [entry for entry in _out(name) if _is_from(entry, name)]


def _out(name: str) -> list[str]:
    folder = _part(name, "out")
    if not start(name):
        return _names(folder)
    with os.scandir(folder) as entries:
        found = list(islice(entries, MOST_FILES + 1))
    if len(found) > MOST_FILES:
        raise OSError(errno.EFBIG, f"more than {MOST_FILES} files in its folder out")
    return sorted(each.name for each in found if not each.name.startswith(".") and not each.is_dir(follow_symlinks=False))


def _is_from(key: str, name: str) -> bool:
    return MESSAGE.fullmatch(key) is not None and key[9:] == name


def _names(folder: Path) -> list[str]:
    try:
        return sorted(name for name in os.listdir(folder) if not name.startswith("."))
    except FileNotFoundError:
        return []


def _exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _load(path: Path) -> dict:
    found = _raw(path)
    if found is None or not _is_whole(path, found):
        raise NotWhole(path)
    return found


def _is_whole(path: Path, found: dict) -> bool:
    if path.name == "box.json":
        return found.get("name") == path.parent.name and (found.get("closed", 0) is None or isinstance(found.get("closed"), str) and _has_time(found)) and _has_bounds(found)
    if path.parent.name == "given":
        return isinstance(found.get("facts", 0), dict | None)
    if path.parent.name == "out":
        return not _sound(path.name[9:], path.name, found)["wrong"]
    if path.parent.name == "receipt":
        return _is_end(found) if path.name.endswith(f"~{END}") else _has_time(found) and (not path.name.endswith(f"~{HELD}") or isinstance(found.get("reason"), str))
    return _is_message(path.name, found) if MESSAGE.fullmatch(path.name) else found.get("id") == path.name and _is_notice(found)


def _has_bounds(found: dict) -> bool:
    before, tell = found.get("before", {}), found.get("tell", {})
    return isinstance(before, dict) and isinstance(tell, dict) and all(isinstance(last, int | None) for last in before.values()) and all(MESSAGE.fullmatch(key) and isinstance(had, str) for key, had in tell.items())


def _has_time(found: dict) -> bool:
    return isinstance(found.get("at"), int | float) and 0 <= found["at"] <= LAST_TIME


def _is_end(found: dict) -> bool:
    return isinstance(found.get("by", 0), str | None) and all(isinstance(found.get(field), str) for field in ("state", "reason"))


def _is_notice(found: dict) -> bool:
    return found.get("kind") == NOTICE and all(isinstance(found.get(field), str) for field in ("about", "sender", "receiver", "state", "reason", "text"))


def _is_message(key: str, found: dict) -> bool:
    sound = _sound(key[9:], key, found)
    same = all(field in found and found[field] == sound[field] for field in sound if field != "wrong")
    return same and found.get("tool") in (None, *TOOLS) and isinstance(found.get("wrong"), str) and (found["wrong"] != "" or sound["wrong"] == "")


def _raw(path: Path) -> dict | None:
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENXIO) or _is_device(path):
            return None
        raise
    if not stat.S_ISREG(os.fstat(handle).st_mode):
        os.close(handle)
        return None
    with open(handle, "rb") as opened:
        raw = opened.read(_largest(path.name) + 1)
    try:
        found = json.loads(raw) if len(raw) <= _largest(path.name) else None
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def _largest(name: str) -> int:
    return LARGEST_BOX if name == "box.json" else LARGEST


def _is_device(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISCHR(mode) or stat.S_ISBLK(mode)


@contextlib.contextmanager
def _writing() -> Iterator[None]:
    try:
        yield
    except OSError as error:
        raise NotWritten(*error.args) from error


@_writing()
def _put(folder: Path, name: str, data: dict) -> None:
    if _there(folder, name):
        return
    part = _written(folder, data)
    try:
        with contextlib.suppress(FileExistsError):
            os.link(part, folder / name)
        _flush(folder)
    finally:
        part.unlink(missing_ok=True)


def _replace(folder: Path, data: dict, name: str = "box.json") -> None:
    part = _written(folder, data)
    try:
        if part.stat().st_size > _largest(name):
            raise OSError(errno.EFBIG, "File too large")
        os.replace(part, folder / name)
        _flush(folder)
    finally:
        part.unlink(missing_ok=True)


def _written(folder: Path, data: dict) -> Path:
    handle, part = tempfile.mkstemp(dir=folder, prefix=".", suffix=PART)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    return Path(part)


def _there(folder: Path, name: str) -> bool:
    if not _exists(folder / name):
        return False
    _flush(folder)
    return True


@_writing()
def _flush(folder: Path) -> None:
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _sweep(folder: Path) -> None:
    for name in os.listdir(folder):
        if name.startswith(".") and name.endswith(PART):
            (folder / name).unlink(missing_ok=True)


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    _boxes().mkdir(mode=0o700, parents=True, exist_ok=True)
    with _locked(_boxes().parent / "lock"):
        yield


@contextlib.contextmanager
def _locked(place: Path) -> Iterator[None]:
    with open(place, "a", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _plain(text: str) -> str:
    lines = "\n".join(text.splitlines())
    return TAG.sub("&lt;", "".join(each for each in lines if each in "\n\t" or not unicodedata.category(each).startswith("C")))
