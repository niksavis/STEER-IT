import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from steer_it import delivery, goal, north_star, order, register, relay, resolver, stop
from steer_it.session import SourceError

STEP = "printed, not sent: steer send delivers only with --deliver. Send the order below to {to} with SendMessage, or with your client's message tool."

type Gate = Callable[[Path, str, str | None, str], tuple[str, str]]
type Courier = Callable[..., delivery.Result]


def run(order_: bool, to: str, record: str, goal_text: str, limits: str, proof: str, repo: str, purpose: str | None, purpose_record: str, seen: str, reopen: bool, decision: str, workspace: Path | None = None, ledger: goal.Open = goal.Ledger, show: order.Show | None = None, state: register.Status | None = None, gate: Gate | None = None, stop_order: Callable[[str], list[str]] | None = None, now: datetime | None = None, deliver: bool = False, courier: Courier = delivery.send) -> int:
    try:
        order.text(to, record, goal_text, limits, proof)
        stop.stop_words(goal_text, purpose)
        if purpose == "stop":
            _warn((stop_order or stop.stop_order)(limits))
        root = workspace or resolver.workspace(Path.cwd())
        _warn(order.seen(root, record, seen, reopen, show))
        named = relay.merges(goal_text, limits, proof)
        relayed = relay.check(_notes(root, ledger) if named else [], decision, named, now or datetime.now(UTC))
        _warn(register.check(root, to, record, state))
        found, exempt = (gate or _gate(ledger))(root, repo, purpose, purpose_record)
        if exempt:
            print(exempt, file=sys.stderr)
        star = _star(root, repo, purpose)
        text = order.text(to, record, goal_text, stop.limits(limits, found, relayed), proof)
        block = f"\n{star}" if star else ""
        register.note(to, record)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    if deliver:
        return _deliver(to, record, text, block, courier)
    print(STEP.format(to=to))
    print(text + block)
    return 0


def _deliver(to: str, record: str, text: str, block: str, courier: Courier) -> int:
    result = courier(to, text, for_claude=block)
    if result.state == delivery.NOT_SENT:
        register.refused(to, record, result.reason)
        print(f"steer: not delivered: {result.reason}", file=sys.stderr)
        print(STEP.format(to=to))
        print(text + block)
        return 3
    if result.state != delivery.SENT:
        register.unclear(to, record, result.reason)
        print(f"steer: {result.state}: {result.reason}", file=sys.stderr)
        return 4
    if block and result.tool != "claude":
        print(f"note: the north star block is private to Claude Code, so {to} got the order without it", file=sys.stderr)
        block = ""
    print(f"delivered to {to} in {delivery.where(result.pane)}")
    print(text + block)
    sent = datetime.fromtimestamp(result.at, UTC).isoformat(timespec="seconds")
    print(f"sent {sent} to the {result.tool} session {result.session}. Read: not known. {result.read_missing}.")
    return 0


def _star(root: Path, repo: str, purpose: str | None) -> str:
    try:
        return north_star.block(root, repo)
    except SourceError as error:
        if not purpose:
            raise
        _warn([f"note: {error}"])
        return ""


def _gate(ledger: goal.Open) -> Gate:
    return lambda root, repo, purpose, purpose_record: stop.gate(root, repo, purpose, purpose_record, ledger=ledger)


def _notes(root: Path, ledger: goal.Open) -> list[dict]:
    tracker = ledger(root)
    return goal.notes_of(tracker.show(goal.find(tracker)))


def _warn(lines: list[str]) -> None:
    for line in lines:
        print(line, file=sys.stderr)
