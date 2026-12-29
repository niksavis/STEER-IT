import hashlib
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import clean_saved

VERSION = 1
KEPT_SECONDS = clean_saved.DAYS * clean_saved.DAY
FACTS = ("repository", "kind", "name", "branch", "tip", "reason", "saved", "until", "again")


@dataclass(frozen=True)
class Log:
    ran_at: float = 0.0
    kept: int = 0
    held: int = 0
    asks: int = 0
    problems: tuple[str, ...] = ()
    removed: tuple[dict, ...] = ()

    def freed(self, since: float) -> int:
        return sum(entry["size"] for entry in self.removed if entry["at"] >= since)


def path(root: Path) -> Path:
    return clean_saved.folder() / "log" / f"{hashlib.sha256(str(root).encode('utf-8', 'surrogateescape')).hexdigest()[:16]}.json"


def read(root: Path) -> Log:
    try:
        found = json.loads(path(root).read_text(encoding="utf-8"))
        removed = tuple(entry for entry in found["removed"] if isinstance(entry["at"], (int, float)) and isinstance(entry["size"], int) and all(isinstance(entry[name], str) for name in FACTS))
        return Log(float(found["ran_at"]), int(found["kept"]), int(found["held"]), int(found["asks"]), tuple(map(str, found["problems"])), removed)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return Log()


def removed(root: Path, item: object) -> None:
    before = read(root)
    entry = {"at": time.time(), "size": item.size or 0} | {name: getattr(item, name) for name in FACTS}
    _keep(root, replace(before, removed=(*before.removed, entry)))


def ran(root: Path, kept: list, problems: list[str]) -> None:
    held = sum(item.size or 0 for item in kept) + clean_saved.size()
    _keep(root, replace(read(root), ran_at=time.time(), kept=len(kept), held=held, asks=sum(item.needs_a_person for item in kept), problems=tuple(problems)))


def _keep(root: Path, log: Log) -> None:
    target = path(root)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    recent = [entry for entry in log.removed if entry["at"] > time.time() - KEPT_SECONDS]
    clean_saved.write(target, {"version": VERSION, "root": str(root), "ran_at": log.ran_at, "kept": log.kept, "held": log.held, "asks": log.asks, "problems": list(log.problems), "removed": recent})
