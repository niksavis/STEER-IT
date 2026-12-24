import contextlib
import json
import os
import pty
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DETACH = """import contextlib, fcntl, os, sys, termios, time
parent = os.getpid()
if os.fork():
    os._exit(0)
os.setsid()
if os.isatty(0):
    with contextlib.suppress(OSError):
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
while os.getppid() == parent:
    time.sleep(0.01)
if place := os.environ.pop("DETACHED", ""):
    with open(place, "w") as out:
        out.write(str(os.getpid()))
os.execv(sys.argv[1], sys.argv[1:])
"""
RUN = """import json, os, subprocess, sys
place, *words = sys.argv[1:]
done = subprocess.run(words, capture_output=True, text=True)
with open(place + ".part", "w") as out:
    json.dump([done.returncode, done.stdout, done.stderr], out)
os.replace(place + ".part", place)
"""


def detached(*words, cwd, env, stdin=subprocess.DEVNULL, limit=30):
    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder) / "result"
        subprocess.run([sys.executable, "-c", DETACH, sys.executable, "-c", RUN, str(place), *words], stdin=stdin, cwd=cwd, env=env, check=True)
        until = time.monotonic() + limit
        while not place.exists():
            if time.monotonic() > until:
                raise TimeoutError(f"no result of {words}")
            time.sleep(0.02)
        return subprocess.CompletedProcess(words, *json.loads(place.read_text()))


@contextlib.contextmanager
def terminal():
    reader, writer = pty.openpty()
    try:
        yield writer
    finally:
        os.close(reader)
        os.close(writer)


def in_a_terminal(*words, cwd, env):
    with terminal() as stdin:
        return detached(*words, cwd=cwd, env=env, stdin=stdin)


class InATerminal:
    def __init__(self, *words, cwd, env):
        self.done = in_a_terminal(*words, cwd=cwd, env=env)
        self.returncode = self.done.returncode

    def communicate(self, timeout=None):
        return self.done.stdout, self.done.stderr
