from datetime import datetime

from steer_it import claude, move, seen

WRITTEN_WITHIN = 2.0
KINDS = {
    "local_bash": "a command in the background",
    "local_agent": "a subagent",
    "session_cron": "a timer",
    "monitor": "a monitor",
}


def read(attach_id: str, session_id: str, pid: int, began: str) -> list[str] | None:
    about, job = claude.of_process(pid, int(began)), move._job(attach_id)
    if (about.get("sessionId"), about.get("jobId"), about.get("status")) != (session_id, attach_id, "idle"):
        return None
    if job.get("sessionId") != session_id or job.get("tempo") != "idle" or not _of_this_end(job.get("updatedAt"), about.get("statusUpdatedAt")):
        return None
    return _named(job.get("inFlight"), job.get("selfWake"))


def _of_this_end(written: object, idle_since: object) -> bool:
    if not isinstance(written, str) or not isinstance(idle_since, int | float) or isinstance(idle_since, bool):
        return False
    try:
        at = datetime.fromisoformat(written)
        return at.tzinfo is not None and at.timestamp() >= idle_since / 1000 - WRITTEN_WITHIN
    except (ValueError, OverflowError):
        return False


def _named(held: object, wakes_itself: object = None) -> list[str] | None:
    if not isinstance(held, dict):
        return None
    tasks, queued, kinds, monitors = held.get("tasks"), held.get("queued"), held.get("kinds"), held.get("drainableMonitors", 0)
    if any(type(count) is not int or count < 0 for count in (tasks, queued, monitors)) or not isinstance(kinds, list) or not all(isinstance(kind, str) for kind in kinds):
        return None
    if bool(tasks) != bool(kinds):
        return None
    found = [f"{tasks} open {'task' if tasks == 1 else 'tasks'} ({', '.join(KINDS.get(kind, seen.clean(kind, 40)) for kind in kinds)})"] if tasks else []
    if monitors and "monitor" not in kinds:
        found.append(KINDS["monitor"])
    if (held.get("wake") or wakes_itself) and "session_cron" not in kinds:
        found.append(KINDS["session_cron"])
    return found + ([f"{queued} {'message' if queued == 1 else 'messages'} that it has not read"] if queued else [])
