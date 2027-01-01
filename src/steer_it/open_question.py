import json
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from steer_it import own_text, settled
from steer_it.transcript import Answer, _newest_lines, asked_in, claude_folder, conversation, newest_records, part, time_of

OTHERS = ("peer", "task-notification", "auto-continuation")
NO_MESSAGE = ("<command-", "<local-command-", "<bash-", "[Request interrupted by user")
BEFORE = "Asked before:"
MOST_OPEN, FARTHEST = 20, 64 << 20


@dataclass(frozen=True)
class _Asked:
    answer: Answer
    at: float | None
    ended: bool


@dataclass
class _Read:
    until: int
    open: list[_Asked] = field(default_factory=list)
    last: _Asked | None = None
    typed_at: float | None = None
    searched: float | None = None
    stands: bool = False


class OpenQuestions:
    def __init__(self) -> None:
        self.reads: dict[Path, _Read] = {}
        self.paths: dict[str, Path] = {}
        self.lock = threading.Lock()

    def of(self, path: Path, idle: bool) -> tuple[Answer | None, float | None]:
        try:
            read = self._followed(path)
        except OSError:
            return None, None
        every = _open(read, path.stem, idle)
        return (_together(every), every[-1].at) if every else (None, None)

    def standing(self, path: Path) -> tuple[Answer | None, float | None, bool]:
        answer, at = self.of(path, True)
        read = self.reads.get(path)
        return answer, at, read is not None and (read.last is not None or read.stands)

    def typed_after(self, identity: str, moment: float) -> bool:
        with self.lock:
            path = self.paths.get(identity)
            if path is None or not path.exists():
                path = conversation(claude_folder(), identity)
            if path is None:
                return False
            self.paths[identity] = path
            try:
                read = self._followed(path)
                if read.typed_at is None and read.searched != moment:
                    read.typed_at, read.searched = _typed_since(path, moment), moment
            except OSError:
                return False
            return read.typed_at is not None and read.typed_at > moment

    def _followed(self, path: Path) -> _Read:
        size, read = path.stat().st_size, self.reads.get(path)
        if read is None or size < read.until:
            read = self.reads[path] = _Read(_begins(path, size))
        if size > read.until:
            with path.open("rb") as saved:
                saved.seek(read.until)
                added = saved.read(size - read.until)
            whole = added[: added.rfind(b"\n") + 1]
            read.until += len(whole)
            for line in whole.splitlines():
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(record, dict) and not record.get("isSidechain"):
                    _follow(read, record)
        return read


def _open(read: _Read, identity: str, idle: bool) -> list[_Asked]:
    last = [read.last] if read.last and (idle or read.last.ended) else []
    every = [one for one in read.open if not last or one.answer.line != last[0].answer.line] + last
    return [one for one in every if not settled.has("claude", identity, one.at, one.answer.line)]


def _together(every: list[_Asked]) -> Answer:
    *older, newest = [one.answer for one in every]
    if not older:
        return newest
    return replace(
        newest,
        line=f"{newest.line} (+{len(older)} more)",
        question="\n".join([*(f"{BEFORE} {one.line}" for one in older), newest.question]),
        each=tuple(line for one in every for line in one.answer.each or (one.answer.line,)),
    )


def _begins(path: Path, size: int) -> int:
    place = size
    for line in _newest_lines(path, FARTHEST):
        place -= len(line) + 1
        if b'"tool_result"' in line or not (b'"user"' in line or b'"queued_command"' in line):
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and not record.get("isSidechain") and _typed(record):
            return max(place + 1, 0)
    return max(size - FARTHEST, 0)


def _typed_since(path: Path, moment: float) -> float | None:
    for record in newest_records(path, path.stat().st_size):
        at = time_of(record)
        if at is not None and at <= moment and record.get("type") == "assistant":
            return None
        if at is not None and at > moment and not record.get("isSidechain") and _typed(record):
            return at
    return None


def _typed(record: dict) -> bool:
    queued, content = part(record, "attachment"), part(record, "message").get("content")
    if isinstance(content, list) and any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
        return False
    from_outside = record.get("type") == "user" or (record.get("type") == "attachment" and queued.get("type") == "queued_command")
    return from_outside and _by_the_person(record, queued, _said(queued.get("prompt") if queued else content))


def _follow(read: _Read, record: dict) -> None:
    content = part(record, "message").get("content")
    blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
    if record.get("type") == "assistant":
        read.stands = False
        ended = part(record, "message").get("stop_reason") == "end_turn"
        for block in blocks:
            if block.get("type") == "tool_use":
                read.last = None
            elif isinstance(block.get("text"), str) and block["text"].strip():
                answer = asked_in(block["text"])
                read.last = _Asked(answer, time_of(record), ended) if answer else None
        return
    queued = part(record, "attachment")
    if record.get("type") == "user" and any(block.get("type") == "tool_result" for block in blocks):
        read.last = None
    elif record.get("type") == "user" or (record.get("type") == "attachment" and queued.get("type") == "queued_command"):
        if _typed(record):
            read.open = []
            read.typed_at = max(time_of(record) or 0, read.typed_at or 0) or None
        elif (last := read.last) is not None:
            read.open = [*(one for one in read.open if one.answer.line != last.answer.line), last][-MOST_OPEN:]
            read.stands = True
        read.last = None


def _said(prompt: object) -> str:
    blocks = [block for block in prompt if isinstance(block, dict)] if isinstance(prompt, list) else []
    return prompt if isinstance(prompt, str) else "\n".join(block["text"] for block in blocks if isinstance(block.get("text"), str))


def _by_the_person(record: dict, queued: dict, said: str) -> bool:
    if own_text.typed(said) or said.lstrip().startswith(NO_MESSAGE):
        return False
    about = queued or record
    kind = part(about, "origin").get("kind")
    if kind:
        return kind not in OTHERS
    return not (about.get("isMeta") or about.get("isCompactSummary") or about.get("promptSource") == "system" or about.get("commandMode") == "task-notification")
