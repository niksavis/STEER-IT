import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from steer_it import consent

NANO = 1_000_000_000
LIMIT = 1900.0
EVENTS = ("session.usage_checkpoint", "session.shutdown")


@dataclass(frozen=True)
class Month:
    spent: float
    sessions: int
    starts: float
    resets_at: float
    read_at: float


class Reader:
    def __init__(self) -> None:
        self.kept: dict[Path, tuple[tuple[float, int, float], tuple[float, float]]] = {}

    def month(self, now: float) -> Month | None:
        if not consent.read_sessions():
            self.kept = {}
            return None
        folder = home() / "session-state"
        if not folder.is_dir():
            return None
        starts, resets = _bounds(now)
        spent, sessions, read_at, kept = 0.0, 0, 0.0, {}
        for path in folder.glob("*/events.jsonl"):
            try:
                found = path.stat()
            except OSError:
                continue
            if found.st_mtime < starts:
                continue
            key = (found.st_mtime, found.st_size, starts)
            value = self.kept[path][1] if path in self.kept and self.kept[path][0] == key else _spent(path, starts)
            kept[path] = (key, value)
            if value[0] > 0:
                spent, sessions, read_at = spent + value[0], sessions + 1, max(read_at, value[1])
        self.kept = kept
        return Month(spent, sessions, starts, resets, read_at or now)


def home() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")


def limit(settings: dict) -> float:
    found = settings.get("copilot_monthly_ai_credits", LIMIT)
    return float(found) if isinstance(found, int | float) and not isinstance(found, bool) and 1 <= found < 10**9 else LIMIT


def _bounds(now: float) -> tuple[float, float]:
    moment = datetime.fromtimestamp(now, UTC)
    starts = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    resets = starts.replace(year=starts.year + 1, month=1) if starts.month == 12 else starts.replace(month=starts.month + 1)
    return starts.timestamp(), resets.timestamp()


def _spent(path: Path, starts: float) -> tuple[float, float]:
    before = last = 0.0
    read_at = 0.0
    try:
        with path.open(encoding="utf-8", errors="replace") as events:
            for line in events:
                if "totalNanoAiu" not in line:
                    continue
                try:
                    event = json.loads(line)
                    total = event["data"]["totalNanoAiu"]
                    at = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp()
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    continue
                if event.get("type") not in EVENTS or not isinstance(total, int | float) or isinstance(total, bool) or not 0 <= total < 10**18:
                    continue
                if at < starts:
                    before = float(total)
                else:
                    last, read_at = float(total), max(read_at, at)
    except OSError:
        return 0.0, 0.0
    return max(last - before, 0.0) / NANO if last else 0.0, read_at
