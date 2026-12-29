import fcntl
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, replace
from pathlib import Path

from steer_it import bring, claude, hook, host_tab, idle, mail, mail_command, own_text, processes, role_holder, seen
from steer_it.session import SourceError, private

FOLDER = idle.BRING
LOOKS = 0.5
FIRST_AGAIN = 1.0
LAST_AGAIN = 5.0
SELDOM = 60.0
BETWEEN = 0.2
TRIES = 5
HOLDS = "STEER-IT brought {most} messages from {sender} in {minutes} minutes, and the person wrote nothing there in that time. This one waits, and it comes when the person writes there or that time is over"
LONG = "a message of {sender} to {name} has more text or lines than STEER-IT can bring into a session. This one waits until {name} runs steer mail read"
NO_TURN = "STEER-IT brought this message to {name} and did not see a turn begin with it. STEER-IT brings it once more when {name} rests after the person wrote there or after {name} started again"
TYPED = "the input line of {name} holds text that was not sent. STEER-IT brings this message when that line is empty"
UNSEEN = "STEER-IT cannot see an empty input line of {name}. A question, a dialog, a menu or another view can be open there. STEER-IT brings this message when it sees the empty line"
NO_VIEW = "STEER-IT cannot find the one tab that shows {name}, or the session is open in a second view, so it cannot see if text or a question is open there. STEER-IT brings this message when it can see that"
WORKS = "the count of messages and notices in a row for {name} is at {most} or more, and STEER-IT did not see the command {receipt} run. STEER-IT brings this message when {name} has rested for about 2 seconds"
MOST_TEXT = 9_300

type Owner = tuple[int, int, str]


def run() -> int:
    try:
        event = hook._input()
        owner = seen.vendor_process(os.getppid())
        if owner is None or owner[2] != "claude" or event.get("agent_id"):
            return 0
        _applies(owner, event)
        if event.get("hook_event_name") not in bring.EVENTS:
            return 0
        lock = idle._only(owner, FOLDER)
        if lock is None:
            return 0
        with lock:
            return _waits(owner)
    except Exception:
        return 0


def _applies(owner: Owner, event: dict) -> None:
    name, now = event.get("hook_event_name"), time.monotonic()
    command = str((event.get("tool_input") or {}).get("command") or "")
    session = str(event.get("session_id") or "")
    if name == "PostToolUse" and command == bring.RECEIPT:
        _change(owner, bring.Kept.ran)
    elif name == "PermissionRequest" and bring.RECEIPT in command:
        _change(owner, bring.Kept.was_asked)
    elif name == "SessionStart":
        _change(owner, lambda kept: replace(kept if event.get("source") == "compact" else kept.starts(now), session=session))
    elif name == "UserPromptSubmit":
        text = str(event.get("prompt") or "")
        ours = _arrived(owner, text)
        _change(owner, lambda kept: replace(kept.typed(now) if own_text.typed(text) else kept.prompt(text, ours, now), session=session))
    elif name == "Stop":
        _change(owner, lambda kept: replace(kept.rests(now), session=session))


def _arrived(owner: Owner, prompt: str) -> bool:
    if bring.LEAD not in prompt:
        return False
    for _ in range(TRIES):
        if entry := role_holder.who(owner[:2]):
            return bool(mail.arrived(entry["name"], entry["number"], prompt))
        time.sleep(BETWEEN)
    return False


def _waits(owner: Owner) -> int:
    told: dict[str, str] = {}
    before, step, due = None, FIRST_AGAIN, 0.0
    while seen.started(owner[0]) == owner[1]:
        marks = _marks(owner)
        if marks != before:
            before, step, due = marks, FIRST_AGAIN, 0.0
        if time.monotonic() >= due:
            try:
                text, wait = _look(owner, told)
            except Exception:
                text, wait = "", FIRST_AGAIN
            if text:
                print(text, file=sys.stderr)
                return bring.WAKES
            due = time.monotonic() + (max(step, wait) if wait == FIRST_AGAIN else wait)
            step = min(step + 1, LAST_AGAIN)
        time.sleep(min(LOOKS, max(due - time.monotonic(), 0.02)))
    return 0


def _look(owner: Owner, told: dict[str, str] | None = None) -> tuple[str, float]:
    entry = role_holder.who(owner[:2])
    if entry is None:
        return "", FIRST_AGAIN
    name, number, rules = entry["name"], entry["number"], mail_command.RULES
    about = claude.of_process(owner[0], owner[1])
    kept, now = _rested(_kept(owner), about), time.monotonic()
    unread = mail.waiting(name, number, rules)
    new, again, reasons = _sorted(name, unread, kept, now)
    due, wait, why = new or again, _pause(unread, new, again, kept, now), ""
    if due and not wait:
        why = _unclear(owner, about, kept.session).format(name=name)
        wait = FIRST_AGAIN if why else 0.0
    elif new and kept.rests_since is None:
        why = WORKS.format(most=bring.MOST_IN_A_ROW, name=name, receipt=bring.RECEIPT)
    _says(name, number, unread, reasons | (dict.fromkeys(_keys([*new, *again]), why) if why else {}), {} if told is None else told)
    if wait:
        return "", wait
    handed, _, _ = mail.bring(name, number, rules, _keys(_within(due, kept, now)))
    if not handed:
        return "", FIRST_AGAIN
    kept = _change(owner, lambda found: _rested(found, about).woken(now, map(mail.writer, handed)).gave(_keys(handed), _keys(unread)))
    return f"{bring.ASKS if kept.asks() else bring.FOLLOW}\n\n{mail.together(handed)}", 0.0


def _sorted(name: str, unread: list[mail.Handed], kept: bring.Kept, now: float) -> tuple[list[mail.Handed], list[mail.Handed], dict[str, str]]:
    brought = [one for one in unread if one.how == mail.MAYBE_SEEN]
    reasons = dict.fromkeys(_keys(brought), NO_TURN.format(name=name))
    groups = []
    for group in ([one for one in unread if one.how != mail.MAYBE_SEEN], [one for one in brought if kept.may_come_again(one.message["id"])]):
        stopped = _stopped(name, group, kept.stopped(now))
        reasons |= {one.message["id"]: stopped[mail.writer(one)] for one in group if mail.writer(one) in stopped}
        groups.append([one for one in group if mail.writer(one) not in stopped])
    return groups[0], groups[1], reasons


def _pause(unread: list[mail.Handed], new: list[mail.Handed], again: list[mail.Handed], kept: bring.Kept, now: float) -> float:
    if not new and not again:
        return LAST_AGAIN if unread and kept.stopped(now) else SELDOM
    rest = 0.0 if new else bring.PAUSE - kept.rested_for(now)
    return max(0.0, rest, kept.row_ends(now) - now)


def _within(due: list[mail.Handed], kept: bring.Kept, now: float) -> list[mail.Handed]:
    counts: Counter[str] = Counter()
    found = []
    for one in due:
        sender = mail.writer(one)
        counts[sender] += 1
        if counts[sender] <= kept.room(sender, now):
            found.append(one)
    return found


def _keys(found: list[mail.Handed]) -> set[str]:
    return {one.message["id"] for one in found}


def _stopped(name: str, due: list[mail.Handed], braked: Collection[str]) -> dict[str, str]:
    first = {mail.writer(one): one for one in reversed(due)}
    long = {sender: LONG.format(sender=sender, name=name) for sender, one in first.items() if _longest(one) > MOST_TEXT}
    return long | {sender: HOLDS.format(most=bring.MOST_FROM_ONE, sender=sender, minutes=round(bring.WITHIN / 60)) for sender in braked}


def _longest(one: mail.Handed) -> int:
    return max(len(mail.shown(each)) for each in (one, replace(one, how=mail.MAYBE_SEEN)))


def _says(name: str, number: int, unread: list[mail.Handed], reasons: dict[str, str], told: dict[str, str]) -> None:
    for key in _keys(unread):
        reason = reasons.get(key, "")
        if told.get(key) != reason:
            mail.holds(name, number, key, reason)
            told[key] = reason


def _rested(kept: bring.Kept, about: dict) -> bring.Kept:
    since = about.get("statusUpdatedAt")
    if kept.rests_since is not None or about.get("status") != "idle" or not isinstance(since, int | float):
        return kept
    return kept.rests(time.monotonic() - max(0.0, time.time() - since / 1000))


def _unclear(owner: Owner, about: dict, session: str) -> str:
    name, kind = about.get("name"), about.get("kind")
    job = about.get("jobId") if kind == "bg" else ""
    if not session or about.get("sessionId") != session or not isinstance(name, str) or not name:
        return NO_VIEW
    if kind not in ("interactive", "bg") or not isinstance(job, str) or (kind == "bg" and not job):
        return NO_VIEW
    try:
        tab = host_tab.of(session, job, name, owner[0])
    except (SourceError, OSError):
        return NO_VIEW
    if tab is None or tab.unclear or tab.waits or _is_seen_elsewhere(tab, name, session):
        return NO_VIEW
    if why := _filled(tab, name):
        return why
    time.sleep(BETWEEN)
    return _filled(tab, name)


def _filled(tab: host_tab.Tab, name: str) -> str:
    screen = host_tab.read(tab, name)
    if screen.typed:
        return TYPED
    return UNSEEN if screen.text is None or screen.doubt else ""


def _is_seen_elsewhere(tab: host_tab.Tab, name: str, session: str) -> bool:
    for pid in processes.every():
        words = host_tab._of_claude(host_tab._words(pid)) if pid != tab.program else []
        if words and "--json" not in words and host_tab._can_show(words, name, session):
            return True
    return False


def _marks(owner: Owner) -> list[int]:
    boxes = mail._boxes()
    folders = [boxes / name / part for name in mail._names(boxes) for part in ("out", "in")]
    return [mail._changed(each) for each in (*folders, _file(owner))]


def _file(owner: Owner) -> Path:
    return idle._place(owner[0], owner[1], FOLDER).with_suffix(".json")


def _kept(owner: Owner) -> bring.Kept:
    place = _file(owner)
    if not place.exists():
        return bring.Kept()
    return bring.Kept.of(seen.read(place))


def _change(owner: Owner, work: Callable[[bring.Kept], bring.Kept]) -> bring.Kept:
    place = _file(owner)
    seen._private(place.parent)
    with open(place.with_suffix(".change"), "w", encoding="utf-8", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        kept = work(_kept(owner))
        seen._replace(place, asdict(kept))
    return kept
