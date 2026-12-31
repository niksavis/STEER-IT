import json
import threading
from dataclasses import dataclass
from pathlib import Path

from steer_it import own_text
from steer_it.transcript import TAIL_BYTES, Answer, asked_in, claude_folder, conversation, newest_records, part, time_of

OTHERS = ("peer", "task-notification", "auto-continuation")
NO_MESSAGE = ("<command-", "<local-command-", "<bash-", "[Request interrupted by user")


@dataclass
class _Read:
    until: int
    question: str = ""
    asked_at: float | None = None
    asked: Answer | None = None
    last: str = ""
    whole: Answer | None = None
    last_at: float | None = None
    typed_at: float | None = None
    searched: float | None = None
    stands: bool = False


class OpenQuestions:
    def __init__(self) -> None:
        self.reads: dict[Path, _Read] = {}
        self.paths: dict[str, Path] = {}
        self.lock = threading.Lock()

    def of(self, path: Path, idle: bool) -> tuple[str, float | None]:
        try:
            read = self._followed(path)
        except OSError:
            return "", None
        return (read.last, read.last_at) if idle and read.last else (read.question, read.asked_at)

    def whole(self, path: Path, idle: bool) -> Answer | None:
        read = self.reads.get(path)
        if read is None or not idle:
            return None
        return read.whole if read.last else read.asked

    def standing(self, path: Path) -> str:
        try:
            read = self._followed(path)
        except OSError:
            return ""
        return read.last or (read.question if read.stands else "")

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
            read = self.reads[path] = _Read(max(size - TAIL_BYTES, 0))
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
        for block in blocks:
            if block.get("type") == "tool_use":
                read.last, read.last_at, read.whole = "", None, None
            elif isinstance(block.get("text"), str) and block["text"].strip():
                read.whole = asked_in(block["text"])
                read.last, read.last_at = read.whole.line if read.whole else "", time_of(record)
        return
    queued = part(record, "attachment")
    if record.get("type") == "user" and any(block.get("type") == "tool_result" for block in blocks):
        read.last, read.last_at, read.whole = "", None, None
    elif record.get("type") == "user" or (record.get("type") == "attachment" and queued.get("type") == "queued_command"):
        if _typed(record):
            read.question, read.asked_at, read.asked = "", None, None
            read.typed_at = max(time_of(record) or 0, read.typed_at or 0) or None
        elif read.last:
            read.question, read.asked_at, read.asked, read.stands = read.last, read.last_at, read.whole, True
        read.last, read.last_at, read.whole = "", None, None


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
