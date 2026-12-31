import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TypeGuard

from steer_it import bring, claude, codex, coordinator, decide_repo, idle, lifecycle, needs, privacy, question_box, resolver, role_holder, seat
from steer_it.session import EVENTS, NAMES, ROLES, Group, Session, SourceError, WrongUse, own_program, private, state_folder
from steer_it.transcript import newest_records

FOLDER = Path(".agents") / "roles"
CLAUDE_AGENTS = Path(".claude") / "agents"
COPILOT_AGENTS = (Path(".github") / "agents", CLAUDE_AGENTS)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ORCHESTRATOR = "orchestrator"
OVERSEER = "overseer"
WORKER = "worker"
NO_LIST = "steer start refuses a worker: no tool could list its sessions, so a live worker cannot be ruled out. {problems}"
SECOND_WORKER = (
    "steer start refuses a second worker: a live worker session holds {repo} ({names}); "
    "send the order to it with steer send instead of starting a second one"
)
WORKER_STARTS = "steer start refuses a second worker: another worker starts now in {repo}, or the tool of one still runs; use that session instead of starting a second one"
UNREAD = "steer start refuses a worker: the .git file of this repository could not be read ({name})"
NO_AGENT = claude.NO_AGENT
SURE_WITHIN = 600
UNNAMED = ("derived", "auto")
WORKTREES = "worktrees"
STARTING = "orchestrator-start.json"
WORKER_STARTING = "worker-start-{project}.json"
PLUGIN = "steer-it"
LARGEST = 60_000
SHIPPED = (ORCHESTRATOR, OVERSEER, WORKER)
STATE_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")
HOOK_SECONDS = 10
WATCH_SECONDS = 7 * 24 * 60 * 60
QUESTION = ("hook", "--question")
HEAD = re.compile(r"---\n(?P<head>.*?)\n---\n+(?P<text>.*)", re.DOTALL)
ABOUT = re.compile(r"^description: (?P<text>.+)$", re.MULTILINE)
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
        raise WrongUse(f"steer start refuses --role {role!r}: a role is letters, digits, - and _ only, as in --role reviewer")
    kind = role.casefold()
    if agent:
        raise WrongUse("steer start takes --role or --agent, not both. Run: steer start NAME --role ROLE", next_step="steer start NAME --role ROLE")
    if kind == ORCHESTRATOR:
        _one_orchestrator(in_cockpit)
    here = Path(cwd or os.getcwd())
    try:
        repo = decide_repo.repo_root(here)
    except SourceError:
        raise SourceError(f"steer start --role needs a git repository; there is none above {here}") from None
    if kind == WORKER:
        _in_a_project(tool, here.resolve())
        _one_worker(repo, in_cockpit)
    places = paths(tool, role, here, repo, os.environ if environ is None else environ)
    found = next((place for place in places if place.is_file()), None)
    if tool == "copilot" and found == _shared(role, repo):
        raise NoRoleFile(f"steer start refuses --role {role}: Copilot does not read {found}. Write the role in {_to_write(tool, role, repo)}")
    if found is None and built_in(role) is None:
        raise NoRoleFile(f"steer start refuses --role {role}: no role file for {tool}. Looked for: {', '.join(map(str, places))}. Write the role in {_to_write(tool, role, repo)}")
    if found == _shared(role, repo):
        _own_text(found)
    if tool == "copilot" and found and (home := next((place for place in places[places.index(_shared(role, repo)) + 1:] if place.is_file()), None)) not in (None, found):
        raise SourceError(f"steer start refuses --role {role}: Copilot takes {home} in place of {found}. Rename or remove one of the two files")
    return found


def _in_a_project(tool: str, here: Path) -> None:
    root = needs.workspace_of(here)
    repo = next((folder for folder in (here, *here.parents) if (folder / ".git").exists()), None)
    if root is None or root.resolve() != repo or not (projects := resolver.projects(root)):
        return
    if any(here.is_relative_to((root / name).resolve()) for name in projects):
        return
    place = next((root / name for name in projects if (root / name).is_dir()), None)
    go = f"Run cd {shlex.quote(str(place))} and start again" if place else "None of the listed projects is there"
    own_work = "start the worker in a Git worktree of it" if tool == "claude" else "start a Claude Code worker in a Git worktree of it. Codex and Copilot do not start there"
    raise SourceError(
        f"steer start refuses a worker in the workspace folder {root.name}: a worker works in one project. {go}. "
        f"Projects: {', '.join(projects)}. For work on the workspace itself, {own_work}"
    )


def _shared(role: str, repo: Path) -> Path:
    return repo / FOLDER / f"{role}.md"


def _own_text(place: Path) -> str:
    try:
        text = place.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise SourceError(f"steer start cannot read the role file {place} as UTF-8 text ({type(error).__name__})") from None
    if not text.strip() or "\0" in text or "\x7f" in text or len(_quoted(text).encode("utf-8")) > LARGEST:
        raise SourceError(f"steer start refuses the role file {place}: it needs 1 to {LARGEST} bytes of plain text; a line break, a quote and a backslash count as two")
    return text


def _quoted(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _to_write(tool: str, role: str, repo: Path) -> str:
    folder, written, form = WRITE[tool]
    return f"{repo / folder / written.format(role=role)}, {form}"


def built_in(role: str) -> str | None:
    held = _shipped(role)
    return held["text"] if held else None


def _shipped(role: str) -> re.Match[str] | None:
    place = ROLES / "agents" / f"{role}.agent.md"
    return HEAD.fullmatch(place.read_text(encoding="utf-8")) if role in SHIPPED else None


def check_agent(agent: str, cwd: Path | None = None, in_cockpit: bool = False) -> None:
    if agent.casefold() == ORCHESTRATOR:
        _one_orchestrator(in_cockpit)
    if agent.casefold() != WORKER:
        return
    try:
        repo = decide_repo.repo_root(Path(cwd or os.getcwd()))
    except SourceError:
        return
    _one_worker(repo, in_cockpit)


def paths(tool: str, role: str, here: Path, repo: Path, environ: Mapping[str, str]) -> list[Path]:
    own = _shared(role, repo)
    if tool == "claude":
        return [repo / CLAUDE_AGENTS / f"{role}.md", own, Path.home() / CLAUDE_AGENTS / f"{role}.md"]
    if tool == "copilot":
        home = Path(environ["COPILOT_HOME"]) if environ.get("COPILOT_HOME") else Path.home() / ".copilot"
        chain = [here, *(folder for folder in here.parents if folder.is_relative_to(repo))] if here.is_relative_to(repo) else [repo]
        folders = [folder / agents for agents in COPILOT_AGENTS for folder in chain]
        near, far = ([folder / f"{role}{end}" for folder in each for end in (".agent.md", ".md")] for each in (folders, [home / "agents"]))
        return [*near, own, *far]
    return [own]


def task(tool: str, given: dict, cwd: Path | None = None) -> dict:
    rest = {option: value for option, value in given.items() if option != "role"}
    role = given.get("role")
    here = Path(cwd or os.getcwd())
    if tool == "claude" and str(role or given.get("agent") or "").casefold() == ORCHESTRATOR:
        guard = _hook("orchestrator", "guard", f"--workspace={resolver.workspace(here)}")
        watch = {"hooks": [{"type": "command", "command": idle.hook(_program(), f"--workspace={resolver.workspace(here)}"), "asyncRewake": True, "timeout": WATCH_SECONDS}]}
        state = state_hooks()
        rest["hooks"] = _quoted({"PreToolUse": [{"matcher": coordinator.MATCHER, "hooks": [guard]}], **state, "Stop": [*state["Stop"], watch]})
    if not role:
        return rest
    repo = decide_repo.repo_root(here)
    found = next((place for place in paths(tool, role, here, repo, os.environ) if place.is_file()), None)
    own = found == _shared(role, repo)
    if found and not own:
        return {**rest, "role" if tool == "copilot" else "agent": role}
    if tool == "copilot":
        return {**rest, "role": f"{PLUGIN}:{role}", "plugin": str(ROLES)}
    text = _own_text(found) if own else built_in(role)
    if tool == "codex":
        return {**rest, "instructions": _quoted(text)}
    return {**rest, **_overseer(text)} if role.casefold() == OVERSEER else {**rest, "system": text}


def state_hooks() -> dict[str, list[dict]]:
    state = {"hooks": [{"type": "command", "command": shlex.join([_program(), "hook", "--state"]), "timeout": HOOK_SECONDS}]}
    return {event: [state] for event in STATE_EVENTS}


def hears_answers(task: dict) -> dict:
    hooks = json.loads(task["hooks"]) if task.get("hooks") else state_hooks()
    return {**task, "hooks": _quoted(with_messages(hooks))}


def takes_messages(task: dict) -> dict:
    return {**hears_answers(task), "system": "\n".join(text for text in (task.get("system"), bring.TOLD) if text)}


def with_messages(hooks: dict[str, list[dict]]) -> dict[str, list[dict]]:
    added = bring.hooks(_program(), WATCH_SECONDS)
    added["PermissionRequest"].append({"matcher": question_box.TOOL, "hooks": [{"type": "command", "command": f"{shlex.join([_program(), *QUESTION])} || exit 0", "timeout": WATCH_SECONDS}]})
    return joined(hooks, added)


def joined(before: dict[str, list[dict]], added: dict[str, list[dict]]) -> dict[str, list[dict]]:
    found = {}
    for event, more in added.items():
        old = before.get(event) or []
        ours = [_any_program(each) for each in more]
        kept = [each for each in old if each in more or _any_program(each) not in ours]
        found[event] = [*kept, *(each for each in more if each not in old)]
    return before | found


def _any_program(entry: object) -> object:
    try:
        return {**entry, "hooks": [{**each, "command": _after_program(each["command"])} for each in entry["hooks"]]}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return entry


def _after_program(command: str) -> str:
    program = shlex.split(command)[0]
    start = f"{shlex.quote(program)} "
    return command.removeprefix(start) if Path(program).name in NAMES and command.startswith(start) else f"other {command}"


def shipped_parts(folder: Path) -> dict[str, list[str]]:
    texts = [built_in(kind) or "" for kind in SHIPPED]
    try:
        hooks = [task("claude", {"agent": ORCHESTRATOR}, folder)["hooks"]]
    except (SourceError, OSError, ValueError):
        hooks = []
    hooks += [_quoted(with_messages(before)) for before in (*map(json.loads, hooks), state_hooks())]
    return {"texts": texts, "hooks": hooks, "agents": [_overseer(built_in(OVERSEER) or "")["agents"]]}


def programs() -> list[str]:
    own = _program()
    return [own, *(str(Path(own).with_name(name)) for name in NAMES)]


def _program() -> str:
    if Path(sys.argv[0]).name in NAMES:
        return os.path.abspath(sys.argv[0])
    return shutil.which(own_program()) or own_program()


def _hook(*words: str) -> dict[str, str]:
    return {"type": "command", "command": f"{shlex.join([_program(), *words])} || exit 2"}


def _overseer(text: str) -> dict[str, str]:
    seat, guard = _hook("overseer", "hook"), _hook("overseer", "guard")
    hooks = {"SessionStart": [{"hooks": [seat]}], "PreToolUse": [{"matcher": "*", "hooks": [seat, guard]}]}
    about = ABOUT.search(_shipped(OVERSEER)["head"])["text"]
    return {"agent": OVERSEER, "agents": _quoted({OVERSEER: {"description": about, "prompt": text, "hooks": hooks}})}


@contextlib.contextmanager
def one_start(kind: str | None, in_cockpit: bool = False, agent: str | None = None) -> Iterator[None]:
    kinds = ((kind or "").casefold(), (agent or "").casefold())
    repo = _repo_of_a_worker() if WORKER in kinds else None
    if ORCHESTRATOR not in kinds and repo is None:
        yield
        return
    place = _place(_home(repo) if repo else None)
    with _start_lock(place):
        if repo:
            _one_worker(repo, in_cockpit)
        else:
            _one_orchestrator(in_cockpit)
        _hold(place)
    try:
        yield
    finally:
        with _start_lock(place):
            place.unlink(missing_ok=True)


@contextlib.contextmanager
def kept(session: Session, again: bool = False, before: tuple[str, ...] = (), known: str | None = None) -> Iterator[None]:
    place = _place_of(session, known)
    if place is None:
        yield
        return
    with _start_lock(place):
        if _holder(place) not in (None, session.pid):
            raise SourceError(f"{session.name} did not restart: another session starts now in its role. Look at the sessions first: steer needs")
        if again and place == _place():
            _one_orchestrator()
        elif again:
            _one_worker(decide_repo.repo_root(Path(session.place)), before=before)
        _hold(place)
    try:
        yield
    finally:
        with _start_lock(place):
            place.unlink(missing_ok=True)


def beside(session: Session, known: str) -> list[str]:
    if known != WORKER:
        return []
    try:
        home = _home(decide_repo.repo_root(Path(session.place)))
        return sorted({mark for each in _workers(home, _projects(home)) if each.id != session.id for mark in _marks(each)})
    except SourceError:
        return []


def _marks(session: Session) -> set[str]:
    began = seat.started(session.pid) if session.pid else None
    return {f"{session.tool} {session.id or session.name}", *([f"process {session.pid} {began}"] if began is not None else [])}


def single(session: Session) -> str:
    start = _start_of(session, _starts())
    if session.name == "Orchestrator" or _role_of(session, start, []) == ORCHESTRATOR:
        return ORCHESTRATOR
    home = _git_folder_of(Path(session.place))
    return WORKER if home and _role_of(session, start, _projects(home)) == WORKER else ""


def _place_of(session: Session, known: str | None = None) -> Path | None:
    held = single(session) if known is None else known
    if held == ORCHESTRATOR:
        return _place()
    home = _git_folder_of(Path(session.place)) if held == WORKER else None
    if held == WORKER and home is None and Path(session.place).is_dir():
        raise SourceError(f"STEER-IT cannot read the repository of {session.name}")
    return _place(home) if home else None


def _repo_of_a_worker() -> Path | None:
    try:
        return decide_repo.repo_root(Path.cwd())
    except SourceError:
        return None


def _place(project: Path | None = None) -> Path:
    return state_folder() / (WORKER_STARTING.format(project=hashlib.sha256(os.fsencode(project)).hexdigest()[:16]) if project else STARTING)


@contextlib.contextmanager
def _start_lock(place: Path) -> Iterator[None]:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(place.with_name(f"{place.name}.lock"), "a", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _hold(place: Path | None = None) -> None:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(place or _place(), "w", encoding="utf-8", opener=private) as file:
        json.dump({"pid": os.getpid(), "pid_start": seat.started(os.getpid())}, file)


def _starts_now(place: Path | None = None) -> bool:
    return _holder(place or _place()) is not None


def _holder(place: Path) -> int | None:
    try:
        held = json.loads(place.read_text(encoding="utf-8"))
        pid = int(held["pid"])
        found = seat.runs(pid, held["pid_start"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if found == seat.UNKNOWN:
        raise SourceError(f"STEER-IT cannot tell if the last start in this role still goes on (process {pid}), so it starts nothing. Look at the sessions first: steer needs")
    return pid if found == seat.RUNS else None


def _one_orchestrator(in_cockpit: bool = False) -> None:
    if session := other_orchestrator():
        named = (privacy.seen(session).id[:8] or privacy.unnamed(session)) if in_cockpit else session.id[:8]
        raise SourceError(
            f"steer start refuses --role orchestrator: a live Orchestrator session holds that role ({named}); "
            "send the request to it instead of starting a second one"
        )
    if _starts_now():
        raise SourceError("steer start refuses --role orchestrator: another Orchestrator starts now or waits for its first message; use that session instead of starting a second one")


def other_orchestrator(but: str = "") -> Session | None:
    starts, known = _starts(), role_holder.known()
    for session in _live(ORCHESTRATOR):
        if but and session.tool == "claude" and session.id == but:
            continue
        reserved = session.tool == "claude" and (session.name == "Orchestrator" or session.id == known)
        if reserved or _role_of(session, _start_of(session, starts), []) == ORCHESTRATOR:
            return session
    return None


def _live(kind: str = WORKER) -> list[Session]:
    sessions = []
    problems = []
    for tool in needs.TOOLS:
        name = tool.__name__.rpartition(".")[2]
        try:
            sessions += claude.live_identities() if tool is claude else tool.read()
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


def _home(repo: Path) -> Path:
    try:
        return _git_folder(repo)
    except OSError as error:
        raise SourceError(UNREAD.format(name=type(error).__name__)) from None


def _projects(home: Path) -> list[str]:
    root = needs.workspace_of(home.parent)
    return [*(needs.projects_of(root) if root else []), home.parent.name if home.name == ".git" else home.name.removesuffix(".git")]


def _one_worker(repo: Path, in_cockpit: bool = False, before: tuple[str, ...] = ()) -> None:
    home = _home(repo)
    projects = _projects(home)
    name = projects[-1]
    held = [session for session in _workers(home, projects) if _marks(session).isdisjoint(before)]
    if held:
        raise SecondWorker(needs.visible(SECOND_WORKER.format(repo=name, names=", ".join(privacy.name_of(session) if in_cockpit else session.name for session in held))), held)
    if _starts_now(_place(home)):
        raise SourceError(needs.visible(WORKER_STARTS.format(repo=name)))


def _workers(home: Path, projects: list[str]) -> list[Session]:
    starts = _starts()
    held = []
    for session in _live():
        start = _start_of(session, starts)
        known = str(start.get("folder") or "")
        place = known if session.tool == "codex" and os.path.isabs(known) or not os.path.isabs(session.place) else session.place
        if os.path.isabs(place) and _git_folder_of(Path(place)) == home and _role_of(session, start, projects) == WORKER:
            held.append(session)
    return held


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
    process = (codex.process(session.id) if session.id else session.pid) if mine else None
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
