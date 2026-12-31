import json
import os
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from glob import escape
from pathlib import Path

from steer_it.masking import masked_lines

TAIL_BYTES = 1024 * 1024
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


@dataclass(frozen=True)
class Answer:
    line: str = field(repr=False)
    before: tuple[str, ...] = field(default=(), repr=False)
    question: str = field(default="", repr=False)
    after: tuple[str, ...] = field(default=(), repr=False)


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


def asked_in(message: object) -> Answer | None:
    written = message.splitlines() if isinstance(message, str) else []
    at = _question_at(written)
    if at is None:
        return None
    masked = masked_lines("\n".join(written)).split("\n")
    first = _starts_at(written, at)
    question = _from_the_end((" ".join(filter(None, map(_plain, masked[first : at + 1]))) or "***",), MOST_SHOWN)[0]
    after = _from_the_start(_without_fences(masked[at + 1 :]), min(MOST_AFTER, MOST_SHOWN - len(question)))
    before = _from_the_end(_without_fences(masked[:first]), MOST_SHOWN - len(question) - sum(map(len, after)))
    return Answer(last_line(masked[at]) or "***", before, question, after)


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
    return bool(line.strip()) and (not marked or ends_with_a_question(line))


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
