import re
from collections.abc import Iterable
from dataclasses import replace

from steer_it import settled
from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import Answer, ends_with_a_question, together

ASKS_YOU, MAY_ASK = "asks you", "may ask"
HAS_TASK, TASKS = "has_task", "task_texts"
MAY_STAND = (Group.IDLE, Group.WORKING, Group.WAITING)
ENOUGH_WORDS, MOST_SENTENCES = 4, 12
ASKING = ("?", "？")
NO_WORD = re.compile(r"[\W_]+")
NUMBER = re.compile(r"^\W*(?:q|question\s)?\d{1,2}[.):]\s*", re.IGNORECASE)
MORE = re.compile(r" \(\+\d+ more\)$")
SENTENCE = re.compile(r"(?<=[.!?？])\s+")
TELLS = re.compile(r"(?:the|this|these|that|it|i|we|all|both|everything|there)\b", re.IGNORECASE)
MAY_WANT = re.compile(
    r"\b(?:you|your|yours|us|please|tell|say|name|names|choose|choice|pick|select|give|send|show|let|ask|asks|asking|answer|reply|confirm|approve|approval|permission|decide|decision|"
    r"question|questions|which|what|who|whom|whose|where|when|why|how|whether|if|or|need|needs|needed|want|wants|wait|waits|waiting|wonder|know|prefer|depends|input|"
    r"can|could|would|should|may|might|must|open|unclear|unknown|unsure|missing|still|left|remains|until|unless|without|no|not|t)\b",
    re.IGNORECASE,
)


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
    return _only(answer, [one for one in answer.each or (answer.line,) if not any(is_same(one, task) for task in given)])


def _only(answer: Answer, left: list[str]) -> Answer | None:
    if len(left) == len(answer.each or (answer.line,)):
        return answer
    return replace(answer, line=" ".join(left), question="\n".join(left), each=tuple(left)) if left else None


def is_same(asked: str, task: str) -> bool:
    return _same(_words(NUMBER.sub("", visible(asked))), _words(task))


def answered(answer: Answer, task: str) -> Answer | None:
    left = without(answer, [task])
    if left is None or any(sign in line for line in left.before for sign in ASKING) or not all(map(_only_tells, left.after)):
        return left
    if not left.each:
        return None if holds(left.question or left.line, task) else left
    if _words(left.question) != _words(" ".join(left.each)):
        return left
    return _only(left, [one for one in left.each if not holds(one, task)])


def holds(said: str, task: str) -> bool:
    parts, wanted = SENTENCE.split(NUMBER.sub("", visible(said)).strip()), _words(task)
    if wanted.count(" ") + 1 < ENOUGH_WORDS or len(parts) > MOST_SENTENCES:
        return False
    runs = [(start, end) for end in range(1, len(parts) + 1) if parts[end - 1].endswith(ASKING) for start in range(end)]
    return any(_words(" ".join(parts[start:end])) == wanted and all(map(_only_tells, parts[:start] + parts[end:])) for start, end in runs)


def _only_tells(said: str) -> bool:
    return not any(sign in said for sign in ASKING) and all(TELLS.match(one) and not MAY_WANT.search(one) for one in SENTENCE.split(said.strip()) if one)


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
