import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from steer_it import beside, version
from steer_it.session import PROGRAMS, SourceError, state_folder

FOLDER = "program"
FILE = "about.json"
FROM_SOURCE = "from source"
SECONDS = 10
COMMIT = re.compile(r"[0-9a-f]{7,64}")
NOT_SHOWN = re.compile(r"[^A-Za-z0-9 .:+-]")
PACKAGE = Path(__file__).resolve().parent
PROGRAM = """\
#!/bin/sh
'''exec' {python} -P "$0" "$@"
' '''
import os
import sys

sys.path.insert(0, {parent!r})
os.environ[{variable!r}] = {name!r}
from steer_it.cli import main

sys.exit(main())
"""


@dataclass(frozen=True)
class Build:
    version: str
    build: str
    code: str
    package: str

    @property
    def shown(self) -> str:
        return shown(asdict(self))


def this() -> Build:
    files = sorted(place for place in PACKAGE.rglob("*") if place.is_file() and "__pycache__" not in place.parts)
    code = hashlib.sha256()
    for place in files:
        code.update(f"{place.relative_to(PACKAGE)}\0".encode() + hashlib.sha256(place.read_bytes()).digest())
    newest = datetime.fromtimestamp(max(place.stat().st_mtime for place in files), UTC)
    build = " of ".join(part for part in (_commit(), f"{newest:%Y-%m-%d %H:%M} UTC") if part)
    return Build(version.number() or FROM_SOURCE, build, code.hexdigest(), str(PACKAGE))


def shown(held: dict) -> str:
    return NOT_SHOWN.sub("", f"STEER-IT {held.get('version') or 'of an unknown version'}  build {held.get('build') or 'unknown'}")


def line(build: Build) -> str:
    return f"TEST  {beside.name()}  {build.shown}"


def place() -> Path:
    return state_folder() / FOLDER


def program() -> Path:
    return place() / PROGRAMS[0]


def read() -> dict:
    try:
        held = json.loads((place() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def told() -> str:
    before = read().get("before") if beside.name() else None
    if not isinstance(before, dict):
        return ""
    return f"{beside.name()} was here before: {shown(before)}, opened {NOT_SHOWN.sub('', str(before.get('opened')))}. It goes on with the state that this one left"


def write(build: Build) -> None:
    before = {key: held.get(key) for key in ("version", "build", "opened")} if (held := read()) else None
    about = {**asdict(build), "opened": f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC", "before": before}
    python = Path(sys.executable)
    text = PROGRAM.format(python=shlex.quote(str(python.parent.resolve() / python.name)), parent=str(PACKAGE.parent), variable=beside.VARIABLE, name=beside.name())
    try:
        place().mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in PROGRAMS:
            _put(name, text, 0o700)
        _put(FILE, json.dumps(about, indent=2) + "\n", 0o600)
    except OSError as error:
        raise SourceError(f"STEER-IT cannot write in {place()}: {error.strerror or type(error).__name__}") from None


def given() -> dict[str, str]:
    if not beside.name():
        return {}
    kept = [part for part in os.environ.get("PATH", os.defpath).split(os.pathsep) if part != str(place())]
    return {beside.VARIABLE: beside.name(), "PATH": os.pathsep.join([str(place()), *kept])}


def hand_over(arguments: list[str]) -> None:
    if not beside.name() or Path(os.path.abspath(sys.argv[0])).parent == place() or read().get("package") in (None, str(PACKAGE)):
        return
    with contextlib.suppress(OSError):
        os.execv(program(), [str(program()), *arguments])


def _put(name: str, text: str, mode: int) -> None:
    handle, part = tempfile.mkstemp(dir=place(), prefix=f".{name}-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.chmod(part, mode)
        os.replace(part, place() / name)
    finally:
        Path(part).unlink(missing_ok=True)


def _commit() -> str:
    for source in PACKAGE.parent.glob("steer_it-*.dist-info/direct_url.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            if COMMIT.fullmatch(commit := json.loads(source.read_text(encoding="utf-8"))["vcs_info"]["commit_id"]):
                return commit[:7]
    root = PACKAGE.parents[1]
    if not (root / ".git").exists() or not COMMIT.fullmatch(commit := _asked(root, "rev-parse", "--short=7", "HEAD")):
        return ""
    return commit + ("+changes" if _asked(root, "status", "--porcelain", "--", str(PACKAGE)) else "")


def _asked(root: Path, *words: str) -> str:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *words], capture_output=True, text=True, env=clean, stdin=subprocess.DEVNULL, timeout=SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""
