import json
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

TAIL_BYTES = 1024 * 1024
MARKDOWN_LEAD = re.compile(r"^(?:(?:[>#*-]+|\d+\.)\s+)+")


def newest_records(path: Path) -> Iterator[dict]:
    try:
        with path.open("rb") as transcript:
            transcript.seek(max(0, path.stat().st_size - TAIL_BYTES))
            lines = transcript.read().splitlines()
    except OSError:
        return
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def last_line(message: object) -> str:
    lines = [line.strip() for line in message.splitlines()] if isinstance(message, str) else []
    lines = [line for line in lines if line and not line.startswith(("```", "|"))]
    return MARKDOWN_LEAD.sub("", lines[-1]).replace("**", "").replace("`", "") if lines else ""


def time_of(record: dict) -> float | None:
    try:
        return datetime.fromisoformat(record["timestamp"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def part(record: dict, key: str) -> dict:
    value = record.get(key)
    return value if isinstance(value, dict) else {}
