import time
from dataclasses import replace
from pathlib import Path

from steerly import prompts, verifier
from steerly.hook import full
from steerly.session import Group, Session

ANSWERED_WITHIN = 1


class Held:
    def __init__(self) -> None:
        self.known: set[str] = set()

    def read(self) -> dict[str, list[dict]]:
        calls: dict[str, list[dict]] = {}
        for entry in verifier.pending(ANSWERED_WITHIN):
            if call := _call(entry):
                calls.setdefault(call["session"], []).append(call)
        found = {call["id"]: call for listed in calls.values() for call in listed}
        for name in found.keys() - self.known:
            call = found[name]
            _noted(lambda: prompts.asked_now(name, call["session"], call["tool"], call["command"], call["asked_at"]))
        for name in self.known - found.keys():
            _noted(lambda: prompts.closed_now(name))
        self.known = set(found)
        return calls


def joined(sessions: list[Session], calls: dict[str, list[dict]]) -> list[Session]:
    if not calls:
        return sessions
    where = f"the gate holds a call: answer it on {verifier.page_address()}"
    listed = {session.id for session in sessions if session.tool == "claude"}
    unlisted = [
        Session(Group.WAITING, "claude", name[:8], Path(held[0]["place"]).name, where, held[0]["asked_at"], id=name, place=held[0]["place"])
        for name, held in calls.items()
        if name not in listed
    ]
    return [
        replace(session, group=Group.WAITING, text=where, since=calls[session.id][0]["asked_at"]) if session.tool == "claude" and session.id in calls else session
        for session in sessions
    ] + unlisted


def drawn(lines: list[str], calls: dict[str, list[dict]]) -> list[str]:
    screen = "\n".join(lines)
    return [call["id"] for held in calls.values() for call in held if call["id"] in screen]


def _call(entry: object) -> dict | None:
    request = entry.get("request") if isinstance(entry, dict) else None
    if not isinstance(request, dict) or not isinstance(request.get("session_id"), str):
        return None
    given = request.get("tool_input")
    asked_at = entry.get("asked_at")
    return {
        "id": f"gate-{entry.get('id')}",
        "session": request["session_id"],
        "tool": str(request.get("tool_name") or ""),
        "command": full(given) if isinstance(given, dict) else "",
        "asked_at": asked_at if isinstance(asked_at, (int, float)) else time.time(),
        "place": str(request.get("cwd") or "?"),
    }


def _noted(write) -> None:
    try:
        write()
    except (OSError, KeyError, ValueError, TypeError):
        return
