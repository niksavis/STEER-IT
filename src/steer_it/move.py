import contextlib
import fcntl
import json
import os
import select
import shlex
import signal
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from steer_it import asked, claude, consent, free_of_secrets, host_tab, idle, json_answer, processes, role, seen, start_values, tracker
from steer_it.processes import SHELLS
from steer_it.session import TRACKER_SESSION, OnlyPerson, SourceError, run_tool, state_folder

SETTING = "move_sessions"
ASK, ALWAYS = "ask", "always"
MANUAL = "manual"
ASKS_FIRST = (MANUAL, "plan", "dontAsk")
CHOICES = (MANUAL, "auto")
SPACES = ("mnt", "net", "user", "pid", "ipc", "uts", "cgroup")
ENDS_WITHIN = 10.0
OPENS_WITHIN = 10.0
QUICK_SECONDS = 5
WITH_ONE = ("--model", "--effort", "--agent", "--agents", "--settings", "--setting-sources", "--fallback-model", "--autocompact", "--system-prompt", "--append-system-prompt", "--plugin-dir")
WITH_SOME = ("--add-dir", "--mcp-config", "--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--tools")
ALONE = ("--strict-mcp-config", "--restricted", "--safe-mode", "--bare", "--disable-slash-commands", "--chrome", "--no-chrome")
REPLACED = ("--name", "-n", "--session-id")
REPLACED_OPEN = ("--resume", "-r")
REPLACED_ALONE = ("--continue", "-c", "--fork-session")
SKIPS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")
UNSEEN = ("text that you typed and did not send", "background commands, monitors and subagents that STEER-IT cannot see", "a timer, in some cases", "changes of the model or the effort since the session started")
BY_BACKGROUND = "Type /background in its window: the session goes on with its mode, its model and its background commands, and STEER-IT can open it"
NO_MESSAGE = "it has no message yet, so Claude Code saved no conversation that could go on"
WOULD_COPY = "it was in the background before, and Claude Code would open a copy of it under another id"
ROLE_ENDS = "Do not type /background in its window: this session was started with an agent, and /background goes on without that agent, so the session would lose its role"

_words = start_values.words


@dataclass(frozen=True, repr=False)
class Offer:
    id: str
    name: str
    folder: str = ""
    pid: int = 0
    began: str = ""
    options: tuple[str, ...] = ()
    mode: str = MANUAL
    mode_known: bool = False
    size: str = ""
    named: str = ""
    lost: tuple[str, ...] = ()
    unseen: tuple[str, ...] = UNSEEN
    advice: str = field(default="", compare=False)
    why_not: str = ""
    keeps: bool = False


@dataclass(frozen=True, repr=False)
class Moved:
    id: str
    name: str
    attach_id: str
    tab_stays: bool


def look(session_id: str) -> Offer:
    found = [entry for entry in claude._entries(QUICK_SECONDS) if entry.get("sessionId") == session_id and entry.get("pid")]
    if len(found) != 1:
        return Offer(session_id, session_id[:8], why_not="it does not run, or it runs twice")
    entry = found[0]
    name, folder = str(entry.get("name") or session_id[:8]), str(entry.get("cwd") or "")
    offer = Offer(session_id, name, folder, advice=_advice(int(entry["pid"]), session_id))
    if entry.get("kind") != "interactive":
        return _not(offer, "it runs in the background already, so STEER-IT can open it")
    if entry.get("status") != "idle" or entry.get("waitingFor") or session_id in asked.open_ids():
        return _not(offer, _joined("it works or waits for an answer", "Try again when it is idle", offer.advice))
    if not Path(folder).is_dir():
        return _not(offer, "its folder is gone")
    if not claude.has_conversation(session_id):
        return _not(offer, f"{NO_MESSAGE}. Send it a message first, or leave it in its window")
    pid = int(entry["pid"])
    if not (began := _proven(pid, session_id)):
        return _not(offer, "STEER-IT cannot prove which process it is. Leave it in its window")
    if not _spaces(pid) or _spaces(pid) != _spaces(os.getpid()):
        return _not(offer, "it runs in a sandbox, and here it would run without it. Leave it in its window")
    if was_in_background(session_id):
        return _not(offer, f"{WOULD_COPY}. Leave it in its window")
    try:
        if typed := host_tab.unsent(session_id, "", name, pid):
            return _not(offer, typed)
    except SourceError as error:
        return _not(offer, str(error))
    try:
        options, mode = _options(_words(pid))
        tracked = start_values.tracker(session_id, options, claude.saved(pid, session_id))
        options, size = start_values.sized(session_id, _with_name(options, name if tracked is None else tracked), folder)
    except ValueError as unknown:
        return _not(offer, _joined(f"it was started with {unknown}, which STEER-IT cannot take along", offer.advice or "Leave it in its window"))
    shells = _shells(pid)
    lost = (f"{shells} running {'command or tool server' if shells == 1 else 'commands or tool servers'} of the session",) if shells else ()
    return Offer(session_id, name, folder, pid, began, tuple(options), mode if mode in ASKS_FIRST else MANUAL, mode in ASKS_FIRST, size, named(name, tracked), lost, advice=offer.advice)


def named(name: str, tracked: str | None) -> str:
    if tracked is None:
        return f"STEER-IT does not know its tracker session name, so it gets {name}. Records that it claimed under another name then look like the records of another session."
    if tracked == name:
        return ""
    return f"It goes on with the tracker session name {seen.clean(tracked, 128)}." if tracked else "It has no tracker session name and gets none."


def _joined(*parts: str) -> str:
    return ". ".join(part for part in parts if part)


def _proven(pid: int, session_id: str) -> str:
    began = str(claude.saved(pid, session_id).get("procStart") or "")
    return began if began == _began(pid) and _mine(pid) else ""


def _advice(pid: int, session_id: str) -> str:
    agent = claude.saved(pid, session_id).get("agent", "")
    try:
        options = {word.partition("=")[0] for word in _words(pid)}
    except ValueError:
        return ""
    if not isinstance(agent, str) or not _proven(pid, session_id):
        return ""
    if agent not in ("", role.NO_AGENT) or "--agent" in options:
        return ROLE_ENDS
    return "" if options & {*start_values.TEXTS} else BY_BACKGROUND


def _not(offer: Offer, why: str) -> Offer:
    return Offer(offer.id, offer.name, offer.folder, why_not=why)


def says(offer: Offer) -> list[str]:
    if offer.why_not:
        return [f"{offer.name} cannot move here now: {offer.why_not}."]
    mode = f"It opens in {offer.mode} mode, as it started." if offer.mode_known else f"STEER-IT cannot see its permission mode, so it opens in {MANUAL} mode and asks you before each step."
    here = f"Move it here: STEER-IT ends it in the other window and opens the same conversation here. {mode} {offer.size}.{offer.named and f' {offer.named}'}"
    lines = [f"{offer.name} runs in another window.", *(["This ends: " + ", ".join(offer.lost) + "."] if offer.lost else []), "This can get lost: " + ", ".join(offer.unseen) + "."]
    advice = [f"{offer.advice}."] if offer.advice else []
    return [*lines, *advice, here] if offer.lost else [*lines, here, *advice]


def asks_first(offer: Offer) -> bool:
    return setting() != ALWAYS or bool(offer.lost)


def setting() -> str:
    try:
        return ALWAYS if consent.found(SETTING) == ALWAYS else ASK
    except (OSError, ValueError):
        return ASK


def save(value: str) -> None:
    if value not in (ASK, ALWAYS):
        raise ValueError(f"{SETTING} is {ASK} or {ALWAYS}")
    consent.put(SETTING, value)


def here(offer: Offer, mode: str = "") -> Moved:
    if offer.why_not:
        raise SourceError(f"{offer.name} did not move: {offer.why_not}.")
    if mode and mode not in (offer.mode, *CHOICES):
        raise SourceError(f"{offer.name} did not move: it can go on in the mode {' or '.join(dict.fromkeys((offer.mode, *CHOICES)))}.")
    chosen = replace(offer, mode=mode or offer.mode)
    with _one_move():
        try:
            handle = os.pidfd_open(offer.pid)
        except OSError:
            raise SourceError(_ended(chosen)) from None
        try:
            now = look(offer.id)
            if now.why_not:
                raise SourceError(f"{offer.name} did not move: {now.why_not}.")
            if now != offer:
                raise SourceError(f"{offer.name} did not move: it changed since you read the offer. Open it again to read the new one.")
            others = _others(offer.pid)
            with _closed(offer):
                try:
                    signal.pidfd_send_signal(handle, signal.SIGTERM)
                except ProcessLookupError:
                    raise SourceError(_ended(chosen)) from None
                is_ended = bool(select.select([handle], [], [], ENDS_WITHIN)[0])
            if not is_ended:
                raise json_answer.Unsure(f"{offer.name} did not move: it was told to end and still runs after {ENDS_WITHIN:.0f} seconds. STEER-IT opened nothing. Look at its window. When it has ended there: {_go_on_by_hand(chosen)}")
        finally:
            os.close(handle)
        opened = _go_on(chosen, _ids())
        with contextlib.suppress(OSError, ValueError, SourceError):
            start_values.moved(offer.id, [offer.pid, offer.began], list(offer.options))
        return Moved(offer.id, offer.name, opened, any(_began(pid) == began for pid, began in others))


@contextlib.contextmanager
def _closed(offer: Offer) -> Iterator[None]:
    views = []
    try:
        try:
            views = host_tab.every_view(offer.id, "", offer.name, offer.pid)
            why = views and (host_tab.lock(views) or host_tab.unsent(offer.id, "", offer.name, offer.pid))
        except SourceError as error:
            why = str(error)
        if why:
            raise SourceError(f"{offer.name} did not move: {why}.")
        yield
    finally:
        for view in views:
            host_tab.unlock(view.tab)


def _ended(offer: Offer) -> str:
    return f"{offer.name} did not move: it ended in the meantime. {_go_on_by_hand(offer)}"


def _go_on_by_hand(offer: Offer) -> str:
    return f"The conversation is saved. Run claude agents first: when it lists {offer.name}, open it with steer attach {shlex.quote(offer.name)}. Only when it does not, go on by hand{leaves_out(offer)}: {by_hand(offer)}"


def by_hand(offer: Offer) -> str:
    return f"cd {shlex.quote(offer.folder)} && claude --resume {shlex.quote(offer.id)} {shlex.join(_told(replace(offer, options=tuple(_without_secrets(offer)[0]))))}"


def leaves_out(offer: Offer) -> str:
    out = _without_secrets(offer)[1]
    return f" and add {' and '.join(out)} yourself, which STEER-IT leaves out because a secret can be in it" if out else ""


def _without_secrets(offer: Offer) -> tuple[list[str], list[str]]:
    return free_of_secrets.parted(offer.options, WITH_ONE, offer.folder)


def _told(offer: Offer) -> list[str]:
    return [] if offer.keeps else [f"--name={offer.name}", f"--permission-mode={offer.mode}", *offer.options]


def _with_name(options: list[str], name: str) -> list[str]:
    chosen = {**({} if name else dict.fromkeys(TRACKER_SESSION, "")), claude.TRACKER_SESSION: name}
    if "--settings" not in options:
        return [f"--settings={json.dumps({'env': chosen})}", *options]
    at = options.index("--settings") + 1
    if options.count("--settings") != 1 or at == len(options):
        raise ValueError("settings in a form that it cannot read")
    try:
        settings = json.loads(options[at])
        merged = json.dumps(settings | {"env": settings.get("env", {}) | chosen})
    except (ValueError, AttributeError, TypeError):
        raise ValueError("a settings file or settings that it cannot add to") from None
    return [*options[:at], merged, *options[at + 1 :]]


def _go_on(offer: Offer, before: set[str] | None, then: str = "", by_hand: str = "") -> str:
    said = ""
    try:
        run_tool("claude", "--bg", "--resume", offer.id, *_told(offer), folder=offer.folder)
    except (SourceError, OSError) as error:
        said = str(error)
    deadline = time.monotonic() + OPENS_WITHIN
    while True:
        found = []
        try:
            found = [entry for entry in claude._entries(QUICK_SECONDS) if entry.get("pid") and entry.get("id")]
        except (SourceError, OSError) as error:
            said = said or str(error)
        if own := next((entry for entry in found if claude.opened(entry, offer.id)), None):
            return str(own["id"])
        if copy := next((entry for entry in found if _is_copy(entry, offer, before)), None):
            raise json_answer.Unsure(f"{offer.name} ended, and Claude Code opened a copy of its conversation in place of it. The id of the session is {offer.id}, the id of the copy is {seen.clean(str(copy.get('sessionId')), 64)}. The conversation of the session is saved. Look at the copy: claude attach {shlex.quote(seen.clean(str(copy['id']), 64))}")
        if time.monotonic() > deadline:
            late = "When it shows up later, look at its mode before you go on, because it can be another one than before. " if offer.keeps else ""
            raise json_answer.Unsure(f"{offer.name} ended and did not come back: STEER-IT does not see it run again{f'. {late}{then}' if then else f'. {said or "claude agents does not show it as open."} {late}{by_hand or _go_on_by_hand(offer)}'}")
        time.sleep(0.2)


def _ids() -> set[str] | None:
    try:
        return {str(entry.get("sessionId")) for entry in claude._entries(QUICK_SECONDS)}
    except (SourceError, OSError):
        return None


def _is_copy(entry: dict, offer: Offer, before: set[str] | None) -> bool:
    if entry.get("sessionId") == offer.id or (before is not None and str(entry.get("sessionId")) in before):
        return False
    return _job(str(entry["id"])).get("copiedFromSessionId") == offer.id or (before is not None and entry.get("name") == offer.name)


def was_in_background(session_id: str) -> bool:
    return any(session_id in (held.get("sessionId"), held.get("resumeSessionId")) for held in map(seen.read, (claude._config() / "jobs").glob("*/state.json")))


def _job(attach_id: str) -> dict:
    return seen.read(claude._config() / "jobs" / attach_id / "state.json") if attach_id.isalnum() else {}


def _answer(question: str) -> str:
    json_answer.no_question()
    try:
        return input(question).strip().lower()
    except EOFError:
        print()
        return ""


def came_from(attach_id: str) -> str:
    if not attach_id.isalnum():
        return ""
    try:
        found = json.loads((claude._config() / "jobs" / attach_id / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    before = found.get("movedFromSessionId") if isinstance(found, dict) else None
    return before if isinstance(before, str) else ""


@contextlib.contextmanager
def _one_move() -> Iterator[None]:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(folder / "move.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SourceError("STEER-IT moves or restarts another session now. Try again when it is done.") from None
        yield


def _options(words: list[str]) -> tuple[list[str], str]:
    kept, mode, left = [], "", list(words)
    while left:
        word = left.pop(0)
        if word == "--":
            break
        if not word.startswith("-") or word in (*ALONE, *REPLACED_ALONE, *SKIPS):
            kept += [word] if word in ALONE else []
            continue
        option, equals, value = word.partition("=")
        if option == "--permission-mode" or option in (*WITH_ONE, *REPLACED):
            if not equals:
                if not left:
                    raise ValueError(option)
                value = left.pop(0)
            mode = value if option == "--permission-mode" else mode
            kept += [option, value] if option in WITH_ONE else []
        elif option in (*WITH_SOME, *REPLACED_OPEN):
            values = [value] if equals else []
            while left and not equals and not left[0].startswith("-") and not (values and option in REPLACED_OPEN):
                values.append(left.pop(0))
            if option in WITH_SOME:
                kept += [word] if value.startswith("-") else [option, *values]
        else:
            raise ValueError(option if option.isprintable() else "an option that STEER-IT does not know")
    return kept, mode


def _stat(pid: int) -> list[str]:
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
    except OSError:
        return []


def _began(pid: int) -> str:
    fields = _stat(pid)
    return fields[19] if len(fields) > 19 else ""


def _mine(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}").stat().st_uid == os.getuid()
    except OSError:
        return False


def _spaces(pid: int) -> list[str]:
    try:
        return [os.readlink(f"/proc/{pid}/ns/{space}") for space in SPACES]
    except OSError:
        return []


def _processes() -> Iterator[int]:
    return (int(name) for name in os.listdir("/proc") if name.isdigit())


def _shells(pid: int) -> int:
    count, ours = 0, idle.own(pid, _began(pid), role.programs(), processes.every())
    for child in _processes():
        with contextlib.suppress(OSError):
            if child not in ours and _stat(child)[1:2] == [str(pid)] and Path(f"/proc/{child}/comm").read_text(errors="replace").strip() in SHELLS:
                count += 1
    return count


def _terminal(pid: int) -> str:
    fields = _stat(pid)
    return fields[4] if len(fields) > 4 else "0"


def _others(pid: int) -> list[tuple[int, str]]:
    terminal = _terminal(pid)
    return [(other, _began(other)) for other in _processes() if terminal != "0" and other != pid and _terminal(other) == terminal]


def run(name: str | None, choice: str | None) -> int:
    try:
        if not sys.stdin.isatty() or any(variable in os.environ for variable in tracker.AGENTS):
            raise OnlyPerson("only a person in a terminal can move a session. Run it there yourself: steer move NAME")
        if name:
            json_answer.opens_here()
        if choice:
            save(choice)
            print(f"{SETTING} is {choice} now.")
        if name:
            _move(name)
        elif not choice:
            print(f"{SETTING} is {setting()}. Change it with: steer move --setting {ASK} or {ALWAYS}")
    except (SourceError, OSError, ValueError) as error:
        return json_answer.tell(error)
    return 0


def _move(name: str) -> None:
    ids = claude.session_ids(name)
    if len(ids) != 1:
        raise SourceError(f"{len(ids)} running Claude Code sessions have the name {name}. Run: claude agents")
    offer = look(ids[0])
    print("\n".join(says(offer)))
    if offer.why_not:
        raise SourceError(f"{name} did not move.")
    if asks_first(offer) and _answer("Move it here? [y] yes  [n] no  ") not in ("y", "yes"):
        print("Nothing changed.")
        return
    moved = here(offer)
    print(f"{name} runs in STEER-IT now. Open it: steer attach {name}" + ("\nIts old tab is still open. Close it by hand." if moved.tab_stays else ""))
