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
        mail._finish(name)
        wrong = mail._carried(mail.NOBODY, {})
        others, own = _open(name)
        if count := len(others) + len(own):
            raise SourceError(
                f"the name {name} is not given again, because the box of the session that had it before holds {_messages(count)}. Bring that session back, or choose another name. "
                f"Or give the name free, which ends {'it' if count == 1 else 'them'} and tells the other sessions. A person does that in a terminal: steer set-aside {name}"
            )
        _all_carried(name, wrong)
        _move(name, others)


def free(name: str) -> Freed | None:
    if not _in_use(name):
        return None
    with _reason(name), mail._lock():
        mail.repair(name, SESSION_ENDED)
        _all_carried(name, mail._carried(mail.NOBODY, {}, name), answers=True)
        others, own = _open(name)
        kept = _move(name, others)
        mail._carried(mail.NOBODY, {})
        return Freed(kept, len(others), len(own))


def ready(name: str) -> None:
    with contextlib.suppress(SourceError, OSError):
        box = mail._box(name)
        if box is None:
            mail.make(name)
        elif box["closed"] is not None:
            mail.reopen(name)


def closed(name: str) -> None:
    with contextlib.suppress(SourceError, OSError):
        if mail._box(name) is None and (_aside(name) or _in_use(name)):
            with mail._lock():
                mail._new(name, SESSION_ENDED if _in_use(name) else mail.FREE)
        else:
            mail.close(name, SESSION_ENDED)


def fits(name: str, is_open: bool) -> bool:
    try:
        box = mail._box(name)
        if box is None:
            return not is_open and not _aside(name) and not _in_use(name)
    except (SourceError, OSError):
        return True
    return is_open == (box["closed"] is None)


def waiting(name: str) -> int | None:
    try:
        return sum(map(len, _open(name))) if _in_use(name) else 0
    except (SourceError, OSError):
        return None


def unused(name: str) -> bool:
    try:
        return not any(mail.MESSAGE.match(entry) for part in ("out", "sent", "given") for entry in mail._names(mail._part(name, part)))
    except OSError:
        return False


def in_use(name: str) -> bool:
    try:
        return _in_use(name)
    except SourceError:
        return False


def _in_use(name: str) -> bool:
    try:
        box = mail._box(name)
        if box is None:
            return any(mail._names(mail._part(name, part)) for part in mail.PARTS)
    except OSError:
        return True
    return box["closed"] != mail.FREE


def _open(name: str) -> tuple[list[str], list[str]]:
    others = {key for key in mail._names(mail._part(name, "in")) if mail.MESSAGE.fullmatch(key)}
    own = {*mail._own_out(name), *mail._own(mail._part(name, "sent"), name)}
    return sorted(others | _waiting(name)), sorted(key for key in own if _is_open(name, key) and _needs_an_end(name, key))


def _waiting(name: str) -> set[str]:
    found = set()
    for sender in mail._names(mail._boxes()):
        with contextlib.suppress(SourceError, OSError):
            for key in mail._own_out(sender):
                message = mail._mine(sender, key)
                if message and message["to"] == name and _is_open(sender, key):
                    found.add(key)
    return found


def _is_open(sender: str, key: str) -> bool:
    try:
        return not mail.is_over(sender, key)
    except OSError:
        return True


def _needs_an_end(name: str, key: str) -> bool:
    try:
        message = mail._mine(name, key)
    except OSError:
        return True
    return message is None or message["kind"] in mail.RESULTS


def _all_carried(name: str, wrong: mail.Wrong, answers: bool = False) -> None:
    walled = mail.start(name)
    left = [each for each in mail._out(name) if mail.EVENT.fullmatch(each) or walled and mail.HANDED.fullmatch(each) or mail._is_from(each, name)]
    if answers:
        ends = set(_open(name)[1])
        left = [each for each in left if each not in ends]
    if left:
        raise SourceError(f"{_messages(len(left), '')} of {name} could not be carried to {_receivers(name, left)} yet, so its box stays where it is. {'; '.join(mail._told(wrong))}. Run the same command again. A person can repair the box of {name} in a terminal: steer set-aside {name}. When the box of another session is damaged, end that session and set it aside first")


def _receivers(name: str, left: list[str]) -> str:
    found = set()
    for each in left:
        with contextlib.suppress(SourceError, OSError):
            key = each.partition("~")[0]
            message = mail._mine(name, key) if key[9:] == name else {"to": key[9:]}
            found.add(message["to"] if message else "")
    return ", ".join(sorted(found - {""})) or "the other sessions"


def _had(name: str, key: str) -> str:
    return f"{name} had this already. Look at the work before you give it to another session." if mail._given(name, key) else ""


def _move(name: str, others: list[str]) -> Path:
    kept = mail._aside()
    kept.mkdir(mode=0o700, exist_ok=True)
    mail.hand_over(name, SESSION_ENDED, {key: _had(name, key) for key in others})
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
