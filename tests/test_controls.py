import ast
import contextlib
import importlib
import io
import json
import re
import shlex
import sys
import textwrap
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from unittest import mock

from steer_it import cli, cockpit, controls, engine, goal_form, goals, keys, mouse, openings, person_page, start_panel, watch

SOURCE = Path(controls.__file__).resolve().parent
KEYS = {
    "Up": cockpit.UP, "Down": cockpit.DOWN, "Left": start_panel.LEFT, "Right": start_panel.RIGHT, "PgUp": (cockpit.PAGE_UP,), "PgDn": (cockpit.PAGE_DOWN,),
    "Home": cockpit.HOME, "End": cockpit.END, "Enter": start_panel.ENTER, "Tab": ("\t",), "Shift+Tab": (start_panel.BACK_TAB,), "Space": (" ",), "Esc": ("\x1b",),
    "Del": ("\x1b[3~",), "Backspace": start_panel.ERASE, "Ctrl+U": ("\x15",), "Ctrl+R": ("\x12",), "F6": ("\x1b[17~",), "F7": ("\x1b[18~",), "F8": ("\x1b[19~",), **{f"Alt+{number}": (engine.alt(number),) for number in range(6)}, "F12": ("\x1b[24~",),
}
IN_WORDS = {
    "click on a session", "double click on a session", "click on a key name", "wheel", "click on a tab", "click on a task", "click on an option", "click", "a character", "a pasted text",
    "any key", "any other key", "Ctrl+C", "F9", "F10", *(key for bound in keys.DEFAULTS.values() for key in bound),
}
BRANCHES = {
    ("goal_form.Form.press", "key == ESCAPE"): "goal-close",
    ("goal_form.Form.press", "key in ENTER"): "goal-check",
    ("goal_form.Form.press", "key in (TAB, BACK_TAB)"): "goal-field",
    ("goal_form.Form.press", "key in (TAB, BACK_TAB) / key == TAB"): "goal-field",
    ("goal_form.Form.press", "key in cockpit.UP + cockpit.DOWN"): "goal-line",
    ("goal_form.Form.press", "key in cockpit.UP + cockpit.DOWN / key in cockpit.DOWN"): "goal-line",
    ("goal_form.Field.press", "self.choices / key in RIGHT"): "goal-choice",
    ("goal_form.Field.press", "self.choices / key in LEFT"): "goal-choice",
    ("goal_form.Field.press", "not (self.choices) / key in ERASE and self.at"): "goal-erase",
    ("goal_form.Field.press", "not (self.choices) / key == DELETE"): "goal-erase",
    ("goal_form.Field.press", "not (self.choices) / key == CLEAR"): "goal-erase",
    ("goal_form.Field.press", "not (self.choices) / key in LEFT + RIGHT"): "goal-caret",
    ("goal_form.Field.press", "not (self.choices) / key in LEFT + RIGHT / key in RIGHT"): "goal-caret",
    ("goal_form.Field.press", "not (self.choices) / key in (*cockpit.HOME, *cockpit.END)"): "goal-caret",
    ("goal_form.Field.press", "not (self.choices) / key in (*cockpit.HOME, *cockpit.END) / key in cockpit.HOME"): "goal-caret",
    ("goal_form.Form._answered", "key == 'y'"): "goal-yes",
    ("goal_form.Form._answered", "key == 'y' and self.blocked"): "goal-yes",
    ("goal_form.Form._answered", "key == 'y' and self.proposal is not None and (not self.is_read)"): "goal-yes",
    ("goal_form.Form._answered", "key == 'n' and self.proposal is not None"): "proposal-no",
    ("goal_form.Form._answered", "key in (ESCAPE, 'n')"): "goal-no",
    ("cockpit.View.press", "key in UP or key in DOWN"): "choose-near",
    ("cockpit.View.press", "key in UP or key in DOWN / rows / not (place is None) / key in UP"): "choose-near",
    ("cockpit.View.press", "key in (PAGE_UP, PAGE_DOWN) and rows"): "choose-page",
    ("cockpit.View.press", "key in (PAGE_UP, PAGE_DOWN) and rows / key == PAGE_UP"): "choose-page",
    ("cockpit.View.press", "key in (*HOME, *END) and rows"): "choose-end",
    ("cockpit.View.press", "key in (*HOME, *END) and rows / key in HOME"): "choose-end",
    ("cockpit.View.press", "key == 'i'"): "idle",
    ("cockpit.View.press", "key == 'h'"): "helpers",
    ("cockpit.View.press", "key == 'z'"): "usage",
    ("cockpit.View.press", "key == 'd'"): "details",
    ("cockpit.View.press", "key == 't'"): "changes",
    ("cockpit.View.press", "key == ESCAPE"): "front-page",
    ("cockpit.View.press", "key == ORCHESTRATOR_KEY and (lead := self.leads('orchestrator'))"): "choose-orchestrator",
    ("cockpit.View.press", "key in ('w', NEXT_WAIT) and (waiting := self.next_wait())"): "choose-waiting",
    ("cockpit.View.press", "key in ('w', NEXT_WAIT)"): "choose-waiting",
    ("cockpit.View.press", "key == 'e'"): "ended",
    ("consent.Asking.press", "pressed != NO or not self.open()"): "question-no question-no-more",
    ("room_notice.Asking.press", "key == KEY and (not self.ends)"): "room-size",
    ("room_notice.Asking.press", "key != YES"): "room-yes room-no",
    ("openings.Goals.press", "key in LEFT_RIGHT"): "goals-project",
    ("openings.Goals.press", "key in ('\\r', '\\n')"): "goals-open-one",
    ("openings.Goals.press", "key in ways / key in (*cockpit.UP, *cockpit.DOWN)"): "goals-line",
    ("openings.Goals.press", "key in ways / key in cockpit.HOME"): "goals-end",
    ("openings.Goals.press", "key in LEFT_RIGHT / key in LEFT_RIGHT[2:]"): "goals-project",
    ("start_panel.Panel.press", "key == ESCAPE"): "panel-cancel",
    ("start_panel.Panel.press", "key in ENTER"): "panel-start panel-worker",
    ("start_panel.Panel.press", "key in (TAB, BACK_TAB)"): "panel-field",
    ("start_panel.Panel.press", "key in (TAB, BACK_TAB) / key == TAB"): "panel-field",
    ("start_panel.Panel.press", "key == TOGGLE"): "panel-more",
    ("start_panel.Panel.press", "not (self.focus == FOLDER) / not (self.focus == TOOL) / not (self.focus == ROLE) / self.focus == MODEL / key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN"): "panel-choice",
    ("start_panel.Panel.press", "not (self.focus == FOLDER) / not (self.focus == TOOL) / not (self.focus == ROLE) / not (self.focus == MODEL) / not (self.focus == EFFORT) / self.focus == COMPACT / key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN"): "panel-choice",
    ("start_panel.Panel._cycle", "key in RIGHT or key in cockpit.DOWN"): "panel-choice panel-access",
    ("start_panel.Panel._cycle", "key in LEFT or key in cockpit.UP"): "panel-choice panel-access",
    ("start_panel.Panel._folder", "key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN"): "panel-choice",
    ("start_panel.Panel._folder", "not (self.typed is not None) / key in PATH_STARTS"): "panel-path",
    ("start_panel._typed", "key in ERASE"): "panel-erase",
    ("start_panel._typed", "key == CLEAR"): "panel-erase",
    ("watch.closes_panel", "return docking and key in CLOSE_KEYS"): "docked-close beside-close",
    ("watch._watch", "digits.typed and (key == ESCAPE or (key in NEEDS_NUMBER and digits.unknown()))"): "number-back number-unknown",
    ("watch._watch", "key == cockpit.NEXT_WAIT"): "choose-waiting docked-next beside-next goals-waiting tasks-waiting task-others tab-waiting",
    ("watch._watch", "starter.popup[:1] == (openings.HELP,) and (not mouse.is_event(key)) / tasks.open or key in (ESCAPE, team.ALL_KEYS, ' ', *'\\r\\n')"): "keys-close",
    ("watch._watch", "starter.popup / key != cockpit.FOR_YOU and (not docking or key != CLOSE_KEYS[1])"): "tasks-open docked-close beside-close",
    ("watch._watch", "not goals.open and key in STOP_KEYS"): "ask-stop",
    ("watch._watch", "not goals.open and key == room_notice.KEY"): "room-ask",
    ("watch._watch", "key in (consent.KEY, consent.NO) and hidden and (not asks) and (not goals.open)"): "question-hidden",
    ("watch._watch", "not goals.open and (not asks) and (key == cockpit.NOT_ASKED[0])"): "not-a-question",
    ("watch._watch", "key == mouse.KEY"): "mouse goals-others",
    ("watch._watch", "key == 'q'"): "quit goals-others",
    ("watch._watch", "key == consent.KEY and (asks or not goals.open)"): "question-yes activity-on activity-off",
    ("watch._watch", "key == team.ALL_KEYS and (not goals.open)"): "all-keys",
    ("watch._watch", "key == passkey_notice.KEY and confirmable"): "passkeys goals-others",
    ("watch._watch", "key == exchange_notice.KEY and holding"): "let-go-on goals-others",
    ("watch._watch", "key == goal_propose.KEY and proposed"): "read-proposal goals-others",
    ("watch._watch", "key == version_notice.KEY and installed and loads and (not goals.open)"): "load-version",
    ("watch._watch", "key == ESCAPE and level == 'goals' and goals.leave()"): "goals-close",
    ("watch._watch", "key == 'b' or (key == ESCAPE and level == 'goals')"): "goals-open goals-close",
    ("watch._watch", "key == ESCAPE and level == 'screen'"): "screen-close",
    ("watch._watch", "key == ' ' and view.big and (not goals.open) and (not reading)"): "cards-or-board",
    ("watch._watch", "key in (' ', LOOK) and (not goals.open)"): "look look-in-full screen-close-again beside-look",
    ("watch._watch", "not goals.open and key == DOCK_KEY and view.tabs"): "write beside-write",
    ("watch._watch", "not goals.open and key == 'y'"): "approve",
    ("watch._watch", "not goals.open and key == cockpit.ORCHESTRATOR_KEY and (view.leads('orchestrator') is None)"): "start-orchestrator",
    ("watch._watch", "not goals.open and key in DIGITS"): "choose-number",
    ("watch._box_closed", "return first_look and key == consent.KEY"): "note-activity-off",
    ("watch._keep", "key == 'z'"): "usage",
    ("watch._keep", "key == 't'"): "changes",
    ("watch._keep", "key == 'd'"): "details",
    ("watch._keep", "key == ESCAPE and was_away"): "front-page",
    ("watch._opens", "key != DOCK_KEY"): "write-in-herdr",
    ("watch._opens", "key != DOCK_KEY / return key in '\\r\\n'"): "open",
    ("watch.Starter.press", "self.stopping is not None / key == 'y' and self._too_soon()"): "stop-yes",
    ("watch.Starter.press", "self.stopping is not None / key == 'y'"): "stop-yes",
    ("watch.Starter.press", "panel is None / key != 's'"): "new-session goals-others",
    ("watch.Starter.swallows", "self.mode or key not in ANSWERS or time.monotonic() - self.closed_at >= SWALLOW_FOR"): "late-answer",
    ("cockpit_rules.Rules.key", "now - self.drawn_at < HOLD_BACK_FOR / return key in STILL_WORK"): "front-page quit",
    ("cockpit_rules.Rules.key", "now - self.drawn_at < HOLD_BACK_FOR / self.held_back = self.held_back or key not in STILL_WORK"): "front-page quit",
    ("watch._watch", "key in (person_page.KEY, cockpit.FOR_YOU)"): "tasks-open goals-others tab-tasks",
    ("watch._watch", "key in (person_page.KEY, cockpit.FOR_YOU) / key == cockpit.FOR_YOU"): "tasks-open goals-others tab-tasks",
    ("watch._watch", "tasks.open / key == DOCK_KEY"): "tasks-session task-session",
    ("watch._watch", "tasks.open / key not in (mouse.KEY, team.ALL_KEYS, 'q')"): "tasks-others task-others",
    ("watch._watch", "not above.on and key in (above_page.WHOLE, above_page.NOT_ASKED, *above_page.NUMBERS)"): "above-hide above-not-asked above-answer",
    ("watch._watch", "above.on / key == cockpit.FOR_YOU and starter.mode"): "above-open",
    ("watch._watch", "above.on / key == cockpit.FOR_YOU"): "above-open",
    ("watch._watch", "above.on / key == CLOSE_KEYS[1]"): "docked-close",
    ("watch._watch", "above.on / key != cockpit.NEXT_WAIT"): "docked-next",
    ("above.Above.press", "key == WHOLE"): "above-hide",
    ("above.Above.press", "key == NOT_ASKED"): "above-not-asked",
    ("above.Above.press", "key in NUMBERS"): "above-answer",
    ("person_page.Tasks.press", "key == cockpit.FOR_YOU"): "task-back task-text-stop",
    ("person_page.Tasks.press", "key == ESCAPE"): "tasks-close task-back",
    ("person_page.Tasks.press", "self.rescued and key != ESCAPE"): "task-back",
    ("person_page.Tasks.press", "key == KEY"): "tasks-close task-close",
    ("person_page.Tasks.press", "key in ENTER"): "tasks-open-one task-enter",
    ("person_page.Tasks.press", "key in CHOICES"): "tasks-answer task-choose",
    ("person_page.Tasks.press", "key == 'c'"): "tasks-answer task-write",
    ("person_page.Tasks.press", "key == 'x'"): "tasks-answer task-remove",
    ("person_page.Tasks.press", "key == 'u'"): "tasks-answer task-take-back",
    ("person_page.Tasks._type", "not (field is None or task is None) / key == ESCAPE"): "task-text-stop",
    ("person_page.Tasks._type", "not (field is None or task is None) / key in ENTER"): "task-send",
    ("person_page.Tasks._type", "not (field is None or task is None) / not (clicked) / key in (cockpit.PAGE_UP, cockpit.PAGE_DOWN)"): "task-text-read",
    ("person_page.Tasks._type", "not (field is None or task is None) / not (clicked) / key in (cockpit.PAGE_UP, cockpit.PAGE_DOWN) / key == cockpit.PAGE_DOWN"): "task-text-read",
}
GIVE_NO_MEANING = {"watch.Aim.pressed", "watch.Digits.pressed", "watch.Sight.pressed"}
READ_ANOTHER_WAY = {
    "above.Above.press: NUMBERS.index(key)", "cockpit.View.press: NEAR.get(key, key)",
    "person_page.Tasks._go: key in ways", "person_page.Tasks._go: key in {**ways, **pages}", "person_page.Tasks._go: ways[key]", "person_page.Tasks._go: {**ways, **pages}[key]", "person_page.Tasks._pick: key.removeprefix(PICK)",
    "person_page.Tasks._type: key.removeprefix(PASTED)", "person_page.Tasks._type: key.startswith(PASTED)", "person_page.Tasks.press: int(key)", "person_page.Tasks.press: key.startswith(PICK)",
    "goal_form.Form._answered: key in steps", "goal_form.Form._answered: steps[key]", "goal_form.opened: KEYS[key]", "goal_form.Field.put: self.text[:self.at] + text", "goal_form.Field.put: len(text)", "watch.Starter._fill: key.startswith(start_panel.PASTED)", "watch.Starter._fill: key.removeprefix(start_panel.PASTED)", "goal_form.Field.press: len(key)", "goal_form.Field.press: key.isprintable()", "watch._watch: key in goal_form.KEYS",
    "mouse.Mouse.act: EVENT.fullmatch(token)", "mouse.is_event: token.startswith('\\x1b[<')", "openings.Goals.press: key in pages", "openings.Goals.press: key in ways", "openings.Goals.press: pages[key]", "openings.Goals.press: ways[key]",
    "start_panel.Panel._folder: self.typed = key", "start_panel._typed: key not in allowed", "start_panel._typed: key.isprintable()", "start_panel._typed: len(key)",
    "start_panel._typed: text + key", "watch.Digits.key: self.typed + digit", "watch.Starter.press: key.removeprefix(start_panel.PASTED)", "watch.Starter.press: key.startswith(start_panel.PASTED)",
}
SCROLLS_GOALS = "goals-open-one goals-line goals-page goals-end goals-project"
IN_TASKS, IN_TASK = "tasks-close tasks-line tasks-page tasks-open-one tasks-answer", "task-back task-close task-read task-mark task-choose task-enter task-write task-remove task-take-back"
TYPES = "task-text-type"
CHANGES_GOALS, READS_ON = "goals-add goals-change goals-finish", "goal-read"
MOUSE = {"wheel": "choose-wheel goals-line keys-click tasks-line task-read task-text-read above-read", "open": "open goals-click tasks-click", "key": "press-by-click goals-others tasks-others tasks-pick above-answer above-not-asked", "row": "choose-click goals-click tasks-click"}
TMUX = {"F6": "tab-waiting", "F7": "tab-scroll docked-scroll", "F8": "tab-tasks", "F9": "tab-near", "F10": "tab-near", "F12": "tab-cockpit", "M-{number}": "above-answer above-hide above-not-asked", "MouseDown1Status": "tab-click", "DoubleClick1Status": "tab-click", "TripleClick1Status": "tab-click"}
TMUX |= {keys.in_tmux(key): TMUX[keys.ALWAYS[action]] for action, own in keys.DEFAULTS.items() for key in own}
READS_THE_KEYBOARD = {"watch._pressed", "watch._until_released"}
ROWS = {action.name: action for action in controls.ACTIONS}

type Found = dict[tuple[str, str], set[str]]


@dataclass(frozen=True)
class Function:
    name: str
    node: ast.FunctionDef
    known: dict[str, object]

    def taken(self, place: int) -> str:
        names = [one for one in self.node.args.args if one.arg != "self"]
        one = names[place] if place < len(names) else None
        return one.arg if one and (one.annotation is None or ast.unparse(one.annotation) == "str") else ""

    def is_called_by(self, call: ast.expr, caller: "Function") -> bool:
        if isinstance(call, ast.Name):
            return self.name == f"{caller.name.partition('.')[0]}.{call.id}"
        if not isinstance(call, ast.Attribute) or self.node.name != call.attr:
            return False
        if isinstance(call.value, ast.Name) and call.value.id == "self":
            return self.name.rpartition(".")[0] == caller.name.rpartition(".")[0]
        if isinstance(call.value, ast.Name) and isinstance(caller.known.get(call.value.id), ModuleType):
            return self.name == f"{call.value.id}.{call.attr}"
        return self.name.count(".") > 1


def tokens_of(name: str) -> set[str]:
    return {token for key in ROWS[name].keys if key not in IN_WORDS for token in KEYS.get(key, (key,))}


def typed(value: object, whole: bool) -> set[str]:
    if isinstance(value, str):
        value = (value,) if whole else tuple(value)
    if not isinstance(value, (tuple, list, set, frozenset)) or not all(isinstance(one, str) for one in value):
        return set()
    return set(value) if all(len(one) == 1 or one.startswith("\x1b") for one in value) else set()


def functions(module: str, code: str, known: dict[str, object]) -> list[Function]:
    found = []

    def walk(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                name = f"{where}.{child.name}"
                if isinstance(child, ast.FunctionDef):
                    found.append(Function(name, child, known))
                walk(child, name)

    walk(ast.parse(code), module)
    return found


def of_the_source() -> list[Function]:
    return [one for path in sorted(SOURCE.glob("*.py")) if not path.stem.startswith("__") for one in functions(path.stem, path.read_text(encoding="utf-8"), vars(importlib.import_module(f"steer_it.{path.stem}")))]


def mentions(node: ast.AST, key: str) -> bool:
    return any(isinstance(one, ast.Name) and one.id == key for one in ast.walk(node))


def conditions(node: ast.AST, key: str, above: dict[ast.AST, ast.AST]) -> str:
    told, own = list[str](), ""
    while node in above:
        node, child = above[node], node
        if isinstance(node, ast.FunctionDef) or (isinstance(node, ast.For) and mentions(node.target, key)):
            break
        if isinstance(node, (ast.If, ast.IfExp, ast.While)):
            body = node.body if isinstance(node.body, list) else [node.body]
            if child is node.test:
                own = ast.unparse(node.test)
            elif child in body:
                told.insert(0, ast.unparse(node.test))
            elif not mentions(node.test, key):
                told.insert(0, f"not ({ast.unparse(node.test)})")
        elif isinstance(node, ast.For):
            told.insert(0, f"for {ast.unparse(node.target)} in {ast.unparse(node.iter)}")
        elif isinstance(node, ast.match_case):
            told.insert(0, f"case {ast.unparse(node.pattern)}")
        elif isinstance(node, ast.Match):
            told.insert(0, f"match {ast.unparse(node.subject)}")
        elif not own and isinstance(node, ast.stmt):
            own = ast.unparse(node)
    return " / ".join([*told, own])


def nodes_above(function: Function) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(function.node) for child in ast.iter_child_nodes(node)}


def loops(source: list[Function]) -> tuple[list[tuple[Function, str]], set[str]]:
    keys: list[tuple[Function, str]] = []
    unread: set[str] = set()
    for function in source:
        above = nodes_above(function)
        lists: set[str] = set()
        for node in above:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_pressed":
                user = above[node]
                if isinstance(user, ast.Assign) and isinstance(user.targets[0], ast.Name):
                    lists.add(user.targets[0].id)
                elif isinstance(user, ast.For) and isinstance(user.target, ast.Name):
                    keys.append((function, user.target.id))
                else:
                    unread.add(f"{function.name}: {ast.unparse(user)}")
        for node in above:
            if isinstance(node, ast.Name) and node.id in lists and isinstance(node.ctx, ast.Load):
                user = above[node]
                if isinstance(user, ast.For) and node is user.iter and isinstance(user.target, ast.Name):
                    keys.append((function, user.target.id))
                elif not (isinstance(user, ast.Compare) and isinstance(user.ops[0], ast.Is)):
                    unread.add(f"{function.name}: {ast.unparse(user)}")
    return keys, unread


def read(source: list[Function]) -> tuple[Found, set[str]]:
    found: Found = {}
    left, unread = loops(source)
    done = set[tuple[str, str]]()
    while left:
        function, key = left.pop()
        if (function.name, key) in done:
            continue
        done.add((function.name, key))
        above = nodes_above(function)
        for node in above:
            if not isinstance(node, ast.Name) or node.id != key or not isinstance(node.ctx, ast.Load):
                continue
            user = above[node]
            if isinstance(user, ast.Call) and node in user.args:
                takers = [(one, name) for one in source if one.is_called_by(user.func, function) and (name := one.taken(user.args.index(node)))]
                left += takers
                if takers:
                    continue
            if isinstance(user, ast.Compare) and isinstance(user.ops[0], (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
                try:
                    values = [eval(ast.unparse(side), dict(function.known)) for side in (user.left, *user.comparators) if side is not node]
                except (NameError, AttributeError):
                    values = []
                if keys := {one for value in values for one in typed(value, isinstance(user.ops[0], (ast.Eq, ast.NotEq)))}:
                    found.setdefault((function.name, conditions(node, key, above)), set()).update(keys)
                    continue
            called = above[user] if isinstance(user, ast.Attribute) and isinstance(above[user], ast.Call) else user
            unread.add(f"{function.name}: {ast.unparse(called)}")
    return found, unread


def faults(found: Found) -> list[str]:
    told = []
    for (where, test), tokens in found.items():
        if where in GIVE_NO_MEANING:
            continue
        rows = BRANCHES.get((where, test), "").split()
        if left := tokens - {token for name in rows for token in tokens_of(name)}:
            told.append(f"{where} reads the key {', '.join(map(repr, sorted(left)))} in the branch {test!r}, and controls.ACTIONS has no entry for it. Add one with its state and its command, and name it in BRANCHES.")
    return told


def printed(*words: str) -> tuple[int | str | None, str]:
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["steer", *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = cli.main()
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue()


class TestEachKeyHasAnEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = of_the_source()

    def test_each_branch_of_the_code_that_reads_a_key_has_an_entry(self):
        found, unread = read(self.source)
        self.assertEqual(faults(found), [])
        self.assertEqual(set(BRANCHES) - set(found), set(), "the code has these branches no more, so read the entries that they name again")
        self.assertEqual(unread, READ_ANOTHER_WAY, "this test cannot follow these uses of a key: compare the key with a constant, or check the entries by hand and name the use here")

    def test_a_new_key_or_a_new_state_of_a_key_is_named(self):
        code = Path(watch.__file__).read_text(encoding="utf-8")
        quits = '                if key == "q":\n'
        self.assertEqual(code.count(quits), 1)
        for lines, told in (
            ('if key == "x":\n    continue', "'x'"),
            ('if docking:\n    if key == "q":\n        continue', "'q'"),
            ('if key == " " and docking:\n    continue', "' '"),
            ('if key.startswith("x"):\n    continue', "key.startswith"),
            ('if key in {"x": 1}:\n    continue', "{'x': 1}"),
            ('if act := {"x": 1}.get(key):\n    continue', "{'x': 1}.get(key)"),
            ("match (key, docking):\n    case _:\n        pass", "(key, docking)"),
            ("if _other(key):\n    continue", "'x'"),
            ('if docking:\n    pass\nelif key == "q":\n    continue', "'q'"),
            ('if docking:\n    pass\nelse:\n    if key == "q":\n        continue', "'q'"),
            ('match docking:\n    case True:\n        if key == "q":\n            continue', "'q'"),
            ('while docking:\n    if key == "q":\n        break', "'q'"),
            ('if "x" in pressed:\n    continue', "'x' in pressed"),
            ('if pressed == ["x"]:\n    continue', "pressed == ['x']"),
            ('for token in pressed:\n    if token == "x":\n        break', "'x'"),
            ('for letter in _pressed(mice, pasting) or []:\n    if letter == "x":\n        break', "_pressed(mice, pasting) or []"),
            ('for letter in _pressed(mice, pasting):\n    if letter == "x":\n        break', "'x'"),
        ):
            changed = code.replace(quits, textwrap.indent(lines, " " * 16) + "\n" + quits) + '\n\ndef _other(letter: str) -> bool:\n    return letter == "x"\n'
            found, unread = read([*(one for one in self.source if not one.name.startswith("watch.")), *functions("watch", changed, vars(watch))])
            with self.subTest(lines):
                (fault,) = [*faults(found), *(unread - READ_ANOTHER_WAY)]
                self.assertIn(told, fault)

    def test_no_other_function_reads_the_keyboard(self):
        self.assertEqual({one.name for one in self.source if "read(sys.stdin" in ast.unparse(one.node)}, READS_THE_KEYBOARD)

    def test_the_page_of_goals_takes_exactly_the_keys_of_its_entries(self):
        every = {chr(code) for code in range(1, 127)} | {token for tokens in KEYS.values() for token in tokens}
        self.assertEqual({key for key in every if openings.Goals().press(key)}, {token for name in SCROLLS_GOALS.split() for token in tokens_of(name)})

    def test_the_page_of_tasks_takes_exactly_the_keys_of_its_entries(self):
        every = {chr(code) for code in range(1, 127)} | {token for tokens in KEYS.values() for token in tokens}
        for entered, names in ((False, IN_TASKS), (True, IN_TASK)):
            taken = set()
            for key in every:
                page = person_page.Tasks()
                page.open, page.entered = True, entered
                taken |= {key} if page.press(key) else set()
            with self.subTest(names):
                self.assertEqual(taken - tokens_of("task-back"), {token for name in names.split() for token in tokens_of(name)} - tokens_of("task-back"))

    def test_each_kind_of_click_has_an_entry(self):
        act = next(node for node in ast.walk(ast.parse(Path(mouse.__file__).read_text(encoding="utf-8"))) if isinstance(node, ast.FunctionDef) and node.name == "act")
        kinds = {node.elts[0].value for node in ast.walk(act) if isinstance(node, ast.Tuple) and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)}
        self.assertEqual(kinds, set(MOUSE))

    def test_each_key_that_tmux_takes_has_an_entry(self):
        bound = engine._tab_keys(keys.Keys()) + engine._view_keys(keys.Keys(), engine.Handle("@0"), [])
        self.assertEqual(set(re.findall(r"^bind (?:\{table\}|-n|-T \w+) (\S+)", engine.KEY_TABLES + engine.ALT_NUMBER + bound, re.MULTILINE)), set(TMUX))

    def test_the_keys_that_change_a_goal_are_the_ones_of_the_form(self):
        self.assertEqual(set(goal_form.KEYS), {token for name in CHANGES_GOALS.split() for token in tokens_of(name)})
        every = {token for name in ROWS for token in tokens_of(name)}
        moves = set()
        for key in every - tokens_of("goal-yes") - tokens_of("goal-no") - tokens_of("proposal-no"):
            form = goal_form.Form(goal_form.ADD, Path(), goals.History(), [], asks=True, page=3, last=9)
            form.scroll = 4
            form.press(key)
            moves |= {key} if form.scroll != 4 else set()
        self.assertEqual(moves, tokens_of(READS_ON))

    def test_each_entry_is_named_by_the_code_or_has_no_key_of_its_own(self):
        named = {name for names in [*BRANCHES.values(), *MOUSE.values(), *TMUX.values(), SCROLLS_GOALS, IN_TASKS, IN_TASK, TYPES, CHANGES_GOALS, READS_ON] for name in names.split()}
        self.assertEqual(named - set(ROWS), set())
        self.assertEqual({name for name, row in ROWS.items() if name not in named and not set(row.keys) <= IN_WORDS}, set())
        self.assertEqual({key for row in ROWS.values() for key in row.keys if len(key) > 1} - set(KEYS) - IN_WORDS, set())


class TestTheTable(unittest.TestCase):
    def test_each_entry_has_one_name_a_known_state_and_a_command_or_the_reason_for_none(self):
        self.assertEqual(len(ROWS), len(controls.ACTIONS))
        for row in controls.ACTIONS:
            with self.subTest(row.name):
                self.assertIn(row.state, controls.STATES)
                self.assertTrue(row.command.startswith("steer ") or row.command in (controls.PERSON, controls.NOT_NEEDED, controls.SAME))
                self.assertNotIn("missing", (row.command, *row.part))

    def test_a_key_with_two_meanings_in_one_state_says_when_each_is_true(self):
        meanings: dict[tuple[str, str], list[controls.Action]] = {}
        for row in controls.ACTIONS:
            for key in row.keys:
                meanings.setdefault((row.state, key), []).append(row)
        for (state, key), rows in meanings.items():
            with self.subTest(state=state, key=key):
                self.assertLessEqual(sum(not row.when for row in rows), 1)

    def test_each_command_exists_with_its_options(self):
        for line in {line for row in controls.ACTIONS for line in (row.command, *row.part) if line.startswith("steer ")}:
            words = shlex.split(line)[1:]
            verbs = [word for word in words[: next((place for place, word in enumerate(words) if word.startswith("-")), None)] if word.islower()]
            names = verbs[:1] if verbs[:1] == ["activity"] else verbs
            code, told = printed(*names, "--help")
            with self.subTest(line):
                self.assertEqual(code, 0)
                self.assertEqual([word for word in words if word.startswith("--") and word not in told], [])

    def test_the_command_prints_each_entry_as_text_and_as_json(self):
        code, told = printed("cockpit", "keys")
        self.assertEqual(code, 0)
        self.assertIn("  Space: change between the cards and the board\n    when: the cards or the board show", told)
        self.assertEqual(told.count("    command: "), len(controls.ACTIONS))
        self.assertEqual(told.count("    why: "), sum(bool(row.why) for row in controls.ACTIONS))
        self.assertNotIn("missing", told)
        code, told = printed("cockpit", "keys", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([one["name"] for one in json.loads(told)["actions"]], [row.name for row in controls.ACTIONS])
