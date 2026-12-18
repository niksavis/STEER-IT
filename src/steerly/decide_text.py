import importlib
import os
import re
import shlex
import sys
from pathlib import Path

from steerly import claude
from steerly.session import SourceError

COMMAND = "steer-it decide"
ASK_FIRST = "ask-first"
PERSON_APPROVES = "person-approves"
PERSON_WINDOW = "person-window"
COUNCIL_DECIDES = "council-decides"
ITEMS = {
    "ci-edit": ASK_FIRST,
    "deployment-edit": ASK_FIRST,
    "ignore-edit": ASK_FIRST,
    "secrets-file-edit": ASK_FIRST,
    "env-file": ASK_FIRST,
    "dependency": ASK_FIRST,
    "network-call": ASK_FIRST,
    "cleanup-delete": ASK_FIRST,
    "push": ASK_FIRST,
    "tag": ASK_FIRST,
    "release": ASK_FIRST,
    "docs-deploy": ASK_FIRST,
    "deploy": PERSON_APPROVES,
    "reversible-delete": PERSON_APPROVES,
    "permission-prompt": PERSON_WINDOW,
    "classifier-refusal": PERSON_WINDOW,
    "test-weakening": COUNCIL_DECIDES,
    "gate-weakening": COUNCIL_DECIDES,
    "hook-weakening": COUNCIL_DECIDES,
    "gate-exception": COUNCIL_DECIDES,
    "gate-bypass": COUNCIL_DECIDES,
    "hook-bypass": COUNCIL_DECIDES,
    "irreversible-destruction": PERSON_WINDOW,
    "private-data-exposure": PERSON_WINDOW,
    "rule-change": PERSON_APPROVES,
    "settings-file-edit": PERSON_APPROVES,
}
ROUTE = {
    ASK_FIRST: "an ask-first item; the orchestrator decides it with steer-it decide",
    PERSON_APPROVES: "an item the person approves in the orchestrator window; assign it to the person as a board task, then relay it with orch approve --board-task ID",
    COUNCIL_DECIDES: "a test, gate or hook change; the orchestrator decides it with steer-it decide --council, or the person approves it for one use with orch approve --words",
    PERSON_WINDOW: "an item that stays with the person in the worker's own window; no approval or decision covers it",
}
RISK_SEPARATOR = "=>"
RISK_EXAMPLE_CHECK = "gh run watch --exit-status"
RISK_EXAMPLE = f"--action 'git push origin main\n{RISK_EXAMPLE_CHECK}' --risk 'red CI {RISK_SEPARATOR} {RISK_EXAMPLE_CHECK}'"
EXAMPLE_HEAD = (
    "steer-it decide --item push --repo app --rule 'The orchestrator decides ask-first items.' --rule-date 2026-11-18 "
    f"--reason 'the lane passed its checks' --condition 'CI is green on the pushed commit' --proof '{RISK_EXAMPLE_CHECK}' --if-proof-fails 'revert the push and report it'"
)
FACTS = "Facts it rests on:"
ORCHESTRATOR = "Orchestrator"
HARNESS_ENV = "CLAUDE_CODE_SESSION_ID"
SESSION_LINE = "Session: Orchestrator ({short})"
PULL_REQUEST = re.compile(r"\b(?:pull request|PR)\s*#?(\d+)", re.IGNORECASE)
HEADS = "refs/heads/"


def require_class(item: str) -> str:
    if item not in ITEMS:
        raise SourceError(f"unknown item {item!r}; name one of: {', '.join(sorted(ITEMS))}")
    found = ITEMS[item]
    if found not in (ASK_FIRST, COUNCIL_DECIDES):
        raise SourceError(f"{COMMAND} refuses {item!r}: it is {ROUTE[found]}")
    return found


def council(item: str, given: str) -> str:
    if ITEMS[item] == COUNCIL_DECIDES and not given.strip():
        raise SourceError(f'{COMMAND} refuses {item!r} without --council: name the council run that decided it (at least three blind voters) and its result, "<run id>: <result>"')
    return given.strip()


def local_sets(text: str, label: str, refusal) -> None:
    for line in text.splitlines():
        if found := refusal(line):
            raise SourceError(f"{COMMAND} refuses {label}: it names a local test set ({found}); a decision never orders one: {_allowed()}")


def risks(raw: list[str], action: str) -> list[tuple[str, str]]:
    lines = {line.strip() for line in action.splitlines() if line.strip()}
    parsed, problems = [], []
    for entry in raw:
        risk, separator, check = entry.partition(RISK_SEPARATOR)
        risk, check = risk.strip(), check.strip()
        if not separator or not risk or not check:
            problems.append(f"risk {entry!r} names no check")
        elif check not in lines:
            problems.append(f"risk {risk!r} maps to no check line of the action; add {check!r} as a line of --action")
        else:
            parsed.append((risk, check))
    if problems:
        raise SourceError(
            f"{COMMAND} refuses --risk: {'; '.join(problems)}. Write each risk as 'RISK {RISK_SEPARATOR} CHECK', where CHECK is also one line of --action, "
            f"or drop the risk. Example that passes: {EXAMPLE_HEAD} {RISK_EXAMPLE}"
        )
    return parsed


def pr_head(action: str, head: str, base: str = "") -> None:
    named = PULL_REQUEST.search(action)
    lines = [line.strip() for line in action.splitlines()]
    pushed = [(n, ref) for n, line in enumerate(lines) for ref in _pushed(line)]
    if named is None or not pushed:
        return
    number = named.group(1)
    if not head.strip():
        raise SourceError(f"{COMMAND} refuses a push to pull request {number} without --pr-head: run gh pr view {number} --json headRefName and give that branch as --pr-head")
    merged = [n for n, line in enumerate(lines) if _merged(line) == number]

    def allowed(at: int, ref: str) -> bool:
        return ref == head.strip() or (bool(base.strip()) and ref == base.strip() and any(n < at for n in merged))

    wrong = sorted({ref for at, ref in pushed if not allowed(at, ref)})
    if wrong:
        raise SourceError(
            f"{COMMAND} refuses the push of {', '.join(wrong)}: pull request {number} has the head branch {head.strip()}; push to that branch. "
            f"To decide the merge and the base push in the same action, give --pr-base BASE (gh pr view {number} --json baseRefName) and put gh pr merge {number} "
            "on a line before git push origin BASE in --action, never in --reason"
        )


def session_line(environ: dict[str, str] | None = None, entries=None, command: str = COMMAND) -> str:
    session = (environ if environ is not None else os.environ).get(HARNESS_ENV, "")
    found = [entry for entry in (entries if entries is not None else claude._entries()) if session and entry.get("sessionId") == session]
    name = found[0].get("name") if found else None
    if name != ORCHESTRATOR:
        who = f"the session named {name!r}" if name else "an unregistered session"
        raise SourceError(f"{command} runs only in the session named {ORCHESTRATOR}; this is {who}. Send the request to the Orchestrator")
    return SESSION_LINE.format(short=session[:8])


def local_refusal(root: Path):
    hooks = root / ".basicly" / "core" / "hooks"
    if not (hooks / "local_runs.py").is_file():
        raise SourceError(f"{hooks / 'local_runs.py'} is missing, so steer-it decide cannot check for local test sets. Install the basicly hooks, then run it again")
    if str(hooks) not in sys.path:
        sys.path.insert(0, str(hooks))
    return importlib.import_module("local_runs").refusal


def _allowed() -> str:
    module = sys.modules.get("local_runs")
    return getattr(module, "ALLOWED", "run the one test file you changed; CI runs the full suite on the pull request")


def _words(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        return []


def _pushed(line: str) -> list[str]:
    words = _words(line)
    if "push" not in words or not words or words[0] != "git":
        return []
    after = [w for w in words[words.index("push") + 1 :] if not w.startswith("-")]
    refs = after[1:] if len(after) > 1 else []
    return [ref.rsplit(":", 1)[-1].removeprefix(HEADS) for ref in refs]


def _merged(line: str) -> str:
    words = _words(line)
    if words[:3] != ["gh", "pr", "merge"]:
        return ""
    return next((word for word in words[3:] if word.isdigit()), "")
