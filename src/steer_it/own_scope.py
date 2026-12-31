import functools
import shutil
import subprocess

SCOPE = ("systemd-run", "--user", "--scope", "--quiet", "--collect", "--expand-environment=no", "-p", "OOMPolicy=continue", "--")
ADDS = "INVOCATION_ID"
SECONDS = 2
IN_A_TAB = (
    f'if timeout --foreground {SECONDS} {" ".join(SCOPE)} true </dev/null >/dev/null 2>&1; '
    f'then exec {" ".join(SCOPE)} env -u {ADDS} "$@"; fi; exec "$@"'
)
APART = "note: each tab and each background session starts in its own systemd scope, so a process that takes too much memory ends alone."
TOGETHER = (
    "note: tabs and background sessions start without a systemd scope of their own, because this check failed: {why}. "
    "When one process takes too much memory, the system can end other sessions with it. This needs systemd 254 or later with a user session."
)


@functools.cache
def why_not() -> str:
    if shutil.which(SCOPE[0]) is None:
        return f"{SCOPE[0]} is not on PATH"
    try:
        done = subprocess.run([*SCOPE, "true"], capture_output=True, text=True, errors="replace", timeout=SECONDS, stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return f"{SCOPE[0]} gave no answer in {SECONDS} seconds"
    except OSError as error:
        return f"{SCOPE[0]} did not start ({type(error).__name__})"
    said = " ".join("".join(letter if letter.isprintable() else " " for letter in done.stderr).split())
    return "" if done.returncode == 0 else said[:200].rstrip(".") or f"{SCOPE[0]} exited {done.returncode}"


def tab(argv: list[str]) -> list[str]:
    return argv if why_not() else ["sh", "-c", IN_A_TAB, "steer", *argv]


def tool(argv: list[str], path: str | None = None) -> list[str]:
    return argv if shutil.which(argv[0], path=path) is None or why_not() else [*SCOPE, "env", "-u", ADDS, *argv]


def told() -> list[str]:
    why = why_not()
    return [TOGETHER.format(why=why)] if why else [APART]
