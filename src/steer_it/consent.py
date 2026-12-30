import json
import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path

from steer_it import json_answer, migration, tracker
from steer_it.session import OnlyPerson, SourceError, state_folder

NAME, MORE = "read_sessions", "read_answers"
KEY = "a"
NO = "n"
TABLE = re.compile(r"\s*\[")
QUESTION = "Show what each agent is doing? STEER-IT reads the agents' session files on this machine, also the last answer, the last calls and a command or question that waits for you. It hides the passwords and tokens that it recognizes, saves none of these texts, and nothing leaves this machine. Its prompt log keeps commands that ask for permission, whatever you answer here.  [a] yes  [n] no"
QUESTION_MORE = "Show more of each Claude Code session? STEER-IT then also reads its last answer, its last calls and the command or question that waits for you. It hides the passwords and tokens that it recognizes, saves none of these texts, and nothing leaves this machine. Its prompt log keeps commands that ask for permission, whatever you answer here.  [a] yes  [n] no, only what it reads now"
ON = "activity on: STEER-IT reads the agents' session files on this machine to show what each agent does. To stop it: steer activity off, or press a"
ON_ALL = "activity on: STEER-IT reads the agents' session files on this machine to show what each agent does, answered and asks you, with its last calls and the command that waits. To stop it: steer activity off, or press a. To show only what each agent does: steer activity on"
ONLY_ON = "STEER-IT reads only what each agent does, as before. To show also its last answer, its last calls and the command that waits: steer activity all"
NOT_KEPT = "STEER-IT could not save the answer in {path} ({error}). It reads no last answer, no last calls and no waiting command until the file is fixed. To fix it, make the file and its folder writable"
ANSWERED = "This question has its answer already, from another window"
OFF = "activity off: STEER-IT reads no agent session file. To turn it on: steer activity on, or press a"
NOT_SAVED = "STEER-IT could not save the answer in {path} ({error}). It reads no agent session file until the file is fixed. To fix it, make the file and its folder writable, or write the line read_sessions = {value} in the file by hand"
NOT_STOPPED = (
    "STEER-IT could not save the off in {path} ({error}), and it could not write {marker} ({marked}). "
    "The reads could not be stopped: the STEER-IT hook and other windows still read the agents' session files. This window reads none until it ends. "
    "To fix it, make {path} writable, or write the line read_sessions = false in it by hand"
)
STAYS_OFF = "activity stays off: an agent session started this cockpit, and only a person can turn it on. Run in your own terminal: steer activity on"
STAYS = "Nothing changed: an agent session started this cockpit, and only a person can allow more. Run in your own terminal: steer activity all"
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


def read_answers() -> bool:
    return read_sessions() and _more() is True


def _more() -> bool | None:
    try:
        answer = found(MORE)
    except (OSError, ValueError):
        return False
    return None if answer is None else answer is True


def _put_more(value: bool) -> str:
    try:
        put(MORE, value)
    except (OSError, ValueError) as error:
        return NOT_KEPT.format(path=config_path(), error=error)
    return ""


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
        return STAYS_OFF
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
    return (ON_ALL if read_answers() else ON) if value else OFF


def _mark() -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(folder / MARKER, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))


def run(state: str) -> int:
    if state != "off" and (not sys.stdin.isatty() or by_an_agent()):
        return json_answer.tell(OnlyPerson("only a person in a terminal can turn this on. Run it there yourself: steer activity on, or press a in your cockpit"))
    unkept = _put_more(state == "all") if state == "all" or (state == "on" and _more()) else ""
    told = unkept or _saved(state != "off")
    if told not in (ON, ON_ALL, OFF):
        return json_answer.tell(SourceError(told))
    print(told)
    return 0


class Asking:
    def __init__(self, terminal: bool) -> None:
        self.terminal = terminal
        self.answered = False

    def open(self) -> bool:
        return self.terminal and not self.answered and (choice() is None or (read_sessions() and _more() is None))

    def line(self) -> str:
        return "" if not self.open() else QUESTION if choice() is None else QUESTION_MORE

    def yes(self) -> str:
        if not self.open():
            return ANSWERED
        first = choice() is None
        if by_an_agent():
            return STAYS_OFF if first else STAYS
        if first and (told := _saved(True)) and not read_sessions():
            return told
        return _put_more(True) or ON_ALL

    def press(self, pressed: str) -> str | None:
        if pressed != NO or not self.open():
            return None
        self.answered = True
        return _saved(False) if choice() is None else _put_more(False) or ONLY_ON
