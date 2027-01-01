import contextlib
import hashlib
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import bring, own_prompt, person_answer, person_box, seen
from steer_it.person_answer import OWN_CHANGED, OWN_GIVEN, OWN_LEFT, OWN_SENDS, Answer
from steer_it.person_box import READ, Task

WHOLE, CHANGED, PART = "whole", "changed", "part"
REPORTS = (WHOLE, CHANGED, PART)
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
    entered: bool = False

    @property
    def mark(self) -> str:
        return _mark(self.place)


def begins(task: Task, answer: Answer, mark: str, prompt: str) -> None:
    before = sorted(_of(task), key=lambda sent: sent.answer.at)
    for sent in before[: max(0, len(before) - MOST + 1)]:
        sent.place.unlink(missing_ok=True)
    _write(Sent(_folder(task.key) / f"{_stem(task)}.{_hex(mark)}{ENDS}", _digest(prompt), answer))


def not_begun(task: Task, mark: str) -> None:
    (_folder(task.key) / f"{_stem(task)}.{_hex(mark)}{ENDS}").unlink(missing_ok=True)


def said(task: Task, answer: Answer) -> tuple[str, float]:
    return next(((sent.said, sent.at) for sent in _of(task) if sent.answer.is_same(answer)), ("", 0.0))


def sent_of(task: Task, answer: Answer) -> Sent | None:
    return next((sent for sent in _of(task) if sent.answer.is_same(answer)), None)


def enters(task: Task, answer: Answer, entered: bool) -> None:
    if sent := sent_of(task, answer):
        _write(replace(sent, entered=entered))


def is_same(sent: Sent, prompt: str) -> bool:
    return bool(prompt) and sent.digest == _digest(prompt)


def is_left(name: str, line: str) -> bool:
    drawn = own_prompt.shown(line)
    return any(_left(task, sent, drawn) for task in person_box.tasks(name) for sent in _of(task) if sent.mark and drawn.startswith(sent.mark))


def _left(task: Task, sent: Sent, drawn: str) -> bool:
    is_being_sent = person_answer.step(task)[0] == OWN_SENDS and sent.answer.is_same(person_answer.of(task))
    prompt = own_prompt.of(task, sent.answer, sent.mark)
    return not is_being_sent and is_same(sent, prompt) and own_prompt.shown(prompt).startswith(drawn)


def unheard(task: Task) -> list[Sent]:
    return [sent for sent in _of(task) if not sent.said]


def heard(name: str, text: str, at: float | None = None) -> None:
    if not name or text.lstrip().startswith(bring.NOT_THE_PERSON):
        return
    found = [place for place in _places(name) if (mark := _mark(place)) and mark in text]
    if not found:
        return
    with person_box.locked(), person_box.hold(name):
        for task in person_box.tasks(name):
            for sent in _of(task, found):
                _hears(task, sent, WHOLE if _digest(text) == sent.digest else CHANGED if text.count(sent.mark) > 1 else PART, time.time() if at is None else at)


def has_mark(text: str) -> bool:
    return any(FIRST_SIGN < ord(sign) < FIRST_SIGN + 0x100 for sign in text)


def _hears(task: Task, sent: Sent, said: str, at: float) -> None:
    if not task.closed and sent.answer.is_same(person_answer.of(task)):
        _counts(task, sent.answer, said, at)
    _write(replace(sent, said=said, at=at))


def _counts(task: Task, answer: Answer, said: str, at: float) -> None:
    person_answer.put_step(task, {WHOLE: OWN_GIVEN, CHANGED: OWN_CHANGED, PART: OWN_LEFT}[said], at)
    if said == WHOLE:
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
    is_heard = said in REPORTS and isinstance(at, int | float) and 0 <= at < person_answer.LAST_TIME
    return Sent(place, digest, answer, *((str(said), float(at)) if is_heard else ("", 0.0)), found.get("entered") is True)


def _write(sent: Sent) -> None:
    person_box.write(sent.place, {**person_answer.raw(sent.answer), "v": seen.FORMAT, "digest": sent.digest, "said": sent.said, "said_at": sent.at, "entered": sent.entered})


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
