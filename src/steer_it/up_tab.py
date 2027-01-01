import contextlib
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

from steer_it import caller, claude, codex, engine, herdr, host_tab, kept_tabs, opening, role_holder, tab_name
from steer_it.session import SourceError

FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
SILENT = "The tabs of STEER-IT did not answer: {error}"
FOLDERS = ("HOME", *herdr.PASSED_ON)
OTHER_FOLDERS = "The running STEER-IT has another value of {names} than this terminal, so steer up opens nothing in its tabs. Run steer up in a tab of STEER-IT to use the value there."
OTHERS_OF_AN_AGENT = "The running STEER-IT has another value of {names} than this session, so nothing opens in its tabs."
NO_FOLDER = "STEER-IT cannot open here, because {error}."


class Tabs:
    def __init__(self, hosting: engine.TmuxEngine) -> None:
        self.hosting = hosting

    def has(self, name: str, tool: str, folder: Path) -> bool:
        with _told():
            return self._has(key(name, tool, folder)) or self._came_back(name, tool, folder)

    def by_hand(self, folder: Path) -> bool:
        first = opening.codex_key(folder)
        with _told():
            return any(not window.ended and (window.key == first or window.key.startswith(f"{first[:-1]}.") and window.key.endswith(":")) for window in self.hosting.windows())

    def start(self, name: str, tool: str, argv: list[str], approves: bool = False, by_hand: bool = False) -> str:
        several = by_hand and tool == "codex"
        wanted = opening.codex_key(Path.cwd()) if several else key(name, tool, Path.cwd())
        return self._open(name, wanted, argv, {engine.HOSTED: "1"}, codex.APPROVES_HERE if approves else "", several, refuses=by_hand)

    def attach(self, name: str, tool: str, argv: list[str]) -> bool:
        return bool(self._open(name, key(name, tool, Path.cwd()), argv, {}, began=tool != "claude"))

    def show(self, name: str, began: bool = False) -> bool:
        if (known := claude.in_background(name)) is None:
            return False
        session, attached, pid = known
        with _told():
            if self._has(opening.started_key("claude", name), f"claude:{attached}"):
                return False
        try:
            if host_tab.of(session, attached, name, pid):
                return False
        except host_tab.SeveralTabs:
            return False
        return bool(self._open(name, f"claude:{attached}", ["claude", "attach", attached], {}, began=began))

    def _open(self, name: str, wanted: str, argv: list[str], env: dict[str, str], note: str = "", several: bool = False, began: bool = True, refuses: bool = False) -> str:
        with _told(), self.hosting.turn():
            live = [window for window in self.hosting.windows() if not window.ended]
            if several:
                taken = {window.key for window in live}
                wanted = next(key for number in range(1, len(taken) + 2) if (key := f"{wanted[:-1]}.{number}:" if number > 1 else wanted) not in taken)
            elif self._has(wanted):
                return ""
            name = _unique(name, wanted, {window.name for window in live}, refuses)
            handle = self.hosting.open(name, argv, env, wanted, Path.cwd())
            if began and (by := _proven_session()):
                with contextlib.suppress(*FAILED):
                    self.hosting.opened_by(handle, by)
            if note:
                with contextlib.suppress(*FAILED):
                    self.hosting.note(handle, note)
        return name

    def _came_back(self, name: str, tool: str, folder: Path) -> bool:
        kept = kept_tabs.opened(kept_tabs.identity(self.hosting)) if kept_tabs.can_keep() else []
        there = {window.handle for window in self.hosting.windows() if not window.ended}
        return any(tab.handle in there and fits(tab, name, tool, folder) for tab in kept)

    def _has(self, *wanted: str) -> bool:
        return any(window.key in wanted and not window.ended for window in self.hosting.windows())


def _unique(name: str, wanted: str, taken: set[str], refuses: bool) -> str:
    if not name:
        return tab_name.free(tab_name.of(Path.cwd()), taken)
    if refuses:
        check_name(name, taken)
    return tab_name.free(name, taken) if wanted.startswith(opening.CODEX_ENTRY) else name


def check_name(name: str, taken: set[str]) -> None:
    if engine.printable(name) in taken:
        raise SourceError(tab_name.IN_USE.format(name=name, free=tab_name.free(engine.printable(name), taken)))


def of_steer_it(without_herdr: bool = False, others_say: str = OTHER_FOLDERS) -> tuple[Tabs | None, str]:
    try:
        hosting = engine.TmuxEngine(engine.folder())
    except FAILED as error:
        return None, NO_FOLDER.format(error=error)
    try:
        if not hosting.socket.exists() or not hosting.running():
            return None, ""
        if not without_herdr and herdr.inside() and os.getsid(0) not in {window.pane_pid for window in hosting.windows()}:
            return None, ""
        others = other_folders(hosting)
    except FAILED as error:
        return None, f"{SILENT.format(error=_words(error))}."
    return (None, others_say.format(names=" and ".join(others))) if others else (Tabs(hosting), "")


def _proven_session() -> str:
    who = caller.find()
    if who.person or who.codex_or_copilot or who.process is None:
        return ""
    try:
        return role_holder.named(who.process, claude._entries())[1]
    except SourceError:
        return ""


def other_folders(hosting: engine.TmuxEngine) -> list[str]:
    return [name for name in FOLDERS if hosting.given(name) != os.environ.get(name, "")]


def key(name: str, tool: str, folder: Path) -> str:
    return opening.codex_key(folder, name) if tool == "codex" else opening.started_key(tool, name)


def due(tabs: Tabs | None) -> list[kept_tabs.Tab]:
    if not kept_tabs.can_keep():
        return []
    with _told():
        return kept_tabs.due(kept_tabs.identity(tabs.hosting) if tabs else "")


def fits(tab: kept_tabs.Tab, name: str, tool: str, folder: Path) -> bool:
    if tab.tool != tool:
        return False
    if tool != "codex":
        in_full = tab.key.startswith(f"{tool}:name:")
        return in_full and tab.key == key(name, tool, folder) or tab.name == (name if in_full else engine.printable(name))
    named = tab.key.startswith(opening.CODEX_ENTRY) and not tab.key.endswith(":")
    return tab.key == key(name, tool, folder) if named else bool(tab.place) and Path(tab.place).resolve() == folder.resolve()


@contextlib.contextmanager
def _told() -> Iterator[None]:
    try:
        yield
    except FAILED as error:
        raise SourceError(SILENT.format(error=_words(error))) from None


def _words(error: Exception) -> str:
    return f"tmux gave no answer in {engine.WAIT} seconds" if isinstance(error, subprocess.TimeoutExpired) else str(error)
