import json
import shutil
import sys
import time
import tomllib
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from steer_it import brief, claude, codex, copilot, goal, guess, half_way, opening, present, privacy, question, resolver, state
from steer_it.guess import ASKS_YOU, HAS_TASK, MAY_ASK, NOT_CONFIRMED, TASKS, questions, waits, word
from steer_it.masking import masked_lines
from steer_it.session import Group, Session, SourceError, is_trial, newest_first, visible

TOOLS = (claude, codex, copilot)
TIDIES = (claude, codex)
WIDTH_WITHOUT_TERMINAL = 160
TEXT_AT_LEAST = 20
JSON_VERSION = 1
NEEDS_RESUME = "needs resume"
ROLES = ("orchestrator", "overseer", "worker")
WORKER = "worker"
ORCHESTRATOR = "orchestrator"
WORKSPACE_WORKER = "dev"
CODEX = "codex-"
BEGUN = "in_progress"
GUESSES = f"{MAY_ASK.upper()} (a guess: an answer ended with a question that nobody answered)"
WORKS_ON = "works on, asked: "
UNPROVEN, NAMED = "says an agent", 40
VAULT, LEDGER = ".basicly-tracker.toml", Path(".basicly") / "ledger"


def run() -> int:
    sessions, problems = collect(TOOLS, every=True)
    known = _with_tasks(Context(state.reported(), {}, None, []))
    shown, notes = privacy.hide([session for session in sessions if not _busy_claude(session) or word(session, _told(session, known))])
    if len(problems) < len(TOOLS):
        width = shutil.get_terminal_size((WIDTH_WITHOUT_TERMINAL, 0)).columns
        print(report(newest_first(shown), time.time(), width, known))
    for note in notes:
        print(f"\n{note}")
    for problem in problems:
        print(f"steer: {problem}", file=sys.stderr)
    return 1 if len(problems) == len(TOOLS) else 0


def run_json() -> int:
    listed, code = as_json()
    print(json.dumps(listed))
    return code


def as_json() -> tuple[dict, int]:
    sessions, problems = collect(TOOLS, every=True)
    shown, notes = privacy.hide(_with_waits(sessions))
    known = _with_tasks(context(Path.cwd(), shown))
    rows = [_fields(session, known) for session in newest_first(shown)]
    return {"version": JSON_VERSION, "sessions": rows, "notes": [*notes, *known.missed], "problems": problems}, 1 if len(problems) == len(TOOLS) else 0


def _with_waits(sessions: list[Session]) -> list[Session]:
    before = {(session.tool, session.id): session for session in sessions if session.id}
    found = []
    for session in opening.waiting_in_tabs(sessions):
        known = before.get((session.tool, session.id))
        found.append(replace(session, tab=known.tab if known else "", tab_name=known.tab_name if known else ""))
    return found


@dataclass(frozen=True)
class Context:
    told: dict[tuple[str, str], dict]
    aims: dict[str, str]
    projects: list[str] | None
    missed: list[str]
    held: dict[str, dict[str, str]] = field(default_factory=dict)
    record: str | None = None
    worked: dict[str, float] = field(default_factory=dict)
    open_tasks: dict[str, tuple[str, float | None]] = field(default_factory=dict)
    with_a_task: frozenset[str] = frozenset()
    task_texts: dict[str, list[tuple[str, float | None]]] = field(default_factory=dict)
    not_confirmed: dict[str, list[dict[str, object]]] = field(default_factory=dict)


type Led = tuple[str | None, dict[str, str], list[str]]


def context(start: Path, sessions: list[Session] | None = None, led: Led | None = None) -> Context:
    root, refused = _located(start)
    record, aims, missed = led or orchestration(root)
    told = state.reported()
    held, unread = claims_of(root) if unreported(sessions or [], told) else ({}, [])
    return Context(told, aims, projects_of(root) if root is not None else None, [*refused, *missed, *unread], held, record)


def _with_tasks(known: Context) -> Context:
    return replace(known, open_tasks=question.open_by(moves=False), with_a_task=question.with_a_task(), task_texts=question.texts_by(), not_confirmed=question.not_confirmed_by())


def _told(session: Session, known: Context) -> dict:
    asks = known.open_tasks.get(session.id) if session.id else None
    return {"question": asks[0] if asks else question_of(session, known), "open": bool(asks), "now": now_of(session, known), HAS_TASK: session.id in known.with_a_task, TASKS: known.task_texts.get(session.id, ())}


def unreported(sessions: list[Session], told: dict[tuple[str, str], dict]) -> bool:
    return any(not _text(_record(session, told).get("item")) for session in sessions)


def claims_here(start: Path) -> tuple[dict[str, dict[str, str]], list[str]]:
    return claims_of(_workspace(start))


def claims_of(root: Path | None) -> tuple[dict[str, dict[str, str]], list[str]]:
    records, notes, _ = records_of(root)
    return held_of(records), notes


def records_of(root: Path | None) -> tuple[list[dict], list[str], set[str] | None]:
    if root is None:
        return [], [], set()
    folders = list({vault_of(folder): folder for folder in reversed([root, *(root / path for path in projects_of(root) if keeps_its_own(root / path))])}.values())
    with ThreadPoolExecutor(max_workers=len(folders)) as pool:
        reads = list(pool.map(_held_in, folders))
    apart = [folder != root and not (folder / VAULT).is_file() for folder in folders]
    reads = [([entry | {"project": folder.name} for entry in records] if is_apart else records, notes) for folder, is_apart, (records, notes) in zip(folders, apart, reads, strict=True)]
    unique = {str(entry["id"]): entry for records, _ in reads for entry in records if isinstance(entry.get("id"), str)}
    unread = {vault_of(folder) for folder, (_, notes) in zip(folders, reads, strict=True) if notes and tracked(folder, below=False)}
    return list(unique.values()), [note for _, notes in reads for note in notes], unread if any(not notes for _, notes in reads) else None


def changes_of(root: Path, records: list[dict], live: set[str]) -> tuple[dict[str, str], dict[str, float], list[str]]:
    held = {session: names for session, names in held_of(records).items() if session in live}
    prefixes = {entry.get("project") for entry in records if _holder(entry) in held and entry.get("status") in goal.ACTIVE}
    folders = [folder for folder in (root, *(root / path for path in projects_of(root))) if (folder / VAULT).is_file() and prefix_of(folder) in prefixes]
    reads = [_changes_in(folder) for folder in folders]
    names = {name for one in held.values() for name in one}
    worked = {name: at for folder in folders for name, at in present.commits(folder, names).items()}
    return {name: at for found, _ in reads for name, at in found.items()}, worked, [note for _, notes in reads for note in notes]


def _changes_in(folder: Path) -> tuple[dict[str, str], list[str]]:
    try:
        entries = goal.Ledger(folder).active()
    except (SourceError, OSError, ValueError) as error:
        return {}, [f"STEER-IT could not read when the claims in {visible(folder.name)} began, so a session with more than one shows only how many: {visible(str(error))}"]
    dates = {str(entry.get("record")): entry.get("dates") for entry in entries}
    return {name: str(found.get("assigned") or found.get("updated") or "") for name, found in dates.items() if isinstance(found, dict)}, []


def held_of(records: list[dict]) -> dict[str, dict[str, str]]:
    held: dict[str, dict[str, str]] = {}
    for entry in records:
        if (session := _holder(entry)) and entry.get("status") in goal.ACTIVE:
            held.setdefault(session, {})[str(entry["id"])] = str(entry.get("changed") or "")
    begun = {str(entry["id"]) for entry in records if entry.get("status") == BEGUN}
    return {session: {name: at for name, at in names.items() if name in begun} or names for session, names in held.items()}


def held_by(entry: dict) -> str:
    return _holder(entry) or "-"


def _holder(entry: dict) -> str | None:
    holder = entry.get("holder")
    return holder["session"] if isinstance(holder, dict) and isinstance(holder.get("session"), str) else None


def keeps_its_own(folder: Path) -> bool:
    if (folder / VAULT).is_file():
        return True
    try:
        return any((folder / LEDGER).iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def blocks(root: Path, aims: dict[str, str], records: list[dict], unread: Collection[str] = ()) -> list[tuple[str, str | None, list[dict] | None, list[dict]]]:
    found = []
    places = [(root.name, root), *((path, root / path) for path in projects_of(root))]
    listed, is_named = {prefix_of(folder) for _, folder in places}, (root / VAULT).is_file()
    beyond = [entry for entry in records if entry.get("project") not in listed and (_holder(entry) or not is_named)]
    for name, folder in places:
        if vault_of(folder if keeps_its_own(folder) else root) in unread:
            found.append((name, aims.get(name), None, []))
            continue
        prefix = prefix_of(folder)
        mine = [*(entry for entry in records if entry.get("project") == prefix), *(beyond if folder == root else [])]
        held = [entry for entry in mine if _holder(entry) and entry.get("status") in goal.ACTIVE]
        ready = [entry for entry in mine if not _holder(entry) and entry.get("ready") is True and entry.get("status") == "open"]
        found.append((name, aims.get(name), held, ready))
    return found


def prefix_of(folder: Path) -> str:
    try:
        named = tomllib.loads((folder / VAULT).read_text(encoding="utf-8")).get("prefix")
    except (OSError, tomllib.TOMLDecodeError):
        named = None
    return named if isinstance(named, str) and named else folder.name


def vault_of(folder: Path) -> str:
    try:
        named = tomllib.loads((folder / VAULT).read_text(encoding="utf-8")).get("vault")
    except (OSError, tomllib.TOMLDecodeError):
        named = None
    return named if isinstance(named, str) and named else str(folder)


def _held_in(folder: Path) -> tuple[list[dict], list[str]]:
    try:
        return goal.Ledger(folder).held(), []
    except (SourceError, OSError, ValueError) as error:
        return [], [f"STEER-IT could not read the tracker claims in {visible(folder.name)}, so it knows no task there: {visible(str(error))}"]


def _record(session: Session, told: dict[tuple[str, str], dict]) -> dict:
    return told.get((session.tool, session.id), {}) if session.id else {}


def _orchestrating(session: Session, known: Context) -> str | None:
    return _text(known.record) if role_of(session.name) == ORCHESTRATOR else None


def _claims(session: Session, held: dict[str, dict[str, str]]) -> dict[str, str]:
    return {**held.get(session.name, {}), **(held.get(session.id, {}) if session.id else {})}


def undated(session: Session, known: Context) -> str:
    changed = _claims(session, known.held)
    return f"{len(changed)} records" if len(changed) > 1 and not any(changed.values()) and not _text(_record(session, known.told).get("item")) else ""


def _claimed(session: Session, held: dict[str, dict[str, str]]) -> str | None:
    changed = _claims(session, held)
    names = sorted(changed, key=lambda name: changed[name], reverse=True)
    if not names:
        return None
    return _text(names[0] + (f" +{len(names) - 1}" if len(names) > 1 else ""))


def _present(session: Session, known: Context) -> str | None:
    record, claims = _record(session, known.told), _claims(session, known.held)
    item = _text(record.get("item"))
    item = None if (item or "").strip().lower() in present.NOTHING else item
    if not known.worked and not any(claims.values()):
        return item or _claimed(session, known.held)
    said = record.get("state_at", record.get("at"))
    return _text(present.task(item, said if isinstance(said, int | float) else 0.0, claims, known.worked))


def about(session: Session, known: Context) -> dict:
    return {
        "role": role_of(session.name, known.projects),
        "goal": _goal_of(session, known.aims),
        "task": _present(session, known) or _orchestrating(session, known),
        "waits": None if session.group is Group.UNKNOWN else session.group is Group.WAITING,
    }


def now_of(session: Session, known: Context) -> str | None:
    return _text(_record(session, known.told).get("now"))


def told_at(session: Session, known: Context) -> float | None:
    moment = _record(session, known.told).get("at")
    return moment if isinstance(moment, int | float) and not isinstance(moment, bool) else None


def question_of(session: Session, known: Context) -> str | None:
    record = _record(session, known.told)
    asks = _text(record.get("waiting")) if record.get("state") == "needs-you" else None
    return masked_lines(asks) if asks else None


def asked_at(session: Session, told: dict[tuple[str, str], dict], now: float) -> float | None:
    record = _record(session, told)
    if record.get("state") != "needs-you" or not _text(record.get("waiting")):
        return None
    moment = state.asked_at(record)
    return moment if moment is not None and moment <= now else None


def _goal_of(session: Session, aims: dict[str, str]) -> str | None:
    if not session.folder:
        return None
    main, own = _checkout_of(session)
    return (aims.get(session.folder) if own or not main else None) or aims.get(main)


def project_of(session: Session, known: Context) -> str:
    main, own = _checkout_of(session) if session.folder else ("", False)
    listed = session.folder in known.aims or session.folder in (known.projects or [])
    return session.folder if not main or (own and listed) else main


def _checkout_of(session: Session) -> tuple[str, bool]:
    if Path(session.place).is_absolute():
        try:
            for folder in resolver.above(Path(session.place)):
                if (folder / ".git").exists():
                    main = resolver.checkout(folder)
                    return main.name, main == folder
        except (SourceError, OSError, ValueError):
            pass
    return "", False


def _fields(session: Session, known: Context) -> dict:
    texts = {"id": session.id, "name": session.name, "folder": session.folder, "text": text_of(session), "tab": session.tab}
    stopped = session.group is Group.STOPPED
    return {
        "state": session.group.name.lower(),
        "resume": NEEDS_RESUME if stopped or session.resume_with else None,
        "resume_with": visible(session.resume_with) or None,
        "tool": session.tool,
        "kind": session.kind.name.lower(),
        "parent": visible(session.parent) or None,
        **{key: visible(text) for key, text in texts.items()},
        "since": session.since,
        "pid": session.pid,
        **about(session, known),
        "asks": word(session, _told(session, known)),
        "may_ask": list(questions(session, _told(session, known))) or None,
        NOT_CONFIRMED: known.not_confirmed.get(session.id) if session.id else None,
        "trial": is_trial(session),
        **({"waits": False} if is_trial(session) else {}),
    }


def role_of(name: str, projects: list[str] | None = None) -> str | None:
    kind = name.casefold()
    if kind in ROLES:
        return kind
    if projects is None:
        return None
    if name == WORKSPACE_WORKER:
        return WORKER
    if name.startswith(CODEX):
        rest = name.removeprefix(CODEX)
        return WORKER if any(_topic(rest, project) for project in projects) else None
    return WORKER if any(name == project or _topic(name, project) for project in projects) else None


def _topic(name: str, project: str) -> bool:
    return name.startswith(f"{project}-") and len(name) > len(project) + 1


def workspace_of(start: Path) -> Path | None:
    return _workspace(start)


def tracked(root: Path | None, below: bool = True) -> Path | None:
    folders = [root, *(root / path for path in (projects_of(root) if below else []))] if root else []
    return root if any((folder / VAULT).is_file() or (folder / LEDGER).exists() for folder in folders) else None


def projects_of(root: Path) -> list[str]:
    try:
        return resolver.projects(root)
    except SourceError:
        return []


def _workspace(start: Path) -> Path | None:
    return _located(start)[0]


def _located(start: Path) -> tuple[Path | None, list[str]]:
    try:
        return resolver.workspace(start), []
    except resolver.NoWorkspace:
        return None, []
    except SourceError as error:
        return None, [f"STEER-IT cannot use the workspace, so it knows no goals and roles: {visible(str(error))}"]


def goals_of_today(root: Path | None) -> tuple[dict[str, str], list[str]]:
    _, aims, missed = orchestration(root)
    return aims, missed


def orchestration(root: Path | None) -> Led:
    return directed(root)[0]


def directed(root: Path | None) -> tuple[Led, dict[str, str], dict[str, str]]:
    if root is None:
        return (None, {}, []), {}, {}
    try:
        tracker = goal.Ledger(root)
        record = goal.find(tracker)
        notes = goal.notes_of(tracker.show(record))
    except (SourceError, OSError, ValueError) as error:
        return (None, {}, [f"STEER-IT could not read the goals of today: {visible(str(error))}"]), {}, {}
    found = brief.today(notes, datetime.now(UTC).date().isoformat())
    return (record, {repo: text for repo, fields in found.items() if (text := _text(fields.get("Goal")))}, []), {repo: str(fields.get("Words") or "") for repo, fields in found.items()}, {repo: who for repo, fields in found.items() if (who := _agreed(fields.get("Confirmed"), fields[brief.WRITER]))}


def _agreed(value: object, writer: str) -> str | None:
    who = (_text(value) or "").rpartition(" at ")[0]
    if who == goal.OWNER:
        return f"you, {UNPROVEN}" if writer.startswith(goal.AGENT) else "you"
    named = f"{who[:NAMED]}…" if len(who) > NAMED else who
    return "the Orchestrator" if who.startswith(goal.BY_ORCHESTRATOR) else f'"{named}"' if who else None


def _text(value: object) -> str | None:
    return visible(value) if isinstance(value, str) and value.strip() else None


def collect(tools: tuple, every: bool = False, only_reads: bool = False) -> tuple[list[Session], list[str]]:
    sessions = []
    problems = []
    for tool in tools:
        try:
            sessions += [session for session in (tool.read(only_reads=True) if only_reads and tool in TIDIES else tool.read()) if every or not _busy_claude(session)]
        except SourceError as error:
            problems.append(str(error))
    return half_way.with_waiting(sessions, only_reads) if claude in tools else sessions, problems


def _busy_claude(session: Session) -> bool:
    return session.tool == "claude" and session.group is Group.WORKING


def report(sessions: list[Session], now: float, width: int, known: Context | None = None) -> str:
    known = known or Context({}, {}, None, [])
    trials = [visible(session.name) or "?" for session in sessions if is_trial(session) and waits(session, _told(session, known))]
    sessions = [session for session in sessions if not (is_trial(session) and waits(session, _told(session, known)))]
    asks = [word(session, _told(session, known)) for session in sessions]
    rows = [
        (Group.WAITING.value if said == ASKS_YOU else session.group.value, age(session.since, now), *map(visible, (session.tool, session.name, session.folder, text_of(session))))
        for session, said in zip(sessions, asks, strict=True)
        if said != MAY_ASK
    ]
    for session in sessions:
        for at, asked in enumerate(questions(session, _told(session, known))):
            first = (age(guess.asked_at(session, _told(session, known)), now), *map(visible, (session.tool, session.name, session.folder))) if at == 0 else ("", "", "", "")
            rows.append((GUESSES, *first, f"{WORKS_ON}{asked}" if at == 0 and session.group is Group.WORKING else asked))
    widths = [max((len(row[column]) for row in rows), default=0) for column in (1, 2, 3, 4)]
    room = max(width - sum(widths) - 10, TEXT_AT_LEAST)
    blocks = []
    if ASKS_YOU not in asks:
        blocks.append("No session is known to wait for you.")
    waiting, *others = (group.value for group in Group)
    for title in (waiting, GUESSES, *others):
        lines = [
            "  ".join(["", *(cell.ljust(size) for cell, size in zip(row[1:5], widths)), cut(row[5], room)]).rstrip()
            for row in rows
            if row[0] == title
        ]
        if lines:
            blocks.append("\n".join([title, *lines]))
    if trials:
        blocks.append(f"{len(trials)} trial session{' waits' if len(trials) == 1 else 's wait'}: {', '.join(trials)}. A trial asks nothing of you.")
    return "\n\n".join(blocks)


def text_of(session: Session) -> str:
    if session.asked and session.text == claude.UNSAID:
        return session.asked
    return f"{session.text}: {session.asked}" if session.asked else session.text


def cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[: room - 1] + "…"


def age(since: float | None, now: float) -> str:
    if since is None:
        return "?"
    minutes = max(int(now - since), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // (24 * 60)}d"
