import json
import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path

from steer_it import migration, tracker
from steer_it.session import state_folder

NAME = "read_sessions"
KEY = "a"
NO = "n"
TABLE = re.compile(r"\s*\[")
QUESTION = "Show what each agent is doing? STEER-IT reads the agents' session files on this machine, also the last answer, the last calls and a command that waits for you; nothing leaves it.  [a] yes  [n] no"
ON = "activity on: STEER-IT reads the agents' session files on this machine to show what each agent does, answered and asks you, with its last calls and the command that waits. To stop it: steer activity off, or press a"
OFF = "activity off: STEER-IT reads no agent session file. To turn it on: steer activity on, or press a"
NOT_SAVED = "STEER-IT could not save the answer in {path} ({error}). It reads no agent session file until the file is fixed. To fix it, make the file and its folder writable, or write the line read_sessions = {value} in the file by hand"
NOT_STOPPED = (
    "STEER-IT could not save the off in {path} ({error}), and it could not write {marker} ({marked}). "
    "The reads could not be stopped: the STEER-IT hook and other windows still read the agents' session files. This window reads none until it ends. "
    "To fix it, make {path} writable, or write the line read_sessions = false in it by hand"
)
MARKER = "read-sessions-off"
KEPT_OFF: set[str] = set()


def config_path() -> Path:
    return migration.config_folder() / "config.toml"


def choice() -> bool | None:
    try:
        answer = found(NAME)
    except (OSError, ValueError):
        return False
    return None if answer is None else answer is True


def found(name: str) -> object:
    try:
        return tomllib.loads(config_path().read_text(encoding="utf-8")).get(name)
    except FileNotFoundError:
        return None


def marker() -> Path:
    return state_folder() / MARKER


def read_sessions() -> bool:
    return choice() is True and str(config_path()) not in KEPT_OFF and not marker().exists()


def save(value: bool) -> None:
    put(NAME, value)


def put(name: str, value: bool | str) -> None:
    path = config_path()
    target = path.resolve() if path.is_symlink() else path
    if path.is_symlink() and not target.exists():
        raise ValueError(f"{path} is a link to {target}, which does not exist. Create that file, or replace the link with a file, then try again")
    try:
        lines = target.read_bytes().decode("utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        lines = []
    except ValueError:
        raise ValueError(f"{path} is not UTF-8 text. Correct it, then try again") from None
    end = "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"
    top = next((at for at, line in enumerate(lines) if TABLE.match(line)), len(lines))
    if top and not lines[top - 1].endswith("\n"):
        lines[top - 1] += end
    answer = f"{name} = {json.dumps(value)}{end}"
    held = re.compile(rf"""\s*(?:{name}|"{name}"|'{name}')\s*=""")
    place = next((at for at in range(top) if held.match(lines[at])), None)
    if place is None:
        lines.insert(top, answer)
    else:
        lines[place] = answer
    text = "".join(lines)
    try:
        kept = tomllib.loads(text).get(name)
        if type(kept) is not type(value) or kept != value:
            raise ValueError
    except ValueError:
        raise ValueError(f"{path} is not valid TOML. Correct it, then try again") from None
    _write(target, text)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def by_an_agent() -> bool:
    return any(variable in os.environ for variable in tracker.AGENTS)


def toggle() -> str:
    if not read_sessions() and by_an_agent():
        return "activity stays off: an agent session started this cockpit, and only a person can turn it on. Run in your own terminal: steer activity on"
    return _saved(not read_sessions())


def off() -> str:
    return _saved(False)


def key() -> tuple[str, str]:
    return KEY, "activity off" if read_sessions() else "activity on"


def _saved(value: bool) -> str:
    place = str(config_path())
    try:
        save(value)
    except (OSError, ValueError) as error:
        KEPT_OFF.add(place)
        if value:
            return NOT_SAVED.format(path=place, error=error, value="true")
        try:
            _mark()
        except OSError as marked:
            return NOT_STOPPED.format(path=place, error=error, marker=marker(), marked=marked)
        return NOT_SAVED.format(path=place, error=error, value="false")
    KEPT_OFF.discard(place)
    try:
        marker().unlink(missing_ok=True)
    except OSError as error:
        return f"STEER-IT saved the answer, but it could not remove {marker()} ({error}), so it still reads no agent session file. Delete that file to turn the reads on"
    return ON if value else OFF


def _mark() -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(folder / MARKER, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))


def run(state: str) -> int:
    if state == "on" and (not sys.stdin.isatty() or by_an_agent()):
        print("steer: only a person in a terminal can turn this on. Run it there yourself: steer activity on, or press a in your cockpit", file=sys.stderr)
        return 1
    told = _saved(state == "on")
    if told not in (ON, OFF):
        print(f"steer: {told}", file=sys.stderr)
        return 1
    print(told)
    return 0


class Asking:
    def __init__(self, terminal: bool) -> None:
        self.terminal = terminal
        self.answered = False

    def open(self) -> bool:
        return self.terminal and not self.answered and choice() is None

    def line(self) -> str:
        return QUESTION if self.open() else ""

    def press(self, pressed: str) -> str | None:
        if pressed != NO or not self.open():
            return None
        self.answered = True
        return _saved(False)
