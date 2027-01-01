import contextlib
import hashlib
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import bring, person_answer, person_box, seen
from steer_it.person_answer import OWN_GIVEN, OWN_SENDS, Answer
from steer_it.person_box import READ, Task

WHOLE, IN_A_TURN, CHANGED = "whole", "in-a-turn", "changed"
REPORTS = (WHOLE, IN_A_TURN, CHANGED)
ENDS = ".own"
FIRST_SIGN = 0x2800
MOST = 5


@dataclass(frozen=True)
class Sent:
    place: Path
    digest: str
    answer: Answer
    said: str = ""
    at: float = 0.0
    second: Answer | None = None


def begins(task: Task, answer: Answer, mark: str, prompt: str) -> None:
    before = sorted(_of(task), key=lambda sent: sent.answer.at)
    for sent in before[: max(0, len(before) - MOST + 1)]:
        sent.place.unlink(missing_ok=True)
    _write(Sent(_folder(task.key) / f"{_stem(task)}.{_hex(mark)}{ENDS}", _digest(prompt), answer))


def not_begun(task: Task, mark: str) -> None:
    (_folder(task.key) / f"{_stem(task)}.{_hex(mark)}{ENDS}").unlink(missing_ok=True)


def said(task: Task, answer: Answer) -> tuple[str, float]:
    return next(((sent.said, sent.at) for sent in _of(task) if sent.answer == answer), ("", 0.0))


def stopped(task: Task, answer: Answer) -> Answer | None:
    return next((sent.second for sent in _of(task) if sent.answer == answer), None)


def heard(name: str, text: str, rested: bool) -> None:
    if not name or text.lstrip().startswith(bring.NOT_THE_PERSON):
        return
    found = [place for place in _places(name) if (mark := _mark(place)) and mark in text]
    if not found:
        return
    with person_box.locked(), person_box.hold(name):
        for task in person_box.tasks(name):
            for sent in _of(task, found):
                _hears(task, sent, CHANGED if _digest(text) != sent.digest else WHOLE if rested else IN_A_TURN)


def has_mark(text: str) -> bool:
    return any(FIRST_SIGN < ord(sign) < FIRST_SIGN + 0x100 for sign in text)


def _hears(task: Task, sent: Sent, said: str) -> None:
    now, there = time.time(), person_answer.of(task)
    if not task.closed and there not in (None, sent.answer) and not person_answer.is_read(task):
        sent = replace(sent, second=there)
    if not task.closed:
        _counts(task, sent.answer, said == WHOLE, now)
    _write(replace(sent, said=said, at=now))


def _counts(task: Task, answer: Answer, whole: bool, now: float) -> None:
    is_this = person_answer.of(task) == answer
    if not is_this:
        person_answer.put(task, answer)
    if whole or not is_this or not person_answer.is_read(task):
        person_answer.put_step(task, OWN_GIVEN if whole else OWN_SENDS, now)
    if whole:
        person_box.save(person_answer.told(task, answer))


def _of(task: Task, places: list[Path] | None = None) -> Iterator[Sent]:
    for place in _places(task.key) if places is None else places:
        if place.name.startswith(f"{_stem(task)}.") and (sent := _read(task, place)):
            yield sent


def _read(task: Task, place: Path) -> Sent | None:
    found = person_box.read(place)
    answer, digest, said, at = person_answer.fits(task, found), found.get("digest"), found.get("said"), found.get("said_at")
    if answer is None or not isinstance(digest, str):
        return None
    second = found.get("second")
    is_heard = said in REPORTS and isinstance(at, int | float) and 0 <= at < person_answer.LAST_TIME
    return Sent(place, digest, answer, *((str(said), float(at)) if is_heard else ("", 0.0)), person_answer.fits(task, second) if isinstance(second, dict) else None)


def _write(sent: Sent) -> None:
    person_box.write(sent.place, {**person_answer.raw(sent.answer), "v": seen.FORMAT, "digest": sent.digest, "said": sent.said, "said_at": sent.at, **({"second": person_answer.raw(sent.second)} if sent.second else {})})


def _places(name: str) -> list[Path]:
    with contextlib.suppress(OSError):
        return sorted(place for place in _folder(name).iterdir() if place.suffix == ENDS)
    return []


def _folder(name: str) -> Path:
    return person_box.root() / name / READ


def _stem(task: Task) -> str:
    return Path(task.file).stem


def _hex(mark: str) -> str:
    return bytes(ord(sign) - FIRST_SIGN for sign in mark).hex()


def _mark(place: Path) -> str:
    with contextlib.suppress(ValueError):
        return "".join(chr(FIRST_SIGN + number) for number in bytes.fromhex(place.stem.rpartition(".")[2]))
    return ""


def _digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()
