import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from steerly import claude, decide_repo, needs
from steerly.session import Session, SourceError

FOLDER = Path(".agents") / "roles"
CLAUDE_AGENTS = Path(".claude") / "agents"
COPILOT_AGENTS = (Path(".github") / "agents", CLAUDE_AGENTS)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ORCHESTRATOR = "orchestrator"
WORKER = "worker"
NOT_WORKERS = ("orchestrator", "overseer")
SECOND_WORKER = (
    "steerly start refuses --role worker: a live worker session holds {repo} ({names}); "
    "send the order to it instead of starting a second one"
)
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
    return needs.collect(needs.TOOLS, every=True)[0]


def _one_worker(repo: Path) -> None:
    home = _home(repo)
    held = [session.name for session in _live() if session.name and session.folder and session.name.casefold() not in NOT_WORKERS and _home_of(Path(session.folder)) == home]
    if held:
        raise SourceError(SECOND_WORKER.format(repo=home.name, names=", ".join(held)))


def _home_of(folder: Path) -> Path | None:
    try:
        return _home(decide_repo.repo_root(folder))
    except SourceError:
        return None


def _home(repo: Path) -> Path:
    marker = repo / ".git"
    if marker.is_file():
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            common = Path(text.removeprefix("gitdir:").strip())
            if common.parent.name == WORKTREES:
                return common.parent.parent.parent.resolve()
    return repo.resolve()
