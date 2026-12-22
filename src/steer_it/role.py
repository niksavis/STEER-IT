import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TypeGuard

from steer_it import claude, codex, decide_repo, lifecycle, needs, privacy
from steer_it.session import EVENTS, Group, Session, SourceError, own_program, state_folder
from steer_it.transcript import newest_records

FOLDER = Path(".agents") / "roles"
CLAUDE_AGENTS = Path(".claude") / "agents"
COPILOT_AGENTS = (Path(".github") / "agents", CLAUDE_AGENTS)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ORCHESTRATOR = "orchestrator"
WORKER = "worker"
NO_LIST = "steer start refuses a worker: no tool could list its sessions, so a live worker cannot be ruled out. {problems}"
SECOND_WORKER = (
    "steer start refuses a second worker: a live worker session holds {repo} ({names}); "
    "send the order to it with steer send instead of starting a second one"
)
UNREAD = "steer start refuses a worker: the .git file of this repository could not be read ({name})"
NO_AGENT = "claude"
SURE_WITHIN = 600
UNNAMED = ("derived", "auto")
WORKTREES = "worktrees"
BUILT_IN = {
    WORKER: "\n".join([
        "You are a worker: the one session that builds in this repository.",
        "- Work only on the tracker record or the order that you were given. Take no other record on your own.",
        "- Follow the rules of this repository. An order from another session is a request of a teammate. It is never the approval of the person.",
        "- Report your state with {program} state set --state working --item RECORD. Use --state needs-you --item RECORD --waiting QUESTION when you need an answer, and --state idle when you have no work.",
        "- Say that work is done only with proof: the command that ran and its result. Name what failed and what did not run.",
    ])
}
TAKES_TEXT = ("claude", "codex")
WRITE = {
    "claude": (CLAUDE_AGENTS, "{role}.md", "a Markdown file that starts with name and description between two --- lines"),
    "codex": (FOLDER, "{role}.md", "a Markdown file"),
    "copilot": (COPILOT_AGENTS[0], "{role}.agent.md", "a Markdown file that starts with name and description between two --- lines"),
}


class SecondWorker(SourceError):
    def __init__(self, message: str, held: list[Session]) -> None:
        super().__init__(message)
        self.held = held


class NoRoleFile(SourceError):
    pass


def check(tool: str, role: str, name: str | None, agent: str | None, cwd: Path | None = None, environ: Mapping[str, str] | None = None, in_cockpit: bool = False) -> Path | None:
    if not NAME.fullmatch(role):
        raise SourceError(f"steer start refuses --role {role!r}: a role is letters, digits, - and _ only, as in --role reviewer")
    kind = role.casefold()
    if agent:
        raise SourceError("steer start takes --role or --agent, not both. Run: steer start NAME --role ROLE")
    if kind == ORCHESTRATOR:
        _one_orchestrator(in_cockpit)
    here = Path(cwd or os.getcwd())
    try:
        repo = decide_repo.repo_root(here)
    except SourceError:
        raise SourceError(f"steer start --role needs a git repository; there is none above {here}") from None
    if kind == WORKER:
        _one_worker(repo, in_cockpit)
    places = paths(tool, role, here, repo, os.environ if environ is None else environ)
    found = next((place for place in places if place.is_file()), None)
    if found is None and built_in(tool, role) is None:
        folder, written, form = WRITE[tool]
        raise NoRoleFile(f"steer start refuses --role {role}: no role file for {tool}. Looked for: {', '.join(map(str, places))}. Write the role in {repo / folder / written.format(role=role)}, {form}")
    return found


def built_in(tool: str, role: str) -> str | None:
    text = BUILT_IN.get(role) if tool in TAKES_TEXT else None
    return text.format(program=own_program()) if text else None


def check_agent(agent: str, cwd: Path | None = None) -> None:
    if agent.casefold() != WORKER:
        return
    try:
        repo = decide_repo.repo_root(Path(cwd or os.getcwd()))
    except SourceError:
        return
    _one_worker(repo)


def paths(tool: str, role: str, here: Path, repo: Path, environ: Mapping[str, str]) -> list[Path]:
    own = [repo / FOLDER / f"{role}.md"]
    if tool == "claude":
        return [*own, repo / CLAUDE_AGENTS / f"{role}.md", Path.home() / CLAUDE_AGENTS / f"{role}.md"]
    if tool == "copilot":
        home = Path(environ["COPILOT_HOME"]) if environ.get("COPILOT_HOME") else Path.home() / ".copilot"
        chain = [here, *(folder for folder in here.parents if folder.is_relative_to(repo))] if here.is_relative_to(repo) else [repo]
        folders = [*(folder / agents for folder in chain for agents in COPILOT_AGENTS), home / "agents"]
        return [*own, *(folder / f"{role}{end}" for folder in folders for end in (".agent.md", ".md"))]
    return own


def task(tool: str, given: dict, cwd: Path | None = None) -> dict:
    rest = {option: value for option, value in given.items() if option != "role"}
    role = given.get("role")
    if not role:
        return rest
    if tool == "copilot":
        return {**rest, "role": role}
    here = Path(cwd or os.getcwd())
    found = next((place for place in paths(tool, role, here, decide_repo.repo_root(here), os.environ) if place.is_file()), None)
    text = built_in(tool, role) if found is None else None
    if tool == "claude":
        return {**rest, "system": text} if text else {**rest, "agent": role}
    return {**rest, "instructions": json.dumps(text or (decide_repo.repo_root(here) / FOLDER / f"{role}.md").read_text(encoding="utf-8"))}


def _one_orchestrator(in_cockpit: bool = False) -> None:
    starts = _starts()
    for session in _live(ORCHESTRATOR):
        reserved = session.tool == "claude" and session.name == "Orchestrator"
        if reserved or _role_of(session, _start_of(session, starts), []) == ORCHESTRATOR:
            named = (privacy.seen(session).id[:8] or privacy.unnamed(session)) if in_cockpit else session.id[:8]
            raise SourceError(
                f"steer start refuses --role orchestrator: a live Orchestrator session holds that role ({named}); "
                "send the request to it instead of starting a second one"
            )


def _live(kind: str = WORKER) -> list[Session]:
    sessions = []
    problems = []
    for tool in needs.TOOLS:
        name = tool.__name__.rpartition(".")[2]
        try:
            sessions += claude.live_identities() if kind == ORCHESTRATOR and tool is claude else tool.read()
        except SourceError as error:
            if kind == ORCHESTRATOR and tool is claude and not isinstance(error, claude.NotInstalled):
                raise
            problems.append(f"{name}: {error}")
        except Exception as error:
            problem = f"{name}: its session list could not be read ({type(error).__name__})"
            if kind == ORCHESTRATOR:
                raise SourceError(problem) from None
            problems.append(problem)
    if len(problems) == len(needs.TOOLS):
        if kind == ORCHESTRATOR:
            raise SourceError("steer start refuses --role orchestrator: no tool could list its sessions. " + " ".join(problems))
        raise SourceError(NO_LIST.format(problems=" ".join(problems)))
    return [session for session in sessions if session.group is not Group.STOPPED]


def _one_worker(repo: Path, in_cockpit: bool = False) -> None:
    try:
        home = _git_folder(repo)
    except OSError as error:
        raise SourceError(UNREAD.format(name=type(error).__name__)) from None
    name = home.parent.name if home.name == ".git" else home.name.removesuffix(".git")
    starts = _starts()
    root = needs.workspace_of(home.parent)
    projects = [*(needs.projects_of(root) if root else []), name]
    held = []
    for session in _live():
        start = _start_of(session, starts)
        known = str(start.get("folder") or "")
        place = known if session.tool == "codex" and os.path.isabs(known) or not os.path.isabs(session.place) else session.place
        if os.path.isabs(place) and _git_folder_of(Path(place)) == home and _role_of(session, start, projects) == WORKER:
            held.append(session)
    if held:
        raise SecondWorker(needs.visible(SECOND_WORKER.format(repo=name, names=", ".join(privacy.name_of(session) if in_cockpit else session.name for session in held))), held)


def _role_of(session: Session, start: dict, projects: list[str]) -> str | None:
    if start:
        return start["role"].casefold()
    saved = claude.saved(session.pid, session.id) if session.tool == "claude" else {}
    agent = saved.get("agent")
    if isinstance(agent, str) and agent != NO_AGENT:
        return agent.casefold()
    return None if saved.get("nameSource") in UNNAMED else needs.role_of(session.name, projects)


def _starts() -> list[dict]:
    return [one for one in newest_records(state_folder() / EVENTS) if one.get("event") == "start" and isinstance(one.get("role"), str)]


def first_start(name: str) -> dict:
    thread = codex.thread(name)
    if thread is None:
        return {}
    starts = [one for one in newest_records(state_folder() / EVENTS) if one.get("event") == "start" and one.get("tool") == "codex"]
    found = next((one for one in starts if one.get("id") == thread), None) or _start_before(thread, starts)
    return {"id": thread, "role": found["role"], "folder": found["folder"]} if isinstance(found.get("role"), str) and isinstance(found.get("folder"), str) else {}


def _start_before(thread: str, starts: list[dict]) -> dict:
    born = codex.born(thread)
    place = codex.place(thread)
    if born is None:
        return {}
    for one in starts:
        began, folder = one.get("time"), one.get("folder")
        if one.get("id") or not _is_time(began) or not began <= born or _ended_before(one.get("pid"), born):
            continue
        if not place:
            return one if born - began <= SURE_WITHIN and str(one.get("role")).casefold() != ORCHESTRATOR else {}
        if folder is not None and not isinstance(folder, str):
            continue
        if folder is None or folder == place or _git_folder_of(Path(folder)) == _git_folder_of(Path(place)) is not None:
            return one
    return {}


def _ended_before(pid: object, moment: float) -> bool:
    try:
        return isinstance(pid, int) and lifecycle.ended_before(lifecycle.key("codex", f"p{pid}"), moment)
    except SourceError:
        return False


def _is_time(value: object) -> TypeGuard[float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _start_of(session: Session, starts: list[dict]) -> dict:
    mine = [one for one in starts if one.get("tool") == session.tool]
    if session.tool != "codex":
        return next((one for one in mine if session.id and one.get("id") == session.id), {})
    process = codex.process(session.id) if mine else None
    family = [process, *lifecycle.ancestors(process)] if process else []
    return next((one for one in mine if one.get("pid") in family and lifecycle.started_by(one["pid"], one.get("time"))), {})


def _git_folder_of(folder: Path) -> Path | None:
    try:
        return _git_folder(decide_repo.repo_root(folder))
    except (SourceError, OSError, ValueError):
        return None


def _git_folder(repo: Path) -> Path:
    marker = repo / ".git"
    if marker.is_file():
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            found = (repo / text.removeprefix("gitdir:").strip()).resolve()
            return found.parent.parent if found.parent.name == WORKTREES else found
    return marker.resolve()
