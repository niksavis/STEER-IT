import json
import os
import re
import subprocess
from pathlib import Path

from steer_it import processes

CONNECTED = ("ss", "-x", "-p", "-n", "-H", "state", "connected")
WAITS = 5
SOCKET = "control.sock"
LOCK, LOG = "daemon.lock", "daemon.log"
SHARED = ("jobs", "sessions", "projects")
LINE = re.compile(r"\S+ +(?:\S+ +)?\d+ +\d+ +(?P<path>.*?) +(?P<own>\d+) +\S+ +(?P<other>\d+) *(?P<users>users:.*)?")
USER = re.compile(r'",pid=(\d+),fd=\d+\)')


def proven(window: int, session_id: str) -> bool:
    try:
        theirs = _folder(_service(window))
        ours = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        if theirs.samefile(ours) or any(_is_same(theirs / part, ours / part) for part in SHARED):
            return False
        return not (theirs / "jobs" / session_id[:8]).exists() and not any(each.name == f"{session_id}.jsonl" for each in theirs.glob("projects/*/*.jsonl"))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return False


def _service(window: int) -> int:
    said = subprocess.run(CONNECTED, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WAITS, check=True).stdout
    lines = [found for line in said.splitlines() if (found := LINE.fullmatch(line.strip()))]
    asks = {line["other"] for line in lines if str(window) in USER.findall(line["users"] or "")}
    services = {int(pid) for line in lines if line["own"] in asks and Path(line["path"]).name == SOCKET for pid in USER.findall(line["users"] or "")}
    if len(services) != 1:
        raise ValueError
    return services.pop()


def _folder(service: int) -> Path:
    process = processes.PROCESSES / str(service)
    if os.readlink(process / "ns/mnt") != os.readlink("/proc/self/ns/mnt") or not (process / "root").samefile("/"):
        raise ValueError
    folders = {path.parent for each in (process / "fd").iterdir() if (path := Path(os.readlink(each))).name == LOG and path.is_absolute()}
    if len(folders) != 1:
        raise ValueError
    folder = folders.pop()
    if json.loads((folder / LOCK).read_text(encoding="utf-8"))["pid"] != service:
        raise ValueError
    return folder


def _is_same(theirs: Path, ours: Path) -> bool:
    try:
        return theirs.samefile(ours)
    except FileNotFoundError:
        return False
