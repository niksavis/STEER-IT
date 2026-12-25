import ast
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from steer_it import resolver, seat
from steer_it.session import NAMES, SIZE, SourceError
from steer_it.session import NAME as SESSION_NAME

BLOCK = 2
GIT_FILE = b"gitdir:"
WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell", "Monitor"})
OTHER_TOOLS = frozenset({
    "CronCreate",
    "CronDelete",
    "CronList",
    "Glob",
    "Grep",
    "ListAgents",
    "Poll",
    "REPL",
    "Read",
    "ScheduleWakeup",
    "Skill",
    "TaskCreate",
    "TaskGet",
    "TaskList",
    "TaskOutput",
    "TaskStop",
    "TaskUpdate",
    "TodoWrite",
    "ToolSearch",
    "WebFetch",
    "WebSearch",
})
LANE_PREFIX = "overseer-"
LANES = ".worktrees"
CODE = re.compile(r"[0-9a-f]{8}")
LANE_NAME = re.compile(r"overseer-[a-z0-9][a-z0-9-]*")
RECORD = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.\d+)*")
STATE_FILES = ("memory.md", "state.json")
PART = r"(?!\.)[^/]+"
GUIDE = re.compile(r"(?:docs|changelog\.d|(?:\.basicly/core|\.claude|\.agents)/skills/[^/]+/references)" rf"(?:/{PART})*/{PART}\.md")
INSTRUCTIONS = re.compile(r"(?:.*/)?(?:claude|claude\.local|agents|agents\.override|gemini|skill)\.md", re.IGNORECASE)
PROTECTED_REFERENCE = re.compile(r".*/skills/orchestration/references/overseer\.md", re.IGNORECASE)
TEST = re.compile(r"tests/(?:.+/)?test_[^/]+\.py")
KINDS = "Markdown files in docs/, changelog.d/ and skill references except the one of the Overseer, new test files, and lines at the end of existing ones"
WEAKENS = re.compile(r"skip|xfail|pytestmark", re.IGNORECASE)
TOKEN = re.compile(
    r"(?P<op>&&|\|\||\||;)"
    r"|(?P<gap>[ \t]+(?:2>(?:&1|/dev/null)(?=[ \t|;]|&&|$))?)"
    r"|'(?P<single>[^']*)'"
    r'|"(?P<double>[^"$`\\]*)"'
    r"|(?P<bare>[A-Za-z0-9._/:@,+%=-][A-Za-z0-9._/:@,+%=#-]*)"
)
PLAIN = frozenset({
    "basename",
    "cat",
    "cut",
    "date",
    "diff",
    "dirname",
    "echo",
    "grep",
    "head",
    "jq",
    "ls",
    "pwd",
    "realpath",
    "stat",
    "tail",
    "tr",
    "true",
    "wc",
    "which",
})
RUNS_A_PROGRAM = ("--pre", "--hostname-bin")
GIT_READS = frozenset({
    "blame",
    "cat-file",
    "describe",
    "diff",
    "log",
    "ls-files",
    "ls-tree",
    "merge-base",
    "rev-list",
    "rev-parse",
    "shortlog",
    "show",
    "status",
})
GIT_WRITES_A_FILE = ("--ou", "--op", "--ext", "--te", "-O")
GIT_LISTS = {
    "branch": frozenset({"--list", "--show-current", "-a", "-r", "-v", "-vv"}),
    "fetch": frozenset({"-q", "--quiet", "origin"}),
    "worktree": frozenset({"list", "--porcelain"}),
}
GH_READS = frozenset({
    ("run", "list"),
    ("run", "view"),
    ("pr", "list"),
    ("pr", "view"),
    ("pr", "checks"),
})
ORCH_READS = (["brief"], ["doctor"], ["pace"], ["status"])
DAYS = re.compile(r"\d{1,3}")
STEER_IT_SEAT = frozenset({"check", "sleep"})
STEER_IT_READS = (["needs"], ["status"], ["pace"], ["lessons"], ["facts"], ["facts", "stale"], ["health"], ["health", "--all"], ["health", "--json"])
ORCHESTRATOR = "Orchestrator"
TRACKER_READS = frozenset({"blocked", "items", "list", "ready", "show", "stats"})
TRACKER_WRITES = frozenset({
    "child",
    "claim",
    "close",
    "comment",
    "confirm",
    "create",
    "dep",
    "mark-ready",
    "review",
    "unassign",
    "update",
})
TRACKER_CLI = ".basicly/core/kit/tracker/cli.py"
LEDGER = ".basicly/ledger"
CHECKS = frozenset({
    "agents-check",
    "build",
    "check",
    "hooks-check",
    "permissions-check",
    "skills-build",
    "skills-check",
    "styles-check",
})
STAGED = ["verify", "--mode", "staged", "--affected"]
RELAYS = ("[decision", "[approval", "[void", "[accepted", "[goal", "[exempt", "[reopen", "[standing")
OTHERS = ("[handover", "[owner", "[report")
CD = re.compile(r"/|\.\.?(?:/|$)")
ORDERS = (
    "overseer guard: the Overseer never decides and never sends an order. "
    "Draft the text and send it to the orchestrator session."
)
NOTE = "steer ledger comment ID --text TEXT"
NO_LANE = f"Write the change that you suggest on the orchestration record, from the workspace folder: {NOTE}. Or ask the Orchestrator to have a worker make it."
NO_BASICLY = f"overseer guard: basicly is not installed here. Write a note from the workspace folder: {NOTE}"
COMPLEX = (
    "overseer guard: this command is not simple enough to check. Use plain words and quoted "
    "text, joined by &&, ||, ; or |, with no redirect, variable, glob or substitution. "
    "Start the path of a cd with / or ./. Write files with the Edit and Write tools."
)


@dataclass
class Segment:
    before: str = ""
    words: list[str] = field(default_factory=list)


def segments(command: str) -> list[Segment] | None:
    found = [Segment()]
    word: str | None = None
    at = 0
    text = command.strip()
    while at < len(text):
        token = TOKEN.match(text, at)
        if token is None:
            return None
        at = token.end()
        kind = str(token.lastgroup)
        if kind not in {"op", "gap"}:
            word = (word or "") + token[kind]
            continue
        if word is not None:
            found[-1].words.append(word)
            word = None
        if kind == "op":
            found.append(Segment(before=token["op"]))
    if word is not None:
        found[-1].words.append(word)
    return found


def is_repository(folder: Path) -> bool:
    marker = folder / ".git"
    if marker.is_dir():
        return (marker / "HEAD").is_file()
    if marker.is_file():
        try:
            with marker.open("rb") as file:
                return file.read(len(GIT_FILE)) == GIT_FILE
        except OSError:
            return False
    return False


def repository(path: Path) -> Path | None:
    return next((folder for folder in (path, *path.parents) if is_repository(folder)), None)


def at_root(folder: Path) -> bool:
    try:
        root = resolver.workspace(folder)
        listed = [(root / path).resolve() for path in resolver.projects(root)]
    except SourceError:
        return False
    here = folder.resolve()
    found = repository(here)
    nested = found is not None and root in found.parents
    return here.is_relative_to(root) and not nested and not any(here.is_relative_to(project) for project in listed)


def lane(path: Path) -> Path | None:
    found = repository(path)
    if found is None or LANE_NAME.fullmatch(found.name) is None:
        return None
    if not found.parent.name.endswith(LANES) or not (found / ".git").is_file():
        return None
    marker = (found / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip()
    project = found.parent.with_name(found.parent.name.removesuffix(LANES))
    registered = (found / marker).resolve().parent == (project / ".git" / "worktrees").resolve()
    return found if registered else None


def allowed_path(name: str) -> bool:
    if PROTECTED_REFERENCE.fullmatch(name) or INSTRUCTIONS.fullmatch(name):
        return False
    return GUIDE.fullmatch(name) is not None or TEST.fullmatch(name) is not None


def _after(tool: object, tool_input: dict, before: str) -> str | None:
    if tool == "Write":
        return str(tool_input.get("content", ""))
    old = str(tool_input.get("old_string") or "")
    if tool != "Edit" or not old or old not in before:
        return None
    count = -1 if tool_input.get("replace_all") else 1
    return before.replace(old, str(tool_input.get("new_string")), count)


def _literal(node: ast.expr) -> bool:
    try:
        ast.literal_eval(node)
    except ValueError:
        return False
    return True


def _parametrize(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and ast.unparse(node.func) == "pytest.mark.parametrize" and all(_literal(value) for value in [*node.args, *(k.value for k in node.keywords)])


def _new_test(node: ast.stmt, before: str) -> bool:
    return (
        isinstance(node, ast.FunctionDef)
        and node.name.startswith("test_")
        and re.search(rf"\b{node.name}\b", before) is None
        and not node.args.defaults
        and not any(node.args.kw_defaults)
        and all(_parametrize(item) for item in node.decorator_list)
    )


def _only_adds(before: str, after: str | None) -> bool:
    if after is None or not after.startswith(before) or not before.endswith("\n"):
        return False
    added = after[len(before) :]
    try:
        nodes = ast.parse(added).body
    except SyntaxError:
        return False
    return WEAKENS.search(added) is None and all(_new_test(node, before) for node in nodes)


def _state_file(path: Path, cwd: Path) -> bool:
    try:
        root = resolver.workspace(cwd)
    except SourceError:
        return False
    own = resolver.private_folder(root.resolve(), resolver.OVERSEER)
    return path in {own / name for name in STATE_FILES}


def write_refusal(event: dict) -> str | None:
    tool_input, cwd = event["tool_input"], Path(str(event["cwd"]))
    if not isinstance(tool_input, dict):
        raise TypeError("tool_input")
    raw = str(tool_input.get("file_path") or tool_input["notebook_path"])
    if raw.startswith("~"):
        return "overseer guard: write the full path, without ~."
    path = (cwd / raw).resolve()
    if _state_file(path, cwd):
        return None
    home = lane(path.parent)
    if home is None:
        step = f"Make a lane with `basicly worktree create --record RECORD {LANE_PREFIX}NAME` and write there, or file a record." if shutil.which("basicly") else NO_LANE
        return f"overseer guard: {path} is outside your lane. {step}"
    name = path.relative_to(home.resolve()).as_posix()
    if not allowed_path(name):
        return f"overseer guard: {name} is not yours to change. You may change {KINDS}. File a record."
    if TEST.fullmatch(name) and path.exists():
        before = path.read_text(encoding="utf-8")
        if not _only_adds(before, _after(event.get("tool_name"), tool_input, before)):
            return f"overseer guard: {name} exists, so you may only add new test functions at its end."
    return None


def _commit(args: list[str], here: Path) -> str | None:
    names = args[3:]
    if args[:1] != ["-m"] or args[2:3] != ["--"] or not names or not is_repository(here):
        return (
            "overseer guard: name each file of the commit, from the top folder of your lane. "
            "Run: git commit -m 'MESSAGE' -- FILE"
        )
    for name in names:
        literal = not set(name) & set("*?[:\\") and ".." not in name.split("/")
        if not literal or str(PurePosixPath(name)) != name or not allowed_path(name):
            return f"overseer guard: {name} is not yours to commit. You may change {KINDS}."
    return None


def _git(args: list[str], here: Path, alone: bool) -> str | None:
    if args[:1] == ["-C"] and len(args) > 1:
        here, args = (here / args[1]).resolve(), args[2:]
    verb, rest = (args[0], args[1:]) if args else ("", [])
    if verb in GIT_READS and not any(arg.startswith(GIT_WRITES_A_FILE) for arg in rest):
        return None
    if verb in GIT_LISTS and rest and set(rest) <= GIT_LISTS[verb]:
        return None
    home = lane(here)
    adds = verb == "add" and all(arg == "-A" or not arg.startswith("-") for arg in rest)
    if home is not None and adds:
        return None
    if home is not None and verb == "commit" and alone:
        return _commit(rest, here)
    if verb == "commit":
        return "overseer guard: run git commit alone, in your lane, after git add in its own call."
    return f"overseer guard: git {verb} is not allowed here."


def _writes_here(args: list[str], here: Path) -> bool:
    relays = any(relay in arg.lower() for arg in args for relay in RELAYS)
    return not relays and (lane(here) is not None or at_root(here))


def _tracker(args: list[str], here: Path) -> bool:
    if len(args) < 2 or args[1] != LEDGER or any(arg.startswith("--vault") for arg in args):
        return False
    return args[0] in TRACKER_READS or (args[0] in TRACKER_WRITES and _writes_here(args, here))


def _orch(args: list[str], here: Path) -> bool:
    if args[:2] == ["state", "set"]:
        return not any(arg.startswith("--se") for arg in args)
    if args[:1] == ["report"] or args[:2] == ["pace", "note"]:
        return _writes_here(args, here)
    return args in ORCH_READS or _incidents(args[:1], args[1:])


def _incidents(head: list[str], rest: list[str]) -> bool:
    if head != ["incidents"]:
        return False
    if rest in ([], ["--help"]):
        return True
    if len(rest) == 2 and rest[0] == "--days":
        return DAYS.fullmatch(rest[1]) is not None
    return len(rest) == 1 and rest[0].startswith("--days=") and DAYS.fullmatch(rest[0][7:]) is not None


def _steer_it(args: list[str], here: Path) -> bool:
    if args[:2] == ["state", "set"]:
        return not any(arg.startswith("--se") for arg in args)
    if args in STEER_IT_READS or (len(args) == 2 and args[0] == "brief" and RECORD.fullmatch(args[1])):
        return True
    if args[:1] == ["restart"]:
        return at_root(here) and len(args) in (2, 4) and SESSION_NAME.fullmatch(args[1]) is not None and (len(args) == 2 or (args[2] == "--autocompact" and SIZE.fullmatch(args[3]) is not None))
    if args[:1] == ["ready"]:
        return len(args) == 2 and CODE.fullmatch(args[1]) is not None
    if args[:1] == ["set-aside"]:
        return len(args) == 2 and SESSION_NAME.fullmatch(args[1]) is not None
    if args[:1] == ["ledger"] and args[1:2] and (args[1] in TRACKER_READS or args[1] == "comment"):
        return not any(tag in arg.lower() for arg in args for tag in OTHERS) and _tracker([args[1], LEDGER, *args[2:]], here)
    if args[:1] == ["overseer"] and args[1:2] != [] and args[1] in STEER_IT_SEAT:
        return args[2:] in ([], ["--help"])
    if args[:2] != ["seat", "release"]:
        return False
    rest = args[2:]
    if rest in ([], ["--help"]):
        return True
    if len(rest) == 2 and rest[0] == "--handover":
        given = rest[1]
    elif len(rest) == 1 and rest[0].startswith("--handover="):
        given = rest[0].partition("=")[2]
    else:
        return False
    return seat.HANDOVER.fullmatch(given) is not None


def _basicly(args: list[str], here: Path) -> bool:
    if args[:1] == ["tracker"]:
        return args[1:2] != [] and args[1] in TRACKER_READS
    if args[:1] == ["worktree"]:
        return _lane_command(args[1:])
    return lane(here) is not None and (args == STAGED or (len(args) == 1 and args[0] in CHECKS))


def _lane_command(args: list[str]) -> bool:
    if len(args) == 2 and args[0] in {"create", "cleanup"}:
        return LANE_NAME.fullmatch(args[1]) is not None
    if len(args) != 4 or args[0] != "create":
        return False
    if args[1] == "--record":
        record, name = args[2], args[3]
    elif args[2] == "--record":
        name, record = args[1], args[3]
    else:
        return False
    return RECORD.fullmatch(record) is not None and LANE_NAME.fullmatch(name) is not None


def _allowed(words: list[str], here: Path) -> bool:
    head, args = words[0], words[1:]
    if head == "uv" and args[:1] == ["run"] and lane(here) is not None:
        return args[1:2] == ["basicly"] and _basicly(args[2:], here)
    checks = {
        "rg": lambda: not any(arg.startswith(RUNS_A_PROGRAM) for arg in args),
        "gh": lambda: tuple(args[:2]) in GH_READS,
        "orch": lambda: _orch(args, here),
        **{name: lambda: _steer_it(args, here) for name in NAMES},
        "basicly": lambda: _basicly(args, here),
        "python3": lambda: (
            args[:1] == [TRACKER_CLI] and is_repository(here) and _tracker(args[1:], here)
        ),
    }
    return head in PLAIN or (head in checks and checks[head]())


def _part_refusal(words: list[str], here: Path, alone: bool) -> str | None:
    if words[0] == "git":
        return _git(words[1:], here, alone)
    if words[0] == "orch" and words[1:2] in (["decide"], ["approve"], ["send"]):
        return ORDERS
    if _allowed(words, here):
        return None
    runs = words[0] == "basicly" or (words[0] in {"uv", "uvx"} and "basicly" in words[1:3])
    if runs and not shutil.which("basicly"):
        return NO_BASICLY
    if words[:2] == ["basicly", "tracker"] and words[2:3] and words[2] in TRACKER_WRITES:
        return (
            f"overseer guard: `basicly tracker {words[2]}` does not exist; basicly tracker only "
            f"reads. Write with the tracker CLI: python3 {TRACKER_CLI} {words[2]} {LEDGER} "
            'RECORD ..., such as python3 .basicly/core/kit/tracker/cli.py comment .basicly/ledger '
            'dev-1 "text"'
        )
    return (
        f"overseer guard: `{' '.join(words[:3])}` is not on the list of commands that the "
        "Overseer may run here. Use a read command, or work in your own lane."
    )


def shell_refusal(event: dict[str, object]) -> str | None:
    tool_input, here = event["tool_input"], Path(str(event["cwd"])).resolve()
    if event.get("tool_name") != "Bash" or not isinstance(tool_input, dict):
        return "overseer guard: the Overseer runs shell commands only with the Bash tool."
    parts = segments(str(tool_input["command"]))
    if parts is None or not all(part.words for part in parts):
        return COMPLEX
    if parts[0].words[0] == "cd":
        here = (here / parts[0].words[-1]).resolve()
        moves = len(parts) > 1 and parts[1].before == "&&" and here.is_dir()
        if len(parts[0].words) != 2 or not moves or CD.match(parts[0].words[1]) is None:
            return COMPLEX
        parts = parts[1:]
    found = (_part_refusal(part.words, here, len(parts) == 1) for part in parts)
    return next((refused for refused in found if refused is not None), None)


def send_refusal(event: dict[str, object]) -> str | None:
    tool_input = event["tool_input"]
    to = tool_input.get("to") if isinstance(tool_input, dict) else None
    return None if to == ORCHESTRATOR else ORDERS


def _durable(event: dict[str, object]) -> bool:
    tool_input = event["tool_input"]
    return not isinstance(tool_input, dict) or bool(tool_input.get("durable"))


def refusal(event: dict[str, object]) -> str | None:
    tool = event.get("tool_name")
    if tool in SHELL_TOOLS:
        return shell_refusal(event)
    if tool in WRITE_TOOLS:
        return write_refusal(event)
    if tool == "SendMessage":
        return send_refusal(event)
    if tool == "CronCreate" and _durable(event):
        return "overseer guard: a timer must end with your session. Leave out durable."
    if tool not in OTHER_TOOLS:
        return (
            f"overseer guard: the Overseer does not use the tool {tool}. "
            "Ask the orchestrator to have a worker do it."
        )
    return None


def fail_closed(_kind: type[BaseException], error: BaseException, _trace: object) -> None:
    print(f"overseer guard: the check failed ({type(error).__name__}), so the call is refused. Report it to the orchestrator.", file=sys.stderr, flush=True)
    os._exit(BLOCK)


def run() -> int:
    sys.excepthook = fail_closed
    event = json.loads(sys.stdin.read())
    message = refusal(event)
    if message is None:
        return 0
    print(message, file=sys.stderr)
    return BLOCK
