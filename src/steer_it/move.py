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
from dataclasses import dataclass
from pathlib import Path

from steer_it import asked, claude, consent, tracker
from steer_it.session import SourceError, run_tool, state_folder

SETTING = "move_sessions"
ASK, ALWAYS = "ask", "always"
MANUAL = "manual"
ASKS_FIRST = (MANUAL, "plan", "dontAsk")
ENDS_WITHIN = 10.0
OPENS_WITHIN = 10.0
QUICK_SECONDS = 5
SHELLS = ("sh", "bash", "zsh", "dash", "fish")
WITH_ONE = ("--model", "--effort", "--agent", "--agents", "--settings", "--setting-sources", "--fallback-model", "--autocompact", "--system-prompt", "--append-system-prompt", "--plugin-dir")
WITH_SOME = ("--add-dir", "--mcp-config", "--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--tools")
ALONE = ("--strict-mcp-config", "--restricted", "--safe-mode", "--bare", "--disable-slash-commands", "--chrome", "--no-chrome")
REPLACED = ("--name", "-n", "--session-id")
REPLACED_OPEN = ("--resume", "-r")
REPLACED_ALONE = ("--continue", "-c", "--fork-session")
SKIPS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")
UNSEEN = ("text that you typed and did not send", "background commands, monitors and subagents that STEER-IT cannot see", "a timer, in some cases", "changes of the model or the effort since the session started")
BY_BACKGROUND = "Type /background in its window: the session goes on with its mode, its model and its background commands, and STEER-IT can open it"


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
    lost: tuple[str, ...] = ()
    unseen: tuple[str, ...] = UNSEEN
    why_not: str = ""


@dataclass(frozen=True, repr=False)
class Moved:
    id: str
    name: str
    attach_id: str
    tab_stays: bool


def look(session_id: str) -> Offer:
    found = [entry for entry in claude._entries(QUICK_SECONDS) if entry.get("sessionId") == session_id and entry.get("pid")]
    if len(found) != 1:
        return Offer(session_id, session_id[:8], why_not="the session does not run, or it runs twice")
    entry = found[0]
    name, folder = str(entry.get("name") or session_id[:8]), str(entry.get("cwd") or "")
    offer = Offer(session_id, name, folder)
    if entry.get("kind") != "interactive":
        return _not(offer, "it runs in the background already, so STEER-IT can open it")
    if entry.get("status") != "idle" or entry.get("waitingFor") or session_id in asked.open_ids():
        return _not(offer, f"it works or waits for an answer. {BY_BACKGROUND}. Or try again when it is idle")
    if not Path(folder).is_dir():
        return _not(offer, "its folder is gone")
    pid = int(entry["pid"])
    began = str(claude.saved(pid, session_id).get("procStart") or "")
    if not began or began != _began(pid) or not _mine(pid):
        return _not(offer, f"STEER-IT cannot prove which process it is. {BY_BACKGROUND}")
    try:
        options, mode = _options(_words(pid))
    except ValueError as unknown:
        return _not(offer, f"it was started with {unknown}, which STEER-IT cannot take along. {BY_BACKGROUND}")
    shells = _shells(pid)
    lost = (f"{shells} running {'command' if shells == 1 else 'commands'} of the session",) if shells else ()
    return Offer(session_id, name, folder, pid, began, tuple(options), mode if mode in ASKS_FIRST else MANUAL, mode in ASKS_FIRST, lost)


def _not(offer: Offer, why: str) -> Offer:
    return Offer(offer.id, offer.name, offer.folder, why_not=why)


def says(offer: Offer) -> list[str]:
    if offer.why_not:
        return [f"{offer.name} cannot move here now: {offer.why_not}."]
    mode = f"It opens in {offer.mode} mode, as it started." if offer.mode_known else f"STEER-IT cannot see its permission mode, so it opens in {MANUAL} mode and asks you before each step."
    here = f"Move it here: STEER-IT ends it in the other window and opens the same conversation here. {mode}"
    lines = [f"{offer.name} runs in another window.", *(["This ends: " + ", ".join(offer.lost) + "."] if offer.lost else []), "This can get lost: " + ", ".join(offer.unseen) + "."]
    return [*lines, f"{BY_BACKGROUND}.", here] if offer.lost else [*lines, here, f"{BY_BACKGROUND}."]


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


def here(offer: Offer) -> Moved:
    if offer.why_not:
        raise SourceError(f"{offer.name} did not move: {offer.why_not}.")
    with _one_move():
        try:
            handle = os.pidfd_open(offer.pid)
        except OSError:
            raise SourceError(f"{offer.name} did not move: it ended in the meantime. Continue it by hand: {by_hand(offer)}") from None
        try:
            now = look(offer.id)
            if now.why_not:
                raise SourceError(f"{offer.name} did not move: {now.why_not}.")
            if now != offer:
                raise SourceError(f"{offer.name} did not move: it changed since you read the offer. Open it again to read the new one.")
            terminal = _terminal(offer.pid)
            signal.pidfd_send_signal(handle, signal.SIGTERM)
            if not select.select([handle], [], [], ENDS_WITHIN)[0]:
                raise SourceError(f"{offer.name} did not move: it was told to end and still runs after {ENDS_WITHIN:.0f} seconds. STEER-IT opened nothing. Look at its window.")
        finally:
            os.close(handle)
        return Moved(offer.id, offer.name, _go_on(offer), _in_use(terminal))


def by_hand(offer: Offer) -> str:
    return f"cd {shlex.quote(offer.folder)} && claude --resume {shlex.quote(offer.id)} {shlex.join(_told(offer))}"


def _told(offer: Offer) -> list[str]:
    own = [] if "--settings" in offer.options else claude._settings(offer.name)
    return [f"--name={offer.name}", f"--permission-mode={offer.mode}", *own, *offer.options]


def _go_on(offer: Offer) -> str:
    try:
        run_tool("claude", "--bg", "--resume", offer.id, *_told(offer), folder=offer.folder)
        deadline = time.monotonic() + OPENS_WITHIN
        while True:
            for entry in claude._entries():
                if entry.get("sessionId") == offer.id and entry.get("pid") and entry.get("id"):
                    return str(entry["id"])
            if time.monotonic() > deadline:
                raise SourceError(f"claude agents does not list it after {OPENS_WITHIN:.0f} seconds.")
            time.sleep(0.2)
    except (SourceError, OSError) as error:
        raise SourceError(f"{offer.name} ended in the other window, but it did not open here: {error} The conversation is saved. Continue it by hand: {by_hand(offer)}") from None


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
            raise SourceError("STEER-IT moves another session now. Try again when it is done.") from None
        yield


def _words(pid: int) -> list[str]:
    try:
        words = [os.fsdecode(word) for word in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]]
    except OSError:
        words = []
    at = next((at for at, word in enumerate(words[:2]) if Path(word).name == "claude"), None)
    if at is None:
        raise ValueError("a command that STEER-IT does not know")
    return words[at + 1 :]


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
            kept += [option, *values] if option in WITH_SOME else []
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


def _processes() -> Iterator[int]:
    return (int(name) for name in os.listdir("/proc") if name.isdigit())


def _shells(pid: int) -> int:
    count = 0
    for child in _processes():
        with contextlib.suppress(OSError):
            if _stat(child)[1:2] == [str(pid)] and Path(f"/proc/{child}/comm").read_text(errors="replace").strip() in SHELLS:
                count += 1
    return count


def _terminal(pid: int) -> str:
    fields = _stat(pid)
    return fields[4] if len(fields) > 4 else "0"


def _in_use(terminal: str) -> bool:
    return terminal != "0" and any(_terminal(pid) == terminal for pid in _processes())


def run(name: str | None, choice: str | None) -> int:
    try:
        if not sys.stdin.isatty() or any(variable in os.environ for variable in tracker.AGENTS):
            raise SourceError("only a person in a terminal can move a session. Run it there yourself: steer move NAME")
        if choice:
            save(choice)
            print(f"{SETTING} is {choice} now.")
        if name:
            _move(name)
        elif not choice:
            print(f"{SETTING} is {setting()}. Change it with: steer move --setting {ASK} or {ALWAYS}")
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _move(name: str) -> None:
    ids = claude.session_ids(name)
    if len(ids) != 1:
        raise SourceError(f"{len(ids)} running Claude Code sessions have the name {name}. Run: claude agents")
    offer = look(ids[0])
    print("\n".join(says(offer)))
    if offer.why_not:
        raise SourceError(f"{name} did not move.")
    if asks_first(offer) and input("Move it here? [y] yes  [n] no  ").strip().lower() not in ("y", "yes"):
        print("Nothing changed.")
        return
    moved = here(offer)
    print(f"{name} runs in STEER-IT now. Open it: steer attach {name}" + ("\nIts old tab is still open. Close it by hand." if moved.tab_stays else ""))
