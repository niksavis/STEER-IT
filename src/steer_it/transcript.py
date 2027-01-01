import hashlib
import json
import os
import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from glob import escape
from pathlib import Path

from steer_it.masking import masked_lines

TAIL_BYTES = 1024 * 1024
BEFORE = "Asked before:"
MARKDOWN_LEAD = re.compile(r"^(?:(?:[>#*-]+|\d+\.)\s+)+")
AFTER_A_QUESTION = re.compile(r"[\s\"'”’»*_)\]]*$")
IN_BRACKETS = re.compile(r"\s*\([^()]*\)$")
ASKS_FOR = r"(?:(?:just|please)\s+)?(?:(?:say|answer|reply|type)\s+)?"
SHORT_CHOICE = re.compile(rf"(?<=[?？])[*_]*\s+{ASKS_FOR}(?:yes\s+or\s+no|yes\s?/\s?no|y/n|[A-H](?:,\s?[A-H])*,?\s+or\s+[A-H])[.!]?[\s*_]*$", re.IGNORECASE)
BOLD = re.compile(r"(?<!\*)\*\*(?!\*)")
CHOICES, CHOICE_WORDS = 6, 4
MOST_SHOWN, MOST_AFTER, WRAPPED = 4000, 1000, 60
CLOSES = ")]}\"'”’»`"
HEADING = re.compile(r"^#+\s+")
CUT = "… "
ITEM = re.compile(r"^(?P<lead>[\s>]*)(?:#+\s+|[*+-]\s+)?[*_]*(?:q|question\s)?\(?(?P<number>\d{1,2})[.):](?=[\s*_]|$)", re.IGNORECASE)
ASKS = re.compile(r"[?？][\"'”’»*_)\]`]*(?=\s|$)")
CLOSING_LINES = 2
REQUEST = re.compile(r"^(?:do|does|did|should|shall|may|can|could|would|will|is|are|have|has|what would you|what do you|what should|which\b.*\b(?:you|i|we)|how would you|how should|where should|when should|who should)\b", re.IGNORECASE)
OF_THE_PAIR = re.compile(r"^(?:should|shall|may)\b|\b(?:you|i|we|me|my|your)\b", re.IGNORECASE)
TO_THE_PERSON = re.compile(r"\b(?:you|yours?|please|recommend\w*|suggest\w*|tell me|i would|i['’]d)\b", re.IGNORECASE)
SENTENCE_ENDS = re.compile(r"(?<=[.!:;?？])[\"'”’*_)]*\s+")
QUOTES = "\"“”"
REQUEST_WORDS = 4


@dataclass(frozen=True)
class Answer:
    line: str = field(repr=False)
    before: tuple[str, ...] = field(default=(), repr=False)
    question: str = field(default="", repr=False)
    after: tuple[str, ...] = field(default=(), repr=False)
    each: tuple[str, ...] = field(default=(), repr=False)
    parts: tuple[tuple["Answer", float | None], ...] = field(default=(), repr=False)
    behind: tuple[str, ...] = field(default=(), repr=False, compare=False)
    under: tuple[tuple[str, ...], ...] = field(default=(), repr=False, compare=False)
    wording: str = field(default="", repr=False, compare=False)


def claude_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def conversation(folder: Path, identity: str) -> Path | None:
    return next((folder / "projects").glob(f"*/{escape(identity)}.jsonl"), None)


def newest_records(path: Path, most: int = TAIL_BYTES) -> Iterator[dict]:
    for line in _newest_lines(path, most):
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            yield record


def _newest_lines(path: Path, most: int) -> Iterator[bytes]:
    try:
        with path.open("rb") as transcript:
            place = transcript.seek(0, os.SEEK_END)
            end = max(0, place - most)
            rest = b""
            while place > end:
                start = max(end, place - TAIL_BYTES)
                transcript.seek(start)
                first, *lines = (transcript.read(place - start) + rest).split(b"\n")
                yield from reversed(lines)
                rest, place = first, start
            yield rest
    except OSError:
        return


def last_line(message: object) -> str:
    return next(iter(last_lines(message, 1)), "")


def last_lines(message: object, most: int) -> tuple[str, ...]:
    lines = [line.strip() for line in message.splitlines()] if isinstance(message, str) else []
    lines = [line for line in lines if line and not line.startswith(("```", "|"))]
    return tuple(BOLD.sub("", MARKDOWN_LEAD.sub("", line)).replace("`", "") for line in lines[-most:])


def shown_line(message: object) -> str:
    if not isinstance(message, str):
        return ""
    said = last_line(masked_lines(message))
    lost = said and ends_with_a_question(last_line(message)) and not ends_with_a_question(said)
    return f"{said}?" if lost else said


def shown_question(message: str) -> str:
    asked = asked_in(message)
    return asked.line if asked else ""


def together(every: Sequence[tuple[Answer, float | None]]) -> Answer | None:
    if not every:
        return None
    *older, newest = [answer for answer, _ in every]
    if not older:
        return newest
    return replace(
        newest,
        line=f"{newest.line} (+{len(older)} more)",
        question="\n".join([*(f"{BEFORE} {_apart(one, every)}" for one in older), newest.question]),
        each=tuple(line for answer, _ in every for line in answer.each or (answer.line,)),
        parts=tuple(every),
        behind=(),
        under=(),
    )


def _apart(asked: Answer, every: Sequence[tuple[Answer, float | None]]) -> str:
    alone = sum(answer.line == asked.line for answer, _ in every) == 1
    if alone and not any(asked.behind):
        return asked.line
    return " ".join(" ".join((asked.question or asked.line, *(() if alone else asked.after))).split())


def asked_in(message: object) -> Answer | None:
    written = message.splitlines() if isinstance(message, str) else []
    at = _question_at(written)
    several = _numbered(written, at)
    more = at is None and not several
    if more and (at := _request_at(written)) is None:
        return None
    masked = masked_lines("\n".join(written)).split("\n")
    if several:
        first, end = several[0][0], several[-1][1]
        items = [" ".join(filter(None, map(_plain, masked[start:stop]))) for start, stop in several]
        each = tuple(_up_to_the_question(item) or "***" for item in items)
        behind = tuple(item[len(_up_to_the_question(item)) :].strip() for item in items)
        under = tuple(_below_the_question(masked[start:stop]) for start, stop in several)
        line = " ".join(each)
        question = "\n".join(filter(str.strip, _without_fences(masked[first:end])))
        question = _from_the_end((question if question and len(question) <= MOST_SHOWN else line,), MOST_SHOWN)[0]
    else:
        first, end = _starts_at(written, at), at + 1
        each, behind, under, line = (), (), (), last_line(masked[at]) or "***"
        question = " ".join(filter(None, map(_plain, masked[first:end]))) or "***"
        if more:
            line, rest = _apart_at_the_mark(line)
            question, behind = _up_to_the_question(question), (rest,)
        question = _from_the_end((question,), MOST_SHOWN)[0]
    after = _from_the_start(_without_fences([*behind, *masked[end:]] if more else masked[end:]), min(MOST_AFTER, MOST_SHOWN - len(question)))
    before = _from_the_end(_without_fences(masked[:first]), MOST_SHOWN - len(question) - sum(map(len, after)))
    wording = hashlib.sha256("\n".join(written[first:]).strip().encode("utf-8", "replace")).hexdigest()
    return Answer(line, before, question, after, each, behind=behind, under=under, wording=wording)


def _numbered(written: list[str], at: int | None) -> list[tuple[int, int]]:
    last = next((place for place in range(len(written) - 1, -1, -1) if ITEM.match(written[place])), None)
    if last is None or (at is not None and at < last and _item_of(written, at) is None):
        return []
    end = _ends_at(written, last)
    beyond = [place for place in range(end, len(written)) if written[place].strip()]
    if len([place for place in beyond if at is None or place <= at]) > CLOSING_LINES:
        return []
    starts = _items_up_from(written, last)
    spans = [(start, stop) for start, stop in zip(starts, [*starts[1:], end], strict=True) if any(map(ASKS.search, written[start:stop]))]
    if len(spans) < 2 or (at is not None and at < spans[0][0]):
        return []
    return [*spans, (_starts_at(written, at), at + 1)] if at is not None and at >= end else spans


def _item_of(written: list[str], at: int) -> int | None:
    return next((place for place in range(at, -1, -1) if ITEM.match(written[place])), None)


def _items_up_from(written: list[str], last: int) -> list[int]:
    found = ITEM.match(written[last])
    starts, number, depth = [last], int(found["number"]), len(found["lead"])
    for place in range(last - 1, -1, -1):
        above = ITEM.match(written[place])
        if above is None or len(above["lead"]) > depth + 1:
            continue
        if number < 2 or int(above["number"]) != number - 1:
            if len(above["lead"]) < depth:
                starts, number, depth = [place], int(above["number"]), len(above["lead"])
                continue
            break
        starts.insert(0, place)
        number -= 1
    return starts


def _ends_at(written: list[str], start: int) -> int:
    end = start + 1
    for place in range(start + 1, len(written)):
        line = written[place]
        if line.strip() and not line[:1].isspace() and not written[place - 1].strip():
            break
        end = place + 1 if line.strip() else end
    return end


def _request_at(written: list[str]) -> int | None:
    last = next((at for at in range(len(written) - 1, -1, -1) if written[at].strip()), None)
    return last if last is not None and request_in(last_line(written[last])) else None


def request_in(line: str) -> str:
    asked, rest = _apart_at_the_mark(line)
    last = SENTENCE_ENDS.split(asked)[-1].strip(" *_-")
    is_request = REQUEST.match(last) and OF_THE_PAIR.search(last) and len(last.split()) >= REQUEST_WORDS
    return asked if TO_THE_PERSON.search(rest) and is_request and not any(quote in asked[-2:] for quote in QUOTES) else ""


def asks(line: str) -> bool:
    return ends_with_a_question(line) or bool(request_in(line))


def _apart_at_the_mark(said: str) -> tuple[str, str]:
    asked = _up_to_the_question(said)
    return asked, said[len(asked) :].strip()


def _up_to_the_question(said: str) -> str:
    asks = list(ASKS.finditer(said))
    return said[: asks[-1].end()] if asks else said


def _below_the_question(item: list[str]) -> tuple[str, ...]:
    said = [*map(_plain, item)]
    at = next((place for place in range(len(said) - 1, -1, -1) if ASKS.search(said[place])), len(said))
    return tuple(filter(None, said[at + 1 :]))


def _starts_at(written: list[str], at: int) -> int:
    while at and not MARKDOWN_LEAD.match(written[at].strip()):
        above, begins = written[at - 1].rstrip(), written[at].lstrip()[:1]
        if not (above.rstrip(CLOSES)[-1:].isalnum() or above.endswith((",", ";"))) or not (begins.islower() or len(above) >= WRAPPED):
            break
        at -= 1
    return at


def asked_as(said: str, message: object) -> Answer | None:
    return asked_in(message) if said and shown_line(message) == said else None


def _plain(line: str) -> str:
    return BOLD.sub("", HEADING.sub("", line.strip())).replace("`", "")


def _without_fences(lines: list[str]) -> tuple[str, ...]:
    kept: list[str] = []
    for line in lines:
        if not line.strip().startswith("```") and (line.strip() or (kept and kept[-1])):
            kept.append(_plain(line))
    return tuple(kept)


def _from_the_end(lines: tuple[str, ...], room: int) -> tuple[str, ...]:
    kept: list[str] = []
    for line in reversed(lines):
        if len(line) > room:
            return (CUT + line[len(line) - max(room - len(CUT), 0) :], *kept) if room > len(CUT) else tuple(kept)
        kept.insert(0, line)
        room -= len(line)
    return tuple(kept)


def _from_the_start(lines: tuple[str, ...], room: int) -> tuple[str, ...]:
    kept: list[str] = []
    for line in lines:
        if len(line) > room:
            return (*kept, line[: room - 1] + CUT.strip()) if room > len(CUT) else tuple(kept)
        kept.append(line)
        room -= len(line)
    while kept and not kept[-1]:
        kept.pop()
    return tuple(kept)


def ends_with_a_question(line: str) -> bool:
    return any(AFTER_A_QUESTION.sub("", text).endswith(("?", "？")) for text in (line, IN_BRACKETS.sub("", line.rstrip(" .*_")), SHORT_CHOICE.sub("", line)))


def is_classed(line: str) -> bool:
    marked = any("QUESTION MARK" in unicodedata.name(letter, "") for letter in line)
    return bool(line.strip()) and (not marked or asks(line))


def _question_at(written: list[str]) -> int | None:
    for at in [at for at, line in enumerate(written) if line.strip()][: -CHOICES - 1 : -1]:
        said = last_line(written[at])
        if ends_with_a_question(said):
            return at
        if not MARKDOWN_LEAD.match(written[at].strip()) and len(said.split()) > CHOICE_WORDS:
            break
    return None


def time_of(record: dict) -> float | None:
    try:
        return datetime.fromisoformat(record["timestamp"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def part(record: dict, key: str) -> dict:
    value = record.get(key)
    return value if isinstance(value, dict) else {}
