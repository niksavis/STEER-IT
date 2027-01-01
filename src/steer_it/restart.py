import contextlib
import itertools
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from steer_it import appoint, asked, background_list, boxes, caller, claude, delivery, entries, half_way, host_tab, idle, job_count, json_answer, lifecycle, move, other_list, own_tab, processes, readers, ready, resolver, rests, role, role_holder, seat, seen, start_values, take_over, turn_end
from steer_it.session import Group, OnlyPerson, Session, SourceError, environment, state_folder, tokens

FOLDER = half_way.FOLDER
WORKER, LEAD = role.WORKER, role.ORCHESTRATOR
UNSENT = "text that was typed and not sent"
BY_AGENTS = "restarted.json"
AGAIN_AFTER = 1800
SIZE_BY_AGENTS = (150_000, 500_000)
AUTO = "auto"
SETTINGS = "settings.json"
GOES_ON_IN = (AUTO, "acceptEdits")
MODE = "--permission-mode="
SAVED = "Claude Code saved that mode for it"
UNKNOWN = "an unknown"
SKIPS_ALL = "bypassPermissions"
ON_SCREEN = {"auto mode": AUTO, "accept edits": "acceptEdits", "plan mode": "plan", "manual mode": move.MANUAL, "don't ask": "dontAsk", "bypass permissions": SKIPS_ALL}
SHOWN = re.compile(rf"\b({'|'.join(ON_SCREEN)}) on\b")
STOPS_WITHIN = 5.0
SETTLES_WITHIN = 1.0
LOOKS_EACH = 0.1
SEEN_WITHIN = 20.0
LISTED_WITHIN = 60
DETACHES_WITHIN = 5.0
NO_TAB = "STEER-IT does not find its tab any more"
LOOK_FIRST = "Look at its tab first: Claude Code can wait there with a question. Use the command only when it does not, because two windows would write one conversation. "
NOT_COUNTED = "background tasks, subagents and timers"
NOT_SHOWN = "no tab shows its input line. Open one and run this command again: steer cockpit open; steer cockpit open {name}"
NO_COUNT = f"{NOT_COUNTED}, because steer hook --state kept no count of them at the end of a turn"
OTHER_LIST = "this command reads another STEER-IT state folder than that session, or cannot see which one that session uses, so its list proves no role"
USED_UP = "\nsteer: the answer of {name} counted for this one attempt. The next steer restart asks it again."
DUE_WITHIN = 120
NO_PROCESS = (0, 0)
DEAD = frozenset({"Z", "X"})
NOT_KNOWN = "STEER-IT does not know this session as one of them: it knows both by a start with --role orchestrator or --role overseer, the Orchestrator also by the word of a person, and the Overseer also by its seat, but not by a name, a variable or a seat alone"


@dataclass(frozen=True, order=True)
class Program:
    pid: int
    began: int
    name: str


@dataclass(frozen=True, repr=False)
class Offer:
    session: move.Offer
    attach_id: str
    others: tuple[str, ...]
    why: str
    ends: tuple[str, ...]
    unknown: tuple[str, ...]
    commands: tuple[Program, ...]
    below: tuple[Program, ...]
    inner: tuple[str, ...]
    at: int
    opens_in: str
    window: move.Offer
    tab: own_tab.Tab | None = None
    timers: int = 0
    last: str = ""
    role: str = ""
    entry: dict | None = None
    host: host_tab.Tab | None = None
    doubt: str = ""
    keepers: str = ""


def run(name: str, autocompact: str | None = None, hard: bool = False, role: str = "") -> int:
    answer = {}
    try:
        who = caller.find()
        person = who.person and sys.stdin is not None and sys.stdin.isatty()
        if hard and not person:
            raise OnlyPerson(f"only a person in a terminal can use --hard. Run it there yourself: steer restart {name} --hard")
        size = tokens(autocompact) if autocompact else None
        if not person:
            take_over.allowed(name, role, who) if role else _caller(name, who)
            answer = ready.use(name)
            if size is not None and not SIZE_BY_AGENTS[0] <= size <= SIZE_BY_AGENTS[1]:
                raise OnlyPerson(f"only a person in a terminal can use --autocompact {autocompact}. The Orchestrator and the Overseer can use a size from {SIZE_BY_AGENTS[0] // 1000}k to {SIZE_BY_AGENTS[1] // 1000}k")
        kept = None if role else _ended(name)
        if person and not role and not kept and (found := _left_open(name)):
            if autocompact:
                raise SourceError(f"a restart of {name} stopped half way, and STEER-IT opens it with the size that it had. Nothing changed. Run it without --autocompact: steer restart {shlex.quote(name)}")
            print("\n".join(_open_left(*found)))
            return 0
        told = _half_way(name, person, kept["conversation"] if kept else "")
        if kept and autocompact:
            raise SourceError(f"{name} ended and was not opened again, and STEER-IT opens it with the size that it had. Nothing changed. Run it without --autocompact: steer restart {shlex.quote(name)}")
        if kept:
            print(_open_again(kept, person))
            return 0
        offer = look(name, autocompact, person, role)
        if not hard and _is_stopped(offer):
            raise _stopped(name, role)
        _frees_its_tab(offer)
        if role and offer.tab is None:
            raise _into_a_tab(offer.session, f"STEER-IT finds no tab in which it could open it again{'. ' + _unseen(offer.doubt) if offer.doubt else ''}", "End it, then run in a free tab, without the other options of its start: ", person, offer.ends, offer.unknown)
        if offer.entry and offer.attach_id:
            raise SourceError(f"{name} did not restart: it runs in the background, and there STEER-IT cannot keep the role that the list has for it. Nothing changed")
        if offer.entry and offer.tab is None:
            raise SourceError(f"{name} did not restart: STEER-IT finds no tab in which it could open it again{'. ' + _unseen(offer.doubt) if offer.doubt else ''}. Nothing changed{_without_that_tab(offer) if person and offer.doubt else ''}")
        if not person and not _ready(offer, answer):
            return 1
        print("\n".join([*told, *says(offer, hard)]))
        mode = _asked(offer) if person else offer.session.mode
        if not mode:
            print("Nothing changed.")
            return 0
        print("\n".join(again(offer, mode, autocompact, hard, person)))
    except (SourceError, OSError, ValueError) as error:
        return json_answer.tell(error, USED_UP.format(name=name) if answer else '')
    return 0


def take(name: str | None, choice: str | None = None, role: str | None = None, autocompact: str | None = None) -> int:
    if role is None and autocompact is None:
        return move.run(name, choice)
    if not name or not role or choice:
        return json_answer.tell(json_answer.WrongUse(f"STEER-IT takes over a session with: steer move NAME --role {WORKER} [--autocompact SIZE]", next_step=f"steer move NAME --role {WORKER}"))
    if role == LEAD:
        if autocompact is None:
            return appoint.run(name)
        return json_answer.tell(json_answer.WrongUse(f"nothing changed. The role {LEAD} changes no size. Run: {role_holder.step(name)}", next_step=role_holder.step(name)))
    if role != WORKER:
        return json_answer.tell(json_answer.WrongUse(f"nothing changed. A session that runs already can only get the role {WORKER} or {LEAD}. For the role {seen.clean(role, 64)}, end this session and start a new one: steer start {shlex.quote(name)} --role {shlex.quote(role)}", next_step=f"steer start {shlex.quote(name)} --role {shlex.quote(role)}"))
    return run(name, autocompact, role=role)


def _is_stopped(offer: Offer) -> bool:
    known = None if offer.attach_id else processes.every().get(offer.session.pid)
    return bool(known and known.state in processes.STOPPED)


def _stopped(name: str, role: str | None) -> SourceError:
    did, _ = _named_as(name, "restart", role or "")
    return SourceError(f"{did}: it is stopped, and a stopped session cannot end. Let it go on in its tab, for example with fg, then run the command again. Nothing changed")


def _frees_its_tab(offer: Offer) -> None:
    if offer.keepers:
        did, _ = _named_as(offer.session.name, "restart", offer.role)
        raise SourceError(f"{did}: {offer.keepers} runs in its tab too and keeps the tab when the session ends, so the conversation could not open again there. End that first, then run the command again. Nothing changed")


def _without_that_tab(offer: Offer) -> str:
    session = offer.session
    if offer.entry["role"] != WORKER:
        return ""
    return f". When that is not possible, close the tab of {session.name}. That ends the session too, and unsent text in it is lost. The conversation stays saved. Then run in a new tab, without the other options of its start: {_by_resume(session.name, session.id, session.folder)}"


def _asked(offer: Offer) -> str:
    keys = {mode[0]: mode for mode in offer.others}
    choices = "".join(f"  [{key}] yes, in {mode} mode" for key, mode in keys.items())
    answer = move._answer(f"Restart it? [y] yes, in {offer.session.mode} mode{choices}  [n] no  ")
    return offer.session.mode if answer in ("y", "yes") else keys.get(answer, "")


def _caller(name: str, who: caller.Caller, verb: str = "restart") -> None:
    if who.codex_or_copilot:
        raise OnlyPerson(f"steer {verb} does not run in a Codex or Copilot session")
    listed = claude._entries(move.QUICK_SECONDS) if who.process else []
    if who.process is None or not role_holder.holds(who.process, listed):
        raise OnlyPerson(f"only a person in a terminal, the Orchestrator or the Overseer can {verb} a session, and {NOT_KNOWN}. Run it in a terminal yourself: steer {verb} {name}{role_holder.way(who.process, listed)}")


def _ready(offer: Offer, answer: dict) -> bool:
    session = offer.session
    process = (session.pid, int(session.began))
    if ready.given(answer, session.id, process):
        _may(replace(offer, unknown=tuple(each for each in offer.unknown if each != NO_COUNT)))
        return True
    _may(replace(offer, ends=(), unknown=(UNSENT,) if offer.doubt else ()))
    code = ready.ask(session.name, session.id, process)
    known = NO_COUNT not in offer.unknown
    lost = "" if known else f"STEER-IT cannot count your {NOT_COUNTED}. Each one that still runs ends with the restart and is lost. "
    more = "" if known else f" STEER-IT does not know how many {NOT_COUNTED} {session.name} has."
    json_answer.tell(json_answer.NotReady(f"nothing ended yet. {session.name} has to say first that it is ready.{more} When its turn is over, run this command again; its answer counts for one attempt. Send it this text: Save your work and end your background tasks. {lost}Then run: steer ready {code}", next_step=f"steer ready {code}"))
    return False


def _may(offer: Offer) -> None:
    name, mode = offer.session.name, offer.session.mode
    _allowed(name, offer.session.folder, offer.ends, offer.unknown, role=offer.role, doubt=offer.doubt)
    _may_open(name, offer.session.id, mode, offer.last, offer.role)


def _named_as(name: str, verb: str, role: str) -> tuple[str, str]:
    if role:
        return f"{name} was not taken over", f"steer move {shlex.quote(name)} --role {role}"
    return f"{name} did not {verb}", f"steer {verb} {name}"


def _may_open(name: str, session_id: str, mode: str, last: str, role: str = "") -> None:
    did, command = _named_as(name, "restart", role)
    if not last or mode != last:
        why = f"its last turn ran in {seen.clean(last, 30)} mode, and it would come back in {mode} mode" if last else "STEER-IT does not know the mode of its last turn"
        raise OnlyPerson(f"{did}: {why}, so it could stand still at its first question. A person can decide it in a terminal: {command}")
    if 0 <= time.time() - _by_agents().get(session_id, 0) < AGAIN_AFTER:
        raise OnlyPerson(f"{did}: an agent restarted it less than {AGAIN_AFTER // 60} minutes ago. A person can decide it in a terminal: {command}")


def _allowed(name: str, folder: str, ends: Iterable[str], unknown: Iterable[str], verb: str = "restart", role: str = "", doubt: str = "") -> None:
    did, command = _named_as(name, verb, role)
    if not Path(folder).resolve().is_relative_to(resolver.workspace(Path.cwd())):
        raise OnlyPerson(f"{name} runs outside this workspace. Only a person in a terminal can {'take it over' if role else f'{verb} it'}: {command}")
    if ends or unknown:
        unseen = [each for each in unknown if each != UNSENT]
        reasons = [*(["it would end " + _listed(ends)] if ends else []), *(["STEER-IT cannot see " + _listed(unseen)] if unseen else []), *([_unseen(doubt) if doubt else f"its input line holds {UNSENT}, or STEER-IT cannot read that line"] if UNSENT in unknown else [])]
        raise OnlyPerson(f"{did}: {', and '.join(reasons)}. A person can decide it in a terminal: {command}")


def _by_agents() -> dict[str, float]:
    return {each: at for each, at in seen.read(state_folder() / BY_AGENTS).items() if isinstance(at, int | float) and time.time() - at < AGAIN_AFTER}


def _by_an_agent(session_id: str) -> None:
    with contextlib.suppress(OSError):
        seen._replace(state_folder() / BY_AGENTS, _by_agents() | {session_id: time.time()})


def may_close(name: str, tool: str, who: caller.Caller, by: str) -> None:
    if by and not who.codex_or_copilot and who.process and role_holder.named(who.process, claude._entries(move.QUICK_SECONDS))[1] == by:
        return
    _caller(name if tool == "claude" else f"{name} --tool {tool}", who, "stop")


def _opened_by(name: str) -> str:
    try:
        attached = str(claude._background(name).get("id") or "")
        windows = rests.tabs().windows() if attached else []
    except (SourceError, rests.Stays, *rests.FAILED):
        return ""
    found = [window.by for window in windows if window.key == f"claude:{attached}" and not window.ended]
    return found[0] if len(found) == 1 else ""


def may_end(name: str, tool: str, folder: Path) -> None:
    if not folder.resolve().is_relative_to(resolver.workspace(Path.cwd())):
        raise OnlyPerson(f"{name} runs outside this workspace. Only a person in a terminal can stop it: steer stop {name} --tool {tool}")


def uncommitted(folder: Path) -> str:
    return _unsaved(folder)


def may_stop(name: str, tool: str, who: caller.Caller) -> None:
    may_close(name, tool, who, _opened_by(name) if tool == "claude" else "")
    if tool != "claude":
        raise OnlyPerson(f"{name} did not stop: STEER-IT cannot see what a session of this tool would lose. A person can decide it in a terminal: steer stop {name} --tool {tool}")
    entry = claude._background(name)
    session_id, pid, known = str(entry.get("sessionId") or ""), int(entry["pid"]), processes.every()
    below = processes.tree(pid, known)[1:]
    if _is_own(session_id, below):
        raise SourceError(f"{name} did not stop: this command runs in it, and a session cannot stop itself")
    if not (began := move._proven(pid, session_id)):
        raise OnlyPerson(f"{name} did not stop: STEER-IT cannot prove which process it is. A person can decide it in a terminal: steer stop {name}")
    if not entries.used_by(pid):
        raise OnlyPerson(f"{name} did not stop: {OTHER_LIST}. A person can decide it in a terminal: steer stop {name}")
    folder = str(entry.get("cwd") or "")
    _allowed(name, folder, (), (), "stop")
    unsaved = _unsaved(Path(folder))
    unseen = _line_unseen(name, session_id, str(entry.get("id") or ""), pid)
    entry = claude._background(name)
    if (entry.get("sessionId"), entry.get("pid")) != (session_id, pid):
        raise SourceError(f"{name} did not stop: another session has the name now. Run: claude agents")
    known = processes.every()
    below = processes.tree(pid, known)[1:]
    commands, stamp = _commands(pid, began, below, known), _stamp(session_id, pid, began)
    tasks, timers, _ = _background(stamp.get("background"))
    counted = job_count.read(str(entry.get("id") or ""), session_id, pid, began)
    ends, unknown = _open_work(session_id, entry, commands, tasks if counted is None or (tasks and not counted) else 0, not unseen)
    ends += counted or []
    if timers:
        ends.append(f"{timers} {'timer' if timers == 1 else 'timers'}")
    ends += lifecycle.stop_would_end(tool, name, session_id)
    _allowed(name, folder, ends, unknown, "stop", doubt=unseen)
    if unsaved:
        raise OnlyPerson(f"{name} did not stop: {unsaved}. Let the session save them first. A person can decide it in a terminal: steer stop {name}")


def _line_unseen(name: str, session_id: str, attach_id: str, pid: int) -> str:
    listed = [entry for entry in claude._entries(move.QUICK_SECONDS) if entry.get("pid")]
    empty = _screen(name, session_id)[1]
    try:
        tab = host_tab.of(session_id, attach_id, name, pid, lambda: listed)
        shown = host_tab.read(tab, name) if tab else None
        typed = host_tab.holds(tab, shown.typed) if tab and shown and shown.typed else host_tab.unsent(session_id, attach_id, name, pid, listed)
    except SourceError as error:
        return str(error)
    is_shown = bool(tab and shown and not shown.doubt and not tab.unclear)
    left, is_proven = host_tab.unsent_in_herdr(session_id, attach_id, name, pid, listed, is_shown, empty)
    if typed or left:
        raise OnlyPerson(f"{name} did not stop: {typed or left}. A person can decide it in a terminal: steer stop {name}")
    if tab and shown and shown.doubt:
        return shown.doubt
    if is_proven or (not attach_id and not tab and empty):
        return ""
    return tab.unclear if tab else NOT_SHOWN.format(name=shlex.quote(name))


def _unsaved(folder: Path) -> str:
    if not folder.is_dir() or not any((each / ".git").exists() for each in resolver.above(folder)):
        return ""
    places = (readers.git(folder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir") or "").splitlines()
    changes = readers.git(folder, "status", "--porcelain", "--untracked-files=all")
    if len(places) != 2 or changes is None:
        return f"git does not tell if {folder} holds changes that are not committed"
    count = len(changes.splitlines())
    if not count:
        return ""
    if Path(places[0]).resolve() != Path(places[1]).resolve():
        return f"its worktree {folder} holds {count} changed {'file' if count == 1 else 'files'} that no commit has"
    print(f"steer: {folder} is a main checkout with {count} changed {'file' if count == 1 else 'files'} that no commit has. The files stay, and STEER-IT cannot tell which session changed them", file=sys.stderr)
    return ""


def _is_own(session_id: str, below: list[processes.Process]) -> bool:
    return os.environ.get("CLAUDE_CODE_SESSION_ID") == session_id or os.getpid() in {process.pid for process in below}


def _commands(pid: int, began: str, below: list[processes.Process], known: dict[int, processes.Process]) -> tuple[Program, ...]:
    shells = [process for process in below if process.parent == pid and process.name in move.SHELLS]
    watcher = idle.own(pid, began, role.programs(), known)
    return _programs(each for shell in shells for each in processes.tree(shell.pid, known) if each.pid not in watcher)


def _stamp(session_id: str, pid: int, began: str) -> dict:
    stamp = turn_end.read("claude", session_id)
    return stamp if (stamp.get("pid"), str(stamp.get("pid_start"))) == (pid, began) else {}


def look(name: str, autocompact: str | None = None, person: bool = True, kind: str = "") -> Offer:
    listed = [entry for entry in claude._entries(move.QUICK_SECONDS) if entry.get("pid")]
    found = [entry for entry in listed if entry.get("name") == name]
    if len(found) != 1:
        raise SourceError(f"{len(found)} running Claude Code sessions have the name {name}. Run: claude agents")
    entry = found[0]
    session_id, folder, pid = str(entry.get("sessionId") or ""), str(entry.get("cwd") or ""), int(entry["pid"])
    if sum(each.get("sessionId") == session_id for each in listed) != 1:
        raise _refused(name, "its conversation runs twice")
    if not Path(folder).is_dir():
        raise _refused(name, "its folder is gone")
    if not (began := move._proven(pid, session_id)):
        raise _refused(name, "STEER-IT cannot prove which process it is")
    if not person and not entries.used_by(pid):
        raise _refused(name, OTHER_LIST)
    if not move._spaces(pid) or move._spaces(pid) != move._spaces(os.getpid()):
        raise _refused(name, "it runs in a sandbox, and after the restart it would run without it")
    known = processes.every()
    below = processes.tree(pid, known)[1:]
    if _is_own(session_id, below):
        raise _refused(name, "this command runs in it, and a session cannot restart itself. Run it in another terminal")
    about, attach_id = claude.saved(pid, session_id), str(entry.get("id") or "") if entry.get("kind") == "background" else ""
    if entry.get("kind") != "interactive" and not (attach_id and about.get("jobId")):
        raise _refused(name, "STEER-IT cannot read how it was started")
    try:
        given = start_values.given(about)
        options, started = move._options(given)
        saved = start_values.options(options)
        tracked = start_values.tracker(session_id, options, about)
        options, size = start_values.sized(session_id, move._with_name(options, name if tracked is None else tracked), folder, autocompact)
        agent, doubt = start_values.agent_of(session_id, about, given, folder) if kind else ("", "")
        options = take_over.options(options, kind, folder, agent) if kind else options
    except ValueError as error:
        raise _refused(name, f"it was started with {error}, which STEER-IT cannot take along") from None
    commands, stamp = _commands(pid, began, below, known), _stamp(session_id, pid, began)
    tab = own_tab.of(session_id, pid, attach_id)
    host = _host(name, session_id, attach_id, pid, listed) if tab is None and not (attach_id and kind) else None
    in_herdr = tab.pane if tab else ""
    if host and host.in_shell and not host.stays:
        tab = own_tab.within(host, 0 if attach_id else pid)
    screen, unseen = _screen_there(host, name) if host else (None, "")
    still, empty = not unseen, ""
    if not host:
        screen, empty = _screen(name, session_id)
        still = bool(empty)
    is_proven = still and not host.unclear if host else bool(empty) and empty == in_herdr
    if attach_id and not kind and not is_proven and (typed := _unsent(name, session_id, attach_id, pid, listed)):
        raise _refused(name, typed)
    if not host or attach_id or not still:
        left, is_proven = host_tab.unsent_in_herdr(session_id, attach_id, name, pid, listed, is_proven, empty)
        if left:
            raise _refused(name, left)
        still = is_proven if attach_id and not host else still
    shown = _on_screen(screen)
    last = _named(stamp.get("mode")) or (shown or move.MANUAL if kind and shown is not None else "")
    mode, why = _mode(_named(started), last, shown, _default(folder if attach_id else ""))
    others = tuple(each for each in dict.fromkeys((last or _named(started), move.MANUAL)) if each != mode and each in (*GOES_ON_IN, move.MANUAL))
    kept = move.Offer(session_id, name, folder, pid, began, tuple(options), mode, not why, size, move.named(name, tracked))
    tasks, timers, due = _background(stamp.get("background"))
    ends, unknown = _losses(kept, entry, commands, tasks, due, still)
    window, opens_in = kept, _opens_in(attach_id, folder) if attach_id else mode
    held = _entry(name, pid, began)
    if not claude.has_conversation(session_id):
        raise _refused(name, f"{move.NO_MESSAGE}. Send it a message first, or close it and start a new session")
    if kind:
        _keeps_its_role(name, session_id, (pid, int(began)), kind)
        _own_name(name, session_id)
        if doubt and not saved.get("agent") and start_values.options(options).get("agent"):
            unknown = (*unknown, doubt)
        if attach_id:
            raise _into_a_tab(kept, "it runs in the background, and STEER-IT takes over only a session that runs in a tab itself", f"Run in a free tab, without the other options of its start: claude stop {shlex.quote(attach_id)} && ", person, ends, unknown)
    only_in_its_tab = tab and (kind or held)
    if not attach_id and not only_in_its_tab and move.was_in_background(session_id):
        raise _in_terminal(kept, move.WOULD_COPY, "End it in its window, then run: ", person, ends, unknown)
    if attach_id:
        others, (back, doubt) = (), _wakes_in(_named(started), given, folder, last)
        first = f"claude stop {shlex.quote(attach_id)} && "
        if autocompact and saved.get("autocompact") != start_values._size(autocompact):
            raise _in_terminal(kept, f"Claude Code keeps the autocompact size of a session in the background, and with {autocompact} it would open a copy under another id", first, person, ends, unknown)
        if back not in (UNKNOWN, *GOES_ON_IN, *move.ASKS_FIRST) or {word.partition("=")[0] for word in given} & {*move.SKIPS}:
            raise _in_terminal(kept, "Claude Code keeps the mode of a session in the background, and STEER-IT opens no session that can skip the permission questions", first, person, ends, unknown)
        if doubt and not person:
            raise _in_terminal(kept, f"STEER-IT does not know in which mode it would go on, because {doubt}", first, person, ends, unknown)
        if not doubt and back not in (mode, *move.ASKS_FIRST) and not (person and last in ("", back) and shown in (None, back)):
            raise _in_terminal(kept, f"Claude Code keeps the mode of a session in the background and would open it in {back} mode, not in {mode} mode", first, person, ends, unknown)
        window = replace(kept, mode=mode if doubt else back)
        mode, why = back, doubt or (why if back == mode else SAVED if started else "")
        kept = replace(kept, options=tuple(given), mode=mode, mode_known=not why, size=start_values.stays(saved, folder), named=move.named(name, tracked) if tracked is not None and tracked == saved.get("tracker", "") else "", keeps=True)
        ends, unknown = _losses(kept, entry, commands, tasks, due, still)
    if attach_id and tracked is None:
        unknown = (*unknown, "its tracker session name")
    elif attach_id and tracked != saved.get("tracker", ""):
        ends = (*ends, f"its tracker session name {seen.clean(tracked, 128)}")
    keepers = own_tab.keepers(tab, pid) if tab and only_in_its_tab and not attach_id else ""
    inner = tuple(str(each.get("name") or "a session without a name") for each in listed if each["pid"] in {process.pid for process in below})
    return Offer(kept, attach_id, others, why, ends, unknown, commands, _programs(below), inner, max(process.began for process in known.values()), opens_in, window, tab, timers - due, last, kind, held, host, unseen, keepers)


def _keeps_its_role(name: str, session_id: str, process: tuple[int, int], kind: str) -> None:
    for known, source in role_holder.known_roles(session_id, process).items():
        if known != kind:
            raise _refused(name, f"{source} knows it as {known}, and a session keeps its role. For the role {kind}, end it and start a new session, also with the same name: steer start {shlex.quote(name)} --role {kind}")


def _own_name(name: str, session_id: str) -> None:
    kept = entries.read(name)
    if kept and kept["conversation"] != session_id and entries.state(kept) == entries.ENDED:
        raise _refused(name, f"the list of STEER-IT has this name for another conversation, which ended{_and_its_mail(boxes.waiting(name))}. End this session in its tab, then run: steer set-aside {shlex.quote(name)}. Then open this conversation again in the tab with claude --resume {shlex.quote(session_id)} and run this command again")


def _and_its_mail(count: int | None) -> str:
    if count is None:
        return ", and STEER-IT cannot read how many open messages its box holds"
    return f", and its box holds {count} open {'message' if count == 1 else 'messages'} that steer set-aside ends" if count else ""


def _entry(name: str, pid: int, began: str) -> dict | None:
    held = role_holder.who((pid, int(began)))
    kept = entries.read(name) if held is None else held
    if background_list.is_kind(kept):
        return None
    if held is None and _known(name, kept) == entries.RUNS and kept["process"]["pid"] == pid:
        raise SourceError(f"{name} did not restart: its process {pid} does not show the conversation {kept['conversation']}, so it holds no role. End it in its tab first, then run: steer restart {shlex.quote(name)}")
    if held and held["name"] != name:
        known = shlex.quote(held["name"])
        raise SourceError(f"{name} did not restart: the list of STEER-IT has this session under the name {held['name']}. Give it that name again with /rename {known} in its tab, then run: steer restart {known}")
    return held


def _known(name: str, kept: dict | None) -> str:
    found = entries.state(kept) if kept else entries.CLOSED
    if found == entries.UNKNOWN:
        raise SourceError(f"STEER-IT cannot tell if {name} still runs, so it ends and opens nothing. Look at its tab, and at its process {(kept['process'] or kept['starter'])['pid']}")
    return found


def _ended(name: str) -> dict | None:
    kept = entries.read(name)
    if background_list.is_kind(kept) or _known(name, kept) != entries.ENDED or not kept["conversation"] or kept["tool"] != "claude":
        return None
    return None if shown_as(kept) else kept


def shown_as(kept: dict) -> dict | None:
    return next((entry for entry in claude._entries(move.QUICK_SECONDS) if entry.get("pid") and ((kept["conversation"] and entry.get("sessionId") == kept["conversation"]) or entry.get("name") == kept["name"])), None)


def _open_again(kept: dict, person: bool) -> str:
    name, given = kept["name"], kept["tab"]
    if not claude.has_conversation(kept["conversation"]):
        raise SourceError(_nothing_to_open(kept))
    if kept["role"]:
        _keeps_its_role(name, kept["conversation"], NO_PROCESS, kept["role"])
    mode, because, last = _reopens_in(kept)
    if not person:
        _allowed(name, kept["folder"], (), ())
        _may_open(name, kept["conversation"], mode, last)
    then = _later(name, kept["conversation"], kept["folder"])
    try:
        tab = own_tab.Tab(str(given["pane"]), int(given["shell"]), str(given["began"]), bool(given.get("hosted")))
        words = [str(word) for word in kept["start"]]
        at = next((at for at, word in enumerate(words) if word.startswith(MODE)), None)
        words[slice(0, 0) if at is None else slice(at, at + 1)] = [f"{MODE}{mode}"]
    except (KeyError, TypeError, ValueError):
        raise SourceError(f"{name} ended and was not opened again, and its entry names no tab. {then}") from None
    held = Session(Group.IDLE, "claude", name, "", "", None, id=kept["conversation"], place=kept["folder"])
    with move._one_move(), role.kept(held):
        if _ended(name) != kept:
            raise SourceError(f"{name} changed in the meantime. Run the command again")
        if why := own_tab.not_free(tab):
            raise SourceError(f"{name} ended and was not opened again: {why}. {then}")
        _start_in_tab(tab, name, kept["conversation"], kept["folder"], words, entries.again(name, start=words), then)
        (state_folder() / FOLDER / seen.path("", "claude", kept["conversation"]).name).unlink(missing_ok=True)
    if not person:
        _by_an_agent(kept["conversation"])
    json_answer.found(name, kept["conversation"])
    return f"{name} had ended and was not opened again. It opens in {mode} mode{', because ' + because if because else ''}. It goes on now in its tab with the conversation that the list of STEER-IT has: {kept['conversation']}. When it had begun a later one with /clear, that one is saved too. Find it with: claude --resume"


def _nothing_to_open(kept: dict) -> str:
    name, known = kept["name"], shlex.quote(kept["name"])
    role = f" --role {shlex.quote(kept['role'])}" if kept["role"] else ""
    return f"{name} ended, and STEER-IT finds no saved conversation {kept['conversation']} of it, so nothing opened and nothing changed{_and_its_mail(boxes.waiting(name))}. When it had begun a later one with /clear, that one can still be saved. Find it with: cd {shlex.quote(kept['folder'])} && claude --resume. Else start a new session in two steps. A person takes the ended one off the list in a terminal: steer set-aside {known}. Then: steer start {known}{role}"


def _reopens_in(kept: dict) -> tuple[str, str, str]:
    start = kept["start"] if isinstance(kept["start"], list) else []
    started = next((str(word).removeprefix(MODE) for word in start if str(word).startswith(MODE)), "")
    last = _named(turn_end.read("claude", kept["conversation"]).get("mode"))
    mode, why = _mode(started, last, None, _default())
    return mode, why, last


def _later(name: str, conversation: str, folder: str) -> str:
    return f"The conversation is saved. Try again with: steer restart {shlex.quote(name)}. When its tab is closed, open it in a new tab, without the other options of its start: {_by_resume(name, conversation, folder)}"


def _by_resume(name: str, conversation: str, folder: str) -> str:
    known = shlex.quote(name)
    return f"cd {shlex.quote(folder)} && claude --resume {shlex.quote(conversation)} --name {known}. Then run in another terminal: steer move {known} --role {WORKER}"


def _into_a_tab(session: move.Offer, why: str, first: str, person: bool, ends: tuple[str, ...], unknown: tuple[str, ...]) -> SourceError:
    lost = " ".join(_goes(ends, unknown))
    way = f"{lost + ' ' if lost else ''}{first}{_by_resume(session.name, session.id, session.folder)}" if person else f"A person can do it in a terminal: steer move {shlex.quote(session.name)} --role {WORKER}"
    return SourceError(f"{session.name} was not taken over, and nothing changed: {why}. {way}")


def _named(mode: object) -> str:
    return move.MANUAL if mode == "default" else str(mode or "")


def _wakes_in(started: str, given: list[str], folder: str, last: str) -> tuple[str, str]:
    if started:
        return started, ""
    named = _in_settings(given)
    default = named or _default(folder) or move.MANUAL
    if wide := next((each for each in (default, last) if each and each not in (*GOES_ON_IN, *move.ASKS_FIRST)), ""):
        return wide, ""
    if named:
        return UNKNOWN, "Claude Code saved no mode for it, and its start names a default mode in --settings"
    if not last:
        return UNKNOWN, "Claude Code saved no mode for it, and STEER-IT does not know the mode of its last turn"
    if last != default:
        return UNKNOWN, f"Claude Code saved no mode for it, its last turn ran in {last} mode, and the default mode that STEER-IT can read is {default}"
    return default, ""


def _opens_in(attach_id: str, folder: str) -> str:
    try:
        given = start_values.given({"jobId": attach_id})
        if {word.partition("=")[0] for word in given} & {*move.SKIPS}:
            return SKIPS_ALL
        return _named(move._options(given)[1]) or _in_settings(given) or _default(folder) or move.MANUAL
    except ValueError:
        return UNKNOWN


def _in_settings(given: list[str]) -> str:
    held = [start_values._object(option, value).get("permissions") for option, value in start_values._pairs(given) if option == "--settings"]
    return next((_named(each["defaultMode"]) for each in reversed(held) if isinstance(each, dict) and each.get("defaultMode")), "")


def _screen(name: str, session_id: str) -> tuple[str | None, str]:
    try:
        return delivery.shown(name, session_id)
    except delivery.Refused:
        return None, ""


def _host(name: str, session_id: str, attach_id: str, pid: int, listed: list[dict]) -> host_tab.Tab | None:
    try:
        return host_tab.of(session_id, attach_id, name, pid, lambda: listed)
    except host_tab.SeveralTabs as error:
        raise _refused(name, f"{error}, and run the command again") from None
    except SourceError as error:
        raise _refused(name, _unsent(name, session_id, attach_id, pid, listed) or str(error)) from None


def _unsent(name: str, session_id: str, attach_id: str, pid: int, listed: list[dict]) -> str:
    try:
        return host_tab.unsent(session_id, attach_id, name, pid, listed)
    except SourceError as error:
        raise _refused(name, str(error)) from None


def _screen_there(host: host_tab.Tab, name: str) -> tuple[str | None, str]:
    shown = host_tab.read(host, name)
    if shown.typed:
        raise _refused(name, host_tab.holds(host, shown.typed))
    return shown.text, shown.doubt


def _unseen(doubt: str) -> str:
    return f"{host_tab.UNSEEN}: {doubt}"


def _on_screen(screen: str | None) -> str | None:
    lines = (screen or "").splitlines()
    rules = [at for at, line in enumerate(lines) if delivery.RULE.fullmatch(line.strip())]
    if not rules:
        return None
    found = SHOWN.search(" ".join(lines[rules[-1] + 1 :]).replace("\N{RIGHT SINGLE QUOTATION MARK}", "'"))
    return ON_SCREEN[found[1]] if found else ""


def _mode(started: str, last: str, screen: str | None, default: str) -> tuple[str, str]:
    if not last:
        return (started, "") if started in move.ASKS_FIRST else (move.MANUAL, "STEER-IT does not know the mode of its last turn")
    if last in move.ASKS_FIRST:
        return last, ""
    if last not in GOES_ON_IN:
        return move.MANUAL, f"STEER-IT restarts no session in {seen.clean(last, 30)} mode"
    if last not in (started, default):
        return move.MANUAL, f"its last turn ran in {last} mode, but that is not the mode of its start or of your settings"
    if screen is None:
        return move.MANUAL, f"its last turn ran in {last} mode, but STEER-IT cannot read its screen, and a person may have changed the mode after that turn"
    if screen != last:
        return move.MANUAL, f"its last turn ran in {last} mode, but its screen does not show that mode now"
    return last, ""


def _default(folder: str = "") -> str:
    places = [claude._config() / SETTINGS, *(Path(folder) / ".claude" / name for name in start_values.SETTINGS if folder)]
    found = [_named(held.get("defaultMode")) for place in places if isinstance(held := seen.read(place).get("permissions"), dict) and held.get("defaultMode")]
    return found[-1] if found else ""


def _refused(name: str, why: str) -> SourceError:
    return SourceError(f"{name} did not restart: {why}.")


def _in_terminal(session: move.Offer, why: str, first: str, person: bool, ends: tuple[str, ...], unknown: tuple[str, ...]) -> SourceError:
    if not person:
        return _refused(session.name, f"{why}. A person can do it in a terminal: steer restart {shlex.quote(session.name)}")
    lost = " ".join(_goes(ends, unknown))
    return SourceError(f"{session.name} did not restart: {why}. It keeps its id when you open it in a terminal{move.leaves_out(session)}. {lost + ' ' if lost else ''}{first}{move.by_hand(session)}")


def _programs(found: Iterable[processes.Process]) -> tuple[Program, ...]:
    return tuple(sorted(Program(process.pid, process.began, process.name) for process in found if process.state not in DEAD))


def _background(held: object) -> tuple[int | None, int, int]:
    tasks, timers, single = (held.get(name) for name in ("tasks", "timers", "single")) if isinstance(held, dict) else (None, None, None)
    if not isinstance(tasks, int) or not isinstance(timers, int) or not isinstance(single, list):
        return None, 0, 0
    return tasks, timers, sum(not isinstance(moment, int | float) or moment <= time.time() + DUE_WITHIN for moment in single)


def _losses(session: move.Offer, entry: dict, commands: tuple[Program, ...], tasks: int | None, due: int, still: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    ends, unknown = _open_work(session.id, entry, commands, tasks, still)
    if due:
        ends.append(f"{due} one-time {'timer that is' if due == 1 else 'timers that are'} due now or in the next {DUE_WITHIN // 60} minutes")
    first, now = start_values.read(session.id), start_values.options(list(session.options))
    if set(start_values._events(first)) - set(start_values._events(now)):
        ends.append("the hooks of its role" if first.get("role") else "the hooks of its first start")
    if first.get("text") and not now.get("text"):
        ends.append("the text of its role, which STEER-IT cannot read")
    return tuple(ends), tuple(unknown)


def _open_work(session_id: str, entry: dict, commands: tuple[Program, ...], tasks: int | None, still: bool) -> tuple[list[str], list[str]]:
    ends, unknown = [], []
    if entry.get("waitingFor") or session_id in asked.open_ids():
        ends.append("a question that waits for your answer")
    elif entry.get("status") != "idle":
        ends.append("the step that it works on now")
    ends += [_shown(command) for command in commands]
    if tasks is None:
        unknown.append(NO_COUNT)
    if tasks:
        ends.append(f"{tasks} background {'task' if tasks == 1 else 'tasks'} that it had when its last turn ended")
    if not still:
        unknown.append(UNSENT)
    return ends, unknown


def says(offer: Offer, hard: bool) -> list[str]:
    session = offer.session
    mode = f"It goes on in {session.mode} mode" + (f", because {offer.why}" if offer.why else "")
    lines = [f"STEER-IT ends {session.name} and opens the same conversation {_place(offer)}. {mode}. {session.size}."]
    lines += _goes(offer.ends, offer.unknown)
    if offer.timers:
        lines.append(f"Claude Code brings back the {'timer' if offer.timers == 1 else f'{offer.timers} timers'} that it had when its last turn ended.")
    lines += [session.named] if session.named else []
    if hard and _is_stopped(offer):
        lines.append(f"{session.name} is stopped. With a yes it ends, and unsent text in it is lost.")
    if hard:
        lines.append(f"After the end STEER-IT stops each of these that still runs: {_listed(map(_shown, offer.below))}." if offer.below else "No program runs below it.")
    return [*lines, f"{_unseen(offer.doubt)}."] if offer.doubt else lines


def _stays_open(offer: Offer) -> bool:
    return bool(offer.attach_id and offer.host and offer.host.in_shell and offer.tab is None)


def _place(offer: Offer) -> str:
    if _stays_open(offer):
        return "in the background, and its tab stays open without it"
    if offer.host and not offer.host.in_shell:
        return "in the background, and its tab shows it again"
    if offer.tab is None:
        return "in the background"
    if offer.attach_id:
        return "in the background, and its tab shows it again. When that tab is not free then, STEER-IT types nothing into it"
    if offer.role or offer.entry:
        return f"in its tab. When that tab is not free then, STEER-IT opens nothing, and this opens it later: steer restart {shlex.quote(offer.session.name)}"
    return "in its tab. When that tab is not free then, STEER-IT types nothing into it and opens the conversation in the background"


def _goes(ends: tuple[str, ...], unknown: tuple[str, ...]) -> list[str]:
    lines = [f"This ends: {_listed(ends)}."] if ends else []
    return [*lines, f"This can get lost, because STEER-IT cannot see it: {_listed(unknown)}."] if unknown else lines


def _shown(program: Program) -> str:
    return f"{seen.clean(program.name, 40)} (process {program.pid})"


def _listed(texts: Iterable[str]) -> str:
    return ", ".join(texts)


def again(offer: Offer, mode: str, autocompact: str | None, hard: bool, person: bool = True) -> list[str]:
    session = replace(offer.session, mode=mode)
    name = session.name
    if hard and offer.inner:
        raise _refused(name, f"{_listed(offer.inner)} runs below it, and --hard would end it too. Restart it without --hard")
    way = offer.window if offer.attach_id else session
    then = move._go_on_by_hand(way) if person else f"The conversation is saved. {_by_person(name)}"
    if offer.role or offer.entry:
        then = _later(name, session.id, session.folder)
    held = Session(Group.IDLE, "claude", name, "", "", None, id=session.id, place=session.folder, pid=session.pid)
    gone = f"The conversation is saved. Open it in a tab, without the other options of its start: {_by_resume(name, session.id, session.folder)}" if offer.role else then
    with move._one_move(), _process(session, gone) as handle, role.kept(held, known=(single := role.single(held))):
        beside = role.beside(held, single) if offer.attach_id else []
        others = _others()
        before = _views(session, offer.attach_id, others)
        now = look(name, autocompact, person, offer.role)
        if changed := _changed(offer, now, hard):
            raise _refused(name, f"{changed} since you read this. Run the command again to read the new state")
        if not hard and _is_stopped(now):
            raise _stopped(name, offer.role)
        _frees_its_tab(now)
        with _closed(now, session, before, others), _held(now, session) as sent, _listed_as(offer, session) as ticket, _note(way, person, _kept_open(offer, offer.below if hard else (), beside, single) if offer.attach_id else None) as marks:

            def saves(below: Iterable[Program]) -> None:
                if hard and offer.attach_id:
                    with contextlib.suppress(OSError):
                        marks(background=_kept_open(offer, below, beside, single))

            late = _end(offer, handle, hard, lambda new: saves({*offer.below, *new}), sent)
            left = _clear(offer, late) if hard else _left(offer, late)
            if left and hard:
                saves(left)
                raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing, because this still runs: {_listed(map(_shown, left))}. End it yourself: kill {' '.join(str(program.pid) for program in left)}. {then}")
            tab = now.tab if now.tab == offer.tab else None
            why = _in_its_tab(tab, session, then, lambda: marks(tab=True), ticket) if tab and not offer.attach_id else NO_TAB
            if why and ticket:
                raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing: {why}. {then}")
            if offer.attach_id:
                _detached(session, then)
            if why:
                _still_ended(session, then)
            before = move._ids() if why else None
            if offer.attach_id and (wakes := _opens_in(offer.attach_id, session.folder)) != offer.opens_in:
                raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing, because the mode in which Claude Code would open it changed during the end, from {offer.opens_in} mode to {wakes} mode. {then}")
            if offer.attach_id:
                _given(lambda: marks(given=_clock()), name, then)
            opened = move._go_on(session, before, "" if person else then, then) if why else ""
        if not person:
            _by_an_agent(session.id)
        more = [*([f"This still runs after the end: {_listed(map(_shown, left))}."] if left else []), *_came_back(session), *filter(None, [background_list.goes_on(name, session.id)])]
        if offer.attach_id and (wakes := _opens_in(opened, session.folder)) != offer.opens_in:
            raise _other_mode(name, offer.opens_in, wakes, more)
    json_answer.found(name, session.id)
    return [f"{name} goes on with the same conversation in {mode} mode, {_opened(offer, tab, now.host, opened, why)}", f"{session.size}.", *more]


def _views(session: move.Offer, attach_id: str, others: list[dict]) -> list[host_tab.View]:
    try:
        return host_tab.every_view(session.id, attach_id, session.name, session.pid, others)
    except SourceError as error:
        raise _refused(session.name, str(error)) from None


@contextlib.contextmanager
def _closed(offer: Offer, session: move.Offer, before: list[host_tab.View], others: list[dict]) -> Iterator[None]:
    own = {offer.host.pane} if offer.host else set()
    found = [view for view in _views(session, offer.attach_id, others) if view.tab.pane not in own]
    try:
        why = host_tab.newly(before, found) or (found and host_tab.lock(found))
        if not why and found:
            now = _views(session, offer.attach_id, others)
            why = host_tab.newly(before, now) or host_tab.began(own | {view.tab.pane for view in found}, now)
        if why:
            raise _refused(session.name, why)
        yield
    finally:
        for view in found:
            host_tab.unlock(view.tab)


@contextlib.contextmanager
def _held(offer: Offer, session: move.Offer) -> Iterator[Callable[[], None]]:
    host, sent = offer.host, []
    if host is None:
        yield lambda: None
        return
    if why := host_tab.quiet(host, session.name, offer.doubt) or ("" if host.in_shell else host_tab.hold(host, session.name, offer.attach_id)):
        raise _refused(session.name, why)
    try:
        yield lambda: sent.append(True)
    except BaseException:
        if not sent and not host.in_shell:
            host_tab.show(host, session.id, offer.attach_id, offer.attach_id, session.folder)
        raise
    finally:
        if host.in_shell:
            host_tab.unlock(host)


def _detached(session: move.Offer, then: str) -> None:
    until = time.monotonic() + DETACHES_WITHIN
    while pid := _window(session):
        if time.monotonic() > until:
            raise json_answer.Unsure(f"{session.name} ended, and STEER-IT opened nothing, because the process {pid} can still show it and could start it again. Close its window. {then}")
        time.sleep(LOOKS_EACH)


def _window(session: move.Offer) -> int | None:
    found = processes.every().values()
    return next((each.pid for each in found if host_tab.can_open(host_tab._words(each.pid), session.id, session.name, _others, each.state in processes.STOPPED) and not other_list.proven(each.pid, session.id)), None)


def _others() -> list[dict]:
    try:
        return claude._entries(move.QUICK_SECONDS)
    except SourceError:
        return []


def _shows_there(host: host_tab.Tab, name: str, session_id: str, held: str, opened: str, folder: str) -> str:
    why = host_tab.show(host, session_id, held, opened, folder)
    return f"in the background, but its tab does not show it: {why}. Open it: steer attach {shlex.quote(name)}" if why else "in the background, and its tab shows it again."


def _opened(offer: Offer, tab: own_tab.Tab | None, host: host_tab.Tab | None, opened: str, why: str) -> str:
    if not why:
        return "in its tab."
    if _stays_open(offer):
        return f"in the background, and its tab stays open without it. Open it: steer attach {shlex.quote(offer.session.name)}"
    if host and not host.in_shell:
        return _shows_there(host, offer.session.name, offer.session.id, offer.attach_id, opened, offer.session.folder)
    if offer.tab and offer.attach_id:
        why = own_tab.show(tab, offer.session.id, opened) if tab else NO_TAB
        if not why:
            return "in the background, and its tab shows it again."
        why = f"but its tab does not show it: {why}"
    elif offer.tab:
        why = f"because {why}"
    else:
        why = ""
    return f"in the background{', ' + why if why else ''}. Open it: steer attach {shlex.quote(offer.session.name)}"


@contextlib.contextmanager
def _listed_as(offer: Offer, session: move.Offer) -> Iterator[Callable[[], entries.Ticket] | None]:
    if not (offer.role or offer.entry):
        yield None
        return
    values = {"conversation": session.id, "folder": session.folder, "start": move._told(session), "tab": asdict(offer.tab) if offer.tab else None}
    if offer.entry:
        yield lambda: entries.again(session.name, **values)
        return
    old, before = entries.read(session.name), start_values.read(session.id)
    known = bool(old and old["open"] and old["conversation"] == session.id)
    if known:
        ticket = entries.again(session.name, **values, role=offer.role)
    else:
        background_list.end(session.name)
        ticket = entries.add(session.name, tool="claude", role=offer.role, **values)
    try:
        start_values.taken(session.id, [session.pid, session.began], offer.role, list(session.options))
        yield lambda: ticket
    except BaseException:
        ended = seat.runs(session.pid, int(session.began)) == seat.ENDED
        if known and not ended:
            entries.put_back(ticket, old)
        else:
            entries.give_up(ticket)
            if not ended:
                entries.close(session.name, ticket.number)
        if not ended:
            with contextlib.suppress(SourceError, OSError):
                start_values.put_back(session.id, before)
        raise


def _in_its_tab(tab: own_tab.Tab, session: move.Offer, then: str, goes_to_tab: Callable[[], None], ticket: Callable[[], entries.Ticket] | None = None) -> str:
    why = own_tab.not_free(tab)
    if why:
        return why
    _still_ended(session, then)
    try:
        goes_to_tab()
    except (SourceError, OSError):
        return "STEER-IT cannot write its note"
    if ticket:
        _start_in_tab(tab, session.name, session.id, session.folder, move._told(session), ticket(), then)
        return ""
    return own_tab.hand_over(tab, session.id, session.folder, move._told(session)) or _seen_there(session.name, lambda: own_tab.opened(session.id), then)


def _start_in_tab(tab: own_tab.Tab, name: str, conversation: str, folder: str, words: list[str], ticket: entries.Ticket, then: str) -> None:
    if why := own_tab.hand_over(tab, conversation, folder, words, ticket):
        entries.give_up(ticket)
        raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing: {why}. {then}")
    try:
        _seen_there(name, lambda: _opened_it(ticket, conversation), then)
        entries.saw(ticket)
    except SourceError:
        if copy := _copy_in(ticket, conversation):
            raise json_answer.Unsure(f"{name} ended, and Claude Code opened a copy of its conversation in place of it. The id of the session is {conversation}, the id of the copy is {copy}. The copy is not in the list of STEER-IT and has no role. End the copy in its tab first. {then}") from None
        raise


def _opened_it(ticket: entries.Ticket, conversation: str) -> bool:
    entry = entries.read(ticket.name)
    return bool(entry and entry["number"] == ticket.number and entry["process"] and role_holder.shows(conversation, entry["process"]["pid"], opened=True))


def _copy_in(ticket: entries.Ticket, conversation: str) -> str:
    entry = entries.read(ticket.name)
    if not entry or entry["number"] != ticket.number or not entry["process"]:
        return ""
    try:
        shown = next((str(each["sessionId"]) for each in claude._entries(move.QUICK_SECONDS) if each.get("pid") == entry["process"]["pid"] and each.get("sessionId")), conversation)
    except (SourceError, OSError):
        return ""
    if shown == conversation:
        return ""
    entries.not_this_one(ticket, entry["process"])
    return seen.clean(shown, 64)


def _seen_there(name: str, runs: Callable[[], bool], then: str) -> str:
    until, said = time.monotonic() + SEEN_WITHIN, ""
    while True:
        try:
            if runs():
                return ""
        except (SourceError, OSError) as error:
            said = f" {error}"
        if time.monotonic() > until:
            raise json_answer.Unsure(f"{name} ended and did not come back: its tab took the command that opens it again, but STEER-IT does not see it run yet.{said} Look at its tab first: Claude Code can ask something there. {then}")
        time.sleep(LOOKS_EACH)


def _still_ended(session: move.Offer, then: str) -> None:
    if _runs_again(session, then):
        raise json_answer.Unsure(f"{session.name} ended, and another program opened it again, so STEER-IT opened nothing. Look at it: steer attach {shlex.quote(session.name)}")


def _by_person(name: str) -> str:
    return f"A person can go on with it in a terminal: steer restart {shlex.quote(name)}"


def _runs_again(session: move.Offer, then: str) -> bool:
    try:
        return own_tab.runs(session.id)
    except (SourceError, OSError) as error:
        raise json_answer.Unsure(f"{session.name} ended, and STEER-IT opened nothing, because it cannot see if the session runs again: {error} {then}") from None


@contextlib.contextmanager
def _process(session: move.Offer, then: str) -> Iterator[int]:
    try:
        handle = os.pidfd_open(session.pid)
    except OSError:
        raise json_answer.Unsure(f"{session.name} ended in the meantime, and STEER-IT opened nothing. {then}") from None
    try:
        yield handle
    finally:
        os.close(handle)


def _changed(offer: Offer, now: Offer, hard: bool) -> str:
    if (now.session, now.attach_id, now.opens_in) != (offer.session, offer.attach_id, offer.opens_in):
        return "it changed"
    if ((offer.role or offer.entry) and now.tab != offer.tab) or now.host != offer.host:
        return "its tab changed"
    before, after = (offer.below, now.below) if hard else (offer.commands, now.commands)
    if new := sorted({*after} - {*before}):
        return f"{_listed(map(_shown, new))} started"
    return "what would get lost changed" if {*now.ends, *now.unknown} - {*offer.ends, *offer.unknown} or now.doubt not in ("", offer.doubt) else ""


@contextlib.contextmanager
def _note(session: move.Offer, person: bool, background: dict | None = None) -> Iterator[Callable[..., None]]:
    place = state_folder() / FOLDER / seen.path("", "claude", session.id).name
    note = half_way.note(session.id, session.name, session.folder, [session.pid, session.began]) | {"command": move.by_hand(session), "leaves_out": move.leaves_out(session), **({"background": background} if background else {})}
    seen._replace(place, note)
    try:
        yield lambda **more: seen._replace(place, note | more)
    except Exception:
        if not person and not _surely_runs(session.id):
            half_way.tell(seen.read(place))
        raise
    place.unlink(missing_ok=True)


def _surely_runs(session_id: str) -> bool:
    try:
        return own_tab.runs(session_id)
    except (SourceError, OSError):
        return False


def _kept_open(offer: Offer, below: Iterable[Program], beside: list[str], single: str) -> dict:
    return {"id": offer.attach_id, "opens_in": offer.opens_in, "below": [[program.pid, program.began, program.name] for program in below], "beside": beside, "role": single}


def _clock() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _given(write: Callable[[], None], name: str, then: str) -> None:
    try:
        write()
    except OSError as error:
        raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing, because it could not write its note ({error.strerror}). {then}") from None


@contextlib.contextmanager
def _role_free(held: Session, left: half_way.Background, then: str) -> Iterator[None]:
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(role.kept(held, again=True, before=left.beside, known=left.role))
        except SourceError as error:
            raise SourceError(f"STEER-IT did not open {held.name} again, because another session has its role or can have it. {str(error).rstrip('.')}. {then}") from None
        yield


def _left_open(name: str) -> tuple[Path, dict] | None:
    notes = [(place, note) for place, note in half_way.notes() if note.get("name") == name]
    if not notes:
        return None
    running = [entry for entry in claude._entries(move.QUICK_SECONDS) if entry.get("pid")]
    known = {entry.get("sessionId") for entry in running}
    ended = [found for found in notes if found[1]["id"] not in known]
    if not ended or any(entry.get("name") == name for entry in running):
        return None
    newest = max(ended, key=lambda found: found[1].get("at") or 0)
    return newest if half_way.background(newest[1]) and not half_way.worked_after(newest[1]) else None


def _open_left(place: Path, note: dict) -> list[str]:
    name, session_id, folder, left = note["name"], note["id"], note["place"], half_way.background(note)
    again = f"steer restart {shlex.quote(name)}"
    then = f"The conversation is saved. Try again with: {again}"
    by_hand = f"The conversation is saved. Try again later ({again}), or do it by hand. {_goes_on(note)}"
    held = Session(Group.IDLE, "claude", name, "", "", None, id=session_id, place=folder, pid=left.pid)
    with move._one_move(), _role_free(held, left, by_hand):
        if seen.read(place) != note:
            raise SourceError(f"{name} changed in the meantime. Run the command again")
        if (runs := seat.runs(left.pid, int(left.began))) == seat.UNKNOWN:
            raise json_answer.Unsure(f"STEER-IT cannot see if the old process {left.pid} of {name} ended, so STEER-IT opened nothing. The conversation is saved. {_goes_on(note)}")
        if runs != seat.ENDED:
            raise json_answer.Unsure(f"the old process {left.pid} of {name} did not end yet, so STEER-IT opened nothing. If it does not end, end it yourself: kill {left.pid}. {then}")
        if still := _living(Program(*each) for each in left.below):
            raise json_answer.Unsure(f"{name} ended, and STEER-IT opened nothing, because this still runs: {_listed(map(_shown, still))}. End it yourself: kill {' '.join(str(program.pid) for program in still)}. {then}")
        if pid := _with_words(lambda words: ("stop", left.attach_id) in itertools.pairwise(words)):
            raise json_answer.Unsure(f"the process {pid} still stops {name} and could stop it again after a new start, so STEER-IT opened nothing. {then}")
        if left.given is not None and 0 <= (since := _clock() - left.given) < LISTED_WITHIN:
            raise SourceError(f"{name} was started {int(since)} seconds ago, and Claude Code does not list it yet, so STEER-IT did not start it a second time. Try again in {int(LISTED_WITHIN - since) + 1} seconds: {again}")
        if pid := half_way.saved_pid(session_id) or _with_words(lambda words: any(word == session_id or word.endswith(f"={session_id}") for word in words)):
            raise json_answer.Unsure(f"{name} runs again or starts now in the process {pid}, and Claude Code does not list it, so STEER-IT opened nothing. The conversation is saved. Try again when that process ended ({again}). If it holds another conversation: {_goes_on(note)}")
        try:
            host = host_tab.of(session_id, left.attach_id, name, listed=_others)
        except SourceError as error:
            unsaved = " Unsent text in a tab is not saved." if isinstance(error, host_tab.SeveralTabs) else ""
            raise SourceError(f"STEER-IT did not open {name} again: {error}.{unsaved} {then}") from None
        if not Path(folder).is_dir():
            raise SourceError(f"STEER-IT did not open {name} again: its folder {shlex.quote(folder)} is gone. The conversation is saved. Put the folder back and try again ({again}), or forget it: delete {shlex.quote(str(place))}")
        session = move.Offer(session_id, name, folder, left.pid, left.began, _saved_options(left.attach_id), left.opens_in, left.opens_in != UNKNOWN, "", keeps=True)
        _detached(session, then)
        _still_ended(session, then)
        before = move._ids()
        if (wakes := _opens_in(left.attach_id, folder)) != left.opens_in:
            raise json_answer.Unsure(f"{name} ended in a restart that stopped half way, and STEER-IT opened nothing, because the mode in which Claude Code would open it changed since then, from {left.opens_in} mode to {wakes} mode. The conversation is saved. {_goes_on(note)}")
        _given(lambda: seen._replace(place, note | {"given": _clock(), "by": half_way.by_this_one()}), name, then)
        opened = move._go_on(session, before, "", by_hand)
        place.unlink(missing_ok=True)
        more = _came_back(session)
        if (wakes := _opens_in(opened, folder)) != left.opens_in:
            raise _other_mode(name, left.opens_in, wakes, more)
    there = _shows_there(host, name, session_id, left.attach_id, opened, folder) if host and not host.in_shell else f"in the background. Open it: steer attach {shlex.quote(name)}"
    json_answer.found(name, session_id)
    return [f"{name} had ended in a restart that stopped half way. It goes on now with the same conversation in {left.opens_in} mode, {there}", *more]


def _saved_options(attach_id: str) -> tuple[str, ...]:
    try:
        return tuple(start_values.given({"jobId": attach_id}))
    except ValueError:
        return ()


def _with_words(fits: Callable[[list[str]], bool]) -> int | None:
    for place in processes.PROCESSES.glob("[0-9]*/cmdline"):
        try:
            words = place.read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        if fits(words):
            return int(place.parent.name)
    return None


def _goes_on(note: dict) -> str:
    return f"{LOOK_FIRST if note.get('tab') else ''}Go on with it{note.get('leaves_out') or ''}: {note.get('command')}"


def _half_way(name: str, person: bool, besides: str = "") -> list[str]:
    with move._one_move():
        notes = [(place, note) for place, note in half_way.notes() if note.get("name") == name and note["id"] != besides]
        if not notes:
            return []
        entries = [entry for entry in claude._entries(move.QUICK_SECONDS) if entry.get("pid")]
        running, open_ones = {entry.get("sessionId"): entry["pid"] for entry in entries}, []
        for place, note in notes:
            pid = running.get(note.get("id"))
            if pid is None:
                open_ones.append((place, note))
            elif note.get("process") != [pid, move._began(pid)]:
                if person and not besides:
                    json_answer.no_question()
                place.unlink(missing_ok=True)
    open_ones.sort(key=lambda found: found[1].get("at") or 0, reverse=True)
    nexts = [_goes_on(note) if person else _by_person(name) for _, note in open_ones]
    forget = [f"To forget it, delete {shlex.quote(str(place))}. " if person else "" for place, _ in open_ones]
    if open_ones and all(entry.get("name") != name for entry in entries):
        raise SourceError(f"a restart of {name} stopped half way. The conversation is saved. {forget[0]}{nexts[0]}")
    return [f"An earlier restart of another session with the name {name} stopped half way. Its conversation is saved. {more}{then}" for then, more in zip(nexts, forget, strict=True)]


def _end(offer: Offer, handle: int, hard: bool, saves: Callable[[set[Program]], None], sent: Callable[[], None]) -> set[Program]:
    session, late, stopper = offer.session, set(), None
    try:
        if offer.attach_id:
            stopper = subprocess.Popen(["claude", "stop", offer.attach_id], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment())
            sent()
        else:
            signal.pidfd_send_signal(handle, signal.SIGTERM)
        if _gone(offer, handle, move.ENDS_WITHIN, late, saves):
            return late
        if not hard:
            raise json_answer.Unsure(f"{session.name} did not restart: it was told to end and still runs after {move.ENDS_WITHIN:.0f} seconds. STEER-IT opened nothing. A person can end it at once in a terminal: steer restart {session.name} --hard")
        signal.pidfd_send_signal(handle, signal.SIGKILL)
        if _gone(offer, handle, STOPS_WITHIN, late, saves):
            return late
        raise _refused(session.name, f"its process {session.pid} still runs after a hard end, and STEER-IT opened nothing")
    except ProcessLookupError:
        return late
    finally:
        if stopper is not None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                stopper.wait(LOOKS_EACH)
            if stopper.poll() is None:
                stopper.kill()
                stopper.wait()


def _gone(offer: Offer, handle: int, within: float, late: set[Program], saves: Callable[[set[Program]], None]) -> bool:
    until = time.monotonic() + within

    def finds(*more: int) -> None:
        if new := _new(offer, late, more) - late:
            late.update(new)
            saves(late)

    while True:
        finds(offer.session.pid)
        if select.select([handle], [], [], LOOKS_EACH)[0]:
            finds()
            return True
        if time.monotonic() > until:
            return False


def _new(offer: Offer, late: set[Program], more: tuple[int, ...] = ()) -> set[Program]:
    known = processes.every()
    roots = [*more, *(program.pid for program in {*offer.below, *late} if _is(program, known))]
    led = {offer.session.pid, *(program.pid for program in {*offer.below, *late})}
    found = {process for root in roots for process in processes.tree(root, known)} | {process for process in known.values() if process.group in led and process.began > offer.at}
    return {*_programs(process for process in found if process.pid != offer.session.pid)} - {*offer.below}


def _is(program: Program, known: dict[int, processes.Process]) -> bool:
    now = known.get(program.pid)
    return now is not None and now.began == program.began and now.state not in DEAD


def _living(programs: Iterable[Program]) -> list[Program]:
    known = processes.every()
    return sorted(program for program in programs if _is(program, known))


def _left(offer: Offer, late: set[Program]) -> list[Program]:
    until = time.monotonic() + SETTLES_WITHIN
    while (left := _living({*offer.below, *late})) and time.monotonic() < until:
        time.sleep(LOOKS_EACH)
    return left


def _clear(offer: Offer, late: set[Program]) -> list[Program]:
    for number in (signal.SIGTERM, signal.SIGKILL):
        for program in _living(offer.below):
            _tell(program, number)
        until = time.monotonic() + STOPS_WITHIN
        while _living({*offer.below, *late}) and time.monotonic() < until:
            late |= _new(offer, late)
            time.sleep(LOOKS_EACH)
        if not _living(offer.below):
            break
    return _living({*offer.below, *late})


def _tell(program: Program, number: int) -> None:
    with contextlib.suppress(OSError):
        handle = os.pidfd_open(program.pid)
        try:
            if _living([program]):
                signal.pidfd_send_signal(handle, number)
        finally:
            os.close(handle)


def _other_mode(name: str, before: str, wakes: str, more: list[str]) -> SourceError:
    return SourceError(f"{name} runs again, but the mode in which Claude Code opens it changed at the same time, from {before} mode to {wakes} mode. {' '.join([*more, 'Look at its mode before you go on'])}: steer attach {shlex.quote(name)}")


def _came_back(session: move.Offer) -> list[str]:
    lost, unknown = _back(session)
    return [*([f"It came back without {_listed(lost)}."] if lost else []), *([f"STEER-IT cannot see if this came back: {_listed(unknown)}."] if unknown else [])]


def _back(session: move.Offer) -> tuple[list[str], list[str]]:
    try:
        record, about = start_values.read(session.id), claude.running(session.id)
        if not record or not about:
            return [], ["what it had at its start"]
        lost, unknown = start_values.compared(record, about)
        if not lost and not unknown:
            start_values.moved(session.id, [session.pid, session.began], list(session.options))
        return lost, unknown
    except (OSError, ValueError, SourceError):
        return [], ["what it had at its start"]
