import os
import sys
from dataclasses import replace

from steer_it.session import Session

CODEX_OR_COPILOT_TOOLS = ("codex", "copilot")
MULTIPLEXER_VARIABLES = (
    "TMUX",
    "TMUX_PANE",
    "STY",
    "ZELLIJ",
    "ZELLIJ_PANE_ID",
    "ZELLIJ_SESSION_NAME",
    "HERDR_BIN_PATH",
    "HERDR_ENV",
    "HERDR_PANE_ID",
    "HERDR_SOCKET_PATH",
    "HERDR_STARTUP_CWD",
    "HERDR_TAB_ID",
    "HERDR_WORKSPACE_ID",
)
MULTIPLEXER_TERMS = ("tmux", "screen")
OF_THE_ENGINE = ("TMUX", "TMUX_PANE")
HIDDEN = "Codex and Copilot: text hidden here, shown only outside tmux, screen, zellij and herdr."
NOT_HERE = "not shown in this terminal"
HIDDEN_REQUEST = "Claude: the text of requests is hidden here. Run steer needs in a terminal to see it."
_own_view = False


def show_in_own_view(shows: bool) -> None:
    global _own_view
    _own_view = shows


def own_view() -> bool:
    return _own_view


def hide(sessions: list[Session]) -> tuple[list[Session], list[str]]:
    terminal = sys.stdout.isatty()
    private = terminal and not (_in_another() if _own_view else in_multiplexer())
    notes = []
    if not private and any(session.tool in CODEX_OR_COPILOT_TOOLS for session in sessions):
        notes.append(HIDDEN)
    if not terminal and any(session.asked for session in sessions):
        notes.append(HIDDEN_REQUEST)
    return [_shown(session, terminal, private) for session in sessions], notes


def name_of(session: Session) -> str:
    shown = seen(session)
    return shown.name or shown.id or unnamed(session)


def seen(session: Session) -> Session:
    return hide([session])[0][0]


def unnamed(session: Session) -> str:
    return f"a {session.tool} session (name {NOT_HERE})" if session.tool in CODEX_OR_COPILOT_TOOLS else "-"


def _shown(session: Session, terminal: bool, private: bool) -> Session:
    if session.tool in CODEX_OR_COPILOT_TOOLS and not private:
        return replace(session, name=session.tab_name, folder="", text="", action="", acted=None, active=None, fault="", asked="", id="", place="", pid=None, parent="")
    return session if terminal else replace(session, asked="")


def _in_another() -> bool:
    return any(name in os.environ for name in MULTIPLEXER_VARIABLES if name not in OF_THE_ENGINE)


def in_multiplexer() -> bool:
    return any(name in os.environ for name in MULTIPLEXER_VARIABLES) or os.environ.get("TERM", "").startswith(
        MULTIPLEXER_TERMS
    )
