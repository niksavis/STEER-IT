import subprocess
import time

from steer_it import delivery, engine, host_tab
from steer_it.session import Session, SourceError

LONGEST = 400
BEGINS = 20
DRAWN_WITHIN, LOOK_EVERY = 2.0, 0.1
HOLDS = "STEER-IT typed nothing, because the input line of this session holds text that was not sent"
OPEN = "STEER-IT typed nothing, because it sees no empty input line in this session. A question, a menu or another view can be open there"
IN_ITS_TURN = "This session is in the middle of its work and hears your answer after it. If the answer stays unread, press [Enter] here again."
STOPPED = "This session does not run now. It gets your answer when it is opened again."
READS_LATER = (IN_ITS_TURN, STOPPED)
NO_ANSWER = "STEER-IT typed nothing, because it cannot look into a tab of this session"
NOT_SEEN = "STEER-IT typed the text, but does not see it in the input line. Look at the tab of this session"
BY_HAND = "The session reads your answer when it looks for it. STEER-IT types nothing into Codex or Copilot"
TYPED = ("", NOT_SEEN)
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError, SourceError)


def words(number: int, answer: str) -> str:
    said = " ".join(answer.split())
    said = said if len(said) <= LONGEST else f"{said[:LONGEST].rstrip()} ... (cut here, the command shows all of it)"
    return f"Answer to task {number}: {said} | To take it over, run: steer ask --wait"


def put(session: Session, handle: engine.Handle, line: str) -> str:
    if session.tool != "claude":
        return BY_HAND
    try:
        hosting = host_tab.own_engine()
        tab = host_tab.of(session.id, session.attach_id, session.name, session.pid or 0)
        if tab is None or tab.waits or tab.window != handle:
            return NO_ANSWER
        if why := host_tab.quiet(tab, session.name):
            return HOLDS if host_tab.HOLDS in why else OPEN
        host_tab.unlock(tab)
        hosting.type_text(tab.pane, line)
        return "" if _is_drawn(hosting, tab.pane, line) else NOT_SEEN
    except FAILED:
        return NO_ANSWER


def _is_drawn(hosting: engine.TmuxEngine, pane: str, line: str) -> bool:
    begins = "".join(line.split())[:BEGINS]
    until = time.monotonic() + DRAWN_WITHIN
    while begins not in "".join(delivery.COLOR.sub("", hosting.screen(pane)).split()):
        if time.monotonic() > until:
            return False
        time.sleep(LOOK_EVERY)
    return True
