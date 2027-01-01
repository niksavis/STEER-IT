import contextlib
import filecmp
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

from steer_it import codex, copilot, engine, entries, half_way, keys, seat, tab_name, terminal, wall
from steer_it.masking import masked_lines
from steer_it.session import Group, Session, SourceError, process_folder, state_folder, visible

FILE, BEFORE, ASIDE = "tabs.json", "tabs-before.json", "tabs-unreadable-{number}.json"
PROCESSES = Path("/proc")
ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")
TOOLS = ("claude", "codex", "copilot", terminal.TERMINAL)
FULL = "--full-access"
MOST, LONGEST, LARGEST, NAMED = 200, 4096, 1_000_000, 2
GONE_AFTER = 5.0
OLD_ENDS_WITHIN = 10.0
FAULTS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)
PROGRAM = ("-P", "-m", "steer_it")
SAYS = ("sh", "-c", "printf '%s\\n' \"$1\"; exit 1", "sh")
NO_CONVERSATION = "steer: the tab {name} has no conversation that STEER-IT can open again: no message was sent in it, or its start had not finished. Press {back}, then s, to start a new session."
RESTARTS = "steer: a restart of {name} stopped half way, so STEER-IT does not open it here. Its conversation is saved. To open it, run in another tab: steer restart {command}"
LIST = "conversations"
WHICH = "steer: {tool} had {count} conversations open in the tab {name}, and STEER-IT cannot tell which one was the last. Open the one that you want in a terminal in {place}, then close this tab with x in the cockpit. The time is that of the last entry, and the newest one of yours is on top."
ALL = "This list has {count} conversations. When you see fewer, turn the wheel up or press F7."
GONE = "steer: {tool} does not have the conversation of the tab {name} any more, so the tab cannot open it. When you brought it back, open it in a terminal in {place}, then close this tab with x in the cockpit."
MISSING = {
    "codex": "not found: archived or deleted. To bring back an archived one: codex unarchive {id}",
    "copilot": "not found: Copilot has no messages of it any more",
}
KEEPS = {"codex": codex, "copilot": copilot}
TITLE = 60
UNNAMED = "no title"
OPEN_ONE = "    steer attach {id} --tool {tool}"
NO_FOLDER = "steer: the tab {name} cannot go on, because its folder {place} does not exist. Bring the folder back, then run steer after the next restart, or close this tab with x in the cockpit."
NO_TERMINAL_FOLDER = "steer: the folder {place} of this terminal does not exist, so it opened in your home folder. When the folder is back, the terminal opens there after the next restart."
TERMINAL_AGAIN = "steer: this terminal opened again in its folder after a restart, and the programs that ran here and their output are gone."
LINKED = "steer: the tab {name} cannot go on: {reason}"
NOT_OPENED = "the tab {name} did not open again: {reason}"
READS = "Codex is read-only in: {names}. To let it change files, type /permissions there"
CUT = "at work when STEER-IT last saw them: {names}. A command that ran at the stop is lost. Look there, and send a message when the session does not go on by itself"
NOTE = "Opened again read-only. To let Codex change files, type /permissions"
OTHER_RUNS = "another STEER-IT with the same state folder still runs, so the tabs of this one do not come back after a restart"
UNREADABLE = "the list of tabs could not be read"
LIST_GONE = "the list of tabs is gone"
FROM_BEFORE = "{why}, so STEER-IT uses the version before it. A tab that you opened last can be missing, and one that you closed last can be back"
OLDER = "These tabs come from the older list and can show an older conversation than your last one: {names}. The newer one is not deleted: type /resume in the tab to find it"
NONE_LEFT = "{why}, and the version before it could not be read either, so no tab of the last time opens again. Your conversations are not deleted: open them with steer attach"
NO_BEFORE = "{why}, and there is no version before it, so no tab of the last time opens again. Your conversations are not deleted: open them with steer attach"
WAITS = "An agent opened this cockpit, so these tabs of the last time stay closed here: {names}. They open again in the cockpit that you open yourself"
LOST = "{count} of the last time could not be read"
PUT_ASIDE = "the file {file} could not be read in full. STEER-IT keeps it as {aside}. When you do not need it, delete it with: {command}"
STILL_ASIDE = "STEER-IT keeps a list of tabs that it could not read in full. When you do not need it any more, delete it with: {command}"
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
    seen: tuple[str, ...] = ()
    stuck: bool = False
    by: str = ""


@dataclass(frozen=True, repr=False)
class Kept:
    running: str = ""
    tabs: list[Tab] = field(default_factory=list)
    lost: int = 0
    broken: bool = False
    turns: dict[str, str] = field(default_factory=dict)


def place() -> Path:
    return state_folder() / FILE


def before() -> Path:
    return state_folder() / BEFORE


def can_keep() -> bool:
    return entries.BOOT.exists()


def identity(hosting: engine.Engine) -> str:
    return _process(hosting.server())


def _process(pid: int) -> str:
    return f"{_boot()} {pid} {seat.started(pid)}"


def lives(known: str) -> bool:
    words = known.split()
    if not known.isascii() or len(words) != 3 or words[0] != _boot() or not words[1].isdigit():
        return False
    return seat.runs(int(words[1]), int(words[2]) if words[2].isdigit() else None) != seat.ENDED


def _boot() -> str:
    return entries.BOOT.read_text(encoding="utf-8").strip()


def read() -> tuple[str, list[Tab]]:
    kept = _best(_load(place()), _load(before()))
    return kept.running, kept.tabs


def due(running: str) -> list[Tab]:
    known, tabs = read()
    if known != running and lives(known):
        return []
    return [tab for tab in tabs if tab.id and (known != running or not tab.handle)]


def opened(running: str) -> list[Tab]:
    known, tabs = read()
    return [tab for tab in tabs if known == running and tab.id and tab.handle and not tab.stuck]


def _best(*versions: Kept | None) -> Kept:
    return next((one for one in versions if one and not one.broken), Kept())


def _load(path: Path) -> Kept | None:
    try:
        with path.open(encoding="utf-8") as file:
            found = json.loads(file.read(LARGEST))
        running, listed = found["engine"], found["tabs"]
        if not isinstance(running, str) or not isinstance(listed, list):
            return Kept(broken=True)
        tabs = [tab for one in listed[:MOST] if (tab := _sound(one))]
        return Kept(running, tabs, len(listed[:MOST]) - len(tabs), turns=_turns(found.get("turns")))
    except FileNotFoundError:
        return Kept(broken=True) if path.is_symlink() else None
    except FAULTS:
        return Kept(broken=True)


def _turns(found: object) -> dict[str, str]:
    return {one: turn for one, turn in found.items() if isinstance(turn, str)} if isinstance(found, dict) else {}


def _lost(newest: Kept | None, older: Kept | None) -> list[str]:
    kept, said = _best(newest, older), []
    if newest is not kept and (newest or older):
        why = UNREADABLE if newest else LIST_GONE
        said.append((FROM_BEFORE if kept is older else NONE_LEFT if older else NO_BEFORE).format(why=why))
        if kept.tabs:
            said.append(OLDER.format(names=", ".join(tab.name for tab in kept.tabs)))
    if kept.lost:
        said.append(LOST.format(count=f"{kept.lost} {'tab' if kept.lost == 1 else 'tabs'}"))
    return said


def _put_aside() -> Iterable[str]:
    for path in (place(), before()):
        kept = _asides()
        if not _spoiled(path) or any(_same(path, one) for one in kept):
            continue
        aside = path.with_name(ASIDE.format(number=_number(kept[-1]) + 1 if kept else 1))
        _keep_as(path, aside)
        yield PUT_ASIDE.format(file=path.name, aside=aside.name, command=_delete(aside))


def _keep_as(path: Path, aside: Path) -> None:
    try:
        _double(path, aside)
    except OSError:
        found = _load(path)
        if found and not found.broken:
            raise
        path.rename(aside)
    entries.flush(path.parent)


def _spoiled(path: Path) -> bool:
    kept = _load(path)
    return kept is not None and (kept.broken or kept.lost > 0)


def _number(path: Path) -> int:
    return int(path.stem.rpartition("-")[2])


def _asides() -> list[Path]:
    found = (path for path in place().parent.glob(ASIDE.format(number="*")) if path.stem.rpartition("-")[2].isdecimal())
    return sorted(found, key=_number)


def _still_aside() -> list[str]:
    return [STILL_ASIDE.format(command=_delete(path)) for path in _asides()[-NAMED:]]


def _delete(path: Path) -> str:
    return _shown(shlex.join(["rm", "--", str(path)]))


def _same(one: Path, other: Path) -> bool:
    try:
        return os.path.samestat(one.lstat(), other.lstat()) or filecmp.cmp(one, other, shallow=False)
    except OSError:
        return False


def _double(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
        return
    except FileExistsError:
        raise
    except OSError:
        pass
    try:
        with source.open("rb") as old, open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as new:
            shutil.copyfileobj(old, new)
            new.flush()
            os.fsync(new.fileno())
    except OSError:
        target.unlink(missing_ok=True)
        raise


def _sound(one: object) -> Tab | None:
    try:
        tab = Tab(**{**one, "seen": tuple(one.get("seen", [])) if isinstance(one.get("seen", []), list) else None})
        words = (tab.tool, tab.name, tab.key, tab.place, tab.id, tab.handle, tab.by)
        fits = all(isinstance(word, str) and len(word) <= LONGEST for word in words) and isinstance(tab.full, bool) and isinstance(tab.stuck, bool) and all(isinstance(each, str) and ID.fullmatch(each) for each in tab.seen)
        known = tab.tool in ("", *TOOLS) and (not tab.id or ID.fullmatch(tab.id)) and (not tab.key or engine.KEY.fullmatch(tab.key))
        return replace(tab, name=engine.printable(tab.name) or engine.NO_NAME) if fits and known and (not tab.handle or engine.WINDOW_ID.fullmatch(tab.handle)) else None
    except (TypeError, AttributeError):
        return None


def _write(running: str, tabs: list[Tab], turns: dict[str, str] | None = None) -> None:
    target = place()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, part = tempfile.mkstemp(dir=target.parent, prefix=".tabs-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps({"engine": running, "tabs": [_entry(tab) for tab in tabs[:MOST]], "turns": turns or {}}))
            file.flush()
            os.fsync(file.fileno())
        if target.exists() and not _spoiled(target):
            older = Path(f"{part}.older")
            try:
                _double(target, older)
                os.replace(older, before())
            finally:
                older.unlink(missing_ok=True)
        os.replace(part, target)
        entries.flush(target.parent)
    finally:
        Path(part).unlink(missing_ok=True)


def _entry(tab: Tab) -> dict:
    entry = asdict(tab)
    return {name: value for name, value in entry.items() if value or name not in ("seen", "stuck", "by")}


def forget() -> None:
    before().unlink(missing_ok=True)
    place().unlink(missing_ok=True)


def writers() -> dict[str, int]:
    return {conversation: pid for held in _held().values() for conversation, pid in held}


def _held() -> dict[str, list[tuple[str, int]]]:
    found = {}
    for tool, read_locks in (("codex", lambda: list(codex.writers().items())), ("copilot", copilot.held)):
        with contextlib.suppress(SourceError, OSError):
            found[tool] = read_locks()
    return found


def _conversations(windows: Iterable[engine.Window]) -> dict[str, list[tuple[str, str, int]]]:
    panes = {window.pane_pid: window.handle for window in windows if window.pane_pid and not window.ended}
    found: dict[str, list[tuple[str, str, int]]] = {}
    for tool, held in _held().items() if panes else ():
        for conversation, pid in held:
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


def _once(tabs: list[Tab]) -> list[Tab]:
    return [tab for at, tab in enumerate(tabs) if not tab.id or all((tab.tool, tab.id) != (one.tool, one.id) for one in tabs[:at])]


class Tabs:
    def __init__(self, hosting: engine.Engine, waits: bool = False) -> None:
        self.hosting, self.waits = hosting, waits
        self.running = ""
        self.tabs: list[Tab] = []
        self.turns: dict[str, str] = {}
        self.cut: list[str] = []
        self.saved: tuple[list[Tab], dict[str, str]] | None = None
        self.missing: dict[str, float] = {}
        self.returned: set[str] = set()
        self.until = time.monotonic() + OLD_ENDS_WITHIN
        self.said: list[str] = []
        self.back: list[Tab] = []
        self.refused: set[str] = set()
        self._begin()

    def _begin(self) -> None:
        running = identity(self.hosting)
        newest, older = _load(place()), _load(before())
        kept = _best(newest, older)
        known, tabs = kept.running, kept.tabs
        if known != running and lives(known):
            self.said.append(OTHER_RUNS)
            return
        self.said += _still_aside()
        self.running = running
        self.tabs = tabs if known == running else _once([replace(tab, handle="", stuck=False) for tab in tabs if tab.id or tab.seen or not tab.stuck])
        self.turns = kept.turns
        self._save()
        self.said += _lost(newest, older)
        if self.waits and (names := [tab.name for tab in self.tabs if not tab.handle]):
            self.said.append(WAITS.format(names=", ".join(names)))

    def _save(self) -> None:
        ids = {tab.id for tab in self.tabs}
        self.turns = {one: turn for one, turn in self.turns.items() if one in ids}
        if not self.running or (self.tabs, self.turns) == self.saved:
            return
        try:
            self.said.extend(_put_aside())
            _write(self.running, self.tabs, self.turns)
        except OSError as error:
            self.said.append(NOT_SAVED.format(reason=error.strerror or type(error).__name__))
        self.saved = list(self.tabs), dict(self.turns)

    def open_due(self, windows: list[engine.Window]) -> dict[str, Tab]:
        if self.waits or all(tab.handle for tab in self.tabs):
            return {}
        busy = writers() if time.monotonic() < self.until else {}
        known = {tab.handle for tab in self.tabs}
        there = {conversation: handle for handle, held in _conversations(windows).items() if handle not in known for _, conversation, _ in held}
        opened: dict[str, Tab] = {}
        names = {window.name for window in windows if not window.ended}
        for at, tab in enumerate(self.tabs):
            if tab.handle:
                continue
            if tab.id in there:
                self.tabs[at] = replace(tab, handle=there[tab.id])
                continue
            if tab.id in busy:
                break
            if tab.tool == "codex" or (tab.tool == "copilot" and tab.seen):
                [known] = tab.seen if len(tab.seen) == 1 else [""] if tab.seen else [tab.id]
                tab = replace(tab, id=known if known and KEEPS[tab.tool].saved(known) else "")
            argv, folder = _again(tab)
            if tab.tool == "codex":
                tab = replace(tab, name=tab_name.free(tab.name, names))
            try:
                handle = self.hosting.open(tab.name, argv, {}, tab.key, folder)
            except engine.EngineError as error:
                if tab.name not in self.refused:
                    self.said.append(NOT_OPENED.format(name=tab.name, reason=error))
                self.refused.add(tab.name)
                continue
            if tab.by:
                with contextlib.suppress(engine.EngineError):
                    self.hosting.opened_by(handle, tab.by)
            tab = replace(tab, handle=handle, stuck=argv[: len(SAYS)] == list(SAYS) or argv[: len(PROGRAM) + 2] == _told_by(LIST))
            self.tabs[at] = opened[handle] = replace(tab, full=False)
            self.returned.add(handle)
            names.add(tab.name)
            if (turn := self.turns.pop(tab.id, "")) and not tab.stuck and not lives(turn):
                self.cut.append(tab.name)
            self._save()
            self.back.append(tab)
            if tab.tool == "codex" and not tab.stuck:
                with contextlib.suppress(engine.EngineError):
                    self.hosting.note(handle, NOTE)
        if opened and all(tab.handle for tab in self.tabs):
            self.said.append(self._told())
        return opened

    def _told(self) -> str:
        opened = [tab for tab in self.back if not tab.stuck]
        count, stuck = len(opened), len(self.back) - len(opened)
        words = [f"{count} {'tab' if count == 1 else 'tabs'} of the last time {'is' if count == 1 else 'are'} open again"]
        if stuck:
            words.append(f"{stuck} cannot go on, and {'its tab says' if stuck == 1 else 'their tabs say'} why")
        if full := [tab.name for tab in opened if tab.full and tab.tool != "codex"]:
            words.append(f"without full access: {', '.join(full)}")
        if reads := [tab.name for tab in opened if tab.tool == "codex"]:
            words.append(READS.format(names=", ".join(reads)))
        if self.cut:
            words.append(CUT.format(names=", ".join(self.cut)))
        return "; ".join(words)

    def holds(self, handle: str) -> bool:
        return handle in self.returned or any(tab.handle == handle and (tab.id or tab.seen or tab.stuck) for tab in self.tabs)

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
                if tab.id or tab.seen or tab.stuck or not window.ended:
                    tabs.append(_with(replace(tab, by=window.by, name=window.name or tab.name), held.get(tab.handle, [])))
            elif not tab.handle or now - self.missing.setdefault(tab.handle, now) < GONE_AFTER:
                tabs.append(tab)
        tabs += [_found(window, held.get(window.handle, [])) for window in there.values() if not window.ended]
        self.tabs = tabs
        self._save()

    def at_work(self, sessions: list[Session], told: bool) -> None:
        live = {one: session for session in sessions if session.group is not Group.STOPPED for one in (session.id, session.attach_id) if one}
        for tab in self.tabs:
            session = live.get(tab.id) if tab.handle else None
            if session is None:
                continue
            if session.group is Group.IDLE or (session.group is Group.UNKNOWN and not told):
                self.turns.pop(tab.id, None)
            elif pid := session.pid or (not lives(self.turns.get(tab.id, "")) and writers().get(tab.id)):
                self.turns[tab.id] = _process(pid)
        self._save()

    def news(self) -> str:
        said, self.said = "\n".join(self.said), []
        return said


def _with(tab: Tab, held: list[tuple[str, str, int]]) -> Tab:
    held = [one for one in held if tab.tool in ("", one[0])]
    if not held:
        return tab
    tool, conversation, pid = held[0]
    place = tab.place or process_folder(pid)
    if tool in KEEPS and (seen := _seen(tab, tool, [one for _, one, _ in held])):
        return replace(tab, tool=tool, id=seen[0] if len(seen) == 1 else "", seen=seen, place=place)
    return tab if len({one for _, one, _ in held}) != 1 else replace(tab, tool=tool, id=conversation, place=place)


def _seen(tab: Tab, tool: str, held: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*tab.seen, *(one for one in (tab.id, *held) if one and KEEPS[tool].saved(one)))))


def conversations(tool: str, tab: str, folder: str, ids: list[str]) -> int:
    found = {one: KEEPS[tool].about(one) for one in ids}
    print((WHICH if len(ids) > 1 else GONE).format(tool=tool.capitalize(), count=len(ids), name=visible(tab), place=_shown(folder)))
    for one in sorted(found, key=lambda one: _place_in_list(*found[one])):
        written, title, begun = found[one]
        shown = visible(" ".join(masked_lines(title).split()))[:TITLE] or UNNAMED
        words = [f"{datetime.fromtimestamp(written):%Y-%m-%d %H:%M}", shown, *([f"({begun})"] if begun else [])] if written else [MISSING[tool].format(id=one)]
        print(f"\n{'  '.join(words)}\n{OPEN_ONE.format(id=one, tool=tool)}")
    if len(ids) > 1:
        print(f"\n{ALL.format(count=len(ids))}")
    return 1


def _place_in_list(written: float | None, _: str, begun: str) -> tuple[int, float]:
    return 2 if begun == codex.HELPER else 1 if begun or not written else 0, -(written or 0)


def _told_by(*words: str) -> list[str]:
    return [sys.executable, *PROGRAM, *words]


def _found(window: engine.Window, held: list[tuple[str, str, int]]) -> Tab:
    tool = window.key.partition(":")[0]
    return _with(Tab(tool if tool in TOOLS else "", window.name, window.key, handle=window.handle, by=window.by), held)


def _shown(place: str) -> str:
    return "".join(letter if letter.isprintable() else "?" for letter in place) or "?"


def _again(tab: Tab) -> tuple[list[str], Path | None]:
    if tab.seen and not tab.id:
        return _told_by(LIST, f"--tool={tab.tool}", f"--tab={tab.name}", f"--folder={tab.place}", *tab.seen), None
    if tab.tool == terminal.TERMINAL:
        if Path(tab.place).is_dir():
            return terminal.told(TERMINAL_AGAIN), Path(tab.place)
        return terminal.told(NO_TERMINAL_FOLDER.format(place=_shown(tab.place))), Path.home()
    if not tab.tool or not tab.id:
        return [*SAYS, NO_CONVERSATION.format(name=tab.name, back=keys.now().either(keys.COCKPIT))], None
    folder = Path(tab.place) if tab.place else None
    gone = folder is not None and not folder.is_dir()
    if tab.tool == "claude":
        if name := half_way.waits_for(tab.id):
            shown = _shown(name)
            return [*SAYS, RESTARTS.format(name=shown, command=shlex.quote(shown))], None
        return ["claude", "attach", tab.id], None if gone else folder
    if folder is None or gone:
        return [*SAYS, NO_FOLDER.format(name=tab.name, place=_shown(tab.place))], None
    try:
        wall.refuse_linked_start(folder)
    except SourceError as error:
        return [*SAYS, LINKED.format(name=tab.name, reason=error)], None
    limits = [f"--sandbox={codex.READ}"] if tab.tool == "codex" else []
    return [*_told_by("attach"), tab.id, "--tool", tab.tool, *limits], folder
