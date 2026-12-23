import os
import time

from steer_it import processes, seen, state
from steer_it.session import state_folder

FOLDER = "turn-ends"


def at_event(event: dict) -> None:
    session, process = event.get("session_id"), seen.vendor_process(os.getppid())
    if event.get("hook_event_name") != "Stop" or not isinstance(session, str) or not session or process is None:
        return
    tool, store = seen._owner(process, session)
    if process[2] == tool:
        record = {"v": seen.FORMAT, "id": session, "pid": process[0], "pid_start": process[1], "at": time.time(), "ticks": processes.spent(process[0])}
        seen._replace(state_folder() / store / FOLDER / seen.path("", tool, session).name, record)


def read(tool: str, session: str) -> dict:
    store = next(store for store, each in state.STORES.items() if each == tool)
    if seen.read(seen.path(store, tool, session)).get("state") != "idle":
        return {}
    record = seen.read(state_folder() / store / FOLDER / seen.path("", tool, session).name)
    return record if all(isinstance(record.get(name), int | float) for name in ("pid", "pid_start", "at", "ticks")) else {}
