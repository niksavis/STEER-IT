import contextlib
import os
import sys
import tomllib
from pathlib import Path

from steer_it import claude, codex, control, copilot, herdr, json_answer, resolver, role, role_choice, role_holder, up_tab, wall
from steer_it.session import FULL_ACCESS, SourceError, check_state_folder, checked_name, tokens

TASK = ("prompt", "agent", "role", "model", "effort", "autocompact")
FIELDS = {"name", "folder", "tool", "here", "access", *TASK}
FULL = "full"
COMES_BACK = "{name} is not started: its tab {tab} comes back in STEER-IT with its conversation. When STEER-IT is not open, run steer."


def run(file: str) -> int:
    try:
        check_state_folder()
        path = Path(file).absolute()
        if json_answer.asked():
            _no_window(path)
        control.reap()
        entries = _read(path)
        if any(entry["tool"] in control.NEED_WINDOW for entry in entries):
            wall.refuse_linked_start(path)
        running = claude.names() if any(entry["tool"] == "claude" for entry in entries) else set()
        tabs, why_not = up_tab.of_steer_it()
        due = up_tab.due(tabs) if tabs or not (why_not or herdr.inside()) else []
    except SourceError as error:
        return json_answer.tell(error)
    if why_not and any(entry["tool"] == "claude" and "here" not in entry for entry in entries) and not herdr.inside():
        print(f"steer: {why_not} Claude Code sessions start in the background.", file=sys.stderr)
    failed = False
    for entry in sorted(entries, key=lambda entry: "here" in entry):
        try:
            if tab := next((tab for tab in due if up_tab.fits(tab, entry["name"], entry["tool"], Path(entry["folder"]))), None):
                print(COMES_BACK.format(name=entry["name"], tab=tab.name))
            else:
                failed |= _open(entry, running, tabs, why_not)
        except SourceError as error:
            json_answer.tell(error, before=f"{entry['name']} was not started. ")
            failed = True
    return int(failed)


def _no_window(path: Path) -> None:
    here = {entry["name"] for entry in _read(path) if "here" in entry}
    if here and here - claude.names():
        json_answer.opens_here()


def _open(entry: dict[str, str], running: set[str], tabs: up_tab.Tabs | None = None, why_not: str = "") -> bool:
    name, tool = entry["name"], entry["tool"]
    if "here" in entry:
        return _open_here(entry, name in running)
    if tool == "claude" and name in running:
        print(f"{name} runs already.")
        return bool(control.show(name, tool, tabs))
    access = FULL_ACCESS if entry.get("access") == FULL else None
    kept = " It keeps the access that it started with." if access else ""
    if tool in control.NEED_WINDOW:
        wall.refuse_linked_start(Path(entry["folder"]))
        if tabs is None and not herdr.inside():
            command = "steer start --tool codex" if tool == "codex" else f"steer start {name} --tool {tool}"
            command += " --full-access" if access else ""
            closed = "STEER-IT is not open with tabs. Run steer in a terminal first, then steer up again in another one."
            raise SourceError(f"{tool} needs a tab. {why_not or closed} Or: {command}")
        control.DRIVERS[tool].available()
    if tabs is not None and tabs.has(name, tool, Path(entry["folder"])):
        print(f"{name} {control.HAS_A_TAB}{kept}")
        return False
    state = copilot.state_of(name) if tool == "copilot" else "new"
    if state == "unknown":
        raise SourceError(
            f"STEER-IT cannot tell if a Copilot session named {name} exists, because it reads no Copilot session file. "
            "Give the session id instead of the name in the up file, or run steer activity on, then steer up again"
        )
    if state == "runs":
        print(f"{name} runs already.{kept}")
        return False
    if state == "ended" and "prompt" not in entry:
        with contextlib.chdir(entry["folder"]):
            resolver.workspace(Path.cwd())
            print(f"{name} ran before. It opens again.")
            return bool(control.open_again(name, tool, access, tabs))
    if tool == "codex" and (codex.runs_in(Path(entry["folder"]).resolve()) or (tabs and tabs.by_hand(Path(entry["folder"])))):
        print(f"{name}: a Codex session runs in its folder already.{kept}")
        return False
    task = {option: entry[option] for option in TASK if option in entry}
    with contextlib.chdir(entry["folder"]):
        if control.start(name, tool, access, **({"tabs": tabs} if tabs else {"needs_herdr": True}), **task):
            raise SourceError(f"{tool} refused the start.")
    return False


def _open_here(entry: dict[str, str], runs: bool) -> bool:
    if runs:
        print(f"{entry['name']} runs already.")
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SourceError("It opens in this window. Run steer up in a terminal.")
    task = {option: entry[option] for option in TASK if option in entry}
    sys.stdout.flush()
    with contextlib.chdir(entry["folder"]):
        resolver.workspace(Path.cwd())
        if "agent" in entry:
            role.check_agent(entry["agent"])
            task = role.task("claude", task)
        if "role" in entry:
            role.check("claude", entry["role"], entry["name"], None)
            task = role.task("claude", control.filled("claude", task)[1])
        with role.one_start(entry.get("role"), agent=entry.get("agent")):
            role_holder.begins(entry.get("role") or entry.get("agent"), pid=os.getpid())
            claude.open_here(entry["name"], **role.hears_answers(task))
    return False


def _read(path: Path) -> list[dict[str, str]]:
    try:
        entries = tomllib.loads(path.read_text()).get("session")
    except FileNotFoundError:
        raise SourceError(f"steer up finds no file {path}. Write it with one [[session]] entry and a name for each session, or name another file: steer up FILE", next_step="steer up FILE") from None
    except (OSError, ValueError) as error:
        raise SourceError(f"cannot read {path.name}: {error}") from None
    if not isinstance(entries, list) or not entries or not all(isinstance(entry, dict) for entry in entries):
        raise SourceError(f"{path.name} lists no session. Begin each one with [[session]] and give it a name.")
    names = set()
    for number, entry in enumerate(entries, 1):
        try:
            _check(entry, path.parent)
            if entry["name"] in names:
                raise SourceError(f"the name {entry['name']} is used twice")
        except SourceError as error:
            raise SourceError(f"session {number} in {path.name}: {error}") from None
        names.add(entry["name"])
    if sum("here" in entry for entry in entries) > 1:
        raise SourceError(f"{path.name} has more than one session with here = true. Only one can open in this window.")
    return entries


def _check(entry: dict, place: Path) -> None:
    if unknown := sorted(entry.keys() - FIELDS):
        raise SourceError(f"unknown field {unknown[0]}. Use {', '.join(sorted(FIELDS))}")
    for field, value in entry.items():
        if field == "here":
            if value is not True:
                raise SourceError("here is not true. Remove it, or write here = true")
        elif not isinstance(value, str) or not value:
            raise SourceError(f"{field} is not a text")
    checked_name(entry.get("name", ""))
    if "role" in entry and "agent" in entry:
        raise SourceError("use role or agent, not both")
    entry.setdefault("tool", "claude" if "here" in entry else role_choice.fill(None, {"role": entry.get("role")})[0])
    if entry["tool"] not in control.DRIVERS:
        raise SourceError(f"unknown tool {entry['tool']}. Use {', '.join(control.DRIVERS)}")
    if "here" in entry and entry["tool"] != "claude":
        raise SourceError("here = true is for Claude Code")
    if entry.get("access", FULL) != FULL:
        raise SourceError('access is not "full". Remove it for limited access, or write access = "full"')
    if "access" in entry and entry["tool"] == "claude":
        raise SourceError("access is for Codex and Copilot. Claude Code uses its own permission settings")
    if "autocompact" in entry:
        if entry["tool"] == "copilot":
            raise SourceError(copilot.NO_AUTOCOMPACT)
        if entry["autocompact"] != "auto" or "here" not in entry:
            tokens(entry["autocompact"])
    entry["folder"] = str(place / entry.get("folder", ""))
    if not Path(entry["folder"]).is_dir():
        raise SourceError(f"the folder {entry['folder']} does not exist")
    if "prompt" in entry:
        entry["prompt"] = str(place / entry["prompt"])
