import shlex
import sys

from steer_it import caller, entries, restart, role_holder, seen
from steer_it.session import SourceError


def run(name: str) -> int:
    try:
        who = caller.find()
        held = role_holder.who(who.process) if who.process and not who.codex_or_copilot else None
        person = who.person and sys.stdin is not None and sys.stdin.isatty()
        if not person and (held is None or held["role"] not in entries.LEADS):
            raise SourceError("only a person in a terminal, or an Orchestrator or Overseer that the list of STEER-IT proves, can move a damaged entry aside")
        if person and (ended := _ended(name)):
            _gone(ended)
            entries.close(name, ended["number"])
            print(f"{name} is off the list of STEER-IT, and its role {ended['role'] or '(none)'} is free. Its conversation is saved: claude --resume {ended['conversation']}")
            return 0
        kept = entries.set_aside(name)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    print(f"The damaged entry is kept here: {kept}\nSTEER-IT does not know which session it belonged to, and that session may still run. Look at steer status before you open a session with the name {name} or with its role again.")
    return 0


def _ended(name: str) -> dict | None:
    try:
        entry = entries.read(name)
    except SourceError:
        return None
    return entry if entry and entry["open"] else None


def _gone(entry: dict) -> None:
    if entries.state(entry) != entries.ENDED:
        return
    name = shlex.quote(entry["name"])
    try:
        shown = restart.shown_as(entry)
    except (SourceError, OSError) as error:
        raise SourceError(f"STEER-IT cannot see if {entry['name']} runs again, because the list of Claude Code cannot be read, so it stays in the list of STEER-IT. {error} When Claude Code answers again, run: steer set-aside {name}") from None
    if shown is None:
        return
    same = bool(entry["conversation"]) and shown.get("sessionId") == entry["conversation"]
    back = f"Give that session its role back: steer move {name} --role {entry['role']}. Or end" if same and shown.get("name") == entry["name"] and entry["role"] else "End"
    raise SourceError(f"{entry['name']} stays in the list of STEER-IT, because Claude Code shows a running session with its {'conversation' if same else 'name'} ({seen.clean(str(shown.get('name') or ''), 64)}, process {shown['pid']}). {back} it in its tab, then run: steer set-aside {name}")
