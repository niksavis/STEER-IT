import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from steer_it import consent, engine, resolver, tracker, verifier, watch
from steer_it.session import SourceError, state_folder

FILE = "workspace"
NONE_SAVED = "no workspace is known yet. Run steer once inside your workspace,\nor make one with: steer workspace init FOLDER"
GONE = "the saved workspace is gone. Run steer once inside your workspace"
HOST = "--host"
ENDED = "steer: the engine of steer --host ended, and with it every session in it. Run steer --host to start it again."
COCKPIT_STOPPED = "steer: the cockpit stopped, and the sessions in steer --host still run. Run steer --host to start the cockpit again."
FOR_AN_AGENT = "steer --host: an agent session gets its own cockpit, not the shared one."
INSTALL = "Install tmux {least} or later for steer --host: {found}."


def opens() -> bool:
    return len(sys.argv) == 1 and all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def hosts() -> bool:
    return sys.argv[1:] == [HOST] and all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def run(note: str = "") -> int:
    told = "\n".join(line for line in (note, _enter_workspace(), _start_server()) if line)
    if place := os.environ.get(engine.MARK):
        return _hosted(engine.TmuxEngine(Path(place).parent), told)
    return watch.run(told)


def host() -> int:
    if os.environ.get(engine.MARK):
        return run()
    if consent.by_an_agent():
        return run(FOR_AN_AGENT)
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if missing := _unfit(hosting):
            return run(missing)
        hosting.start(["env", *(word for name in tracker.AGENTS for word in ("-u", name)), f"{engine.MARK}={hosting.socket}", sys.executable, "-m", "steer_it"])
    except (engine.EngineError, OSError, subprocess.SubprocessError) as error:
        return run(f"steer --host: {error}")
    code = hosting.attach()
    if code != 0:
        return code
    if not hosting.running():
        print(ENDED, file=sys.stderr)
        return 1
    if not hosting.cockpit_alive():
        print(COCKPIT_STOPPED, *hosting.cockpit_tail(), sep="\n", file=sys.stderr)
        return 1
    return 0


def _unfit(hosting: engine.TmuxEngine) -> str:
    least = ".".join(map(str, engine.LEAST))
    if not shutil.which("tmux"):
        return INSTALL.format(least=least, found="tmux is not on PATH")
    found = hosting.version()
    if found is None or found < engine.LEAST:
        shown = f"tmux {'.'.join(map(str, found))} is on PATH" if found else "tmux -V names no version"
        return INSTALL.format(least=least, found=shown)
    return ""


def _hosted(hosting: engine.TmuxEngine, told: str) -> int:
    while (code := watch.run(told, hosting)) == 0:
        hosting.detach()
        told = ""
    return code


def _enter_workspace() -> str:
    try:
        here = Path.cwd()
    except OSError:
        os.chdir(Path.home())
        return _enter_saved()
    try:
        _save(resolver.workspace(here))
    except resolver.NoWorkspace:
        return _enter_saved()
    except (SourceError, OSError) as error:
        return str(error)
    return ""


def _enter_saved() -> str:
    try:
        saved = _saved()
    except OSError:
        return NONE_SAVED
    try:
        os.chdir(resolver.workspace(saved))
    except (resolver.NoWorkspace, OSError, ValueError):
        return GONE
    except SourceError as error:
        return str(error)
    return ""


def _saved() -> Path:
    place = state_folder() / FILE
    if not place.is_file():
        raise FileNotFoundError(FILE)
    return Path(os.fsdecode(place.read_bytes().removesuffix(b"\n")))


def _save(root: Path) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=folder, prefix=".workspace-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as part:
            part.write(os.fsencode(root) + b"\n")
        os.replace(name, folder / FILE)
    finally:
        Path(name).unlink(missing_ok=True)


def _start_server() -> str:
    if verifier._alive():
        return ""
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        verifier.start()
    return (said.getvalue().strip().splitlines() or [""])[-1]
