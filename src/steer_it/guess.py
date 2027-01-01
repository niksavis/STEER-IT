import re
from collections.abc import Iterable, Sequence
from dataclasses import replace

from steer_it import settled
from steer_it.session import Group, Session, is_trial, visible
from steer_it.transcript import MOST_SHOWN, Answer, ends_with_a_question, request_in, together

ASKS_YOU, MAY_ASK = "asks you", "may ask"
HAS_TASK, TASKS = "has_task", "task_texts"
MAY_STAND = (Group.IDLE, Group.WORKING, Group.WAITING)
ENOUGH_WORDS, MOST_SENTENCES = 4, 12
ASKING = ("?", "？")
NAMES_ONE = re.compile(r"\d")
SENTENCE = re.compile(r"(?<=[.!?？])\s+")
HIDDEN, DASHES = "***", "-–—"
OPENS, CLOSES = "*`\"'“”„‘’«»([", "*`\"'“”‘’«»)],;:.!?？…"
NUMBER = re.compile(r"^\W*(?:q|question\s)?\d{1,2}[.):]\s*", re.IGNORECASE)
CHOICE = re.compile(r"^[\s>]*(?:[*+-]\s+)?\(?[A-H][.):]\s")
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
    return said if ends_with_a_question(said) else request_in(said)


def _without_tasks(answer: Answer, at: float | None, told: dict) -> Answer | None:
    reported = told.get("question")
    texts = [text for text, until in told.get(TASKS, ()) if until is None or until > (at or 0)]
    return without(answer, [MORE.sub("", text) for text in (*texts, *([reported] if isinstance(reported, str) else []))])


def without(answer: Answer, tasks: Iterable[str]) -> Answer | None:
    given = [*tasks]
    every = answer.each or (answer.line,)
    behind = answer.behind if len(answer.behind) == len(every) else ("",) * len(every)
    below = () if answer.each else answer.after
    under = answer.under if len(answer.under) == len(every) else ((),) * len(every)
    whole_question = answer.question if answer.question and not answer.each and not answer.parts else ""
    left = []
    for one, rest, lines in zip(every, behind, under, strict=True):
        ways = [(one, rest, below)]
        if whole_question:
            ways.append((whole_question, rest, below))
        if lines and _may_drop(lines) and sum(_bare_question(one) == _bare_question(other) for other in every) == 1:
            ways.append((one, rest.removesuffix(" ".join(lines)).strip(), lines))
        if not any(is_same(asked, task, said, more, not answer.each) for asked, said, more in ways for task in given):
            left.append((one, rest, lines))
    if len(left) == len(every):
        return answer
    each, line = tuple(one for one, *_ in left), " ".join(one for one, *_ in left)
    question = "\n".join(f"{one} {rest}".strip() for one, rest, _ in left)
    return replace(answer, line=line, question=question if len(question) <= MOST_SHOWN else "\n".join(each), each=each, behind=tuple(rest for _, rest, _ in left), under=tuple(lines for *_, lines in left)) if left else None


def _may_drop(lines: Sequence[str]) -> bool:
    return all(CHOICE.match(line) or not NAMES_ONE.search(line) for line in lines)


def _bare_question(asked: str) -> str:
    return _plain(NUMBER.sub("", visible(asked)))


def is_same(asked: str, task: str, behind: str = "", below: Sequence[str] = (), alone: bool = False) -> bool:
    said = NUMBER.sub("", visible(asked)).strip()
    wanted, rest, parts = _plain(said), _plain(visible(behind)), SENTENCE.split(visible(task).strip())
    words = sum(any(map(str.isalnum, word)) for word in wanted.split())
    if not words or f"{wanted} {rest}".strip() == _plain(task):
        return words > 0
    if words < ENOUGH_WORDS or len(parts) > MOST_SENTENCES or not any(sign in said[-3:] for sign in ASKING):
        return False
    return any(_plain(" ".join(parts[start:end])) == wanted and _goes_on(" ".join(parts[end:]), rest, below, alone) for end in range(1, len(parts) + 1) for start in range(end))


def _goes_on(said: str, rest: str, below: Sequence[str], alone: bool) -> bool:
    if any(_plain(said) == _plain(visible(" ".join(below[:most]))) for most in range(1, len(below) + 1)):
        return True
    if alone and rest and not said:
        return not NAMES_ONE.search(rest)
    return _plain(said) == rest if rest else not NAMES_ONE.search(said)


def _plain(text: str) -> str:
    return " ".join(filter(None, map(_bare, text.replace("`", "").casefold().split())))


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
