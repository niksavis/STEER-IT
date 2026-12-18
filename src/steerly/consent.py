import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path

NAME = "read_sessions"
KEY = "a"
TABLE = re.compile(r"\s*\[")
ANSWER = re.compile(rf"\s*{NAME}\s*=")
QUESTION = "Show what each agent is doing? STEER-IT reads the agents' session files on this machine; nothing leaves it. y yes  n no"
ON = "activity on: STEER-IT reads the agents' session files on this machine to show what each agent does. To stop it: steer activity off, or press a"
OFF = "activity off: STEER-IT reads no agent session file. To turn it on: steer activity on, or press a"
NOT_SAVED = "STEER-IT could not save the answer ({error}), so it reads no agent session file"


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "steerly" / "config.toml"


def choice() -> bool | None:
    try:
        found = tomllib.loads(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False
    if NAME not in found:
        return None
    return found[NAME] is True


def read_sessions() -> bool:
    return choice() is True


def save(value: bool) -> None:
    path = config_path()
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        lines = []
    top = next((at for at, line in enumerate(lines) if TABLE.match(line)), len(lines))
    if top and not lines[top - 1].endswith("\n"):
        lines[top - 1] += "\n"
    answer = f"{NAME} = {'true' if value else 'false'}\n"
    found = next((at for at in range(top) if ANSWER.match(lines[at])), None)
    if found is None:
        lines.insert(top, answer)
    else:
        lines[found] = answer
    text = "".join(lines)
    try:
        if tomllib.loads(text).get(NAME) is not value:
            raise ValueError
    except ValueError:
        raise ValueError(f"{path} is not valid TOML. Correct it, then try again") from None
    _write(path, text)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def toggle() -> str:
    return _saved(not read_sessions())


def key() -> tuple[str, str]:
    return KEY, "activity off" if read_sessions() else "activity on"


def _saved(value: bool) -> str:
    try:
        save(value)
    except (OSError, ValueError) as error:
        return NOT_SAVED.format(error=error)
    return ON if value else OFF


def run(state: str) -> int:
    try:
        save(state == "on")
    except (OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    print(ON if state == "on" else OFF)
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
        if pressed not in ("y", "n") or not self.open():
            return None
        self.answered = True
        return _saved(pressed == "y")
