import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from steerly import claude, codex, decide_repo, lifecycle, needs, order
from steerly.session import Group, Session, SourceError, state_folder
from steerly.transcript import newest_records

FOLDER = Path(".agents") / "roles"
CLAUDE_AGENTS = Path(".claude") / "agents"
COPILOT_AGENTS = (Path(".github") / "agents", CLAUDE_AGENTS)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ORCHESTRATOR = "orchestrator"
WORKER = "worker"
EVENTS = "events.jsonl"
NO_LIST = "steerly start refuses a worker: no tool could list its sessions, so a live worker cannot be ruled out. {problems}"
SECOND_WORKER = (
    "steerly start refuses a second worker: a live worker session holds {repo} ({names}); "
    "send the order to it with steerly send instead of starting a second one"
)
UNREAD = "steerly start refuses a worker: the .git file of this repository could not be read ({name})"
NO_AGENT = "claude"
UNNAMED = ("derived", "auto")
WORKTREES = "worktrees"


def check(tool: str, role: str, name: str | None, agent: str | None, cwd: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    if not NAME.fullmatch(role):
        raise SourceError(f"steerly start refuses --role {role!r}: a role is letters, digits, - and _ only, as in --role reviewer")
    kind = role.casefold()
    if agent:
        raise SourceError("steerly start takes --role or --agent, not both. Run: steerly start NAME --role ROLE")
    if kind == ORCHESTRATOR and (live := [str(entry.get("sessionId"))[:8] for entry in claude._entries() if entry.get("name") == "Orchestrator" and entry.get("pid")]):
        raise SourceError(
            f"steerly start refuses --role {ORCHESTRATOR}: a live Orchestrator session holds that role ({', '.join(live)}); "
            "send the request to it instead of starting a second one"
        )
    here = Path(cwd or os.getcwd())
    try:
        repo = decide_repo.repo_root(here)
    except SourceError:
        raise SourceError(f"steerly start --role needs a git repository; there is none above {here}") from None
    if kind == WORKER:
        _one_worker(repo)
    places = paths(tool, role, here, repo, os.environ if environ is None else environ)
    found = next((place for place in places if place.is_file()), None)
    if found is None:
        raise SourceError(f"steerly start refuses --role {role}: no role file for {tool}. Looked for: {', '.join(map(str, places))}")
    return found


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
    if tool == "claude":
        return {**rest, "agent": role}
    if tool == "copilot":
        return {**rest, "role": role}
    here = Path(cwd or os.getcwd())
    text = (decide_repo.repo_root(here) / FOLDER / f"{role}.md").read_text(encoding="utf-8")
    return {**rest, "instructions": json.dumps(text)}


def _live() -> list[Session]:
    sessions = []
    problems = []
    for tool in needs.TOOLS:
        name = tool.__name__.rpartition(".")[2]
        try:
            sessions += tool.read()
        except SourceError as error:
            problems.append(f"{name}: {error}")
        except Exception as error:
            problems.append(f"{name}: its session list could not be read ({type(error).__name__})")
    if len(problems) == len(needs.TOOLS):
        raise SourceError(NO_LIST.format(problems=" ".join(problems)))
    return [session for session in sessions if session.group is not Group.STOPPED]


def _one_worker(repo: Path) -> None:
    try:
        home = _git_folder(repo)
    except OSError as error:
        raise SourceError(UNREAD.format(name=type(error).__name__)) from None
    name = home.parent.name if home.name == ".git" else home.name.removesuffix(".git")
    starts = _starts()
    root = needs.workspace_of(home.parent)
    projects = [*(order.projects(root) if root else []), name]
    held = []
    for session in _live():
        start = _start_of(session, starts)
        place = session.place if os.path.isabs(session.place) else str(start.get("folder") or "")
        if os.path.isabs(place) and _git_folder_of(Path(place)) == home and _role_of(session, start, projects) == WORKER:
            held.append(session.name)
    if held:
        raise SourceError(needs.visible(SECOND_WORKER.format(repo=name, names=", ".join(held))))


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
