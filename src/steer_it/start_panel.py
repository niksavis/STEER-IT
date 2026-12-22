import re
import shutil
import textwrap
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from steer_it import claude, cockpit, codex, copilot, needs, privacy, role, role_choice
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
WIDEST = 60
MARGIN = 4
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
RECORD_LENGTH = 128
MESSAGE_LENGTH = 2000
NAME_LENGTH = 64
CARET = "▏"
FOCUS = "▶"
BORDER = "38;5;75"
FOCUSED = cockpit.SELECTED_LINE
PLACEHOLDER = cockpit.GREY
ERROR = f"{cockpit.BOLD};{cockpit.NEEDS_LINE}"
NO_NAME = "session"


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

    @property
    def saves(self) -> bool:
        return self.role in FIXED_NAMES and not self.record

    def said(self) -> str:
        if self.held:
            names = ", ".join(needs.visible(privacy.name_of(session)) for session in self.held)
            return f"{self.shown_folder} already has a worker: {names}. Enter opens it; {TOGGLE_LABEL} for another role"
        if self.error:
            return f"cannot start: {self.error}"
        named = f"as {self.name}" if self.name else "(Codex names the session)"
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
    ) -> None:
        self.root = root
        self.checks = Checks(rule)
        self.projects = projects or [""]
        self.which = which
        self.windowed = windowed
        installed = [tool for tool in TOOLS if which(tool)]
        self.tools = installed or [TOOLS[0]]
        self.project = next((place for place, project in enumerate(self.projects) if near and near in (project, Path(project).name)), 0)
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
        now = Draft(self.tool, self.model, self.effort, self.autocompact, self.message, self.full)
        if kind not in FIXED_NAMES:
            return replace(now, autocompact="")
        saved = role_choice.choices(kind)
        message = saved["message"].rstrip("\n") or self.message
        if saved == role_choice.DEFAULTS or saved["tool"] not in self.tools:
            return replace(now, message=message)
        return Draft(self.tools.index(saved["tool"]), saved["model"], saved["effort"], saved["autocompact"], message)

    def _rows(self) -> list[str]:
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
        if field == ACCESS:
            return len(ACCESS_SHOWN[self.tools[self.tool]]) == 1
        if field == COMPACT:
            return bool(role_choice.autocompact_note(self.tools[self.tool]))
        return (field == FOLDER and fixed) or (field == SESSION_NAME and (fixed or self.tools[self.tool] == NAMES_ITSELF))

    def press(self, key: str) -> str:
        if key == ESCAPE:
            return CANCEL
        if key in ENTER:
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
            selected = self._cycle(key, self.tool, len(self.tools))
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
                self.model = _typed(self.model, key, NAME_CHARACTERS, NAME_LENGTH)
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
        for character in text:
            self.press(character)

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
        self.suggestion = suggested(folder, taken)
        name = FIXED_NAMES.get(role) or ("" if tool == NAMES_ITSELF else self.name if self.name is not None else self.suggestion)
        plan = Plan(tool, folder, shown, name, role, self.record, self.message, model=self.model, effort=self.effort, full=self.full, autocompact=self.autocompact)
        plan = replace(plan, error=self._error(plan, taken))
        if plan.error:
            return plan
        verdict = self.checks.get(self.key(plan))
        if verdict is None:
            return replace(plan, pending=True, starting=self.starting)
        return replace(plan, error=verdict.error, held=verdict.held)

    def key(self, plan: Plan) -> Key:
        return (plan.tool, plan.role, plan.folder)

    def _error(self, plan: Plan, taken: set[str]) -> str:
        if plan.model and not NAME.fullmatch(plan.model):
            return "start the model name with a letter or digit"
        if plan.autocompact and not _is_size(plan.autocompact):
            return f"{plan.autocompact} is no size; type a number of tokens from 100k to 10M, such as 200k"
        if not plan.folder.is_dir():
            return f"the folder {plan.shown_folder} does not exist"
        if not self._in_a_workspace(plan.folder):
            return f"the folder {plan.shown_folder} is not inside a STEER-IT workspace"
        if not self.which(plan.tool):
            return f"{plan.tool} is not installed: no {plan.tool} on PATH"
        if plan.tool in NEEDS_A_WINDOW and not self.windowed:
            return f"{plan.tool} needs a window: run the cockpit with steer --host"
        if plan.role in FIXED_NAMES and plan.name in taken:
            return f"an {plan.name} is live, so the cockpit starts no second one"
        if plan.tool != NAMES_ITSELF and not plan.name:
            return "type a name for the session"
        if plan.name and not NAME.fullmatch(plan.name):
            return f"the name {plan.name} must start with a letter or digit"
        if plan.name in taken:
            return f"the name {plan.name} is taken by a live session; type another"
        return ""

    def _in_a_workspace(self, folder: Path) -> bool:
        if folder not in self.places:
            self.places[folder] = needs.workspace_of(folder) is not None
        return self.places[folder]

    def keys(self) -> cockpit.Bar:
        enter = [("Enter", "open it")] if self.held else [] if self.refused else [("Enter", "start")]
        return [*enter, ("Tab", "next"), ("Esc", "cancel"), (TOGGLE_LABEL, "role")]

    def box(self, columns: int, rows: int, taken: set[str]) -> list[Line]:
        width = min(WIDEST, max(columns - MARGIN, 0)) if columns > MARGIN + 20 else columns
        inner = max(width - 4, 1)
        plan = self.plan(taken)
        self.held = bool(plan.held)
        self.refused = bool(plan.error) and not plan.held
        fields = self._rows()
        said = cockpit.told_lines(fitted(plan.said(), inner - 2, SAID_LINES), inner + 1, SAID_LINES)
        told = [(line.text.lstrip(), ERROR if plan.error else FOCUSED if plan.held else PLACEHOLDER) for line in said]
        keys = [(line.text.lstrip(), line.marks) for line in cockpit.key_lines(self.keys(), inner, 2)]
        rest = len(told) + len(keys)
        for field in (ACCESS, COMPACT, EFFORT, MODEL):
            if field in fields and len(fields) + rest + 2 > rows and self._quiet(field, plan):
                fields.remove(field)
        while len(fields) + len(told) + len(keys) + 2 > rows:
            spare = [field for field in fields if field != self.focus and not (field == ACCESS and plan.full)]
            if len(told) > 1:
                told.pop()
            elif spare:
                fields.remove(spare[-1])
            else:
                break
        body: list[tuple[str, tuple[tuple[int, int, str], ...]] | None] = [None]
        body += [self._field(field, plan, inner) for field in fields]
        body += [None, *((text, ((0, len(text), style),)) for text, style in told), None]
        body += [(text, tuple((start - 1, end - 1, style) for start, end, style in marks)) for text, marks in keys]
        while len(body) + 2 > rows and None in body:
            body.remove(None)
        body = body[: max(rows - 2, 0)]
        return [_top(width), *(_side(part, inner) for part in body), _bottom(width)][: max(rows, 0)]

    def _quiet(self, field: str, plan: Plan) -> bool:
        chosen = {MODEL: bool(plan.model), EFFORT: bool(plan.effort), COMPACT: bool(plan.autocompact), ACCESS: not self._locked(ACCESS)}
        return field != self.focus and not chosen[field]

    def _field(self, field: str, plan: Plan, inner: int) -> tuple[str, tuple[tuple[int, int, str], ...]]:
        focused = field == self.focus
        label = f"{FOCUS if focused else ' '} {field}".ljust(LABEL_WIDTH)
        value, style = self._value(field, plan, focused)
        room = max(inner - len(label), 1)
        shown = _end(value, room) if value.endswith(CARET) else cockpit.clip(value, room)
        text = label + shown
        marks = [(0, len(label), FOCUSED if focused else cockpit.BOLD)]
        if style:
            marks.append((len(label), len(text), style))
        return text, tuple(marks)

    def _value(self, field: str, plan: Plan, focused: bool) -> tuple[str, str]:
        caret = CARET if focused else ""
        if field == FOLDER:
            if ROLES[self.role] in FIXED_NAMES:
                return f"{plan.shown_folder} (the workspace, fixed for this role)", PLACEHOLDER
            if self.typed is not None:
                return f"{self.typed}{caret}", ""
            return (f"‹ {plan.shown_folder} ›  ←→, or type / ~ ." if focused else plan.shown_folder), ""
        if field == MODEL:
            value = plan.model or "default"
            hint = "←→ or type" if self.models else "type a model"
            return (f"‹ {value} ›  {hint}" if focused else value), ""
        if field == EFFORT:
            value = plan.effort or "default"
            return (f"‹ {value} ›  ←→" if focused else value), ""
        if field == COMPACT:
            if note := role_choice.autocompact_note(plan.tool):
                return note, PLACEHOLDER
            value = plan.autocompact or "default"
            return (f"‹ {value} ›  ←→ or type, as in 200k" if focused else value), ""
        if field == ACCESS:
            value = ACCESS_SHOWN[plan.tool][int(plan.full)]
            return (f"‹ {value} ›" if focused else value), ERROR if plan.full else PLACEHOLDER if plan.tool == "claude" else ""
        if field == TOOL:
            several = len(self.tools) > 1
            return (f"‹ {plan.tool} ›   ←→" if focused and several else plan.tool), ""
        if field == SESSION_NAME:
            if plan.tool == NAMES_ITSELF and plan.role not in FIXED_NAMES:
                return "Codex names the session", PLACEHOLDER
            if plan.role in FIXED_NAMES:
                return f"{plan.name} (fixed for this role)", PLACEHOLDER
            return f"{plan.name}{caret}", ""
        if field == MESSAGE:
            return (f"{pasted_text(self.message)}{caret}", "") if self.message or focused else ("optional", PLACEHOLDER)
        if field == ROLE:
            return (f"‹ {ROLES[self.role]} ›   ←→" if focused else ROLES[self.role]), ""
        return (f"{self.record}{caret}", "") if self.record or focused else ("none", PLACEHOLDER)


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


def suggested(folder: Path, taken: set[str]) -> str:
    base = "".join(character if character in NAME_CHARACTERS else "-" for character in folder.name).strip("-._")[: NAME_LENGTH - 4] or NO_NAME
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


def message_box(title: str, body: list[str], columns: int, rows: int) -> list[Line]:
    width = min(WIDEST, max(columns - MARGIN, 0)) if columns > MARGIN + 20 else columns
    inner = max(width - 4, 1)
    lines = [part for text in body for part in (textwrap.wrap(text, inner if cockpit.width_of(text) == len(text) else max(inner // 2, 1)) or [""])]
    most = max(rows - 3, 0)
    if len(lines) > most:
        lines = [line for line in lines if line]
    if len(lines) > most:
        lines = [cockpit.clip(f"… {line}" if place == 0 else line, inner) for place, line in enumerate(lines[len(lines) - most :])]
    close = "[any key] close"
    parts = [*((line, ()) for line in lines), (close, ((0, 9, cockpit.BOLD),))]
    return [_top(width, f" {title} "), *(_side(part, inner) for part in parts), _bottom(width)][: max(rows, 0)]


def _top(width: int, title: str = " New session ") -> Line:
    text = cockpit.clip(f"╭─{title}" + "─" * max(width - len(title) - 3, 0) + "╮", width)
    return Line(text, "", ((0, 2, BORDER), (2, 2 + len(title), cockpit.BOLD), (2 + len(title), len(text), BORDER)))


def _bottom(width: int) -> Line:
    text = "╰" + "─" * max(width - 2, 0) + "╯"
    return Line(text[:width], "", ((0, len(text[:width]), BORDER),))


def _side(part: tuple[str, tuple[tuple[int, int, str], ...]] | None, inner: int) -> Line:
    text, marks = part or ("", ())
    shown = cockpit.fit(text, inner)
    keep = len(cockpit.clip(text, inner))
    inside = tuple((start + 2, min(end, keep) + 2, style) for start, end, style in marks if start < keep and end > start)
    return Line(f"│ {shown} │", "", ((0, 1, BORDER), *inside, (len(shown) + 3, len(shown) + 4, BORDER)))


def over(lines: list[Line], box: list[Line], columns: int, room: int) -> list[Line]:
    if not box:
        return lines
    width = max(cockpit.width_of(line.text) for line in box)
    left = max((columns - width) // 2, 0)
    top = max((room - len(box)) // 2, 0)
    shown = [_dim(line) for line in lines[:room]] + lines[room:]
    while len(shown) < top + len(box):
        shown.append(Line(""))
    for place, part in enumerate(box):
        shown[top + place] = _placed(shown[top + place], part, left, width)
    return shown


def _dim(line: Line) -> Line:
    return Line(line.text, cockpit.GREY if line.text.strip() else "", (), line.row)


def _placed(under: Line, part: Line, left: int, width: int) -> Line:
    before = _take(under.text, left)
    before += " " * (left - cockpit.width_of(before))
    after = _skip(under.text, left + width)
    middle = cockpit.fit(part.text, width)
    text = before + middle + after
    start = len(before)
    marks = [(0, start, cockpit.GREY)] if start else []
    marks += [(begin + start, end + start, style) for begin, end, style in part.marks if end > begin]
    if after:
        marks.append((start + len(middle), len(text), cockpit.GREY))
    return Line(text, "", tuple(marks), under.row)


def _take(text: str, room: int) -> str:
    taken = ""
    for character in text:
        if cockpit.width_of(taken + character) > room:
            break
        taken += character
    return taken


def _skip(text: str, room: int) -> str:
    used = 0
    for place, character in enumerate(text):
        if used >= room:
            return text[place:]
        used += cockpit.width_of(character)
        if used > room:
            return " " + text[place + 1 :]
    return ""
