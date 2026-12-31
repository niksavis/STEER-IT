import fcntl
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path

from steer_it import asked, background_list, claude, own_box, pane, prompts, question_box, question_hook, role_holder, seen, start_steps, start_values, turn_end
from steer_it.masking import masked

INPUT_SECONDS = 2
PROMPT_OPENS_WITHIN = 10
CHECK_EVERY = 0.5
TEXT_AT_MOST = 200
READ_AT_MOST = 4000
FULL_AT_MOST = 16384
TEXT_FIELDS = ("command", "file_path", "notebook_path", "url", "query", "pattern")


def run(label: bool = False, state: bool = False, question: bool = False) -> int:
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(number, lambda *_: sys.exit(0))
    try:
        event = _input()
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0
    if question:
        return _asks(event)
    if state:
        for keep in (seen.write, role_holder.at_event, own_box.at_event, background_list.at_event, start_values.at_event, turn_end.at_event):
            try:
                keep(event)
            except Exception:
                pass
        try:
            for line in start_steps.at_prompt(event):
                print(line, flush=True)
        except Exception:
            pass
    if label:
        try:
            pane.label(event, dict(os.environ))
        except Exception:
            pass
    if event.get("hook_event_name", "PermissionRequest") != "PermissionRequest":
        return 0
    try:
        _record(event)
    except Exception:
        pass
    return 0


def _asks(event: dict) -> int:
    if event.get("hook_event_name") != "PermissionRequest" or event.get("tool_name") != question_box.TOOL:
        return 0
    try:
        before = claude.running(event["session_id"])
        if before is not None:
            question_hook.wait(event, Prompt(event["session_id"], before).stands, lambda answer: print(answer, flush=True))
    except Exception:
        pass
    return 0


def _input() -> dict:
    signal.signal(signal.SIGALRM, _too_late)
    signal.alarm(INPUT_SECONDS)
    data = sys.stdin.buffer.read()
    signal.alarm(0)
    return json.loads(data)


def _too_late(*_) -> None:
    raise TimeoutError


def _record(request: dict) -> None:
    session = request["session_id"]
    saved = {"session": session, "tool": request["tool_name"][:64], "text": summary(request["tool_input"])}
    before = claude.running(session)
    if before is None:
        return
    handle, name = tempfile.mkstemp(suffix=".json", dir=asked.folder())
    prompt_id = Path(name).stem
    noted = False
    try:
        with os.fdopen(handle, "w") as record:
            fcntl.flock(record, fcntl.LOCK_EX)
            tool = saved["tool"] if isinstance(saved["tool"], str) else ""
            noted = _noted(lambda: prompts.asked_now(prompt_id, session, tool, full(request["tool_input"])))
            json.dump(saved, record)
            record.flush()
            _until_prompt_closes(session, before)
    finally:
        Path(name).unlink(missing_ok=True)
        if noted:
            _noted(lambda: prompts.closed_now(prompt_id))


def _noted(write) -> bool:
    try:
        write()
    except (OSError, KeyError, ValueError, TypeError):
        return False
    return True


def _until_prompt_closes(session: str, before: dict) -> None:
    prompt = Prompt(session, before)
    while prompt.stands():
        time.sleep(CHECK_EVERY)


class Prompt:
    def __init__(self, session: str, before: dict) -> None:
        self.session, self.seen = session, _prompt(before)
        self.opened = self.seen[0]
        self.deadline = time.monotonic() + PROMPT_OPENS_WITHIN

    def stands(self) -> bool:
        if (saved := claude.running(self.session)) is None:
            return False
        now = _prompt(saved)
        if now != self.seen and (self.opened or not now[0]):
            return False
        self.opened = self.opened or now[0]
        self.seen = now
        return self.opened or time.monotonic() <= self.deadline


def _prompt(saved: dict) -> tuple:
    return saved.get("status") == "waiting", saved.get("statusUpdatedAt")


def full(tool_input: dict) -> str:
    text = " ".join(" ".join(_texts(tool_input)).split())
    if len(text) > FULL_AT_MOST:
        text = text[:FULL_AT_MOST].rsplit(" ", 1)[0]
    return masked(text, FULL_AT_MOST)


def _texts(tool_input: dict) -> list[str]:
    texts = [tool_input[field] for field in TEXT_FIELDS if isinstance(tool_input.get(field), str)]
    questions = tool_input.get("questions")
    if isinstance(questions, list):
        texts += [question["question"] for question in questions if isinstance(question, dict) and isinstance(question.get("question"), str)]
    return texts


def summary(tool_input: dict) -> str:
    texts = [tool_input[field] for field in TEXT_FIELDS if isinstance(tool_input.get(field), str)]
    questions = tool_input.get("questions")
    if isinstance(questions, list):
        texts += [question["question"] for question in questions]
    return masked(" ".join(" ".join(texts)[:READ_AT_MOST].split()), TEXT_AT_MOST)
