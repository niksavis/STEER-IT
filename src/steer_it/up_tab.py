import contextlib
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

from steer_it import claude, codex, engine, herdr, host_tab, opening
from steer_it.session import SourceError

FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
SILENT = "the tabs of STEER-IT did not answer: {error}"


class Tabs:
    def __init__(self, hosting: engine.TmuxEngine) -> None:
        self.hosting = hosting

    def has(self, name: str, tool: str) -> bool:
        with _told():
            return self._has(key(name, tool))

    def start(self, name: str, tool: str, argv: list[str], approves: bool = False) -> bool:
        return self._open(name, key(name, tool), argv, {engine.HOSTED: "1"}, codex.APPROVES_HERE if approves else "")

    def attach(self, name: str, tool: str, argv: list[str]) -> bool:
        return self._open(name, key(name, tool), argv, {})

    def show(self, name: str) -> bool:
        if (known := claude.in_background(name)) is None:
            return False
        session, attached, pid = known
        with _told():
            if self._has(key(name, "claude"), f"claude:{attached}"):
                return False
        try:
            if host_tab.of(session, attached, name, pid):
                return False
        except host_tab.SeveralTabs:
            return False
        return self._open(name, f"claude:{attached}", ["claude", "attach", attached], {})

    def _open(self, name: str, wanted: str, argv: list[str], env: dict[str, str], note: str = "") -> bool:
        with _told(), self.hosting.turn():
            if self._has(wanted):
                return False
            handle = self.hosting.open(name, argv, env, wanted, Path.cwd())
            if note:
                with contextlib.suppress(*FAILED):
                    self.hosting.note(handle, note)
        return True

    def _has(self, *wanted: str) -> bool:
        return any(window.key in wanted and not window.ended for window in self.hosting.windows())


def of_steer_it() -> Tabs | None:
    hosting = engine.TmuxEngine(engine.folder())
    with _told():
        if not hosting.socket.exists() or not hosting.running():
            return None
        if herdr.inside() and os.getsid(0) not in {window.pane_pid for window in hosting.windows()}:
            return None
    return Tabs(hosting)


def key(name: str, tool: str) -> str:
    return f"{opening.CODEX_ENTRY}{name}" if tool == "codex" else opening.started_key(tool, name)


@contextlib.contextmanager
def _told() -> Iterator[None]:
    try:
        yield
    except FAILED as error:
        raise SourceError(SILENT.format(error=error)) from None
