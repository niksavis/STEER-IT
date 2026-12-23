import os
import re
import subprocess
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

SECONDS = 10
NEWEST = 400
SINCE = "14.days"
NOTHING = {"", "none", "no task", "-"}
RECORD = re.compile(r"[a-z][a-z0-9_]*-[a-z0-9]+(?:\.[a-z0-9]+)*")
NAMED = re.compile(r"\(([^()\s]+)\)\s*$")


def task(item: str | None, said: float, claims: dict[str, str], worked: dict[str, float]) -> str | None:
    item = None if (item or "").strip().lower() in NOTHING or claims and not RECORD.fullmatch(item or "") else item
    commits = [(worked[name], name) for name in claims if name in worked]
    reports = [(said, item)] if item else []
    since, sure = max([*reports, *commits], default=(0.0, ""), key=lambda one: one[0])
    taken = [name for name, at in claims.items() if moment(at) > since]
    named = max(taken, key=lambda name: moment(claims[name])) if taken else sure
    others = len(claims) - 1 if named in claims and named != item else 0
    return named + (f" +{others}" if others else "") or None


def moment(at: str) -> float:
    try:
        return datetime.fromisoformat(at).timestamp()
    except ValueError:
        return 0.0


def commits(folder: Path, names: Iterable[str]) -> dict[str, float]:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    words = ["git", "-c", "core.fsmonitor=false", "log", "--branches", f"--since={SINCE}", f"--max-count={NEWEST}", "--format=%ct %s"]
    try:
        printed = subprocess.run(words, cwd=folder, env=clean, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=SECONDS).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    held, found = set(names), {}
    for line in printed.decode(errors="replace").splitlines():
        at, _, subject = line.partition(" ")
        named = NAMED.search(subject)
        if named and named[1] in held and at.isdigit():
            found[named[1]] = max(found.get(named[1], 0.0), float(at))
    return found
