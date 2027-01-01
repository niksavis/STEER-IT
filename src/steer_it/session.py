import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from steer_it import beside, migration, own_scope
from steer_it.transcript import Answer

TOOL_SECONDS = 20
TOOLS = {"claude": "Claude Code", "codex": "Codex", "copilot": "Copilot"}
PROMPT_BYTES = 120_000
SIZE = re.compile(r"(?P<count>[0-9]{1,8})(?P<unit>[kKmM]?)")
UNITS = {"": 1, "k": 1_000, "m": 1_000_000}
SMALLEST = 100_000
LARGEST = 10_000_000
NAME = re.compile(r"[A-Za-z0-9][\w.-]{0,63}", re.ASCII)
PROGRAMS = ("steer", "steer-it", migration.LEGACY)
PROCESSES = Path("/proc")
TERMINALS = ("/dev/pts/", "/dev/tty")
TRIAL = re.compile(r"57ee1747-7e57-8[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
LONGEST_PLACE = 24
IN_TMUX = "STEER-IT cannot open it. It runs in "
IN_TERMINAL = f"{IN_TMUX}the terminal "
NO_TERMINAL = "STEER-IT cannot open it and cannot name its terminal."
SHORTER = {IN_TERMINAL: "cannot open it: terminal ", IN_TMUX: "cannot open it: ", NO_TERMINAL: "cannot open it, terminal not known"}
NAMES = PROGRAMS
DID_NOT_START = "did not start"
NOT_ON_PATH = " is not on PATH"
COULD_NOT_START = " could not start"


FULL_ACCESS = "full-access"
LOOK = "steer needs --json"


class SourceError(Exception):
    reason = "not-possible"
    next_step = ""

    def __init__(self, *text: object, next_step: str = "") -> None:
        super().__init__(*text)
        if next_step:
            self.next_step = next_step

    def __str__(self) -> str:
        return "".join(letter if letter.isprintable() or letter in "\n\t" else "?" for letter in super().__str__())


class OnlyPerson(SourceError):
    reason = "only-a-person"
    next_step = "only a person"


class WrongUse(SourceError):
    reason = "wrong-use"


def visible(text: str) -> str:
    return text if text.isprintable() else "".join(character if character.isprintable() else " " for character in text)


class Kind(Enum):
    WINDOW = "window"
    BACKGROUND = "background"
    STARTED = "started by another session"
    RUN = "one run of a program"
    UNKNOWN = "unknown"


class Group(Enum):
    WAITING = "ASKS YOU"
    UNKNOWN = "WORKS, OR WAITS FOR YOU: the tool does not say which"
    WORKING = "WORKS"
    IDLE = "IDLE: the last line of its last message"
    STOPPED = "NO LONGER RUNS: age since its start, and how to open or remove it"


@dataclass(frozen=True)
class Call:
    text: str
    at: float | None
    took: float | None = None


@dataclass(frozen=True)
class Latest:
    said: tuple[str, ...] = ()
    said_at: float | None = None
    calls: tuple[Call, ...] = ()


@dataclass(frozen=True)
class Prompt:
    words: tuple[str, ...] = field(repr=False)
    options: tuple[tuple[str, ...], ...] = field(repr=False)
    certain: bool


@dataclass(frozen=True)
class Session:
    group: Group
    tool: str
    name: str
    folder: str
    text: str
    since: float | None
    asked: str = ""
    id: str = ""
    place: str = ""
    tab: str = ""
    tab_name: str = ""
    pid: int | None = None
    resume_with: str = ""
    attach_id: str = ""
    kind: Kind = Kind.UNKNOWN
    parent: str = ""
    pane: str = ""
    pane_tab: str = ""
    action: str = ""
    fault: str = ""
    acted: float | None = None
    active: float | None = None
    open_call: str = field(default="", repr=False)
    question: str = field(default="", repr=False)
    answer: Answer | None = field(default=None, repr=False)
    question_at: float | None = None
    question_read: bool = False
    wait_began_unseen: bool = False
    latest: Latest | None = field(default=None, repr=False)
    name_of_tab_only: bool = field(default=False, repr=False)
    prompt: Prompt | None = field(default=None, repr=False)


QUIET_AFTER = 1800


def quiet(session: Session, now: float) -> float | None:
    if session.group is not Group.WORKING or session.active is None:
        return None
    still = now - max(session.active, session.since or 0)
    return still if still >= QUIET_AFTER else None


def on_terminal(pid: int | None) -> bool:
    if pid is None:
        return False
    try:
        return str((PROCESSES / str(pid) / "fd" / "0").readlink()).startswith(TERMINALS)
    except OSError:
        return False


def installed_program(path: str | None = None) -> str | None:
    return next((name for name in PROGRAMS if shutil.which(name, path=path) is not None), None)


def own_program() -> str:
    typed = Path(sys.argv[0]).name
    return typed if typed in NAMES else installed_program() or "steer-it"


def environment() -> dict[str, str] | None:
    return beside.without(state_folder() / beside.PROGRAM) if beside.name() else None


def missing(program: str, error: OSError) -> bool:
    return isinstance(error, FileNotFoundError) or shutil.which(program, mode=os.F_OK, path=(environment() or os.environ).get("PATH")) is None


def not_started(program: str, error: OSError, absent: str) -> str:
    return absent if missing(program, error) else f"{program}{COULD_NOT_START}: {error.strerror or type(error).__name__}."


IN_THE_BACKGROUND = ("claude", "--bg")


def run_tool(*command: str, folder: str | None = None) -> None:
    there = shutil.which(command[0], path=(environment() or os.environ).get("PATH")) is not None
    words = own_scope.start([*command]) if there and command[:2] == IN_THE_BACKGROUND else command
    try:
        result = subprocess.run(words, capture_output=True, text=True, timeout=TOOL_SECONDS, stdin=subprocess.DEVNULL, cwd=folder, env=environment())
    except OSError as error:
        raise SourceError(not_started(command[0], error, f"{command[0]} is not on PATH. Install it or add it to PATH.")) from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"{command[0]} {command[1]} gave no answer in {TOOL_SECONDS} seconds.") from None
    if result.returncode != 0:
        raise SourceError((result.stderr or result.stdout).strip() or f"{command[0]} {command[1]} failed.")


STATE_VARIABLES = ("XDG_STATE_HOME", "BASICLY_TRACKER_STATE")
VAULT = ".basicly-tracker.toml"
REDIRECT = Path(".basicly") / "ledger" / "redirect"
TEMPORARY = "/tmp"
TEMPORARY_ON_DISK = "/var/tmp"
TRACKER_SESSION = ("BASICLY_TRACKER_SESSION", "ORCH_SESSION_ID")


def run_as_itself(program: str, *arguments: str) -> None:
    for variable in TRACKER_SESSION:
        os.environ.pop(variable, None)
    os.execvp(program, [program, *arguments])


EVENTS = "events.jsonl"
ROLES = Path(__file__).parent / "roles"


def process_folder(pid: int) -> str:
    try:
        return os.readlink(PROCESSES / str(pid) / "cwd")
    except OSError:
        return ""


def _variable(pid: int | None, name: str) -> str:
    if pid is None:
        return ""
    try:
        variables = (PROCESSES / str(pid) / "environ").read_bytes().split(b"\0")
    except OSError:
        return ""
    start = os.fsencode(f"{name}=")
    return os.fsdecode(next((line.removeprefix(start) for line in variables if line.startswith(start)), b""))


def _runtime_of(pid: int | None) -> str:
    return _variable(pid, "XDG_RUNTIME_DIR")


def is_trial(session: Session) -> bool:
    return session.tool == "claude" and TRIAL.fullmatch(session.id) is not None


def terminal_of(pid: int | None) -> str:
    if pid is None:
        return ""
    if server := _variable(pid, "TMUX").partition(",")[0]:
        name, pane = (visible(text)[:LONGEST_PLACE] for text in (os.path.basename(server), _variable(pid, "TMUX_PANE")))
        return f"tmux {name}, pane {pane}" if pane else f"tmux {name}"
    try:
        device = os.readlink(PROCESSES / str(pid) / "fd" / "0")
    except OSError:
        return ""
    return visible(device.removeprefix("/dev/"))[:LONGEST_PLACE] if device.startswith(TERMINALS) else ""


def not_opened(session: Session) -> str:
    place = terminal_of(session.pid)
    if not place:
        return NO_TERMINAL
    return f"{IN_TMUX}{place}." if place.startswith("tmux ") else f"{IN_TERMINAL}{place}."


def shorter(text: str) -> str:
    return next((short + text.removeprefix(whole).removesuffix(".") for whole, short in SHORTER.items() if text.startswith(whole)), text)


def lives_elsewhere(pid: int | None) -> bool:
    ours = os.environ.get("XDG_RUNTIME_DIR")
    theirs = _runtime_of(pid) if ours else ""
    return bool(ours and theirs) and os.path.realpath(theirs) != os.path.realpath(ours)


def in_a_trial(pid: int | None) -> bool:
    theirs = _runtime_of(pid)
    if not theirs.startswith("/"):
        return False
    try:
        ours = tempfile.gettempdir()
    except OSError:
        ours = TEMPORARY
    real = os.path.realpath(theirs) + os.sep
    places = {os.path.realpath(place) for place in (ours, TEMPORARY, TEMPORARY_ON_DISK)} - {os.sep}
    return any(real.startswith(place + os.sep) for place in places)


def state_folder() -> Path:
    return beside.own(migration.data_folder(Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")))


def check_state_folder() -> None:
    place = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    try:
        place = state_folder()
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=place) as probe:
            probe.write(b"x")
    except OSError as error:
        blocked = isinstance(error, (FileExistsError, NotADirectoryError))
        reason = "a file or a broken link stands in its way" if blocked else error.strerror or type(error).__name__
        raise SourceError(f"STEER-IT cannot write in its state folder {place}: {reason}. {'Move it away' if blocked else 'Make the folder writable or free some space'}, or name another place in XDG_STATE_HOME") from None


def ledger_write(root: Path) -> None:
    variable = next((name for name in STATE_VARIABLES if (given := os.environ.get(name)) and _temporary(Path(given))), None)
    if variable and _real(root):
        raise SourceError(
            f"STEER-IT does not write to the ledger of {root.resolve().name}: {variable} names a temporary folder, but the ledger is a real one, so the tracker would share the text. "
            f"Unset {variable}, or try it in a scratch workspace made with steer workspace init"
        )


def _real(root: Path) -> bool:
    if not _temporary(root):
        return True
    for place in (root.resolve(), *root.resolve().parents):
        if (place / VAULT).exists():
            return True
        if target := _redirect(place):
            return not _temporary(target) or (target / VAULT).exists()
        if (place / ".git").exists():
            break
    return False


def _redirect(root: Path) -> Path | None:
    try:
        named = (root / REDIRECT).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return root / named if named else None


def _temporary(path: Path) -> bool:
    return any(path.resolve().is_relative_to(Path(place).resolve()) for place in (tempfile.gettempdir(), TEMPORARY))


def private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def tokens(size: str) -> int:
    found = SIZE.fullmatch(size)
    count = int(found["count"]) * UNITS[found["unit"].lower()] if found else 0
    if not SMALLEST <= count <= LARGEST:
        raise WrongUse(f"{size!r} is no size for --autocompact. Use a number of tokens from 100k to 10M, such as 200k")
    return count


def prompt_text(prompt: str) -> str:
    try:
        with Path(prompt).open("rb") as file:
            data = file.read(PROMPT_BYTES + 1)
        if len(data) > PROMPT_BYTES:
            raise WrongUse(f"the prompt file {prompt} has more than {PROMPT_BYTES} bytes. Name a longer file in a short prompt.")
        text = data.decode()
    except (OSError, ValueError):
        raise WrongUse(f"cannot read the prompt file {prompt} as text.") from None
    if not text.strip() or "\0" in text:
        raise WrongUse(f"the prompt file {prompt} is empty or not a text file.")
    return text


def checked_name(text: str) -> str:
    if not NAME.fullmatch(text):
        raise SourceError("use at most 64 letters, digits, dots, hyphens and underscores; start with a letter or digit")
    return text


def newest_first(sessions: list[Session]) -> list[Session]:
    return sorted(sessions, key=lambda session: session.since or 0, reverse=True)
