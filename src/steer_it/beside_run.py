import contextlib
import os
import shlex
import subprocess
import sys
from pathlib import Path

from steer_it import beside, beside_build, claude, consent, control, engine, home, kept_tabs, lifecycle, migration, privacy, resolver, start_values, verifier
from steer_it.session import SourceError, check_state_folder, state_folder
from steer_it.transcript import newest_records

OF_HERDR = ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "HERDR_BIN_PATH", "HERDR_STARTUP_CWD")
DROPPED = (engine.MARK, engine.HOSTED, engine.FROM_COCKPIT, beside.VARIABLE, *OF_HERDR)
VIEWS = "claude:"
IN_USE = "{root} is the workspace that your released STEER-IT uses. A second one needs a workspace of its own: steer workspace init FOLDER, then run steer beside {name} there"
OTHER_BUILD = "{name} runs already as {held}. This program is {here}. End the running one first: steer beside {name} --end"
STAYS = "The project folders with their Git data and tracker, and the conversations in Claude Code, Codex and Copilot stay too."


def run(name: str, end: bool = False) -> int:
    outside = not privacy.in_multiplexer()
    for variable in DROPPED:
        os.environ.pop(variable, None)
    try:
        beside.checked(name)
        released = _saved()
        os.environ[beside.VARIABLE] = name
        return _end(name) if end else _open(name, released, outside)
    except (SourceError, engine.EngineError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1


def _open(name: str, released: Path | None, outside: bool = False) -> int:
    if not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout)):
        raise SourceError("steer beside opens a cockpit, which needs a terminal")
    _own_workspace(name, released)
    check_state_folder()
    here, held = beside_build.this(), beside_build.read()
    hosting = engine.TmuxEngine(engine.folder(), line=beside_build.line(here))
    if missing := home.unfit(hosting, "steer beside"):
        raise SourceError(missing)
    if not (hosting.running() and (hosting.cockpit() or any(not window.ended for window in hosting.windows()))):
        beside_build.write(here)
    elif held.get("code") != here.code:
        raise SourceError(OTHER_BUILD.format(name=name, held=beside_build.shown(held), here=here.shown))
    os.environ.update(beside_build.given())
    code = home.after_each_crash(hosting, lambda: hosting.start(home.cockpit(hosting, str(beside_build.program()))), outside)
    return home.attach(hosting, f"steer beside {name}", outside) if code is None else code


def _saved() -> Path | None:
    try:
        return resolver.saved().resolve()
    except OSError:
        return None


def _own_workspace(name: str, released: Path | None) -> None:
    try:
        root = resolver.workspace(Path.cwd()).resolve()
    except resolver.NoWorkspace:
        root = _saved()
    if root and released and (root.is_relative_to(released) or released.is_relative_to(root)):
        raise SourceError(IN_USE.format(root=root, name=name))


def _end(name: str) -> int:
    if not state_folder().is_dir():
        raise SourceError(f"no second STEER-IT has the name {name}. On this computer: {', '.join(_names()) or 'none'}")
    hosting = engine.TmuxEngine(engine.folder())
    runs = hosting.running()
    windows = [window for window in hosting.windows() if not window.ended] if runs else []
    if {window.pane_pid for window in windows} & {os.getpid(), *lifecycle.ancestors(os.getpid())}:
        raise SourceError(f"this command runs inside {name}, so it would end itself first. Run it in another terminal")
    others = [window for window in windows if not window.key.startswith(VIEWS)]
    if others and consent.by_an_agent():
        raise SourceError(f"{name} has open tabs of Codex or Copilot, or a start that goes on, and STEER-IT cannot see what they would lose. A person can end them in a terminal: steer beside {name} --end")
    if left := _end_sessions(name):
        print(f"steer: {name} still runs, because these sessions did not end: {', '.join(left)}. End them, then run this again", file=sys.stderr)
        return 1
    if verifier._alive():
        verifier.stop()
    if runs:
        hosting.stop()
    kept_tabs.forget()
    if runs:
        print(f"Closed the cockpit of {name}" + (f" and its tabs: {', '.join(window.name for window in others)}" if others else ""))
    print("\n".join([f"{name} has ended.", *_stays(name)]))
    return 0


def _end_sessions(name: str) -> list[str]:
    left = []
    for entry in _sessions():
        session, named = str(entry.get("sessionId")), str(entry.get("name") or entry.get("sessionId"))
        alone = entry.get("kind") == "background" and claude.session_ids(named) == [session]
        if alone and _is_own(entry) and control.stop(named, "claude", f"the second STEER-IT {name} ends") == 0:
            print(f"Ended {named}")
        else:
            left.append(named)
    return left


def _sessions() -> list[dict]:
    last: dict[object, object] = {}
    for one in newest_records(state_folder() / control.role.EVENTS):
        if one.get("tool") == "claude" and one.get("event") in ("start", "stop"):
            last.setdefault(one.get("id"), one["event"])
    started = {session for session, event in last.items() if event == "start"}
    booked = {}
    with lifecycle.book() as book:
        for place in lifecycle.folder().glob("claude-*.json"):
            with contextlib.suppress(SourceError):
                if (record := book.read(place.stem)) and record["state"] != "ended":
                    booked[record.get("pid")] = record.get("booked")
    try:
        entries = [entry for entry in claude._entries() if entry.get("pid")]
    except claude.NotInstalled:
        return []
    seen = [(entry, _is_own(entry)) for entry in entries]
    return [entry for entry, own in seen if own or own is None and (entry.get("sessionId") in started or entry["pid"] in booked and lifecycle.started_by(int(entry["pid"]), booked[entry["pid"]]))]


def _is_own(entry: dict) -> bool | None:
    about = claude.saved(entry["pid"], str(entry.get("sessionId")))
    try:
        given = start_values.given(about) if about else start_values.words(entry["pid"])
        held = [start_values._object(option, value).get("env") for option, value in start_values._pairs(given) if option == "--settings"]
    except (ValueError, OSError, SourceError):
        return None
    return any(isinstance(env, dict) and env.get(beside.VARIABLE) == beside.name() for env in held)


def _names() -> list[str]:
    folder = state_folder().parent
    return sorted(place.name for place in folder.iterdir() if place.is_dir()) if folder.is_dir() else []


def _stays(name: str) -> list[str]:
    places = [place for place in (state_folder(), migration.config_folder(), engine.folder().parent) if place.is_dir()]
    return [
        "These folders stay on the disk:",
        *(f"  {place}  ({_size(place)})" for place in places),
        STAYS,
        f"To go on with it: steer beside {name}. To delete its folders: rm -r {' '.join(shlex.quote(str(place)) for place in places)}",
    ]


def _size(folder: Path) -> str:
    size = 0
    for place in folder.rglob("*"):
        with contextlib.suppress(OSError):
            size += place.lstat().st_size
    return f"{size / 1_000_000:.1f} MB" if size >= 1_000_000 else f"{(size + 999) // 1000} KB"
