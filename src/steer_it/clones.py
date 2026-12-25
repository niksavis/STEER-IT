import contextlib
import json
import os
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path

from steer_it import bundle
from steer_it.session import SourceError, ledger_write

LEDGER = bundle.LEDGER
RULES = {
    ".gitattributes": ("events-*.jsonl -text merge=union", "pending-*.jsonl -text merge=union"),
    ".gitignore": ("snapshot.jsonl", "checkpoint-*.jsonl", ".events.lock"),
}
SHARED = ("events-main.jsonl", "pending-main.jsonl")
DERIVED = ("snapshot.jsonl", "checkpoint-main.jsonl", ".events.lock")
SECONDS = 30


def ready(root: Path) -> bool:
    return not _owed(root)


def prepare(root: Path, record: Callable[[], str]) -> list[str]:
    owed = _owed(root)
    prefix = _prefix_of(record) if _own_folder(root) and not _has_prefix(root) else ""
    if not owed and not prefix:
        return []
    ledger_write(root)
    try:
        for name in owed:
            with contextlib.suppress(FileExistsError), open(root / LEDGER / name, "x", encoding="utf-8", newline="\n") as file:
                file.write("".join(f"{line}\n" for line in RULES[name]))
    except OSError as error:
        raise SourceError(f"STEER-IT cannot write the rules for Git in {LEDGER}: {error.strerror or type(error).__name__}") from None
    if prefix:
        bundle.answer(root, "config", "set", "prefix", prefix)
    said = [f"Git can now join the tasks that two computers add. Commit the folder {LEDGER}, so that each clone gets the rules."]
    if tracked := [str(LEDGER / name) for name in _tracked(root)]:
        said.append(f"Git holds files that the tracker makes again by itself. Before the commit, run: git rm --cached -- {shlex.join(tracked)}")
    return said


def _own_folder(root: Path) -> bool:
    folder = root / LEDGER
    return folder.is_dir() and folder.resolve() == root.resolve() / LEDGER and not bundle.vaulted(folder) and not os.path.lexists(folder / "redirect")


def _owed(root: Path) -> list[str]:
    if not _own_folder(root):
        return []
    met = {".gitattributes": _joined, ".gitignore": _ignored}
    return [name for name in RULES if not os.path.lexists(root / LEDGER / name) and not met[name](root)]


def _joined(root: Path) -> bool:
    said = _git(root, "check-attr", "-z", "merge", "--", *_places(SHARED)).split("\0")
    return said[2::3] == ["union"] * len(SHARED)


def _ignored(root: Path) -> bool:
    return _git(root, "check-ignore", "--no-index", "--", *_places(DERIVED)).splitlines() == _places(DERIVED)


def _tracked(root: Path) -> list[str]:
    patterns = [f":(glob){LEDGER}/{name}" for name in RULES[".gitignore"]]
    return sorted(Path(name).name for name in _git(root, "ls-files", "-z", "--", *patterns).split("\0") if name)


def _places(names: tuple[str, ...]) -> list[str]:
    return [str(LEDGER / name) for name in names]


def _git(root: Path, *words: str) -> str:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        return subprocess.run(["git", *words], cwd=root, env=clean, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=SECONDS, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _prefix_of(record: Callable[[], str]) -> str:
    with contextlib.suppress(SourceError):
        return record().partition("-")[0]
    return ""


def _has_prefix(root: Path) -> bool:
    try:
        held = json.loads((root / LEDGER / "template.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not isinstance(held, dict) or bool(held.get("prefix"))
