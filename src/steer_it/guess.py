import re
from collections.abc import Iterable
from dataclasses import replace

from steer_it import settled
from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import Answer, ends_with_a_question, together

ASKS_YOU, MAY_ASK = "asks you", "may ask"
HAS_TASK, TASKS = "has_task", "task_texts"
MAY_STAND = (Group.IDLE, Group.WORKING, Group.WAITING)
ENOUGH_WORDS = 4
NO_WORD = re.compile(r"[\W_]+")
NUMBER = re.compile(r"^\W*(?:q|question\s)?\d{1,2}[.):]\s*", re.IGNORECASE)
MORE = re.compile(r" \(\+\d+ more\)$")


def waits(session: Session, told: dict) -> bool:
    return session.group is Group.WAITING or (can_ask(session, told) and bool(told.get("question")))


def can_ask(session: Session, told: dict) -> bool:
    unanswered = session.group is Group.WORKING and bool(session.question)
    return session.group is Group.IDLE or unanswered or (bool(told.get("open")) and session.group is not Group.STOPPED)


def in_text(session: Session, told: dict) -> str:
    found = together(standing(session, told))
    return visible(found.line).strip() if found else ""


def standing(session: Session, told: dict) -> list[settled.Part]:
    if session.group not in MAY_STAND or session.fault or (session.group is Group.WAITING and session.question):
        return []
    every = settled.left(session.tool, session.id, _parts(session, told))
    return [(asked, at) for answer, at in every if (asked := _without_tasks(answer, at, told)) is not None]


def questions(session: Session, told: dict) -> tuple[str, ...]:
    found = None if is_trial(session) else together(standing(session, told))
    return tuple(visible(one).strip() for one in found.each or (found.line,)) if found else ()


def is_told(session: Session, told: dict) -> bool:
    return bool(settled.left(session.tool, session.id, _parts(session, told)))


def asked_at(session: Session, told: dict) -> float | None:
    every = standing(session, told)
    return every[-1][1] if every else None


def _parts(session: Session, told: dict) -> tuple[settled.Part, ...]:
    at = session.since if session.question_at is None else session.question_at
    if session.answer:
        return session.answer.parts or ((session.answer, at),)
    said = _said(session, told)
    return ((Answer(said, question=session.question), at),) if said else ()


def _said(session: Session, told: dict) -> str:
    if session.question or (session.question_read and session.text):
        return visible(session.question).strip()
    if session.group is not Group.IDLE or waits(session, told):
        return ""
    now = told.get("now")
    said = visible(session.text or (now if isinstance(now, str) else "")).strip()
    return said if ends_with_a_question(said) else ""


def _without_tasks(answer: Answer, at: float | None, told: dict) -> Answer | None:
    reported = told.get("question")
    texts = [text for text, until in told.get(TASKS, ()) if until is None or until > (at or 0)]
    return without(answer, [MORE.sub("", text) for text in (*texts, *([reported] if isinstance(reported, str) else []))])


def without(answer: Answer, tasks: Iterable[str]) -> Answer | None:
    given = [*tasks]
    every = answer.each or (answer.line,)
    left = tuple(one for one in every if not any(is_same(one, task) for task in given))
    if len(left) == len(every):
        return answer
    return replace(answer, line=" ".join(left), question="\n".join(left), each=left) if left else None


def is_same(asked: str, task: str) -> bool:
    return _same(_words(NUMBER.sub("", visible(asked))), _words(task))


def _words(text: str) -> str:
    return " ".join(NO_WORD.sub(" ", text.casefold()).split())


def _same(asked: str, task: str) -> bool:
    return bool(asked) and (asked == task or (asked.count(" ") + 1 >= ENOUGH_WORDS and f" {asked} " in f" {task} "))


def whole(session: Session, told: dict) -> Answer | None:
    found = together(standing(session, told))
    return found if found and (session.answer or found.question) else None


def settle(session: Session, told: dict) -> bool:
    every = standing(session, told)
    return bool(every) and settled.settle(*_marked(session, every[-1]))


def taken_away(session: Session, told: dict) -> list[settled.Part]:
    return [one for one in _parts(session, told) if settled.taken_away(*_marked(session, one))]


def bring_back(session: Session, told: dict) -> bool:
    return all([settled.back(*_marked(session, one)) for one in taken_away(session, told)])


def _marked(session: Session, asked: settled.Part) -> tuple[str, str, float | None, str]:
    answer, at = asked
    return session.tool, session.id, at, visible(answer.line).strip()


def word(session: Session, told: dict) -> str | None:
    if is_trial(session):
        return None
    return ASKS_YOU if waits(session, told) else MAY_ASK if in_text(session, told) else None
