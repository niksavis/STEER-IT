import re
import shlex
from datetime import datetime, timedelta

from steerly import decision, order
from steerly.session import SourceError

MERGE = re.compile(r"\bgh\s+pr\s+merge\b[^\n;&|`]*")
CONTINUED = re.compile(r"\\\r?\n")
NEEDS_DECISION = (
    "{command} refuses merge text without a decision: the order names {merges}; "
    "decide it with steer-it decide, then pass its entry stamp with --decision STAMP"
)

type Command = tuple[str, ...]


def merges(*texts: str) -> list[Command]:
    return [command for text in texts for command in _found(text, "the order")]


def check(notes: list[dict], stamp: str, named: list[Command], now: datetime) -> str:
    command = order.COMMAND
    if not named:
        return ""
    if not stamp.strip():
        raise SourceError(NEEDS_DECISION.format(command=command, merges=_shown(named)))
    text = next((str(note.get("text", "")) for note in notes if str(note.get("text", "")).startswith(f"[decision {stamp.strip()}]")), None)
    if text is None:
        raise SourceError(f"{command} refuses --decision {stamp.strip()}: the orchestration record holds no decision with that entry stamp")
    lines = [line.rstrip() for line in text.strip().splitlines()]
    when = decision._stamp(lines[0], "decision", lines)
    why = decision.voided(notes, when.isoformat())
    if why is not None:
        raise SourceError(f"{command} refuses: the decision {stamp.strip()} was voided: {why}")
    if decision.UNTIL_LANDED not in lines:
        until = when + timedelta(minutes=decision.VALID_FOR_MINUTES)
        if when - now > decision.EARLY:
            raise SourceError(f"{command} refuses: the decision {stamp.strip()} is in the future")
        if now > until:
            raise SourceError(f"{command} refuses: the decision {stamp.strip()} expired at {until.isoformat(timespec='minutes')}; decide again")
    decided = _found(decision._action(lines) or "", f"the decision {stamp.strip()}")
    missing = [found for found in named if found not in decided]
    if missing:
        raise SourceError(f"{command} refuses: the decision {stamp.strip()} does not name {_shown(missing)} as a whole command in its exact action")
    return f"Decision: {stamp.strip()} on the orchestration record"


def _tokens(found: str, where: str) -> Command:
    try:
        return tuple(shlex.split(found))
    except ValueError as error:
        raise SourceError(f"{order.COMMAND} refuses: it cannot read the merge text {found.strip()!r} in {where}: {error}") from None


def _found(text: str, where: str) -> list[Command]:
    return [_tokens(found, where) for found in MERGE.findall(CONTINUED.sub(" ", text))]


def _shown(commands: list[Command]) -> str:
    return "; ".join(shlex.join(found) for found in commands)
