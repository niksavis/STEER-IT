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
ATTRIBUTES, IGNORE = ".gitattributes", ".gitignore"
RULES = {
    ATTRIBUTES: {"events-main.jsonl": "events-*.jsonl -text merge=union", "pending-main.jsonl": "pending-*.jsonl -text merge=union"},
    IGNORE: {"snapshot.jsonl": "snapshot.jsonl", "checkpoint-main.jsonl": "checkpoint-*.jsonl", ".events.lock": ".events.lock"},
}
SHARED = tuple(str(LEDGER / name) for name in RULES[ATTRIBUTES])
DERIVED = tuple(str(LEDGER / name) for name in RULES[IGNORE])
ONLY_HERE = "info/exclude"
JOINS = f"Git can now join the tasks that two computers add. Commit the folder {LEDGER}, so that each clone gets the rules."
LONGEST_PREFIX = 12
NAMELESS = "work"
SECONDS = 30


def ready(root: Path) -> bool:
    return not _owed(root)


def prepare(root: Path, record: Callable[[], str], always: bool = False) -> list[str]:
    owed = _owed(root)
    prefix = _right_prefix(root, record) if owed or (_own_folder(root) and (always or not _held_prefix(root))) else ""
    if not owed and not prefix:
        return []
    ledger_write(root)
    if prefix:
        bundle.answer(root, "config", "set", "prefix", prefix)
    try:
        for name, lines in owed.items():
            _place(root / LEDGER / name, "".join(f"{line}\n" for line in lines))
    except OSError as error:
        raise SourceError(f"STEER-IT cannot write the rules for Git in {LEDGER}: {error.strerror or type(error).__name__}") from None
    if owed:
        return [JOINS]
    return [f"New tasks get ids that start with {prefix}-, as the orchestration record does.", *([] if _kept_out(_patterns(root)) else [f"Commit the folder {LEDGER}."])]


def inspect(root: Path, record: str) -> list[str]:
    said = prepare(root, lambda: record, always=True)
    if not _own_folder(root):
        return said
    if tracked := _tracked(root):
        said.append(f"Git holds files that the tracker makes again by itself. Before the next commit, run: git rm --cached -- {shlex.join(tracked)}")
    if (root / LEDGER / ATTRIBUTES).exists() and (lines := _missing_rules(root, ATTRIBUTES)):
        said.append(f"{LEDGER / ATTRIBUTES} is yours, so STEER-IT leaves it. Git can join the tasks of two computers when you add to it: {'; '.join(lines)}")
    return said


def _place(path: Path, text: str) -> None:
    fresh = path.with_name(f"{path.name}.{os.getpid()}.new")
    try:
        fresh.write_text(text, encoding="utf-8", newline="\n")
        if not os.path.lexists(path):
            fresh.replace(path)
    finally:
        fresh.unlink(missing_ok=True)


def _own_folder(root: Path) -> bool:
    folder = root / LEDGER
    return folder.is_dir() and folder.resolve() == root.resolve() / LEDGER and not bundle.vaulted(folder) and not os.path.lexists(folder / "redirect")


def _owed(root: Path) -> dict[str, list[str]]:
    if not _own_folder(root):
        return {}
    files = {name: _missing_rules(root, name) for name in RULES if not os.path.lexists(root / LEDGER / name)}
    return {name: lines for name, lines in files.items() if lines}


def _missing_rules(root: Path, name: str) -> list[str]:
    patterns = _patterns(root)
    if patterns is None or _kept_out(patterns):
        return []
    met = _merged(root) if name == ATTRIBUTES else patterns.keys()
    return [] if met is None else [line for file, line in RULES[name].items() if str(LEDGER / file) not in met]


def _kept_out(patterns: dict[str, str] | None) -> bool:
    return any(not (patterns or {}).get(place, "!").startswith("!") for place in SHARED)


def _merged(root: Path) -> set[str] | None:
    said = _git(root, "-c", f"core.attributesFile={os.devnull}", "check-attr", "-z", "merge", "--", *SHARED)
    if said is None:
        return None
    fields = said.split("\0")
    return {path for path, value in zip(fields[::3], fields[2::3], strict=False) if value != "unspecified"}


def _patterns(root: Path) -> dict[str, str] | None:
    places = "".join(f"{place}\0" for place in SHARED + DERIVED)
    said = _git(root, "-c", f"core.excludesFile={os.devnull}", "check-ignore", "--no-index", "--verbose", "-z", "--stdin", given=places)
    if said is None:
        return None
    fields = said.split("\0")
    return {path: pattern for source, pattern, path in zip(fields[::4], fields[2::4], fields[3::4], strict=False) if not source.endswith(ONLY_HERE)}


def _tracked(root: Path) -> list[str]:
    patterns = [f":(glob){LEDGER}/{line}" for line in RULES[IGNORE].values()]
    return sorted(name for name in (_git(root, "ls-files", "-z", "--", *patterns) or "").split("\0") if name)


def _git(root: Path, *words: str, given: str = "") -> str | None:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", *words], cwd=root, env=clean, input=given, capture_output=True, encoding="utf-8", errors="replace", timeout=SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode in (0, 1) else None


def _right_prefix(root: Path, record: Callable[[], str]) -> str:
    held = _held_prefix(root)
    if held and held != _from_the_folder_name(root):
        return ""
    with contextlib.suppress(SourceError):
        right = record().partition("-")[0]
        return right if right != held else ""
    return ""


def _from_the_folder_name(root: Path) -> str:
    kept = "".join(letter for letter in root.resolve().name.lower() if letter.isascii() and letter.isalnum())
    return kept.lstrip("0123456789")[:LONGEST_PREFIX] or NAMELESS


def _held_prefix(root: Path) -> object:
    try:
        held = json.loads((root / LEDGER / "template.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        return True
    return held.get("prefix") or "" if isinstance(held, dict) else True
