import ctypes
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from steer_it.session import SourceError, private

TOOL = "steer-it"
PROGRAM = "steer"
SECONDS = 600
CHECK_SECONDS = 60
HERE = -100
EXCHANGE = 2
PROCESSES = Path("/proc")
NEXT = "-next"
KEEP_SECONDS = 3600


def run(source: str) -> int:
    try:
        print(_update(source))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _update(source: str) -> str:
    if source.startswith("-"):
        raise SourceError("give the address or the file of the new version: steer update SOURCE")
    if not sys.platform.startswith("linux"):
        raise SourceError(f"steer update works on Linux. Here, stop your sessions and run: uv tool install --force {source}")
    tools, programs = Path(_uv("dir")), Path(_uv("dir", "--bin"))
    place = tools / TOOL
    if not place.is_dir():
        raise SourceError(f"uv has no installed STEER-IT in {tools}. Install it first: uv tool install {source}")
    versions = _versions()
    versions.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(versions / "lock", "w", encoding="utf-8", opener=private) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SourceError("another steer update runs. Wait for it, then try again") from None
        before = place.resolve()
        new, version = _installed(source, versions)
        _name_programs(new, programs)
        _switch(place, new / TOOL)
        if before.parent.parent == versions:
            os.utime(before.parent)
        kept = _link(programs, place)
        _tidy(versions, {new, before.parent})
    return "\n".join([f"Updated to {version}. A STEER-IT program that runs keeps its version until you start it again.", *kept])


def _versions() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share").resolve() / TOOL / "versions"


def _uv(*words: str, **extra: str) -> str:
    try:
        done = subprocess.run(["uv", "tool", *words], capture_output=True, text=True, env={**os.environ, **extra}, stdin=subprocess.DEVNULL, timeout=SECONDS)
    except FileNotFoundError:
        raise SourceError("uv is not on PATH. STEER-IT is updated with uv: https://docs.astral.sh/uv/") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"uv gave no answer in {SECONDS} seconds") from None
    if done.returncode != 0:
        raise SourceError(f"uv tool {words[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def _installed(source: str, versions: Path) -> tuple[Path, str]:
    new = Path(tempfile.mkdtemp(prefix=f"{datetime.now(UTC):%Y%m%dT%H%M%S}-", dir=versions))
    try:
        _uv("install", "--compile-bytecode", "--", source, UV_TOOL_DIR=str(new), UV_TOOL_BIN_DIR=str(new / "bin"))
        if not (new / TOOL / "bin" / PROGRAM).is_file():
            raise SourceError(f"{source} is not STEER-IT")
        return new, _version(new / TOOL)
    except BaseException as error:
        shutil.rmtree(new, ignore_errors=True)
        if isinstance(error, SourceError | OSError):
            raise SourceError(f"{error}\nNothing changed, and the version that you have still works. To try again: steer update {source}") from None
        raise


def _name_programs(new: Path, programs: Path) -> None:
    receipt = new / TOOL / "uv-receipt.toml"
    if receipt.is_file():
        receipt.write_text(receipt.read_text(encoding="utf-8").replace(f"{new / 'bin'}{os.sep}", f"{programs}{os.sep}"), encoding="utf-8")


def _version(folder: Path) -> str:
    try:
        done = subprocess.run([folder / "bin" / PROGRAM, "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=CHECK_SECONDS)
    except subprocess.TimeoutExpired:
        raise SourceError("the new version does not answer") from None
    if done.returncode != 0:
        raise SourceError(f"the new version does not run: {(done.stderr.strip().splitlines() or ['no reason given'])[-1]}")
    return done.stdout.strip()


def _switch(place: Path, target: Path) -> None:
    beside = place.with_name(f".{TOOL}{NEXT}")
    _clear(beside)
    beside.symlink_to(target)
    try:
        if place.is_symlink():
            os.replace(beside, place)
        else:
            _exchange(beside, place)
    finally:
        _clear(beside)


def _clear(beside: Path) -> None:
    if beside.is_symlink():
        beside.unlink()
    elif beside.exists():
        shutil.rmtree(beside)


def _exchange(one: Path, other: Path) -> None:
    system = ctypes.CDLL(None, use_errno=True)
    if not hasattr(system, "renameat2") or system.renameat2(HERE, os.fsencode(one), HERE, os.fsencode(other), EXCHANGE) != 0:
        raise SourceError(f"this computer cannot exchange two folders in one step ({os.strerror(ctypes.get_errno())}), so nothing changed. Stop your sessions and use uv tool install --force")


def _link(programs: Path, place: Path) -> list[str]:
    kept = []
    for program in sorted((place.resolve().parent / "bin").iterdir()):
        link, target = programs / program.name, place / "bin" / program.name
        if link.is_symlink() and os.readlink(link) == str(target):
            continue
        if link.exists() and not (link.is_symlink() and link.resolve().is_relative_to(place.resolve())):
            kept.append(f"Not changed, because it is not from STEER-IT: {link}")
            continue
        beside = link.with_name(f".{link.name}{NEXT}")
        beside.unlink(missing_ok=True)
        beside.symlink_to(target)
        os.replace(beside, link)
    for link in programs.iterdir():
        if link.is_symlink() and not link.exists() and Path(os.readlink(link)).parent == place / "bin":
            link.unlink()
    return kept


def _tidy(versions: Path, keep: set[Path]) -> None:
    used, now = _commands(), time.time()
    for folder in versions.iterdir():
        if folder.is_dir() and folder not in keep and now - folder.stat().st_mtime > KEEP_SECONDS and not any(f"{folder}/" in command for command in used):
            shutil.rmtree(folder, ignore_errors=True)


def _commands() -> list[str]:
    found = []
    for place in PROCESSES.glob("[0-9]*/cmdline"):
        try:
            found.append(os.fsdecode(place.read_bytes()))
        except OSError:
            continue
    return found
