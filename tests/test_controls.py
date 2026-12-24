import ast
import contextlib
import importlib
import io
import json
import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cli, cockpit, controls, engine, mouse, openings, start_panel, watch

SOURCE = Path(controls.__file__).resolve().parent
KEYS = {
    "Up": cockpit.UP, "Down": cockpit.DOWN, "Left": start_panel.LEFT, "Right": start_panel.RIGHT, "PgUp": (cockpit.PAGE_UP,), "PgDn": (cockpit.PAGE_DOWN,),
    "Home": cockpit.HOME, "End": cockpit.END, "Enter": start_panel.ENTER, "Tab": ("\t",), "Shift+Tab": (start_panel.BACK_TAB,), "Space": (" ",), "Esc": ("\x1b",),
    "Del": ("\x1b[3~",), "Backspace": start_panel.ERASE, "Ctrl+U": ("\x15",), "Ctrl+R": ("\x12",), "F6": ("\x1b[17~",), "F12": ("\x1b[24~",),
}
IN_WORDS = {
    "click on a session", "double click on a session", "click on a key name", "wheel", "click on a tab", "a character", "a pasted text",
    "any key", "any other key", "Ctrl+C", "F9", "F10",
}
BRANCHES = {
    ("cockpit.View.press", "key in UP or key in DOWN"): "choose-near",
    ("cockpit.View.press", "key in UP"): "choose-near",
    ("cockpit.View.press", "key in (PAGE_UP, PAGE_DOWN) and rows"): "choose-page",
    ("cockpit.View.press", "key == PAGE_UP"): "choose-page",
    ("cockpit.View.press", "key in (*HOME, *END) and rows"): "choose-end",
    ("cockpit.View.press", "key in HOME"): "choose-end",
    ("cockpit.View.press", "key == 'i'"): "idle",
    ("cockpit.View.press", "key == 'h'"): "helpers",
    ("cockpit.View.press", "key == 'u'"): "usage",
    ("cockpit.View.press", "key == 'd'"): "details",
    ("cockpit.View.press", "key == 't'"): "changes",
    ("cockpit.View.press", "key == ORCHESTRATOR_KEY and (lead := self.leads('orchestrator'))"): "choose-orchestrator",
    ("cockpit.View.press", "key in ('w', NEXT_WAIT) and (waiting := self.next_wait())"): "choose-waiting",
    ("cockpit.View.press", "key in ('w', NEXT_WAIT)"): "choose-waiting",
    ("cockpit.View.press", "key == 'e'"): "ended",
    ("consent.Asking.press", "pressed != NO or not self.open()"): "question-no",
    ("openings.Goals.press", "key in LEFT_RIGHT"): "goals-project",
    ("openings.Goals.press", "key in LEFT_RIGHT[2:]"): "goals-project",
    ("start_panel.Panel.press", "key == ESCAPE"): "panel-cancel",
    ("start_panel.Panel.press", "key in ENTER"): "panel-start",
    ("start_panel.Panel.press", "key in (TAB, BACK_TAB)"): "panel-field",
    ("start_panel.Panel.press", "key == TAB"): "panel-field",
    ("start_panel.Panel.press", "key == TOGGLE"): "panel-more",
    ("start_panel.Panel.press", "key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN"): "panel-choice",
    ("start_panel.Panel._cycle", "key in RIGHT or key in cockpit.DOWN"): "panel-choice panel-access",
    ("start_panel.Panel._cycle", "key in LEFT or key in cockpit.UP"): "panel-choice panel-access",
    ("start_panel.Panel._folder", "key in LEFT + RIGHT + cockpit.UP + cockpit.DOWN"): "panel-choice",
    ("start_panel.Panel._folder", "key in PATH_STARTS"): "panel-path",
    ("start_panel._typed", "key in ERASE"): "panel-erase",
    ("start_panel._typed", "key == CLEAR"): "panel-erase",
    ("watch.closes_panel", "docking and key in CLOSE_KEYS"): "docked-close",
    ("watch._watch", "digits.typed and (key == ESCAPE or (key in NEEDS_NUMBER and digits.unknown()))"): "number-back number-unknown",
    ("watch._watch", "key == cockpit.NEXT_WAIT"): "choose-waiting docked-next goals-waiting tab-waiting",
    ("watch._watch", "key in (ESCAPE, team.ALL_KEYS, ' ', *'\\r\\n')"): "keys-close",
    ("watch._watch", "not docking or key != CLOSE_KEYS[1]"): "docked-close",
    ("watch._watch", "not goals.open and key in STOP_KEYS"): "ask-stop",
    ("watch._watch", "key in (consent.KEY, consent.NO) and hidden and (not asks) and (not goals.open)"): "question-hidden",
    ("watch._watch", "key == mouse.KEY"): "mouse goals-others",
    ("watch._watch", "key == 'q'"): "quit goals-others",
    ("watch._watch", "key == consent.KEY and (asks or not goals.open)"): "question-yes activity-on activity-off",
    ("watch._watch", "key == team.ALL_KEYS and (not goals.open)"): "all-keys",
    ("watch._watch", "key == passkey_notice.KEY and confirmable"): "passkeys goals-others",
    ("watch._watch", "key == 'b' or (goals.open and key == ESCAPE)"): "goals-open goals-close",
    ("watch._watch", "reading and key == ESCAPE"): "screen-close",
    ("watch._watch", "key == ' ' and view.big and (not goals.open) and (not reading)"): "cards-or-board",
    ("watch._watch", "key in (' ', LOOK) and (not goals.open)"): "look look-in-full screen-close-again",
    ("watch._watch", "not goals.open and key == DOCK_KEY and view.tabs"): "write",
    ("watch._watch", "not goals.open and key == 'y'"): "approve",
    ("watch._watch", "not goals.open and key == cockpit.ORCHESTRATOR_KEY and (view.leads('orchestrator') is None)"): "start-orchestrator",
    ("watch._watch", "not goals.open and key in DIGITS"): "choose-number",
    ("watch._box_closed", "first_look and key == consent.KEY"): "note-activity-off",
    ("watch._opens", "key != DOCK_KEY"): "write-in-herdr",
    ("watch._opens", "key in '\\r\\n'"): "open",
    ("watch.Starter.press", "key == 'y' and self._too_soon()"): "stop-yes",
    ("watch.Starter.press", "key == 'y'"): "stop-yes",
    ("watch.Starter.press", "key != 's'"): "new-session goals-others",
    ("watch.Starter.swallows", "self.stopping is not None or self.panel is not None or key not in ANSWERS or (time.monotonic() - self.closed_at >= SWALLOW_FOR)"): "late-answer",
}
GIVE_NO_MEANING = {"watch.Aim.pressed", "watch.Digits.pressed", "watch.Pasting.grouped"}
SCROLLS_GOALS = "goals-line goals-page goals-end goals-project"
MOUSE = {"wheel": "choose-wheel goals-line", "open": "open", "key": "press-by-click", "row": "choose-click"}
TMUX = {"F6": "tab-waiting", "F9": "tab-near", "F10": "tab-near", "F12": "tab-cockpit", "MouseDown1Status": "tab-click", "DoubleClick1Status": "tab-click", "TripleClick1Status": "tab-click"}
NAMES = {"key", "pressed", "token"}
ROWS = {action.name: action for action in controls.ACTIONS}

type Found = dict[tuple[str, str], set[str]]


def tokens_of(name: str) -> set[str]:
    return {token for key in ROWS[name].keys if key not in IN_WORDS for token in KEYS.get(key, (key,))}


def typed(value: object, whole: bool) -> set[str]:
    if isinstance(value, str):
        value = (value,) if whole else tuple(value)
    if not isinstance(value, (tuple, list, set, frozenset)) or not all(isinstance(one, str) for one in value):
        return set()
    return set(value) if all(len(one) == 1 or one.startswith("\x1b") for one in value) else set()


def takes_a_key(function: ast.FunctionDef) -> bool:
    if any(isinstance(node, ast.For) and isinstance(node.target, ast.Name) and ast.unparse(node.iter) in ("pressed", "tokens") for node in ast.walk(function)):
        return True
    return any(one.arg in NAMES and one.annotation is not None and ast.unparse(one.annotation) == "str" for one in function.args.args)


def branches(module: str, code: str, known: dict[str, object]) -> tuple[Found, set[str]]:
    found: Found = {}
    unread: set[str] = set()

    def compared(node: ast.Compare, where: str, test: ast.AST, inside: bool) -> None:
        sides = [node.left, *node.comparators]
        if not any(isinstance(side, ast.Name) and side.id in NAMES for side in sides) or not isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
            return
        for side in sides:
            if isinstance(side, ast.Name) and side.id in NAMES:
                continue
            try:
                value = eval(ast.unparse(side), dict(known))
            except (NameError, AttributeError):
                if inside:
                    unread.add(f"{where}: {ast.unparse(node)}")
                continue
            if keys := typed(value, isinstance(node.ops[0], (ast.Eq, ast.NotEq))):
                found.setdefault((where, ast.unparse(test)), set()).update(keys)

    def walk(node: ast.AST, where: str, test: ast.AST | None, inside: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                walk(child, f"{where}.{child.name}", None, isinstance(child, ast.FunctionDef) and takes_a_key(child))
                continue
            whole = child if test is None and isinstance(child, (ast.Compare, ast.BoolOp, ast.UnaryOp)) else test if isinstance(child, ast.expr) else None
            if isinstance(node, (ast.If, ast.IfExp, ast.While)) and child is not node.test:
                whole = None if not isinstance(child, (ast.Compare, ast.BoolOp, ast.UnaryOp)) else child
            if isinstance(child, ast.Compare):
                compared(child, where, whole or child, inside)
            if inside and isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Name) and child.slice.id in NAMES:
                unread.add(f"{where}: {ast.unparse(child)}")
            if inside and isinstance(child, ast.Match) and isinstance(child.subject, ast.Name) and child.subject.id in NAMES:
                unread.add(f"{where}: match {child.subject.id}")
            walk(child, where, whole, inside)

    walk(ast.parse(code), module, None, False)
    return found, unread


def of_the_source() -> tuple[Found, set[str]]:
    found: Found = {}
    unread: set[str] = set()
    for path in sorted(SOURCE.glob("*.py")):
        if not path.stem.startswith("__"):
            here, missed = branches(path.stem, path.read_text(encoding="utf-8"), vars(importlib.import_module(f"steer_it.{path.stem}")))
            found |= here
            unread |= missed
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
    def test_each_branch_of_the_code_that_reads_a_key_has_an_entry(self):
        found, _ = of_the_source()
        self.assertEqual(faults(found), [])
        self.assertEqual(set(BRANCHES) - set(found), set(), "the code has these branches no more, so read the entries that they name again")

    def test_a_new_key_or_a_new_state_of_a_key_is_named(self):
        for line, told in (("if key == 'z':", "'z'"), ("if key == ' ' and view.changes:", "' '"), ("if key in ('q', PAGE_UP):", "'q'")):
            found, _ = branches("watch", f"def _watch():\n    for key in pressed:\n        {line}\n            pass\n", {**vars(watch), "PAGE_UP": cockpit.PAGE_UP})
            with self.subTest(line):
                self.assertEqual(len(faults(found)), 1)
                self.assertIn(told, faults(found)[0])

    def test_no_function_reads_a_key_in_a_way_that_this_test_cannot_follow(self):
        self.assertEqual({one for one in of_the_source()[1] if one.split(".")[0] in ("watch", "cockpit", "openings", "start_panel", "consent", "mouse", "team", "scene")}, {"openings.Goals.press: key in step", "openings.Goals.press: step[key]", "start_panel._typed: key not in allowed"})

    def test_the_page_of_goals_takes_exactly_the_keys_of_its_entries(self):
        every = {chr(code) for code in range(1, 127)} | {token for tokens in KEYS.values() for token in tokens}
        self.assertEqual({key for key in every if openings.Goals().press(key)}, {token for name in SCROLLS_GOALS.split() for token in tokens_of(name)})

    def test_each_kind_of_click_has_an_entry(self):
        act = next(node for node in ast.walk(ast.parse(Path(mouse.__file__).read_text(encoding="utf-8"))) if isinstance(node, ast.FunctionDef) and node.name == "act")
        kinds = {node.elts[0].value for node in ast.walk(act) if isinstance(node, ast.Tuple) and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)}
        self.assertEqual(kinds, set(MOUSE))

    def test_each_key_that_tmux_takes_has_an_entry(self):
        self.assertEqual(set(re.findall(r"^bind \{table\} (\S+)", engine.KEY_TABLES + engine.TOGGLE, re.MULTILINE)), set(TMUX))

    def test_each_entry_is_named_by_the_code_or_has_no_key_of_its_own(self):
        named = {name for names in [*BRANCHES.values(), *MOUSE.values(), *TMUX.values(), SCROLLS_GOALS] for name in names.split()}
        self.assertEqual(named - set(ROWS), set())
        self.assertEqual({name for name, row in ROWS.items() if name not in named and not set(row.keys) <= IN_WORDS}, set())
        self.assertEqual({key for row in ROWS.values() for key in row.keys if len(key) > 1} - set(KEYS) - IN_WORDS, set())


class TestTheTable(unittest.TestCase):
    def test_each_entry_has_one_name_a_known_state_and_a_command_or_the_reason_for_none(self):
        self.assertEqual(len(ROWS), len(controls.ACTIONS))
        for row in controls.ACTIONS:
            with self.subTest(row.name):
                self.assertIn(row.state, controls.STATES)
                self.assertTrue(row.command.startswith("steer ") or row.command in (controls.MISSING, controls.PERSON, controls.NOT_NEEDED))

    def test_a_key_with_two_meanings_in_one_state_says_when_each_is_true(self):
        meanings: dict[tuple[str, str], list[controls.Action]] = {}
        for row in controls.ACTIONS:
            for key in row.keys:
                meanings.setdefault((row.state, key), []).append(row)
        for (state, key), rows in meanings.items():
            with self.subTest(state=state, key=key):
                self.assertLessEqual(sum(not row.when for row in rows), 1)

    def test_each_command_exists_with_its_options(self):
        for line in {line for row in controls.ACTIONS for line in (row.command, row.part) if line.startswith("steer ")}:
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
        self.assertIn("  Space: change between the cards and the board\n    when: the front page shows", told)
        self.assertEqual(told.count("    command: "), len(controls.ACTIONS))
        code, told = printed("cockpit", "keys", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([one["name"] for one in json.loads(told)["actions"]], [row.name for row in controls.ACTIONS])
