import contextlib
import itertools
import json
import os
import re
import shlex
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import delivery, engine, herdr, processes, seen
from steer_it.session import SourceError

LOCKED_FOR = 10
SETTLES = 0.3
SHOWN_WITHIN = 5.0
LOOKS_EACH = 0.1
INPUT_BEGINS = 2
STASHED_WITHIN = 3
ANSWERS_WITHIN = 6
STAYS = 600
NAME_LIMIT = 60
ATTACH_ID = 8
MANAGED = Path("/etc/claude-code")
MOVES_THE_LIST = frozenset({"CLAUDE_CONFIG_DIR", "HOME"})
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
NOTICE = ("sh", "-c", f"trap '' INT QUIT TSTP; stty -echo 2>/dev/null; printf '%s\\n' \"$1\"; exec sleep {STAYS}", "sh")
WORDS = "STEER-IT restarts {name}. This tab shows it again in a moment. When it does not, run in another tab: steer restart {command}"
UNSEEN = "STEER-IT cannot see if there is unsent text"
HOLDS = "its input line in its tab of STEER-IT holds text. Send or clear the text, then run the command again"
NOT_ONE = "it does not find exactly one program that shows the session in its tab. Open the session in a tab of its own"
INSIDE = "the session runs in a terminal inside {other}, and that program draws the tab. Leave {other}, or end the session there with /exit and open its conversation again in the shell of the tab"
BEHIND = "{other} is in front in its terminal, and the session waits behind it. Bring the session to the front in that tab, for example with fg"
PAUSED = "the session is stopped. Let it go on in that tab, for example with fg"
BESIDE = "the terminal of the session is also open in {other}, which can draw there. Close it, for example an editor that you opened in the session"
UNREAD = "STEER-IT cannot read which terminal {other} uses. Close it"
NO_TERMINAL = "the session has no terminal that STEER-IT can check. Look at its input line"
NO_LINE = "its tab of STEER-IT shows no input line of the session with the cursor in it. Answer the question, or close the menu or the view that is open there"
STASHED = "its tab of STEER-IT shows a stashed draft above the input line. Bring the draft back with Ctrl+S, send or clear it, then run the command again"
MAYBE_STASHED = 'its tab of STEER-IT shows the word "stashed" near the input line. Look if a draft is stashed there'
QUEUED = "messages wait in the queue of the session, and a restart can lose them. Let the session work through them, or take them back with the up arrow key"
NUMBERED = "its tab of STEER-IT shows a question with numbered answers above the input line, for example the rating question of Claude Code. Answer it or close it there"
MARKED = "its tab of STEER-IT shows words that Claude Code uses in a question. Look at it, and answer a question that is open"
HALF_WAY = "its tab of STEER-IT shows the note of a restart that did not come to its end"
UNCLEAR = 'the tab {title} of STEER-IT runs {view} and can show the session, and STEER-IT finds no input line there. Answer the question that is open in that tab or leave that view'
AGENTS = "claude agents"
OF_STEER_IT, OF_HERDR = "its tab of STEER-IT", "its Herdr tab"
NAMED = ". The tab is {title} and runs {view}"
CLOSED = "its tab closed"
BEGAN = "the tab {title} of STEER-IT began to show it in this moment. Run the command again"
ONE_OF_SOME = "{title} (number {number} of {count} with this title, from the left)"
HAS_TEXT = "The tab {title} holds text in its input line: {next}."
HAS_DRAFT = "The tab {title} shows {drafts} above its input line: {next}."
SEND, BRING_BACK = "send or clear it there", "bring {each} back with Ctrl+S there, then send or clear it"
ENDED = "the session ended, so "
COPY, BRING_AND_COPY, CLEAR_FIRST = "copy the text before you close that tab", "try Ctrl+S there on an empty line to bring {each} back, and copy it before you close that tab", "copy the text and clear the line, then try Ctrl+S there to bring {each} back, and copy it before you close that tab"
CAN_SHOW = ", which runs {view} and can show this session or another one"
HAS_NOTE = "The tab {title} shows the note of a restart that did not come to its end. Keep that tab, because STEER-IT opens the session there."
CANNOT_SEE = UNSEEN + " in the tab {title}."
CANNOT_SEE_MORE = UNSEEN + " in the other tabs."
LOOK_FIRST = "Look for unsent text or a stashed draft in each tab before you close one. Then close all but one of the tabs that show it: {titles}"
SILENT = "the engine of STEER-IT did not answer"
NOT_SEEN = "STEER-IT does not see it there"
RUNS_A_SCRIPT = re.compile(r"node|bun|deno|python[\d.]*")
ANSWERS = re.compile(r"\s*\d: \S.*\s{2,}\d: \S.*")
STASH = re.compile(r"(?:\s{4,}|\s*\S.* · )(?:draft|\d+ drafts) stashed(?: · .*)?")
STASHES = re.compile(r"(?:draft|\d+ drafts) stashed")
STASH_ALONE = re.compile(r"(?:\s*|.*\s{2,})(?:draft|\d+ drafts) stashed")
RIGHT_MARGIN = 2
HINT = re.compile(r"\s*(?:\x1b\[[0-9;]*m)*\x1b\[2m(?:\x1b\[[1-9][0-9;]*m)*(?P<words>[^\x1b]*)(?:\x1b\[[0-9;]*m)*\s*")
COLORS = re.compile(r"\x1b\[([0-9;]*)m")
PLACEHOLDER = re.compile(r"38;[0-9;]+|[39][0-7]")
SIGNS = ("❯", "!")
FRAME = re.compile(r"─+(?: (?P<mark>(?:↑ \d+ more|History \d+/\d+)[^─]*) ─+)?(?: (?P<name>.+) ─+)?")
HEADING = re.compile(r"─{1,3} [^─]+ · \d+ · [^─]+ ─+")
FRAME_END = re.compile(r"─+(?: [^─]*↓ \d+ more[^─]* ─+)?")


@dataclass(frozen=True)
class Tab:
    pane: str
    window: engine.Handle
    pid: int | None
    waits: bool
    in_shell: bool = False
    session: int = 0
    stays: bool = False
    unclear: str = ""
    program: int = 0


IN_HERDR = Tab("", engine.Handle(""), None, False, program=1)
ITSELF_IN_HERDR = replace(IN_HERDR, program=0)


@dataclass(frozen=True)
class Screen:
    text: str | None
    typed: str = ""
    doubt: str = ""


class SeveralTabs(SourceError):
    pass


@dataclass(frozen=True)
class View:
    tab: Tab
    left: str
    box: tuple[str, ...]
    is_unclear: bool = False


def of(session_id: str, attach_id: str, name: str, pid: int = 0, listed: Callable[[], Iterable[dict]] = tuple) -> Tab | None:
    try:
        hosting = own_engine()
        if not hosting.socket.exists() or not hosting.running():
            return None
        known = processes.every()
        rest, panes = [], []
        for pane in hosting.panes():
            tab = _tab(pane, session_id, attach_id, pid, known) if attach_id else _around(pane, pid, known)
            (panes if tab else rest).append(tab or pane)
        rest = rest if attach_id else []
        views = [(pane, _framed(hosting.screen(pane.id)), views) for pane in rest if (views := _views(pane, known))]
        panes += [_kept(pane, programs, pid) for pane, framed, programs in views if framed == name]
        unclear = [replace(_kept(pane, programs, pid), unclear=_view(can[0])) for pane, framed, programs in views if framed is None and (can := [words for words in programs.values() if _can_show(words, name, session_id)])]
    except FAILED as error:
        raise SourceError(f"STEER-IT cannot see if a tab of STEER-IT shows it ({error})") from None
    if len(panes) > 1:
        raise SeveralTabs(_many(panes, session_id, attach_id, name, pid, listed))
    return next(iter([*panes, *unclear]), None)


def unsent(session_id: str, attach_id: str, name: str, pid: int, listed: Iterable[dict] = ()) -> str:
    return newly((), every_view(session_id, attach_id, name, pid, listed))


def every_view(session_id: str, attach_id: str, name: str, pid: int, listed: Iterable[dict] = ()) -> list[View]:
    try:
        hosting = own_engine()
        if not hosting.socket.exists() or not hosting.running():
            return []
        known = processes.every()
        others = _of_others(listed, session_id)
        return [view for pane in hosting.panes() if (view := _view_of(hosting, pane, session_id, attach_id, name, pid, known, others))]
    except FAILED as error:
        raise SourceError(f"STEER-IT cannot see if a tab of STEER-IT shows it ({error})") from None


def _view_of(hosting: engine.TmuxEngine, pane: engine.Pane, session_id: str, attach_id: str, name: str, pid: int, known: dict[int, processes.Process], others: tuple[set[object], set[object], set[str]]) -> View | None:
    names, running, ids = others
    programs = _views(pane, known) if attach_id else {}
    can = [words for words in programs.values() if _can_show(words, name, session_id)]
    tab = replace(_kept(pane, programs, pid), unclear=_view([*can, *programs.values()][0])) if programs else None if attach_id else _around(pane, pid, known)
    if not tab:
        return None
    text, across, down = hosting.drawn(pane.id)
    text = _to_frame(text, name)
    if attach_id and not can and _is_of_another(text, name, names, tab.program in running):
        return None
    left = _left(text, across, down, tab, name)
    plain, top, frame, rest = _frame(text, name)
    is_view = any(words[1:2] == ["agents"] or (words[1:2] == ["attach"] and (words in can or not _names_another(words, ids))) for words in programs.values())
    is_unclear = is_view and (frame is None or bool(_doubts(plain, top, rest)))
    return View(tab, left, (*_drafts(plain, top), *_box(text)[top:]) if left else (), is_unclear)


def lock(views: Iterable[View]) -> str:
    with contextlib.suppress(*FAILED):
        for view in views:
            own_engine().lock(view.tab.pane, LOCKED_FOR)
        time.sleep(SETTLES)
        return ""
    return SILENT


def newly(before: Iterable[View], now: Iterable[View]) -> str:
    known = {(view.tab.pane, view.left, view.box) for view in before}
    return next((holds(view.tab, view.left) for view in now if view.left and (view.tab.pane, view.left, view.box) not in known), "")


def began(known: set[str], now: Iterable[View]) -> str:
    return next((BEGAN.format(title=_title(view.tab)) for view in now if view.tab.pane not in known), "")


def unsent_in_herdr(session_id: str, attach_id: str, name: str, pid: int, listed: Iterable[dict], is_proven: bool, empty: str) -> tuple[str, bool]:
    names, running, _ = _of_others(listed, session_id)
    always, others = [], []
    with contextlib.suppress(SourceError, OSError):
        for agent in herdr.agents():
            pane = str(agent.get("pane_id") or "")
            if agent.get("agent") != "claude" or not pane:
                continue
            with contextlib.suppress(SourceError, OSError, KeyError, TypeError, ValueError):
                reported = herdr.session_id(agent) == session_id
                front = _front(pane, reported)
                programs = _in_herdr(front) if attach_id else {}
                own = reported or (any(_attached(words) and _can_show(words, name, session_id) for words in programs.values()) if attach_id else pid in front)
                if not own and not programs:
                    continue
                screen = herdr.screen(pane, "ansi")
                text = _to_frame(screen, name)
                left = _left(text, INPUT_BEGINS, _frame(text, name)[1] + 1, IN_HERDR if attach_id else ITSELF_IN_HERDR, name)
                is_named = _shown(text, name) == name
                if left and (own or is_named or any(_can_show(words, name, session_id) for words in programs.values()) or not _is_of_another(text, name, names, _one(list(programs)) in running)):
                    (always if own or is_named else others).append(left.replace(OF_STEER_IT, OF_HERDR))
                by_id = any(attaches(words, session_id) for words in programs.values())
                is_proven |= pane == empty and not left and bool(_frame(screen, name)[2]) and ((is_named and name not in names) or (by_id and not _shown(text, name)))
    return next(iter(always if is_proven else [*always, *others]), ""), is_proven


def _of_others(listed: Iterable[dict], session_id: str) -> tuple[set[object], set[object], set[str]]:
    others = [entry for entry in listed if entry.get("sessionId") != session_id]
    return {entry["name"] for entry in others if entry.get("name")}, {entry.get("pid") for entry in others if entry.get("kind") == "interactive"}, {str(entry["sessionId"]) for entry in others if entry.get("sessionId")}


def _names_another(words: list[str], ids: set[str]) -> bool:
    word = _attached(words)
    return len(word) >= ATTACH_ID and any(each.startswith(word) for each in ids)


def _front(pane: str, is_optional: bool) -> list[int]:
    try:
        return [int(process["pid"]) for process in herdr.processes(pane)["foreground_processes"]]
    except (SourceError, OSError, KeyError, TypeError, ValueError):
        if is_optional:
            return []
        raise


def _in_herdr(front: list[int]) -> dict[int, list[str]]:
    found = {pid: _of_claude(_words(pid)) for pid in front}
    return {pid: words for pid, words in found.items() if words and "--json" not in words and not has_another_list(pid)}


def _many(panes: list[Tab], session_id: str, attach_id: str, name: str, pid: int, listed: Callable[[], Iterable[dict]]) -> str:
    own = {tab.pane: AGENTS if tab.stays else "" for tab in panes}
    texts, unread, seen_there = [], [], set()
    try:
        views, lost = every_view(session_id, attach_id, name, pid, listed()), []
    except SourceError:
        views, lost = [], [CANNOT_SEE_MORE]
    for view in views:
        runs = own.get(view.tab.pane, view.tab.unclear)
        if view.left:
            seen_there.add(view.tab.pane)
            texts += _finds(view.tab, runs, view.left, view.box, view.tab.pane in own, pid)
        elif view.tab.pane not in own and view.is_unclear:
            unread.append(CANNOT_SEE.format(title=_shows(view.tab, runs)))
    for tab in panes:
        shown = Screen(None) if tab.pane in seen_there else read(tab, name)
        if shown.typed:
            texts += _finds(tab, own[tab.pane], shown.typed, _drafts(*_frame(shown.text or "", name)[:2]), True, pid)
        elif shown.doubt:
            unread.append((HAS_NOTE if tab.waits else CANNOT_SEE).format(title=_shows(tab, own[tab.pane])))
    return " ".join([f"{len(panes)} tabs of STEER-IT show it.", *texts, *unread, *lost, LOOK_FIRST.format(titles=" and ".join(map(_title, panes)))])


def _shows(tab: Tab, runs: str) -> str:
    return _title(tab) + (CAN_SHOW.format(view=runs) if runs else "")


def _finds(tab: Tab, runs: str, left: str, box: tuple[str, ...], is_own: bool, pid: int) -> list[str]:
    title = _shows(tab, runs) + ("," if runs else "")
    ended = ENDED if is_own else ""
    count = box[0].partition(" ")[0] if box and STASHES.fullmatch(box[0]) else ""
    drafts, each = (f"{count} stashed drafts", "each one") if count.isdecimal() else ("a stashed draft", "it")
    text = HAS_TEXT.format(title=title, next=SEND if pid else ended + COPY)
    draft = HAS_DRAFT.format(title=title, drafts=drafts, next=(BRING_BACK if pid else ended + (BRING_AND_COPY if left == STASHED else CLEAR_FIRST)).format(each=each))
    return [draft] if left == STASHED else [text, draft] if count else [text]


def read(tab: Tab, name: str) -> Screen:
    if tab.waits:
        return Screen(None, doubt=HALF_WAY)
    try:
        doubt = _shared(tab)
        text, across, down = own_engine().drawn(tab.pane)
        doubt = doubt or _shared(tab)
    except FAILED:
        return Screen(None, doubt=SILENT)
    plain = delivery.COLOR.sub("", text)
    typed, missing = _input(text, across, down, tab, name)
    if typed:
        return Screen(plain, typed)
    if doubt:
        return Screen(None, doubt=_named_tab(tab, doubt))
    if missing:
        return Screen(None, doubt=missing)
    try:
        delivery._no_marker(name, _from_frame(plain))
    except delivery.Refused:
        return Screen(None, doubt=MARKED)
    return Screen(plain)


def quiet(tab: Tab, name: str, accepted: str = "") -> str:
    if tab.waits:
        return ""
    why = SILENT
    with contextlib.suppress(*FAILED):
        own_engine().lock(tab.pane, LOCKED_FOR)
        why = _stands(tab, name, accepted)
        if not why:
            time.sleep(SETTLES)
            why = _stands(tab, name, accepted)
    if why:
        unlock(tab)
    return why


def _stands(tab: Tab, name: str, accepted: str) -> str:
    shown = read(tab, name)
    if shown.typed:
        return holds(tab, shown.typed)
    return f"{UNSEEN}: {shown.doubt}" if shown.doubt and shown.doubt != accepted else ""


def holds(tab: Tab, typed: str) -> str:
    return _named_tab(tab, typed)


def _named_tab(tab: Tab, why: str) -> str:
    return why + NAMED.format(title=_title(tab), view=tab.unclear or AGENTS) if tab.unclear or tab.stays else why


def _title(tab: Tab) -> str:
    with contextlib.suppress(*FAILED):
        titles = {window.handle: seen.clean(window.name, NAME_LIMIT) for window in own_engine().windows()}
        title = titles.get(tab.window, "?")
        same = [handle for handle, each in titles.items() if each == title]
        return ONE_OF_SOME.format(title=f'"{title}"', number=same.index(tab.window) + 1, count=len(same)) if len(same) > 1 and tab.window in same else f'"{title}"'
    return '"?"'


def hold(tab: Tab, name: str, attach_id: str) -> str:
    shown = seen.clean(name, NAME_LIMIT)
    try:
        own_engine().hold(tab.pane, tab.window, attach_id, f"claude:{attach_id}", [*NOTICE, WORDS.format(name=shown, command=shlex.quote(shown))])
    except FAILED:
        unlock(tab)
        return SILENT
    return ""


def show(tab: Tab, session_id: str, held: str, attach_id: str, folder: str) -> str:
    hosting = own_engine()
    try:
        if not hosting.give_back(tab.pane, held, ["claude", "attach", attach_id], Path(folder)):
            return CLOSED
        until = time.monotonic() + SHOWN_WITHIN
        while time.monotonic() < until:
            if any(pane.id == tab.pane and shows(pane.pid, session_id) for pane in hosting.panes()):
                return ""
            time.sleep(LOOKS_EACH)
    except FAILED:
        return SILENT
    return NOT_SEEN


def attaches(words: list[str], session_id: str) -> bool:
    return delivery._attaches(_of_claude(words), session_id)


def can_open(words: list[str], session_id: str, name: str, listed: Callable[[], list[dict]], stopped: bool = False) -> bool:
    word = _attached(_of_claude(words))
    if not word or not (session_id.startswith(word) or word in name.casefold()):
        return False
    if word == name.casefold():
        return True
    others = [(str(entry.get("name") or "").casefold(), str(entry.get("sessionId") or "")) for entry in listed() if entry.get("sessionId") != session_id]
    if any(word == other for other, _ in others):
        return False
    return stopped or not any(word in other or known.startswith(word) for other, known in others)


def has_another_list(pid: int) -> bool:
    process = processes.PROCESSES / str(pid)
    try:
        if os.readlink(process / "ns/mnt") != os.readlink("/proc/self/ns/mnt") or not (process / "root").samefile("/"):
            return False
        given = [line.partition("=")[::2] for line in os.fsdecode((process / "environ").read_bytes()).split("\0") if line.startswith(("CLAUDE_CONFIG_DIR=", "HOME="))]
        theirs = dict(given)
        place = theirs.get("CLAUDE_CONFIG_DIR") or os.path.join(theirs.get("HOME") or "", ".claude")
        ours = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        if len(theirs) != len(given) or not os.path.isabs(place) or Path(place).samefile(ours):
            return False
        if MANAGED.exists() or any(word.startswith("--settings") for word in _words(pid)) or _is_moved({Path(place), ours}, (Path(os.readlink(process / "cwd")), Path.cwd())):
            return False
        return not any(_is_shared(Path(place, part), ours / part) for part in ("jobs", "sessions", "projects"))
    except (OSError, ValueError, RuntimeError):
        return False


def _is_moved(homes: set[Path], work: Iterable[Path]) -> bool:
    if any((home / "remote-settings.json").exists() for home in homes):
        return True
    projects = {folder / ".claude" for place in work for folder in (place, *place.parents)}
    return any(_moves(folder / file) for folder in homes | projects for file in ("settings.json", "settings.local.json"))


def _moves(settings: Path) -> bool:
    try:
        found = json.loads(settings.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return False
    given = found.get("env", {}) if isinstance(found, dict) else None
    return not isinstance(given, dict) or not MOVES_THE_LIST.isdisjoint(given)


def _is_shared(theirs: Path, ours: Path) -> bool:
    try:
        return theirs.samefile(ours)
    except FileNotFoundError:
        return False


def unlock(tab: Tab) -> None:
    with contextlib.suppress(*FAILED):
        own_engine().unlock(tab.pane)


def own_engine() -> engine.TmuxEngine:
    return engine.TmuxEngine(engine.folder())


def _tab(pane: engine.Pane, session_id: str, attach_id: str, pid: int, known: dict[int, processes.Process]) -> Tab | None:
    showing = [each.pid for each in processes.tree(pane.pid, known) if shows(each.pid, session_id)] if pane.pid else []
    if pane.mark != attach_id and not showing:
        return None
    waits = pane.mark == attach_id
    return Tab(pane.id, pane.window, pane.pid, waits, in_shell=not waits and pane.pid not in showing, session=pid, program=_one(showing))


def _around(pane: engine.Pane, pid: int, known: dict[int, processes.Process]) -> Tab | None:
    if pane.pid and pid in {each.pid for each in processes.tree(pane.pid, known)}:
        return Tab(pane.id, pane.window, pane.pid, False, in_shell=True, session=pid, program=pid)
    return None


def _kept(pane: engine.Pane, programs: dict[int, list[str]], pid: int) -> Tab:
    return Tab(pane.id, pane.window, pane.pid, False, in_shell=True, session=pid, stays=any(words[1:2] != ["attach"] for words in programs.values()), program=_one(list(programs)))


def _one(found: list[int]) -> int:
    return found[0] if len(found) == 1 else 0


def _views(pane: engine.Pane, known: dict[int, processes.Process]) -> dict[int, list[str]]:
    found = {each.pid: _of_claude(_words(each.pid)) for each in processes.tree(pane.pid, known)} if pane.pid else {}
    return {pid: words for pid, words in found.items() if words and "--json" not in words and not has_another_list(pid)}


def _can_show(words: list[str], name: str, session_id: str) -> bool:
    word = _attached(words)
    return words[1:2] == ["agents"] or bool(word and (word in name.casefold() or session_id.startswith(word)))


def _attached(words: list[str]) -> str:
    return next((each.casefold() for each in words[2:] if not each.startswith("-")), "") if words[1:2] == ["attach"] else ""


def _view(words: list[str]) -> str:
    return " ".join(["claude", *(word for word in words[1:2] if word in ("agents", "attach"))])


def _framed(text: str) -> str | None:
    plain = [delivery.COLOR.sub("", line).rstrip() for line in _box(text)]
    frames = [found for line, below in itertools.pairwise(plain[:-1]) if (found := FRAME.fullmatch(line)) and (found["mark"] or below.startswith(SIGNS))]
    return frames[-1]["name"] or (None if frames[-1]["mark"] else "") if frames else None


def _box(text: str) -> list[str]:
    lines = [line.rstrip("\r") for line in text.split("\n")]
    ends = [at for at, line in enumerate(lines) if FRAME_END.fullmatch(delivery.COLOR.sub("", line).rstrip())]
    return lines[: ends[-1] + 1] if ends else lines


def _to_frame(text: str, name: str) -> str:
    lines = _box(text)
    ends = [at for at, line in enumerate(lines) if FRAME_END.fullmatch(delivery.COLOR.sub("", line).rstrip())]
    return next((cut for at in reversed(ends) if _frame(cut := "\n".join(lines[: at + 1]), name)[2]), text)


def _of_claude(words: list[str]) -> list[str]:
    at = next((at for at, word in enumerate(words[1:], 1) if not word.startswith("-")), 0) if words and RUNS_A_SCRIPT.fullmatch(Path(words[0]).name) else 0
    return words[at:] if words and Path(words[at]).name == "claude" else []


def _frame(text: str, name: str) -> tuple[list[str], int, re.Match[str] | None, str]:
    lines = _box(text)
    plain = [delivery.COLOR.sub("", line).rstrip() for line in lines]
    top, frame = next(((at, found) for at in range(len(plain) - 2, -1, -1) if (found := FRAME.fullmatch(plain[at]))), (0, None))
    if frame is None or (not frame["mark"] and frame["name"] != name and HEADING.fullmatch(plain[top])) or not FRAME_END.fullmatch(plain[-1]) or not (frame["mark"] or plain[top + 1].startswith(SIGNS)):
        return plain, 0, None, ""
    return plain, top, frame, lines[top + 1].partition("❯")[2]


def _shown(text: str, name: str) -> str:
    plain, top, frame, _ = _frame(text, name)
    shown = (frame["name"] or "") if frame else ""
    shown = shown if plain[top].endswith(f" {shown} ─") else ""
    return name if shown.endswith("…") and name.startswith(shown[:-1]) else shown


def _is_of_another(text: str, name: str, names: set[object], runs_there: bool) -> bool:
    shown = _shown(text, name)
    return shown != name and (runs_there or shown in names)


def _is_placeholder(line: str) -> bool:
    first, *parts = COLORS.split(line)
    shown = [(color, words) for color, words in itertools.batched(["", first, *parts], 2) if words.strip()]
    return bool(shown) and len({color for color, _ in shown}) == 1 and bool(PLACEHOLDER.fullmatch(shown[0][0])) and shown[0][1].startswith("❯ ") and shown[0][1].strip() != "❯"


def _waits_empty(line: str, frame: re.Match[str], begins: bool, tab: Tab) -> bool:
    return begins and tab.program != tab.session and not frame["name"] and _is_placeholder(line)


def _typed(text: str, across: int, down: int, tab: Tab, name: str) -> bool:
    plain, top, frame, rest = _frame(text, name)
    if frame is None:
        return False
    if frame["mark"] or "↓" in plain[-1] or plain[top + 1].startswith("!"):
        return True
    if _waits_empty("\n".join(_box(text)[top + 1 : -1]), frame, (across, down) == (INPUT_BEGINS, top + 1), tab):
        return False
    return top + 3 != len(plain) or (not HINT.fullmatch(rest) and bool(delivery.COLOR.sub("", rest).strip()))


def _left(text: str, across: int, down: int, tab: Tab, name: str) -> str:
    if _typed(text, across, down, tab, name):
        return HOLDS
    plain, top, frame, _ = _frame(text, name)
    return STASHED if frame and _stashed(plain, top) else ""


def _drafts(plain: list[str], top: int) -> tuple[str, ...]:
    return tuple(STASHES.findall("\n".join(_stashed(plain, top))))


def _stashed(plain: list[str], top: int) -> list[str]:
    return [line for line in plain[max(0, top - STASHED_WITHIN) : top] if STASH.fullmatch(line) or (STASH_ALONE.fullmatch(line) and len(line) + RIGHT_MARGIN >= len(plain[top]))]


def _input(text: str, across: int, down: int, tab: Tab, name: str) -> tuple[str, str]:
    plain, top, frame, rest = _frame(text, name)
    missing = UNCLEAR.format(title=_title(tab), view=tab.unclear or AGENTS) if tab.unclear or tab.stays else NO_LINE
    if frame is None:
        left = _left(_to_frame(text, name), across, down, tab, name)
        return left, "" if left else missing
    if left := _left(text, across, down, tab, name):
        return left, ""
    begins = (across, down) == (INPUT_BEGINS, top + 1)
    if _waits_empty("\n".join(_box(text)[top + 1 : -1]), frame, begins, tab) or (frame["name"] != name and (frame["name"] or tab.program != tab.session)):
        return "", missing
    doubt = _doubts(plain, top, rest)
    return "", doubt if begins or doubt == QUEUED else missing


def _doubts(plain: list[str], top: int, rest: str) -> str:
    if (hint := HINT.fullmatch(rest)) and "queued" in hint["words"]:
        return QUEUED
    if any(ANSWERS.fullmatch(line) for line in plain[max(0, top - ANSWERS_WITHIN) : top]):
        return NUMBERED
    return MAYBE_STASHED if any("stashed" in line.casefold() for line in plain[max(0, top - STASHED_WITHIN) : top]) else ""


def _from_frame(plain: str) -> str:
    lines = plain.split("\n")
    rules = [at for at, line in enumerate(lines) if FRAME.fullmatch(line.rstrip())]
    return "\n".join(lines[rules[-2] :]) if len(rules) > 1 else plain


def _shared(tab: Tab) -> str:
    known = processes.every()
    program, first = known.get(tab.program), known.get(tab.pid or 0)
    if not program or not first:
        return NOT_ONE
    if (why := _beside(program, first, known)) or program.pid == tab.session:
        return why
    session = known.get(tab.session)
    return _beside(session, session, known) if session and session.terminal else NO_TERMINAL


def _beside(program: processes.Process, first: processes.Process, known: dict[int, processes.Process]) -> str:
    above = _above(program, first, known)
    if not first.terminal:
        return NO_TERMINAL
    if program.terminal != first.terminal:
        return INSIDE.format(other=_named(next((each for each in above if each.terminal == first.terminal), first)))
    if program.group != program.front:
        front = known.get(program.front) or next((each for each in known.values() if each.group == program.front), None)
        return BEHIND.format(other=_named(front) if front else "another program")
    if program.state in processes.STOPPED:
        return PAUSED
    holding, unread = processes.holders(first.terminal, known, {each.pid for each in processes.tree(first.pid, known)})
    if unread:
        return UNREAD.format(other=_all(unread, known))
    if program.pid not in holding:
        return NO_TERMINAL
    others = holding - {program.pid} - {each.pid for each in above if each.name in processes.SHELLS}
    if program.pid == first.pid and processes.gives(program.parent, first.terminal):
        others.discard(program.parent)
    return BESIDE.format(other=_all(others, known)) if others else ""


def _above(program: processes.Process, first: processes.Process, known: dict[int, processes.Process]) -> list[processes.Process]:
    found, at = [], program
    while at.pid != first.pid and (at := known.get(at.parent)) and at not in found:
        found.append(at)
    return found


def keepers(shell: int, session: int, others: set[int]) -> str:
    known = processes.every()
    program, first = known.get(session), known.get(shell)
    if not program or not first:
        return ""
    job = {each.pid for each in processes.tree(shell, known) if each.group == program.group}
    ends = job | {each.pid for each in (*processes.tree(session, known), *_above(program, first, known))}
    return _all({pid for pid in others - ends if pid in known and known[pid].state not in processes.GONE}, known)


def _all(pids: set[int], known: dict[int, processes.Process]) -> str:
    return " and ".join(_named(known[pid]) for pid in sorted(pids))


def _named(process: processes.Process) -> str:
    return f"{seen.clean(process.name, NAME_LIMIT)} (process {process.pid})"


def shows(pid: int | None, session_id: str) -> bool:
    return attaches(_words(pid), session_id)


def _words(pid: int | None) -> list[str]:
    try:
        return (processes.PROCESSES / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return []
