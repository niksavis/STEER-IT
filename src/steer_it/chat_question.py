import json
import os
import shlex

from steer_it import consent, facts, guess, question, seen
from steer_it.session import own_program
from steer_it.transcript import asked_in

SAID = (
    "STEER-IT: your answer ends with a question. The person works in the cockpit and can miss a question that stands only in this chat. "
    "When you need the answer of the person, run this once for each question that is not a task yet: {program} ask --question 'TEXT'. "
    "TEXT is the line of that question in your answer, in exactly the same words and complete, also what stands behind the question mark. Leave out only a list number in front of it, and add nothing. "
    "When it has 2 to 4 answers to choose from, add --options 'A|B', and give your recommendation with --recommend ID, not in TEXT. "
    "{older}When your answer asks the person nothing, or you can decide it yourself, run nothing. "
    "Then go on, or end your turn with one short line that does not repeat the question. STEER-IT says this at most once in a turn."
)
OLDER = "When such a question replaces an open task of this session, close the old task after it: {program} ask --list shows the numbers, {program} ask --close NUMBER --note TEXT closes one. "
LONGEST_LINE = 4000


def at_event(event: dict) -> str:
    session = event.get("session_id")
    if event.get("hook_event_name") != "Stop" or event.get("stop_hook_active") is not False or not isinstance(session, str) or not session:
        return ""
    if facts._codex_or_copilot() or seen._owner(seen.vendor_process(os.getppid()), session)[0] != "claude" or not consent.read_answers():
        return ""
    said = event.get("last_assistant_message")
    if not isinstance(said, str) or max(map(len, said.splitlines()), default=0) > LONGEST_LINE or (asked := asked_in(said)) is None:
        return ""
    tasks = question.texts_by().get(session, [])
    if guess.without_tasks(asked, seen.now().timestamp(), {guess.TASKS: tasks}) is None:
        return ""
    program = shlex.quote(own_program())
    older = OLDER.format(program=program) if any(until is None for _, until in tasks) else ""
    return json.dumps({"decision": "block", "reason": SAID.format(program=program, older=older)})
