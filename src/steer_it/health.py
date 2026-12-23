import json
import math
import shlex
import sys
import time
from dataclasses import dataclass, field

from steer_it import claude, consent, needs, privacy, processes, start_values, turn_end
from steer_it.session import Group, Session, SourceError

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


@dataclass
class Health:
    values: dict[str, float] = field(default_factory=dict)
    over: list[tuple[str, str]] = field(default_factory=list)
    unknown: dict[str, str] = field(default_factory=dict)


def run(every: bool = False, as_json: bool = False) -> int:
    marks = limits()
    sessions, problems = needs.collect(needs.TOOLS, every=True)
    running = [session for session in sessions if session.group is not Group.STOPPED]
    shown, notes = privacy.hide(running)
    found = measured(running, marks, time.time())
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


def measured(sessions: list[Session], marks: dict[str, float], now: float) -> list[Health]:
    known = processes.every()
    found = []
    silent = []
    for session in sessions:
        health = Health()
        found.append(health)
        _context(session, marks, health)
        tree = processes.tree(session.pid, known) if session.pid is not None else []
        if not tree:
            why = NO_PROCESSES if not known else NO_PROCESS
            health.unknown |= {"memory": why, "processor": why, "hang": why}
            continue
        _memory(tree, sum(each.tool == session.tool and each.pid == session.pid for each in sessions), marks, health)
        _idle(session, tree, marks, health, now)
        if tree[0].state in processes.STOPPED:
            health.over.append(("its process is suspended, so it does nothing", "In its terminal, type fg"))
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
        return f"{step}. It has no autocompact size, so end it after that and start it again with --autocompact={start_values.shown(start_values.SIZE)}"
    return f"{step}. It has no autocompact size; to give it one: steer move {shlex.quote(needs.visible(session.name) or session.id)}"


def _memory(tree: list[processes.Process], sharing: int, marks: dict[str, float], health: Health) -> None:
    amounts = {process.pid: amount for process in tree if (amount := processes.memory(process.pid)) is not None}
    if tree[0].pid not in amounts:
        health.unknown["memory"] = "the system does not show it"
        return
    whole = sum(amounts.values()) / GB
    health.values["memory_gb"] = round(whole, 2)
    if whole > marks["memory_gb"]:
        most = max((process for process in tree if process.pid in amounts), key=lambda process: amounts[process.pid])
        step = "It needs a restart when its step is done" if most is tree[0] else f"Look at {_named(most)}, which holds {amounts[most.pid] / GB:.1f} GB"
        shared = f", one process of {sharing} sessions" if sharing > 1 else ""
        health.over.append((f"memory {whole:.1f} GB with its programs{shared} (limit {marks['memory_gb']:g} GB)", step))


def _idle(session: Session, tree: list[processes.Process], marks: dict[str, float], health: Health, now: float) -> None:
    if session.group is not Group.IDLE:
        return
    ended = turn_end.read(session.tool, session.id)
    if (ended.get("pid"), ended.get("pid_start")) != (tree[0].pid, tree[0].began):
        health.unknown["processor"] = NO_STAMP
        return
    elapsed = now - ended["at"]
    spent = processes.seconds(sum(process.ticks for process in tree) - ended["ticks"])
    if elapsed < marks["idle_cpu_minutes"] * 60:
        return
    if spent < 0:
        health.unknown["processor"] = "a program of it ended, so its count is not whole"
        return
    used = spent * 100 / elapsed
    health.values["idle_cpu_percent"] = round(used, 1)
    if used > marks["idle_cpu_percent"]:
        most = max(tree, key=lambda process: process.ticks)
        health.over.append((f"idle, but it used {used:.0f}% of a core since its last turn ended {needs.age(ended["at"], now)} ago (limit {marks['idle_cpu_percent']:g}%)", f"Look at {_named(most)}, which used the most"))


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
    health.values["silent_minutes"] = round((now - last) / 60, 1)
    return not waits and now - last >= marks["silent_minutes"] * 60


def _hangs(silent: list[tuple[Session, list[processes.Process], Health]]) -> None:
    time.sleep(SAMPLE_SECONDS)
    later = processes.every()
    for session, tree, health in silent:
        now = processes.tree(tree[0].pid, later)
        if now and now[0].began == tree[0].began and abs(sum(each.ticks for each in now) - sum(each.ticks for each in tree)) <= SAMPLE_TICKS:
            quiet = health.values["silent_minutes"]
            health.over.append((f"may hang: it works, but it wrote nothing for {quiet:.0f} minutes, waits for no tool and uses no processor time", "Open it and press Esc. When it does not react, it needs a restart"))


def _named(process: processes.Process) -> str:
    return f"{needs.visible(process.name)} (process {process.pid})"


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
    texts = {"context": lambda value: f"context {value:,} tokens", "memory_gb": lambda value: f"memory {value:.1f} GB", "idle_cpu_percent": lambda value: f"{value:.0f}% of a core while idle", "silent_minutes": lambda value: f"last entry {value:.0f} minutes ago"}
    return ", ".join(texts[name](value) for name, value in health.values.items()) or "nothing measured"
