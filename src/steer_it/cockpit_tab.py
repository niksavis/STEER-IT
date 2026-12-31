import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable
from typing import NamedTuple

from steer_it import caller, claude, cockpit_log, cockpit_reach, cockpit_words as words, delivery, engine, home, host_tab, kept_tabs, role_holder, tab_screen, up_tab, version
from steer_it.session import SourceError

JSON_VERSION = 1
LONGEST = 2000
ROWS, TALL, EDGE = 6, 24, 4
COMMANDS = ("/", "!", "#", "@", "&")
FROM = "Message of the Orchestrator through STEER-IT, not of the person: {text}"
SAW = "the person opened the tab, so STEER-IT pressed no Enter"
CAME = "its input line changed, or the tab was opened or scrolled. STEER-IT typed nothing"
GONE = "the tab does not answer any more after the text was typed, so STEER-IT does not know what became of it"
NOT_ALONE = "its input line does not show this text whole and alone, so STEER-IT pressed no Enter"
DRAWN_WITHIN, TAKEN_WITHIN, LOOK_EVERY = 2.0, 5.0, 0.1
FORGOTTEN_WITHIN = kept_tabs.GONE_AFTER + 3
LISTENS_WITHIN = 10.0


class Refused(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{words.WORDS[code]}{f': {detail}' if detail else ''}")
        self.code = code


class Shown(NamedTuple):
    window: engine.Window
    pane: str
    tab: host_tab.Tab | None


def open_(name: str | None = None) -> int:
    return _told("open", name, lambda: _open_tab(name) if name is not None else _open_cockpit(), role_holder.leads)


def read(name: str) -> int:
    return _told("read", name, lambda: _read(name), role_holder.holds)


def send(name: str, text: str) -> int:
    return _told("send", name, lambda: _send(name, text), role_holder.leads)


def close(name: str | None = None) -> int:
    return _told("close", name, lambda: _close_tab(name) if name is not None else _close_cockpit(), role_holder.leads)


def tabs() -> list[dict]:
    hosting = engine.TmuxEngine(engine.folder())
    return [{"name": window.name} for window in hosting.windows() if window.key.startswith("claude:") and not window.ended] if hosting.socket.exists() and hosting.running() else []


def _told(action: str, name: str | None, act: Callable[[], dict], may: Callable[..., bool]) -> int:
    code = reason = None
    found: dict = {}
    try:
        allowed(may)
        found = act()
    except Refused as refusal:
        code, reason = refusal.code, str(refusal)
    except SourceError as error:
        code, reason = words.NO_LIST, words.WORDS[words.NO_LIST]
        print(f"steer: {error}", file=sys.stderr)
    except engine.Crashed:
        code, reason = words.CRASHED, words.WORDS[words.CRASHED]
    except up_tab.FAILED:
        code, reason = words.NO_TABS, words.WORDS[words.NO_TABS]
    print(json.dumps({"version": JSON_VERSION, "action": action, "name": name, "done": code is None, **found, "code": code, "reason": reason}))
    return 1 if code else 0


def allowed(may: Callable[..., bool]) -> None:
    who = caller.find()
    if who.codex_or_copilot:
        raise Refused(words.CODEX)
    if not who.person and not (who.process and may(who.process, claude._entries(role_holder.QUICK_SECONDS))):
        raise Refused(words.ONLY if may is role_holder.holds else words.ONLY_LEAD)


def _open_cockpit() -> dict:
    hosting = engine.TmuxEngine(engine.folder())
    if missing := home.unfit(hosting):
        raise Refused(words.NO_TMUX, missing)
    with hosting.turn():
        if hosting.cockpit():
            return {"changed": False}
        _log("open")
        hosting.start(home.cockpit(hosting, sys.executable, *home.PROGRAM), engine.printable(version.number() or ""))
    until = time.monotonic() + LISTENS_WITHIN
    while not (reply := cockpit_reach.ask({"op": "state"}, 1.0)).get("screen"):
        if time.monotonic() > until:
            raise Refused(cockpit_reach.code(reply))
        time.sleep(LOOK_EVERY)
    return {"changed": True}


def _open_tab(name: str) -> dict:
    hosting = _hosting()
    if hosting.cockpit() is None:
        raise Refused(words.NOT_OPEN)
    if others := up_tab.other_folders(hosting):
        raise Refused(words.OTHER_FOLDERS, ", ".join(others))
    if _window(hosting, _known(name)[1]):
        return {"changed": False}
    _log("open", name)
    if not up_tab.Tabs(hosting).show(name):
        raise Refused(words.OTHER_TAB)
    return {"changed": True}


def _read(name: str) -> dict:
    hosting = _hosting()
    shown = _shown(hosting, name)
    lines = [delivery.COLOR.sub("", line).rstrip() for line in tab_screen.safe(hosting.screen(shown.pane))]
    while lines and not lines[-1]:
        lines.pop()
    screen = host_tab.read(shown.tab, name) if shown.tab else None
    why = (screen.typed or screen.doubt) if screen else words.WORDS[words.OPENS]
    return {"lines": lines, "input_free": not why, "input_missing": why or None}


def _send(name: str, text: str) -> dict:
    line = _line(text)
    hosting = _hosting()
    shown, opened = _free(hosting, name)
    host_tab.unlock(shown.tab)
    if not _is_idle(name):
        raise Refused(words.BUSY)
    _, across, down = hosting.drawn(shown.pane)
    if why := _not_empty(shown.tab, name):
        raise Refused(words.NOT_FREE, why)
    if not _fits(line, *hosting.measured(shown.pane)):
        raise Refused(words.LONG)
    _log("send", name)
    if not _unseen(words.NOT_FREE, "typed nothing", lambda: hosting.type_text(shown.pane, opened, across, down, line)):
        raise Refused(words.NOT_FREE, CAME)
    try:
        _enter(hosting, shown, name, line, opened)
    except engine.EngineError:
        raise Refused(words.TYPED, GONE) from None
    return {}


def _enter(hosting: engine.TmuxEngine, shown: Shown, name: str, line: str, opened: str) -> None:
    if not _within(DRAWN_WITHIN, lambda: _alone(hosting, shown.pane, name, line) is not None):
        raise Refused(words.TYPED, NOT_ALONE if hosting.opened(shown.pane) == opened else SAW)
    if not _is_idle(name) or _in_front(hosting, shown.window.handle):
        raise Refused(words.TYPED)
    if (stands := _alone(hosting, shown.pane, name, line)) is None:
        raise Refused(words.TYPED, NOT_ALONE)
    if not _unseen(words.TYPED, "pressed no Enter", lambda: hosting.press_enter(shown.pane, opened, *stands)):
        raise Refused(words.TYPED, NOT_ALONE if hosting.opened(shown.pane) == opened else SAW)
    if not _within(TAKEN_WITHIN, lambda: not host_tab.read(shown.tab, name).typed):
        raise Refused(words.TYPED)


def _not_empty(tab: host_tab.Tab, name: str) -> str:
    screen = host_tab.read(tab, name)
    return screen.typed or screen.doubt


def _alone(hosting: engine.TmuxEngine, pane: str, name: str, line: str) -> tuple[int, int] | None:
    text, across, down = hosting.drawn(pane)
    there = host_tab.line_of(text, name)
    return (across, down) if there is not None and "".join(there.split()) == "".join(line.split()) else None


def _fits(line: str, columns: int, high: int) -> bool:
    wide, rows, used = columns - EDGE - 1, 1, 0
    if wide < 1:
        return False
    for part in re.findall(r"\s+|\S+", line):
        cells = sum(2 if unicodedata.east_asian_width(sign) in "WF" else 1 for sign in part)
        if used and used + cells > wide:
            rows, used = rows + 1, 0
        more, used = divmod(used + cells - 1, wide)
        rows, used = rows + more, used + 1
    return rows <= (ROWS if high >= TALL else 1)


def _close_tab(name: str) -> dict:
    hosting = _hosting()
    shown, opened = _free(hosting, name)
    try:
        _log("close", name)
        if not _unseen(words.NO_TABS, "closed nothing", lambda: hosting.close_unseen(shown.window.handle, shown.pane, opened)):
            raise Refused(words.IN_FRONT)
    except BaseException:
        host_tab.unlock(shown.tab)
        raise
    return {}


def _close_cockpit() -> dict:
    hosting = _hosting()
    with hosting.turn():
        if not home.of_an_agent(hosting) and not caller.find().person:
            raise Refused(words.OF_A_PERSON)
        _unused(hosting)
        _log("close")
        _within(FORGOTTEN_WITHIN, lambda: hosting.cockpit() is None or not any(tab.handle for tab in kept_tabs.read()[1]))
        _unused(hosting)
        if not home.end(hosting):
            raise Refused(words.STILL_RUNS)
    return {}


def _unused(hosting: engine.TmuxEngine) -> None:
    if hosting.attached():
        raise Refused(words.SEEN)
    if names := home.live(hosting):
        raise Refused(words.HAS_TABS, ", ".join(names))


def _line(text: str) -> str:
    line = text.strip()
    if not line or len(line) > LONGEST or not line.isprintable() or line.startswith(COMMANDS):
        raise Refused(words.TEXT)
    return f"{line if caller.find().person else FROM.format(text=line)} "


def _hosting() -> engine.TmuxEngine:
    hosting = engine.TmuxEngine(engine.folder())
    if not hosting.socket.exists() or not hosting.running():
        raise Refused(words.NOT_OPEN)
    return hosting


def _known(name: str) -> tuple[str, str, int]:
    if (known := claude.in_background(name)) is None:
        raise Refused(words.NO_SESSION)
    return known


def _window(hosting: engine.TmuxEngine, attached: str) -> engine.Window | None:
    return next((window for window in hosting.windows() if window.key == f"claude:{attached}" and not window.ended), None)


def _shown(hosting: engine.TmuxEngine, name: str) -> Shown:
    session, attached, pid = _known(name)
    window = _window(hosting, attached)
    pane = next((pane.id for pane in hosting.panes() if window and pane.window == window.handle), None)
    if window is None or pane is None:
        raise Refused(words.NO_TAB)
    try:
        tab = host_tab.of(session, attached, name, pid)
    except host_tab.SeveralTabs:
        raise Refused(words.TWO_TABS) from None
    return Shown(window, pane, tab if tab and tab.pane == pane else None)


def _free(hosting: engine.TmuxEngine, name: str) -> tuple[Shown, str]:
    shown = _shown(hosting, name)
    if shown.tab is None or shown.tab.waits:
        raise Refused(words.OPENS)
    opened = hosting.opened(shown.pane)
    if _in_front(hosting, shown.window.handle):
        raise Refused(words.IN_FRONT)
    if why := host_tab.quiet(shown.tab, name):
        raise Refused(words.NOT_FREE, why)
    if _in_front(hosting, shown.window.handle):
        host_tab.unlock(shown.tab)
        raise Refused(words.IN_FRONT)
    return shown, opened


def _in_front(hosting: engine.TmuxEngine, handle: engine.Handle) -> bool:
    return hosting.attached() and handle in (hosting.shown(), hosting.docked())


def _unseen(code: str, kept: str, act: Callable[[], bool]) -> bool:
    try:
        return act()
    except engine.NotJudged as error:
        raise Refused(code, f"{error}, so STEER-IT {kept}") from None


def _is_idle(name: str) -> bool:
    return [entry.get("status") for entry in claude._in_background(name)] == ["idle"]


def _within(limit: float, is_so: Callable[[], bool]) -> bool:
    until = time.monotonic() + limit
    while not is_so():
        if time.monotonic() > until:
            return False
        time.sleep(LOOK_EVERY)
    return True


def _log(action: str, name: str | None = None) -> None:
    try:
        cockpit_log.keep({"action": action, "who": cockpit_log.PERSON if caller.find().person else cockpit_log.LEAD, **({"name": name} if name is not None else {})})
    except OSError:
        raise Refused(words.LOG) from None
