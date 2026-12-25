import contextlib
import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NoReturn

from steer_it import beside, beside_build, consent, engine, kept_tabs, lifecycle, privacy, resolver, tracker, verifier, version, watch
from steer_it.session import SourceError, state_folder

FILE = "workspace"
NONE_SAVED = "no workspace is known yet. Run steer once inside your workspace,\nor make one with: steer setup FOLDER"
GONE = "the saved workspace is gone. Run steer once inside your workspace"
HOST, PLAIN = "--host", "--plain"
ENDED = "steer: the engine of {command} ended. Run {command} to start it again."
TABS_RETURN = "Its tabs open again then: {names}."
CRASHED = "steer: the cockpit stopped with an error while no terminal showed it. The sessions in it still run. Its last lines:"
START_AGAIN = "Press Enter to start the cockpit again, or Ctrl+C to leave. "
COCKPIT_STOPPED = "steer: the cockpit stopped, and the sessions in {command} still run. Run {command} to start the cockpit again."
FOR_AN_AGENT = "steer --host: an agent session gets its own cockpit, not the shared one."
INSTALL = "Install tmux {least} or later for {needs_it}: {found}."
HOSTED = "steer"
IN_A_TAB = "steer: this terminal is a tab of STEER-IT already. F12 changes between it and the cockpit."
SHOWN_IN_A_TAB = "steer: this tmux is also open in a terminal tab of STEER-IT, so STEER-IT cannot open inside it. Leave this tmux or open another terminal, and run steer there."
LOOKS_ON = ("list-panes", "-a", "-F", "#{pane_id} #{session_id}", ";", "list-clients", "-F", "#{client_pid} #{session_id}")
NO_TABS = "the cockpit runs without tabs: {error}"
PROGRAM = ("-P", "-m", "steer_it")
REPLACED = "STEER_IT_REPLACED"
VERSION = re.compile(r"(?P<release>[0-9]+(?:\.[0-9]+)*)(?:(?P<step>a|b|rc)(?P<count>[0-9]+))?(?:\.post(?P<post>[0-9]+))?(?:\.dev(?P<dev>[0-9]+))?")
UNSIGNED = "0.0.4 or older"
NEWER = "steer: the cockpit that runs is STEER-IT {runs}, and this program is the older {here}. Nothing changed.\nTo update this program: steer update SOURCE"
IN_VIEW = "steer: the cockpit that runs is STEER-IT {runs}, and {here} is installed. Another terminal shows that cockpit, so nothing changed.\nTo get {here}: press q in that cockpit, then run steer again. Your sessions keep running."
AS_IT_IS = "Press Enter to open that cockpit here, or Ctrl+C to leave. "
STAYS = "steer: the cockpit of STEER-IT {runs} (process {pid}) got the signal to end and still runs, so {here} did not start. Your sessions keep running. Run steer again in a moment."
RENEWED = "the cockpit now runs STEER-IT {here}, and before it ran {runs}. Your sessions kept running.\nText that was typed in the old cockpit and not sent is gone"


def opens() -> bool:
    return sys.argv[1:] in ([], [HOST]) and _at_a_terminal()


def plain() -> bool:
    return sys.argv[1:] == [PLAIN] and _at_a_terminal()


def _at_a_terminal() -> bool:
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def run(note: str = "") -> int:
    told = "\n".join(line for line in (note, _renewed(), beside_build.told(), _enter_workspace(), "" if beside.name() else _start_server()) if line)
    if place := os.environ.get(engine.MARK):
        return _hosted(engine.TmuxEngine(Path(place).parent), told)
    return watch.run(told)


def host() -> int:
    if os.environ.get(engine.MARK):
        return run()
    if consent.by_an_agent():
        return run(FOR_AN_AGENT if HOST in sys.argv[1:] else "")
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if missing := unfit(hosting):
            return run(missing)
        if (told := _in_a_tab(hosting)) is not None:
            return told
        here = engine.printable(version.number() or "")
        outside = not privacy.in_multiplexer()
        code = after_each_crash(hosting, lambda: _open(hosting, here), outside)
        code = _in_a_tab(hosting) if code is None else code
    except (engine.EngineError, OSError, subprocess.SubprocessError) as error:
        return run(NO_TABS.format(error=error))
    return attach(hosting, outside=outside) if code is None else code


def _open(hosting: engine.TmuxEngine, here: str) -> int | None:
    with hosting.turn():
        asks, code = _bring(hosting, here)
    if code or (asks and not _opens_as_it_is(asks)):
        return code
    if asks and hosting.cockpit() is None:
        with hosting.turn():
            hosting.start(cockpit(hosting, sys.executable, *PROGRAM), here)
    return None


def _in_a_tab(hosting: engine.TmuxEngine) -> int | None:
    if hosting.cockpit() is None:
        return None
    tabs, seen = {window.pane_pid for window in hosting.windows()}, hosting.attached()
    shown = not tabs.isdisjoint(_looking_on())
    if not tabs.isdisjoint([os.getpid(), *lifecycle.ancestors(os.getpid())]) or (seen and (shown or _tmux_of(os.getpid())[0] == str(hosting.socket))):
        hosting.show_cockpit()
        print(IN_A_TAB)
        return 0
    if shown:
        print(SHOWN_IN_A_TAB, file=sys.stderr)
        return 1
    return None


def _looking_on() -> set[int]:
    found, asked, left = set(), {("", "")}, [os.getpid()]
    while left:
        if (pid := left.pop()) in found:
            continue
        found.add(pid)
        left += lifecycle.ancestors(pid)
        if (known := _tmux_of(pid)) not in asked:
            asked.add(known)
            left += _clients(*known)
    return found


def _clients(socket: str, pane: str) -> list[int]:
    if not socket.startswith("/"):
        return []
    try:
        said = subprocess.run(["tmux", "-S", socket, *LOOKS_ON], env=engine.bare_environment(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=engine.WAIT)
    except OSError, subprocess.SubprocessError:
        return []
    rows = [row for line in said.stdout.splitlines() if len(row := line.split()) == 2]
    shows = {session for one, session in rows if one == pane}
    return [int(one) for one, session in rows if one.isdigit() and session in shows]


def _tmux_of(pid: int) -> tuple[str, str]:
    known: Mapping[str, str] = os.environ
    if pid != os.getpid():
        try:
            words = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            return "", ""
        known = {name: value for name, _, value in (os.fsdecode(word).partition("=") for word in words)}
    return known.get("TMUX", "").rsplit(",", 2)[0], known.get("TMUX_PANE", "")


def host_in_place() -> NoReturn:
    for stream in (sys.stdout, sys.stderr):
        stream.flush()
    os.execv(sys.executable, [sys.executable, *PROGRAM])


def cockpit(hosting: engine.TmuxEngine, *program: str) -> list[str]:
    return ["env", *(word for name in tracker.AGENTS for word in ("-u", name)), f"{engine.MARK}={hosting.socket}", *program]


def _bring(hosting: engine.TmuxEngine, here: str) -> tuple[str, int]:
    found = hosting.cockpit() if here else None
    if found is None or found.version == here:
        hosting.start(cockpit(hosting, sys.executable, *PROGRAM), here)
        return "", 0
    names = {"runs": found.version or UNSIGNED, "here": here, "pid": found.pid}
    if _order(found.version) > _order(here):
        return NEWER.format(**names), 0
    if hosting.attached():
        return IN_VIEW.format(**names), 0
    if not hosting.end_cockpit(found):
        print(STAYS.format(**names), file=sys.stderr)
        return "", 1
    hosting.start(cockpit(hosting, f"{REPLACED}={names['runs']}", sys.executable, *PROGRAM), here)
    return "", 0


def _order(number: str) -> tuple[tuple[int, ...], tuple[str, int], int, float]:
    found = VERSION.match(number)
    if not found:
        return (), ("", 0), 0, 0
    step, count, post, dev = found["step"], found["count"], found["post"], found["dev"]
    early = "" if dev and not post else "z"
    return tuple(int(part) for part in found["release"].split(".")), (step or early, int(count or 0)), int(post or -1), int(dev) if dev else math.inf


def after_each_crash(hosting: engine.TmuxEngine, start: Callable[[], int | None], outside: bool = False) -> int | None:
    while True:
        try:
            return start()
        except engine.Crashed as crash:
            if not _says_yes("\n".join([CRASHED, *engine.for_terminal(crash.trace, crash.private, outside)]), START_AGAIN):
                return 0
            hosting.told_crash(crash.signed)


def _opens_as_it_is(told: str) -> bool:
    return _says_yes(told, AS_IT_IS)


def _says_yes(told: str, question: str) -> bool:
    print(told, file=sys.stderr)
    try:
        input(question)
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return True


def _renewed() -> str:
    runs = os.environ.pop(REPLACED, "")
    return RENEWED.format(runs=engine.printable(runs), here=version.number()) if runs else ""


def attach(hosting: engine.TmuxEngine, command: str = HOSTED, outside: bool = False) -> int:
    try:
        code = hosting.attach(outside)
    except engine.EngineError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    if code != 0:
        return code
    if not hosting.running():
        names = ", ".join(engine.printable(tab.name) for tab in kept_tabs.read()[1])
        print(ENDED.format(command=command), *([TABS_RETURN.format(names=names)] if names else []), file=sys.stderr)
        return 1
    signed = hosting.signed()
    if not hosting.cockpit_alive():
        lines = hosting.cockpit_tail(outside)
        print(COCKPIT_STOPPED.format(command=command), *lines, sep="\n", file=sys.stderr)
        if lines != [engine.HELD_BACK]:
            hosting.told_crash(signed)
        return 1
    return 0


def unfit(hosting: engine.TmuxEngine, needs_it: str = "tabs") -> str:
    least = ".".join(map(str, engine.LEAST))
    if not shutil.which("tmux"):
        return INSTALL.format(least=least, needs_it=needs_it, found="tmux is not on PATH")
    found = hosting.version()
    if found is None or found < engine.LEAST:
        shown = f"tmux {'.'.join(map(str, found))} is on PATH" if found else "tmux -V names no version"
        return INSTALL.format(least=least, needs_it=needs_it, found=shown)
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
        root = saved()
    except OSError:
        return NONE_SAVED
    try:
        os.chdir(resolver.workspace(root))
    except (resolver.NoWorkspace, OSError, ValueError):
        return GONE
    except SourceError as error:
        return str(error)
    return ""


def saved() -> Path:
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
