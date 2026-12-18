import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from steerly import decide_premise, decide_repo, decide_text, goal, order, report, resolver
from steerly.session import SourceError

ASK = "ask the Orchestrator for a new relay"
ACTION = "Exact action:"
PROJECT_RECORD = "Project record:"
UNTIL_LANDED = "Good for this exact diff until it lands; any change to the diff voids it."
VALID_FOR_MINUTES = 60
EARLY = timedelta(minutes=5)
ENDS = (
    "Risks and their checks:",
    "Reason:",
    "Condition:",
    "Proof command:",
    "If the proof fails:",
    "Council run:",
    "Exact diff (sha256 ",
    "Good for ",
    UNTIL_LANDED,
)
KINDS = {"[decision ": "decision", "[approval ": "approval"}
AUTHORITY = {"decision": "Rule that lets the orchestrator decide ask-first items (", "approval": "The person's words at "}
VOID = "[void "
VALID_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}")
RULE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
ACCEPTED = "[accepted "


def check(text: str, record: str, repo: str, action: str, notes: list[dict], now: datetime) -> tuple[str, str | None]:
    lines = [line.rstrip() for line in text.strip().splitlines()]
    head = lines[0] if lines else ""
    kind = next((name for mark, name in KINDS.items() if head.startswith(mark)), None)
    if kind is None:
        raise _refuse("the text is not a relayed decision or approval")
    if not any(line.startswith(AUTHORITY[kind]) for line in lines):
        raise _refuse(f"the {kind} names no {'rule and its date' if kind == 'decision' else 'words'}")
    when = _stamp(head, kind, lines)
    why = voided(notes, when.isoformat())
    if why is not None:
        raise _refuse(f"the relay of {when.isoformat()} was voided: {why}")
    head_lines = lines[: lines.index(ACTION)] if ACTION in lines else lines
    if _value(head_lines, PROJECT_RECORD) != record.strip():
        _same("record", _value(lines, "Record:"), record)
    _same("target repository", _value(lines, "Target repository:"), repo)
    _same("exact action", _action(lines), action)
    if UNTIL_LANDED in lines:
        return f"accepted {kind} for {record} in {repo}: good for this exact diff until it lands", None
    until = when + timedelta(minutes=VALID_FOR_MINUTES)
    if when - now > EARLY:
        raise _refuse(f"the stamp {when.isoformat()} is in the future")
    if now > until:
        raise _refuse(f"it expired at {until.isoformat(timespec='minutes')}")
    first = claimed(notes, when.isoformat())
    if first is not None:
        raise _refuse(f"the relay of {when.isoformat()} was already accepted at {first}")
    ends = until.isoformat(timespec="minutes")
    return f"accepted {kind} for {record} in {repo}: good for one use until {ends}", f"{ACCEPTED}{when.isoformat()}] {record} {repo}"


def voided(notes: list[dict], stamp: str) -> str | None:
    found = None
    for note in notes:
        first = str(note.get("text", "")).split("\n", 1)[0]
        if first.startswith(f"{VOID}{stamp}] "):
            found = first[len(f"{VOID}{stamp}] ") :].strip()
    return found


def claimed(notes: list[dict], stamp: str) -> str | None:
    for note in notes:
        if str(note.get("text", "")).startswith(f"{ACCEPTED}{stamp}]"):
            return str(note.get("at", "")) or str(note.get("id", ""))
    return None


def accept(record: str, repo: str, action: str, file: str, ledger: goal.Open = goal.Ledger, scan: goal.Scan | None = None, now: datetime | None = None, workspace: Path | None = None) -> int:
    try:
        text = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
        root = workspace or resolver.workspace(Path.cwd())
        tracker = ledger(root)
        target = goal.find(tracker)
        said, use = check(text, record, repo, action, goal.notes_of(tracker.show(target)), now or datetime.now(UTC))
        if use is not None:
            goal._scan(use, scan or report._scanner(root))
            tracker.comment(target, use)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    print(said)
    return 0


def decide(item: str, record: str | None, project_record: str, repo: str, action: str, rule: str, rule_date: str, reason: str, condition: str, proof: str, if_proof_fails: str, ledger: goal.Open = goal.Ledger, scan: goal.Scan | None = None, now: datetime | None = None, workspace: Path | None = None, council: str = "", risk: list[str] | None = None, pr_head: str = "", pr_base: str = "", fact: list[str] | None = None, environ: dict[str, str] | None = None, entries: list[dict] | None = None, refusal=None, git_diff: str = "", git_diff_in: Path | None = None, which: decide_repo.Which | None = None, probe: decide_repo.Probe | None = None, parents: decide_repo.Parents | None = None, read: decide_premise.Read | None = None, hook: decide_premise.Hook | None = None, repository: Path | None = None) -> int:
    try:
        session = decide_text.session_line(environ, entries)
        root = workspace or resolver.workspace(Path.cwd())
        decide_repo.landing(item, action)
        folder = decide_repo.checkout(repo, repository or decide_repo.repo_root(Path.cwd()))
        decide_repo.runnable(action, folder, which or decide_repo.shutil.which, probe or decide_repo.probe)
        decide_repo.revert(action, folder, parents or decide_repo.parents)
        decide_premise.premise(action, folder, read)
        decide_premise.commit_dry(action, folder, environ if environ is not None else os.environ, hook)
        decide_repo.paired(git_diff, git_diff_in)
        given = {"item": item, "repo": repo, "action": action, "rule": rule, "rule-date": rule_date, "reason": reason, "condition": condition, "proof": proof, "if-proof-fails": if_proof_fails}
        _complete(given, "steer-it decide")
        refuse = refusal or decide_text.local_refusal(root)
        decide_text.local_sets(action, "--action", refuse)
        decide_text.local_sets(proof, "--proof", refuse)
        if not RULE_DATE.fullmatch(rule_date.strip()):
            raise SourceError("steer-it decide refuses --rule-date: write it as YYYY-MM-DD")
        decide_text.require_class(item)
        ran = decide_text.council(item, council)
        if ran:
            given["council"] = ran
        if project_record.strip():
            given["project-record"] = project_record
        facts = list(fact or [])
        given.update({f"fact {n}": each for n, each in enumerate(facts, 1)})
        _no_placeholder(given, "steer-it decide")
        parsed = decide_text.risks(list(risk or []), action)
        decide_text.pr_head(action, pr_head, pr_base)
        computed = decide_repo.git_diff(git_diff, git_diff_in)
        tracker = ledger(root)
        target = record or goal.find(tracker)
        stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
        text = "\n".join([
            f"[decision {stamp}] Orchestrator decision on an ask-first item.",
            session,
            f'Rule that lets the orchestrator decide ask-first items ({rule_date.strip()}): "{rule}"',
            f"Entry stamp: {stamp}",
            f"Record: {target}",
            *([f"{PROJECT_RECORD} {project_record.strip()}"] if project_record.strip() else []),
            f"Item: {item}",
            f"Target repository: {repo}",
            ACTION,
            action,
            *(["Risks and their checks:", *(f"- risk: {each}; check: {check}" for each, check in parsed)] if parsed else []),
            *computed,
            f"Reason: {reason}",
            *([decide_text.FACTS, *(f"- {each}" for each in facts)] if facts else []),
            *([f"Pull request head: {pr_head.strip()}"] if pr_head.strip() else []),
            *([f"Pull request base: {pr_base.strip()}"] if pr_base.strip() else []),
            f"Condition: {condition}",
            f"Proof command: {proof}",
            f"If the proof fails: {if_proof_fails}",
            *([f"Council run: {ran}"] if ran else []),
            f"Good for one use, within {VALID_FOR_MINUTES} minutes of {stamp}.",
        ])
        goal._scan(text, scan or report._scanner(root))
        tracker.comment(target, text)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    print(text)
    return 0


def void(stamp: str, reason: str, record: str | None, ledger: goal.Open = goal.Ledger, scan: goal.Scan | None = None, workspace: Path | None = None) -> int:
    try:
        if not VALID_STAMP.fullmatch(stamp.strip()):
            raise SourceError(f"steer-it void refuses --stamp {stamp!r}: give the entry stamp of the relay, as in 2026-11-28T12:38:42+00:00")
        if not reason.strip():
            raise SourceError("steer-it void refuses an empty --reason: name the fact that changed")
        root = workspace or resolver.workspace(Path.cwd())
        tracker = ledger(root)
        target = goal.find(tracker)
        holder = record or target
        if stamp.strip() not in _stamps(goal.notes_of(tracker.show(holder))):
            raise SourceError(f"steer-it void refuses --stamp {stamp.strip()!r}: {holder} holds no decision or approval with it; copy the stamp from the first line of the relay, and name another record that holds it with --record")
        text = f"{VOID}{stamp.strip()}] {' '.join(reason.split())}"
        goal._scan(text, scan or report._scanner(root))
        tracker.comment(target, text)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    print(text)
    return 0


def _stamps(notes: list[dict]) -> set[str]:
    found = set()
    for note in notes:
        head, *lines = str(note.get("text", "")).split("\n")
        kind = next((name for mark, name in KINDS.items() if head.startswith(mark)), None)
        if kind and "]" in head and any(line.startswith(AUTHORITY[kind]) for line in lines):
            try:
                found.add(datetime.fromisoformat(head.split(" ", 1)[1].split("]", 1)[0]).isoformat())
            except ValueError:
                continue
    return found


def _complete(given: dict[str, str], command: str) -> None:
    missing = [name for name, value in given.items() if not (value or "").strip()]
    if missing:
        raise SourceError(f"{command} refuses an incomplete message; give {', '.join(f'--{name}' for name in missing)}")


def _no_placeholder(given: dict[str, str], command: str) -> None:
    for name, value in given.items():
        if hit := order.PLACEHOLDER.search(value or ""):
            raise SourceError(f"{command} refuses --{name}: it holds the placeholder {hit.group(0)!r}; send only a complete, checked text")


def _refuse(why: str) -> SourceError:
    return SourceError(f"steer-it accept refuses: {why}; {ASK}")


def _value(lines: list[str], label: str) -> str | None:
    found = next((line for line in lines if line.startswith(label)), None)
    return found[len(label) :].strip() if found is not None else None


def _action(lines: list[str]) -> str | None:
    if ACTION not in lines:
        return None
    body: list[str] = []
    for line in lines[lines.index(ACTION) + 1 :]:
        if line.startswith(ENDS):
            break
        body.append(line.rstrip())
    return "\n".join(body).strip()


def _same(name: str, said: str | None, wanted: str) -> None:
    if said is None:
        raise _refuse(f"the relay names no {name}")
    if said != wanted.strip():
        raise _refuse(f"the relay names {name} {said!r}, not {wanted.strip()!r}")


def _stamp(head: str, kind: str, lines: list[str]) -> datetime:
    said = head.split(" ", 1)[1].split("]", 1)[0] if "]" in head else ""
    if kind == "decision" and _value(lines, "Entry stamp:") != said:
        raise _refuse("the entry stamp is missing or differs from the decision line")
    try:
        when = datetime.fromisoformat(said)
    except ValueError:
        raise _refuse(f"the stamp {said!r} is not a time") from None
    if when.tzinfo is None:
        raise _refuse(f"the stamp {said!r} has no time zone")
    return when
