import re
import textwrap
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import product

from steer_it import guess, keys
from steer_it.cells import cell_width, width_of
from steer_it.claude import BUSY, UNSAID
from steer_it.guess import can_ask, waits
from steer_it.needs import role_of, visible
from steer_it.opening import Way
from steer_it.person_box import Task
from steer_it.privacy import CODEX_OR_COPILOT_TOOLS
from steer_it.progress import Progress
from steer_it.scrolling import Scroll
from steer_it.session import Group, Kind, Prompt, Session, in_a_trial, is_trial, lives_elsewhere
from steer_it.transcript import is_classed

PROMPT_INDENT = 3
TEXT_AT_LEAST = 8
UP = ("\x1b[A", "\x1bOA")
DOWN = ("\x1b[B", "\x1bOB")
PAGE_UP, PAGE_DOWN = "\x1b[5~", "\x1b[6~"
HOME, END = ("\x1b[H", "\x1bOH", "\x1b[1~"), ("\x1b[F", "\x1bOF", "\x1b[4~")
FULL_TEXT = " … (full text: steer prompts --json)"
CUT_TEXT = " … (cut: steer prompts)"
KEY = re.compile(r"\[[^\]\s]{1,9}\]")
NEXT_WAIT, FOR_YOU = "\x1b[17~", "\x1b[19~"
ESCAPE = "\x1b"
ORCHESTRATOR_KEY = "o"
COLOURS = 8
NO_NUMBER, NUMBER_KEPT, PLACE_KEPT = 10**6, 600.0, 7 * 86400.0
NOT_A_QUESTION = "\x1b[53;3u"
PRESSED = {"Alt+5": NOT_A_QUESTION, "Esc": ESCAPE, "Tab": "\t", "Enter": "\r", "PgUp": PAGE_UP, "PgDn": PAGE_DOWN, "Del": "\x1b[3~"}
TOKEN = re.compile(r"\x1b[\[O][0-9;?<]*[ -/]*[@-~]|\x1b|.", re.DOTALL)
BOLD, GREY = "1", "38;5;244"
NO_REASON = "gives no reason"
NOT_CERTAIN = "STEER-IT could not read the question for certain. The last lines of its tab:"
NOTHING_THERE = "nothing is shown there"
LAST_LINES = "last lines of its tab:"
FRONT, NOT_READ = "front page", "not read"
GOALS, GOALS_SHORT = "goals and tasks", "goals"
QUESTIONS_KEY, QUESTIONS = NO_QUESTION = "f", "questions"
STOP = ("x", "stop")
NO_GOAL = "no goal set"
NEAR = {"k": UP[0], "j": DOWN[0]}
FIRST_KEYS = ("y", "Esc", "b", "Tab", "w", keys.WAITING, "Enter", "l", "n")
NEEDS_YOU = "1;38;5;209"
NEEDS_LINE, SELECTED_LINE = "38;5;203", "1;38;5;221"
RUNS, ASKED, GUESSED = "38;5;114", "38;5;179", "38;5;252"
TOOL_COLOURS = {"claude": "38;5;173", "codex": "38;5;75", "copilot": "38;5;141"}
THIN = "─"
OTHER = "other"
WORKS_ON = "● works on"
ANSWER_ON_ITS_WAY = "answer not confirmed yet"
NOT_ASKED = ("n", "not a question")
TAKEN = "{name}: taken away as not a question. n on the front page brings it back"
NEXT_SHOWS = "{name}: taken away as not a question. An earlier question of it shows now"
BROUGHT_BACK = "{name}: the question is back"
ALL_BACK = "{name}: the {count} questions are back"
NOT_TAKEN = "{name}: STEER-IT could not save this, so nothing changed. Try again"
NOTHING_ASKED = "{name}: no question stands in its last answers"
REPEATS = 1.0
LEADS = {"orchestrator": 0, "overseer": 1}
IDS = re.compile(r"\s*\([a-z][a-z0-9_]*-[a-z0-9]+(?:\.[a-z0-9]+)*(?:[,; ]+[a-z][a-z0-9_]*-[a-z0-9]+(?:\.[a-z0-9]+)*)*\)")
SHORT_TOOLS = {"claude": "cla", "codex": "cdx", "copilot": "cop"}
STATES = {
    Group.WAITING: ("!", guess.ASKS_YOU, NEEDS_YOU),
    Group.UNKNOWN: ("·", "no signal", GREY),
    Group.WORKING: ("●", "works", RUNS),
    Group.IDLE: ("○", "idle", GREY),
    Group.STOPPED: ("×", "ended", GREY),
}

Key = tuple[str, str, str, int]
Bar = list[tuple[str, str]]


@dataclass(frozen=True)
class Line:
    text: str
    style: str = ""
    marks: tuple[tuple[int, int, str], ...] = ()
    row: int = 0
    keys: tuple[tuple[int, int, str], ...] = ()
    places: tuple[tuple[int, int, int], ...] = ()


@dataclass(frozen=True)
class Row:
    key: Key
    number: int
    session: Session
    project: str
    told: dict
    prompts: list[dict]
    listed: bool = True

    @property
    def name(self) -> str:
        if not self.session.name and self.session.kind is Kind.STARTED and self.session.tool == "codex":
            return f"helper {self.number}" if self.number else "helper"
        return visible(self.session.name)

    @property
    def idle_helper(self) -> bool:
        return (
            self.session.tool == "codex" and self.session.kind is Kind.STARTED
            and self.session.group is Group.IDLE and not self.waits
            and not self.session.asked and not self.prompts
        )

    @property
    def waits(self) -> bool:
        return waits(self.session, self.told)

    @property
    def since(self) -> float | None:
        return _since(self.session, self.told)


@dataclass(frozen=True)
class Given:
    task: Task
    key: Key | None = None
    name: str = ""


def waited_longest(row: Row) -> float:
    since = row.session.since if row.session.wait_began_unseen else row.since
    return float("inf") if since is None else since


def without_ids(text: str) -> str:
    return IDS.sub(lambda found: "" if any(character.isdigit() for character in found[0]) else found[0], text)


def _since(session: Session, told: dict) -> float | None:
    if session.wait_began_unseen:
        return None
    asked = told.get("asked_at") if session.group is not Group.WAITING and waits(session, told) else None
    return asked if asked is not None else session.since


@dataclass
class Screen:
    lines: list[Line]
    shown: list[str] = field(default_factory=list)
    framed: bool = False
    page: str = "list"


def tokens(text: str) -> list[str]:
    return TOKEN.findall(text)


def identities(sessions: list[Session]) -> list[Key]:
    seen: dict[tuple[str, str, str], int] = {}
    keys = []
    for session in sessions:
        name = (session.tool, session.id or session.name, "" if session.id else str(session.pid or session.place or ("-" if session.tool in CODEX_OR_COPILOT_TOOLS else "")))
        seen[name] = seen.get(name, 0) + 1
        keys.append((*name, seen[name]))
    return keys


@dataclass(frozen=True)
class Place:
    number: int
    name: str
    gone: float | None = None


type Fill = Callable[[int, int, float], list[Line]]
type Glimpse = Callable[[Session, int, int], list[str] | None]


class View:
    def __init__(self) -> None:
        self.numbers: dict[Key, int] = {}
        self.missed: dict[Key, float] = {}
        self.places: dict[Key, Place] = {}
        self.typed = self.wrong = self.asks = ""
        self.scroll = Scroll()
        self.rows: list[Row] = []
        self.folded: list[Session] = []
        self.stopped: set[Key] = set()
        self.goals: dict[str, str] = {}
        self.no_goal = NO_GOAL
        self.chosen: Key | None = None
        self.wanted: Key | None = None
        self.place = 0
        self.ended = False
        self.helpers = False
        self.elsewhere = 0
        self.waits_elsewhere = 0
        self.for_you = 0
        self.questions = 0
        self.tasks: tuple[Given, ...] = ()
        self.idles = False
        self.folds = False
        self.said = ""
        self.order: tuple[Key, ...] = ()
        self.tucked: frozenset[Key] = frozenset()
        self.usage = True
        self.changes = False
        self.details = False
        self.board = self.big = self.roomy = self.covered = False
        self.over: tuple[str, ...] = ()
        self.runs = 0
        self.tints: dict[str, int] = {}
        self.titles: dict[str, str] = {}
        self.known: dict[Key, str] = {}
        self.unread = False
        self.progress = Progress()
        self.tracked = True
        self.ended_lanes = 0
        self.hidden: list[Row] = []
        self.beyond: list[Row] = []
        self.trials: set[Key] = set()
        self.way_of: Callable[[Session], Way | None] = lambda session: None
        self.tabs = False
        self.failed = self.unheard = False
        self.tab_of: Callable[[Session], int | None] = lambda session: None
        self.outside: Callable[[Session], bool] = lambda session: False
        self.up = 0
        self.down = 0
        self.taken_at = 0.0

    def update(
        self,
        sessions: list[Session],
        keys: list[Key],
        project_of: Callable[[Session], str],
        about: Callable[[Session], dict],
        prompts_of: Callable[[Session], list[dict]],
        goals: dict[str, str] | None = None,
    ) -> None:
        self.runs = sum(session.kind is Kind.RUN and session.group is not Group.STOPPED for session in sessions)
        self.goals = {name: without_ids(str(goal)) for name, goal in (goals or {}).items()}
        shown = [(key, session) for key, session in zip(keys, sessions, strict=True) if session.kind is not Kind.RUN]
        here = [(key, session) for key, session in shown if session.group is Group.STOPPED or (not is_trial(session) and (self.tab_of(session) is not None or not lives_elsewhere(session.pid)))]
        known = {key for key, _ in here}
        self.beyond = away = [Row(key, 0, session, "", about(session), prompts_of(session), listed=False) for key, session in shown if key not in known]
        self.trials = {row.key for row in away if is_trial(row.session) or in_a_trial(row.session.pid)}
        self.elsewhere, self.waits_elsewhere = sum(not is_trial(row.session) for row in away), len(self.waiting_away())
        every = [(key, session, project_of(session) or OTHER, _led(session, about(session))) for key, session in here]

        self._free({key for key, _, _, _ in every}, time.monotonic())
        self._return([(key, session) for key, session, _, _ in every if session.group is not Group.STOPPED])
        led = {project for _, session, project, told in every if told.get("role") in LEADS and session.group is not Group.STOPPED}
        first = {project: min((self.numbers[key] for key, _, one, told in every if one == project and key in self.numbers and told.get("role") not in LEADS), default=NO_NUMBER) for _, _, project, _ in every}

        def rank(entry: tuple[Key, Session, str, dict]) -> tuple:
            key, session, project, told = entry
            since = _since(session, told) or 0
            if session.group is Group.STOPPED:
                return (2, project, -since)
            role = LEADS.get(str(told.get("role")))
            return (0, role, self.numbers.get(key, NO_NUMBER), -since) if role is not None else (1, project not in led, first[project], project, self.numbers.get(key, NO_NUMBER), -since)

        every.sort(key=rank)
        ended = [session for _, session, _, _ in every if session.group is Group.STOPPED]
        self.stopped = {key for key, session, _, _ in every if session.group is Group.STOPPED}
        listed = [entry for entry in every if self.ended or entry[1].group is not Group.STOPPED or entry[0] == self.wanted]
        self.folded = [] if self.ended else [session for session in ended if not any(session is entry[1] for entry in listed)]
        self.rows = []
        self.hidden = []
        for key, session, project, told in listed:
            row = Row(key, self.numbers.get(key, 0), session, project, told, prompts_of(session))
            if row.idle_helper and not self.helpers:
                self.hidden.append(replace(row, listed=False))
            else:
                self.rows.append(row if row.number else replace(row, number=self._number(key)))
        self._note({row.key: row.session.name for row in self.rows}, {key for key, _, _, _ in every}, time.time())
        self._colour()
        self._settle()

    def waiting_away(self, trials: bool = False) -> list[Row]:
        return [row for row in self.beyond if (row.key in self.trials) is trials and (row.waits or row.prompts)]

    def not_a_question(self, row: Row) -> str:
        repeats, self.taken_at = time.monotonic() - self.taken_at < REPEATS, time.monotonic()
        if repeats:
            return ""
        name = visible(row.session.name or row.session.id) or "this session"
        if in_chat(row):
            if not guess.settle(row.session, row.told):
                return NOT_TAKEN.format(name=name)
            return (NEXT_SHOWS if in_chat(row) else TAKEN).format(name=name)
        taken = len(guess.taken_away(row.session, row.told))
        if not taken:
            return NOTHING_ASKED.format(name=name)
        if not guess.bring_back(row.session, row.told):
            return NOT_TAKEN.format(name=name)
        return (BROUGHT_BACK if taken == 1 else ALL_BACK).format(name=name, count=taken)

    def in_another(self) -> str:
        waits = f"{self.waits_elsewhere} waiting" if self.waits_elsewhere else str(self.elsewhere)
        return f"{waits} in another STEER-IT" if self.elsewhere else ""

    def unseen(self) -> bool:
        return self.failed or bool(self.unchecked())

    def unchecked(self) -> list[Row]:
        live = [row for row in [*self.rows, *self.hidden, *(row for row in self.beyond if row.key not in self.trials)] if row.session.group is not Group.STOPPED]
        return [row for row in live if (self.unheard or row.session.group is Group.UNKNOWN or answer_not_read(row)) and not row.waits and not row.prompts and not asked(row)]

    def _colour(self) -> None:
        present = list(dict.fromkeys(visible(row.project) for row in self.rows if row.project != OTHER))
        taken: set[int] = set()
        for project in [*(one for one in self.tints if one in present), *(one for one in present if one not in self.tints)]:
            here = Counter(self.tints[one] for one in present if one in self.tints)
            if project not in self.tints or self.tints[project] in taken and len(here) < COLOURS:
                every = Counter(self.tints.values())
                self.tints = {**self.tints, project: min(range(COLOURS), key=lambda place: (here[place], every[place], place))}
            taken.add(self.tints[project])

    def _free(self, present: set[Key], now: float) -> None:
        self.missed = {key: self.missed.get(key, now) for key in self.numbers if key not in present}
        self.numbers = {key: number for key, number in self.numbers.items() if now - self.missed.get(key, now) < NUMBER_KEPT}

    def remember(self, places: dict[Key, Place], now: float) -> None:
        self.places = dict(places)
        self.numbers = {key: place.number for key, place in places.items() if place.gone is None}
        self.missed = dict.fromkeys(self.numbers, now)

    def _return(self, live: list[tuple[Key, Session]]) -> None:
        here = {key for key, _ in live}
        for key, session in live:
            if key in self.numbers:
                continue
            free = {place.number for place in self.places.values()} - {number for other, number in self.numbers.items() if other in here}
            named = [old for old, place in self.places.items() if old not in here and old[0] == key[0] and session.name and place.name == session.name and place.number in free]
            if key in self.places and self.places[key].number in free:
                old = key
            elif named:
                old = max(named, key=lambda one: self.places[one].gone or float("inf"))
            else:
                continue
            place = self.places.pop(old)
            self.numbers = {other: number for other, number in self.numbers.items() if number != place.number} | {key: place.number}
            self.places[key] = place

    def _note(self, names: dict[Key, str], present: set[Key], now: float) -> None:
        old = {key: replace(place, gone=place.gone or now) if key not in present else place for key, place in self.places.items()}
        found = old | {key: Place(self.numbers[key], name) for key, name in names.items()}
        self.places = {key: place for key, place in found.items() if place.gone is None or now - place.gone < PLACE_KEPT}

    def _number(self, key: Key) -> int:
        used = set(self.numbers.values())
        self.numbers[key] = next(number for number in range(1, len(used) + 2) if number not in used)
        return self.numbers[key]

    def urgent(self) -> list[Row]:
        waiting = sorted((row for row in self.rows if row.waits), key=waited_longest)
        return [*waiting, *(row for row in self.rows if not row.waits)]

    def leads(self, role: str) -> Row | None:
        return next((row for row in self.rows if row.told.get("role") == role and row.session.group is not Group.STOPPED), None)

    def _settle(self) -> None:
        places = {row.key: place for place, row in enumerate(self.rows)}
        if self.wanted in places:
            self.chosen = self.wanted
        elif self.wanted is None and self.rows:
            self.chosen = self.wanted = self.urgent()[0].key
        else:
            self.chosen = None
        if self.chosen:
            self.place = places[self.chosen]

    def choose(self, number: int) -> bool:
        found = next((row.key for row in self.rows if row.number == number), None)
        if found:
            self.scroll.choose()
            self.wanted = found
            self._settle()
        return bool(found)

    def numbers_now(self) -> dict[int, Key]:
        return {number_of(row): row.key for row in self.rows}

    @property
    def lists(self) -> bool:
        return self.details or self.ended

    @property
    def away(self) -> bool:
        return self.lists or self.changes or self.boards()

    def boards(self) -> bool:
        return self.board and self.roomy and bool(self.rows)

    def levels(self) -> tuple[str, ...]:
        return (*self.over, *(("lists",) if self.away else ()))

    def page(self) -> str:
        if self.covered:
            return ""
        shown = [name for name, shows in (("details", self.details), ("ended sessions", self.ended), ("changes", self.changes)) if shows]
        return " and ".join(shown) or ("board" if self.away else FRONT)

    def selected(self) -> Row | None:
        return next((row for row in self.rows if row.key == self.chosen), None)

    def asking(self) -> Row | None:
        chosen = self.selected()
        return chosen if chosen and chosen.waits else next((row for row in self.urgent() if row.waits), None)

    def near(self) -> Row | None:
        return self.selected() or (self.rows[min(self.place, len(self.rows) - 1)] if self.rows else None)

    def next_wait(self) -> Row | None:
        return self.wait_besides(self.chosen)

    def wait_besides(self, seen: Key | None) -> Row | None:
        waiting = [row for row in self.urgent() if row.waits]
        place = next((place for place, row in enumerate(waiting) if row.key == seen), -1)
        return next((row for row in waiting[place + 1 :] + waiting[: max(place, 0)]), None)

    def call(self) -> str:
        chosen = self.selected()
        return next((str(prompt["id"]) for prompt in chosen.prompts if prompt.get("answer")), "") if chosen else ""

    def pictured(self) -> bool:
        chosen = self.selected()
        return self.tabs and chosen is not None and (self.tab_of(chosen.session) is not None or self.outside(chosen.session))

    def foldable(self) -> bool:
        return bool(self.folded) or self.ended_lanes > 0 or any(row.session.group is Group.STOPPED and row.key != self.chosen for row in self.rows)

    def listed(self) -> list[Row]:
        found = {row.key: row for row in self.rows}
        drawn = [found[key] for key in self.order if key in found]
        return [*drawn, *(row for row in self.rows if row.key not in self.order and row.key not in self.tucked)]

    def press(self, key: str, now: float) -> None:
        self.said = ""
        key, rows = NEAR.get(key, key), self.listed()
        if key in UP or key in DOWN:
            if rows:
                place = next((place for place, row in enumerate(rows) if row.key == self.chosen), None)
                step = 0 if place is None else -1 if key in UP else 1
                self.choose(rows[min(max((self.place if place is None else place) + step, 0), len(rows) - 1)].number)
        elif key in (PAGE_UP, PAGE_DOWN) and rows:
            step, chosen = -1 if key == PAGE_UP else 1, self.selected()
            before = chosen.number if chosen else 0
            aimed = (self.up if step < 0 else self.down) or self.scroll.page(step, before)
            places = {row.number: place for place, row in enumerate(rows)}
            onward = aimed in places and (before not in places or (places[aimed] - places[before]) * step > 0)
            self.choose(aimed if onward else rows[0 if step < 0 else -1].number)
        elif key in (*HOME, *END) and rows:
            self.choose(rows[0 if key in HOME else -1].number)
        elif key == "i":
            if self.tucked or self.folds:
                self.idles = not self.idles
            else:
                self.said = "No idle session is folded away: each one is on the screen."
        elif key == "h":
            if self.hidden or self.helpers:
                self.helpers = not self.helpers
            else:
                self.said = "No idle helper is hidden."
        elif key == "z":
            self.usage = not self.usage
        elif key == "d":
            self.details = not self.lists
            self.ended = False
        elif key == "t":
            self.changes = not self.changes
        elif key == ESCAPE:
            self.details = self.changes = self.ended = False
            self.board = self.board and not self.boards()
        elif key == ORCHESTRATOR_KEY and (lead := self.leads("orchestrator")):
            self.choose(lead.number)
        elif key in ("w", NEXT_WAIT) and (waiting := self.next_wait()):
            self.choose(waiting.number)
        elif key in ("w", NEXT_WAIT):
            self.said = "No other wait is known here."
        elif key == "e":
            if self.foldable():
                self.ended = not self.ended
            else:
                self.said = "No session has ended."


def _led(session: Session, told: dict) -> dict:
    role = None if told.get("role") else role_of(session.name)
    return {**told, "role": role} if role in LEADS else told


def number_of(row: Row) -> int:
    return row.number


def tool_of(row: Row, room: int) -> str:
    tool = visible(row.session.tool) or "?"
    return tool if width_of(tool) <= room else clip(SHORT_TOOLS.get(tool, tool[:3]), room)


def asked(row: Row) -> str:
    return "" if row.waits else in_chat(row)


def in_chat(row: Row) -> str:
    return guess.in_text(row.session, row.told)


def answer_not_read(row: Row) -> bool:
    return row.session.group is Group.IDLE and (row.listed or not row.idle_helper) and not row.session.fault and not _is_read(row)


def _is_read(row: Row) -> bool:
    said = visible(row.session.text)
    return is_classed(said) or bool(said.strip()) and bool(row.told.get(guess.HAS_TASK) or guess.is_told(row.session, row.told))


def says_it_works(row: Row) -> str:
    return WORKS_ON if works_on(row) else ""


def works_on(row: Row) -> bool:
    return row.session.group is Group.WORKING and (row.waits or bool(asked(row)))


def calls_from_its_tab(sessions: list[Session], about: Callable[[Session], dict]) -> list[Session]:
    return [session for session in sessions if not is_trial(session) and waits(session, about(session))]


def not_confirmed(row: Row) -> str:
    return ANSWER_ON_ITS_WAY if row.told.get(guess.NOT_CONFIRMED) else ""


def state_of(row: Row) -> tuple[str, str, str]:
    if asked(row):
        return "?", guess.MAY_ASK, GUESSED
    if row.session.fault and not row.waits:
        return "▲", "error", ASKED
    if not row.waits and answer_not_read(row):
        return STATES[Group.IDLE][0], NOT_READ, GREY
    return STATES[Group.WAITING if row.waits else row.session.group]


def prompt_of(row: Row) -> Prompt | None:
    prompt = row.session.prompt
    if prompt is None or row.session.group is not Group.WAITING or row.prompts or row.session.open_call:
        return None
    told = row.session.tool == "claude" and (row.told.get("question") or row.session.question or row.session.asked)
    return prompt if prompt.certain or not told else None


def words_of(prompt: Prompt) -> str:
    if not prompt.certain:
        return f"{LAST_LINES} {' / '.join(prompt.words) or NOTHING_THERE}"
    options = " · ".join(f"{number} {option[0]}" for number, option in enumerate(prompt.options, 1))
    return f"{' '.join(prompt.words)} {options}"


def tells_itself(row: Row) -> bool:
    return row.session.group is Group.WAITING and bool(row.prompts or prompt_of(row) or row.session.open_call or row.session.asked or row.session.text not in ("", "input needed", UNSAID))


def question(row: Row) -> str:
    saved = row.told.get("question")
    waiting, now = row.session.group is Group.WAITING, tells_itself(row)
    told = visible(saved) if isinstance(saved, str) and saved and not now else ""
    stands = visible(row.session.question) if waiting and not now else ""
    said = "; ".join(dict.fromkeys(part for part in (told, stands) if part)) or _doing(row)
    return NO_REASON if said in ("", "input needed") else said


def _doing(row: Row) -> str:
    if prompt := prompt_of(row):
        return visible(words_of(prompt))
    if row.session.group is Group.WAITING and row.session.open_call and not row.prompts:
        return visible(row.session.open_call)
    if row.session.group is Group.WAITING and row.prompts:
        return visible(f"{row.prompts[0].get('tool')}: {row.prompts[0].get('command')}")
    reason = row.session.text if row.session.group is Group.WAITING else ""
    question = "; ".join(part for part in (reason, _question(row)) if part) if _question(row) else ""
    return visible(_now(row) or row.session.asked or question or row.session.text)


def _question(row: Row) -> str:
    question = row.told.get("question") if row.session.group is Group.WAITING or can_ask(row.session, row.told) else None
    return f"asks: {question}" if isinstance(question, str) and question else ""


def _now(row: Row) -> str:
    unknown = row.session.group in (Group.WORKING, Group.UNKNOWN) and row.session.text in ("", BUSY)
    now = row.told.get("now") if unknown else None
    return now if isinstance(now, str) else ""


def wrap_width(text: str, columns: int) -> int:
    width = max(columns - 3, 10)
    if max(map(cell_width, text), default=0) > 1:
        width //= 2
    return width


def one_line(text: str, columns: int) -> bool:
    return len(_wrapped(text, columns, 2)) == 1


def _wrapped(text: str, columns: int, most: int) -> list[str]:
    width = wrap_width(text, columns)
    parts = textwrap.wrap(text, width, break_on_hyphens=False) or [""]
    if len(parts) > most:
        parts = [*parts[: most - 1], clip(parts[most - 1], width - 2) + " …"]
    return [clip(f" {part}", columns) for part in parts]


def _prompt_lines(prompt: dict, each: int, columns: int) -> list[str]:
    width = max(columns - PROMPT_INDENT - 1, 10)
    text = visible(str(prompt.get("command") or ""))
    if max(map(cell_width, text), default=0) > 1:
        width //= 2
    lines = [clip(f" prompt {visible(str(prompt.get('id')))}  {visible(str(prompt.get('tool')))}", columns)]
    lines += [f"{'':{PROMPT_INDENT}}{part}" for part in textwrap.wrap(text, width, break_on_hyphens=False) or [""]]
    if len(lines) > each:
        lines = lines[:each]
        told = FULL_TEXT if columns >= len(FULL_TEXT) + 10 else CUT_TEXT
        lines[-1] = clip(lines[-1], max(columns - len(told) - 1, 1)).rstrip() + told
    return [clip(line, columns) for line in lines]


def for_you(view: View) -> tuple[str, str]:
    several = "" if view.for_you == 1 else "s"
    if not view.for_you:
        return NO_QUESTION
    return QUESTIONS_KEY, f"answer {view.for_you} question{several}" if view.questions == view.for_you else f"{view.for_you} task{several} for you"


def clicked(key: str) -> str:
    return NEXT_WAIT if _ranked(key) == keys.WAITING else PRESSED.get(key, key if len(key) == 1 else "")


def _ranked(key: str) -> str:
    return keys.WAITING if key in (keys.ALWAYS[keys.WAITING], keys.now().short(keys.WAITING)) else key


def kept_keys(keys: Bar, room: int, gap: int, ranks: tuple[str, ...] = FIRST_KEYS) -> Bar:
    if QUESTIONS_KEY not in ranks and dict(keys).get(QUESTIONS_KEY, QUESTIONS) != QUESTIONS:
        after = ranks.index("b") + 1
        ranks = (*ranks[:after], QUESTIONS_KEY, *ranks[after:])
    first = [one for one in keys if _ranked(one[0]) in ranks]
    if sum(width_of(key) + width_of(text) + gap for key, text in first) > room:
        keys = [(key, GOALS_SHORT if text == GOALS else text) for key, text in keys]
    kept, left = set[str](), room
    for key, text in sorted(keys, key=lambda one: ranks.index(_ranked(one[0])) if _ranked(one[0]) in ranks else len(ranks) + (2 if one == STOP else one == NO_QUESTION)):
        if (width := width_of(key) + width_of(text) + gap) <= left:
            kept.add(key)
            left -= width
    return [one for one in keys if one[0] in kept]


def _one_line_of_keys(keys: Bar, columns: int) -> Bar:
    *others, last = keys
    asked = dict(others).get("l", "look") != "look"
    ranks = tuple(dict.fromkeys(("y", "Esc", *(("l", "b") if columns < 80 else ("b", "l")), *FIRST_KEYS))) if asked else FIRST_KEYS
    forms = ((None, last), (None, (last[0], "")), ("close", (last[0], "")))
    for wanted, (way_back, end) in product("lb" if asked and columns < 80 else "b", forms):
        named = [(key, way_back if key == "Esc" and way_back else text) for key, text in others]
        kept = [*kept_keys(named, columns - width_of(end[0]) - width_of(end[1]) - 5, 5, ranks), end]
        if {wanted, "Esc"} & dict(others).keys() <= dict(kept).keys():
            break
    return kept


def key_lines(keys: Bar, columns: int, most: int) -> list[Line]:
    if most == 1 and ("b", GOALS) in keys:
        keys = _one_line_of_keys(keys, columns)
    while True:
        lines, places = [""], [[]]
        for key, word in keys:
            part = f" [{key}] {word} "
            if lines[-1] and len(lines[-1]) + len(part) > columns:
                lines.append("")
                places.append([])
            if pressed := clicked(key):
                places[-1].append((len(lines[-1]) + 1, len(lines[-1]) + len(part) - 1, pressed))
            lines[-1] += part
        if len(lines) <= most or len(keys) < 2:
            return [replace(_keyed(clip(line.rstrip(), columns)), keys=tuple(place)) for line, place in zip(lines[:most], places)]
        keys = [one for one in keys if one != NO_QUESTION] if NO_QUESTION in keys else [*keys[:-2], keys[-1]]


def told_lines(text: str, columns: int, most: int) -> list[Line]:
    return [_keyed(line.replace("\xa0", " ")) for line in _wrapped(visible(text).replace("] ", "]\xa0"), columns, most)]


def _keyed(text: str, style: str = "") -> Line:
    return Line(text, style, tuple((found.start(), found.end(), BOLD) for found in KEY.finditer(text)))


def clip(text: str, room: int) -> str:
    text = text[: 4 * max(room, 0) + 4]
    if width_of(text) <= room:
        return text
    while text and width_of(text) > room - 1:
        text = text[:-1]
    return text + "…" if room > 0 else ""


def middle(text: str, room: int) -> str:
    if width_of(text) <= room or room < 3:
        return clip(text, room)
    tail_room = (room - 1) // 2
    head, tail = "", ""
    for character in text:
        if width_of(head + character) > room - 1 - tail_room:
            break
        head += character
    for character in reversed(text):
        if width_of(character + tail) > tail_room:
            break
        tail = character + tail
    return f"{head}…{tail}"


def fit(text: str, room: int) -> str:
    text = clip(text, room)
    return text + " " * (room - width_of(text))


def painted(line: Line, columns: int, colour: bool = True) -> str:
    text = line.text + " " * (columns - width_of(line.text))
    if not colour:
        return text
    base = f"\x1b[0;{line.style}m" if line.style else "\x1b[0m"
    out, place = base, 0
    for start, end, style in line.marks:
        inner = f"{line.style};{style}" if line.style else style
        out += f"{text[place:start]}\x1b[0;{inner}m{text[start:end]}{base}"
        place = end
    return f"{out}{text[place:]}\x1b[0m"
