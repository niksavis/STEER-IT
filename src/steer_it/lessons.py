import json
import os
import secrets
import shlex
import sys
from datetime import UTC, datetime
from pathlib import Path

from steer_it import claude, facts, report, resolver
from steer_it.session import SourceError

MARKER = resolver.LESSONS_MARKER
LOG = "lessons.jsonl"
ROOT_ENV = "ORCH_LESSONS_ROOT"
SCOPES = ("local", "basicly")
PERSON = "person"
FIELDS = ("what", "requirement", "enforcement", "record")
NOT_IN_CODEX_OR_COPILOT = "Lessons are private: steer lessons does not run in a Codex or Copilot session."


class NoLessons(SourceError):
    pass


def add(what: str, requirement: str, enforcement: str, record: str, scope: str) -> int:
    try:
        texts = {"what": what, "requirement": requirement, "enforcement": enforcement, "record": record}
        print(f"lesson {_add(texts, scope, _member(), _root(Path.cwd()))} added")
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def show(words: list[str] | None = None) -> int:
    try:
        found = _open_lessons(_root(Path.cwd()), words or [])
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    print("\n\n".join(_lines(lesson) for lesson in found) or ("No open lesson holds these words." if words else "No open lesson."))
    return 0


def _root(start: Path) -> Path:
    if any(variable in os.environ for variable in facts.CODEX_OR_COPILOT):
        raise SourceError(NOT_IN_CODEX_OR_COPILOT)
    named = os.environ.get(ROOT_ENV, "")
    if named:
        if (Path(named) / MARKER).is_file():
            return Path(named)
        raise SourceError(f"{ROOT_ENV} names a folder without the file {MARKER}. Name the folder of the lessons there, or remove the variable")
    root = resolver.workspace(start)
    resolver.refuse_two_folders(root, [resolver.LESSONS])
    folder = resolver.private_folder(root, resolver.LESSONS)
    if not folder.is_dir():
        raise NoLessons(f"this workspace has no folder for lessons. Make it with: steer workspace init {shlex.quote(str(root))}. It keeps what is there")
    return folder


def _member() -> str:
    if named := os.environ.get("ORCH_MEMBER", "").strip():
        return named
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not session and "CLAUDECODE" not in os.environ:
        return PERSON
    names = [str(entry.get("name")) for entry in claude._entries() if session and entry.get("sessionId") == session and entry.get("name")]
    if not names:
        raise SourceError("STEER-IT does not know the name of this session. Set ORCH_MEMBER=NAME, or name the session")
    return names[0]


def _add(texts: dict[str, str], scope: str, member: str, root: Path) -> str:
    if scope not in SCOPES:
        raise SourceError("a lesson needs --scope local or --scope basicly: basicly when its fix changes a file that basicly install writes")
    for name, text in texts.items():
        if not text.strip():
            raise SourceError(f"give the lesson a text: --{name} TEXT")
    scan = report._scanner()
    for text in texts.values():
        report._check(text, scan, "lesson", "steer lessons add")
    identity = secrets.token_hex(4)
    event = {"event": "add", "id": identity, "time": datetime.now(UTC).isoformat(timespec="seconds"), "member": member}
    line = json.dumps({**event, **{name: text.strip() for name, text in texts.items()}, "scope": scope}, ensure_ascii=False) + "\n"
    with (root / LOG).open("a", encoding="utf-8") as log:
        log.write(line)
    return identity


def _open_lessons(root: Path, words: list[str]) -> list[dict]:
    path = root / LOG
    found: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        event = json.loads(line)
        if event.get("event") == "add":
            found[event["id"]] = event
        elif event.get("event") == "close":
            found.pop(event.get("id"), None)
        elif event.get("event") == "scope" and event.get("id") in found:
            found[event["id"]] = {**found[event["id"]], "scope": event.get("scope")}
    wanted = [word.lower() for word in words]
    kept = [lesson for lesson in found.values() if all(word in " ".join(str(lesson.get(name, "")) for name in FIELDS).lower() for word in wanted)]
    return sorted(kept, key=lambda lesson: str(lesson.get("time", "")), reverse=True)


def _lines(lesson: dict) -> str:
    head = f"{lesson['id']} ({lesson.get('time', '?')[:10]}, {lesson.get('member', '?')}, {lesson.get('scope') or 'no scope'}, {lesson.get('record', '')})"
    return "\n".join([head, *(f"  {name}: {lesson.get(name, '')}" for name in FIELDS[:3])])
