import contextlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from steer_it import codex, copilot, engine, seat, wall
from steer_it.session import SourceError, process_folder, state_folder

FILE = "tabs.json"
BOOT = Path("/proc/sys/kernel/random/boot_id")
PROCESSES = Path("/proc")
ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")
TOOLS = ("claude", "codex", "copilot")
FULL = "--full-access"
MOST, LONGEST, LARGEST = 200, 4096, 1_000_000
GONE_AFTER = 5.0
OLD_ENDS_WITHIN = 10.0
FAULTS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)
PROGRAM = ("-P", "-m", "steer_it")
SAYS = ("sh", "-c", "printf '%s\\n' \"$1\"; exit 1", "sh")
NO_CONVERSATION = "steer: the tab {name} has no conversation that STEER-IT can open again: no message was sent in it, or its start had not finished. Press F12, then s, to start a new session."
WHICH = "steer: Codex had more than one conversation open in the tab {name}, and STEER-IT cannot tell which one was the last. Open the one that you want in a terminal in {place}:\n{commands}"
OPEN_ONE = "steer attach {id} --tool codex"
NO_FOLDER = "steer: the tab {name} cannot go on, because its folder {place} does not exist. Bring the folder back, then run steer after the next restart, or close this tab with x in the cockpit."
LINKED = "steer: the tab {name} cannot go on: {reason}"
NOT_OPENED = "the tab {name} did not open again: {reason}"
READS = "Codex is read-only in: {names}. To let it change files, type /permissions there"
NOTE = "Opened again read-only. To let Codex change files, type /permissions"
NOTE_OTHERS = "Also: {commands}. Read-only, change it: /permissions"
OTHERS = "{name} had more than one conversation open, and the last one is back. For another one: {commands}"
OTHER_RUNS = "another STEER-IT with the same state folder still runs, so the tabs of this one do not come back after a restart"
NOT_SAVED = "STEER-IT cannot save its list of tabs, so they do not come back after a restart: {reason}"


@dataclass(frozen=True, repr=False)
class Tab:
    tool: str
    name: str
    key: str = ""
    place: str = ""
    id: str = ""
    full: bool = False
    handle: str = ""
    others: tuple[str, ...] = ()
    opened: dict[str, int] = field(default_factory=dict)


def place() -> Path:
    return state_folder() / FILE


def identity(hosting: engine.Engine) -> str:
    pid = hosting.server()
    return f"{_boot()} {pid} {seat.started(pid)}"


def lives(known: str) -> bool:
    words = known.split()
    return known.isascii() and len(words) == 3 and words[0] == _boot() and words[1].isdigit() and words[2].isdigit() and str(seat.started(int(words[1]))) == words[2]


def _boot() -> str:
    return BOOT.read_text(encoding="utf-8").strip()


def read() -> tuple[str, list[Tab]]:
    try:
        with place().open(encoding="utf-8") as file:
            found = json.loads(file.read(LARGEST))
        return str(found["engine"]), [tab for one in found["tabs"][:MOST] if (tab := _sound(one))]
    except FAULTS:
        return "", []


def _sound(one: object) -> Tab | None:
    try:
        tab = Tab(**{**one, "others": tuple(one.get("others", ()))})
        words = (tab.tool, tab.name, tab.key, tab.place, tab.id, tab.handle)
        fits = all(isinstance(word, str) and len(word) <= LONGEST for word in words) and isinstance(tab.full, bool) and len(tab.others) <= MOST and all(isinstance(other, str) and ID.fullmatch(other) for other in (*tab.others, *tab.opened)) and all(type(when) is int for when in tab.opened.values())
        known = tab.tool in ("", *TOOLS) and (not tab.id or ID.fullmatch(tab.id)) and (not tab.key or engine.KEY.fullmatch(tab.key))
        return replace(tab, name=engine.printable(tab.name) or engine.NO_NAME) if fits and known and (not tab.handle or engine.WINDOW_ID.fullmatch(tab.handle)) else None
    except (TypeError, AttributeError):
        return None


def _write(running: str, tabs: list[Tab]) -> None:
    target = place()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, part = tempfile.mkstemp(dir=target.parent, prefix=".tabs-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps({"engine": running, "tabs": [_entry(tab) for tab in tabs[:MOST]]}))
        os.replace(part, target)
    finally:
        Path(part).unlink(missing_ok=True)


def _entry(tab: Tab) -> dict:
    entry = asdict(tab)
    return {name: value for name, value in entry.items() if value or name not in ("others", "opened")}


def forget() -> None:
    place().unlink(missing_ok=True)


def writers() -> dict[str, int]:
    return {conversation: pid for held in _held().values() for conversation, pid in held.items()}


def _held() -> dict[str, dict[str, int]]:
    found = {}
    for tool, read_locks in (("codex", codex.writers), ("copilot", copilot.processes)):
        with contextlib.suppress(SourceError, OSError):
            found[tool] = read_locks()
    return found


def _conversations(windows: Iterable[engine.Window]) -> dict[str, list[tuple[str, str, int]]]:
    panes = {window.pane_pid: window.handle for window in windows if window.pane_pid and not window.ended}
    found: dict[str, list[tuple[str, str, int]]] = {}
    for tool, held in _held().items() if panes else ():
        for conversation, pid in held.items():
            with contextlib.suppress(OSError):
                if (handle := panes.get(os.getsid(pid))) and ID.fullmatch(conversation):
                    found.setdefault(handle, []).append((tool, conversation, pid))
    for pid, handle in panes.items():
        if attached := _attached(pid):
            found[handle] = [("claude", attached, pid)]
    return found


def _attached(pid: int) -> str:
    try:
        words = (PROCESSES / str(pid) / "cmdline").read_bytes().decode(errors="replace").rstrip("\0").split("\0")
    except OSError:
        return ""
    return words[-1] if len(words) >= 3 and Path(words[-3]).name == "claude" and words[-2] == "attach" and ID.fullmatch(words[-1]) else ""


class Tabs:
    def __init__(self, hosting: engine.Engine) -> None:
        self.hosting = hosting
        self.running = ""
        self.tabs: list[Tab] = []
        self.saved: list[Tab] | None = None
        self.missing: dict[str, float] = {}
        self.until = time.monotonic() + OLD_ENDS_WITHIN
        self.said: list[str] = []
        self.back: list[Tab] = []
        self.stuck: list[str] = []
        self.refused: set[str] = set()
        self._begin()

    def _begin(self) -> None:
        running = identity(self.hosting)
        known, tabs = read()
        if known != running and lives(known):
            self.said.append(OTHER_RUNS)
            return
        self.running = running
        self.tabs = tabs if known == running else [replace(tab, handle="") for tab in tabs]
        self._save()

    def _save(self) -> None:
        if not self.running or self.tabs == self.saved:
            return
        try:
            _write(self.running, self.tabs)
        except OSError as error:
            if self.saved is not None or not self.said:
                self.said.append(NOT_SAVED.format(reason=error.strerror or type(error).__name__))
        self.saved = list(self.tabs)

    def open_due(self, windows: list[engine.Window]) -> dict[str, Tab]:
        if all(tab.handle for tab in self.tabs):
            return {}
        busy = writers() if time.monotonic() < self.until else {}
        known = {tab.handle for tab in self.tabs}
        there = {conversation: handle for handle, held in _conversations(windows).items() if handle not in known for _, conversation, _ in held}
        opened: dict[str, Tab] = {}
        for at, tab in enumerate(self.tabs):
            if tab.handle:
                continue
            if tab.id in there:
                self.tabs[at] = replace(tab, handle=there[tab.id])
                continue
            if tab.id in busy:
                break
            if tab.tool == "codex" and tab.id and not codex.saved(tab.id):
                tab = replace(tab, id="")
            argv, folder = _again(tab)
            try:
                handle = self.hosting.open(tab.name, argv, {}, tab.key, folder)
            except engine.EngineError as error:
                if tab.name not in self.refused:
                    self.said.append(NOT_OPENED.format(name=tab.name, reason=error))
                self.refused.add(tab.name)
                continue
            self.tabs[at] = opened[handle] = replace(tab, handle=handle, full=False)
            self._save()
            self.back.append(tab)
            if argv[: len(SAYS)] == list(SAYS):
                self.stuck.append(tab.name)
            elif tab.tool == "codex":
                with contextlib.suppress(engine.EngineError):
                    self.hosting.note(handle, NOTE_OTHERS.format(commands=_commands(tab, ", ")) if tab.others else NOTE)
        if opened and all(tab.handle for tab in self.tabs):
            self.said.append(self._told())
        return opened

    def _told(self) -> str:
        count = len(self.back) - len(self.stuck)
        words = [f"{count} {'tab' if count == 1 else 'tabs'} of the last time {'is' if count == 1 else 'are'} open again"]
        if self.stuck:
            words.append(f"{len(self.stuck)} cannot go on, and {'its tab says' if len(self.stuck) == 1 else 'their tabs say'} why")
        opened = [tab for tab in self.back if tab.name not in self.stuck]
        if full := [tab.name for tab in opened if tab.full and tab.tool != "codex"]:
            words.append(f"without full access: {', '.join(full)}")
        if reads := [tab.name for tab in opened if tab.tool == "codex"]:
            words.append(READS.format(names=", ".join(reads)))
        words += [OTHERS.format(name=tab.name, commands=_commands(tab, ", ")) for tab in opened if tab.others]
        return "; ".join(words)

    def began(self, handle: str, tool: str, name: str, key: str, folder: Path, argv: list[str]) -> None:
        self.tabs = [*(tab for tab in self.tabs if tab.handle != handle), Tab(tool, engine.printable(name), key, str(folder), "", FULL in argv, handle)]

    def look(self, windows: list[engine.Window]) -> None:
        if not self.running:
            return
        now, held = time.monotonic(), _conversations(windows)
        there = {window.handle: window for window in windows}
        tabs = []
        for tab in self.tabs:
            window = there.pop(engine.Handle(tab.handle), None) if tab.handle else None
            if window is not None:
                self.missing.pop(tab.handle, None)
                if tab.id or tab.others or not window.ended:
                    tabs.append(_with(tab, held.get(tab.handle, [])))
            elif not tab.handle or now - self.missing.setdefault(tab.handle, now) < GONE_AFTER:
                tabs.append(tab)
        tabs += [_found(window, held.get(window.handle, [])) for window in there.values() if not window.ended]
        self.tabs = tabs
        self._save()

    def news(self) -> str:
        said, self.said = "\n".join(self.said), []
        return said


def _with(tab: Tab, held: list[tuple[str, str, int]]) -> Tab:
    if not held:
        return _unheld(tab)
    tool, conversation, pid = held[0]
    if tool == "codex" and len({process for _, _, process in held}) == 1 and any(codex.saved(thread) for _, thread, _ in held):
        there = codex.own(thread for _, thread, _ in held)
        return replace(_last(tab, there), tool=tool, place=tab.place or process_folder(pid)) if there else _unheld(tab)
    if len(held) != 1 or (tool == "codex" and (tab.id or tab.others)):
        return _unheld(tab)
    return replace(tab, tool=tool, id=conversation, place=tab.place or process_folder(pid))


def _unheld(tab: Tab) -> Tab:
    return tab if tab.tool != "codex" or tab.opened else replace(tab, opened={one: 0 for one in (tab.id, *tab.others) if one})


def _last(tab: Tab, there: dict[str, dict]) -> Tab:
    known, times = codex.own(one for one in (tab.id, *tab.others) if one), codex.opened(there)
    before = {one: abs(tab.opened.get(one, 0)) if tab.opened else times.get(one, 0) for one in known}
    now = {**before, **{one: times.get(one, before.get(one, 0)) for one in there}}
    changed = {one for one in there if one not in before or now[one] != before[one]}
    unread = not tab.id and any(when < 0 for when in tab.opened.values())
    if changed <= {tab.id} and not (unread and known.keys() <= there.keys()):
        if tab.id not in there:
            return replace(tab, opened=tab.opened or now)
        return replace(tab, others=tuple(one for one in there if one != tab.id)[:MOST], opened={one: now[one] for one in there})
    last = max(there, key=now.__getitem__)
    newest = last in (changed or there) and now[last] >= before.get(last, 0) and all(now[last] > max(now[one], before.get(one, 0)) for one in now if one != last)
    if {*there, *known} == {last} or (newest and times.keys() == there.keys() and all(there.values())):
        return replace(tab, id=last, others=tuple(one for one in there if one != last)[:MOST], opened={one: now[one] for one in there})
    waits = newest and (unread or tab.id or not tab.others)
    return replace(tab, id="", others=tuple({**there, **known})[:MOST], opened={one: -when if waits and not {**known, **there}[one] else when for one, when in now.items()})


def _found(window: engine.Window, held: list[tuple[str, str, int]]) -> Tab:
    tool = window.key.partition(":")[0]
    return _with(Tab(tool if tool in TOOLS else "", window.name, window.key, handle=window.handle), held)


def _shown(place: str) -> str:
    return "".join(letter if letter.isprintable() else "?" for letter in place) or "?"


def _commands(tab: Tab, between: str) -> str:
    return between.join(OPEN_ONE.format(id=other) for other in tab.others)


def _again(tab: Tab) -> tuple[list[str], Path | None]:
    if tab.others and not tab.id:
        return [*SAYS, WHICH.format(name=tab.name, place=_shown(tab.place), commands=_commands(tab, "\n"))], None
    if not tab.tool or not tab.id:
        return [*SAYS, NO_CONVERSATION.format(name=tab.name)], None
    folder = Path(tab.place) if tab.place else None
    gone = folder is not None and not folder.is_dir()
    if tab.tool == "claude":
        return ["claude", "attach", tab.id], None if gone else folder
    if folder is None or gone:
        return [*SAYS, NO_FOLDER.format(name=tab.name, place=_shown(tab.place))], None
    try:
        wall.refuse_linked_start(folder)
    except SourceError as error:
        return [*SAYS, LINKED.format(name=tab.name, reason=error)], None
    limits = [f"--sandbox={codex.READ}"] if tab.tool == "codex" else []
    return [sys.executable, *PROGRAM, "attach", tab.id, "--tool", tab.tool, *limits], folder
