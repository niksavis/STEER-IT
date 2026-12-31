import json
import os
from datetime import datetime
from pathlib import Path

from steer_it import consent

TAIL = 262_144
NEWEST = 5
NAMES = {300: "five_hour", 10080: "seven_day"}

Windows = dict[str, dict]


def windows() -> Windows | None:
    found = every()
    return None if found is None else {NAMES[minutes]: window for minutes, window in found.items() if minutes in NAMES}


def every() -> dict[int, dict] | None:
    if not consent.read_sessions():
        return None
    files = _newest(home() / "sessions")
    if not files:
        return None
    for path in files:
        found = _limits(path)
        if found is not None:
            return found
    return {}


def home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _newest(sessions: Path) -> list[Path]:
    found = []
    for path in sessions.glob("*/*/*/rollout-*.jsonl"):
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _, path in sorted(found, reverse=True)[:NEWEST]]


def _limits(path: Path) -> dict[int, dict] | None:
    try:
        with path.open("rb") as rollout:
            rollout.seek(max(rollout.seek(0, os.SEEK_END) - TAIL, 0))
            lines = rollout.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if b'"rate_limits"' not in line:
            continue
        try:
            event = json.loads(line)
            limits = event["payload"]["rate_limits"]
            read_at = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp()
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            continue
        if isinstance(limits, dict):
            return dict(found for key in ("primary", "secondary") if (found := _window(limits.get(key), read_at)))
    return None


def _window(window: object, read_at: float) -> tuple[int, dict] | None:
    if not isinstance(window, dict) or type(minutes := window.get("window_minutes")) is not int:
        return None
    used, resets = window.get("used_percent"), window.get("resets_at")
    if not all(isinstance(value, int | float) and not isinstance(value, bool) for value in (used, resets)) or not used >= 0:
        return None
    try:
        return minutes, {"used_percentage": float(used), "resets_at": float(resets), "read_at": read_at}
    except OverflowError:
        return None
