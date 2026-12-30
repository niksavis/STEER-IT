import atexit
import os
import pwd
import sys
import tempfile
from pathlib import Path

STATE, RUNTIME = "XDG_STATE_HOME", "XDG_RUNTIME_DIR"
NAMES = ("steer-it", "steerly")
PROGRAMS = ("steer", "steer-it", "steerly")
TOUCHES = ("open", "os.chmod", "os.link", "os.listdir", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.scandir", "os.symlink", "os.truncate", "os.utime")
WHY = "a test uses the real {what} of the person: {path}. Give the test its own XDG_STATE_HOME and XDG_RUNTIME_DIR"
MARK = "steer_it_tests_keep_out"


class RealFolder(BaseException):
    pass


class Guard:
    def __init__(self) -> None:
        homes = {os.environ.get("HOME") or "", pwd.getpwuid(os.getuid()).pw_dir} - {""}
        states = {os.environ.get(STATE) or "", *(f"{home}/.local/state" for home in homes)} - {""}
        runtimes = {os.environ.get(RUNTIME) or "", f"/run/user/{os.getuid()}"} - {""}
        own = set() if os.environ.get(RUNTIME) else {f"{tempfile.gettempdir()}/steer-it-{os.getuid()}"}
        self.real = {root: "state folder" for root in _both(f"{base}/{name}" for base in states for name in NAMES)}
        self.real |= {root: "runtime folder" for root in _both([*(f"{base}/{name}" for base in runtimes for name in NAMES), *own])}
        self.touched: list[str] = []
        self.folder = tempfile.TemporaryDirectory(prefix="steer-it-tests-")
        for variable in (STATE, RUNTIME):
            place = Path(self.folder.name, variable[4:].lower())
            place.mkdir(mode=0o700)
            os.environ[variable] = str(place)

    def __call__(self, event: str, words: tuple) -> None:
        if event in TOUCHES:
            for word in words[: 1 if event == "open" else 2]:
                self._check(word)
        elif event == "socket.connect":
            self._check(words[1])
        elif event == "subprocess.Popen":
            self._child(words[1], words[3])

    def _child(self, command: object, variables: object) -> None:
        if not isinstance(command, (list, tuple)):
            return
        words = [os.fsdecode(word) for word in command if isinstance(word, (str, bytes, os.PathLike))]
        for flag, value in zip(words, words[1:], strict=False):
            if flag == "-S":
                self._check(value)
        if "steer_it" in words or words and Path(words[0]).name in PROGRAMS:
            given = {os.fsdecode(name): os.fsdecode(value) for name, value in (os.environ if variables is None else variables).items()}
            home = given.get("HOME") or pwd.getpwuid(os.getuid()).pw_dir
            self._check(f"{given.get(STATE) or f'{home}/.local/state'}/{NAMES[0]}")
            if given.get(RUNTIME):
                self._check(f"{given[RUNTIME]}/{NAMES[0]}")

    def _check(self, word: object) -> None:
        if not isinstance(word, (str, bytes, os.PathLike)):
            return
        try:
            path = os.path.abspath(os.fsdecode(word))
        except OSError:
            return
        for root, what in self.real.items():
            if path == root or path.startswith(f"{root}/"):
                self.touched.append(WHY.format(what=what, path=path))
                raise RealFolder(self.touched[-1])

    def fail(self) -> None:
        if self.touched:
            print(*dict.fromkeys(self.touched), sep="\n", file=sys.stderr, flush=True)
            sys.stdout.flush()
            self.folder.cleanup()
            os._exit(1)


def _both(paths) -> set[str]:
    return {found for path in paths for found in (os.path.abspath(path), os.path.realpath(path))}


def keep_out() -> None:
    if hasattr(sys, MARK):
        return
    guard = Guard()
    setattr(sys, MARK, guard)
    atexit.register(guard.fail)
    sys.addaudithook(guard)
