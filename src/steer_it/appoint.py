import shlex
import sys

from steer_it import caller, claude, entries, move, role, role_holder, seen
from steer_it.session import SourceError

LETS = (
    "What changes: {name} can restart and stop other sessions, give a running session the role worker and run steer decide, without asking you each time, also after its own restart. "
    "A session that works, holds text that was not sent or has work that is saved nowhere stays refused.\n"
    "What stays: its conversation, its window and its settings. Nothing ends and nothing opens.\n"
    "Not part of it: the text of the role, and the check that lets an Orchestrator edit no project. A session gets both only with a start: steer start NAME --role orchestrator"
)


def run(name: str) -> int:
    try:
        return _run(name)
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1


def _run(name: str) -> int:
    if not caller.find().person or sys.stdin is None or not sys.stdin.isatty():
        raise SourceError(f"nothing changed. Only a person in a terminal gives the role {role.ORCHESTRATOR}. Run it in a terminal yourself: {role_holder.step(name)}")
    session, process, listed = _chosen(name)
    if role_holder.leads(process, listed):
        print(f"{name} is the Orchestrator already. Nothing changed.")
        return 0
    _free(name, session, process)
    print(LETS.format(name=name))
    if move._answer(f"Make {name} the Orchestrator? [y] yes  [n] no  ") not in ("y", "yes"):
        print("Nothing changed.")
        return 0
    with role._start_lock(role._place()):
        if _chosen(name)[:2] != (session, process):
            raise SourceError(f"nothing changed. {name} is another session now than before the question. Run the command again")
        _free(name, session, process)
        role_holder.begins(role.ORCHESTRATOR, session, process[0])
        kept = role_holder.leads(process, claude._entries(move.QUICK_SECONDS))
    if not kept:
        raise SourceError(f"{name} did not get the role, because STEER-IT cannot prove it after the change. Look at the sessions first: steer needs")
    print(f"{name} is the Orchestrator now.")
    return 0


def _chosen(name: str) -> tuple[str, tuple[int, int], list[dict]]:
    listed = claude._entries(move.QUICK_SECONDS)
    found = [entry for entry in listed if entry.get("pid") and entry.get("name") == name]
    if len(found) != 1:
        raise SourceError(f"nothing changed. {len(found)} running Claude Code sessions have the name {name}, and the role needs exactly one. Look at the sessions: steer needs")
    session, pid = str(found[0].get("sessionId") or ""), int(found[0]["pid"])
    if not session or not (began := move._proven(pid, session)):
        raise SourceError(f"nothing changed. STEER-IT cannot prove which process {name} is")
    if not entries.used_by(pid):
        raise SourceError(f"nothing changed. {name} uses another STEER-IT state folder than this command, or STEER-IT cannot see which one it uses")
    return session, (pid, int(began)), listed


def _free(name: str, session: str, process: tuple[int, int]) -> None:
    for known, source in role_holder.known_roles(session, process).items():
        if known != role.ORCHESTRATOR:
            raise SourceError(f"nothing changed. {source} knows {name} as {known}, and a session keeps its role. For the role {role.ORCHESTRATOR}, start a new session: steer start NAME --role {role.ORCHESTRATOR}")
    other = role.other_orchestrator(session)
    if other:
        raise SourceError(f"nothing changed. Another session is the Orchestrator: {seen.clean(other.name or other.id[:8], 64)}. One runs at a time. End that one first: steer stop {shlex.quote(seen.clean(other.name or other.id, 64))}")
    if role_holder.held_by_another(process):
        raise SourceError("nothing changed. The process of the last Orchestrator still runs, or STEER-IT cannot tell. Look at the sessions first: steer needs")
    if role._starts_now():
        raise SourceError("nothing changed. Another Orchestrator starts now or waits for its first message")
