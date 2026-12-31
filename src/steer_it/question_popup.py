import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from steer_it import cockpit, consent, question_box, question_hook, question_reader
from steer_it.claude import INPUT
from steer_it.masking import masked
from steer_it.needs import visible
from steer_it.question_box import Question
from steer_it.scene import Choice
from steer_it.session import Group

PAGE = "session-question"
SEPARATORS = "\x1c\x1d\x1e\x1f"
OPEN, TASKS = "o", (cockpit.QUESTIONS_KEY, cockpit.FOR_YOU)
KEYS = tuple(map(str, range(1, question_box.MOST_OPTIONS + 1)))
OPENS = (OPEN, "open the session")
CLOSES = ("Esc", "close")
ADVICE = "advice of the session, not of STEER-IT"
WAITS, SIMPLE, GONE, UNSURE, UNREAD = "waits", "simple", "gone", "unsure", "unread"
IS_GONE = "This question is no longer open, so nothing was sent. The session went on, or the question was answered or closed in the session."
CHANGED = "The question changed. Nothing was sent."
IS_UNSURE = "STEER-IT sent your answer and got no reply, so it does not know if the session took it. Look in the session first."
IS_UNREAD = "This session asks you something, and STEER-IT cannot show it here. Answer it in the session."
OLD = "A session that started before this version of STEER-IT shows its questions here only after a new start. Answer this one first, then run: steer restart {}"
OLD_BEHIND = "A session that started before this version of STEER-IT cannot show its questions here. It runs in the background, so a restart does not change this. A new session shows them."
ONLY_A_PERSON = "Only a person answers this, and an agent started this cockpit. Nothing was sent."
IN_THE_SESSION = "So you answer it in the session."
TOO_SMALL = "Make the window larger to answer this question here, or answer it in the session."
SMALL = "This question does not fit in this window. Make the window larger, or answer it in the session."
SAID = {question_hook.CLOSED: IS_GONE, question_hook.CHANGED: CHANGED, question_hook.PERSONS: ONLY_A_PERSON, question_hook.UNREAD: "The session did not take this answer. Nothing was sent.", question_reader.UNKNOWN: IS_UNSURE}


@dataclass(frozen=True)
class Shown:
    lines: tuple[tuple[str, str], ...] = ()
    choices: tuple[Choice, ...] = ()
    after: tuple[tuple[str, str], ...] = ()
    keys: cockpit.Bar = field(default_factory=list)


def _lines(text: str) -> list[str]:
    return ["".join(map(_sign, line)).strip() for line in masked(text).splitlines() if line.strip()]


def _sign(letter: str) -> str:
    return letter if letter.isprintable() else " " if letter.isspace() and letter not in SEPARATORS else ascii(letter)[1:-1]


def _flat(text: str) -> str:
    return " ".join(_lines(text))


def _choices(question: Question, keys: bool) -> tuple[Choice, ...]:
    return tuple(Choice(str(number) if keys else "", _flat(option.label), _flat(option.about), ADVICE if option.advised else "") for number, option in enumerate(question.options, 1))


def asks_there(row: cockpit.Row | None) -> bool:
    return row is not None and row.session.tool == "claude" and row.session.group is Group.WAITING and row.session.text == INPUT


def why_in_the_session(questions: tuple[Question, ...]) -> str:
    if why := question_box.in_the_session(questions):
        return why
    labels = [_flat(option.label) for option in questions[0].options]
    return "" if len(set(labels)) == len(labels) and all(labels) and _flat(questions[0].text) else question_box.OTHER_PARTS


class Asking:
    def __init__(self, boxes: question_reader.Boxes, seen_for: float) -> None:
        self.boxes, self.seen_for = boxes, seen_for
        self.pressed_at: Callable[[], float] = time.monotonic
        self.close()

    def close(self) -> None:
        self.row: cockpit.Row | None = None
        self.box: question_reader.Box | None = None
        self.state = self.said = ""
        self.opens = self.fits = False
        self.others = 0
        self.seen_at: float | None = None
        self.size = (0, 0)

    @property
    def on(self) -> bool:
        return self.row is not None

    @property
    def name(self) -> str:
        return visible(self.row.session.name or self.row.session.id or "a session") if self.row else ""

    def open(self, row: cockpit.Row, opens: bool) -> None:
        self.close()
        self.row, self.box, self.opens, self.fits = row, self.boxes.of(row.session), opens, True
        self.state = UNREAD if self.box is None else SIMPLE if not why_in_the_session(self.box.questions) else WAITS

    def look(self, view: cockpit.View) -> None:
        if self.row is None:
            return
        row = next((one for one in view.rows if one.key == self.row.key), None)
        self.opens, self.others = row is not None and view.way_of(row.session) is not None, view.for_you
        if row is not None:
            self.row = row
        if self.state == UNREAD:
            if row is None or not row.waits:
                self._ends(GONE, IS_GONE)
            elif self.boxes.of(row.session) is not None:
                self.open(row, self.opens)
        elif self.state in (SIMPLE, WAITS) and (row is None or self.boxes.of(row.session) is not self.box):
            self._ends(GONE, IS_GONE)

    def _ends(self, state: str, said: str) -> None:
        self.state, self.said, self.box, self.seen_at = state, said, None, None

    def shown(self) -> Shown:
        keys = self._keys()
        if self.box is None:
            told = [IS_UNREAD, OLD_BEHIND if self.row and self.row.session.attach_id else OLD.format(shlex.quote(self.name))] if self.state == UNREAD else [self.said]
            return Shown(tuple((text, cockpit.BOLD if place == 0 else "") for place, text in enumerate(told)), keys=keys)
        simple = self.state == SIMPLE and not consent.by_an_agent()
        lines: list[tuple[str, str]] = []
        choices: tuple[Choice, ...] = ()
        for question in self.box.questions:
            if choices:
                lines += [*_told(choices), ("", "")]
            lines += [(text, "") for text in _lines(question.topic)] + [(text, cockpit.BOLD) for text in _lines(question.text)]
            choices = _choices(question, simple)
        why = why_in_the_session(self.box.questions)
        after = f"{why} {IN_THE_SESSION}" if why else ONLY_A_PERSON if not simple else ""
        many = f"1 to {len(choices)}" if len(choices) > 1 else "1"
        return Shown(tuple(lines), choices, ((after, ""),) if after else (), [(many, "answer"), *keys] if simple else keys)

    def _keys(self) -> cockpit.Bar:
        return [*([OPENS] if self.opens else []), *([(TASKS[0], f"{self.others} for you")] if self.others else []), CLOSES]

    def small(self) -> Shown:
        return Shown(((SMALL, cockpit.BOLD),), keys=self._keys())

    def drawn(self, whole: bool, size: tuple[int, int]) -> None:
        if (whole, size) != (self.fits, self.size) or not whole:
            self.seen_at = None
        self.fits, self.size = whole, size
        if whole and self.seen_at is None:
            self.seen_at = time.monotonic()

    def covered(self) -> None:
        self.seen_at = None

    def on_the_page(self, view: cockpit.View) -> None:
        boxes = self.boxes.joined([row.session for row in view.rows])
        view.boxes = frozenset(row.key for row in view.rows if row.session.id in boxes)
        view.rows = [replace(row, session=replace(row.session, question=_flat(boxes[row.session.id].questions[0].text))) if row.key in view.boxes else row for row in view.rows]

    def press(self, key: str) -> str:
        if key == cockpit.ESCAPE:
            self.close()
            return ""
        if self.state != SIMPLE or self.box is None or not self.fits or key not in KEYS[: len(self.box.questions[0].options)]:
            return ""
        if self.seen_at is None:
            return ""
        if self.pressed_at() - self.seen_at < self.seen_for:
            self.seen_at = time.monotonic()
            return ""
        if consent.by_an_agent():
            return ""
        chosen = KEYS.index(key)
        name, label = self.name, _flat(self.box.questions[0].options[chosen].label)
        if why := self.boxes.answer(self.box, chosen + 1):
            self._ends(UNSURE if why == question_reader.UNKNOWN else GONE, SAID[why])
            return ""
        self.close()
        return f'{name} got your answer: "{label}"'


def _told(choices: tuple[Choice, ...]) -> list[tuple[str, str]]:
    return [(f"- {choice.label}{': ' if choice.about else ''}{choice.about}", "") for choice in choices]
