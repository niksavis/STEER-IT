import json
import re
import unicodedata
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from steer_it.masking import masked_lines

TAIL_BYTES = 1024 * 1024
UNREAD = {"type": "unread"}
MARKDOWN_LEAD = re.compile(r"^(?:(?:[>#*-]+|\d+\.)\s+)+")
AFTER_A_QUESTION = re.compile(r"[\s\"'”’»*_)\]]*$")
IN_BRACKETS = re.compile(r"\s*\([^()]*\)$")
BOLD = re.compile(r"(?<!\*)\*\*(?!\*)")
CHOICES, CHOICE_WORDS = 6, 4


def newest_records(path: Path, unread: dict | None = None) -> Iterator[dict]:
    try:
        with path.open("rb") as transcript:
            transcript.seek(max(0, path.stat().st_size - TAIL_BYTES))
            lines = transcript.read().splitlines()
    except OSError:
        lines = [b""]
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict):
            yield record
        elif unread is not None:
            yield unread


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
    written = message.splitlines()
    at = _question_at(written)
    return "" if at is None else last_line(masked_lines("\n".join(written)).split("\n")[at]) or "***"


def ends_with_a_question(line: str) -> bool:
    return any(AFTER_A_QUESTION.sub("", text).endswith(("?", "？")) for text in (line, IN_BRACKETS.sub("", line.rstrip(" .*_"))))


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
