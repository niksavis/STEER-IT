import json
import math
import shlex
import sys
import time
from dataclasses import dataclass, field

from steer_it import claude, consent, move, needs, privacy, processes, start_values, turn_end
from steer_it.session import NAME, Group, Kind, Session, SourceError

JSON_VERSION = 1
TABLE = "health"
LIMITS = {"context": 200_000, "memory_gb": 1.5, "idle_cpu_percent": 25, "idle_cpu_minutes": 10, "silent_minutes": 10}
SAMPLE_SECONDS = 3.0
SAMPLE_TICKS = 1
GB = 1_000_000_000
NO_ACTIVITY = "STEER-IT may not read the session files; to allow it: steer activity on"
NO_COUNT = "its session file shows no count yet"
ONLY_CLAUDE = "STEER-IT reads it only for Claude Code"
NO_PROCESSES = "STEER-IT reads processes only on Linux"
NO_PROCESS = "STEER-IT does not know its process"
NO_STATE = "its tool does not say if it works, or since when"
NO_STAMP = "no end of a turn was seen by steer hook --state in this process"
TOO_EARLY = "too early to say, its last turn ended a short time ago"
NOT_IDLE = "it waits for an answer, and STEER-IT counts only after the end of a turn"
SHARED = "it shares one process with other sessions"
HELPED = "a helper session may run in its process"


@dataclass
class Health:
    values: dict[str, float] = field(default_factory=dict)
    over: list[tuple[str, str]] = field(default_factory=list)
    unknown: dict[str, str] = field(default_factory=dict)


def run(every: bool = False, as_json: bool = False) -> int:
    try:
        marks = limits()
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    sessions, problems = needs.collect(needs.TOOLS, every=True)
    running = [session for session in sessions if session.group is not Group.STOPPED and not session.resume_with]
    shown, notes = privacy.hide(running)
    found = measured(running, marks, time.time(), [each.pid is None for each in shown])
    pairs = list(zip(shown, found))
    if as_json:
        rows = [{"tool": session.tool, "name": session.name, "id": session.id, "values": health.values, "over": [{"fault": fault, "next": step} for fault, step in health.over], "unknown": health.unknown} for session, health in pairs]
        print(json.dumps({"version": JSON_VERSION, "limits": marks, "sessions": rows, "notes": notes, "problems": problems}))
    else:
        print("\n".join([report(pairs, every), *notes]))
        for problem in problems:
            print(f"steer: {problem}", file=sys.stderr)
    return 1 if len(problems) == len(needs.TOOLS) else 0


def limits() -> dict[str, float]:
    path = consent.config_path()
    try:
        own = consent.found(TABLE)
    except (OSError, ValueError) as error:
        raise SourceError(f"cannot read {path}: {error}") from None
    if own is None:
        return dict(LIMITS)
    if not isinstance(own, dict):
        raise SourceError(f"{path}: {TABLE} must be a table, such as [{TABLE}] and below it context = 200000")
    for name, value in own.items():
        if name not in LIMITS:
            raise SourceError(f"{path}: [{TABLE}] has no limit {name!r}. It has {', '.join(LIMITS)}")
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
            raise SourceError(f"{path}: {name} in [{TABLE}] needs a number above 0")
    return LIMITS | own


def measured(sessions: list[Session], marks: dict[str, float], now: float, hidden: list[bool]) -> list[Health]:
    known = processes.every()
    found = []
    silent = []
    for session, private in zip(sessions, hidden):
        health = Health()
        found.append(health)
        _context(session, marks, health)
        tree = processes.tree(session.pid, known) if session.pid is not None else []
        if not tree:
            why = NO_PROCESSES if not known else NO_PROCESS
            health.unknown |= {"memory": why, "processor": why, "hang": why}
            continue
        sharing = sum(each.tool == session.tool and each.pid == session.pid for each in sessions)
        helped = any(each.tool == session.tool and each.kind is Kind.STARTED and each.pid is None for each in sessions)
        shared = SHARED if sharing > 1 else HELPED if helped else ""
        _memory(tree, f", one process of {sharing} sessions" if sharing > 1 else ", and a helper session may run in it" if helped else "", marks, health, private, _restart(session))
        _idle(session, tree, shared, marks, health, now, private)
        if tree[0].state in processes.STOPPED:
            step = "In its terminal, type fg" if session.kind is Kind.WINDOW or private else f"Let it go on: kill -CONT {tree[0].pid}"
            health.over.append(("its process is suspended, so it does nothing", step))
        elif _silent(session, marks, health, now):
            silent.append((session, tree, health))
    if silent:
        _hangs(silent)
    return found


def _context(session: Session, marks: dict[str, float], health: Health) -> None:
    if session.tool != "claude":
        health.unknown["context"] = ONLY_CLAUDE
        return
    if not consent.read_sessions():
        health.unknown["context"] = NO_ACTIVITY
        return
    size = claude.context(session.id)
    if size is None:
        health.unknown["context"] = NO_COUNT
        return
    health.values["context"] = size
    if size > marks["context"]:
        health.over.append((f"context {size:,} tokens (limit {marks['context']:,})", _shorter(session, health)))


def _shorter(session: Session, health: Health) -> str:
    step = "Type /compact in it when its step is done"
    about = claude.saved(session.pid, session.id) if session.pid is not None else {}
    try:
        if start_values.has_size(about):
            return step
    except (KeyError, ValueError):
        health.unknown["autocompact size"] = "STEER-IT cannot read the options of its start"
        return step
    if about.get("jobId"):
        return f"{step}. It has no autocompact size, and a restart in the background cannot give it one"
    if move.was_in_background(session.id):
        again = _restart(session)
        return f"{step}. It has no autocompact size" + (f"; to see the command that gives it one: {again}" if again else "")
    return f"{step}. It has no autocompact size; to give it one: steer move {shlex.quote(needs.visible(session.name) or session.id)}"


def _restart(session: Session) -> str:
    name = needs.visible(session.name)
    return f"steer restart {name}" if session.tool == "claude" and NAME.fullmatch(name) else ""


def _memory(tree: list[processes.Process], shared: str, marks: dict[str, float], health: Health, private: bool, again: str) -> None:
    amounts = {process.pid: amount for process in tree if (amount := processes.memory(process.pid)) is not None}
    if tree[0].pid not in amounts:
        health.unknown["memory"] = "the system does not show it"
        return
    whole = sum(amounts.values()) / GB
    health.values["memory_gb"] = round(whole, 2)
    if whole > marks["memory_gb"]:
        most = max((process for process in tree if process.pid in amounts), key=lambda process: amounts[process.pid])
        step = "It needs a restart when its step is done" + (f": {again}" if again else "") if most is tree[0] else f"Look at {_named(most, private)}, which holds {amounts[most.pid] / GB:.1f} GB"
        health.over.append((f"memory {whole:.1f} GB with its programs{shared} (limit {marks['memory_gb']:g} GB)", step))


def _idle(session: Session, tree: list[processes.Process], shared: str, marks: dict[str, float], health: Health, now: float, private: bool) -> None:
    if session.group is Group.WORKING:
        return
    if session.group is not Group.IDLE or shared:
        health.unknown["processor"] = shared or (NOT_IDLE if session.group is Group.WAITING else NO_STATE)
        return
    ended = turn_end.read(session.tool, session.id)
    if (ended.get("pid"), ended.get("pid_start")) != (tree[0].pid, tree[0].began):
        health.unknown["processor"] = NO_STAMP
        return
    elapsed = now - ended["at"]
    before = {(int(pid), began): ticks for pid, (began, ticks) in ended["ticks"].items()}
    spent = processes.seconds(sum(process.ticks for process in tree) - sum(before.values()))
    if elapsed < marks["idle_cpu_minutes"] * 60:
        health.unknown["processor"] = TOO_EARLY
        return
    if spent < 0:
        health.unknown["processor"] = "a program of it ended, so its count is not whole"
        return
    used = spent * 100 / elapsed
    health.values["idle_cpu_percent"] = round(used, 1)
    if used > marks["idle_cpu_percent"]:
        grown = {process.pid: process.ticks - before.pop((process.pid, process.began), 0) for process in tree}
        most, *others = sorted(tree, key=lambda process: grown[process.pid], reverse=True)
        lead = grown[most.pid] - (grown[others[0].pid] if others else 0)
        step = f"Look at {_named(most, private)}: it, or a program of it that ended, used the most" if lead >= sum(before.values()) else "Look at its programs. STEER-IT cannot say which one used the most, because one of them ended"
        health.over.append((f"idle, but it used {used:.0f}% of a core on average since its last turn ended {needs.age(ended["at"], now)} ago (limit {marks['idle_cpu_percent']:g}%)", step))


def _silent(session: Session, marks: dict[str, float], health: Health, now: float) -> bool:
    if session.group not in (Group.WORKING, Group.UNKNOWN):
        return False
    if session.group is Group.UNKNOWN or session.since is None:
        health.unknown["hang"] = NO_STATE
        return False
    if now - session.since < marks["silent_minutes"] * 60:
        return False
    if session.tool != "claude":
        health.unknown["hang"] = ONLY_CLAUDE
        return False
    if not consent.read_sessions():
        health.unknown["hang"] = NO_ACTIVITY
        return False
    last, waits = claude.last_step(session.id)
    if last is None:
        health.unknown["hang"] = "its session file shows no time"
        return False
    health.values["tool_minutes" if waits else "silent_minutes"] = round((now - last) / 60, 1)
    return not waits and now - last >= marks["silent_minutes"] * 60


def _hangs(silent: list[tuple[Session, list[processes.Process], Health]]) -> None:
    time.sleep(SAMPLE_SECONDS)
    later = processes.every()
    for session, tree, health in silent:
        now = processes.tree(tree[0].pid, later)
        if not now or now[0].began != tree[0].began:
            del health.values["silent_minutes"]
            health.unknown["hang"] = "its process ended while STEER-IT measured"
            continue
        if abs(sum(each.ticks for each in now) - sum(each.ticks for each in tree)) <= SAMPLE_TICKS:
            quiet = health.values["silent_minutes"]
            health.over.append((f"may hang: it works, but it wrote nothing for {quiet:.0f} minutes, waits for no tool and uses no processor time", "Open it and press Esc. When it does not react, it needs a restart" + (f": {again}" if (again := _restart(session)) else "")))
        else:
            health.values["busy_minutes"] = health.values.pop("silent_minutes")


def _named(process: processes.Process, private: bool) -> str:
    return "one of its programs" if private else f"{needs.visible(process.name)} (process {process.pid})"


def report(pairs: list[tuple[Session, Health]], every: bool) -> str:
    if not pairs:
        return "STEER-IT found no running session."
    lines = []
    for session, health in pairs:
        head = _head(session)
        lines += [f"{head}: {fault}. {step}." for fault, step in health.over]
        if every:
            lines.append(f"{head}: {_values(health)}")
    if not any(health.over for _, health in pairs):
        lines.insert(0, f"No running session that STEER-IT found ({len(pairs)}) is over a limit in what it could measure." if any(health.unknown for _, health in pairs) else f"Each running session that STEER-IT found ({len(pairs)}) is below each limit.")
    missing: dict[tuple[str, str], list[str]] = {}
    for session, health in pairs:
        for what, why in health.unknown.items():
            missing.setdefault((what, why), []).append(_head(session))
    lines += [f"Not known: {what} of {', '.join(names)}: {why}." for (what, why), names in missing.items()]
    return "\n".join(lines)


def _head(session: Session) -> str:
    return f"{session.tool} {needs.visible(session.name) or '?'}"


def _values(health: Health) -> str:
    texts = {"context": lambda value: f"context {value:,} tokens", "memory_gb": lambda value: f"memory {value:.1f} GB", "idle_cpu_percent": lambda value: f"{value:.0f}% of a core on average while idle", "silent_minutes": lambda value: f"last entry {value:.0f} minutes ago", "tool_minutes": lambda value: f"waits for a tool, last entry {value:.0f} minutes ago", "busy_minutes": lambda value: f"computes, last entry {value:.0f} minutes ago"}
    return ", ".join(texts[name](value) for name, value in health.values.items()) or "nothing measured"
