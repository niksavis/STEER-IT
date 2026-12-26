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


def other_data(env, home):
    named = env.get(DATA, "")
    own = home / ".local" / "share"
    return named if named and (not os.path.isabs(named) or os.path.realpath(named) != os.path.realpath(own)) else ""


def target(place):
    if not os.path.lexists(place):
        return "nothing"
    return os.path.realpath(place) + ("" if os.path.exists(place) else " (gone)")


def targets(env, home):
    folders = [str(home / ".local" / "bin"), *filter(None, env.get("PATH", "").split(os.pathsep))]
    return {place: target(place) for place in (os.path.join(folder, "claude") for folder in folders)}


def run(command, env):
    started = []

    def passes(number, _):
        if number != signal.SIGINT:
            for trial in started:
                trial.send_signal(number)

    old = {number: signal.signal(number, passes) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        started.append(subprocess.Popen(command, env=env))
        code = started[0].wait()
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)
    return code if code >= 0 else SIGNALLED - code


def repair(place, old):
    if os.path.isabs(old) and os.path.exists(old) and old != place:
        return f"If the claude command now lies in a folder of the trial, put it back before you delete that folder: ln -sfn {shlex.quote(old)} {shlex.quote(place)}"
    return "If the claude command does not start any more, install Claude Code again"


def main(argv, env, home):
    command = argv[2:]
    if argv[1:2] != ["--"] or not command:
        print("usage: python3 scripts/claude_trial.py -- COMMAND [ARGUMENT ...], a trial that starts the real Claude Code", file=sys.stderr)
        return USAGE
    if named := other_data(env, home):
        print(f"claude_trial: refused, nothing started: {DATA} is {named}. Claude Code would install itself there and move the claude command of this computer into it. Unset {DATA}, and do not set it inside the trial either", file=sys.stderr)
        return REFUSED
    before = targets(env, home)
    try:
        code = run(command, {**env, NO_UPDATES: "1"})
    except OSError as error:
        print(f"claude_trial: cannot start {command[0]}: {error.strerror}", file=sys.stderr)
        return NOT_FOUND
    after = targets(env, home)
    moved = [place for place in before if before[place] != after[place]]
    for place in moved:
        print(f"claude_trial: {place} changed during the trial\n  before: {before[place]}\n  after:  {after[place]}\n{repair(place, before[place])}. The trial itself ended with {code}", file=sys.stderr)
    return REFUSED if moved else code


if __name__ == "__main__":
    sys.exit(main(sys.argv, dict(os.environ), Path(pwd.getpwuid(os.getuid()).pw_dir)))
