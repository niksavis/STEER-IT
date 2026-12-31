import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from steer_it import engine, lifecycle

QUICK = 1.0
PANE_ID = re.compile(r"%\d+")
HERE = "#{pane_tty} #{window_id} #{&&:#{window_zoomed_flag},#{!=:#{pane_active},1}}"
CLIENTS = "#{client_pid} #{client_control_mode} #{window_id} #{client_flags}"
SUSPENDED = "suspended"


def tmux_of(pid: int) -> tuple[str, str]:
    known: Mapping[str, str] = os.environ
    if pid != os.getpid():
        try:
            words = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            return "", ""
        known = {name: value for name, _, value in (os.fsdecode(word).partition("=") for word in words)}
    return known.get("TMUX", "").rsplit(",", 2)[0], known.get("TMUX_PANE", "")


def eyes(pid: int, asked: tuple[str, ...] = ()) -> frozenset[int]:
    try:
        return _eyes(pid, asked)
    except subprocess.TimeoutExpired:
        return frozenset()
    except (OSError, ValueError):
        return frozenset({pid})


def _eyes(pid: int, asked: tuple[str, ...]) -> frozenset[int]:
    around = (tmux_of(each) for each in (pid, *lifecycle.ancestors(pid)))
    socket, pane = next((found for found in around if found[0].startswith("/")), ("", ""))
    if not PANE_ID.fullmatch(pane) or socket in asked:
        return frozenset({pid})
    words = ["tmux", "-S", socket, "display-message", "-p", "-t", pane, HERE, ";", "list-clients", "-F", CLIENTS]
    said = subprocess.run(words, env=engine.bare_environment(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=QUICK, check=False)
    here, *clients = [line.split(" ") for line in said.stdout.splitlines()] or [[""]]
    if said.returncode != 0 or len(here) != 3 or here[0] != str(Path(f"/proc/{pid}/fd/0").readlink()):
        return frozenset({pid})
    shows = [int(client) for client, control, window, flags in clients if SUSPENDED not in flags.split(",") and (control == "1" or (window == here[1] and here[2] != "1"))]
    return frozenset[int]().union(*(eyes(client, (*asked, socket)) for client in shows))
