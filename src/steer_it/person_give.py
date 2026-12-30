import contextlib
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

from steer_it import goal_yes, person_box, seen
from steer_it.person_answer import CHOSEN, FITS, WORDS, Answer, is_read, now
from steer_it.person_box import GIVEN, Task
from steer_it.session import SourceError

LONGEST_WORDS = 2_000
KEPT_FOR = timedelta(days=30)
ONLY_A_PERSON = "only a person answers a task, in the cockpit"
IS_READ_NOW = "the session reads its answers at this moment. Try again"
CHANGED = "the session changed or closed this task. Look at it again"


def give(task: Task, how: str, option: int | None = None, text: str = "") -> Answer:
    _only_a_person()
    answer = _fitting(task, how, option, text)
    with _held(task) as folder:
        found = next((one for one in person_box.tasks(task.key) if one.number == task.number), None)
        if found is None or not found.is_open or found.digest != task.digest:
            raise SourceError(CHANGED)
        _forget(task.key)
        if not person_box.write(folder / task.file, {"v": seen.FORMAT, "how": answer.how, "option": answer.option, "text": answer.text, "at": answer.at}, once=True):
            raise SourceError(CHANGED)
    return answer


def take_back(task: Task) -> None:
    _only_a_person()
    with _held(task) as folder:
        if is_read(task):
            raise SourceError("the session read this answer already, so it cannot be taken back")
        try:
            (folder / task.file).unlink()
        except FileNotFoundError:
            raise SourceError("this task has no answer that can be taken back") from None
        person_box.flush(folder)


def _only_a_person() -> None:
    if goal_yes.in_agent():
        raise SourceError(ONLY_A_PERSON)


def _fitting(task: Task, how: str, option: int | None, text: str) -> Answer:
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
