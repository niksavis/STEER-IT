import contextlib
import json
import os
import re
import secrets
import signal
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from steer_it import claude, delivery, entries, herdr, host_tab, move, processes, role
from steer_it.session import SourceError, state_folder

FOLDER = "restarts"
FREE_WITHIN = 5.0
TAKEN_WITHIN = 10.0
TYPED_AGAIN_AFTER = 3.0
INTERRUPTED_WITHIN = 2.0
GIVEN_WITHIN = 5.0
SHOWN_WITHIN = 5.0
LOOKS_EACH = 0.1
ONLY_PROMPT = re.compile(r"-[ilf]+|--(?:login|interactive|norc|noprofile|no-rcs|no-config)")
SILENT = "Herdr did not answer"
FAILED = (SourceError, LookupError, TypeError, *host_tab.FAILED)


@dataclass(frozen=True)
class Tab:
    pane: str
    shell: int
    began: str
    hosted: bool = False


def of(session_id: str, pid: int, attach_id: str) -> Tab | None:
    if not herdr.inside():
        return None
    try:
        agents = [agent for agent in herdr.agents() if agent.get("agent") == "claude" and agent.get("pane_id")]
        if attach_id:
            panes = [str(agent["pane_id"]) for agent in agents]
            panes = [pane for pane in panes if any(delivery._attaches(command, session_id) for command in herdr.commands(pane))]
        else:
            panes = [str(agent["pane_id"]) for agent in agents if herdr.session_id(agent) == session_id]
        if len(panes) != 1:
            return None
        info = herdr.processes(panes[0])
        shell, front = int(info["shell_pid"]), {int(process["pid"]) for process in info["foreground_processes"]}
    except (SourceError, OSError, KeyError, TypeError, ValueError):
        return None
    began = move._began(shell)
    if not began or not _prompts(shell) or not (attach_id or pid in front):
        return None
    return Tab(panes[0], shell, began)


def within(host: host_tab.Tab, pid: int = 0) -> Tab | None:
    shell = host.pid or 0
    began = move._began(shell)
    if not began or not _prompts(shell) or (pid and move._stat(pid)[2:3] != move._stat(shell)[5:6]):
        return None
    return Tab(host.pane, shell, began, hosted=True)


def not_free(tab: Tab, within: float | None = None) -> str:
    until = time.monotonic() + (FREE_WITHIN if within is None else within)
    while why := _holds(tab):
        if time.monotonic() > until:
            return why
        time.sleep(LOOKS_EACH)
    return ""


def keepers(tab: Tab, pid: int) -> str:
    return host_tab.keepers(tab.shell, pid, {other for other, _ in move._others(tab.shell)})


def hand_over(tab: Tab, session_id: str, folder: str, options: list[str], ticket: entries.Ticket | None = None) -> str:
    pipe = state_folder() / FOLDER / f"{secrets.token_hex(8)}.pipe"
    try:
        pipe.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.mkfifo(pipe, 0o600)
    except OSError as error:
        return f"STEER-IT cannot make a pipe for it ({error.strerror})"
    try:
        words, given = [role._program(), "go-on", str(pipe)], json.dumps({"id": session_id, "folder": folder, "options": options, "ticket": ticket}).encode()
        if why := _type(tab, words):
            return why
        if _give(pipe, given, min(TYPED_AGAIN_AFTER, TAKEN_WITHIN)):
            return ""
        if not _holds(tab):
            _type(tab, words)
        return "" if _give(pipe, given, TAKEN_WITHIN) else "its tab did not take it"
    finally:
        with contextlib.suppress(OSError):
            pipe.unlink()


def show(tab: Tab, session_id: str, attach_id: str) -> str:
    if why := not_free(tab) or _type(tab, ["command", "claude", "attach", attach_id]):
        return why
    until = time.monotonic() + SHOWN_WITHIN
    while time.monotonic() < until:
        with contextlib.suppress(*FAILED):
            if _shows(tab, session_id):
                return ""
        time.sleep(LOOKS_EACH)
    return "STEER-IT does not see it there"


def go_on(pipe: Path) -> int:
    try:
        given = json.loads(_taken(pipe))
        folder, words = given["folder"], ["claude", "--resume", given["id"], *given["options"]]
        ticket = entries.Ticket(*given["ticket"]) if given.get("ticket") else None
    except (OSError, ValueError, KeyError, TypeError):
        print("steer: nothing started here, because no restart waits for this tab. Only steer restart types this command.", file=sys.stderr)
        return 1
    try:
        os.chdir(folder)
        if ticket:
            entries.enter(*ticket)
        os.execvp("claude", words)
    except (SourceError, OSError, ValueError, TypeError) as error:
        print(f"steer: this tab took the restart, but Claude Code did not start here: {error}. The conversation is saved. The terminal with steer restart says how to go on with it.", file=sys.stderr)
    return 1


def runs(session_id: str) -> bool:
    return any(entry.get("sessionId") == session_id and entry.get("pid") for entry in claude._entries(move.QUICK_SECONDS))


def opened(session_id: str) -> bool:
    return any(claude.opened(entry, session_id) for entry in claude._entries(move.QUICK_SECONDS))


def _prompts(shell: int) -> bool:
    try:
        words = Path(f"/proc/{shell}/cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return False
    return words[0].rsplit("/", 1)[-1].removeprefix("-") in move.SHELLS and all(map(ONLY_PROMPT.fullmatch, words[1:]))


def _holds(tab: Tab) -> str:
    if move._began(tab.shell) != tab.began:
        return "its tab closed"
    try:
        shell, group = _front(tab)
    except FAILED:
        return host_tab.SILENT if tab.hosted else SILENT
    if shell != tab.shell:
        return "its tab closed"
    return "another program runs in its tab" if group != shell or move._others(shell) else ""


def _front(tab: Tab) -> tuple[int, int]:
    if tab.hosted:
        shell = next((pane.pid for pane in host_tab.own_engine().panes() if pane.id == tab.pane), None)
        return shell or 0, int(move._stat(tab.shell)[5])
    info = herdr.processes(tab.pane)
    return int(info["shell_pid"]), int(info["foreground_process_group_id"])


def _shows(tab: Tab, session_id: str) -> bool:
    if tab.hosted:
        return any(host_tab.shows(each.pid, session_id) for each in processes.tree(tab.shell, processes.every())[1:])
    return any(delivery._attaches(command, session_id) for command in herdr.commands(tab.pane))


def _type(tab: Tab, words: list[str]) -> str:
    try:
        hosting = host_tab.own_engine() if tab.hosted else None
        if why := _holds(tab):
            return why
        if hosting:
            hosting.unlock(tab.pane)
        (hosting or herdr).interrupt(tab.pane)
        _takes_the_interrupt(tab.shell)
        if why := not_free(tab, 1.0):
            return why
        (hosting or herdr).type_command(tab.pane, words)
    except FAILED:
        return host_tab.SILENT if tab.hosted else SILENT
    return ""


def _takes_the_interrupt(shell: int) -> None:
    until, calm = time.monotonic() + INTERRUPTED_WITHIN, 0
    while calm < 2 and time.monotonic() < until:
        time.sleep(LOOKS_EACH / 2)
        calm = calm + 1 if _waits(shell) else 0


def _waits(shell: int) -> bool:
    try:
        lines = Path(f"/proc/{shell}/status").read_text(encoding="utf-8", errors="replace").splitlines()
        about = dict(line.split(":", 1) for line in lines if ":" in line)
        pending = int(about["SigPnd"], 16) | int(about["ShdPnd"], 16)
    except (OSError, KeyError, ValueError):
        return False
    return about["State"].split()[0] == "S" and not pending >> (signal.SIGINT - 1) & 1


def _give(pipe: Path, given: bytes, within: float) -> bool:
    until = time.monotonic() + within
    while True:
        try:
            end = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
            break
        except OSError:
            if time.monotonic() > until:
                return False
            time.sleep(LOOKS_EACH)
    try:
        until = time.monotonic() + GIVEN_WITHIN
        while given:
            try:
                given = given[os.write(end, given) :]
            except BlockingIOError:
                if time.monotonic() > until:
                    return False
                time.sleep(LOOKS_EACH)
        return True
    except OSError:
        return False
    finally:
        os.close(end)


def _taken(pipe: Path) -> bytes:
    end = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        about = os.fstat(end)
        if not stat.S_ISFIFO(about.st_mode) or about.st_uid != os.getuid() or about.st_mode & 0o077:
            raise ValueError(pipe)
        found, until = b"", time.monotonic() + GIVEN_WITHIN
        while time.monotonic() < until:
            try:
                more = os.read(end, 65536)
            except BlockingIOError:
                more = None
            if more:
                found += more
            elif found and more == b"":
                return found
            else:
                time.sleep(LOOKS_EACH / 2)
        raise ValueError(pipe)
    finally:
        os.close(end)
