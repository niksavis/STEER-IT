import contextlib
import fcntl
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import asdict, replace
from pathlib import Path

from steer_it import background_list, bring, bring_kept, claude, hook, host_tab, idle, mail, mail_command, own_box, own_text, person_answer, person_box, processes, role_holder, room, seen
from steer_it.session import SourceError, private, state_folder

FOLDER = idle.BRING
LOOKS = 0.5
FIRST_AGAIN = 1.0
LAST_AGAIN = 5.0
SELDOM = 60.0
BETWEEN = 0.2
TRIES = 5
RUNS = ("idle", claude.BUSY, "shell")
LONG = "a message of {sender} to {name} has more text or lines than STEER-IT can bring into a session. This one waits until {name} runs steer mail read"
NO_TURN = "STEER-IT brought this message to {name} and did not see a turn begin with it. STEER-IT brings it once more when {name} rests after the person wrote there or after {name} started again"
TYPED = "the input line of {name} holds text that was not sent. STEER-IT brings this message when that line is empty"
UNSEEN = "STEER-IT cannot see an empty input line of {name}. A question, a dialog, a menu or another view can be open there. STEER-IT brings this message when it sees the empty line"
NO_VIEW = "STEER-IT cannot find the one tab that shows {name}, or the session is open in a second view, so it cannot see if text or a question is open there. STEER-IT brings this message when it can see that"
VIEW = "the view {view} (process {pid}) is open and can show {name}, so STEER-IT cannot see if text or a question is open there. Close that view, then STEER-IT brings this message"
WORKS = "the count of messages and notices in a row for {name} is at {most} or more, and STEER-IT did not see the command {receipt} run. STEER-IT brings this message when {name} has rested for about 2 seconds"
MOST_TEXT = 9_300
LASTS = 30 * 86_400
GRACE = 2.0
CLAUDE = re.compile(r"claude|\d+\.\d+\.\d+")
SERVICES = ("daemon", "bg-pty-host", "bg-spare", "mcp", "remote-control", "--chrome-native-host", "--claude-in-chrome-mcp")
NO_SCREEN = {"--json", "-p", "--print"}
OPENS = ("agents", "attach", "--resume", "-r", "--continue", "-c")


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


def _applies(owner: bring_kept.Owner, event: dict) -> None:
    name, now = event.get("hook_event_name"), time.monotonic()
    command = str((event.get("tool_input") or {}).get("command") or "")
    session = str(event.get("session_id") or "")
    if name == "PostToolUse" and command == bring.RECEIPT:
        _change(owner, bring.Kept.ran)
    elif name == "PostToolUse" and event.get("tool_name") in bring.SCHEDULES:
        _change(owner, lambda kept: kept.schedules(str((event.get("tool_input") or {}).get("prompt") or "")))
    elif name == "PermissionRequest" and bring.RECEIPT in command:
        _change(owner, bring.Kept.was_asked)
    elif name == "SessionStart":
        _change(owner, lambda kept: replace(kept if event.get("source") == "compact" else _before(session, kept).starts(now), session=session))
    elif name == "UserPromptSubmit":
        text = str(event.get("prompt") or "")
        ours = _arrived(owner, text)
        _change(owner, lambda kept: replace(kept.typed(now) if own_text.typed(text) or kept.scheduled_it(text) else kept.prompt(text, ours, now), session=session))
    elif name == "Stop":
        _change(owner, lambda kept: replace(kept.rests(now), session=session))


def _arrived(owner: bring_kept.Owner, prompt: str) -> bool:
    if bring.LEAD not in prompt:
        return False
    for _ in range(TRIES):
        if entry := role_holder.who(owner[:2]):
            return bool(mail.arrived(entry["name"], entry["number"], prompt))
        time.sleep(BETWEEN)
    return False


def _waits(owner: bring_kept.Owner) -> int:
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


def _look(owner: bring_kept.Owner, told: dict[str, str] | None = None) -> tuple[str, float]:
    text, wait = "", SELDOM
    with contextlib.suppress(Exception):
        text, wait = _notice(owner)
    if text:
        return text, 0.0
    text, later = _messages(owner, told)
    return text, later if text else min(wait, later)


def _notice(owner: bring_kept.Owner) -> tuple[str, float]:
    about = claude.of_process(owner[0], owner[1])
    kept, now = _rested(bring_kept.read(owner), about), time.monotonic()
    found = person_answer.unread(own_box.of(owner[:2], kept.session))
    if not found:
        return "", SELDOM
    ready = [task.file for task, answer in found if answer.is_ready()]
    later = min((answer.ready_in() + GRACE for _, answer in found if not answer.is_ready()), default=SELDOM)
    if not ready:
        return "", later
    if wait := max(kept.tells_in(ready, now), kept.row_ends(now) - now):
        return "", min(wait, later)
    if _unclear(owner, about, kept.session):
        return "", FIRST_AGAIN
    _change(owner, lambda found: found.tell(ready, now))
    return person_answer.NOTICE.format(command="steer ask --list"), 0.0


def _messages(owner: bring_kept.Owner, told: dict[str, str] | None) -> tuple[str, float]:
    entry = role_holder.who(owner[:2])
    if entry is None or background_list.is_left(entry, bring_kept.read(owner).session):
        return "", FIRST_AGAIN
    name, number, rules = entry["name"], entry["number"], mail_command.RULES
    about = claude.of_process(owner[0], owner[1])
    unread = mail.waiting(name, number, rules)
    roomy = room.senders(name, {mail.writer(one) for one in unread})
    kept, now = _rested(_holds(owner, unread, roomy), about), time.monotonic()
    new, again, reasons = _sorted(name, unread, kept, roomy)
    due, wait, why = new or again, _pause(new, again, kept, now), ""
    if due and not wait:
        why = _unclear(owner, about, kept.session).format(name=name)
        wait = FIRST_AGAIN if why else 0.0
    elif new and kept.rests_since is None:
        why = WORKS.format(most=bring.MOST_IN_A_ROW, name=name, receipt=bring.RECEIPT)
    _says(name, number, unread, reasons | (dict.fromkeys(_keys([*new, *again]), why) if why else {}), {} if told is None else told)
    if wait:
        return "", wait
    paid, counted = _within(due, kept, roomy)
    if paid and not room.take(name, mail.writer(paid[0]), len(paid)):
        return "", FIRST_AGAIN
    handed, _, _ = mail.bring(name, number, rules, _keys([*paid, *counted]))
    if unused := _keys(paid) - _keys(handed):
        room.put_back(len(unused))
    if not handed:
        return "", FIRST_AGAIN
    against = [mail.writer(one) for one in handed if one.message["id"] not in _keys(paid)]
    kept = _change(owner, lambda found: _rested(found, about).woken(now, against).gave(_keys(handed), _keys(unread)))
    return f"{bring.ASKS if kept.asks() else bring.FOLLOW}\n\n{mail.together(handed)}", 0.0


def _holds(owner: bring_kept.Owner, unread: list[mail.Handed], roomy: Mapping[str, int]) -> bring.Kept:
    kept, writers = bring_kept.read(owner), {mail.writer(one) for one in unread} - roomy.keys()
    return kept if kept.holds(writers) == kept else _change(owner, lambda found: found.holds(writers))


def _sorted(name: str, unread: list[mail.Handed], kept: bring.Kept, roomy: Mapping[str, int]) -> tuple[list[mail.Handed], list[mail.Handed], dict[str, str]]:
    brought = [one for one in unread if one.how == mail.MAYBE_SEEN]
    reasons = dict.fromkeys(_keys(brought), NO_TURN.format(name=name))
    groups = []
    for group in ([one for one in unread if one.how != mail.MAYBE_SEEN], [one for one in brought if kept.may_come_again(one.message["id"])]):
        stopped = _stopped(name, group, kept.stopped() - roomy.keys())
        reasons |= {one.message["id"]: stopped[mail.writer(one)] for one in group if mail.writer(one) in stopped}
        groups.append([one for one in group if mail.writer(one) not in stopped])
    return groups[0], groups[1], reasons


def _pause(new: list[mail.Handed], again: list[mail.Handed], kept: bring.Kept, now: float) -> float:
    if not new and not again:
        return SELDOM
    rest = 0.0 if new else bring.PAUSE - kept.rested_for(now)
    return max(0.0, rest, kept.row_ends(now) - now)


def _within(due: list[mail.Handed], kept: bring.Kept, roomy: Mapping[str, int]) -> tuple[list[mail.Handed], list[mail.Handed]]:
    counts: Counter[str] = Counter()
    paid: list[mail.Handed] = []
    counted: list[mail.Handed] = []
    for one in due:
        sender = mail.writer(one)
        if len(paid) < roomy.get(sender, 0):
            paid.append(one)
        elif counts[sender] < kept.room(sender):
            counts[sender] += 1
            counted.append(one)
    return paid, counted


def _keys(found: list[mail.Handed]) -> set[str]:
    return {one.message["id"] for one in found}


def _stopped(name: str, due: list[mail.Handed], braked: Collection[str]) -> dict[str, str]:
    first = {mail.writer(one): one for one in reversed(due)}
    long = {sender: LONG.format(sender=sender, name=name) for sender, one in first.items() if _longest(one) > MOST_TEXT}
    return long | {sender: bring_kept.holds(name, sender) for sender in braked}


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


def _unclear(owner: bring_kept.Owner, about: dict, session: str) -> str:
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
    known = processes.every()
    if owner[0] not in known:
        return NO_VIEW
    if seen_in := _another_view(known, {owner[0], tab.program if tab else owner[0]}, (name.casefold(), session, job)):
        return seen_in
    if tab is None:
        return "" if kind == "bg" and about.get("status") in RUNS and not about.get("waitingFor") else NO_VIEW
    if tab.unclear or tab.waits:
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


def _another_view(known: dict[int, processes.Process], own: set[int], wanted: tuple[str, str, str]) -> str:
    for pid in known.keys() - own:
        given = host_tab._words(pid)
        words = [part for word in (*" ".join(given[:1]).split(), *given[1:]) for part in (word.split("=", 1) if word.startswith("--") else [word])]
        shown = host_tab._of_claude(words) or (words if CLAUDE.fullmatch(known[pid].name) else [])
        if not words and CLAUDE.fullmatch(known[pid].name) and known[pid].state != "Z" and pid in processes.every():
            return NO_VIEW
        if shown and _can_show(pid, shown[1:], wanted, known):
            return VIEW.format(view=" ".join(["claude", *[word for word in shown[1:] if word in OPENS][:1]]), pid=pid, name="{name}")
    return ""


def _can_show(pid: int, words: list[str], wanted: tuple[str, str, str], known: Collection[int]) -> bool:
    _, session, job = wanted
    if next(iter(words), "") in SERVICES or NO_SCREEN & set(words):
        return False
    if other := claude.of_process(pid, seen.started(pid) or 0).get("sessionId"):
        return other == session
    opens = next((word for word in words if word in OPENS), "")
    target = next(iter(words[words.index(opens) + 1 :]), "").casefold() if opens else ""
    if opens in ("attach", "--resume", "-r") and target and _is_another(target, wanted, known):
        return False
    return bool(job) or opens in ("agents", "attach")


def _is_another(target: str, wanted: tuple[str, str, str], known: Collection[int]) -> bool:
    saved = [claude.of_process(pid, seen.started(pid) or 0) for pid in known]
    named = {str(about.get(key) or "").casefold() for about in saved for key in ("name", "sessionId", "jobId")}
    return target in named - {*wanted}


def _marks(owner: bring_kept.Owner) -> list[int]:
    boxes = mail._boxes()
    folders = [boxes / name / part for name in mail._names(boxes) for part in ("out", "in")]
    answers = [person_box.root() / name / part for name in person_box.keys() for part in (person_box.GIVEN, person_box.READ)]
    return [mail._changed(each) for each in (*folders, bring_kept.place(owner), room.place(), *answers)]


def _change(owner: bring_kept.Owner, work: Callable[[bring.Kept], bring.Kept]) -> bring.Kept:
    place = bring_kept.place(owner)
    seen._private(place.parent)
    with open(place.with_suffix(".change"), "w", encoding="utf-8", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = bring_kept.read(owner)
        kept = work(before)
        seen._replace(place, asdict(kept))
        if kept.session and (kept.session, kept.sent, kept.scheduled) != (before.session, before.sent, before.scheduled):
            seen._replace(_of_conversation(kept.session), asdict(kept))
    return kept


def _of_conversation(session: str) -> Path:
    return state_folder().resolve() / FOLDER / f"of-{bring.mark(session)}.json"


def _before(session: str, kept: bring.Kept) -> bring.Kept:
    place = _of_conversation(session)
    for old in place.parent.glob("of-*.json"):
        with contextlib.suppress(FileNotFoundError):
            if time.time() - old.stat().st_mtime > LASTS:
                old.unlink()
    return kept.counts_from(bring.Kept.of(seen.read(place))) if place.exists() else kept
