import contextlib
import json
import os
import re
import secrets
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from steer_it import caller, facts, memory_door, memory_index, memory_sources, note_command, resolver
from steer_it.memory_door import Known, judge
from steer_it.memory_place import NotThere, Project, of
from steer_it.memory_sources import Item, Passage
from steer_it.session import SourceError

ENTRIES = "project memory"
KINDS = ("decision", "lesson", "reason", "trial")
IN_FORCE = "in force"
LONGEST = 1500
RECORD = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.[a-z0-9]+)*")
IDENTITY = re.compile(r"[0-9a-f]{8}")
CLOSED = "Codex and Copilot can read the project memory with steer memory ask, but this command is closed to them"
ONLY_A_PERSON = "Only a person at a terminal can read and release them. No text is shown here"


@dataclass(frozen=True)
class Held:
    items: list[Item]
    damaged: int
    failing: list[str]
    waiting: int


def add(kind: str, text: str, record: str | None = None, file: str | None = None, replaces: str | None = None) -> int:
    return _done(lambda: _add(kind, text, record, file, replaces))


def remove(identity: str) -> int:
    return _done(lambda: _remove(identity))


def check() -> int:
    return _done(_check)


def release(identity: str | None = None) -> int:
    return _done(lambda: _release(identity))


def _done(action: Callable[[], str]) -> int:
    def run() -> str:
        if facts._codex_or_copilot():
            raise SourceError(CLOSED)
        return "".join(sign if sign == "\n" or sign.isprintable() else " " for sign in action())

    return facts._print(run)


def _add(kind: str, text: str, record: str | None, file: str | None, replaces: str | None) -> str:
    text = text.strip()
    if not any(sign.isalpha() for sign in text) or len(text) > LONGEST:
        raise SourceError(f"nothing was written: the text needs a word and at most {LONGEST} signs")
    if record is not None and not RECORD.fullmatch(record):
        raise SourceError("nothing was written: --record takes the id of a record, such as demo-cb7so")
    project = of(Path.cwd())
    if record is not None and not _is_a_record(record):
        raise SourceError("nothing was written: --record takes the id of a record in the tracker of this project")
    if replaces is not None and replaces not in read(project.entries)[0]:
        raise SourceError("nothing was written: --replaces takes the id of an entry in this project memory")
    entry = {"kind": kind, "text": text, "date": datetime.now(UTC).strftime("%Y-%m-%d"), "by": note_command.writer().get("who", "")}
    entry |= {"record": record, "replaces": replaces} | (_place(project, file) if file is not None else {})
    entry = {name: value for name, value in entry.items() if value}
    known = memory_door.known(project.top)
    verdict = judge(text, known)
    if refused := _refused(entry, known):
        raise SourceError(f"nothing was written: the text holds {_listed(refused)}. Say it without that, and add it again")
    identity = _new(project)
    if verdict.doubts:
        _append(project.waiting, identity, entry | {"why": list(verdict.doubts)})
        return f"{identity} is a personal note and not in the project memory, because the text holds {_listed(verdict.doubts)}. The person can move it there with: steer memory release. Do not wait for that. To leave the doubt out, say it in other words and add it again."
    _append(project.entries, identity, entry)
    return f"{identity} is in the memory of the project {project.name}"


def _refused(entry: dict, known: Known) -> tuple[str, ...]:
    return tuple(dict.fromkeys([*judge(entry["text"], known).refused, *([memory_door.DENIED] if _denied(entry, known) else [])]))


def _denied(entry: dict, known: Known) -> bool:
    return bool(memory_door.denied_in("\n".join(entry.get(name) or "" for name in ("text", "record", "file")), known))


def _is_a_record(record: str) -> bool:
    try:
        [one] = memory_sources.of_folder()
    except NotThere:
        return False
    return any(entry["id"] == record for entry in one.listed(memory_sources.read_tracker(one.root)["records"]))


def _place(project: Project, file: str) -> dict[str, str]:
    try:
        [name] = memory_door.git(Path.cwd(), "--literal-pathspecs", "ls-files", "--full-name", "--error-unmatch", "--", file)
        commit = "".join(memory_door.git(project.top, "--literal-pathspecs", "log", "-1", "--format=%h", "--", name))
        if not commit:
            raise ValueError(name)
    except (SourceError, ValueError):
        raise SourceError("nothing was written: --file takes one file that is in a commit of this project") from None
    return {"file": name, "commit": commit}


def _listed(rules: tuple[str, ...]) -> str:
    return " and ".join(rules)


def _new(project: Project) -> str:
    taken = {*read(project.entries)[0], *read(project.waiting)[0]}
    return next(identity for identity in iter(lambda: secrets.token_hex(4), "") if identity not in taken)


def _remove(identity: str) -> str:
    project = of(Path.cwd())
    with _both(project) as files:
        gone = [_dropped(store, file, identity) for store, file in files.items()]
    if not any(gone):
        raise SourceError("this project memory has no entry and no waiting note with this id")
    return f"Deleted: {identity}. The file holds its id and no text"


def _release(identity: str | None) -> str:
    project = of(Path.cwd())
    waiting = read(project.waiting)[0]
    if not caller.find().person:
        raise SourceError(f"{len(waiting)} notes wait. {ONLY_A_PERSON}")
    if identity is None:
        lines = [f"{each}  {note['date']}  {note['kind']}  {' '.join(note['text'].split())}\n    waits because it holds {_listed(tuple(note.get('why', ())))}" for each, note in waiting.items()]
        return "\n".join([*lines, "", "Move one into the project memory: steer memory release ID", "Delete one: steer memory remove ID"]) if lines else "No note waits"
    known = memory_door.known(project.top)
    with _both(project) as files:
        waiting = _in(files[project.waiting])
        if identity not in waiting:
            raise SourceError("no note with this id waits in this project")
        note = {name: value for name, value in waiting[identity].items() if name not in ("why", "id")}
        if refused := _refused(note, known):
            raise SourceError(f"the note stays where it is: it holds {_listed(refused)}. Add it again without that, and delete this one with: steer memory remove {identity}")
        if identity not in _in(files[project.entries]):
            _saved(files[project.entries], {"id": identity, **note, "released": True})
        _dropped(project.waiting, files[project.waiting], identity)
    return f"{identity} is in the memory of the project {project.name} now"


def _check() -> str:
    project = of(Path.cwd())
    known = memory_door.known(project.top)
    found, doubts, lines = {}, Counter(), []
    for identity, entry in read(project.entries)[0].items():
        if (refused := _refused(entry, known)) and _set_aside(project, entry, refused):
            lines.append(f"{ENTRIES} {identity}: {_listed(refused)}. It is out of the project memory now, as a personal note")
    for store, name in ((project.entries, ENTRIES), (project.waiting, "waiting notes")):
        lines += [f"{name}: {damaged} damaged lines, not checked"] if (damaged := read(store)[1]) else []
    for source, items in _sources(project):
        found |= {source: len(items)} if isinstance(items, list) else {}
        for item in items if isinstance(items, list) else []:
            verdict = judge("\n".join([item.title, *(passage.text for passage in item.passages)]), known)
            lines += [f"{source} {item.id}: {_listed(verdict.refused)}"] if verdict.refused else []
            doubts.update({source: 1} if verdict.doubts and not verdict.refused else {})
        lines += [f"{source}: not checked, {items}"] if isinstance(items, str) else []
    lines += [code] if (code := memory_index.dropped_when_old(project, known)) else []
    unsure = "".join(f", and {count} {source} hold a doubtful word" for source, count in doubts.items())
    waiting = len(read(project.waiting)[0])
    return "\n".join([*lines, f"Checked: {', '.join(f'{count} {source}' for source, count in found.items()) or 'no records'} and {len(read(project.entries)[0])} entries{unsure}. {waiting} notes wait for steer memory release. Nothing outside the project memory was changed."])


def _set_aside(project: Project, entry: dict, refused: tuple[str, ...]) -> bool:
    with _both(project) as files:
        if _in(files[project.entries]).get(entry["id"]) != entry:
            return False
        _saved(files[project.waiting], entry | {"why": list(refused)})
        return _dropped(project.entries, files[project.entries], entry["id"])


def _sources(project: Project) -> Iterator[tuple[str, list[Item] | str]]:
    held = {}

    def records() -> list[Item]:
        [one] = memory_sources.of_folder()
        held[one.root] = memory_sources.read_tracker(one.root)
        return memory_sources.records(one.listed(held[one.root]["records"]))

    reads = {
        memory_sources.RECORDS: records,
        memory_sources.COMMITS: lambda: memory_sources.all_commits(project.top),
        memory_sources.GOALS: lambda: memory_sources.workspace_goals(held)[0] if memory_sources.in_workspace_folder() or not resolver.workspaces(project.top) else "run steer memory check in the folder of the workspace for them",
    }
    for source, action in reads.items():
        try:
            yield source, action()
        except NotThere:
            continue
        except (SourceError, OSError) as error:
            yield source, str(error) if isinstance(error, SourceError) else error.strerror or type(error).__name__


def held(project: Project, closed: bool) -> Held:
    entries, damaged = read(project.entries)
    known = Known(denied=memory_door.denied(project.top)) if entries else Known()
    failing = [identity for identity, entry in entries.items() if _denied(entry, known)]
    replaced = {entry["replaces"]: identity for identity, entry in entries.items() if entry.get("replaces")}
    shown = [_item(project, identity, entry, replaced.get(identity)) for identity, entry in entries.items() if identity not in failing]
    return Held(shown, damaged, failing, 0 if closed else len(read(project.waiting)[0]))


def _item(project: Project, identity: str, entry: dict, replaced: str | None) -> Item:
    more = {"state": "replaced" if replaced else IN_FORCE, "replaced_by": replaced, "project": project.name, **{name: entry.get(name) for name in ("record", "file", "commit", "replaces")}}
    text = Passage(entry["kind"], entry["date"], facts.WRITERS.get(entry.get("by", ""), facts.UNSEEN), entry["text"])
    return Item(ENTRIES, identity, (text,), more={name: value for name, value in more.items() if value})


def read(store: str) -> tuple[dict[str, dict], int]:
    return _entries(facts._text(facts.path(store)))


def _in(file: TextIO) -> dict[str, dict]:
    file.seek(0)
    return _entries(file.read())[0]


def _entries(text: str) -> tuple[dict[str, dict], int]:
    held, damaged = {}, 0
    for line in text.splitlines():
        entry = _entry(line)
        damaged += bool(line.strip()) and entry is None
        if entry is not None:
            held[entry["id"]] = entry
    return {identity: entry for identity, entry in held.items() if "text" in entry}, damaged


def _entry(line: str) -> dict | None:
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or not IDENTITY.fullmatch(str(entry.get("id"))):
        return None
    if entry.get("removed") is True:
        return {"id": entry["id"]}
    right = all(isinstance(entry.get(name), str) for name in ("kind", "text", "date")) and isinstance(entry.get("why", []), list)
    return entry if right and all(isinstance(entry.get(name, ""), str) for name in ("record", "file", "commit", "replaces", "by")) else None


def _append(store: str, identity: str, entry: dict) -> None:
    with facts._open(store) as file:
        facts._append(file, {"id": identity, **entry})


@contextlib.contextmanager
def _both(project: Project) -> Iterator[dict[str, TextIO]]:
    with facts._open(project.entries) as entries, facts._open(project.waiting) as waiting:
        yield {project.entries: entries, project.waiting: waiting}


def _saved(file: TextIO, entry: dict) -> None:
    facts._append(file, entry)
    file.flush()
    os.fsync(file.fileno())


def _dropped(store: str, file: TextIO, identity: str) -> bool:
    file.seek(0)
    lines = file.read().splitlines()
    kept = [line for line in lines if not _holds_text_of(line, identity)]
    if len(kept) == len(lines):
        return False
    facts._replace(store, "\n".join([*kept, json.dumps({"id": identity, "removed": True})]))
    return True


def _holds_text_of(line: str, identity: str) -> bool:
    entry = _entry(line)
    if entry is None:
        return bool(IDENTITY.fullmatch(identity)) and f'"id": "{identity}"' in line
    return entry["id"] == identity and "text" in entry
