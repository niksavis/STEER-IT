import contextlib
import json
import os
import shlex
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from steer_it import bundle
from steer_it.session import SourceError, ledger_write
from steer_it.start_steps import RECORD_PREFIX

LEDGER = bundle.LEDGER
ATTRIBUTES, IGNORE = ".gitattributes", ".gitignore"
RULES = {
    ATTRIBUTES: {"events-main.jsonl": "events-*.jsonl -text merge=union", "pending-main.jsonl": "pending-*.jsonl -text merge=union"},
    IGNORE: {"snapshot.jsonl": "snapshot.jsonl", "checkpoint-main.jsonl": "checkpoint-*.jsonl", ".events.lock": ".events.lock"},
}
SHARED = tuple(str(LEDGER / name) for name in RULES[ATTRIBUTES])
LOGGED = tuple(RULES[ATTRIBUTES][name].partition(" ")[0] for name in RULES[ATTRIBUTES])
UNION = "union"
DERIVED = tuple(str(LEDGER / name) for name in RULES[IGNORE])
MARK = "# STEER-IT wrote this file."
COMMIT = f"Commit the folder {LEDGER}."
JOINS = "Git can now join the tasks that two computers add."
CLONES = "In each other clone that is there already, add a task or a comment with steer ledger, do what it prints and commit, all before the next pull. Make that pull with git pull --no-rebase."
OTHERS = f"Your own rules for Git decide how it joins the task logs in {LEDGER}, so STEER-IT leaves them. The tasks of two computers are both kept only when the rule for these files is merge=union."
LONGEST_PREFIX = 12
NAMELESS = "work"
LOGS = ("events-", "pending-", "checkpoint-")
SECONDS = 30


def ready(root: Path) -> bool:
    return not _owed(root)


def prepare(root: Path, record: Callable[[], str], chosen: str = "") -> list[str]:
    return [*_repair(root, record, chosen), *_faults(root)] if _own_folder(root) else []


def inspect(root: Path, record: str, chosen: str = "") -> list[str]:
    said = prepare(root, lambda: record, chosen)
    words = _two_words(root, lambda: record) if _own_folder(root) and not chosen else []
    return [*said, *(line for line in (*words, *_others(root)) if line not in said)]


def hints(root: Path) -> list[str]:
    return [*_faults(root), *_others(root)] if _own_folder(root) else []


def _faults(root: Path) -> list[str]:
    return [*_tracked_files(root), *_own_files(root)]


def _repair(root: Path, record: Callable[[], str], chosen: str) -> list[str]:
    owed = _owed(root)
    held = _held_prefix(root)
    prefix = _right_prefix(root, held, record) if not chosen else chosen if chosen != held else ""
    if not owed and not prefix:
        return []
    ledger_write(root)
    if prefix:
        bundle.answer(root, "config", "set", "prefix", prefix)
    try:
        for name, lines in owed.items():
            _place(root / LEDGER / name, "".join(f"{line}\n" for line in (MARK, *lines)))
    except OSError as error:
        raise SourceError(f"STEER-IT cannot write the rules for Git in {LEDGER}: {error.strerror or type(error).__name__}") from None
    said = [f"New tasks get ids that start with {prefix}-{'' if chosen else ', as the orchestration record does'}."] if prefix and held else _two_words(root, record) if owed and not chosen else []
    if _outside(root, _patterns(root)):
        return [*said, *([f"{LEDGER / IGNORE} now keeps files out of Git that the tracker makes again by itself."] if owed else [])]
    others = _others(root)
    news = [JOINS] if owed and not others and not _faults(root) else []
    return [*said, *news, COMMIT, *([CLONES] if owed else []), *others, *_hidden_rules(root, list(owed))]


def _two_words(root: Path, record: Callable[[], str]) -> list[str]:
    held, right = _held_prefix(root), _named(record).partition("-")[0]
    if not held or not isinstance(held, str) or right in ("", held):
        return []
    place = shlex.quote(str(root)) if str(root).isprintable() else "FOLDER"
    return [f"New tasks get ids that start with {held}-, but the id of the orchestration record starts with {right}-. If you did not choose {held}, run: steer workspace init {place} --prefix {right}"]


def _hidden_rules(root: Path, names: list[str]) -> list[str]:
    places = [str(LEDGER / name) for name in names]
    patterns = _patterns(root, places) or {} if places else {}
    hidden = [place for place in places if not patterns.get(place, "!").startswith("!")]
    return [f"A rule of yours keeps new files there out of Git. Go to the folder of the workspace, and before the next commit run: git add --force -- {shlex.join(hidden)}"] if hidden else []


def _others(root: Path) -> list[str]:
    patterns = _patterns(root)
    if patterns is None or _outside(root, patterns):
        return []
    held = _attributes(root)
    return [OTHERS] if any(held.get(place, {}).get("merge", UNION) != UNION for place in SHARED) else []


def _tracked(root: Path, lines: Iterable[str]) -> list[str]:
    patterns = [f":(glob){LEDGER}/{line}" for line in lines]
    return sorted(name for name in (_git(root, "ls-files", "-z", "--", *patterns) or "").split("\0") if name)


def _tracked_files(root: Path) -> list[str]:
    tracked = _tracked(root, RULES[IGNORE].values())
    if not tracked:
        return []
    loose = sorted({pattern for pattern in (_patterns(root, tracked) or {}).values() if pattern.startswith("!")})
    first = f" First take these rules out of your ignore file, or Git adds the files again: {'; '.join(loose)}." if loose else ""
    return [f"Git holds files that the tracker makes again by itself, and two computers cannot join them.{first} Go to the folder of the workspace, and before the next commit run: git rm --cached --force -- {shlex.join(tracked)}"]


def _own_files(root: Path) -> list[str]:
    owed = {name: _missing_rules(root, name) for name in RULES if os.path.lexists(root / LEDGER / name)}
    return [f"{LEDGER / name} is yours, so STEER-IT leaves it. Git can join the tasks of two computers when you add to it: {'; '.join(lines)}" for name, lines in owed.items() if lines]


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
    if patterns is None:
        return []
    if name == IGNORE:
        return [line for file, line in RULES[name].items() if not _decided(patterns.get(str(LEDGER / file), "!"), line)]
    if _outside(root, patterns):
        return []
    held = _attributes(root)
    return [line.replace(" -text", "") if "text" in held[str(LEDGER / file)] else line for file, line in RULES[name].items() if "merge" not in held.get(str(LEDGER / file), {"merge": ""})]


def _decided(pattern: str, line: str) -> bool:
    return not pattern.startswith("!") or pattern.rpartition("/")[2].removeprefix("!") == line


def _outside(root: Path, patterns: dict[str, str] | None) -> bool:
    return all(not (patterns or {}).get(place, "!").startswith("!") for place in SHARED) and not _tracked(root, LOGGED)


def _attributes(root: Path) -> dict[str, dict[str, str]]:
    said = _shared_git(root, "-c", f"core.attributesFile={os.devnull}", "check-attr", "-z", "merge", "text", "--", *SHARED)
    fields = (said or "").split("\0")
    held: dict[str, dict[str, str]] = {}
    for path, name, value in zip(fields[::3], fields[1::3], fields[2::3], strict=False):
        held.setdefault(path, {}).update({name: value} if value not in ("unspecified", "auto") else {})
    return held


def _patterns(root: Path, places: Iterable[str] = SHARED + DERIVED) -> dict[str, str] | None:
    given = "".join(f"{place}\0" for place in places)
    said = _shared_git(root, "-c", f"core.excludesFile={os.devnull}", "check-ignore", "--no-index", "--verbose", "-z", "--stdin", given=given)
    if said is None:
        return None
    fields = said.split("\0")
    return dict(zip(fields[3::4], fields[2::4], strict=False))


def _shared_git(root: Path, *words: str, given: str = "") -> str | None:
    top = (_git(root, "rev-parse", "--show-toplevel") or "").removesuffix("\n")
    if not top:
        return None
    with contextlib.suppress(OSError), tempfile.TemporaryDirectory(prefix="steer-it-") as empty:
        if _git(root, "init", "--quiet", "--bare", "--template=", empty) is not None:
            return _git(root, f"--git-dir={empty}", f"--work-tree={top}", "-c", "core.bare=false", *words, given=given)
    raise SourceError(f"STEER-IT cannot write the rules for Git in {LEDGER}, because it cannot make a temporary folder")


def _git(root: Path, *words: str, given: str = "") -> str | None:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", *words], cwd=root, env=clean, input=given, capture_output=True, encoding="utf-8", errors="replace", timeout=SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode in (0, 1) else None


def refuse_guess(root: Path, prefix: str, record: Callable[[], str]) -> None:
    if _own_folder(root) and (right := _right_prefix(root, prefix, record)):
        raise SourceError(
            f"STEER-IT refuses the prefix {prefix}: the tracker takes this word from the name of the folder by itself, so STEER-IT would change it back to {right} at the next write. "
            f"Keep {right}, or choose another word"
        )


def _right_prefix(root: Path, held: object, record: Callable[[], str]) -> str:
    if held and (_settled(root) or not _guessed(root, held)):
        return ""
    right = _named(record).partition("-")[0] or _earlier_prefix(root)
    return right if right != held else ""


def prefix_here(root: Path) -> str:
    if not _own_folder(root):
        return ""
    held = _held_prefix(root)
    return _right_prefix(root, held, lambda: "") or (held if isinstance(held, str) else "")


def _earlier_prefix(root: Path) -> str:
    found = {record.partition("-")[0] for record, _ in _heads(root)}
    return found.pop() if len(found) == 1 else ""


def _named(record: Callable[[], str]) -> str:
    with contextlib.suppress(SourceError):
        return record()
    return ""


def _settled(root: Path) -> bool:
    for name in RULES:
        with contextlib.suppress(OSError, ValueError):
            if MARK in (root / LEDGER / name).read_text(encoding="utf-8").splitlines():
                return True
    return False


def _guessed(root: Path, held: object) -> bool:
    return held == _derived(root.resolve().name) or any(held == _derived(name) and not record.startswith(f"{held}-") for record, name in _heads(root))


def _heads(root: Path) -> Iterator[tuple[str, str]]:
    for place in sorted((root / LEDGER).glob("*.jsonl")):
        if not place.name.startswith(LOGS) or not place.is_file():
            continue
        with contextlib.suppress(OSError), place.open("rb") as lines:
            for line in lines:
                if RECORD_PREFIX.encode() not in line:
                    continue
                with contextlib.suppress(ValueError, RecursionError, AttributeError):
                    event = json.loads(line)
                    title = (event.get("payload") or {}).get("title") or (event.get("fields") or {}).get("title")
                    if isinstance(title, str) and title.startswith(RECORD_PREFIX):
                        yield str(event.get("record")), title.removeprefix(RECORD_PREFIX).strip()


def _derived(name: str) -> str:
    kept = "".join(letter for letter in name.lower() if letter.isascii() and letter.isalnum())
    return kept.lstrip("0123456789")[:LONGEST_PREFIX] or NAMELESS


def _held_prefix(root: Path) -> object:
    try:
        held = json.loads((root / LEDGER / "template.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        return True
    return held.get("prefix") or "" if isinstance(held, dict) else True
