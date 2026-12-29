import contextlib
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from steer_it import bundle, goal, goal_request, goal_set, goal_yes, goals, resolver, seen, state
from steer_it.goals import Event, Goal, History
from steer_it.session import SourceError

FOLDER, FORMAT = "goal-proposals", 1
KEY, LABEL = "v", "read the proposed goal"
WAITS, REFUSED = goal_request.WAITS, goal_request.REFUSED
MOST_WAITING, OLD = 20, timedelta(days=90)
NAME = re.compile(r"[0-9a-f]{64}\.json")
TEXTS = ("root", "note", "session", "at", "state", "digest")
DOES = {goals.STARTS: "proposes a new goal", goals.CHANGES: "proposes to change the goal", goals.REACHES: "proposes that this goal is reached", goals.STOPS: "proposes to stop the goal"}
KEPT = f"A person answers this proposal in the cockpit of STEER-IT, with the key {KEY}. No goal is changed until then."
COCKPIT, NOT_NAMED = "cockpit", "a coding agent"
BY_A_PERSON = "only a coding agent proposes a goal. You set one yourself: press b in the cockpit of STEER-IT, then a, c or x"


@dataclass(frozen=True)
class Proposal:
    store: str
    session: str
    at: str
    event: Event
    digest: str
    state: str
    root: str

    @property
    def yes(self) -> str:
        return hashlib.sha256(f"{self.digest} {self.at}".encode()).hexdigest()[:32]

    @property
    def target(self) -> tuple[str, ...]:
        event = self.event
        return (event.project, event.parent, event.title.casefold()) if event.action == goals.STARTS else (event.goal,)

    @property
    def moment(self) -> datetime:
        return datetime.fromisoformat(self.at)

    def askers(self, name: str = "") -> list[str]:
        found = (seen.clean(name, 60), seen.clean(self.session, 8))
        return [*(f"the {state.STORES[self.store].capitalize()} session {one}"[: goals.LONGEST["proposed_by"]] for one in found if one), NOT_NAMED]

    def stored(self, asker: str) -> Event:
        return replace(self.event, id=self.yes, by=COCKPIT, proposed_by=asker, at="", writer="", waits="", settles=())


def propose(goal_text: str, title: str | None, text: str | None, following: str | None, records: str | None, since: str, project: str, part_of: str, ended: str, reason: str) -> int:
    try:
        if not goal_yes.in_agent():
            raise SourceError(BY_A_PERSON)
        root = resolver.workspace(Path.cwd())
        history = goals.read(root, [event for kept in goal_yes.waiting(root) for event in kept.shown()])
        texts = {"title": title, "text": text, "next": following, "since": _day(since)}
        fields: dict[str, object] = {name: value.strip() for name, value in texts.items() if value is not None}
        fields |= {"records": tuple(dict.fromkeys(one for one in re.split(r"[,\s]+", records) if one))} if records is not None else {}
        event = _of_a_goal(history, goal_text, fields, project or part_of, ended, reason.strip()) if goal_text else _new(root, history, fields, project, part_of, ended, reason.strip())
        given = _given(root, event)
        goal_yes.fits([given.stored(given.askers()[0])], bundle.secret_scan())
        _keep(root, given, history)
    except goal_set.UNREADABLE as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    print(KEPT)
    return 0


def _day(since: str) -> str | None:
    if not since:
        return None
    try:
        day = date.fromisoformat(since)
    except ValueError:
        raise SourceError(f"--since: {since!r} is no day such as 2026-01-31") from None
    if day > date.today():
        raise SourceError(f"--since: {since} has not come yet")
    return day.isoformat()


def _of_a_goal(history: History, name: str, fields: dict[str, object], place: str, ended: str, reason: str) -> Event:
    now = _named(history, name)
    if place:
        raise SourceError("a goal keeps its place, so leave out --project and --part-of, or leave out --goal to propose a new goal")
    if ended and fields:
        raise SourceError("propose the end of a goal and a new text for it one after the other")
    if ended and now.state != goals.RUNNING:
        raise SourceError(f"the goal {now.now.title!r} is {now.state} already")
    event = goals.changed(now, ended or goals.CHANGES, reason, "", **fields)
    if not ended and now.state == goals.RUNNING and not goals.differences(now.now, event):
        raise SourceError("the goal has this text already. Give what changes, such as --text")
    return event


def _named(history: History, name: str) -> Goal:
    found = [one for one in history.goals if name in (one.id, one.now.title)]
    if not found:
        raise SourceError(f"no goal has the title or the id {name!r}. The goals are:{_list(history.goals)}")
    if len(found) > 1:
        raise SourceError(f"more than one goal has the title {name!r}. Give its id:{_list(found)}")
    if found[0].is_split:
        raise SourceError(f"the goal {name!r} has two versions. A person chooses one of them first, in the cockpit of STEER-IT")
    return found[0]


def _list(found: tuple[Goal, ...] | list[Goal]) -> str:
    return "".join(f"\n  {one.id}  {one.state}  {one.now.project or 'workspace'}: {one.now.title}" for one in found) or " none"


def _new(root: Path, history: History, fields: dict[str, object], project: str, part_of: str, ended: str, reason: str) -> Event:
    if ended:
        raise SourceError("name the goal that ends with --goal")
    if project and part_of:
        raise SourceError("a goal of a project is no part of another goal. Give --project or --part-of, not both")
    if project and not (goal.NAME.fullmatch(project) and (goal.project_root(root, project) / ".git").exists()):
        raise SourceError(f"the workspace {root.name} has no git repository with the name {project!r}")
    empty = Event(goals.STARTS, goals.new_goal(), "", "", date.today().isoformat(), goals.new_yes(), parent=_named(history, part_of).id if part_of else "", project=project, reason=reason)
    event = goals.checked(replace(empty, **fields))
    goals.starts(history, event)
    return event


def _digest(root: str, event: Event) -> str:
    said = {**event.said, "id": "", "since": "" if event.action == goals.STARTS else event.since}
    whole = json.dumps([root, event.action, "" if event.action == goals.STARTS else event.goal, said], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(whole.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _given(root: Path, event: Event) -> Proposal:
    store, session = goal_request.asker()
    whole = str(root.resolve())
    return Proposal(store, session, _now(), event, _digest(whole, event), WAITS, whole)


def _keep(root: Path, given: Proposal, history: History) -> None:
    every = _every(root)
    if given.digest in _refused([one for one in every if one.store in (goal_request.OF_THE_OWNER, given.store)]):
        raise SourceError("a person refused this proposal. Propose something else, or ask why")
    if sum(one.target != given.target for one in waiting(root, history)) >= MOST_WAITING:
        raise SourceError(f"{MOST_WAITING} proposals wait for an answer already. Wait until a person answers them")
    _write(given.store, given)
    for older in _older(given, [one for one in every if one.store == given.store]):
        drop(older)


def _every(root: Path) -> list[Proposal]:
    return [one for store in state.STORES for one in _of(store) if one.root == str(root.resolve())]


def _refused(every: list[Proposal]) -> set[str]:
    return {one.digest for one in every if one.state == REFUSED}


def _older(than: Proposal, every: list[Proposal]) -> list[Proposal]:
    return [one for one in every if one.state == WAITS and one.target == than.target and one.digest != than.digest and one.moment <= than.moment]


def waiting(root: Path, history: History) -> list[Proposal]:
    every = _every(root)
    refused = _refused([one for one in every if one.store == goal_request.OF_THE_OWNER])
    offered = [one for one in every if one.digest not in refused and stands(one, history)]
    return list({one.target: one for one in sorted(offered, key=lambda one: (one.moment, one.digest))}.values())


def stands(proposal: Proposal, history: History) -> bool:
    event = proposal.event
    if event.by or event.proposed_by or event.settles:
        return False
    if event.action == goals.STARTS:
        if event.previous or (event.project and event.parent) or _is_answered(proposal, history):
            return False
        try:
            goals.starts(history, event)
        except SourceError:
            return False
        return history.find(event.goal) is None
    now = history.find(event.goal)
    if now is None or now.is_split or now.now.waits or now.now.id != event.previous:
        return False
    if (event.project, event.parent) != (now.now.project, now.now.parent):
        return False
    return event.action == goals.CHANGES or (now.state == goals.RUNNING and not goals.differences(now.now, event))


def _is_answered(proposal: Proposal, history: History) -> bool:
    began = [one for each in history.goals for one in each.events if one.action == goals.STARTS]
    return any((one.project, one.parent, one.title.casefold()) == proposal.target and _is_time(one.at) and datetime.fromisoformat(one.at) >= proposal.moment for one in began)


def refuse(proposal: Proposal) -> None:
    refused = replace(proposal, state=REFUSED, at=_now())
    _write(goal_request.OF_THE_OWNER, refused)
    if proposal.store != goal_request.OF_THE_OWNER:
        with contextlib.suppress(OSError):
            _write(proposal.store, refused)
    for older in _older(proposal, _every(Path(proposal.root))):
        if not drop(older):
            _write(goal_request.OF_THE_OWNER, replace(older, state=REFUSED, at=_now()))


def drop(proposal: Proposal) -> bool:
    try:
        with goal_request._folder(proposal.store, last=FOLDER) as folder:
            os.unlink(f"{proposal.digest}.json", dir_fd=folder)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def tidy(root: Path, history: History) -> None:
    oldest = datetime.now(UTC) - OLD
    for one in _every(root):
        if one.moment < oldest and (one.state == REFUSED or not stands(one, history)):
            drop(one)


def _write(store: str, proposal: Proposal) -> None:
    goal_request._write(store, _said(proposal), FOLDER)


def _said(proposal: Proposal) -> dict[str, object]:
    return {"v": FORMAT, "root": proposal.root, "note": goals.note(proposal.event), "session": proposal.session, "at": proposal.at, "state": proposal.state, "digest": proposal.digest}


def _of(store: str) -> list[Proposal]:
    try:
        with goal_request._folder(store, last=FOLDER) as folder:
            return [found for name in sorted(os.listdir(folder)) if NAME.fullmatch(name) and (found := _read(store, folder, name))]
    except OSError:
        return []


def _read(store: str, folder: int, name: str) -> Proposal | None:
    try:
        said = json.loads(goal_request._bytes(folder, name))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(said, dict) or said.get("v") != FORMAT or not all(isinstance(said.get(text), str) for text in TEXTS):
        return None
    try:
        "".join(said[text] for text in TEXTS).encode("utf-8")
        event = goals.parse({"text": said["note"]})
    except (ValueError, RecursionError):
        return None
    if event is None or said["digest"] != name.removesuffix(".json") or _digest(said["root"], event) != said["digest"] or not _is_time(said["at"], can_come=said["state"] == REFUSED):
        return None
    found = Proposal(store, said["session"], said["at"], event, said["digest"], said["state"], said["root"])
    refused = json.dumps(_said(replace(found, state=REFUSED, at=_now())))
    return found if len(refused) <= goal_request.LARGEST else None


def _is_time(at: str, can_come: bool = True) -> bool:
    try:
        moment = datetime.fromisoformat(at)
        return moment.tzinfo is not None and (moment <= datetime.now(UTC) or can_come)
    except (ValueError, OverflowError):
        return False


@dataclass
class Notice:
    waits: list[Proposal] = field(default_factory=list)
    checked_at: float | None = None
    is_tidy: bool = False
    later: dict[str, int] = field(default_factory=dict)

    def refresh(self, every: float, root: Path | None, history: History | None) -> None:
        if self.checked_at is not None and time.monotonic() - self.checked_at < every:
            return
        self.checked_at = time.monotonic()
        if root is None or history is None:
            self.waits = []
            return
        if not self.is_tidy:
            self.is_tidy = True
            tidy(root, history)
        self.waits = waiting(root, history)

    def shown(self, fits: Callable[[str], bool]) -> tuple[str, Proposal | None]:
        if not self.waits:
            return "", None
        first, more = min(self.waits, key=lambda one: self.later.get(one.digest, 0)), len(self.waits) - 1
        text = f"! An agent {DOES[first.event.action]}: {first.event.title}"
        full = f"{text}. {more} more {'waits' if more == 1 else 'wait'}" if more else text
        return full if fits(full) else text, first

    def put_off(self, proposal: Proposal) -> None:
        self.later[proposal.digest] = max(self.later.values(), default=0) + 1
