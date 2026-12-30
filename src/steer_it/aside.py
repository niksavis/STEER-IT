import shlex
import sys

from steer_it import boxes, caller, copilot, copilot_list, entries, json_answer, restart, seen
from steer_it.session import OnlyPerson, SourceError

NO_NAME = "/"


def run(name: str) -> int:
    try:
        who = caller.find()
        if not (who.person and sys.stdin is not None and sys.stdin.isatty()):
            raise OnlyPerson(f"only a person in a terminal can take a session off the list of STEER-IT. Run it in a terminal yourself: steer set-aside {shlex.quote(name)}")
        entry = _known(name)
        if entry is None or entries.state(entry) in (entries.ENDED, entries.CLOSED):
            _gone(name, entry)
        if entry:
            freed = entries.close(name, entry["number"], free=True)
            print(f"{name} is off the list of STEER-IT. Its conversation is saved: cd {shlex.quote(entry['folder'])} && {_opens(entry)}")
            _say(freed)
            return 0
        had_box, kept = boxes.in_use(name), entries.set_aside(name)
    except (SourceError, OSError, ValueError) as error:
        return json_answer.tell(error)
    print(f"The damaged entry is kept here: {kept}\nSTEER-IT does not know which session it belonged to, and that session may still run under another name. Look at steer status before you open a session with the name {name} again.")
    if had_box:
        print("Its box was moved too. Its open messages have ended, and the other sessions are told.")
    return 0


def _quoted(conversation: str) -> str:
    return shlex.quote(seen.clean(conversation, 128))


def _opens(entry: dict) -> str:
    return f"steer attach {_quoted(entry['conversation'])} --tool copilot" if entry["tool"] == copilot_list.TOOL else f"claude --resume {entry['conversation']}"


def _say(freed: boxes.Freed | None) -> None:
    if freed:
        print(f"Its box is kept here: {freed.place}\nOpen messages from other sessions that ended with it: {freed.ended}. Its own open orders and questions that were withdrawn: {freed.withdrawn}. The other sessions are told.")


def _known(name: str) -> dict | None:
    try:
        entry = entries.read(name)
    except SourceError:
        return None
    return entry if entry and (entry["open"] or boxes.in_use(name)) else None


def _gone(name: str, entry: dict | None) -> None:
    known = shlex.quote(name)
    if entry and entry["tool"] == copilot_list.TOOL and (process := copilot.processes().get(entry["conversation"])):
        raise SourceError(f"nothing changed, because Copilot still runs the conversation of {name} (process {process}). End it: steer stop {_quoted(entry['conversation'])} --tool copilot. Then run: steer set-aside {known}", next_step=f"steer stop {_quoted(entry['conversation'])} --tool copilot")
    try:
        shown = restart.shown_as({"conversation": "", "name": name} if entry is None else entry if entry["open"] else entry | {"name": NO_NAME})
    except (SourceError, OSError) as error:
        raise SourceError(f"nothing changed, because the list of Claude Code cannot be read, so STEER-IT cannot see if {name} runs. {error} When Claude Code answers again, run: steer set-aside {known}") from None
    if shown is None:
        return
    same = bool(entry and entry["conversation"]) and shown.get("sessionId") == entry["conversation"]
    back = f"Bring it back under STEER-IT: steer move {known} --role {entry['role']}. Or end" if same and shown.get("name") == name and entry["role"] else "End"
    raise SourceError(f"nothing changed, because Claude Code shows a running session with the {'conversation' if same else 'name'} of {name} ({seen.clean(str(shown.get('name') or ''), 64)}, process {shown['pid']}). {back} it in its tab, then run: steer set-aside {known}")
