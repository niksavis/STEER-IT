import re
import subprocess
import time

from steer_it import delivery, dialog, engine, host_tab
from steer_it.session import Session, SourceError

SIGNS = {"codex": "›", "copilot": "❯"}
BEGINS = 2
NEAR = 12
SETTLES = 0.3
LONGEST = 400
DRAWN_WITHIN, LOOK_EVERY = 2.0, 0.1
RULE = re.compile(r"─{10,}")
DIM = re.compile(r"\x1b\[(?:0;)?2m[^\x1b]*")
AT_WORK = re.compile(r"\besc\b.*\b(?:interrupt|cancel|stop)\b", re.IGNORECASE)
HOLDS = "STEER-IT typed nothing, because the input line of this session holds text that was not sent"
OPEN = "STEER-IT typed nothing, because it sees no empty input line in this session. A question, a menu or another view can be open there"
WORKS = "This session works now and reads your answer when it looks for it. When it rests, [Enter] puts your answer into its input line."
IN_ITS_TURN = "This session is in the middle of its work and hears your answer after it. If the answer stays unread, press [Enter] here again."
STOPPED = "This session does not run now. It gets your answer when it is opened again."
READS_LATER = (WORKS, IN_ITS_TURN, STOPPED)
NO_ANSWER = "STEER-IT typed nothing, because it cannot look into a tab of this session"
NOT_SEEN = "STEER-IT typed the text, but does not see it in the input line. Look at the tab of this session"
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError, SourceError)


def words(number: int, answer: str) -> str:
    said = " ".join(answer.split())
    said = said if len(said) <= LONGEST else f"{said[:LONGEST].rstrip()} ... (cut here, the command shows all of it)"
    return f"Answer to task {number}: {said} | To take it over, run: steer ask --wait"


def put(session: Session, handle: engine.Handle, line: str) -> str:
    try:
        hosting = host_tab.own_engine()
        if session.tool == "claude":
            return _in_claude(hosting, session, handle, line)
        pane = next((pane.id for pane in hosting.panes() if pane.window == handle), None)
        if pane is None or session.tool not in SIGNS:
            return NO_ANSWER
        hosting.lock(pane, host_tab.LOCKED_FOR)
        try:
            why = _missing(hosting, session.tool, handle, pane)
            if not why:
                time.sleep(SETTLES)
                why = _missing(hosting, session.tool, handle, pane)
        finally:
            hosting.unlock(pane)
        if why:
            return why
        hosting.type_text(pane, line)
        return "" if _is_drawn(hosting, pane, line) else NOT_SEEN
    except FAILED:
        return NO_ANSWER


def missing(text: str, across: int, down: int, tool: str, title: str = "") -> str:
    lines = [line.rstrip("\r") for line in text.split("\n")]
    plain = [delivery.COLOR.sub("", line).rstrip() for line in lines]
    above = [line for line in plain[: max(down - 1, 0)] if line.strip(dialog.BORDER)][-NEAR:]
    if dialog.waits(title, plain) or any(dialog.FOOTER.search(line) or dialog.CHOICE.match(line.strip(dialog.BORDER)) for line in above):
        return OPEN
    if any(AT_WORK.search(line) for line in above):
        return WORKS
    if _is_below(plain, down, SIGNS[tool]):
        return HOLDS
    if not 0 < down < len(plain) - 1 or not plain[down].startswith(SIGNS[tool]) or not RULE.fullmatch(plain[down - 1]):
        return OPEN
    if not RULE.fullmatch(plain[down + 1]) or delivery.COLOR.sub("", DIM.sub("", lines[down].partition(SIGNS[tool])[2])).strip():
        return HOLDS
    return "" if across == BEGINS else HOLDS


def _is_below(plain: list[str], down: int, sign: str) -> bool:
    top = next((row for row in range(min(down, len(plain) - 1), 0, -1) if RULE.fullmatch(plain[row - 1])), down)
    return top < down and plain[top].startswith(sign)


def _missing(hosting: engine.TmuxEngine, tool: str, handle: engine.Handle, pane: str) -> str:
    title, _ = hosting.look(handle)
    return missing(*hosting.drawn(pane), tool, title)


def _in_claude(hosting: engine.TmuxEngine, session: Session, handle: engine.Handle, line: str) -> str:
    tab = host_tab.of(session.id, session.attach_id, session.name, session.pid or 0)
    if tab is None or tab.waits or tab.window != handle:
        return NO_ANSWER
    if why := host_tab.quiet(tab, session.name):
        return HOLDS if host_tab.HOLDS in why else OPEN
    host_tab.unlock(tab)
    hosting.type_text(tab.pane, line)
    return "" if _is_drawn(hosting, tab.pane, line) else NOT_SEEN


def _is_drawn(hosting: engine.TmuxEngine, pane: str, line: str) -> bool:
    begins = "".join(line.split())[:BEGINS * 10]
    until = time.monotonic() + DRAWN_WITHIN
    while begins not in "".join(delivery.COLOR.sub("", hosting.screen(pane)).split()):
        if time.monotonic() > until:
            return False
        time.sleep(LOOK_EVERY)
    return True
