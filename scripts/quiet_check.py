import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SESSIONS, SECONDS, WARM = 10, 30, 5
MOST_CPU, MOST_MIB = 0.3, 60.0
BOXES = "import sys\nfrom steer_it import mail\nfor name in sys.argv[1:]:\n    mail.make(name)"
ONE = """
import sys
from unittest import mock
from steer_it import bring_wait, seen
pid, name = int(sys.argv[1]), sys.argv[2]
with (
    mock.patch.object(bring_wait.seen, "vendor_process", return_value=(pid, seen.started(pid), "claude")),
    mock.patch.object(bring_wait.role_holder, "who", return_value={"name": name, "number": 1}),
    mock.patch.object(bring_wait.claude, "of_process", return_value={}),
    mock.patch.object(bring_wait.hook, "_input", return_value={"hook_event_name": "Stop", "session_id": name}),
):
    sys.exit(bring_wait.run())
"""


def used(pid: int) -> tuple[float, float]:
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines()
    memory = next(int(line.split()[1]) for line in status if line.startswith("VmRSS"))
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), memory / 1024


def measure(sessions: int, seconds: float) -> dict:
    names = [f"W{number}" for number in range(1, sessions + 1)]
    with tempfile.TemporaryDirectory() as place:
        env = {**os.environ, "HOME": place, "XDG_STATE_HOME": place, "XDG_RUNTIME_DIR": place, "XDG_CONFIG_HOME": place}
        subprocess.run([sys.executable, "-c", BOXES, *names], env=env, check=True, timeout=60)
        owners = [subprocess.Popen(["sleep", "600"]) for _ in names]
        waits: list[subprocess.Popen] = []
        try:
            waits += [subprocess.Popen([sys.executable, "-c", ONE, str(owner.pid), name], env=env) for owner, name in zip(owners, names, strict=True)]
            time.sleep(WARM)
            before = [used(each.pid)[0] for each in waits]
            time.sleep(seconds)
            after = [used(each.pid) for each in waits if each.poll() is None]
            for each in owners:
                each.kill()
                each.wait()
            ends = [each.wait(timeout=30) for each in waits]
        finally:
            for each in (*owners, *waits):
                each.kill()
                each.wait()
    return {
        "sessions": sessions,
        "seconds": seconds,
        "waiting": len(after),
        "cpu": round(sum(cpu for cpu, _ in after) - sum(before), 2),
        "mib": round(sum(memory for _, memory in after), 1),
        "ends": ends,
    }


def failures(found: dict) -> list[str]:
    sessions = found["sessions"]
    return [text for text, wrong in (
        ("a waiting program ended while its session lived", found["waiting"] != sessions),
        ("a waiting program woke its session or failed", any(found["ends"])),
        (f"more than {MOST_CPU} s of CPU for each waiting program", found["cpu"] > MOST_CPU * sessions),
        (f"more than {MOST_MIB:.0f} MiB for each waiting program", found["mib"] > MOST_MIB * sessions),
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
