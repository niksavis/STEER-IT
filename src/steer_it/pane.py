import os
import re
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from steer_it import beside

SOURCE = "steer-it"
LABEL_MAX = 80
TASKS = "background_tasks"
TIMERS = "session_crons"
TIMEOUT_SECONDS = 1.0
BLOCKED_TTL_MS = 600_000
PAUSED_TTL_MS = 1_800_000
CLEAR_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PostToolUse"})
PANE_ID = re.compile(r"[A-Za-z0-9]{1,16}:[A-Za-z0-9]{1,32}")


@dataclass(frozen=True)
class Action:
    labels: dict[str, str] | None
    ttl_ms: int | None


CLEAR = Action(None, None)


def label(event: dict, environ: dict[str, str]) -> None:
    if environ.get(beside.VARIABLE) or environ.get("HERDR_ENV") != "1" or (pane := pane_id(environ)) is None:
        return
    if (action := plan(event)) is None or (found := binary(environ)) is None:
        return
    try:
        subprocess.run(
            argv(found, pane, action.labels, action.ttl_ms),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def plan(event: dict) -> Action | None:
    name = event.get("hook_event_name")
    if name in CLEAR_EVENTS:
        return CLEAR
    if name == "PermissionRequest":
        tool = event.get("tool_name")
        tool = tool if isinstance(tool, str) else "tool"
        return Action({"blocked": f"needs you: {tool} {first_word(event.get('tool_input'))}".strip()}, BLOCKED_TTL_MS)
    if name == "Stop":
        count = background(event)
        if not count:
            return CLEAR
        text = f"paused: {count} background"
        return Action({"idle": text, "done": text}, PAUSED_TTL_MS)
    return None


def first_word(tool_input: object) -> str:
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    words = command.split() if isinstance(command, str) else []
    return words[0] if words else ""


def background(event: dict) -> int:
    return sum(len(value) for key in (TASKS, TIMERS) if isinstance(value := event.get(key), list | dict))


def clean(text: str) -> str:
    kept = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    return " ".join(kept.split())[:LABEL_MAX]


def pane_id(environ: dict[str, str]) -> str | None:
    value = environ.get("HERDR_PANE_ID", "")
    return value if PANE_ID.fullmatch(value) else None


def binary(environ: dict[str, str]) -> str | None:
    named = environ.get("HERDR_BIN_PATH", "")
    if named and Path(named).is_absolute() and os.access(named, os.X_OK):
        return named
    return shutil.which("herdr", path=environ.get("PATH"))


def argv(herdr: str, pane: str, labels: dict[str, str] | None, ttl_ms: int | None, seq: int | None = None) -> list[str]:
    command = [herdr, "pane", "report-metadata", pane, "--source", SOURCE]
    if labels:
        for status, text in labels.items():
            command += ["--state-label", f"{status}={clean(text)}"]
        if ttl_ms is not None:
            command += ["--ttl-ms", str(ttl_ms)]
    else:
        command.append("--clear-state-labels")
    return [*command, "--seq", str(seq if seq is not None else time.time_ns())]
