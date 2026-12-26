import contextlib
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import mail
from steer_it.session import SourceError, state_folder

SESSION_ENDED = "The session has ended."


@dataclass(frozen=True)
class Freed:
    place: Path
    ended: int
    withdrawn: int


def refusal(name: str) -> None:
    if not _in_use(name):
        return
    with _reason(name), mail._lock():
        mail._carried(mail.NOBODY, {})
        others, own = _open(name)
        if count := len(others) + len(own):
            raise SourceError(
                f"the name {name} is not given again, because the box of the session that had it before holds {_messages(count)}. Bring that session back, or choose another name. "
                f"Or give the name free, which ends {'it' if count == 1 else 'them'} and tells the other sessions. A person does that in a terminal: steer set-aside {name}"
            )
        _all_carried(name)
        _move(name)


def free(name: str) -> Freed | None:
    if not _in_use(name):
        return None
    with _reason(name), mail._lock():
        mail._carried(mail.NOBODY, {})
        _all_carried(name, answers=True)
        others, own = _open(name)
        for key in others:
            _end(key, f"{name} was replaced, no answer", _had(name, key), None)
        for key in own:
            _end(key, mail.WITHDRAWN, "", name)
        mail._carried(mail.NOBODY, {})
        _all_carried(name)
        return Freed(_move(name), len(others), len(own))


def ready(name: str) -> None:
    with contextlib.suppress(SourceError, OSError):
        box = mail._box(name)
        if box is None:
            mail.make(name)
        elif box["closed"] is not None:
            mail.reopen(name)


def closed(name: str) -> None:
    with contextlib.suppress(SourceError, OSError):
        if mail._box(name) is None and _aside(name):
            with mail._lock():
                mail._new(name, mail.FREE)
        else:
            mail.close(name, SESSION_ENDED)


def fits(name: str, is_open: bool) -> bool:
    try:
        box = mail._box(name)
    except (SourceError, OSError):
        return True
    if box is None:
        return not is_open and not _aside(name)
    return is_open == (box["closed"] is None)


def waiting(name: str) -> int | None:
    try:
        return sum(map(len, _open(name))) if _in_use(name) else 0
    except (SourceError, OSError):
        return None


def in_use(name: str) -> bool:
    try:
        return _in_use(name)
    except SourceError:
        return False


def _in_use(name: str) -> bool:
    try:
        box = mail._box(name)
    except OSError:
        return True
    return box is not None and box["closed"] != mail.FREE


def _open(name: str) -> tuple[list[str], list[str]]:
    others = [key for key in mail._names(mail._part(name, "in")) if mail.MESSAGE.fullmatch(key)]
    own = {key for part in ("out", "sent") for key in mail._own(mail._part(name, part), name)}
    return others, sorted(key for key in own if not mail.is_over(name, key) and _needs_an_end(name, key))


def _needs_an_end(name: str, key: str) -> bool:
    try:
        message = mail._mine(name, key)
    except OSError:
        return True
    return message is None or message["kind"] in mail.RESULTS


def _all_carried(name: str, answers: bool = False) -> None:
    left = [each for each in mail._names(mail._part(name, "out")) if mail.EVENT.fullmatch(each) or mail._is_from(each, name)]
    if answers:
        left = [each for each in left if each not in _open(name)[1]]
    if left:
        raise SourceError(f"{_messages(len(left), '')} of {name} could not be carried to the other sessions yet, so its box stays where it is. Run the same command again. To see the reason, run steer mail sent in another session")


def _had(name: str, key: str) -> str:
    return f"{name} had this already. Look at the work before you give it to another session." if mail._given(name, key) else ""


def _end(key: str, state: str, reason: str, by: str | None) -> None:
    receipts = mail._part(key[9:], "receipt")
    if mail._exists(receipts):
        mail._put(receipts, f"{key}~{mail.END}", {"state": state, "reason": reason, "by": by, "at": time.time()})


def _move(name: str) -> Path:
    kept = mail._aside()
    kept.mkdir(mode=0o700, exist_ok=True)
    target = kept / f"{name}.{time.time_ns()}"
    os.rename(mail._boxes() / name, target)
    for folder in (kept, mail._boxes(), kept.parent, state_folder()):
        mail._flush(folder)
    mail._new(name, mail.FREE)
    return target


def _aside(name: str) -> bool:
    return bool(mail._set_aside(name))


def _messages(count: int, how: str = "open ") -> str:
    return f"{count} {how}{'message' if count == 1 else 'messages'}"


@contextlib.contextmanager
def _reason(name: str) -> Iterator[None]:
    try:
        yield
    except OSError as error:
        raise SourceError(f"the name {name} is not given again, because the box of the session that had it before cannot be read or moved ({error.strerror or type(error).__name__})") from None
