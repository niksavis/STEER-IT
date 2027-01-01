import os
import re
import subprocess
import textwrap
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from steer_it import bundle, facts, goals, lessons, note_lines, reach, resolver
from steer_it.memory_place import NotThere
from steer_it.session import SourceError

NOTES, LESSONS, GOALS, RECORDS, COMMITS = "notes", "lessons", "goals", "records", "commits"
PERSONAL = "personal, not project memory"
NO_GOAL = "no goal is stored in this workspace"
PASSAGE = 600
GIT_SECONDS = 20
MOST_COMMITS = 500
OPEN, WORKED_ON, CLOSED = "open", "in progress", "closed"
NAMED = re.compile(r"\(([a-z][a-z0-9]*-[a-z0-9]+(?:\.[a-z0-9]+)*)\)\s*$")
BYTECODE = {"PYTHONDONTWRITEBYTECODE": "1"}
OFFLINE = {"GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
LOG = ("git", "--literal-pathspecs", "log", "--follow", "--no-show-signature", f"--max-count={MOST_COMMITS}", "-z", "--format=%h%x1f%aI%x1f%an%x1f%B", "--")


@dataclass(frozen=True)
class Passage:
    kind: str
    date: str
    writer: str | None
    text: str
    more: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Item:
    source: str
    id: str
    passages: tuple[Passage, ...]
    title: str = ""
    more: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Tracker:
    key: str
    root: Path
    names: tuple[str, ...]
    prefix: str
    prefixes: frozenset[str]

    def listed(self, entries: Iterable[dict]) -> list[dict]:
        return [entry for entry in entries if not self.prefixes or project(entry) in self.prefixes]


def notes(store: str) -> tuple[list[Item], int]:
    try:
        lines = facts._text(facts.path(store)).splitlines()
        found = [_note(identity, note, store == facts.PRIVATE) for identity, note in facts._facts([store]).items()]
    except SourceError:
        raise SourceError("a file with notes cannot be opened") from None
    return found, sum(bool(line.strip()) and note_lines._fields(line) is None for line in lines)


def removed_notes(store: str) -> int:
    return sum(bool(note.get("removed")) for note in facts._read(store).values())


def _note(identity: str, note: dict, private: bool) -> Item:
    day, doubt = facts._review(note), facts._held(note)
    state = "doubtful" if doubt else "past its review date" if facts._stale(note) else "in date" if day else "no review date"
    more = {"state": state, "review": day, "doubt": doubt, "from": note["source"], "private": private and PERSONAL}
    return Item(NOTES, identity, (Passage(note.get("kind", facts.KINDS[0]), note["date"], facts._writer(note.get("by")), note["text"]),), more=_filled(more))


def open_lessons() -> list[Item]:
    try:
        return [_lesson(lesson) for lesson in lessons._open_lessons(lessons._root(Path.cwd()), [])]
    except (lessons.NoLessons, resolver.NoWorkspace) as error:
        raise NotThere(str(error)) from None
    except (ValueError, KeyError, AttributeError, TypeError):
        raise SourceError("a line of the lessons file is damaged") from None


def _lesson(lesson: dict) -> Item:
    text = "\n".join(f"{name}: {lesson[name]}" for name in lessons.FIELDS[:3] if lesson.get(name))
    more = _filled({"state": "open", "private": PERSONAL, "record": lesson.get("record"), "scope": lesson.get("scope")})
    return Item(LESSONS, str(lesson["id"]), (Passage("lesson", str(lesson.get("time", "")), str(lesson.get("member", "")), text),), more=more)


def tracker() -> Path:
    root, _ = reach.tracker(Path.cwd())
    if not reach.holds(root):
        raise NotThere("this folder has no tracker")
    return root


def of_folder() -> list[Tracker]:
    return _grouped([tracker()])


def of_workspace() -> list[Tracker]:
    return _grouped(filter(_may_hold, _workspace_folders())) or of_folder()


def with_another_tracker(asked: list[Tracker]) -> list[str]:
    known = {each.key for each in asked}
    try:
        folders = _workspace_folders()
    except SourceError:
        return []
    return [name for each in _grouped(filter(_may_hold, folders)) if each.key not in known for name in each.names]


def in_workspace_folder() -> bool:
    here = Path.cwd().resolve()
    try:
        root = resolver.workspace(here).resolve()
    except resolver.NoWorkspace, resolver.OldWorkspace:
        return False
    if here != root and resolver.repository(bundle.home(here)) != resolver.repository(root):
        return False
    return not any(here.is_relative_to(folder) for folder in _workspace_folders()[1:])


def _workspace_folders() -> list[Path]:
    root = resolver.workspace(Path.cwd())
    return [root.resolve(), *((root / path).resolve() for path in resolver.projects(root))]


def _may_hold(folder: Path) -> bool:
    try:
        return reach.holds(folder)
    except OSError:
        return True


def _grouped(folders: Iterable[Path]) -> list[Tracker]:
    held: dict[str, list[tuple[Path, str]]] = {}
    for folder in folders:
        vault, prefix = _vault(folder)
        held.setdefault(vault or str(folder), []).append((folder, prefix))
    return [Tracker(key, group[0][0], tuple(folder.name for folder, _ in group), group[0][1], frozenset(prefix for _, prefix in group if prefix)) for key, group in held.items()]


def _vault(folder: Path) -> tuple[str, str]:
    try:
        named = tomllib.loads((folder / bundle.CONFIG).read_text(encoding="utf-8"))
        return named["vault"].rstrip("/").removesuffix(".git"), named["prefix"]
    except (OSError, ValueError, KeyError, AttributeError):
        return "", ""


def project(entry: dict) -> str:
    return entry["id"].partition("-")[0]


def read_tracker(root: Path, every: bool = False) -> dict:
    if bundle.home(root) != root:
        raise SourceError("STEER-IT cannot open this folder")
    return bundle.answer(root, *(bundle.EVERY_TEXT if every else bundle.TEXTS), extra=BYTECODE)


def records(entries: Iterable[dict]) -> list[Item]:
    return [_record(entry) for entry in entries if not goals.is_marked(entry)]


def _record(entry: dict) -> Item:
    fields, dates = entry["fields"], entry["dates"]
    result = str(fields.get("close_reason") or "")
    first = next(iter(passages(result)), "")
    more = {
        "state": _state(entry),
        "result": first if first == result.strip() else f"{first} …",
        "replaced_by": fields.get("superseded_by"),
    }
    said = "\n".join(str(fields[name]) for name in ("description", "acceptance_criteria", "requirements") if fields.get(name))
    found = [Passage("description", dates["created"] or "", entry["writer"], text) for text in passages(said) or [""]]
    found += [Passage("result", dates["closed"] or "", entry["closer"], text) for text in passages(result)]
    for comment in entry["comments"]:
        found += [Passage("comment", comment["at"], comment["writer"], text, {"comment": comment["seq"]}) for text in passages(comment["text"])]
    return Item(RECORDS, entry["id"], tuple(found), str(fields.get("title") or ""), _filled(more))


def _state(entry: dict) -> str:
    status = str(entry["status"] or OPEN).replace("_", " ")
    if status == CLOSED:
        return str(entry["fields"].get("close_resolution") or CLOSED)
    return WORKED_ON if status == OPEN and entry["claimed"] else status


def workspace_goals(held: dict[Path, dict]) -> tuple[list[Item], int]:
    try:
        root = resolver.workspace(Path.cwd())
    except resolver.NoWorkspace as error:
        raise NotThere(str(error)) from None
    if not reach.holds(root):
        raise NotThere("the workspace has no tracker, so it has no goals")
    read = held[root] if root in held else read_tracker(root)
    entries = read["records"]
    history = goals.joined(comment for entry in entries if goals.is_marked(entry) for comment in entry["comments"])
    unreadable = history.unreadable + read["damaged"]
    if not history.goals and not unreadable:
        raise NotThere(NO_GOAL)
    return [_goal(one) for one in history.goals], unreadable


def _goal(one: goals.Goal) -> Item:
    now = one.now
    text = "\n".join(filter(None, (now.text, now.next and f"next: {now.next}")))
    more = {"state": one.state, "reason": now.reason, "project": now.project, "records": list(now.records), "versions": len(one.versions) if one.is_split else None}
    return Item(GOALS, one.id, (Passage("goal", now.at, now.writer, text),), now.title, _filled(more))


def commits(path: str) -> list[Item]:
    found = _logged([*LOG, path], "Git cannot read the commits of this file. Name a file of the repository in this folder")
    if not found:
        raise SourceError("no commit holds this file. Look at its name")
    return found


def all_commits(top: Path) -> list[Item]:
    return _logged(["git", "-C", str(top), *(word for word in LOG[1:-1] if word not in ("--follow", f"--max-count={MOST_COMMITS}"))], "Git cannot read the commits of this project")


def _logged(command: list[str], failed: str) -> list[Item]:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=GIT_SECONDS, env=clean | OFFLINE)
    except subprocess.TimeoutExpired:
        raise SourceError(f"Git gave no answer in {GIT_SECONDS} seconds") from None
    except OSError:
        raise SourceError("Git does not run here") from None
    if done.returncode:
        raise SourceError(failed)
    return [_commit(*entry.split("\x1f", 3)) for entry in done.stdout.split("\0") if entry]


def _commit(name: str, date: str, writer: str, message: str) -> Item:
    subject, _, body = message.strip().partition("\n")
    named = NAMED.search(subject)
    return Item(COMMITS, name, tuple(Passage("commit", date, writer, text) for text in passages(body) or [""]), subject, _filled({"record": named and named[1]}))


def passages(text: str) -> list[str]:
    return list(_passages(text))


def _passages(text: str) -> Iterator[str]:
    held = ""
    for line in text.strip().splitlines():
        for part in [line] if len(line) <= PASSAGE else textwrap.wrap(line, PASSAGE):
            if held and len(held) + len(part) >= PASSAGE:
                yield held
                held = ""
            held = f"{held}\n{part}" if held else part.strip()
    if held.strip():
        yield held


def _filled(more: dict[str, object]) -> dict[str, object]:
    return {name: value for name, value in more.items() if value}
