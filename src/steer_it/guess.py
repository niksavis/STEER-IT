from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import Answer, ends_with_a_question

ASKS_YOU, MAY_ASK = "asks you", "may ask"
LOOKED, HAS_TASK = "looked", "has_task"


def waits(session: Session, told: dict) -> bool:
    return session.group is Group.WAITING or (can_ask(session, told) and bool(told.get("question")))


def can_ask(session: Session, told: dict) -> bool:
    unanswered = session.group is Group.WORKING and bool(session.question)
    return session.group is Group.IDLE or unanswered or (bool(told.get("open")) and session.group is not Group.STOPPED)


def in_text(session: Session, told: dict) -> str:
    if session.group is not Group.IDLE or waits(session, told) or session.fault:
        return ""
    if session.question or (session.question_read and session.text):
        return visible(session.question).strip()
    now = told.get("now")
    said = visible(session.text or (now if isinstance(now, str) else "")).strip()
    return said if ends_with_a_question(said) else ""


def stands(session: Session, told: dict) -> str:
    return "" if told.get(HAS_TASK) else in_text(session, told)


def whole(session: Session, told: dict) -> Answer | None:
    if not stands(session, told):
        return None
    return session.answer or (Answer(session.question, question=session.question) if session.question else None)


def may_ask(session: Session, told: dict) -> str:
    return "" if told.get(LOOKED) else stands(session, told)


def word(session: Session, told: dict) -> str | None:
    if is_trial(session):
        return None
    return ASKS_YOU if waits(session, told) else MAY_ASK if may_ask(session, told) else None
