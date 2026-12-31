import contextlib
import os
import pwd
import re
import shlex
import signal
import subprocess
import sys
import uuid
from pathlib import Path

USAGE, REFUSED, NOT_FOUND, SIGNALLED = 2, 125, 127, 128
DATA = "XDG_DATA_HOME"
NO_UPDATES = "DISABLE_UPDATES"
MARK, MARK_ID = "57ee1747-7e57-8", "STEER_TRIAL_ID"
KNOWN = ("--resume", "-r", "--continue", "-c", "--session-id", "--from-pr", "--teleport", "--cloud", "--version", "-v", "--help", "-h")
SHORT = re.compile(r"-[pcvh]*[A-Za-z]")
BACKGROUND = ("--bg", "--background")
NO_SESSION = ("accept-program", "agents", "attach", "auth", "auto-mode", "bridge", "daemon", "doctor", "gateway", "import", "install", "kill", "logs", "mcp", "plugin", "plugins", "purge", "remote", "respawn", "rm", "self-hosted-runner", "setup-token", "stop", "sync", "ultrareview", "update", "upgrade")
TWO_STEPS = f"""A background session takes no id at its start, so the cockpit would show the questions of this trial to the person. Make the session first and then put it into the background, in one script:
python3 scripts/claude_trial.py -- sh -c 'claude -p --session-id "${MARK_ID}" "Say ready." && claude --bg --resume "${MARK_ID}" "THE TASK"'"""


def other_data(env, home):
    named = env.get(DATA, "")
    own = home / ".local" / "share"
    direct = os.path.normpath(named) in (os.path.normpath(own), os.path.realpath(own)) and os.path.realpath(named) == os.path.realpath(own)
    return "" if not named or direct else named


def target(place):
    if not os.path.lexists(place):
        return "nothing"
    return os.path.realpath(place) + ("" if os.path.exists(place) else " (gone)")


def targets(env, home):
    folders = [str(home / ".local" / "bin"), *filter(None, env.get("PATH", "").split(os.pathsep))]
    return {place: target(place) for place in (os.path.join(folder, "claude") for folder in folders)}


@contextlib.contextmanager
def signals_kept():
    started, early = [], []

    def passes(number, _):
        if not started:
            early.append(number)
        elif number != signal.SIGINT:
            started[0].send_signal(number)

    def run(command, env):
        started.append(subprocess.Popen(command, env=env))
        for number in early:
            started[0].send_signal(number)
        code = started[0].wait()
        return code if code >= 0 else SIGNALLED - code

    old = {number: signal.signal(number, passes) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)}
    try:
        yield run
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)


def repair(place, old):
    if os.path.isabs(old) and os.path.exists(old) and os.path.realpath(old) == old:
        return f"If this change came from the trial, put the claude command back now, before you delete a folder of the trial:\nln -sfn {shlex.quote(old)} {shlex.quote(place)}"
    if os.path.exists(place):
        return f"The claude command of this computer now lies in {os.path.dirname(os.path.realpath(place))}. Do not delete that folder before Claude Code is installed again"
    return "The claude command does not start any more. Install Claude Code again"


def from_here(script, command):
    name, *words = command
    if not os.path.isfile(name):
        return ""
    here = os.path.join(".", os.path.normpath(name))
    runs = "python3" if name.endswith(".py") else "sh"
    direct = "" if os.path.dirname(name) else f"\nA program starts with ./ before its name:\n{shlex.join(['python3', script, '--', here, *words])}"
    return f"\nThis file exists, but it does not start by this name.{direct}\nA script starts with the program that runs it. When that is not {runs}, put its name in the place of {runs}:\n{shlex.join(['python3', script, '--', runs, here, *words])}"


def options(command):
    words = command[1 : command.index("--") if "--" in command else None]
    return {word.partition("=")[0] for word in words} | {f"-{letter}" for word in words if (short := SHORT.match(word)) for letter in short[0][1:]}


def makes_a_session(command):
    return os.path.basename(command[0]) == "claude" and not {*command[1:2]} & {*NO_SESSION} and not options(command) & {*KNOWN}


def main(argv, env, home):
    command = argv[2:]
    if argv[1:2] != ["--"] or not command:
        print("usage: python3 scripts/claude_trial.py -- COMMAND [ARGUMENT ...], a trial that starts the real Claude Code", file=sys.stderr)
        return USAGE
    if named := other_data(env, home):
        print(f"claude_trial: refused, nothing started: {DATA} is {named}. Claude Code would install itself there and move the claude command of this computer into it. Unset {DATA}, and do not set it inside the trial either", file=sys.stderr)
        return REFUSED
    marked = MARK + str(uuid.uuid4())[len(MARK) :]
    if makes_a_session(command):
        if options(command) & set(BACKGROUND):
            print(f"claude_trial: refused, nothing started. {TWO_STEPS}", file=sys.stderr)
            return REFUSED
        command = [command[0], "--session-id", marked, *command[1:]]
    before = targets(env, home)
    with signals_kept() as run:
        try:
            code = run(command, {**env, NO_UPDATES: "1", MARK_ID: marked})
        except OSError as error:
            print(f"claude_trial: cannot start {command[0]}: {error.strerror}{from_here(argv[0], command)}", file=sys.stderr)
            return NOT_FOUND
        after = targets(env, home)
        moved = [place for place in before if before[place] != after[place]]
        for place in moved:
            print(f"claude_trial: {place} changed during the trial\n  before: {before[place]}\n  after:  {after[place]}\n{repair(place, before[place])}\nThe trial itself ended with {code}", file=sys.stderr)
    return REFUSED if moved else code


if __name__ == "__main__":
    sys.exit(main(sys.argv, dict(os.environ), Path(pwd.getpwuid(os.getuid()).pw_dir)))
