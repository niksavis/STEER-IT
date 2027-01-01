import re
from collections.abc import Callable
from functools import partial

from steer_it import settled
from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import Answer, ends_with_a_question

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
    if session.group not in MAY_STAND or session.fault or (session.group is Group.WAITING and session.question):
        return ""
    said = _said(session, told)
    if not said or settled.has(session.tool, session.id, asked_at(session), said) or _is_a_task(session, told, said):
        return ""
    return said


def questions(session: Session, told: dict) -> tuple[str, ...]:
    if is_trial(session) or not (said := in_text(session, told)):
        return ()
    return tuple(map(visible, session.answer.each)) if session.answer and session.answer.each else (said,)


def is_told(session: Session, told: dict) -> bool:
    return bool(_said(session, told))


def asked_at(session: Session) -> float | None:
    return session.since if session.question_at is None else session.question_at


def _said(session: Session, told: dict) -> str:
    if session.answer:
        return visible(session.answer.line).strip()
    if session.question or (session.question_read and session.text):
        return visible(session.question).strip()
    if session.group is not Group.IDLE or waits(session, told):
        return ""
    now = told.get("now")
    said = visible(session.text or (now if isinstance(now, str) else "")).strip()
    return said if ends_with_a_question(said) else ""


def _is_a_task(session: Session, told: dict, said: str) -> bool:
    at, reported = asked_at(session) or 0, told.get("question")
    texts = [text for text, until in told.get(TASKS, ()) if until is None or until > at]
    given = [_words(MORE.sub("", text)) for text in (*texts, *([reported] if isinstance(reported, str) else []))]
    each = (session.answer.each if session.answer else ()) or (MORE.sub("", said),)
    return bool(given) and all(any(_same(_words(NUMBER.sub("", one)), text) for text in given) for one in each)


def _words(text: str) -> str:
    return " ".join(NO_WORD.sub(" ", text.casefold()).split())


def _same(asked: str, task: str) -> bool:
    return bool(asked) and (asked == task or (asked.count(" ") + 1 >= ENOUGH_WORDS and f" {asked} " in f" {task} "))


def whole(session: Session, told: dict) -> Answer | None:
    if not in_text(session, told):
        return None
    return session.answer or (Answer(session.question, question=session.question) if session.question else None)


def settle(session: Session, told: dict) -> Callable[[], bool] | None:
    asked = session.tool, session.id, asked_at(session), in_text(session, told)
    return partial(settled.back, *asked) if asked[3] and settled.settle(*asked) else None


def word(session: Session, told: dict) -> str | None:
    if is_trial(session):
        return None
    return ASKS_YOU if waits(session, told) else MAY_ASK if in_text(session, told) else None
