import contextlib
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from steer_it import person_box, seen
from steer_it.person_box import ANSWER, DECIDE, DO, GIVEN, LONGEST, READ, Task
from steer_it.session import SourceError

CHOSEN, WORDS, DONE, REMOVED = "chosen", "words", "done", "removed"
FITS = {DO: (DONE, WORDS, REMOVED), ANSWER: (WORDS, REMOVED), DECIDE: (CHOSEN, WORDS, REMOVED)}
ANSWERED = "answered"
CAN_TAKE_BACK = 5.0
WAITS_FOR = timedelta(minutes=60)
LOOKS = 1.0
LAST_TIME = 1e11
OWN_SENDS, OWN_LEFT, OWN_CHANGED, OWN_GIVEN, OWN_WORKS, OWN_TOLD = "sends", "left", "changed", "given", "works", "told"
OWN_STEPS = (OWN_SENDS, OWN_LEFT, OWN_CHANGED, OWN_GIVEN, OWN_WORKS, OWN_TOLD)
OWN_OPEN = (OWN_SENDS, OWN_LEFT, OWN_CHANGED)
OWN_TOOL = "claude-"
SURE = "sure"
COMES = "The person answered your task {number} in STEER-IT. STEER-IT writes the answer into the input line of this session when the session rests, and sends it as an own message of the person. End your turn now. Do not wait for it with a command, and do not act before that message is here."
CAME = "The answer of the person to your task {number} came to this session as an own message of the person at {at}."
TOLD = "At {at} the person said that the answer to your task {number} came to this session as an own message. STEER-IT has no proof of it. If you see no such message, ask again with steer ask --question."
UNSURE = "STEER-IT wrote the answer of the person to your task {number} into the input line of this session at {at}, and sends it as an own message of the person. STEER-IT has no proof yet that it came. If you have that message, run steer ask --close {number} --note TEXT. If you do not have it, end your turn. When the message does not come, steer ask --list gives you the answer."
OTHER_WORDS = "The person changed the answer to your task {number} and sent it with other words at {at}. That message of the person counts. When you acted on it, run steer ask --close {number} --note TEXT."
CAN_COME = "STEER-IT wrote the answer of the person to your task {number} into the input line of this session, and it can still arrive. So this task cannot change now. When you have the answer, act on it, then run steer ask --close {number} --note TEXT. For another question, run steer ask --question."
READ_FIRST = "the person answered task {number} already. Read the answer first: steer ask --wait"
TELLS_FOR = 600.0
TELLS_UNSENT_FOR = 86_400.0
NOTICE = "This is a notice of STEER-IT and no message of another session. The person answered a task of this session. The answer is not in this notice. To read it, run exactly this command: {command}"


@dataclass(frozen=True)
class Answer:
    how: str
    at: float
    option: int | None = None
    text: str = ""
    own: tuple[int, int] | None = None
    ran: bool = False

    def is_ready(self) -> bool:
        return self.ready_in() <= 0

    def is_same(self, other: "Answer | None") -> bool:
        return other is not None and replace(self, own=None, ran=False) == replace(other, own=None, ran=False)

    def ready_in(self) -> float:
        since = now() - self.at
        return CAN_TAKE_BACK - since if 0 <= since < CAN_TAKE_BACK else 0.0


def unread(name: str) -> list[tuple[Task, Answer]]:
    return [(task, answer) for task, answer in _not_read(name) if not answer.own or is_read(task)]


def coming(name: str) -> list[tuple[Task, Answer]]:
    return [(task, answer) for task, answer in _not_read(name) if answer.own and not is_read(task)]


def _not_read(name: str) -> list[tuple[Task, Answer]]:
    return [(task, answer) for task in person_box.tasks(name) if task.answered and (not is_read(task) or step(task)[0] == OWN_LEFT) and (answer := of(task))]


def step(task: Task) -> tuple[str, float]:
    found = person_box.read(person_box.root() / task.key / READ / task.file)
    own, at = found.get("own"), found.get("since")
    return (str(own), float(at)) if own in OWN_STEPS and isinstance(at, int | float) and 0 <= at < LAST_TIME else ("", 0.0)


def came(name: str) -> list[str]:
    told = []
    for task in person_box.tasks(name):
        own, at = step(task) if task.answered else ("", 0.0)
        if own not in ("", OWN_LEFT) and 0 <= now() - at < (TELLS_UNSENT_FOR if own in OWN_OPEN else TELLS_FOR):
            told.append({OWN_SENDS: UNSURE, OWN_CHANGED: OTHER_WORDS, OWN_TOLD: TOLD}.get(own, CAME).format(number=task.number, at=f"{datetime.fromtimestamp(at):%H:%M}"))
    return told


def of(task: Task) -> Answer | None:
    return fits(task, person_box.read(person_box.root() / task.key / GIVEN / task.file))


def earlier(key: str, number: int) -> list[tuple[str, str]]:
    found = []
    for place in (person_box.root() / key / GIVEN).glob(f"{number}-*.json"):
        said = person_box.read(place)
        how, text, at = (said.get(field) for field in ("how", "text", "at"))
        if how in (CHOSEN, WORDS, DONE, REMOVED) and isinstance(text, str) and isinstance(at, int | float) and 0 <= at < LAST_TIME:
            found.append((at, place.name, text if how == WORDS else ""))
    return [(name, text) for _, name, text in sorted(found)]


def fits(task: Task, found: dict) -> Answer | None:
    how, option, text, at = (found.get(name) for name in ("how", "option", "text", "at"))
    if how not in FITS[task.kind] or not isinstance(at, int | float) or not 0 <= at < LAST_TIME or not isinstance(text, str):
        return None
    if (how == CHOSEN) != (type(option) is int and 1 <= option <= len(task.options)):
        return None
    return Answer(str(how), float(at), option if how == CHOSEN else None, text, _own(task, found.get("own")), found.get("ran") is True)


def raw(answer: Answer) -> dict[str, object]:
    return {"v": seen.FORMAT, "how": answer.how, "option": answer.option, "text": answer.text, "at": answer.at, **({"own": list(answer.own)} if answer.own else {}), **({"ran": True} if answer.ran else {})}


def put(task: Task, answer: Answer) -> None:
    person_box.write(person_box.root() / task.key / GIVEN / task.file, raw(answer))


def put_step(task: Task, step: str, since: float | None = None) -> bool:
    return person_box.write(person_box.root() / task.key / READ / task.file, {"v": seen.FORMAT, "at": person_box.stamp_now(), "own": step, "since": now() if since is None else since}, once=since is None)


def _own(task: Task, found: object) -> tuple[int, int] | None:
    match found:
        case [int(pid), int(began)] if task.key.startswith(OWN_TOOL):
            return pid, began
    return None


@contextlib.contextmanager
def reading(name: str) -> Iterator[list[Task]]:
    if not (person_box.root() / name / READ).is_dir():
        yield []
        return
    with person_box.hold(name):
        found = [told(task, answer) for task, answer in unread(name) if answer.is_ready()]
        yield found
        for task in found:
            _shut(task, name.startswith(OWN_TOOL) or dict(task.closed)["answer"] == DONE)


def close_done(task: Task, note: str) -> Task | None:
    with person_box.hold(task.key):
        answer = of(task)
        if answer is None or answer.how != DONE or not answer.is_ready() or is_read(task):
            return None
        said = dict(told(task, answer).closed) | {"how": person_box.CLOSED, "note": note}
        return _shut(replace(task, closed=tuple(said.items())), True)


def receipt(task: Task, note: str) -> Task | None:
    with person_box.hold(task.key):
        answer, own = of(task), step(task)[0]
        if answer is None or not (own in OWN_OPEN or is_unproven(task)):
            return None
        if own:
            put_step(task, OWN_GIVEN, now())
        else:
            place = person_box.root() / task.key / READ / task.file
            person_box.write(place, {**person_box.read(place), SURE: True})
        said = dict(told(task, answer).closed) | {"how": person_box.CLOSED, "note": note}
        return person_box.save(replace(task, closed=tuple((field, value[:LONGEST]) for field, value in said.items())))


def is_to_read(task: Task, answer: Answer) -> bool:
    return answer.is_ready() and (step(task)[0] == OWN_LEFT or (not answer.own and not is_read(task)))


def unconfirmed(name: str) -> list[tuple[Task, Answer]]:
    return [(task, answer) for task in person_box.tasks(name) if (answer := of(task)) and not is_confirmed(task)]


def is_confirmed(task: Task) -> bool:
    own = step(task)[0]
    if own:
        return own not in (OWN_SENDS, OWN_LEFT)
    return is_read(task) and not is_unproven(task)


def _shut(task: Task, is_sure: bool) -> Task:
    person_box.write(person_box.root() / task.key / READ / task.file, {"v": seen.FORMAT, "at": person_box.stamp_now(), **({} if is_sure else {SURE: False})}, once=not step(task)[0])
    return person_box.save(replace(task, closed=tuple((field, value[:LONGEST]) for field, value in task.closed)))


def wait(name: str) -> bool:
    ends = time.monotonic() + WAITS_FOR.total_seconds()
    while time.monotonic() < ends:
        found = unread(name)
        if any(answer.is_ready() for _, answer in found):
            return True
        if own := coming(name):
            if any(answer.is_ready() for _, answer in own):
                return True
            time.sleep(LOOKS)
            continue
        if not found and not any(task.is_open for task in person_box.tasks(name)):
            return True
        time.sleep(LOOKS)
    return False


def notice(tool: str, conversation: str) -> list[str]:
    with contextlib.suppress(SourceError, OSError):
        if (name := person_box.of(tool, conversation)) and unread(name):
            return [NOTICE.format(command="steer ask --wait")]
    return []


def is_read(task: Task) -> bool:
    return os.path.lexists(person_box.root() / task.key / READ / task.file)


def is_unproven(task: Task) -> bool:
    return person_box.read(person_box.root() / task.key / READ / task.file).get(SURE) is False


def holds(task: Task) -> str:
    answer, own = of(task), step(task)[0]
    if answer is None or (is_read(task) and own not in OWN_OPEN):
        return ""
    return (READ_FIRST if own == OWN_LEFT else CAN_COME if own else COMES if answer.own else READ_FIRST).format(number=task.number)


def told(task: Task, answer: Answer) -> Task:
    said = {"how": ANSWERED, "answer": answer.how, "option": str(answer.option or ""), "text": answer.text, "at": datetime.fromtimestamp(answer.at, UTC).isoformat(timespec="seconds")}
    return replace(task, closed=tuple(said.items()))


def now() -> float:
    return seen.now().timestamp()
