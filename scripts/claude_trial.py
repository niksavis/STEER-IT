import contextlib
import os
import pwd
import shlex
import signal
import subprocess
import sys
from pathlib import Path

USAGE, REFUSED, NOT_FOUND, SIGNALLED = 2, 125, 127, 128
DATA = "XDG_DATA_HOME"
NO_UPDATES = "DISABLE_UPDATES"
OPENS = {".py": "python3", ".sh": "sh", ".bash": "bash", "": "sh"}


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
        return f"If the claude command now lies in a folder of the trial, put it back before you delete that folder:\nln -sfn {shlex.quote(old)} {shlex.quote(place)}"
    if os.path.exists(place):
        return f"The claude command of this computer now lies in {os.path.dirname(os.path.realpath(place))}. Do not delete that folder before Claude Code is installed again"
    return "The claude command does not start any more. Install Claude Code again"


def from_here(script, command):
    name = command[0]
    if os.path.isabs(name) or not os.path.isfile(name):
        return ""
    try:
        with open(name, "rb") as opened:
            first = opened.readline().decode(errors="replace")
    except OSError:
        return ""
    opens = first[2:].split() if first.startswith("#!") else [OPENS.get(os.path.splitext(name)[1], "PROGRAM")]
    known = "Start it with:" if opens != ["PROGRAM"] else "Start it with this command, and put the program that runs it in the place of PROGRAM:"
    return f"\nThis file is in the current folder. {known}\n" + shlex.join(["python3", script, "--", *opens, os.path.join(".", os.path.normpath(name)), *command[1:]])


def main(argv, env, home):
    command = argv[2:]
    if argv[1:2] != ["--"] or not command:
        print("usage: python3 scripts/claude_trial.py -- COMMAND [ARGUMENT ...], a trial that starts the real Claude Code", file=sys.stderr)
        return USAGE
    if named := other_data(env, home):
        print(f"claude_trial: refused, nothing started: {DATA} is {named}. Claude Code would install itself there and move the claude command of this computer into it. Unset {DATA}, and do not set it inside the trial either", file=sys.stderr)
        return REFUSED
    before = targets(env, home)
    with signals_kept() as run:
        try:
            code = run(command, {**env, NO_UPDATES: "1"})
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
