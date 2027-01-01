import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from difflib import SequenceMatcher

from steer_it import settled
from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import Answer, ends_with_a_question, together

ASKS_YOU, MAY_ASK = "asks you", "may ask"
HAS_TASK, TASKS = "has_task", "task_texts"
MAY_STAND = (Group.IDLE, Group.WORKING, Group.WAITING)
ENOUGH_WORDS, MOST_SENTENCES, MOST_WORDS = 4, 12, 0.8
ASKING = ("?", "？")
SENTENCE = re.compile(r"(?<=[.!?？])\s+")
HIDDEN, DASHES = "***", "-–—"
OPENS, CLOSES = "*`\"'“”„‘’«»([", "*`\"'“”‘’«»)],;:.!?？…"
NUMBER = re.compile(r"^\W*(?:q|question\s)?(\d{1,2})[.):]\s*", re.IGNORECASE)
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
    return _only(answer, [one for one in answer.each or (answer.line,) if not any(is_same(one, task) for task in given)])


def newest_wording(every: Sequence[settled.Part]) -> list[settled.Part]:
    found, newer = [], []
    for answer, at in reversed(every):
        lines = answer.each or (answer.line,)
        if left := _only(answer, [one for one in lines if not any(_asked_again(one, later) for later in newer)]):
            found.insert(0, (left, at))
        newer.extend(lines)
    return found


def _only(answer: Answer, left: list[str]) -> Answer | None:
    if len(left) == len(answer.each or (answer.line,)):
        return answer
    return replace(answer, line=" ".join(left), question="\n".join(left), each=tuple(left)) if left else None


def _asked_again(older: str, newer: str) -> bool:
    before, after = _asked(older).split(), _asked(newer).split()
    if before == after:
        return bool(before)
    numbers = [NUMBER.match(visible(one)) for one in (older, newer)]
    if min(len(before), len(after)) < ENOUGH_WORDS or not all(numbers) or len({int(number[1]) for number in numbers if number}) > 1:
        return False
    changes = [change for change in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if change[0] != "equal"]
    gone = [word for _, start, end, _, _ in changes for word in before[start:end]]
    return all(kind != "replace" for kind, *_ in changes) and all(map(str.isalpha, gone)) and len(before) - len(gone) >= MOST_WORDS * min(len(before), len(after))


def _asked(line: str) -> str:
    return _plain(NUMBER.sub("", visible(line)))


def is_same(asked: str, task: str) -> bool:
    said = NUMBER.sub("", visible(asked)).strip()
    wanted, parts = _plain(said), SENTENCE.split(visible(task).strip())
    words = sum(any(map(str.isalnum, word)) for word in wanted.split())
    if not words or wanted == _plain(task):
        return words > 0
    if words < ENOUGH_WORDS or len(parts) > MOST_SENTENCES or not any(sign in said[-3:] for sign in ASKING):
        return False
    return any(_plain(" ".join(parts[start:end])) == wanted for end in range(1, len(parts) + 1) for start in range(end))


def _plain(text: str) -> str:
    return " ".join(filter(None, map(_bare, text.casefold().split())))


def _bare(word: str) -> str:
    return HIDDEN if HIDDEN in word and not word.replace("*", "").strip(OPENS + CLOSES) else word.strip(DASHES) and word.lstrip(OPENS).rstrip(CLOSES)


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
