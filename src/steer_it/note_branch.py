import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from steer_it.session import SourceError

BRANCH = "refs/heads/steer-notes"
REMOTE = "shared"
MOST_BYTES = 2_000_000
MOST_FILES = 50
TRIES = 3
GIT_FOLDER = "git-"
WHO = {f"GIT_{role}_{what}": value for role in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "steer-it"), ("EMAIL", "steer-it@localhost"))}
QUIET = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never", "GIT_NO_LAZY_FETCH": "1", "TZ": "UTC", **WHO}
SETTINGS = {
    f"remote.{REMOTE}.fetch": f"+{BRANCH}*:{BRANCH}*",
    "gc.auto": "0",
    "maintenance.auto": "false",
}
NOT_REACHED = "Git cannot reach the shared repository from here now, or it asks for a sign-in"
NO_BRANCH = 1
LATE = "the shared repository did not answer in time"
NOT_WRITTEN = "Git could not write to the shared repository"
SAME_MOMENT = "other computers shared their notes at the same moment"

type Take = Callable[[dict[str, bytes], list[str]], dict[str, bytes]]


def exchange(folder: Path, address: str, stores: dict[str, str], own: set[str], known: set[str], take: Take, may_send: Callable[[], None], deadline: float) -> None:
    for left in folder.glob(f"{GIT_FOLDER}*"):
        shutil.rmtree(left, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=GIT_FOLDER, dir=folder, ignore_cleanup_errors=True) as name:
        place = Path(name)
        _git(place, deadline, "init", "-q", "--bare", "--template=")
        for key, value in {f"remote.{REMOTE}.url": address, **SETTINGS}.items():
            _git(place, deadline, "config", key, value)
        met = set()
        for _ in range(TRIES):
            if (parent := _once(place, stores, own, known, take, may_send, deadline)) is None:
                return
            met.add(parent)
    raise SourceError(NOT_WRITTEN if len(met) == 1 else SAME_MOMENT)


def _once(place: Path, stores: dict[str, str], own: set[str], known: set[str], take: Take, may_send: Callable[[], None], deadline: float) -> str | None:
    _git(place, deadline, "fetch", "-q", "--depth", "1", "--no-tags", "--no-write-fetch-head", f"--filter=blob:limit={MOST_BYTES}", REMOTE, why=NOT_REACHED, fine=(0, NO_BRANCH))
    parent = _git(place, deadline, "for-each-ref", "--format=%(objectname)", BRANCH).decode().strip()
    files, left_out = _files(place, parent, stores, own, known, deadline) if parent else ({}, [])
    mine = take(files, left_out)
    _git(place, deadline, "read-tree", parent or "--empty")
    entries = b""
    for name, content in mine.items():
        blob = _git(place, deadline, "hash-object", "-w", "--stdin", feed=content).decode().strip()
        entries += f"100644 {blob}\t{name}\n".encode()
    _git(place, deadline, "update-index", "--add", "--replace", "--index-info", feed=entries)
    tree = _git(place, deadline, "write-tree", "--missing-ok").decode().strip()
    if not mine or parent and tree == _git(place, deadline, "rev-parse", f"{parent}^{{tree}}").decode().strip():
        return None
    commit = _git(place, deadline, "commit-tree", tree, *(["-p", parent] if parent else []), "-m", "notes").decode().strip()
    may_send()
    return parent if _run(place, deadline, "push", "-q", REMOTE, f"{commit}:{BRANCH}") is None else None


def _files(place: Path, parent: str, stores: dict[str, str], own: set[str], known: set[str], deadline: float) -> tuple[dict[str, bytes], list[str]]:
    names = "|".join(f"{store}/[0-9a-f]{{16}}{re.escape(suffix)}" for store, suffix in stores.items())
    form = re.compile(rf"100644 blob ([0-9a-f]{{40,64}})\t({names})")
    listed = _git(place, deadline, "ls-tree", "-r", "-z", parent).decode("utf-8", "replace").split("\0")
    found = sorted((match for entry in listed if (match := form.fullmatch(entry))), key=lambda match: (match[2] not in known, match[2]))
    counts, chosen, left_out = dict.fromkeys(stores, 0), {}, []
    sizes = _git(place, deadline, "cat-file", "--batch-check=%(objectsize)", feed="".join(f"{match[1]}\n" for match in found).encode()).decode().splitlines()
    for match, size in zip(found, sizes, strict=True):
        store = match[2].partition("/")[0]
        if not size.isdigit() or int(size) > MOST_BYTES:
            left_out.append(f"{match[2]} is larger than 2 MB")
        elif match[2] in own:
            chosen[match[2]] = match[1]
        elif counts[store] >= MOST_FILES:
            left_out.append(f"{match[2]} is one more than {MOST_FILES} files")
        else:
            counts[store] += 1
            chosen[match[2]] = match[1]
    held = _git(place, deadline, "cat-file", "--batch=%(objectsize)", feed="".join(f"{blob}\n" for blob in chosen.values()).encode())
    files = {}
    for name in chosen:
        size, _, held = held.partition(b"\n")
        files[name], held = held[: int(size)], held[int(size) + 1 :]
    return files, left_out


def _git(place: Path, deadline: float, *words: str, feed: bytes = b"", why: str = "", fine: tuple[int, ...] = (0,)) -> bytes:
    if (said := _run(place, deadline, *words, feed=feed, fine=fine)) is None:
        raise SourceError(why or f"git {words[0]} did not work for the shared notes")
    return said


def _run(place: Path, deadline: float, *words: str, feed: bytes = b"", fine: tuple[int, ...] = (0,)) -> bytes | None:
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    if (left := deadline - time.monotonic()) <= 0:
        raise SourceError(LATE)
    try:
        process = subprocess.Popen(["git", *words], cwd=place, env={**kept, **QUIET}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise SourceError("git does not run here") from None
    try:
        said, _ = process.communicate(feed, timeout=left)
    except subprocess.TimeoutExpired:
        raise SourceError(LATE) from None
    finally:
        if process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            for pipe in (process.stdin, process.stdout):
                with contextlib.suppress(OSError):
                    pipe.close()
    return said if process.returncode in fine else None
