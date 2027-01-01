import re
import shutil
import textwrap
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from steer_it import claude, cockpit, codex, copilot, last_project, needs, privacy, role, role_choice, tab_name, terminal
from steer_it.cockpit import Line
from steer_it.session import NAME, Session, SourceError, tokens

TOOLS = ("claude", "codex", "copilot")
NEEDS_A_WINDOW = ("codex", "copilot")
NAMES_ITSELF = "codex"
WORKER, OVERSEER, ORCHESTRATOR = "worker", "overseer", "orchestrator"
ROLES = (WORKER, OVERSEER, ORCHESTRATOR)
FIXED_NAMES = {OVERSEER: "Overseer", ORCHESTRATOR: "Orchestrator"}
FOLDER, TOOL, SESSION_NAME, MESSAGE, ROLE, RECORD = "Folder", "Tool", "Name", "First message", "Role", "Record"
MODEL, EFFORT, COMPACT, ACCESS = "Model", "Effort", "Compact at", "Access"
SIZES = ("100k", "150k", "200k", "300k", "400k", "500k", "1M")
SIZE_CHARACTERS = set("0123456789kKmM")
SIZE_LENGTH = 9
ACCESS_SHOWN = {
    "claude": ("set in Claude Code",),
    "codex": ("edits this folder, asks for the rest", "full: runs all without asking"),
    "copilot": ("asks before it changes anything", "full: runs all without asking"),
}
LABEL_WIDTH = 17
BESIDE = 110
HINTS = {
    FOLDER: "Left and right choose a project. For another folder type its path: it starts with / or ~ or a dot.",
    TOOL: "Left and right choose a tool, or a terminal. It runs your own shell.",
    SESSION_NAME: "Type a name of letters, digits, dots and dashes. Ctrl+U clears it.",
    MESSAGE: "Type or paste the first message of the session. Empty is fine.",
    ROLE: "Left and right choose a role. A worker does the work, the Orchestrator leads the projects, the Overseer guards them.",
    RECORD: "Type the id of a tracker record. The session claims it first. Empty is fine.",
    MODEL: "Left and right choose, or type the name of a model.",
    EFFORT: "Left and right choose how long it thinks.",
    COMPACT: "Left and right choose, or type a size such as 200k. The tool shortens its memory at this number of tokens.",
    ACCESS: "Left and right choose. Full access runs everything without asking you.",
}
WOKEN = "Other sessions can send it messages, and these can start its work."
WRITTEN_TO = "Other sessions can send it messages, but these do not start its work."
ALONE = "Other sessions cannot send it messages with steer mail."
START, CANCEL = "start", "cancel"
ESCAPE = "\x1b"
TAB, BACK_TAB = "\t", "\x1b[Z"
ENTER = ("\r", "\n")
ERASE = ("\x7f", "\b")
CLEAR = "\x15"
TOGGLE = "\x12"
TOGGLE_LABEL = "Ctrl+R"
CHECK_AGAIN = 5.0
PASTED, PASTE_END = "\x1b[200~", "\x1b[201~"
TEXT_FIELDS = (FOLDER, SESSION_NAME, MESSAGE, RECORD, MODEL, COMPACT)
SAID_LINES = 4
LINE_BREAKS = re.compile(r"[\r\n]+")
CHECKING = "checking the role rule..."
PATH_STARTS = ("/", "~", ".")
LEFT = ("\x1b[D", "\x1bOD")
RIGHT = ("\x1b[C", "\x1bOC")
NAME_CHARACTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
RECORD_CHARACTERS = NAME_CHARACTERS
MODEL_CHARACTERS = NAME_CHARACTERS | set("[]/:@")
RECORD_LENGTH = 128
MESSAGE_LENGTH = 2000
NAME_LENGTH = 64
CARET = "▏"
FOCUS = "►"
FOCUSED = cockpit.SELECTED_LINE
PLACEHOLDER = cockpit.GREY
ERROR = f"{cockpit.BOLD};{cockpit.NEEDS_LINE}"
NO_NAME = "session"
NO_TAB = "{tool} needs a tab: run steer without --plain, with tmux 3.2 or later"


@dataclass(frozen=True)
class Verdict:
    error: str = ""
    held: tuple[Session, ...] = ()


type Rule = Callable[[str, str, Path], Verdict]
type Key = tuple[str, str, Path]


def role_rule(tool: str, kind: str, folder: Path) -> Verdict:
    try:
        role.check(tool, kind, None, None, cwd=folder, in_cockpit=True)
    except role.SecondWorker as error:
        return Verdict("", tuple(error.held))
    except role.NoRoleFile:
        return Verdict(f"no {kind} role file for {tool} in this repository")
    except SourceError as error:
        return Verdict(needs.visible(str(error)))
    except Exception as error:
        return Verdict(f"the role check failed ({type(error).__name__})")
    return Verdict()


class Checks:
    def __init__(self, rule: Rule) -> None:
        self.rule = rule
        self.found: dict[Key, tuple[Verdict, float]] = {}
        self.running: dict[Key, threading.Thread] = {}
        self.done: Callable[[], None] = lambda: None

    def get(self, key: Key) -> Verdict | None:
        found = self.found.get(key)
        thread = self.running.get(key)
        if (found is None or time.monotonic() - found[1] >= CHECK_AGAIN) and (thread is None or not thread.is_alive()):
            self.running[key] = threading.Thread(target=self._run, args=(key,), daemon=True)
            self.running[key].start()
        return found[0] if found else None

    def _run(self, key: Key) -> None:
        self.found[key] = (self.rule(*key), time.monotonic())
        self.done()


@dataclass(frozen=True)
class Plan:
    tool: str
    folder: Path
    shown_folder: str
    name: str
    role: str
    record: str
    message: str
    error: str = ""
    held: tuple[Session, ...] = ()
    pending: bool = False
    starting: bool = False
    model: str = ""
    effort: str = ""
    full: bool = False
    autocompact: str = ""
    made: str = ""

    @property
    def saves(self) -> bool:
        return self.role in FIXED_NAMES and not self.record

    def reach(self) -> str:
        if self.tool == terminal.TERMINAL or self.held or self.error:
            return ""
        if self.tool == "copilot":
            return WRITTEN_TO
        return WOKEN if self.tool == "claude" and self.role in (WORKER, ORCHESTRATOR) else ALONE

    def said(self) -> str:
        if self.tool == terminal.TERMINAL and not self.error:
            return f"opens a terminal in {self.shown_folder} as {self.name}"
        if self.held:
            opens = needs.visible(privacy.name_of(self.held[0]))
            return f"Enter opens {opens}, the worker of {self.shown_folder}. A folder has one worker at a time: for a new session choose another folder, or {TOGGLE_LABEL} for another role"
        if self.error:
            return f"cannot start: {self.error}"
        named = f"as {self.name or self.made}"
        role = f", role {self.role}" if self.role != WORKER else ""
        record = f", record {self.record}" if self.record else ""
        if self.role in FIXED_NAMES:
            record += "; saves these choices for the next start" if self.saves else "; a start with a record saves no choices"
        if self.pending and self.starting:
            full = " with FULL ACCESS" if self.full else ""
            return f"{CHECKING} {self.tool} starts{full} in {self.shown_folder} {named}{role}{record} when it ends; Esc cancels"
        checking = f" ({CHECKING})" if self.pending else ""
        runs = "FULL ACCESS, runs everything without asking you" if self.full else "will run"
        return f"{runs}: {self.tool} in {self.shown_folder} {named}{role}{record}{checking}"


@dataclass(frozen=True)
class Draft:
    tool: int
    model: str
    effort: str
    autocompact: str
    message: str
    full: bool = False


class Panel:
    def __init__(
        self,
        root: Path,
        projects: list[str],
        near: str = "",
        which: Callable[[str], str | None] = shutil.which,
        windowed: bool = True,
        rule: Rule = role_rule,
        tabs: bool = True,
    ) -> None:
        self.root = root
        self.checks = Checks(rule)
        self.projects = projects or [""]
        self.which = which
        self.windowed = windowed
        self.tabs = tabs
        installed = [tool for tool in TOOLS if which(tool)]
        self.tools = [*(installed or [TOOLS[0]]), terminal.TERMINAL]
        row = next((place for place, project in enumerate(self.projects) if near and near in (project, Path(project).name)), 0)
        self.project = last_project.first(root, self.projects, row)
        self.typed: str | None = None
        self.tool = 0
        self.name: str | None = None
        self.message = ""
        self.model = ""
        self.effort = ""
        self.full = False
        self.autocompact = ""
        self.role = 0
        self.drafts: dict[int, Draft] = {}
        self.record = ""
        self.extra = False
        self.focus = FOLDER
        self.places: dict[Path, bool] = {}
        self.suggestion = ""
        self.held = False
        self.refused = False
        self.starting = False

    @cached_property
    def codex_models(self) -> dict[str, list[str]]:
        return codex.models()

    @property
    def models(self) -> list[str]:
        tool = self.tools[self.tool]
        if tool == "claude":
            return ["sonnet", "opus", "fable"]
        if tool == "copilot":
            return ["auto"]
        return list(self.codex_models)

    def efforts(self) -> list[str]:
        tool = self.tools[self.tool]
        if tool == "claude":
            return list(claude.EFFORTS)
        if tool == "copilot":
            return list(copilot.EFFORTS)
        return self.codex_models.get(self.model, ["low", "medium", "high", "xhigh"])

    def open_role(self, kind: str) -> None:
        self.extra = True
        self._take_role(ROLES.index(kind))
        self.focus = TOOL

    def _take_role(self, place: int) -> None:
        if place == self.role:
            return
        self.drafts[self.role] = Draft(self.tool, self.model, self.effort, self.autocompact, self.message, self.full)
        self.role = place
        draft = self.drafts.get(place) or self._saved(ROLES[place])
        self.tool, self.model, self.effort, self.autocompact, self.message, self.full = draft.tool, draft.model, draft.effort, draft.autocompact, draft.message, draft.full

    def _saved(self, kind: str) -> Draft:
        typed = self.drafts[ROLES.index(WORKER)]
        saved = role_choice.choices(kind)
        message = saved["message"].rstrip("\n") or typed.message
        if saved == role_choice.DEFAULTS or saved["tool"] not in self.tools:
            return replace(typed, message=message)
        return Draft(self.tools.index(saved["tool"]), saved["model"], saved["effort"], saved["autocompact"], message)

    @property
    def _terminal(self) -> bool:
        return self.tools[self.tool] == terminal.TERMINAL

    def _rows(self) -> list[str]:
        if self._terminal:
            return [FOLDER, TOOL, SESSION_NAME]
        shown = [FOLDER, TOOL, SESSION_NAME, MESSAGE]
        if self.extra:
            shown.extend([ROLE, RECORD])
        compact = [COMPACT] if ROLES[self.role] in FIXED_NAMES else []
        shown.extend([MODEL, EFFORT, *compact, ACCESS])
        return shown

    def fields(self) -> list[str]:
        return [field for field in self._rows() if not self._locked(field)]

    def _locked(self, field: str) -> bool:
        fixed = ROLES[self.role] in FIXED_NAMES
        if self._terminal:
            return False
        if field == ACCESS:
            return len(ACCESS_SHOWN[self.tools[self.tool]]) == 1
        if field == COMPACT:
            return bool(role_choice.autocompact_note(self.tools[self.tool]))
        return (field == FOLDER and fixed) or (field == SESSION_NAME and fixed)

    def press(self, key: str) -> str:
        if key == ESCAPE:
            return CANCEL
        if key in ENTER:
            if ROLES[self.role] not in FIXED_NAMES:
                last_project.keep(self.root, self.projects, self.folder()[0])
            return START
        self.starting = False
        if key in (TAB, BACK_TAB):
            self._move(1 if key == TAB else -1)
        elif key == TOGGLE:
            self.extra = not self.extra
            if not self.extra and self.focus not in self.fields():
                self.focus = FOLDER
        elif self.focus == FOLDER:
            self._folder(key)
        elif self.focus == TOOL:
            selected = self._cycle(key, self.tool, len(self._offered()))
            if selected != self.tool:
                self.tool = selected
                self.model = self.effort = self.autocompact = ""
                self.full = False
        elif self.focus == ROLE:
            self._take_role(self._cycle(key, self.role, len(ROLES)))
        elif self.focus == MODEL:
            if key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN:
                self.model = self._choice(key, self.model, ["", *self.models])
            else:
                self.model = _typed(self.model, key, MODEL_CHARACTERS, RECORD_LENGTH)
            self.effort = ""
        elif self.focus == EFFORT:
            levels = self.efforts()
            self.effort = self._choice(key, self.effort, ["", *levels])
        elif self.focus == COMPACT:
            if key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN:
                self.autocompact = self._choice(key, self.autocompact, ["", *SIZES])
            else:
                self.autocompact = _typed(self.autocompact, key, SIZE_CHARACTERS, SIZE_LENGTH)
        elif self.focus == ACCESS:
            self.full = bool(self._cycle(key, int(self.full), 2))
        elif self.focus == SESSION_NAME:
            self.name = _typed(self._name_shown(), key, NAME_CHARACTERS, NAME_LENGTH)
        elif self.focus == MESSAGE:
            self.message = _typed(self.message, key, None, MESSAGE_LENGTH)
        elif self.focus == RECORD:
            self.record = _typed(self.record, key, RECORD_CHARACTERS, RECORD_LENGTH)
            self.record = self.record if not self.record or self.record[0].isalnum() else ""
        if self.focus not in self.fields():
            self.focus = FOLDER if FOLDER in self.fields() else self.fields()[0]
        return ""

    def paste(self, text: str) -> None:
        if self.focus not in TEXT_FIELDS:
            return
        self.starting = False
        for character in pasted_text(text):
            self.press(character)

    def _offered(self) -> list[str]:
        return self.tools[:-1] if ROLES[self.role] in FIXED_NAMES else self.tools

    def _move(self, step: int) -> None:
        shown = self.fields()
        place = shown.index(self.focus) if self.focus in shown else 0
        self.focus = shown[(place + step) % len(shown)]

    def _cycle(self, key: str, place: int, count: int) -> int:
        if key in RIGHT or key in cockpit.DOWN:
            return (place + 1) % count
        if key in LEFT or key in cockpit.UP:
            return (place - 1) % count
        return place

    def _choice(self, key: str, current: str, choices: list[str]) -> str:
        place = choices.index(current) if current in choices else 0
        return choices[self._cycle(key, place, len(choices))]

    def _folder(self, key: str) -> None:
        if key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN:
            self.typed = None
            self.project = self._cycle(key, self.project, len(self.projects))
        elif self.typed is not None:
            self.typed = _typed(self.typed, key, None, MESSAGE_LENGTH) or None
        elif key in PATH_STARTS:
            self.typed = key

    def _name_shown(self) -> str:
        if self.tools[self.tool] == NAMES_ITSELF:
            return self.name or ""
        return self.name if self.name is not None else self.suggestion

    def folder(self) -> tuple[Path, str]:
        if ROLES[self.role] in FIXED_NAMES:
            return self.root, self.root.name
        if self.typed is not None:
            typed = _expanded(self.typed)
            return (typed if typed.is_absolute() else self.root / typed), self.typed
        project = self.projects[self.project]
        return self.root / project, project or self.root.name

    def plan(self, taken: set[str]) -> Plan:
        folder, shown = self.folder()
        tool, role = self.tools[self.tool], ROLES[self.role]
        self.suggestion = suggested(folder, taken, terminal.ENDING if self._terminal else "")
        if self._terminal:
            plan = Plan(tool, folder, shown, self._name_shown(), WORKER, "", "")
            return replace(plan, error=self._no_terminal(plan, taken))
        name = FIXED_NAMES.get(role) or self._name_shown()
        made = tab_name.free(tab_name.of(folder), taken) if tool == NAMES_ITSELF and not name else ""
        plan = Plan(tool, folder, shown, name, role, self.record, self.message, model=self.model, effort=self.effort, full=self.full, autocompact=self.autocompact, made=made)
        plan = replace(plan, error=self._error(plan, taken))
        if plan.error:
            return plan
        verdict = self.checks.get(self.key(plan))
        if verdict is None:
            return replace(plan, pending=True, starting=self.starting)
        return replace(plan, error=verdict.error, held=verdict.held)

    def key(self, plan: Plan) -> Key:
        return (plan.tool, plan.role, plan.folder)

    def _no_terminal(self, plan: Plan, taken: set[str]) -> str:
        if not plan.folder.is_dir():
            return f"the folder {plan.shown_folder} does not exist"
        if not self.tabs:
            return NO_TAB.format(tool=plan.tool)
        return _misnamed(plan, taken)

    def _error(self, plan: Plan, taken: set[str]) -> str:
        if plan.model and not role_choice.is_model(plan.tool, plan.model):
            return f"{plan.tool} takes no model name {needs.visible(plan.model)}; use letters and digits, and start with one"
        if plan.autocompact and not _is_size(plan.autocompact):
            return f"{plan.autocompact} is no size; type a number of tokens from 100k to 10M, such as 200k"
        if not plan.folder.is_dir():
            return f"the folder {plan.shown_folder} does not exist"
        if not self._in_a_workspace(plan.folder):
            return f"the folder {plan.shown_folder} is not inside a STEER-IT workspace. Choose one that is, or make one with: steer setup FOLDER"
        if not self.which(plan.tool):
            return f"{plan.tool} is not installed: no {plan.tool} on PATH"
        if plan.tool in NEEDS_A_WINDOW and not self.windowed:
            return NO_TAB.format(tool=plan.tool)
        if plan.role in FIXED_NAMES and plan.name in taken:
            return f"an {plan.name} is live, so the cockpit starts no second one"
        return _misnamed(plan, taken)

    def _in_a_workspace(self, folder: Path) -> bool:
        if folder not in self.places:
            self.places[folder] = needs.workspace_of(folder) is not None
        return self.places[folder]

    def _settle(self, taken: set[str]) -> Plan:
        plan = self.plan(taken)
        self.held = bool(plan.held)
        self.refused = bool(plan.error) and not plan.held
        return plan

    def keys(self, taken: set[str] | None = None) -> cockpit.Bar:
        if taken is not None:
            self._settle(taken)
        enter = [("Enter", "open the worker")] if self.held else [] if self.refused else [("Enter", "start")]
        return [*enter, ("Tab", "next field"), ("←→", "choose"), *([] if self._terminal else [(TOGGLE_LABEL, "hide role and record" if self.extra else "role and record")]), ("Shift+Tab", "field before"), ("Esc", "close")]

    def wants(self) -> int:
        return len(self._rows()) + SAID_LINES + 3

    def fill(self, columns: int, rows: int, taken: set[str]) -> list[Line]:
        plan = self._settle(taken)
        fields = self._rows()
        beside = columns >= BESIDE
        width = columns // 2 - 2 if beside else columns
        style = ERROR if plan.error else FOCUSED if plan.held else ERROR if plan.full else ""
        inner = columns - 6
        said = [line.text.strip() for line in cockpit.told_lines(fitted(plan.said(), inner - 2, SAID_LINES), inner, SAID_LINES)]
        reach = [f"  {line.text.strip()}" for line in cockpit.told_lines(plan.reach(), inner, 2)] if plan.reach() else []
        hints = self._hints(columns - width - 4 if beside else columns - LABEL_WIDTH - 4)
        below = [] if beside else self._told(HINTS[self.focus].partition(". ")[0].removesuffix(".") + ".", inner - LABEL_WIDTH + 2, 1)
        for field in (ACCESS, COMPACT, EFFORT, MODEL):
            if field in fields and len(fields) + len(said) + len(reach) + len(below) > rows and self._quiet(field, plan):
                fields.remove(field)
        below = below if len(fields) + len(said) + len(reach) + len(below) <= rows else []
        reach = reach if len(fields) + len(said) + len(reach) <= rows else []
        while len(fields) + len(said) + len(below) > rows:
            spare = [field for field in fields if field != self.focus and not (field == ACCESS and plan.full)]
            if len(said) > 1:
                said.pop()
            elif spare:
                fields.remove(spare[-1])
            else:
                break
        left: list[Line] = []
        for field in fields:
            left.append(self._field(field, plan, width))
            left += [Line(f"{'':{LABEL_WIDTH + 2}}{line.text}", PLACEHOLDER) for line in below] if field == self.focus else []
        free = rows - len(left) - len(said) - len(reach)
        lead = [Line("")] if free > 0 else []
        gap = [Line("")] if free > 1 else []
        lines = [*lead, *left, *gap, *(Line(f"  {text}", style) for text in said), *(Line(text, PLACEHOLDER) for text in reach)]
        if beside:
            lines += [Line("")] * (min(len(hints) + len(lead), rows) - len(lines))
            for place, hint in enumerate(hints[: rows - len(lead)]):
                under = lines[place + len(lead)]
                if place + len(lead) >= len(lead) + len(left):
                    break
                text = cockpit.fit(under.text, width + 2)
                lines[place + len(lead)] = Line(text + hint.text, "", (*under.marks, *((len(text) + start, len(text) + end, mark) for start, end, mark in hint.marks)))
        return lines[: max(rows, 0)]

    def _choices(self) -> tuple[list[str], str]:
        if self.focus == FOLDER:
            return [project or self.root.name for project in self.projects], "" if self.typed is not None else self.projects[self.project] or self.root.name
        if self.focus == TOOL:
            return self._offered(), self.tools[self.tool]
        if self.focus == ROLE:
            return list(ROLES), ROLES[self.role]
        if self.focus == ACCESS:
            shown = list(ACCESS_SHOWN[self.tools[self.tool]])
            return shown, shown[int(self.full)]
        found = {MODEL: (self.models, self.model), EFFORT: (self.efforts(), self.effort), COMPACT: (list(SIZES), self.autocompact)}.get(self.focus)
        return (["default", *found[0]], found[1] or "default") if found else ([], "")

    def _hints(self, width: int) -> list[Line]:
        told = self._told(HINTS[self.focus], width, 2)
        choices, chosen = self._choices()
        most = max(len(self._rows()) - len(told) - 1, 1)
        first = min(max(choices.index(chosen) - most // 2, 0), max(len(choices) - most, 0)) if chosen in choices else 0
        listed = []
        for choice in choices[first : first + most]:
            text = f"{FOCUS if choice == chosen else ' '} {choice}"
            listed.append(Line(cockpit.clip(text, width), "", ((0, len(cockpit.clip(text, width)), FOCUSED if choice == chosen else PLACEHOLDER),)))
        return [Line(self.focus, "", ((0, len(self.focus), cockpit.BOLD),)), *(Line(line.text, "", ((0, len(line.text), PLACEHOLDER),)) for line in told), *listed]

    def _told(self, text: str, width: int, most: int) -> list[Line]:
        return [Line(line.text.strip(), PLACEHOLDER) for line in cockpit.told_lines(text, width, most)]

    def _quiet(self, field: str, plan: Plan) -> bool:
        chosen = {MODEL: bool(plan.model), EFFORT: bool(plan.effort), COMPACT: bool(plan.autocompact), ACCESS: not self._locked(ACCESS)}
        return field != self.focus and not chosen[field]

    def _field(self, field: str, plan: Plan, width: int) -> Line:
        focused = field == self.focus
        label = f"{FOCUS if focused else ' '} {field}".ljust(LABEL_WIDTH)
        value, style = self._value(field, plan, focused)
        room = max(width - len(label) - 1, 1)
        shown = _end(value, room) if value.endswith(CARET) else cockpit.clip(value, room)
        text = label + shown
        marks = [(0, len(label), FOCUSED if focused else PLACEHOLDER)]
        if style or focused:
            marks.append((len(label), len(text), style or cockpit.BOLD))
        return Line(text, "", tuple(marks))

    def _value(self, field: str, plan: Plan, focused: bool) -> tuple[str, str]:
        caret = CARET if focused else ""
        if field == FOLDER:
            if ROLES[self.role] in FIXED_NAMES:
                return f"{plan.shown_folder} (the workspace, fixed for this role)", PLACEHOLDER
            if self.typed is not None:
                return f"{self.typed}{caret}", ""
            return plan.shown_folder, ""
        if field == MODEL:
            value = plan.model or "default"
            return value, ""
        if field == EFFORT:
            value = plan.effort or "default"
            return value, ""
        if field == COMPACT:
            if note := role_choice.autocompact_note(plan.tool):
                return note, PLACEHOLDER
            value = plan.autocompact or "default"
            return value, ""
        if field == ACCESS:
            value = ACCESS_SHOWN[plan.tool][int(plan.full)]
            return value, ERROR if plan.full else PLACEHOLDER if plan.tool == "claude" else ""
        if field == TOOL:
            return plan.tool, ""
        if field == SESSION_NAME:
            if plan.made and not focused:
                return plan.made, PLACEHOLDER
            if plan.role in FIXED_NAMES:
                return f"{plan.name} (fixed for this role)", PLACEHOLDER
            return f"{plan.name}{caret}", ""
        if field == MESSAGE:
            return (f"{pasted_text(self.message)}{caret}", "") if self.message or focused else ("optional", PLACEHOLDER)
        if field == ROLE:
            return ROLES[self.role], ""
        return (f"{self.record}{caret}", "") if self.record or focused else ("none", PLACEHOLDER)


def _misnamed(plan: Plan, taken: set[str]) -> str:
    if plan.tool != NAMES_ITSELF and not plan.name:
        return "type a name for the session"
    if plan.name and not NAME.fullmatch(plan.name):
        return f"the name {plan.name} must start with a letter or digit"
    if plan.name in taken:
        return f"the name {plan.name} is taken by a live session; type another"
    return ""


def fitted(text: str, width: int, most: int) -> str:
    words = text.split(" ")
    paths = sorted((place for place, word in enumerate(words) if "/" in word), key=lambda place: -len(words[place]))
    room = max(width // 2, 12)
    while paths and len(textwrap.wrap(" ".join(words), max(width, 10))) > most and room >= 8:
        for place in paths:
            words[place] = cockpit.middle(words[place], room)
        room -= 4
    return " ".join(words)


def pasted_text(raw: str) -> str:
    text = LINE_BREAKS.sub(" ", raw).replace("\t", " ")
    return "".join(character for character in text if character.isprintable())


def pasted_lines(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    return "".join(character for character in text if character == "\n" or character.isprintable())


def suggested(folder: Path, taken: set[str], ending: str = "") -> str:
    base = "".join(character if character in NAME_CHARACTERS else "-" for character in folder.name).strip("-._")[: NAME_LENGTH - 4 - len(ending)] or NO_NAME
    base += ending
    if base not in taken:
        return base
    return next(f"{base}-{number}" for number in range(2, len(taken) + 3) if f"{base}-{number}" not in taken)


def _expanded(typed: str) -> Path:
    try:
        return Path(typed).expanduser()
    except RuntimeError:
        return Path(typed)


def _is_size(text: str) -> bool:
    try:
        return bool(tokens(text))
    except SourceError:
        return False


def _typed(text: str, key: str, allowed: set[str] | None, longest: int) -> str:
    if key in ERASE:
        return text[:-1]
    if key == CLEAR:
        return ""
    if len(key) != 1 or not key.isprintable() or (allowed is not None and key not in allowed) or len(text) >= longest:
        return text
    return text + key


def _end(text: str, room: int) -> str:
    if cockpit.width_of(text) <= room:
        return text
    while text and cockpit.width_of(text) > room - 1:
        text = text[1:]
    return "…" + text
