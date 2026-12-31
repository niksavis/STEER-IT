import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

from steer_it import page, prompts, verifier
from steer_it.masking import masked_lines
from steer_it.session import Group, Session

READ_EVERY = 0.5
ANSWERED_WITHIN = 3600
OVER_AFTER = verifier.MAX_WAIT + 20
SILENT_AFTER = 10
SHOWN_AT_MOST = 12000
ID = "gate-"
CUT = "[cut here, read all of it on the page] "
NEW_LINE = " ⏎ "
READ_WITHIN = 2
STOPS_WITHIN = 2
ADDRESS = re.compile(r"http://localhost:\d{1,5}/")
BROWSER = "xdg-open"
WSL_VARIABLES = ("WSL_DISTRO_NAME", "WSL_INTEROP")
WSL_FOLDER = Path("/run/WSL")
BY_HAND = "open this address in your browser; nothing is allowed until you use your passkey there:"


class Held:
    def __init__(self) -> None:
        self.found: dict[str, dict] = {}
        self.logged: set[str] | None = None
        self.read_at = time.monotonic()
        self.over = threading.Event()
        self.reader: threading.Thread | None = None

    def start(self) -> None:
        self.reader = threading.Thread(target=self._read_on, daemon=True)
        self.reader.start()

    def stop(self) -> None:
        self.over.set()
        if self.reader is not None:
            self.reader.join(STOPS_WITHIN)

    def calls(self) -> dict[str, list[dict]]:
        by_session: dict[str, list[dict]] = {}
        if time.monotonic() - self.read_at > OVER_AFTER:
            return by_session
        for call in self.found.values():
            by_session.setdefault(call["session"], []).append(call)
        return by_session

    def silent(self) -> bool:
        return self.logged is None or time.monotonic() - self.read_at > SILENT_AFTER

    def read(self) -> None:
        entries = verifier.open_calls(ANSWERED_WITHIN)
        if entries is None:
            return
        if self.logged is None:
            self.logged = {prompt["id"] for prompt in prompts.read() if prompt["id"].startswith(ID) and prompt["closed_at"] is None}
        found = {}
        for entry in entries:
            name = f"{ID}{entry.get('id')}" if isinstance(entry, dict) else ""
            if call := self.found.get(name) or _call(entry, name):
                found[name] = call
        self.found = found
        self.read_at = time.monotonic()
        for name in found.keys() - self.logged:
            if _noted(prompts.asked_now, name, *(found[name][key] for key in ("session", "tool", "command", "asked_at"))):
                self.logged.add(name)
        for name in self.logged - found.keys():
            if _noted(prompts.closed_now, name):
                self.logged.remove(name)

    def _read_on(self) -> None:
        while not self.over.is_set():
            try:
                self.read()
            except Exception:
                pass
            self.over.wait(READ_EVERY)


def looked() -> dict[str, list[dict]] | None:
    entries = verifier.open_calls(READ_WITHIN)
    if entries is None:
        return None
    by_session: dict[str, list[dict]] = {}
    for entry in entries:
        if call := _call(entry, f"{ID}{entry.get('id')}" if isinstance(entry, dict) else ""):
            by_session.setdefault(call["session"], []).append(call)
    return by_session


def joined(sessions: list[Session], calls: dict[str, list[dict]]) -> list[Session]:
    text = "the gate holds a call"
    listed = {session.id for session in sessions if session.tool == "claude"}
    unlisted = [
        Session(Group.WAITING, "claude", name[:8], Path(held[0]["place"]).name, text, held[0]["asked_at"], id=name, place=held[0]["place"])
        for name, held in calls.items()
        if name not in listed
    ]
    return [
        replace(session, group=Group.WAITING, text=text, since=calls[session.id][0]["asked_at"]) if session.tool == "claude" and session.id in calls else session
        for session in sessions
    ] + unlisted


def whole(tool: str, tool_input: object) -> str:
    fields = tool_input if isinstance(tool_input, dict) else {"input": tool_input}
    if tool == "Bash" and isinstance(fields.get("command"), str) and fields.keys() <= {"command", "description"}:
        text = fields["command"]
    else:
        text = "\n".join(f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}" for name, value in fields.items())
    text = "\n".join(" ".join(line.split()) for line in text.strip().splitlines())
    if len(text) > SHOWN_AT_MOST:
        text = CUT + text[:SHOWN_AT_MOST].rsplit(" ", 1)[0]
    return masked_lines(text, NEW_LINE, prompts.COMMAND_AT_MOST, CUT)


def open_page(name: str) -> str:
    entries = verifier.open_calls(READ_WITHIN)
    if entries is None:
        return "the STEER-IT server gave no answer, so no page was opened; press y again"
    request_id = next((entry["id"] for entry in entries if isinstance(entry, dict) and f"{ID}{entry.get('id')}" == name), None)
    if request_id is None:
        return "this call is closed, so no page was opened"
    address = verifier.page_address()
    if not ADDRESS.fullmatch(address):
        return "the STEER-IT server names no page, so no page was opened"
    address += f"#{page.anchor(request_id)}"
    if on_wsl() or shutil.which(BROWSER) is None:
        return f"{BY_HAND}\n{address}"
    try:
        started = subprocess.Popen([BROWSER, address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return f"{BY_HAND}\n{address}"
    threading.Thread(target=started.wait, daemon=True).start()
    return "the approval page opens at this call; nothing is allowed until you use your passkey there"


def on_wsl() -> bool:
    return "microsoft" in platform.release().lower() or any(os.environ.get(name) for name in WSL_VARIABLES) or WSL_FOLDER.exists()


def _call(entry: dict, name: str) -> dict | None:
    request = entry.get("request") if isinstance(entry, dict) else None
    if not isinstance(request, dict) or not isinstance(request.get("session_id"), str):
        return None
    asked_at, address = entry.get("asked_at"), verifier.page_address()
    return {
        "id": name,
        "session": request["session_id"],
        "tool": str(request.get("tool_name") or ""),
        "command": whole(str(request.get("tool_name") or ""), request.get("tool_input")),
        "asked_at": asked_at if isinstance(asked_at, (int, float)) else time.time(),
        "place": str(request.get("cwd") or "?"),
        "answer": f"answer on {address if ADDRESS.fullmatch(address) else verifier.NO_ADDRESS}",
    }


def _noted(write, *given) -> bool:
    try:
        write(*given)
    except (OSError, KeyError, ValueError, TypeError):
        return False
    return True
