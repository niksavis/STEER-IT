import contextlib
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from steer_it import goal_yes, own_proof, person_answer, person_box, seen
from steer_it.person_answer import CHOSEN, FITS, WORDS, Answer, is_read, now
from steer_it.person_box import GIVEN, READ, Task
from steer_it.session import SourceError

LONGEST_WORDS = 2_000
KEPT_FOR = timedelta(days=30)
ONLY_A_PERSON = "only a person answers a task, in the cockpit"
IS_READ_NOW = "the session reads its answers at this moment. Try again"
IS_OUT = "the session has this answer already, so it cannot be taken back"
IS_WRITTEN = "STEER-IT wrote this answer into the input line of the session already, so it cannot be taken back"
ANOTHER = "this task has another answer now. Look at it again"
CHANGED = "the session changed or closed this task. Look at it again"


def give(task: Task, how: str, option: int | None = None, text: str = "", own: tuple[int, int] | None = None, ran: bool = False) -> Answer:
    only_a_person()
    answer = replace(fitting(task, how, option, text), own=own, ran=ran)
    with _held(task) as folder:
        found = next((one for one in person_box.tasks(task.key) if one.number == task.number), None)
        if found is None or not found.is_open or found.digest != task.digest:
            raise SourceError(CHANGED)
        _forget(task.key)
        if not person_box.write(folder / task.file, person_answer.raw(answer), once=True):
            raise SourceError(CHANGED)
    return answer


def take_back(task: Task, answer: Answer) -> None:
    only_a_person()
    with _held(task) as folder:
        if (there := person_answer.of(task)) and there != answer:
            raise SourceError(ANOTHER)
        if is_read(task):
            raise SourceError(IS_WRITTEN if person_answer.step(task)[0] in (person_answer.OWN_SENDS, person_answer.OWN_LEFT) else IS_OUT if person_answer.step(task)[0] else "the session read this answer already, so it cannot be taken back")
        try:
            (folder / task.file).unlink()
        except FileNotFoundError:
            raise SourceError("this task has no answer that can be taken back") from None
        person_box.flush(folder)


def begin_own(task: Task, answer: Answer, mark: str, prompt: str) -> None:
    only_a_person()
    with _held(task):
        found = next((one for one in person_box.tasks(task.key) if one.number == task.number), None)
        if found is None or found.digest != task.digest or person_answer.of(task) != answer or is_read(task):
            raise SourceError(CHANGED)
        own_proof.begins(task, answer, mark, prompt)
        if not person_answer.put_step(task, person_answer.OWN_SENDS):
            raise SourceError(CHANGED)


def takes_over(task: Task, answer: Answer, own: tuple[int, int] | None) -> Answer:
    only_a_person()
    with _held(task):
        step = person_answer.step(task)[0]
        if person_answer.of(task) != answer or (is_read(task) and step != person_answer.OWN_SENDS):
            raise SourceError(CHANGED)
        mine = replace(answer, own=own, ran=True)
        person_answer.put(task, mine)
        return mine


def comes_back(task: Task, answer: Answer) -> None:
    only_a_person()
    with _held(task) as folder:
        found = next((one for one in person_box.tasks(task.key) if one.number == task.number), None)
        if found is None or found.closed or person_answer.of(task) != answer or (is_read(task) and person_answer.step(task)[0] not in (person_answer.OWN_SENDS, person_answer.OWN_LEFT)):
            raise SourceError(CHANGED)
        _read_at(task).unlink(missing_ok=True)
        (folder / task.file).unlink(missing_ok=True)
        person_box.flush(folder)


def leaves(task: Task, answer: Answer) -> None:
    with person_box.locked(), person_box.hold(task.key):
        if person_answer.of(task) == answer and person_answer.step(task)[0] == person_answer.OWN_SENDS:
            person_answer.put_step(task, person_answer.OWN_LEFT, now())


def not_begun(task: Task, mark: str) -> None:
    with person_box.locked(), person_box.hold(task.key):
        _read_at(task).unlink(missing_ok=True)
        own_proof.not_begun(task, mark)


def own_step(task: Task, answer: Answer, step: str, since: float) -> None:
    with person_box.locked(), person_box.hold(task.key):
        if person_answer.of(task) != answer:
            raise SourceError(CHANGED)
        person_answer.put_step(task, step, since)


def _read_at(task: Task) -> Path:
    return person_box.root() / task.key / READ / task.file


def only_a_person() -> None:
    if goal_yes.in_agent():
        raise SourceError(ONLY_A_PERSON)


def fitting(task: Task, how: str, option: int | None, text: str) -> Answer:
    if how not in FITS[task.kind]:
        raise SourceError(f"a task of the kind {task.kind} takes no answer of the kind {how}")
    if how == CHOSEN:
        if option is None or not 1 <= option <= len(task.options):
            raise SourceError(f"this task has the options 1 to {len(task.options)}")
        return Answer(how, now(), option, task.options[option - 1])
    if how != WORDS:
        return Answer(how, now())
    said = seen.clean(text, LONGEST_WORDS + 1)
    if not said or len(said) > LONGEST_WORDS:
        raise SourceError(f"an answer needs 1 to {LONGEST_WORDS} characters")
    if not person_box.is_plain(said):
        raise SourceError("this answer looks like it holds a secret, and the session would read it. Write where the secret is, not the secret")
    return Answer(how, now(), text=said)


@contextlib.contextmanager
def _held(task: Task) -> Iterator[Path]:
    with person_box.locked(), person_box.hold(task.key, waits=False) as is_held:
        if not is_held:
            raise SourceError(IS_READ_NOW)
        yield person_box.root() / task.key / GIVEN


def _forget(name: str) -> None:
    kept = {task.file for task in person_box.tasks(name)}
    for place in (person_box.root() / name / GIVEN).iterdir():
        with contextlib.suppress(OSError):
            if place.name not in kept and now() - place.stat().st_mtime > KEPT_FOR.total_seconds():
                place.unlink()
