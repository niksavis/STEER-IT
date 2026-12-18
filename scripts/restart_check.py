import json
import sys
from pathlib import Path

PASS, FAIL, USAGE, NOT_TESTED = 0, 1, 2, 3
RESUME = "needs resume"


def sessions(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))["sessions"]
    return {row["id"]: row for row in rows if row.get("id")}


def judge(before, after):
    counted, failed, unjudged = [], [], []
    for key, old in before.items():
        if not old.get("pid"):
            continue
        label = f"{old.get('name') or key} ({key})"
        new = after.get(key)
        if new is None and not old.get("task"):
            unjudged.append(f"{label}: it had no task and is gone after the restart")
            continue
        if new is None:
            failed.append(f"{label}: its session id is gone after the restart")
            continue
        task = new.get("task") or ""
        if new.get("state") == "stopped":
            if new.get("resume") == RESUME and task:
                counted.append(f"{label}: shows {RESUME} with its task {task}")
            else:
                failed.append(f"{label}: is stopped, but does not show {RESUME} with a task")
            continue
        if new.get("pid") in (None, old["pid"]):
            continue
        if task and task == (old.get("task") or ""):
            counted.append(f"{label}: continues as pid {new['pid']} (was {old['pid']}) with its task {task}")
        else:
            failed.append(f"{label}: runs again as pid {new['pid']}, but its task was {old.get('task')!r} and is {new.get('task')!r}")
    return counted, failed, unjudged


def main(argv):
    if len(argv) != 3:
        print("usage: python3 scripts/restart_check.py BEFORE.json AFTER.json, each the output of steer-it needs --json", file=sys.stderr)
        return USAGE
    try:
        before, after = sessions(argv[1]), sessions(argv[2])
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"restart_check: cannot read the steer-it needs --json output: {error}", file=sys.stderr)
        return USAGE
    counted, failed, unjudged = judge(before, after)
    for line in unjudged:
        print(f"not judged: {line}")
    for line in counted:
        print(f"ok: {line}")
    for line in failed:
        print(f"fail: {line}")
    if failed:
        print("Test 3 check: FAIL")
        return FAIL
    if unjudged:
        print(f"Test 3 check: NOT TESTED; {len(unjudged)} session(s) are gone and had no task, repeat with no one-shot session running")
        return NOT_TESTED
    if not counted:
        print("Test 3 check: NOT TESTED; no session stopped between the two reads")
        return NOT_TESTED
    print(f"Test 3 check: PASS; {len(counted)} stopped session(s) continue or show {RESUME} with their task")
    return PASS


if __name__ == "__main__":
    sys.exit(main(sys.argv))
