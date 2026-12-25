import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from steer_it import beside, claude, delivery, facts, own_delivery, own_text, resolver, seat
from steer_it.session import SourceError

RULES = "rules.md"
CADENCE = re.compile(r"^(?P<count>\d+)\s*(?P<unit>[mh])$")
FIELD = re.compile(r"^(?P<key>[a-z_]+):\s*(?P<value>.*?)\s*$", re.MULTILINE)
MARGIN = timedelta(minutes=15)
CADENCE_UNSET = timedelta(hours=2)
TICK = own_text.TICK
UNIT = "steer-it-overseer-wake"
ARM_SECONDS = 15
PASSED_ON = ("XDG_STATE_HOME", "XDG_RUNTIME_DIR", "HERDR_SOCKET_PATH")
NOT_IN_CODEX_OR_COPILOT = "The Overseer wake is private: it does not run in a Codex or Copilot session."


def sleep() -> int:
    try:
        print(_sleep(seat._now()))
    except (SourceError, OSError) as error:
        print(f"steer: Overseer refused: {error}", file=sys.stderr)
        return 1
    return 0


def wake(session: str) -> int:
    try:
        text, sent = _wake(session)
    except (SourceError, OSError) as error:
        text, sent = f"no wake sent: {error}", False
    print(text, file=sys.stdout if sent else sys.stderr)
    return 0 if sent else 1


def cadence(root: Path) -> timedelta:
    path = resolver.private_folder(root, resolver.OVERSEER) / RULES
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return CADENCE_UNSET
    except OSError:
        text = ""
    head = text.split("---", 2)[1] if text.startswith("---") and text.count("---") >= 2 else ""
    value = {found["key"]: found["value"].strip("\"'") for found in FIELD.finditer(head)}.get("cadence", "")
    found = CADENCE.match(value)
    if found is None or int(found["count"]) == 0:
        raise SourceError(f"{path} has no cadence in its front matter; add a line such as cadence: 2h")
    count = int(found["count"])
    return timedelta(hours=count) if found["unit"] == "h" else timedelta(minutes=count)


def wake_step(when: datetime, zone: tzinfo | None = None) -> str:
    local = when.astimezone(zone)
    cron = f"{local.minute} {local.hour} {local.day} {local.month} *"
    return f"Arm the wake now, in this turn: CronCreate with cron {cron!r} (local time {local:%H:%M %Z}), recurring false, prompt {TICK!r}"


def _sleep(now: datetime) -> str:
    if facts._codex_or_copilot():
        raise SourceError(NOT_IN_CODEX_OR_COPILOT)
    session = seat._session(None)
    if seat.read().get("session") != session:
        raise SourceError(f"session {seat._short(session)} holds no STEER-IT Overseer seat; sleep arms nothing")
    tick = cadence(resolver.workspace(Path.cwd()))
    seat._renew(session, now, tick + MARGIN)
    when = now + tick
    head = f"Overseer lease until {seat.read().get('lease_until')}\nWake at {when.isoformat(timespec='seconds')}\n"
    reason = _cannot_arm(session) or _arm(session, tick)
    if not reason:
        return f"{head}Wake armed: systemd user timer {UNIT} sends {TICK!r} to this session at the wake time; arm no other wake"
    return f"{head}Nothing armed: {reason}\n{wake_step(when)}"


def _cannot_arm(session: str) -> str:
    if beside.name():
        return "a second STEER-IT leaves the timer to the first one"
    hosted = own_delivery.hosts(session)
    if not hosted and not os.environ.get("HERDR_PANE_ID"):
        return "no STEER-IT tab and no Herdr pane shows this session"
    missing = [name for name in ("systemd-run", "systemctl", "steer-it", *(() if hosted else ("herdr",))) if shutil.which(name) is None]
    return f"{', '.join(missing)} is not on PATH" if missing else ""


def _arm(session: str, after: timedelta) -> str:
    _run(["systemctl", "--user", "stop", f"{UNIT}.timer"])
    passed = [f"--setenv={key}={os.environ[key]}" for key in ("PATH", *PASSED_ON) if os.environ.get(key)]
    done = _run([
        "systemd-run", "--user", "--collect", "--quiet", "--unit", UNIT,
        f"--on-active={int(after.total_seconds())}", "--timer-property=AccuracySec=1s", *passed,
        str(shutil.which("steer-it")), "overseer", "wake", "--session", session,
    ])
    if done.returncode == 0:
        return ""
    why = (done.stderr or done.stdout).strip().splitlines()
    return why[0] if why else f"systemd-run exited {done.returncode}"


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=ARM_SECONDS, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(argv, 1, "", f"{argv[0]} failed: {type(error).__name__}")


def _wake(session: str) -> tuple[str, bool]:
    current = seat.read()
    if current.get("session") != session:
        return f"no wake sent: Overseer {seat._short(session)} no longer holds the seat", False
    if not current.get("lease_until"):
        return "no wake sent: the seat was released", False
    names = [str(entry.get("name") or "") for entry in claude._entries() if entry.get("pid") and entry.get("sessionId") == session]
    if len(names) != 1 or not names[0]:
        return f"no wake sent: {len(names)} running Claude sessions with a name have the id of Overseer {seat._short(session)}", False
    try:
        pane = delivery.deliver(names[0], TICK, session)
    except delivery.Refused as error:
        return f"no wake sent: {error}", False
    except delivery.Unclear as error:
        return f"wake {delivery.NOT_KNOWN}: {error}", False
    return f"wake sent to {delivery.where(pane)}: {TICK!r}", True
