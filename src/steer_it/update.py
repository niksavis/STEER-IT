import ctypes
import fcntl
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from steer_it import beside
from steer_it.session import SourceError, not_started, private

TOOL = "steer-it"
PROGRAM = "steer"
SECONDS = 600
CHECK_SECONDS = 60
HERE = -100
EXCHANGE = 2
PROCESSES = Path("/proc")
NEXT = "-next"
KEEP_SECONDS = 3600
OWNER = "tools"
UV_INSTALL = "uv tool install --compile-bytecode"
AGAIN = "Start each STEER-IT program that runs again now: it can load parts of the new version."
KEEPS = "A STEER-IT program that runs keeps its version until you start it again."
COCKPIT = "To change the cockpit to a newer version: press q in it, then run steer again. Its sessions keep running."


class NoExchange(SourceError):
    pass


def run(source: str) -> int:
    try:
        print(_update(source))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _update(source: str) -> str:
    if beside.name():
        raise SourceError(f"steer update changes the installed STEER-IT, not {beside.name()}. Run it in a terminal outside {beside.name()}")
    if source.startswith("-"):
        raise SourceError("give the address or the file of the new version: steer update SOURCE")
    if not sys.platform.startswith("linux"):
        raise SourceError(f"steer update works on Linux. Here, stop your sessions and run: {UV_INSTALL} --force {source}")
    tools, programs = Path(_uv("dir")), Path(_uv("dir", "--bin"))
    place = tools / TOOL
    if not place.is_dir():
        raise SourceError(f"uv has no installed STEER-IT in {tools}. Install it first: {UV_INSTALL} {source}")
    versions = _versions()
    versions.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(versions / "lock", "w", encoding="utf-8", opener=private) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SourceError("another steer update runs. Wait for it, then try again") from None
        linked = place.is_symlink()
        try:
            return _replace(source, versions, place, programs)
        except NoExchange as error:
            raise SourceError(f"{error}. Nothing changed. Stop your sessions and run: {UV_INSTALL} --force {shlex.quote(source)}") from None
        except (SourceError, OSError, KeyboardInterrupt) as error:
            reason = "the update was stopped" if isinstance(error, KeyboardInterrupt) else error
            begun = f"\n{AGAIN}" if place.is_symlink() and not linked else ""
            raise SourceError(f"{reason}\nThe command steer still works. Run this again: steer update {shlex.quote(source)}{begun}") from None


def _replace(source: str, versions: Path, place: Path, programs: Path) -> str:
    before, linked = place.resolve(), place.is_symlink()
    new, version = _installed(source, versions, place)
    _name_programs(new, programs)
    _switch(place, new / TOOL)
    if before.parent.parent == versions:
        os.utime(before.parent)
    kept = _link(programs, place)
    _tidy(versions, place, {new, before.parent})
    return "\n".join([f"Updated to {version}. {KEEPS if linked else AGAIN}", COCKPIT, *kept])


def _versions() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share").resolve() / TOOL / "versions"


def _uv(*words: str, **extra: str) -> str:
    try:
        done = subprocess.run(["uv", "tool", *words], capture_output=True, text=True, env={**os.environ, **extra}, stdin=subprocess.DEVNULL, timeout=SECONDS)
    except OSError as error:
        raise SourceError(not_started("uv", error, "uv is not on PATH. STEER-IT is updated with uv: https://docs.astral.sh/uv/")) from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"uv gave no answer in {SECONDS} seconds") from None
    if done.returncode != 0:
        raise SourceError(f"uv tool {words[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def _installed(source: str, versions: Path, place: Path) -> tuple[Path, str]:
    new = Path(tempfile.mkdtemp(prefix=f"{datetime.now(UTC):%Y%m%dT%H%M%S}-", dir=versions))
    try:
        (new / OWNER).write_bytes(os.fsencode(place))
        _uv("install", "--compile-bytecode", "--", source, UV_TOOL_DIR=str(new), UV_TOOL_BIN_DIR=str(new / "bin"))
        if not (new / TOOL / "bin" / PROGRAM).is_file():
            raise SourceError(f"{source} is not STEER-IT")
        return new, _version(new / TOOL)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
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
        raise NoExchange(f"this computer cannot exchange two folders in one step ({os.strerror(ctypes.get_errno())})")


def _link(programs: Path, place: Path) -> list[str]:
    kept = []
    for program in sorted((place.resolve().parent / "bin").iterdir()):
        link, target = programs / program.name, place / "bin" / program.name
        if link.is_symlink() and os.readlink(link) == str(target):
            continue
        if os.path.lexists(link) and not (link.is_symlink() and Path(os.readlink(link)).parent == place / "bin"):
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


def _tidy(versions: Path, place: Path, keep: set[Path]) -> None:
    used, now = _commands(), time.time()
    for folder in versions.iterdir():
        if folder not in keep and _owner(folder) == os.fsencode(place) and now - folder.stat().st_mtime > KEEP_SECONDS and not any(f"{folder}/" in command for command in used):
            shutil.rmtree(folder, ignore_errors=True)


def _owner(folder: Path) -> bytes:
    try:
        return (folder / OWNER).read_bytes()
    except OSError:
        return b""


def _commands() -> list[str]:
    found = []
    for place in PROCESSES.glob("[0-9]*/cmdline"):
        try:
            found.append(os.fsdecode(place.read_bytes()))
        except OSError:
            continue
    return found
