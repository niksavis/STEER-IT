import os
import time

from steer_it import pane, processes, seen, state
from steer_it.session import state_folder

FOLDER = "turn-ends"
TASKS = "background_tasks"


def at_event(event: dict) -> None:
    session = event.get("session_id")
    if event.get("hook_event_name") != "Stop" or not isinstance(session, str) or not session or (process := seen.vendor_process(os.getppid())) is None:
        return
    tool, store = seen._owner(process, session)
    if process[2] == tool:
        record = {"v": seen.FORMAT, "id": session, "pid": process[0], "pid_start": process[1], "at": time.time(), "mode": event.get("permission_mode"), "background": pane.background(event) if TASKS in event else None, "ticks": {str(each.pid): [each.began, each.ticks] for each in processes.tree(process[0], processes.every())}}
        seen._replace(state_folder() / store / FOLDER / seen.path("", tool, session).name, record)


def read(tool: str, session: str) -> dict:
    store = next(store for store, each in state.STORES.items() if each == tool)
    if seen.read(seen.path(store, tool, session)).get("state") != "idle":
        return {}
    record = seen.read(state_folder() / store / FOLDER / seen.path("", tool, session).name)
    return record if all(isinstance(record.get(name), int | float) for name in ("pid", "pid_start", "at")) and _counts(record.get("ticks")) else {}


def _counts(ticks: object) -> bool:
    return isinstance(ticks, dict) and all(pid.isdecimal() for pid in ticks) and all(isinstance(each, list) and len(each) == 2 and all(isinstance(value, int) for value in each) for each in ticks.values())
