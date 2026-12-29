import json
import os
import subprocess
import sys
import tempfile
import time

import quiet_check

SECONDS = 180
SESSION = "overload-check"
BUSY = "while True: pass"


def steer(state: str, *words: str, event: dict[str, str] | None = None) -> str:
    environment = {**os.environ, "XDG_STATE_HOME": state}
    done = subprocess.run([sys.executable, "-B", "-m", "steer_it", *words], input=json.dumps(event or {}), capture_output=True, text=True, env=environment, timeout=60)
    print(f"steer {' '.join(words)}: exit {done.returncode}\n{done.stdout}{done.stderr}", flush=True)
    return done.stdout


def prompt(state: str) -> list[str]:
    said = steer(state, "hook", "--state", event={"hook_event_name": "UserPromptSubmit", "session_id": SESSION, "cwd": os.getcwd()})
    return [line for line in said.splitlines() if line.startswith("Computer: ") and "load " in line]


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("overload check: refused; it keeps every core busy for 3 minutes and runs only on GitHub", file=sys.stderr)
        return 2
    quiet = quiet_check.main()
    cores = os.cpu_count() or 1
    with tempfile.TemporaryDirectory() as state:
        steer(state, "hook", "--state", event={"hook_event_name": "SessionStart", "session_id": SESSION, "session_title": "Orchestrator", "source": "startup", "cwd": os.getcwd()})
        before = prompt(state)
        busy = [subprocess.Popen([sys.executable, "-c", BUSY]) for _ in range(2 * cores)]
        try:
            time.sleep(SECONDS)
            print(f"load {os.getloadavg()} on {cores} cores", flush=True)
            during = prompt(state)
            shown = [line for line in steer(state, "status").splitlines() if line.startswith("Computer: ") and "load " in line]
        finally:
            for each in busy:
                each.kill()
            for each in busy:
                each.wait()
    failed = [text for text, wrong in (
        ("a load line came before the load", before),
        ("no load line at the prompt during the load", not during),
        ("no load line in steer status during the load", not shown),
    ) if wrong]
    print("\n".join(failed) or "overload check: passed")
    return 1 if failed or quiet else 0


if __name__ == "__main__":
    sys.exit(main())
