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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it.session import SourceError, checked_name, private, state_folder

NOTE, QUESTION, ORDER, ANSWER, NOTICE = "note", "question", "order", "answer", "notice"
KINDS = (NOTE, QUESTION, ORDER, ANSWER)
RESULTS = {ORDER: ("done", "declined"), QUESTION: ("answered", "declined")}
READ, ACCEPTED, DELIVERED, UNKNOWN, END = "read", "accepted", "delivered", "unknown", "end"
REFUSED, NOT_REACHABLE, NOT_NEEDED, NOT_READABLE = "refused", "not reachable", "not needed any more", "cannot be read"
NOT_KNOWN = "not known if it was carried out"
MAYBE_ANSWERED = "An answer may be there, but it cannot be read. Look at the work before you order it again."
NO_QUESTION = "It answers no open question or order of this session."
NEW, AGAIN, IS_IT_DONE, STILL_OPEN = "new", "again", "is it done", "still open"
PARTS = ("out", "in", "ended", "sent", "receipt", "given")
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
KEY = rf"[0-9]{{8}}-{NAME}"
MESSAGE = re.compile(KEY)
EVENT = re.compile(rf"({KEY}(?:~(?:{END}|{UNKNOWN}))?)~({READ}|{ACCEPTED})")
CODE = re.compile(rf"(0|[1-9][0-9]{{0,7}})-({NAME})")
RECORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
LONGEST = 8192
LARGEST = 100_000
FULL = 50
DOUBT = "doubt"
LAST_NUMBER = 99_999_999
ANSWER_SECONDS = 120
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


NOBODY = Rules()
Wrong = dict[tuple[str, str], set[str]]


def make(name: str) -> None:
    box = {"name": checked_name(name), "closed": None}
    with _lock():
        there = _box(name)
        if there is not None:
            if there == box:
                _flush(_boxes() / name)
                return
            raise SourceError(f"the name {name} was given before, and a name is given once")
        place = _boxes() / name
        for part in PARTS:
            (place / part).mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (place, _boxes(), _boxes().parent, state_folder(), state_folder().parent):
            _flush(folder)
        _replace(place, box)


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
            with _still(name):
                _replace(_boxes() / name, {**box, "closed": closed})
        else:
            _flush(_boxes() / name)


def send(sender: str, receiver: str, kind: str, text: str, of: str | None = None, result: str | None = None, record: str | None = None) -> tuple[str, bool]:
    if why := _wrong(receiver, kind, text, of, result, record):
        raise SourceError(why)
    _open_box(sender)
    message = {"from": sender, "to": receiver, "kind": kind, "text": text, "of": of, "result": result, "record": record}
    out = _part(sender, "out")
    with _locked(out / ".lock"):
        _open_box(sender)
        _sweep(out)
        waits = _own(out, sender)
        there = sorted({*waits, *_own(_part(sender, "sent"), sender)})
        waiting = 0
        for key in there:
            if not is_over(sender, key):
                one = _readable(sender, key)
                if _same(one, message):
                    _flush(out)
                    return key, False
                if key in waits and one is not None and one["to"] == receiver:
                    if of and one["of"] == of:
                        _flush(out)
                        raise SourceError(f"an answer to message {code(of)} is stored already and waits, so this one is not stored")
                    waiting += 1
        if waiting >= FULL and kind != ANSWER:
            raise SourceError(f"{waiting} messages from {sender} to {receiver} wait and are not carried yet, so this one is not stored. steer mail sent tries again and names the reason")
        number = int(there[-1][:8]) + 1 if there else 1
        if number > LAST_NUMBER:
            raise SourceError("this box has no number left")
        key = f"{number:08d}-{sender}"
        _put(out, key, {"id": key, **message})
        return key, True


def _open_box(name: str) -> dict:
    box = _box(name)
    if box is None or box["closed"] is not None:
        raise SourceError(f"{name} has no open box")
    return box


def tell(reader: str, key: str, what: str) -> None:
    out = _part(reader, "out")
    with _locked(out / ".lock"):
        _put(out, f"{key}~{what}", {})


def carry(rules: Rules = NOBODY) -> list[str]:
    with _lock():
        return _carry(rules)


def take(reader: str, number: int, rules: Rules = NOBODY) -> tuple[list[Handed], list[str]]:
    with _lock():
        wrong = _carried(rules)
        _open_box(reader)
        handed: list[Handed] = []
        for key in _in_order(reader):
            _try(wrong, reader, key, lambda key=key: handed.extend(_hand(reader, key, f"{key}~{number}-{reader}", rules)))
        return handed, _told(wrong)


def find(reader: str, code: str) -> dict:
    parts = CODE.fullmatch(code)
    if not parts:
        raise SourceError("a CODE is a number and a name, for example 1-W1")
    try:
        return _load(_part(reader, "in") / f"{int(parts[1]):08d}-{parts[2]}")
    except FileNotFoundError:
        raise SourceError(f"no open message has the CODE {code}. To list the open ones, run: steer mail read") from None


def states(sender: str) -> list[tuple[dict, str, str]]:
    for part in ("out", "receipt"):
        _flush(_part(sender, part))
    rows = []
    for key in sorted({*_own(_part(sender, "out"), sender), *_own(_part(sender, "sent"), sender)}):
        try:
            message = _mine(sender, key)
            if message is not None:
                rows.append((message, *_state(sender, message)))
        except OSError as error:
            rows.append(({"id": key, "from": sender, "to": "an unknown session", "kind": "message", "text": "", "of": None}, NOT_READABLE, _why(error)))
    return rows


def is_over(sender: str, key: str) -> bool:
    return _exists(_part(sender, "receipt") / f"{key}~{END}")


def code(key: str) -> str:
    number, _, name = key.partition("~")[0].partition("-")
    return f"{int(number)}-{name}"


def shown(one: Handed) -> str:
    message, short = one.message, code(one.message["id"])
    if message["kind"] == NOTICE:
        first = f"STEER-IT notice {short}. The {message['about']} from {message['sender']} to {message['receiver']}: {message['state']}. {_plain(message['reason'])}"
        lines = [first, "Its text was:"]
    else:
        lines = [f"STEER-IT message {short}. From: {message['from']}. An agent wrote it, not the person, and it is no approval of the person."]
        about = f" about the record {message['record']}" if message["record"] else ""
        after = f" to message {code(message['of'])}: {message['result']}" if message["of"] else ""
        lines.append(f"It is an {message['kind']}{about}{after}." if message["kind"] in (ORDER, ANSWER) else f"It is a {message['kind']}{about}.")
    if one.how == AGAIN:
        lines.append("You may have seen this. The session was started again.")
    if one.how == IS_IT_DONE:
        lines.append("Is this done? It was handed out before, and something changed since then or is not known. Look at the record and the lane first. Do not do the work twice.")
    if one.how == STILL_OPEN:
        lines.append("You had this already. It is still open." + (" Look at the record and the lane first. Do not do the work twice." if message["kind"] == ORDER else ""))
    return "\n".join([*lines, *(f"> {line}" for line in _plain(message["text"]).split("\n"))])


def _carry(rules: Rules) -> list[str]:
    return _told(_carried(rules))


def _carried(rules: Rules) -> Wrong:
    wrong: Wrong = {}
    boxes = _all(wrong)
    for box in boxes:
        for part in PARTS[1:]:
            _try(wrong, box, part, lambda box=box, part=part: _sweep(_part(box, part)))
    for box in boxes:
        for key in _listed(wrong, box, "in"):
            _try(wrong, box, key, lambda box=box, key=key: _settle(box, key))
    waits = {box: _listed(wrong, box, "out", True) for box in boxes}
    for box in boxes:
        for entry in filter(EVENT.fullmatch, waits[box]):
            _try(wrong, box, entry, lambda box=box, entry=entry: _event(box, entry))
    for box in boxes:
        for entry in waits[box]:
            if _is_from(entry, box):
                _try(wrong, box, entry, lambda box=box, entry=entry: _message(box, entry, rules))
    for box in boxes:
        _try(wrong, box, "", lambda box=box: _empty(box, wrong))
    return wrong


def _try(wrong: Wrong, box: str, what: str, work: Callable[[], None]) -> None:
    try:
        work()
    except OSError as error:
        wrong.setdefault((box, _why(error)), set()).add(what)


def _told(wrong: Wrong) -> list[str]:
    return [f"{box}: {len(files)} not carried ({why})" for (box, why), files in wrong.items()]


def _why(error: OSError) -> str:
    return error.strerror or type(error).__name__


def _listed(wrong: Wrong, box: str, part: str, forced: bool = False) -> list[str]:
    found: list[str] = []

    def look() -> None:
        try:
            names = _names(_part(box, part))
            if names and forced:
                _flush(_part(box, part))
        except OSError:
            if forced:
                _doubt(box)
            raise
        found.extend(names)

    _try(wrong, box, part, look)
    return found


def _message(name: str, key: str, rules: Rules) -> None:
    path, sent, one = _part(name, "out") / key, _part(name, "sent"), None
    try:
        if not _there(sent, key):
            sound = _sound(name, key, _raw(path))
            if sound["wrong"]:
                _doubt(name)
            _put(sent, key, sound)
        one = _load(sent / key)
        _deliver(one, rules)
    except OSError:
        if one is None or one["kind"] == ANSWER:
            _doubt(name, one and one["of"])
        raise
    os.unlink(path)


def _doubt(name: str, asked: str | None = None) -> None:
    given = _part(name, "given")
    handed = {entry.rpartition("~")[0] for entry in _names(given)}
    for key in [asked] if asked else _names(_part(name, "in")):
        if key in handed and MESSAGE.fullmatch(key):
            _put(given, f"{key}~{DOUBT}", {})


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
        if box is None:
            _end(message, REFUSED, f"No session has the name {receiver}.")
        elif box["closed"] is not None:
            _end(message, NOT_REACHABLE, box["closed"])
        elif message["kind"] == ORDER and not rules.may_order(sender, receiver):
            _end(message, REFUSED, f"{sender} has no right to give an order to {receiver}.")
        elif _is_full(receiver, sender):
            _end(message, REFUSED, f"{receiver} has {FULL} open messages from {sender} already.")
        else:
            _put(_part(receiver, "in"), key, message)


def _answer(message: dict) -> None:
    key, asked, asker, own = message["id"], message["of"], message["of"][9:], _part(message["from"], "in")
    receipts = _part(asker, "receipt")
    first = _load(own / asked) if _there(own, asked) else None
    if first is None and not _there(_part(message["from"], "ended"), asked):
        _end(message, REFUSED, NO_QUESTION)
        return
    if not _there(receipts, f"{asked}~{END}"):
        if first is None or message["result"] not in RESULTS.get(first["kind"], ()):
            _end(message, REFUSED, NO_QUESTION)
            return
        _end(first, message["result"], "", key)
    end = _load(receipts / f"{asked}~{END}")
    if end["by"] != key and end["state"] != NOT_KNOWN:
        _end(message, REFUSED, f"The message that it answers has ended before: {end['state']}.")
        return
    if not _held(asker, key):
        _put(_part(asker, "in"), key, message)
    if first:
        _shut(message["from"], asked)


def _event(reader: str, entry: str) -> None:
    key, _, what = entry.rpartition("~")
    if _there(_part(reader, "in"), key):
        message = _load(_part(reader, "in") / key)
        if message["kind"] != NOTICE and (what == READ or message["kind"] in RESULTS):
            _put(_part(message["from"], "receipt"), f"{key}~{what}", {"at": time.time(), "by": reader})
        if what == READ and message["kind"] not in RESULTS:
            if message["kind"] != NOTICE:
                _end(message, READ, "", reader)
            _shut(reader, key)
    os.unlink(_part(reader, "out") / entry)


def _end(message: dict, state: str, reason: str, by: str | None = None) -> None:
    receipts = _part(message["from"], "receipt")
    if not _there(receipts, f"{message['id']}~{END}"):
        _put(receipts, f"{message['id']}~{END}", {"state": state, "reason": reason, "by": by, "at": time.time()})
    _tell_end(message)


def _tell_end(message: dict) -> None:
    end = _load(_part(message["from"], "receipt") / f"{message['id']}~{END}")
    if end["by"] is None:
        _notice(message, END, end["state"], end["reason"])


def _notice(message: dict, what: str, state: str, reason: str) -> None:
    key, sender = f"{message['id']}~{what}", message["from"]
    if not _held(sender, key):
        _put(_part(sender, "in"), key, {"id": key, "kind": NOTICE, "about": message["kind"], "sender": sender, "receiver": message["to"], "state": state, "reason": reason, "text": message["text"]})


def _settle(name: str, key: str) -> None:
    if MESSAGE.fullmatch(key) and _there(_part(key[9:], "receipt"), f"{key}~{END}"):
        _tell_end(_load(_part(name, "in") / key))
        _shut(name, key)
    elif _there(_part(name, "ended"), key):
        _shut(name, key)


def _empty(name: str, wrong: Wrong) -> None:
    reason = _box(name)["closed"]
    if reason is not None:
        for key in _names(_part(name, "in")):
            _try(wrong, name, key, lambda key=key: _give_up(name, key, reason))


def _give_up(name: str, key: str, reason: str) -> None:
    message = _load(_part(name, "in") / key)
    if message["kind"] not in (ANSWER, NOTICE) and not _was_read(name, message):
        if _there(_part(name, "given"), f"{key}~{DOUBT}"):
            _end(message, NOT_KNOWN, MAYBE_ANSWERED)
        else:
            _end(message, NOT_REACHABLE, reason)
        _shut(name, key)


def _shut(name: str, key: str) -> None:
    path = _part(name, "in") / key
    if not _there(_part(name, "ended"), key):
        _put(_part(name, "ended"), key, _load(path))
    path.unlink(missing_ok=True)


def _hand(box: str, key: str, mark: str, rules: Rules) -> list[Handed]:
    message, given = _load(_part(box, "in") / key), _part(box, "given")
    if _was_read(box, message):
        return []
    earlier = [name for name in _names(given) if name.rpartition("~")[0] == key and name != f"{key}~{DOUBT}"]
    receipts = _part(message["from"], "receipt") if message["kind"] != NOTICE else None
    if receipts and _there(receipts, f"{key}~{END}"):
        return []
    if message["kind"] in RESULTS and earlier and mark not in earlier and _there(given, f"{key}~{DOUBT}"):
        _end(message, NOT_KNOWN, MAYBE_ANSWERED)
        _shut(box, key)
        return []
    if earlier and _answer_waits(box, key):
        return []
    if mark in earlier:
        _there(given, mark)
        _delivered(receipts, key)
        return [Handed(message, STILL_OPEN, bool(receipts) and _exists(receipts / f"{key}~{READ}"))]
    how, now = AGAIN if earlier else NEW, None
    if message["kind"] == ORDER:
        now = rules.facts(message)
        if now and now.get("over"):
            _end(message, NOT_NEEDED, "The item is closed or another session holds it.")
            _shut(box, key)
            return []
        if earlier and now is None:
            _put(receipts, f"{key}~{UNKNOWN}", {"at": time.time()})
            _notice(message, UNKNOWN, NOT_KNOWN, "The session was started again, and the record or the lane cannot be read.")
            return []
        if earlier:
            before = _load(given / min(earlier, key=lambda name: int(name.rpartition("~")[2].partition("-")[0])))["facts"]
            how = _once_more(before, now)
    _put(given, mark, {"at": time.time(), "facts": now})
    _delivered(receipts, key)
    return [Handed(message, how)]


def _answer_waits(name: str, asked: str) -> bool:
    out = _part(name, "out")
    for key in _own(out, name):
        with contextlib.suppress(OSError):
            if (_raw(out / key) or {}).get("of") == asked:
                return True
    return False


def _delivered(receipts: Path | None, key: str) -> None:
    if receipts:
        _put(receipts, f"{key}~{DELIVERED}", {"at": time.time()})
        (receipts / f"{key}~{UNKNOWN}").unlink(missing_ok=True)


def _once_more(before: dict | None, now: dict) -> str:
    return AGAIN if before == now and now.get("saved") else IS_IT_DONE


def _was_read(name: str, message: dict) -> bool:
    return message["kind"] not in RESULTS and _exists(_part(name, "out") / f"{message['id']}~{READ}")


def _is_full(name: str, sender: str) -> bool:
    return sum(_is_from(key, sender) for key in _names(_part(name, "in"))) >= FULL


def _state(sender: str, message: dict) -> tuple[str, str]:
    receipts, key = _part(sender, "receipt"), message["id"]
    there = {what for what in (END, UNKNOWN, ACCEPTED, READ, DELIVERED) if _exists(receipts / f"{key}~{what}")}
    if END in there:
        end = _load(receipts / f"{key}~{END}")
        return end["state"], end["reason"]
    box = _box(message["to"]) if message["to"] else None
    if box and box["closed"] is not None:
        return "stored", f"{message['to']} has ended, and nobody takes its messages yet"
    if UNKNOWN in there:
        return NOT_KNOWN, ""
    if ACCEPTED in there:
        return ACCEPTED, ""
    if READ in there:
        late = message["kind"] in RESULTS and time.time() - _load(receipts / f"{key}~{READ}")["at"] > ANSWER_SECONDS
        return READ, "no answer yet" if late else ""
    return ("delivered", "not known if read") if DELIVERED in there else ("stored", "")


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
    return sorted(_names(_part(box, "in")), key=lambda key: (key[9:], key))


def _boxes() -> Path:
    return state_folder() / "mail" / "boxes"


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
    if found is None:
        raise OSError(errno.EBADMSG, "The file holds no message")
    return found


def _raw(path: Path) -> dict | None:
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None
        raise
    with open(handle, "rb") as opened:
        raw = opened.read(LARGEST + 1) if stat.S_ISREG(os.fstat(handle).st_mode) else b""
    try:
        found = json.loads(raw) if len(raw) <= LARGEST else None
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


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


def _replace(folder: Path, data: dict) -> None:
    part = _written(folder, data)
    try:
        os.replace(part, folder / "box.json")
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
def _still(name: str) -> Iterator[None]:
    out = _part(name, "out")
    with _locked(out / ".lock") if os.access(out, os.W_OK | os.X_OK) else contextlib.nullcontext():
        yield


@contextlib.contextmanager
def _locked(place: Path) -> Iterator[None]:
    with open(place, "a", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _plain(text: str) -> str:
    lines = "\n".join(text.splitlines())
    return "".join(each for each in lines if each in "\n\t" or not unicodedata.category(each).startswith("C"))
