from dataclasses import dataclass, field, replace

from steer_it import cockpit, guess, team
from steer_it.cockpit import GREY, GUESSED, Bar, Line, Row, clip, width_of
from steer_it.frames import WHITE, laid
from steer_it.needs import age, visible
from steer_it.session import TOOLS
from steer_it.transcript import Answer

THIN, THICK = "│", "┃"
QUESTION = f"1;{WHITE}"
MOST_LINES = 400
HEAD = "may ask you"
PLACE = "Type your answer below"
NOT_ASKED, SHORT, SHORTEST = ("Alt+5", "not a question"), [("Alt+5", "no question"), ("Alt+0", "hide")], [("Alt+5", "wrong"), ("Alt+0", "hide")]
WHEEL, HIDE = ("wheel", "what it said before"), ("Alt+0", "hide it")
DOWN, ALL = ("wheel", "down to the question"), ("wheel", "read it all")
MORE = ("wheel", "more")
CUT = "…"


@dataclass(frozen=True)
class Guess:
    key: str
    name: str
    tool: str
    answer: Answer = field(repr=False)
    at: float | None
    works: bool = False

    @property
    def identity(self) -> tuple[str, float | None, str]:
        return self.key, self.at, self.answer.question


@dataclass(frozen=True)
class Text:
    lines: list[Line]
    starts: list[int]
    asks: tuple[int, int]

    def first(self, room: int) -> int:
        first, last = self.asks
        if last - first > room:
            return last - room
        end = len(self.lines) if len(self.lines) - first <= room else last
        fits = next((start for start in self.starts if end - start <= room), first)
        return max(end - room, 0) if fits == first and first not in self.starts else fits

    def parts(self, at: int) -> bool:
        return 0 < at < len(self.lines) and at not in (*self.starts, *self.asks)


def of(row: Row) -> Guess | None:
    answer, session = guess.whole(row.session, row.told), row.session
    if answer is None or row.waits:
        return None
    return Guess(row.key, visible(team.called(row)), session.tool, answer, guess.asked_at(session, row.told), cockpit.works_on(row))


def text(answer: Answer, width: int) -> Text:
    before = [*answer.before]
    while before and not before[0].strip():
        before.pop(0)
    lines: list[Line] = []
    starts: list[int] = []
    for at, line in enumerate(before):
        if at == 0 or not before[at - 1].strip():
            starts.append(len(lines))
        lines += _edged(line, width, THIN, GREY, GREY)
    if not before or not before[-1].strip():
        starts.append(len(lines))
    first = len(lines)
    for line in answer.question.split("\n"):
        lines += _edged(line, width, THICK, QUESTION, QUESTION)
    last = len(lines)
    for line in answer.after:
        lines += _edged(line, width, THIN, GREY, GREY)
    return Text(lines, starts, (first, last))


def _edged(said: str, width: int, edge: str, edge_style: str, style: str) -> list[Line]:
    if not said.strip():
        return [Line(edge, "", ((0, 1, edge_style),))]
    lead = f"{edge} "
    return [Line(f"{lead}{line.text}", "", ((0, 1, edge_style), (len(lead), len(lead) + len(line.text), style))) for line in team.wrapped(said, max(width - len(lead), 1), MOST_LINES)]


def wants(found: Guess, columns: int, most: int, for_the_question: int) -> int:
    said = text(found.answer, columns - 2)
    first, last = said.asks
    body = max(most - 2, min(last - first, for_the_question - 2), 1)
    return min(len(said.lines) - said.first(body), body) + 2


def block(row: Row, columns: int, most: int, hint: int = 0) -> tuple[list[Line], int | None]:
    answer = guess.whole(row.session, row.told)
    if answer is None or most < 2:
        return [], None
    said = text(answer, columns)
    lines = shown(said, most, 0)[1]
    if len(said.lines) <= most:
        return lines, None
    free = [at for at, line in enumerate(lines) if width_of(line.text) + hint <= columns]
    return (lines, free[-1]) if free else ([Line(CUT, "", ((0, 1, GREY),)), *shown(said, most - 1, 0)[1]], 0)


def tells_more(row: Row) -> bool:
    answer = guess.whole(row.session, row.told)
    return answer is not None and any(line.strip() for line in answer.before)


def shown(said: Text, room: int, back: int) -> tuple[int, list[Line]]:
    first = min(max(said.first(room) + back, 0), max(len(said.lines) - room, said.first(room)))
    end = first + room
    lines = said.lines[first:end]
    if lines and said.parts(first):
        lines[0] = _cut(lines[0])
    if lines and said.parts(end):
        lines[-1] = _cut(lines[-1])
    return first, lines


def _cut(line: Line) -> Line:
    return replace(line, text=CUT + line.text[1:])


def above(found: Guess, now: float, columns: int, room: int, back: int = 0) -> tuple[list[Line], int]:
    if room < 1:
        return [], 0
    said, body = text(found.answer, columns - 2), max(room - 2, 0)
    first, lines = shown(said, body, back)
    since = ", ".join(part for part in (TOOLS.get(found.tool, visible(found.tool)), f"{age(found.at, now)} ago" if found.at is not None else "") if part)
    left = columns - width_of(since) - 1
    head = laid(columns, [(1, clip(f"{found.name} {HEAD}{' and works on' if found.works else ''}", max(left - 3, 1)), GUESSED), *([(left, since, GREY)] if left > 3 else [])])
    moved = [laid(columns, [(1, line, "")]) for line in lines]
    return [head, *moved, _bar(columns, first, said.first(body), len(said.lines) - first - body)][:room], first - said.first(body)


def _bar(columns: int, first: int, starts: int, below: int) -> Line:
    wheel = [ALL] if first >= starts and below > 0 else [WHEEL] if first > 0 else [DOWN] if starts > 0 else []
    more = [MORE] if wheel else []
    ways: tuple[tuple[str, Bar], ...] = ((PLACE, [*wheel, NOT_ASKED, HIDE]), ("", [*wheel, NOT_ASKED, HIDE]), ("", [*wheel, *SHORT]), ("", [*more, NOT_ASKED, HIDE]), ("", [*more, *SHORT]), ("", [NOT_ASKED, HIDE]), ("", SHORT), ("", SHORTEST))
    for words, keys in ways:
        line = cockpit.key_lines(keys, max(columns - len(words), 1), 1)[0]
        needs = sum(len(f" [{key}] {word} ") for key, word in keys) + len(words) + 3
        if needs <= columns:
            break
    return laid(columns, [*([(1, words, GUESSED)] if words else []), (len(words) + 3 if words else 0, line, "")])
