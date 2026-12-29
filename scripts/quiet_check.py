import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SESSIONS, SECONDS, WARM, ENDS_WITHIN = 10, 30, 5, 30
MOST_CPU, MOST_MIB = 0.3, 60.0
BOXES = "import sys\nfrom steer_it import mail\nfor name in sys.argv[1:]:\n    mail.make(name)"
ONE = """
import os
import sys
import traceback
from unittest import mock
from steer_it import bring_wait, cli, seen
pid, name = int(sys.argv[1]), sys.argv[2]
sys.argv[1:] = ["mail", "wait"]
look = bring_wait._look
def looks(*given):
    try:
        return look(*given)
    except Exception:
        traceback.print_exc()
        os._exit(3)
with (
    mock.patch.object(bring_wait.seen, "vendor_process", return_value=(pid, seen.started(pid), "claude")),
    mock.patch.object(bring_wait.role_holder, "who", return_value={"name": name, "number": 1}),
    mock.patch.object(bring_wait.claude, "of_process", return_value={}),
    mock.patch.object(bring_wait.hook, "_input", return_value={"hook_event_name": "Stop", "session_id": name}),
    mock.patch.object(bring_wait, "_look", side_effect=looks),
):
    sys.exit(cli.main())
"""


def used(pid: int) -> tuple[float, float]:
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines()
    memory = next((int(line.split()[1]) for line in status if line.startswith("VmRSS")), 0)
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), memory / 1024


def _end(waits: subprocess.Popen, until: float) -> int | None:
    try:
        return waits.wait(timeout=max(until - time.monotonic(), 0))
    except subprocess.TimeoutExpired:
        return None


def measure(sessions: int, seconds: float) -> dict:
    names = [f"W{number}" for number in range(1, sessions + 1)]
    with tempfile.TemporaryDirectory() as place:
        env = {**os.environ, "HOME": place, "XDG_STATE_HOME": place, "XDG_RUNTIME_DIR": place, "XDG_CONFIG_HOME": place}
        subprocess.run([sys.executable, "-c", BOXES, *names], env=env, check=True, timeout=60)
        owners: list[subprocess.Popen] = []
        waits: list[subprocess.Popen] = []
        try:
            for name in names:
                owners.append(subprocess.Popen(["sleep", "600"]))
                waits.append(subprocess.Popen([sys.executable, "-c", ONE, str(owners[-1].pid), name], env=env))
            time.sleep(WARM)
            before = {each.pid: used(each.pid)[0] for each in waits if each.poll() is None}
            time.sleep(seconds)
            after = {each.pid: used(each.pid) for each in waits if each.poll() is None}
            for each in owners:
                each.kill()
                each.wait()
            until = time.monotonic() + ENDS_WITHIN
            ends = [_end(each, until) for each in waits]
        finally:
            for each in (*owners, *waits):
                each.kill()
                each.wait()
    cpu = [now - before[pid] for pid, (now, _) in after.items()]
    mib = [memory for _, memory in after.values()]
    return {
        "sessions": sessions,
        "seconds": seconds,
        "waiting": len(after),
        "cpu": round(sum(cpu), 2),
        "mib": round(sum(mib), 1),
        "most_cpu": round(max(cpu, default=0.0), 2),
        "most_mib": round(max(mib, default=0.0), 1),
        "ends": ends,
    }


def failures(found: dict) -> list[str]:
    return [text for text, wrong in (
        ("a waiting program ended while its session lived", found["waiting"] != found["sessions"]),
        ("a waiting program woke its session or failed", any(found["ends"])),
        ("a waiting program did not end with its session", None in found["ends"]),
        (f"more than {MOST_CPU} s of CPU for one waiting program", found["most_cpu"] > MOST_CPU),
        (f"more than {MOST_MIB:.0f} MiB for one waiting program", found["most_mib"] > MOST_MIB),
    ) if wrong]


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print(f"quiet check: refused; it starts {SESSIONS} waiting programs and runs only on GitHub", file=sys.stderr)
        return 2
    found = measure(SESSIONS, SECONDS)
    print(f"quiet check: {json.dumps(found)}", flush=True)
    failed = failures(found)
    print("\n".join(failed) or "quiet check: passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
