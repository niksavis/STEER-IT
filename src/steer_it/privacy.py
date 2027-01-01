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
WORDS_HIDDEN = "asks something; its words are not shown here"
HIDDEN_REQUEST = "Claude: the text of requests is hidden here. Run steer needs in a terminal to see it."
MADE_FOR = "codex"
_own_view = False


def show_in_own_view(shows: bool) -> None:
    global _own_view
    _own_view = shows


def own_view() -> bool:
    return _own_view


def hide(sessions: list[Session]) -> tuple[list[Session], list[str]]:
    terminal, private = sys.stdout.isatty(), _shows_all()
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
    return _nameless(session.tool) if session.tool in CODEX_OR_COPILOT_TOOLS else "-"


def name_with(tool: str, name: str) -> str:
    return _nameless(tool) if tool in CODEX_OR_COPILOT_TOOLS and not _shows_all() else name


def tab_name(name: str) -> str:
    return MADE_FOR if name.startswith(f"{MADE_FOR} ") else name


def tab_title(name: str) -> str:
    return name if _shows_all() else tab_name(name)


def _nameless(tool: str) -> str:
    return f"a {tool} session (name {NOT_HERE})"


def _shows_all() -> bool:
    return sys.stdout.isatty() and (_own_view or not in_multiplexer())


def _shown(session: Session, terminal: bool, private: bool) -> Session:
    if session.tool in CODEX_OR_COPILOT_TOOLS and not private:
        return replace(session, name=tab_name(session.tab_name), tab_name=tab_name(session.tab_name), folder="", text=WORDS_HIDDEN if session.prompt else "", prompt=None, action="", acted=None, active=None, question="", answer=None, fault="", asked="", id="", place="", pid=None, parent="")
    return session if terminal else replace(session, asked="", prompt=None)


def in_multiplexer() -> bool:
    return any(name in os.environ for name in MULTIPLEXER_VARIABLES) or os.environ.get("TERM", "").startswith(
        MULTIPLEXER_TERMS
    )
