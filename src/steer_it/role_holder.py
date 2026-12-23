from collections.abc import Iterable

from steer_it import role, seat


def holds(own: str, entries: Iterable[dict]) -> bool:
    running = {str(entry["sessionId"]) for entry in entries if entry.get("sessionId") and entry.get("pid")}
    if own not in running:
        return False
    held = seat.read()
    if held.get("session") == own:
        return held.get("host") == seat.here() and seat.live(held, seat._now())
    known = {held.get("parent_session"), *(start.get("id") for start in role._starts() if start.get("tool") == "claude" and start["role"].casefold() == role.ORCHESTRATOR)}
    return known & running == {own}
