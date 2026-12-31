import shutil
import subprocess
import time

SCOPE = ("systemd-run", "--user", "--scope", "--quiet", "--collect", "--expand-environment=no", "-p", "OOMPolicy=continue", "--")
ADDS = "INVOCATION_ID"
SECONDS = 2
AGAIN = 60
SHELL = "bash"
CGROUP = "/proc/self/cgroup"
LOGOUT = "a logout could end each scope, because systemd did not say that lingering is on for this user"
APART = "note: each tab and each background session starts in its own systemd scope, so a process that takes too much memory ends alone."
TOGETHER = (
    "note: tabs and background sessions start without a systemd scope of their own, because this check failed: {why}. "
    "When one process takes too much memory, the system can end other sessions with it. This needs bash and systemd 254 or later with a user session."
)
CHECKED: list[tuple[float, str]] = []


def _outlives_a_logout() -> str:
    inside = f'[[ "$(<{CGROUP})" == *"/user@$UID.service/"* ]]'
    lingers = f'[[ "$(timeout {SECONDS} loginctl show-user "$UID" -P Linger </dev/null 2>/dev/null)" == yes ]]'
    return f"{{ {inside} || {lingers}; }}"


def _shell(text: str, *words: str) -> list[str]:
    return [shutil.which(SHELL) or SHELL, "-p", "-c", text, "steer", *words]


def _check() -> str:
    for program in (SCOPE[0], SHELL):
        if shutil.which(program) is None:
            return f"{program} is not on PATH"
    words = _shell(f"{_outlives_a_logout()} || {{ echo '{LOGOUT}' >&2; exit 1; }}; exec {' '.join(SCOPE)} true")
    try:
        done = subprocess.run(words, capture_output=True, text=True, errors="replace", timeout=SECONDS, stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return f"{SCOPE[0]} gave no answer in {SECONDS} seconds"
    except OSError as error:
        return f"{SHELL} did not start ({type(error).__name__})"
    said = " ".join("".join(letter if letter.isprintable() else " " for letter in done.stderr).split())
    return "" if done.returncode == 0 else said[:200].rstrip(".") or f"{SCOPE[0]} exited {done.returncode}"


def why_not() -> str:
    if CHECKED:
        [(when, why)] = CHECKED
        if not why or time.monotonic() - when < AGAIN:
            return why
    why = _check()
    CHECKED[:] = [(time.monotonic(), why)]
    return why


def start(argv: list[str]) -> list[str]:
    if why_not():
        return argv
    scope = " ".join(SCOPE)
    works = f"{_outlives_a_logout()} && timeout --foreground {SECONDS} {scope} true </dev/null >/dev/null 2>&1"
    return _shell(f'if {works}; then exec {scope} env -u {ADDS} "$@"; fi; exec "$@"', *argv)


def told() -> list[str]:
    why = why_not()
    return [TOGETHER.format(why=why)] if why else [APART]
