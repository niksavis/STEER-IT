import contextlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, cockpit_load, cockpit_log, cockpit_words as words, engine, goal_yes, home, mouse, person_answer, person_box, person_page, version, version_notice
from steer_it.person_box import ANSWER, DECIDE, Task
from steer_it.session import Group, Session
from tests import test_cockpit_state
from tests.test_caller import CLAUDE, STEER
from tests.test_engine import COCKPIT_LINE, wait_until
from tests.test_host_start import Started

RUNS = """#!/bin/sh
{first}
shift 3
[ "$1" = --version ] && echo "STEER-IT {version}" && exit 0
{then}
exec {python} -B -P {program} "$@"
"""
PROGRAM = """import sys
from steer_it import home, version, version_notice
version_notice.Notice.refresh.__defaults__ = (1,)
version.number = lambda: "{version}"
{breaks}
home._start_server = lambda: ""
from steer_it import cli
sys.argv[0] = "steer"
sys.exit(cli.main())
"""
BREAKS = """from steer_it import cockpit_state
real, rounds = cockpit_state.Listener.publish, []
def breaks(*given):
    rounds.append(1)
    if len(rounds) == {at}:
        raise RuntimeError("pear")
    return real(*given)
cockpit_state.Listener.publish = breaks"""
LATER = """import os, threading, time
from steer_it import cockpit_load
shows = cockpit_load.shows
def ends(*given):
    shows(*given)
    threading.Thread(target=lambda: (time.sleep(1.5), print("RuntimeError: pear", flush=True), os._exit(1)), daemon=True).start()
cockpit_load.shows = ends"""
RESTS = """from steer_it import cockpit_rules
cockpit_rules.TAB_RESTS_FOR = 8.0"""
PROVES_LONG = """from steer_it import engine
engine.PROVES_FOR = 4.5"""
SIGNS = 'rm -f "$STEER_IT_LOADS"; '
KEY = ("lime", "orchard", "claude", 0)


def draft(text: str, at: int) -> person_page.Field:
    return person_page._draft(text, at)


class Carried(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.place = Path(temp.name) / cockpit_load.NAME
        self.view, self.tasks, self.mice = cockpit.View(), person_page.Tasks(), mouse.Mouse()
        self.view.chosen = KEY
        self.view.details, self.view.usage = True, False
        self.view.looked = {KEY: ("Which tree gets water?", 7.5)}
        self.mice.on = False
        self.tasks.chosen = ("claude-plum", 2)
        self.tasks.drafts = {("claude-plum", 2): draft("water the ü trees", 5)}
        self.tasks._meant = {("claude-plum", 2): "abc"}
        self.tasks.lost = [draft("an older answer", 2)]
        self.carried = cockpit_load.carry(self.view, self.tasks, True, self.mice)

    def arrives(self, text: str) -> cockpit_load.Carried | None:
        self.place.write_text(text)
        with mock.patch.dict(os.environ, {cockpit_load.VARIABLE: str(self.place)}):
            try:
                return cockpit_load.arrived()
            finally:
                self.assertNotIn(cockpit_load.VARIABLE, os.environ)

    def test_what_the_old_cockpit_held_comes_back(self):
        found = self.arrives(json.dumps(self.carried))
        view, tasks, mice = cockpit.View(), person_page.Tasks(), mouse.Mouse()
        self.assertTrue(cockpit_load.restore(found, view, tasks, mice))
        self.assertEqual((view.details, view.usage, view.changes, mice.on), (True, False, False, False))
        self.assertEqual((tasks.chosen, tasks._meant), (("claude-plum", 2), {("claude-plum", 2): "abc"}))
        self.assertEqual([(field.text, field.at) for field in [*tasks.drafts.values(), *tasks.lost]], [("water the ü trees", 5), ("an older answer", 2)])
        self.assertEqual(found["chosen"], cockpit_load.digest(KEY))
        self.assertNotIn("orchard", json.dumps(self.carried))
        self.assertNotIn("Which tree", json.dumps(self.carried))

    def test_a_seen_question_stays_seen_and_a_new_one_does_not(self):
        asks = Session(Group.IDLE, "claude", "lime", "orchard", "Which tree gets water?", 7.0, id="id-lime", question_at=7.5)
        for name, session, again in (("the same", asks, {KEY: ("Which tree gets water?", 7.5)}), ("other words", replace(asks, text="Which bush gets water?"), {}), ("asked again", replace(asks, question_at=9.0), {})):
            with self.subTest(name):
                before = json.loads(json.dumps(self.carried))["looked"]
                self.assertEqual(cockpit_load.seen_again(before, [(KEY, session)], lambda _: {}), again)
                self.assertEqual(bool(before), not again)

    def test_a_damaged_or_an_unknown_file_stops_the_new_cockpit(self):
        drafts = {**self.carried["tasks"], "drafts": [["claude-plum", 2, "short", 99, ""]]}
        for name, text in (
            ("no json", "{"),
            ("another format", json.dumps({**self.carried, "format": 2})),
            ("a cursor behind the text", json.dumps({**self.carried, "tasks": drafts})),
            ("no text", json.dumps({**self.carried, "tasks": {**drafts, "drafts": [["claude-plum", 2, ["a"], 1, ""]]}})),
            ("no list of drafts", json.dumps({**self.carried, "tasks": {"chosen": None, "lost": []}})),
            ("no table of what was seen", json.dumps({**self.carried, "looked": []})),
            ("a list", "[]"),
        ):
            with self.subTest(name), self.assertRaises(ValueError):
                self.arrives(text)

    def test_a_normal_start_has_nothing_to_take_over(self):
        self.assertIsNone(cockpit_load.arrived())
        self.assertEqual(cockpit_load.told(None), "")


class Loads(Started):
    def setUp(self):
        super().setUp()
        self.found = version_notice.Installed("/bin/sh", "0.0.25")
        for change in (mock.patch.object(version_notice, "newer", side_effect=lambda: self.found), mock.patch.object(version, "running", return_value="0.0.24")):
            change.start()
            self.addCleanup(change.stop)
        self.hosting.start(["sh", "-c", f"echo {COCKPIT_LINE}; exec sleep 600"], "0.0.24")
        self.old = self.hosting.cockpit()
        self.tab = self._hosted("plum", "exec sleep 600")

    def load(self, program: str) -> str:
        def start(setting: str, interpreter: str) -> list[str]:
            self.assertEqual(interpreter, "/bin/sh")
            return ["env", setting, "sh", "-c", program]

        return cockpit_load.load(self.hosting, start, {"runs": "0.0.24", "typed": "secret words"})

    def pid_of_tab(self) -> int:
        return next(window.pane_pid for window in self.hosting.windows() if window.handle == self.tab)

    def nothing_is_left(self) -> None:
        self.assertFalse((self.hosting.folder / cockpit_load.NAME).exists())
        self.assertEqual(self._engine("list-sessions", "-F", "#{session_name}"), engine.SESSION)
        self.assertEqual([self._engine("show-options", "-gqv", name) for name in (engine.LOADS, engine.PROVES)], ["", ""])

    def test_the_new_cockpit_takes_the_place_after_its_sign_and_the_old_one_ends(self):
        tab = self.pid_of_tab()
        window = self._engine("show-options", "-gqv", "@cockpit")
        mode = self.root / "mode"
        self.assertEqual(self.load(f'stat -c %a "$STEER_IT_LOADS" > {mode}; {SIGNS} exec sleep 600'), "")
        new = self.hosting.cockpit()
        self.assertEqual((new.version, new.pid != self.old.pid), ("0.0.25", True))
        wait_until(lambda: not Path(f"/proc/{self.old.pid}").exists() or "Z" in Path(f"/proc/{self.old.pid}/stat").read_text(), "the old cockpit to end")
        self.assertEqual((mode.read_text().strip(), self.pid_of_tab()), ("600", tab))
        self.assertEqual(self._engine("show-options", "-gqv", "@cockpit"), window)
        self.nothing_is_left()

    def test_the_old_cockpit_stays_with_the_reason_when_the_new_one_does_not_start(self):
        ended = self.root / "ended"
        for name, program, why in (
            ("it ends with a message", f"echo $$ > {ended}; echo Traceback; echo 'ValueError: boom'; exit 3", "ValueError: boom"),
            ("it ends without a word", f"echo $$ > {ended}; exit 1", cockpit_load.ENDED),
            ("it shows nothing", f"echo $$ > {ended}; exec sleep 600", "within 1 seconds"),
            ("it does not end when it is asked to", f"trap '' TERM HUP; echo $$ > {ended}; while :; do sleep 0.1; done", "within 1 seconds"),
        ):
            with self.subTest(name), mock.patch.object(cockpit_load, "STARTS_WITHIN", 1), mock.patch.object(engine, "ENDS_WITHIN", 1):
                said = self.load(program)
                self.assertIn("still runs 0.0.24", said)
                self.assertIn(why, said)
                self.assertEqual(self.hosting.cockpit(), self.old)
                pid = int(ended.read_text())
                wait_until(lambda: not Path(f"/proc/{pid}").exists() or "Z" in Path(f"/proc/{pid}/stat").read_text(), "the new cockpit to be gone")
                self.nothing_is_left()

    def test_the_old_cockpit_comes_back_when_the_new_one_ends_right_after_the_change(self):
        said, real = None, engine.TmuxEngine.cockpit

        def ends_first(hosting: engine.TmuxEngine) -> engine.Cockpit | None:
            found = real(hosting)
            if found is not None and found.pid != self.old.pid:
                os.kill(found.pid, 9)
                wait_until(lambda: real(hosting) is None, "the new cockpit to end")
                return None
            return found

        self._attach_client()
        with mock.patch.object(engine.TmuxEngine, "cockpit", ends_first):
            said = self.load(f"{SIGNS} exec sleep 600")
        self.assertIn(cockpit_load.NOT_SWAPPED, said)
        self.assertEqual(self.hosting.cockpit(), self.old)
        self.assertTrue(self.hosting.attached())
        self.nothing_is_left()

    def test_a_look_during_the_change_never_names_a_new_cockpit_that_still_has_to_prove_itself(self):
        behind = self.hosting.start_behind(["sh", "-c", "exec sleep 600"])
        real, taken = engine.TmuxEngine.tmux, []

        def changes_after(hosting: engine.TmuxEngine, *words: str, **how: bool):
            said = real(hosting, *words, **how)
            if engine.PROVES in " ".join(words) and not taken:
                taken.append(None)
                taken[0] = self.hosting.take_over(behind, "0.0.25")
            return said

        with mock.patch.object(engine.TmuxEngine, "tmux", changes_after):
            found = self.hosting.proven()
        self.assertEqual((found.pid, self.hosting.cockpit().pid), (self.old.pid, behind.pid))
        self.assertIsNone(self.hosting.proven())
        with mock.patch.object(engine, "PROVES_FOR", 0.1):
            self.assertTrue(self.hosting.proves(behind, taken[0]))
        self.assertEqual(self.hosting.proven(), engine.Cockpit(behind.pid, "0.0.25"))

    def test_the_terminal_stays_when_the_new_cockpit_fails_after_it_took_the_place(self):
        self._attach_client()
        for program, why in (("sleep 0.5; echo 'ValueError: late'; exit 1", "ValueError: late"), ("sleep 0.5; kill -9 $$", cockpit_load.ENDED_SOON)):
            with self.subTest(why):
                self.assertIn(why, self.load(f"{SIGNS} {program}"))
                self.assertEqual(self.hosting.cockpit(), self.old)
                self.assertTrue(self.hosting.attached())
                self.nothing_is_left()

    def test_a_person_who_ends_the_new_cockpit_gets_the_terminal_back(self):
        self._attach_client()
        self.assertEqual(self.load(f"{SIGNS} sleep 0.5; exit 0"), "")
        wait_until(lambda: not self.hosting.attached(), "the terminal to be free")
        self.assertIsNone(self.hosting.cockpit())

    def test_a_later_end_of_the_new_cockpit_gives_the_terminal_back(self):
        self._attach_client()
        self.assertEqual(self.load(f"{SIGNS} exec sleep 600"), "")
        self.assertTrue(self.hosting.attached())
        os.kill(self.hosting.cockpit().pid, 9)
        wait_until(lambda: not self.hosting.attached(), "the terminal to be free")

    def test_an_error_right_after_the_change_keeps_the_new_cockpit_and_frees_the_terminal_at_its_end(self):
        real, failed = engine.TmuxEngine.cockpit, []

        def fails_once(hosting: engine.TmuxEngine) -> engine.Cockpit | None:
            found = real(hosting)
            if not failed and found is not None and found.pid != self.old.pid:
                failed.append(found.pid)
                raise engine.EngineError("tmux gave no answer")
            return found

        self._attach_client()
        with mock.patch.object(engine, "PROVES_AT_MOST", 1), mock.patch.object(engine.TmuxEngine, "cockpit", fails_once):
            self.assertIn("tmux gave no answer", self.load(f"{SIGNS} exec sleep 600"))
        self.assertEqual([self.hosting.cockpit().pid], failed)
        wait_until(lambda: not self._engine("show-options", "-gqv", engine.PROVES), "the guard to rest")
        self.nothing_is_left()
        self.assertTrue(self.hosting.attached())
        os.kill(failed[0], 9)
        wait_until(lambda: not self.hosting.attached(), "the terminal to be free")

    def test_the_timer_of_the_load_before_does_not_end_the_guard_of_the_next_load(self):
        self._attach_client()
        for lives, at_most in (("0.2", 1), ("1.6", 6)):
            with self.subTest(lives=lives), mock.patch.object(engine, "PROVES_AT_MOST", at_most):
                self.assertIn("ValueError: late", self.load(f"{SIGNS} sleep {lives}; echo 'ValueError: late'; exit 1"))
                self.assertEqual((self.hosting.cockpit(), self.hosting.attached()), (self.old, True))
        self.nothing_is_left()

    def test_nothing_changes_when_the_installed_version_is_no_longer_newer(self):
        self.found = None
        self.assertIn(cockpit_load.NOT_NEWER, self.load("exit 9"))
        self.assertEqual(self.hosting.cockpit(), self.old)

    def test_the_text_of_codex_and_copilot_is_not_in_the_reason(self):
        with mock.patch.object(engine.TmuxEngine, "_tail", return_value=(["secret"], True)):
            said = self.load("echo secret; exit 1")
        self.assertNotIn("secret", said)
        self.assertIn(cockpit_load.ENDED, said)


class InTheCockpit(Started):
    def build(self, number: str, then: str = "", breaks: str = "") -> str:
        place, program = self.root / f"python-{number}", self.root / f"build-{number}" / "steer"
        program.parent.mkdir(exist_ok=True)
        program.write_text(PROGRAM.format(version=number, breaks=breaks))
        place.write_text(RUNS.format(first="", then=then, version=number, python=shlex.quote(sys.executable), program=shlex.quote(str(program))))
        place.chmod(0o755)
        return str(place)

    def install(self, number: str, then: str = "", breaks: str = "") -> None:
        script = self.bin / "steer.new"
        script.write_text(f"#!{self.build(number, then, breaks)}\n")
        script.chmod(0o755)
        script.replace(self.bin / "steer")

    def screen(self) -> str:
        return self._engine("capture-pane", "-p", "-J", "-t", f"{self._engine('show-options', '-gqv', '@cockpit')}.0")

    def sees(self, *words: str) -> None:
        try:
            wait_until(lambda: all(one in " ".join(self.screen().split()) for one in words), str(words))
        except AssertionError as error:
            error.add_note(self.screen())
            raise

    def begins(self, breaks: str = "") -> engine.Cockpit:
        settings = self.root / "config" / "steer-it" / "config.toml"
        settings.parent.mkdir(parents=True)
        settings.write_text("read_sessions = false\n")
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}))
        names = ("fig", "lime", "plum")
        listed = [{"pid": self.stand_in.pid, "sessionId": f"id-{name}", "name": name, "cwd": str(self.workspace), "status": "idle", "kind": "background", "id": name} for name in names]
        (self.root / "agents.json").write_text(json.dumps(listed))
        person_box.add("claude-id-plum", Task(ANSWER, "Which tree gets water?", opened_at=person_box.stamp_now()))
        person_box.write(person_box.root() / "claude-id-plum" / person_box.ABOUT, {"conversations": ["id-plum"]})
        self.enterContext(contextlib.chdir(self.workspace))
        self.hosting.start(home.cockpit(self.hosting, self.build("0.0.24", breaks=breaks), *home.PROGRAM), "0.0.24")
        self.tabs = [self.hosting.open(name, ["sleep", "600"], {}, key=f"claude:{name}") for name in names[:2]]
        self._attach_client()
        self.sees("lime", "plum", "[?] all keys")
        self._press("Down")
        wait_until(lambda: self.chosen() == "fig", "the next session to be selected")
        self._press("Down")
        wait_until(lambda: self.chosen() == "lime", "a session to be selected")
        self._press("f")
        self.sees("FOR YOU: 1")
        self._press("Enter")
        self.sees("[Enter] write")
        self._press("c")
        wait_until(lambda: "[Enter] write" not in self.screen(), "the box for the answer")
        self._press("the apple tree")
        self.sees("the apple tree")
        for _ in range(3):
            self._press("Escape")
            time.sleep(0.5)
        self.sees("[?] all keys")
        return self.hosting.cockpit()

    def chosen(self) -> str:
        found = re.search(r"^┌─ \d+  (\w+) ─", self.screen(), re.MULTILINE)
        return found[1] if found else ""

    def test_the_key_loads_the_new_version_and_the_tabs_the_choice_and_the_typed_answer_stay(self):
        old = self.begins()
        pids = {window.name: window.pane_pid for window in self.hosting.windows()}
        self.assertEqual(len(pids), 2)
        self.install("0.0.25")
        self.sees("STEER-IT 0.0.25 is installed, and this cockpit runs 0.0.24")
        self._press("c")
        wait_until(lambda: (found := self.hosting.cockpit()) is not None and found.pid != old.pid, "the new cockpit")
        self.sees("STEER-IT 0.0.25 runs now, before it was 0.0.24")
        self.assertEqual(self.hosting.cockpit().version, "0.0.25")
        self.assertEqual({window.name: window.pane_pid for window in self.hosting.windows()}, pids)
        wait_until(lambda: self.chosen() == "lime", "the same session to be selected")
        self.assertTrue(self.hosting.attached())
        self._press("f")
        self.sees("FOR YOU: 1")
        self._press("Enter")
        self.sees("the apple tree")
        self.assertFalse(list(self.hosting.folder.glob(cockpit_load.NAME)))

    def test_the_old_version_is_back_with_the_typed_answer_when_the_new_one_does_not_start(self):
        old = self.begins()
        self.install("0.0.25", "echo 'ImportError: no such part'; exit 1")
        self.comes_back(old, "ImportError: no such")

    def test_the_old_version_is_back_when_the_new_one_fails_in_its_first_or_a_later_round(self):
        old = self.begins()
        for number, at in ((25, 1), (26, 4)):
            with self.subTest(at):
                self.install(f"0.0.{number}", breaks=BREAKS.format(at=at))
                self.comes_back(old, "RuntimeError: pear", f"0.0.{number}")
                for _ in range(2):
                    self._press("Escape")
                    time.sleep(0.5)

    def comes_back(self, old: engine.Cockpit, why: str, number: str = "0.0.25") -> None:
        self.sees(f"STEER-IT {number} is installed", "[c] load it")
        self._press("c")
        self.sees("still runs 0.0.24", why, "lime")
        self.assertEqual(self.hosting.cockpit(), old)
        self.assertTrue(self.hosting.attached())
        self._press("Escape")
        self.sees("[c] load it", "[?] all keys")
        self._press("f")
        self.sees("FOR YOU: 1")
        self._press("Enter")
        self.sees("the apple tree")

    def tool(self, name: str) -> str:
        program = self.root / "lead" / name
        program.parent.mkdir()
        (self.root / "listed").mkdir()
        program.write_text(CLAUDE.format(python=sys.executable, root=str(self.root)))
        program.chmod(0o755)
        return str(program)

    def leads(self) -> None:
        self.env = dict(os.environ)
        self.lead = test_cockpit_state.Agent(self, "pear")
        self.assertEqual(self.lead.begins("orchestrator", "pear"), ("", 0))
        (entry,) = [json.loads(place.read_text()) for place in (self.root / "listed").glob("*.json")]
        place = self.root / "agents.json"
        place.write_text(json.dumps([*json.loads(place.read_text()), entry]))

    def told(self) -> dict:
        text, code = self.lead.run(*STEER, "cockpit", "load")
        found = json.loads(text)
        self.assertEqual((found["action"], code), ("load", 1 if found["code"] else 0), found)
        return found

    def loads(self) -> dict:
        until = time.monotonic() + 60
        while (found := self.told())["code"] in ("key", "limit", words.LOOKS, words.NOT_LISTED):
            self.assertLess(time.monotonic(), until, found)
            time.sleep(found["wait"] or 1)
        return found

    def stays(self, name: str) -> None:
        try:
            wait_until(lambda: self.chosen() == name, "the same session to be selected")
        except AssertionError as error:
            error.add_note(self.screen())
            raise

    def test_the_command_does_not_say_loaded_before_the_new_version_has_proven_itself(self):
        old = self.begins(PROVES_LONG)
        self.leads()
        (question,) = person_box.every()
        person_box.close(question, person_box.CLOSED)
        self.install("0.0.25", breaks=LATER)
        self.sees("STEER-IT 0.0.25 is installed")
        found = self.loads()
        self.assertEqual((found["code"], found["changed"], found["runs"], self.hosting.cockpit()), (words.OLD_AGAIN, False, "0.0.24", old))
        self.sees("still runs 0.0.24", "it ended right after", "lime")

    def test_the_command_loads_behind_a_tab_that_rests_and_the_tab_keeps_the_keyboard_and_its_text(self):
        old = self.begins(RESTS)
        self.leads()
        (question,) = person_box.every()
        person_box.close(question, person_box.CLOSED)
        self.install("0.0.25")
        self.sees("STEER-IT 0.0.25 is installed")
        tab = self.tabs[1]
        self.hosting.show(tab)
        self._released()
        typed = lambda: self._engine("capture-pane", "-p", "-t", tab)
        self._press("grape")
        wait_until(lambda: "grape" in typed(), "the typed text")
        found = self.told()
        while found["code"] in (words.LOOKS, words.NOT_LISTED, "limit"):
            time.sleep(1)
            self._press("s")
            found = self.told()
        self.assertEqual((found["code"], found["changed"], self.hosting.cockpit()), ("tab", False, old))
        self.assertIn(found["wait"], range(1, 9))
        time.sleep(found["wait"])
        found = self.loads()
        self.assertEqual((found["code"], found["changed"], found["runs"], self.hosting.shown()), (None, True, "0.0.25", tab))
        self.assertIn("grape", typed())
        self._press("fig")
        wait_until(lambda: re.search(r"grapes*fig", typed()), "the keyboard in the same tab")
        self.stays("lime")

    def test_a_question_above_a_tab_stops_the_command_and_the_new_cockpit_takes_its_answer(self):
        self.enterContext(mock.patch.dict(os.environ, {name: value for name, value in os.environ.items() if name not in goal_yes.MARKERS}, clear=True))
        old = self.begins()
        self.leads()
        (other,) = person_box.every()
        person_box.close(other, person_box.CLOSED)
        self.install("0.0.25")
        self.sees("STEER-IT 0.0.25 is installed")
        task = person_box.add("claude-id-lime", Task(DECIDE, "Which tree goes?", options=("The pear", "The plum"), recommended=2, opened_at=person_box.stamp_now()))
        person_box.write(person_box.root() / "claude-id-lime" / person_box.ABOUT, {"conversations": ["id-lime"]})
        self.hosting.show(self.tabs[1])
        self.sees("Which tree goes?", "The plum recommended")
        found = self.loads()
        self.assertEqual((found["code"], found["changed"], self.hosting.cockpit()), ("docked", False, old))
        self.sees("Which tree goes?", "The plum recommended")
        self._press("F12")
        self.sees("[c] load it", "[?] all keys")
        self._press("c")
        wait_until(lambda: (found := self.hosting.cockpit()) is not None and found.pid != old.pid, "the new cockpit")
        self.sees("STEER-IT 0.0.25 runs now")
        self.hosting.show(self.tabs[1])
        self.sees("Which tree goes?", "The plum recommended")
        self._released()
        time.sleep(person_page.SEEN_FOR + 0.2)
        self._press("M-1")
        wait_until(lambda: person_answer.of(task) is not None, "the answer")
        self.assertEqual(person_answer.of(task).option, 1)

    def test_the_command_does_what_the_key_does_and_a_question_or_a_box_stops_it(self):
        old = self.begins()
        self.leads()
        self.install("0.0.25", "echo 'ImportError: no such part'; exit 1")
        self.sees("STEER-IT 0.0.25 is installed")
        found = self.loads()
        self.assertEqual((found["code"], found["changed"]), (words.HELD, False))
        (question,) = person_box.every()
        person_box.close(question, person_box.CLOSED)
        self._press("?")
        time.sleep(0.5)
        found = self.loads()
        self.assertEqual((found["code"], found["changed"]), ("box", False))
        self._press("Escape")
        self.assertEqual((self.hosting.cockpit(), cockpit_log.last()), (old, []))
        found = self.loads()
        self.assertEqual((found["code"], found["changed"]), (words.OLD_AGAIN, False))
        self.sees("still runs 0.0.24", "ImportError: no such", "lime")
        self.assertEqual(self.hosting.cockpit(), old)
        self._press("Escape")
        self.stays("lime")
        self.install("0.0.26")
        found = self.loads()
        self.assertEqual(self._engine("show-options", "-gqv", engine.PROVES), "")
        self.assertEqual((found["code"], found["changed"], found["runs"], self.hosting.cockpit().version), (None, True, "0.0.26", "0.0.26"))
        self.sees("STEER-IT 0.0.26 runs now, before it was 0.0.24. Orchestrator loaded it")
        self.stays("lime")
        self.assertEqual([(each["action"], each["who"]) for each in cockpit_log.last()], [("load", "Orchestrator")] * 2)
        self.assertFalse(self.loads()["changed"])


if __name__ == "__main__":
    unittest.main()
