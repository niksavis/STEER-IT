import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from steer_it import brief, decide_text, facts, goal, goal_request, order, register, report, resolver, seen
from steer_it.session import SourceError, ledger_write

TIMEOUT = 30
LIMIT = 4096
TEXT_MAX = 600
PENDING = 2
REPLY_KEYS = frozenset({"state", "digest", "source", "at", "words"})
STATES = ("confirmed", "pending", "refused")
TOOLS = ("gh", "git", "basicly")
BANNED = ("true", "echo")
SHELL = re.compile(r"[;&|<>`$()\\]")
BREAKS = ("Cc", "Zl", "Zp")
UNSEEN = ((0x34F, 0x34F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xE0000, 0xE0FFF))
SECTION = "## Repository goals"
ANCHOR = re.compile(r"\(anchor: (" + register.RECORD_ID.pattern + r")\)")
NAMED = re.compile(r"(?<![\w.-])" + register.RECORD_ID.pattern + r"(?![\w-])")
USAGE = "steer goal set --repo NAME --goal TEXT --proof COMMAND [--replace] [--by-orchestrator]"
BY_ORCHESTRATOR = "Orchestrator ("
OWNER = "the owner in a terminal"
YES, NO = ("yes", "y"), ("no", "n")
UNREADABLE = (SourceError, OSError, ValueError, subprocess.SubprocessError)


class Pending(SourceError):
    pass


class Stopped(Pending):
    pass


class Held(SourceError):
    pass


class Refused(SourceError):
    pass


class Unfit(SourceError):
    pass


@dataclass(frozen=True)
class Ready:
    root: Path
    tracker: goal.Ledger
    target: str
    anchors: str
    repo: str
    day: str
    text: str
    proof: str
    replaces: str
    replaced: dict[str, str]
    digest: str
    program: str


def check(repo: str, goal_text: str, proof: str, replace: bool) -> int:
    try:
        ready = _prepare("check", repo, goal_text, proof, replace)
        if ready.program:
            _program(ready.root, ready.program)
        if ready.anchors:
            _required(ready, "check")
    except UNREADABLE as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    tail = f" replaces {ready.replaces}" if ready.replaces else ""
    print(f"goal check passed for {ready.repo} on {ready.day}{tail}; no goal was written\nDigest: {ready.digest}\nnext: {USAGE}")
    return 0


def put(repo: str, goal_text: str, proof: str, replace: bool, by_orchestrator: bool) -> int:
    try:
        ready = _prepare("set", repo, goal_text, proof, replace, by_orchestrator)
        ledger_write(ready.root)
        scan = report._scanner()
        if by_orchestrator:
            answer = _by_orchestrator(ready)
        elif ready.program:
            answer = _confirmed(ready)
            _unchanged(ready, "set")
        else:
            answer = _asked(ready, "set", scan)
        print(_written(ready, answer, scan))
        if not goal_request.in_agent():
            return _ended(0, goal_request.settle, ready.root, ready.day, ready.repo)
    except Held as held:
        print(held)
    except Pending as error:
        print(f"steer: {error}", file=sys.stderr)
        return PENDING
    except UNREADABLE as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def confirm() -> int:
    try:
        if goal_request.in_agent():
            raise SourceError(f"{goal_request.CONFIRM} refuses inside a coding agent: only the owner confirms a goal. Run it yourself, in a terminal in the workspace")
        _terminal(goal_request.CONFIRM)
        root, day = resolver.workspace(Path.cwd()), _now().date().isoformat()
        goal_request.tidy(day)
        found = goal_request.waiting(root, day)
    except UNREADABLE as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    if not found:
        print(f"No goal waits for you in {root.name}.")
    codes = [0]
    for request in found:
        try:
            codes.append(_answered(request))
        except Stopped as error:
            print(f"\nsteer: {error}", file=sys.stderr)
            return PENDING
    return max(codes)


def _answered(request: goal_request.Request) -> int:
    try:
        ready = _prepare("confirm", request.repo, request.goal, request.proof, request.replace)
        if ready.digest != request.digest:
            raise Unfit(f"the request for {ready.repo} does not match its digest, so no goal was written. Let the Orchestrator ask again")
        ledger_write(ready.root)
        scan = report._scanner()
        print(_written(ready, _asked(ready, "confirm", scan, request.asked_by), scan))
    except Held as held:
        print(held)
        return _ended(0, goal_request.drop, request)
    except Stopped:
        raise
    except Pending as error:
        print(f"steer: {error}", file=sys.stderr)
        return PENDING
    except Refused as error:
        print(f"steer: {error}", file=sys.stderr)
        return _ended(0, goal_request.refuse, request)
    except (Unfit, goal.Flagged) as error:
        print(f"steer: {error}\nThis request does not wait any longer.", file=sys.stderr)
        return _ended(1, goal_request.drop, request)
    except UNREADABLE as error:
        print(f"steer: {error}\nThis request still waits. Run {goal_request.CONFIRM} again", file=sys.stderr)
        return 1
    return _ended(0, goal_request.settle, ready.root, ready.day, ready.repo)


def _ended(code: int, step: Callable[..., None], *given: object) -> int:
    try:
        step(*given)
    except OSError as error:
        print(f"steer: the kept request could not be changed ({type(error).__name__}), so it can show again", file=sys.stderr)
        return 1
    return code


def _terminal(command: str) -> None:
    if not goal_request.terminal():
        raise SourceError(f"{command} asks the owner, so it needs a terminal. Run it yourself, in a terminal in the workspace")


def _asked(ready: Ready, action: str, scan: goal.Scan, asked_by: str = "") -> tuple[str, str, str]:
    if ready.anchors:
        _required(ready, action)
    if not (_shows(ready.text) and _shows(ready.proof)):
        raise Unfit(f"the goal for {ready.repo} holds characters that a terminal does not show; write it again without them. No goal was written")
    goal._scan(f"{ready.text}\n{ready.proof}", scan)
    if goal_request.in_agent():
        given = {"root": str(ready.root), "day": ready.day, "repo": ready.repo, "goal": ready.text, "proof": ready.proof, "replace": bool(ready.replaces), "digest": ready.digest}
        goal_request.keep(given, _now().isoformat(timespec="seconds"))
        raise Pending(f"the owner has not confirmed this goal yet; no goal was written. The owner runs this in a terminal in the workspace: {goal_request.CONFIRM}. Then run the same command again")
    _terminal(f"steer goal {action}")
    print("\n".join([
        f"Goal of {ready.day} for {ready.repo}",
        f"  Goal:     {ready.text}",
        f"  Proof:    {ready.proof}",
        *([f"  Replaces: {seen.clean(ready.replaced.get('Goal', ready.replaces), TEXT_MAX)}"] if ready.replaces else []),
        *([f"  Asked by: {seen.clean(asked_by, 80)}"] if asked_by else []),
        f"  Digest:   {ready.digest}",
    ]))
    try:
        said = goal_request.ask("Is this the goal? yes or no: ")
    except KeyboardInterrupt:
        raise Stopped(f"you stopped before an answer for {ready.repo}; no goal was written") from None
    if said in NO:
        raise Refused(f"you refused the goal for {ready.repo}; no goal was written")
    if said not in YES:
        raise Pending(f"that was not yes or no, so the goal for {ready.repo} still waits; no goal was written")
    _unchanged(ready, action)
    return OWNER, _now().isoformat(timespec="seconds"), said


def _shows(text: str) -> bool:
    return text.isprintable() and not any(first <= ord(each) <= last for each in text for first, last in UNSEEN)


def _unchanged(ready: Ready, action: str) -> None:
    if _prepare(action, ready.repo, ready.text, ready.proof, bool(ready.replaces)).digest != ready.digest:
        raise Unfit(f"the day or the goal of {ready.repo} changed while the question was open; no goal was written. Set the goal again")


def _written(ready: Ready, answer: tuple[str, str, str], scan) -> str:
    source, at, words = answer
    tail = f" replaces {ready.replaces}" if ready.replaces else ""
    note = "\n".join([
        f"[goal {ready.day} {ready.repo}{tail}]",
        f"Goal: {ready.text}",
        f"Proof: {ready.proof}",
        f"Digest: {ready.digest}",
        f"Confirmed: {source} at {at}",
        f"Words: {words}",
    ])
    if len(note.encode("utf-8")) > LIMIT:
        raise SourceError(f"the goal entry is over the tracker limit of {LIMIT} bytes; no goal was written")
    goal._scan(note, scan)
    ready.tracker.comment(ready.target, note)
    return note


def digest(repo: str, day: str, text: str, proof: str, replaces: str) -> str:
    return hashlib.sha256(json.dumps([repo, day, text, proof, replaces]).encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _prepare(action: str, repo: str, text: str, proof: str, replace: bool, by_orchestrator: bool = False) -> Ready:
    root = resolver.workspace(Path.cwd())
    program = "" if action == "confirm" else resolver.setting(root, "goal", "confirm")
    if program or by_orchestrator or (goal_request.in_agent() and not facts._codex_or_copilot()):
        decide_text.session_line(command=f"steer goal {action}")
    anchors = resolver.setting(root, "goal", "record")
    if not anchors and (program or by_orchestrator):
        raise SourceError(f'{resolver.FILE} has no goal record. Write record = "ID" under [goal]: the record whose section {SECTION!r} names the anchors')
    try:
        goal.check_repo(root, repo, USAGE)
    except SourceError as error:
        raise Unfit(str(error)) from None
    text = _line("--goal", text)
    proof = _proof(proof, repo)
    day = _now().date().isoformat()
    tracker = goal.Ledger(root)
    target = goal.find(tracker)
    event, held = _held(goal.notes_of(tracker.show(target)), day, repo)
    if event and not program and not by_orchestrator and (held.get("Goal"), held.get("Proof")) == (text, proof):
        raise Held(f"{repo} has this goal today already ({event}). {held.get('Confirmed', '')}".strip())
    if event and not replace:
        raise Unfit(f"steer goal {action} refuses: {repo} has a goal of today ({event}); one goal per repository per day. To change it, add --replace; the owner confirms the new text")
    if replace and not event:
        raise Unfit(f"steer goal {action} refuses --replace: {repo} has no goal of today to replace")
    return Ready(root, tracker, target, anchors, repo, day, text, proof, event, held, digest(repo, day, text, proof, event), program)


def _held(notes: Sequence[dict], day: str, repo: str) -> tuple[str, dict[str, str]]:
    found: tuple[str, dict[str, str]] = ("", {})
    for note in notes:
        fields = brief.today([note], day).get(repo)
        if fields is not None:
            found = (str(note.get("id", "")), fields)
    return found


def _one_line(text: str) -> bool:
    return bool(text.strip()) and not any(unicodedata.category(each) in BREAKS for each in text)


def _line(flag: str, text: str) -> str:
    flat = text.strip()
    if not _one_line(flat) or len(flat) > TEXT_MAX:
        raise Unfit(f"{flag} needs one line of 1 to {TEXT_MAX} characters with no control characters; run: {USAGE}")
    return flat


def _value(argument: str) -> str:
    return argument.partition("=")[2] if argument.startswith("-") else argument


def _proof(proof: str, repo: str) -> str:
    flat = _line("--proof", proof)
    if SHELL.search(flat):
        raise Unfit(f"--proof holds a shell operator or a substitution; give one gh, git or basicly command; run: {USAGE}")
    try:
        argv = shlex.split(flat)
    except ValueError as error:
        raise Unfit(f"--proof does not parse as a command ({error}); run: {USAGE}") from None
    tool = argv[0] if argv else ""
    if tool in BANNED:
        raise Unfit(f"--proof starts with {tool}, which proves nothing; run: {USAGE}")
    if any(_value(part).startswith(("/", "~")) or re.match("[A-Za-z]:", _value(part)) for part in argv):
        raise Unfit(f"--proof names an absolute path; the tracker redacts machine paths, so the stored proof would differ from the confirmed one; name the project instead, as git -C {repo}")
    if tool not in TOOLS:
        raise Unfit(f"--proof runs {tool or 'nothing'}; a goal proof runs gh, git or basicly; run: {USAGE}")
    if not any(f"/{_value(part).rstrip('/')}".endswith(f"/{repo}") for part in argv[1:]):
        raise Unfit(f"--proof does not name the repository {repo}; pass it as an argument, such as git -C {repo} ..., gh ... --repo OWNER/{repo} or basicly ... {repo}")
    return flat


def _program(root: Path, named: str) -> Path:
    path = root / named
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file() or not os.access(path, os.X_OK):
        raise SourceError(f"the confirmation program {named} is not a program inside the workspace; correct confirm under [goal] in {resolver.FILE}")
    return path


def _confirmed(ready: Ready) -> tuple[str, str, str]:
    program = _program(ready.root, ready.program)
    _required(ready, "set")
    argv = [str(program), "goal", "--repo", ready.repo, "--day", ready.day, "--goal", ready.text, "--proof", ready.proof]
    argv += ["--replaces", ready.replaces] if ready.replaces else []
    try:
        done = subprocess.run([*argv, "--digest", ready.digest], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except OSError as error:
        raise SourceError(f"the confirmation program cannot start: {error.strerror or type(error).__name__}; no goal was written") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"the confirmation program gave no answer in {TIMEOUT} seconds; no goal was written") from None
    if done.returncode != 0:
        raise SourceError(f"the confirmation program exited {done.returncode}: {done.stderr.strip()[:TEXT_MAX]}; no goal was written")
    return _reply(done.stdout, ready.digest)


def _reply(text: str, expected: str) -> tuple[str, str, str]:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or set(data) != REPLY_KEYS:
        raise SourceError(f"the confirmation program answered no JSON object with exactly the keys {', '.join(sorted(REPLY_KEYS))}; no goal was written")
    if data["state"] not in STATES:
        raise SourceError(f"the confirmation program answered the state {data['state']!r}; no goal was written")
    if data["state"] == "pending":
        raise Pending("the owner has not confirmed this goal yet; no goal was written. Run the same command again after the owner confirms it")
    if data["state"] == "refused":
        raise SourceError("the owner refused this goal; no goal was written")
    if data["digest"] != expected:
        raise SourceError("the confirmation program confirmed another goal text (the digest differs); no goal was written")
    at = _field(data, "at")
    try:
        datetime.fromisoformat(at)
    except ValueError:
        raise SourceError(f"the confirmation program answered the time {at!r}; no goal was written") from None
    return _field(data, "source"), at, _field(data, "words")


def _field(data: dict, key: str) -> str:
    value = data[key]
    if not isinstance(value, str) or not _one_line(value):
        raise SourceError(f"the confirmation program answered no usable {key}; it must be one line of text; no goal was written")
    return value.strip()[:TEXT_MAX]


def _by_orchestrator(ready: Ready) -> tuple[str, str, str]:
    words = _required(ready, "set --by-orchestrator")
    if ready.replaces and not ready.replaced.get("Confirmed", "").startswith(BY_ORCHESTRATOR):
        words += _met(ready, f"The owner confirms this goal: {goal.SET_GOAL.format(repo=ready.repo)}")
    session = os.environ.get(decide_text.HARNESS_ENV, "")[:8]
    return f"{BY_ORCHESTRATOR}{session})", _now().isoformat(timespec="seconds"), words[:TEXT_MAX]


def _met(ready: Ready, fix: str) -> str:
    head = f"steer goal set --by-orchestrator does not replace {ready.replaces}, a goal the owner confirmed: its proof"
    try:
        proof = _proof(ready.replaced.get("Proof", ""), ready.repo)
    except SourceError:
        raise SourceError(f"{head} is no valid gh, git or basicly command. {fix} --replace") from None
    try:
        code = subprocess.run(shlex.split(proof), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT, cwd=ready.root).returncode
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SourceError(f"{head} did not finish ({type(error).__name__}). {fix} --replace") from None
    if code != 0:
        raise SourceError(f"{head} exited {code}. {fix} --replace")
    return f"; replaces a goal of the owner whose proof exited 0: {proof}"


def _required(ready: Ready, action: str) -> str:
    head = f"steer goal {action} refuses {ready.repo}"
    try:
        held = _anchors(ready)
    except SourceError as error:
        raise SourceError(f"{head}: {error}") from None
    try:
        return _placed(ready, held)
    except SourceError as error:
        raise SourceError(f"{head}: {error}. Name a record under an anchor of {ready.anchors} in --goal; the anchors are {', '.join(sorted(held))}") from None


def _anchors(ready: Ready) -> set[str]:
    try:
        fields = ready.tracker.show(ready.anchors).get("fields")
    except UNREADABLE as error:
        raise SourceError(f"{ready.anchors} cannot be read ({error})") from None
    description = fields.get("description") if isinstance(fields, dict) else None
    _, _, rest = (description if isinstance(description, str) else "").partition(SECTION)
    held = set(ANCHOR.findall(rest.split("\n## ", 1)[0]))
    if not held:
        raise SourceError(f"{ready.anchors} names no anchor")
    return held


def _placed(ready: Ready, held: set[str]) -> str:
    ledgers = {ready.target.rsplit("-", 1)[0]: ready.root, **order.ledgers(ready.root)}
    names = [name for name in dict.fromkeys(NAMED.findall(ready.text)) if name.rsplit("-", 1)[0] in ledgers]
    if not names:
        raise SourceError("the goal names no record")
    shown = []
    for name in names:
        try:
            above = goal.Ledger(ledgers[name.rsplit("-", 1)[0]]).show(name).get("ancestors")
        except UNREADABLE:
            raise SourceError(f"{name} cannot be read in its ledger") from None
        chain = [name, *(str(each.get("id")) for each in above if isinstance(each, dict))] if isinstance(above, list) else [name]
        anchor = next((each for each in chain if each in held), None)
        if anchor is None:
            raise SourceError(f"{name} is not under an anchor of {ready.anchors} ({', '.join(sorted(held))})")
        shown.append(name if anchor == name else f"{name} ({anchor})")
    return f"every record is under an anchor of {ready.anchors}: " + ", ".join(shown)
