import contextlib
import errno
import itertools
import json
import os
import shlex
import signal
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

from steer_it import codex, consent, copilot, engine, kept_tabs, opening
from steer_it.session import Group, Session
from tests.test_engine import wait_until
from tests.test_host_start import COCKPIT, Started

THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a80"
OTHER_THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a81"
TALK = "3ebe5f4e-6667-4651-91ff-f030721c8a6b"
OTHER_TALK = "5b0c1f52-90c7-4b7e-8d3f-2a61d0f7c9e4"
WRITER = "import fcntl, sys; lock = open(sys.argv[1], 'w'); fcntl.flock(lock, fcntl.LOCK_EX); print('WRITES', flush=True); sys.stdin.readline()"
NAMING = "import fcntl, sys; locks = [open(place, 'w') for place in sys.argv[1:]]; [fcntl.flock(lock, fcntl.LOCK_EX) for lock in locks]; print('WRITES', flush=True); sys.stdin.readline()"
CODEX = """
import fcntl, os, pathlib, sys
folder, held = pathlib.Path(sys.argv[1]), {}
print("WRITES", flush=True)
for line in sys.stdin:
    word, thread = line.split()
    if word == "opens":
        held.setdefault(thread, open(folder / f"{thread}.lock", "w"))
        fcntl.flock(held[thread], fcntl.LOCK_EX)
        os.utime(folder / f"{thread}.lock")
    else:
        os.unlink(folder / f"{thread}.lock")
        held.pop(thread).close()
    print("DONE", word, thread, flush=True)
"""
HELPER_THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a82"
THIRD_THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a83"
BOTH = "import fcntl, os, pathlib, sys; place = pathlib.Path(sys.argv[1]); place.mkdir(parents=True, exist_ok=True); (place / f'inuse.{os.getpid()}.lock').touch(); lock = open(sys.argv[2], 'w'); fcntl.flock(lock, fcntl.LOCK_EX); print('WRITES', flush=True); sys.stdin.readline()"
TWO = """
import fcntl, os, sys
ready, tell = os.pipe()
child = os.fork() == 0
lock = open(sys.argv[2 if child else 1], "w")
fcntl.flock(lock, fcntl.LOCK_EX)
if child:
    os.write(tell, b"x")
else:
    os.read(ready, 1)
    print("WRITES", flush=True)
sys.stdin.readline()
"""
TALKER = "import os, pathlib, sys; place = pathlib.Path(sys.argv[1]); place.mkdir(parents=True, exist_ok=True); (place / f'inuse.{os.getpid()}.lock').touch(); print('WRITES', flush=True); sys.stdin.readline()"


TALKS = """
import os, pathlib, sys
root = pathlib.Path(sys.argv[1])
print("WRITES", flush=True)
for line in sys.stdin:
    word, talk = line.split()
    folder = root / talk
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / f"inuse.{os.getpid()}.lock"
    if word == "opens":
        lock.touch()
    elif word == "asks":
        (folder / "events.jsonl").touch()
    else:
        lock.unlink()
    print("DONE", word, talk, flush=True)
"""


class Kept(Started):
    def setUp(self):
        super().setUp()
        self._program("claude", 'case "$1" in\nagents) echo "[]" ;;\nattach) echo "ATTACHED $2|$PWD"; read -r word ;;\nesac')
        self.python = sys.executable
        source = shlex.quote(str(Path(kept_tabs.__file__).parents[1]))
        self._program("program", f'case "$4" in\nconversations) PYTHONPATH={source} exec {shlex.quote(self.python)} "$@" ;;\nesac\necho "BACK $*|$PWD"; read -r word')
        patched = mock.patch.object(sys, "executable", str(self.bin / "program"))
        patched.start()
        self.addCleanup(patched.stop)
        self.orchard = self.workspace / "orchard"
        self.file = self.state_home / "steer-it" / kept_tabs.FILE
        (self.root / ".codex" / "thread-writer-locks").mkdir(parents=True)
        self._cockpit()

    def _opener(self) -> opening.Opener:
        opener = opening.Opener(engine.TmuxEngine(engine.folder()))
        opener.come_back()
        self._refresh(opener)
        return opener

    def _refresh(self, opener: opening.Opener) -> None:
        opener.read_at = None
        opener.refresh()

    def _writer(self, thread: str) -> list[str]:
        return [self.python, "-c", WRITER, str(self.root / ".codex" / "thread-writer-locks" / f"{thread}.lock")]

    def _saved(self, thread: str) -> None:
        place = self.root / ".codex" / "sessions" / "2026" / f"rollout-1-{thread}.jsonl"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("{}\n")

    def _codex(self, opener: opening.Opener, thread: str = THREAD, *more: str) -> engine.Handle:
        self._saved(thread)
        return self._start(opener, "codex", "orchard", [*self._writer(thread), *more], False)

    def _copilot(self, opener: opening.Opener, *more: str) -> engine.Handle:
        return self._start(opener, "copilot", "pear", [self.python, "-c", TALKER, str(self.root / ".copilot" / "session-state" / TALK), "copilot", *more], True)

    def _start(self, opener: opening.Opener, tool: str, name: str, argv: list[str], keyed: bool) -> engine.Handle:
        before = {window.handle for window in self.hosting.windows()}
        opener.start(tool, name, argv, self.orchard, keyed)
        [handle] = {window.handle for window in self.hosting.windows()} - before
        wait_until(lambda: self._shows(handle, "WRITES"), f"the stand-in for {tool}")
        self.hosting.show_cockpit()
        self._refresh(opener)
        return handle

    def _claude(self, opener: opening.Opener) -> engine.Handle:
        handle = self.hosting.open("plum", ["claude", "attach", "plum42"], {}, "claude:plum42", self.workspace)
        wait_until(lambda: self._shows(handle, "ATTACHED"), "the stand-in for Claude Code")
        self._refresh(opener)
        return handle

    def _crash(self, starts: bool = True) -> None:
        os.kill(self.hosting.server(), signal.SIGKILL)
        wait_until(lambda: not self.hosting.running(), "the engine to end")
        if starts:
            self._cockpit()

    def _names(self) -> list[str]:
        return [window.name for window in self.hosting.windows()]

    def _wait_shows(self, handle: engine.Handle, text: str) -> None:
        wait_until(lambda: text in self._engine("capture-pane", "-p", "-J", "-t", handle), text)

    def _border(self, handle: engine.Handle) -> str:
        return " ".join(self._engine("show-options", "-wqv", "-t", handle, option).strip() for option in ("pane-border-status", "pane-border-format")).strip()


class Back(Kept):
    def test_every_tab_comes_back_in_its_order_and_opens_its_own_conversation(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        self._copilot(opener)
        before = [(window.name, window.key) for window in self.hosting.windows()]
        self._crash()
        self.assertEqual(self.hosting.windows(), [])
        opener = self._opener()
        after = self.hosting.windows()
        self.assertEqual([(window.name, window.key) for window in after], before)
        self._wait_shows(after[0].handle, f"BACK -P -m steer_it attach {THREAD} --tool codex --sandbox=read-only|{self.orchard}")
        self.assertEqual([self._border(window.handle) for window in after], ["top Opened again read-only. To let Codex change files, type /permissions", "", ""])
        self._wait_shows(after[1].handle, "ATTACHED plum42")
        self._wait_shows(after[2].handle, f"BACK -P -m steer_it attach {TALK} --tool copilot|{self.orchard}")
        self.assertIsNone(self.hosting.shown())
        self.assertEqual(opener.came_back(), "3 tabs of the last time are open again; Codex is read-only in: orchard. To let it change files, type /permissions there")
        self.assertEqual(opener.came_back(), "")

    def _works(self, *groups: Group, reads: bool = True) -> subprocess.Popen:
        self._consents(reads)
        opener = self._opener()
        self._claude(opener)
        process = subprocess.Popen(["/bin/sleep", "600"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        for group in groups:
            opener.at_work([Session(group, "claude", "plum", "workspace", "", None, id="plum42-long", pid=process.pid, attach_id="plum42")])
        opener.at_work([])
        return process

    def test_the_cockpit_names_the_session_whose_work_the_stop_ended(self):
        for groups, named in (((Group.WORKING,), True), ((Group.WAITING,), True), ((Group.WORKING, Group.IDLE), False), ((Group.IDLE,), False)):
            with self.subTest(groups=groups):
                process = self._works(*groups)
                process.kill()
                process.wait()
                self._crash()
                self.assertEqual("; at work when STEER-IT last saw them: plum. A command that ran at the stop is lost." in self._opener().came_back(), named)
                self._crash()
                self.assertEqual(self._opener().came_back(), "1 tab of the last time is open again")
                self._crash(starts=False)
                kept_tabs.forget()
                self._cockpit()

    def test_open_codex_tabs_that_share_a_name_get_a_number_that_stays_after_a_restart(self):
        for name, key in (("codex", "codex:entry:0:"), ("codex", "codex:entry:0.2:"), ("pear", "copilot:name:pear"), ("pear", "codex:entry:0.3:"), ("codex orchard", "codex:entry:0.4:"), ("codex orchard", "codex:entry:0.5:")):
            self.hosting.open(name, ["/bin/sleep", "600"], {}, key, self.orchard)
        handles = [window.handle for window in self.hosting.windows()]
        opener = self._opener()
        new = ["codex", "codex-2", "pear", "pear-2", "codex orchard", "codex orchard 2"]
        self.assertEqual(self._names(), new)
        self.assertEqual([window.handle for window in self.hosting.windows()], handles)
        self._refresh(opener)
        self.assertEqual([tab.name for tab in opener.kept.tabs], new)
        self._opener()
        self.assertEqual(self._names(), new)

    def test_a_made_name_comes_back_after_a_crash_and_takes_no_name_of_an_open_tab(self):
        opener = self._opener()
        self._saved(THREAD)
        self._start(opener, "codex", "codex orchard", self._writer(THREAD), False)
        self._refresh(opener)
        self._crash()
        self.hosting.open("codex orchard", ["/bin/sleep", "600"], {}, "codex:entry:0:", self.orchard)
        self._opener()
        self.assertEqual(sorted(self._names()), ["codex orchard", "codex orchard 2"])

    def test_a_codex_session_at_work_is_named_whoever_began_its_conversation(self):
        self._consents(True)
        for source in ("cli", "exec"):
            with self.subTest(source=source):
                opener = self._opener()
                self._codex(opener)
                self._records(THREAD, source=source)
                [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{THREAD}.jsonl")
                with place.open("a") as file:
                    file.write(json.dumps({"timestamp": "2026-12-25T14:30:00.000Z", "type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
                opener.at_work(codex.read())
                os.kill(kept_tabs.writers()[THREAD], signal.SIGKILL)
                wait_until(lambda: THREAD not in kept_tabs.writers(), "the stand-in for Codex to end")
                self._crash()
                self.assertIn("at work when STEER-IT last saw them: orchard.", self._opener().came_back())
                self._crash(starts=False)
                kept_tabs.forget()
                self._cockpit()

    def test_a_copilot_session_at_work_is_named_too(self):
        for reads in (True, False):
            with self.subTest(reads=reads):
                self._consents(reads)
                opener = self._opener()
                self._copilot(opener)
                (self.root / ".copilot" / "session-state" / TALK / "events.jsonl").write_text(json.dumps({"type": "user.message", "data": {"content": "go"}}) + "\n")
                opener.at_work(seen := copilot.read())
                os.kill(copilot.processes()[TALK], signal.SIGKILL)
                wait_until(lambda: TALK not in copilot.processes(), "the stand-in for Copilot to end")
                opener.at_work(seen)
                self._crash()
                self.assertEqual("at work when STEER-IT last saw them: pear." in self._opener().came_back(), reads)
                self._crash(starts=False)
                kept_tabs.forget()
                self._cockpit()

    def test_the_cockpit_marks_a_copilot_session_at_work_also_while_its_view_hides_the_name(self):
        self._consents(True)
        self._copilot(self._opener())
        events = self.root / ".copilot" / "session-state" / TALK / "events.jsonl"
        (events.parent / "workspace.yaml").write_text(f"name: pear\ncwd: {self.orchard}\n")
        lines = [json.dumps({"type": "user.message", "data": {"content": "go"}})]
        events.write_text("\n".join(lines) + "\n")
        cockpit = self._engine("show-options", "-gqv", "@cockpit")
        self._engine("respawn-pane", "-k", "-t", cockpit, shlex.join(["env", "-C", str(self.workspace), f"XDG_CONFIG_HOME={os.environ['XDG_CONFIG_HOME']}", self.python, "-B", "-c", COCKPIT, str(self.hosting.folder)]))
        wait_until(lambda: "Copilot, no name" in self._engine("capture-pane", "-p", "-t", cockpit), "the cockpit to hide the name")
        wait_until(lambda: list(json.loads(self.file.read_text())["turns"]) == [TALK], "the mark of the session at work")
        events.write_text("\n".join([*lines, json.dumps({"type": "assistant.turn_end", "data": {}}), json.dumps({"type": "session.idle", "data": {}})]) + "\n")
        wait_until(lambda: json.loads(self.file.read_text())["turns"] == {}, "the mark to go when the session rests")
        shown = self._engine("capture-pane", "-p", "-t", cockpit)
        self.assertIn("Copilot, no name", shown)
        self.assertNotIn("pear", shown)

    def test_without_the_permission_to_read_sessions_only_known_work_is_named(self):
        for group, named in ((Group.WORKING, True), (Group.UNKNOWN, False)):
            with self.subTest(group=group):
                process = self._works(group, reads=False)
                process.kill()
                process.wait()
                self._crash()
                self.assertEqual("at work when STEER-IT last saw them: plum." in self._opener().came_back(), named)
                self._crash(starts=False)
                kept_tabs.forget()
                self._cockpit()

    def test_a_session_that_ran_on_while_the_engine_stopped_lost_nothing(self):
        self._works(Group.WORKING)
        self._crash()
        self.assertEqual(self._opener().came_back(), "1 tab of the last time is open again")

    def test_a_restart_of_the_computer_ended_the_work_also_when_another_process_has_its_number(self):
        self._works(Group.WORKING)
        self._crash()
        with mock.patch.object(kept_tabs, "_boot", return_value="another-start"):
            self.assertIn("at work when STEER-IT last saw them: plum.", self._opener().came_back())

    def test_a_note_on_work_that_cannot_be_read_costs_no_tab(self):
        for damage in ("x", ["plum42"], {"plum42": 7}, {"plum42": "x"}):
            with self.subTest(damage=damage):
                self._works(Group.WORKING)
                self._crash(starts=False)
                self.file.write_text(json.dumps({**json.loads(self.file.read_text()), "turns": damage}))
                self._cockpit()
                self.assertIn("1 tab of the last time is open again", self._opener().came_back())
                self.assertEqual(self._names(), ["plum"])
                self._crash(starts=False)
                kept_tabs.forget()
                self._cockpit()

    def test_a_started_codex_tab_says_who_approves_and_how_to_change_it(self):
        opener = self._opener()
        for tool, name, more in (("codex", "orchard", []), ("codex", "plum", ["--full-access"]), ("copilot", "pear", [])):
            opener.start(tool, name, ["sh", "-c", "exec sleep 600", *more], self.orchard, False)
        borders = {window.name: self._border(window.handle) for window in self.hosting.windows()}
        self.assertEqual(borders, {"orchard": "top Started so that you approve. Change it: /permissions", "plum": "", "pear": ""})

    def test_the_tabs_come_back_when_the_engine_does_not_answer_at_first(self):
        self._codex(self._opener())
        self._crash()
        opener = opening.Opener(engine.TmuxEngine(engine.folder()))
        with mock.patch.object(engine.TmuxEngine, "server", side_effect=subprocess.TimeoutExpired("tmux", 5)):
            opener.come_back()
            self._refresh(opener)
        self.assertEqual(self._names(), [])
        self._refresh(opener)
        self.assertEqual(self._names(), ["orchard"])

    def test_the_tabs_of_the_person_wait_while_an_agent_has_the_cockpit(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        self._crash()
        with mock.patch.object(opening, "of_an_agent", return_value=True):
            opener = self._opener()
            self.assertEqual(self._names(), [])
            self.assertIn("stay closed here: orchard, plum.", opener.came_back())
            self._claude(opener)
            self._refresh(opener)
        self._crash()
        self.assertIn("2 tabs of the last time are open again", self._opener().came_back())
        self.assertEqual(self._names(), ["orchard", "plum"])

    def test_the_tabs_come_back_again_after_a_second_crash(self):
        self._codex(self._opener())
        for _ in range(2):
            self._crash()
            self._opener()
            self.assertEqual(self._names(), ["orchard"])

    def test_a_tab_without_a_conversation_stays_and_says_why(self):
        opener = self._opener()
        opener.start("codex", "orchard", ["sleep", "600"], self.orchard, False)
        self._refresh(opener)
        self._crash()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, "steer: the tab orchard has no conversation that STEER-IT can open again")
        wait_until(lambda: self.hosting.windows()[0].ended, "the tab to stay as ended")
        self._refresh(opener)
        [row] = opener.failed_starts([])
        self.assertEqual(row.tab, window.handle)
        self.assertEqual(opener.came_back(), "0 tabs of the last time are open again; 1 cannot go on, and its tab says why")
        opener.start("codex", "orchard", ["sleep", "600"], self.orchard, False)
        self.assertIn(window.handle, [one.handle for one in self.hosting.windows()])
        self.assertEqual(self._names(), ["orchard", "orchard"])

    def _lists(self, count: int = 1) -> list[engine.Handle]:
        self._consents(True)
        opener = self._opener()
        handles = [self._start(opener, "codex", "orchard", [self.python, "-c", CODEX, str(self.root / ".codex" / "thread-writer-locks")], False) for _ in range(count)]
        for handle, threads in zip(handles, ((THREAD, OTHER_THREAD), (HELPER_THREAD, THIRD_THREAD)), strict=False):
            for thread in threads:
                self._records(thread)
                self._engine("send-keys", "-t", handle, f"opens {thread}", "Enter")
                self._wait_shows(handle, f"DONE opens {thread}")
            self._refresh(opener)
        self._crash()
        opener = self._opener()
        wait_until(lambda: [window.ended for window in self.hosting.windows()] == [True] * count, "the lists to end")
        self._refresh(opener)
        self.assertEqual(len(opener.failed_starts([])), count)
        self.opener = opener
        return [window.handle for window in self.hosting.windows()]

    def _rows(self) -> list[str]:
        for _ in range(2):
            self._refresh(self.opener)
            rows = self.opener.failed_starts([])
        return [row.tab for row in rows]

    def test_a_list_has_its_row_after_only_the_cockpit_restarts_and_the_person_closes_it(self):
        first, second = self._lists(2)
        for _ in range(2):
            self.opener = self._opener()
            self.assertEqual(self._rows(), [first, second])
            self._still_there(first, second)
        [row] = [row for row in self.opener.failed_starts([]) if row.tab == first]
        self.assertTrue(self.opener.failed(row))
        self.assertIn("closed the tab", self.opener.forget(row))
        self.assertEqual(self._rows(), [second])
        self._still_there(second)
        self.opener = self._opener()
        self.assertEqual(self._rows(), [second])

    def test_a_tab_without_a_conversation_has_its_row_after_only_the_cockpit_restarts(self):
        self._start(self._opener(), "codex", "orchard", [self.python, "-c", CODEX, str(self.root / ".codex" / "thread-writer-locks")], False)
        self._crash()
        self._opener()
        wait_until(lambda: self.hosting.windows()[0].ended, "the tab to end")
        for _ in range(2):
            self.opener = self._opener()
            self.assertEqual(self._rows(), [self.hosting.windows()[0].handle])
        self._crash()
        self._opener()
        self.assertEqual(self._names(), [])

    def test_a_list_keeps_its_row_while_a_session_of_the_same_name_runs(self):
        self.opener = self._tab_with_copilot()
        for talk in (TALK, OTHER_TALK):
            self._does(self.opener, "opens", talk)
            self._does(self.opener, "asks", talk)
        self._crash()
        self.opener = self._opener()
        wait_until(lambda: self.hosting.windows()[0].ended, "the list to end")
        self.assertEqual(self._rows(), [self.hosting.windows()[0].handle])
        live = Session(Group.WORKING, "copilot", "pear", "", "", None, id=THREAD)
        self.opener.failed_starts([live])
        self._refresh(self.opener)
        self.assertEqual([row.tab for row in self.opener.failed_starts([live])], [self.hosting.windows()[0].handle])

    def test_a_tab_whose_program_ended_later_gets_no_row_that_says_it_did_not_start(self):
        self._codex(self._opener())
        [window] = self.hosting.windows()
        os.kill(window.pane_pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.windows()[0].ended, "the program to end")
        self.opener = self._opener()
        self.assertEqual(self._rows(), [])

    def test_the_notice_names_a_read_only_tab_that_shares_its_name_with_a_list(self):
        self._lists()
        self._codex(self.opener, HELPER_THREAD)
        self._crash()
        self.assertIn("Codex is read-only in: orchard", self._opener().came_back())

    def _still_there(self, *lists: engine.Handle) -> None:
        with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
            for _ in range(2):
                self._refresh(self.opener)
        self.assertLessEqual(set(lists), {window.handle for window in self.hosting.windows()})
        self.assertLessEqual(set(lists), {tab.handle for tab in kept_tabs.read()[1] if len(tab.seen) == 2})

    def test_a_list_stays_when_another_tab_of_the_same_name_starts(self):
        [shown] = self._lists()
        for tool, keyed in (("codex", False), ("codex", True), ("copilot", True), ("claude", True)):
            for _ in range(2):
                with self.subTest(tool=tool, keyed=keyed):
                    self.opener.start(tool, "orchard", ["sh", "-c", "exit 3"], self.orchard, keyed)
                    wait_until(lambda: all(window.ended for window in self.hosting.windows()), "the start to fail")
                    self._refresh(self.opener)
                    self.opener.failed_starts([])
                    self._still_there(shown)
        self.assertLessEqual(len(self.hosting.windows()), 5)

    def test_two_lists_of_one_name_stay_and_come_back_after_the_next_restart(self):
        lists = self._lists(2)
        self._start(self.opener, "codex", "orchard", self._writer(TALK), False)
        self._still_there(*lists)
        self._crash()
        opener = self._opener()
        wait_until(lambda: [window.ended for window in self.hosting.windows()] == [True] * 3, "the lists to end")
        self._refresh(opener)
        self.assertEqual(sorted((len(tab.seen), tab.stuck) for tab in kept_tabs.read()[1]), [(0, True), (2, True), (2, True)])
        self.assertEqual(len(self.hosting.windows()), 3)

    def test_a_list_stays_when_the_person_opens_a_session_of_the_same_name(self):
        self._copilot(self._opener())
        self._crash()
        opener = self.opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"attach {TALK} --tool copilot|")
        os.kill(window.pane_pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.windows()[0].ended, "the tab to end")
        self._refresh(opener)
        session = Session(Group.IDLE, "copilot", "pear", str(self.orchard), "", None, id=THREAD)
        opener.at_work([session])
        for opens in (opener.attend, lambda one: opener.open(one, lambda _: 0)):
            opens(session)
            self._refresh(opener)
            self.assertIn(window.handle, [one.handle for one in self.hosting.windows()])

    def test_a_tab_that_came_back_and_ended_stays_when_a_new_one_of_its_name_starts(self):
        self._copilot(self._opener())
        self._crash()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"attach {TALK} --tool copilot|")
        os.kill(window.pane_pid, signal.SIGKILL)
        wait_until(lambda: self.hosting.windows()[0].ended, "the tab to end")
        self._refresh(opener)
        opener.failed_starts([])
        opener.start("copilot", "pear", ["sleep", "600"], self.orchard, True)
        with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
            for _ in range(2):
                self._refresh(opener)
        self.assertEqual(self._names(), ["pear", "pear"])
        self.assertIn(TALK, [tab.id for tab in kept_tabs.read()[1]])

    def test_the_person_closes_a_list_and_it_does_not_come_back(self):
        [shown] = self._lists()
        [row] = self.opener.failed_starts([])
        self.assertEqual(row.tab, shown)
        self.opener.forget(row)
        with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
            for _ in range(2):
                self._refresh(self.opener)
        self._crash()
        self._opener()
        self.assertEqual(self._names(), [])

    def test_a_name_and_a_folder_that_end_in_a_semicolon_come_back(self):
        self.orchard = self.workspace / "orchard;"
        self.orchard.mkdir()
        for name in ("orchard;", ";", "orchard\\;"):
            with self.subTest(name):
                opener = self._tab_with_codex()
                self._engine("rename-window", "-t", f"{self.hosting.windows()[0].handle}", "plain")
                for thread in (THREAD, OTHER_THREAD):
                    self._records(thread)
                    self._does(opener, "opens", thread)
                self._changes(name=name)
                self._crash()
                self._opener()
                [window] = self.hosting.windows()
                self.assertEqual(window.name, name)
                self._wait_shows(window.handle, str(self.orchard))
                self._anew()
                self._opener()

    def test_a_copilot_tab_stays_one_when_its_terminal_also_holds_a_codex_conversation(self):
        self._saved(THREAD)
        opener = self._opener()
        lock = self._writer(THREAD)[-1]
        self._start(opener, "copilot", "pear", [self.python, "-c", BOTH, str(self.root / ".copilot" / "session-state" / TALK), lock], True)
        self._refresh(opener)
        [tab] = kept_tabs.read()[1]
        self.assertEqual((tab.tool, tab.id, tab.seen), ("copilot", TALK, ()))

    def test_a_codex_conversation_that_codex_did_not_save_says_why(self):
        opener = self._opener()
        self._start(opener, "codex", "orchard", self._writer(THREAD), False)
        self._crash()
        self._opener()
        self._wait_shows(self.hosting.windows()[0].handle, "no conversation that STEER-IT can open again")

    def test_a_codex_tab_comes_back_when_codex_holds_a_second_conversation_that_it_did_not_save(self):
        opener = self._opener()
        places = [self._writer(thread)[-1] for thread in (THREAD, OTHER_THREAD)]
        self._start(opener, "codex", "orchard", [self.python, "-c", NAMING, *places], False)
        self.assertEqual([tab.id for tab in kept_tabs.read()[1]], [""])
        self._saved(THREAD)
        self._refresh(opener)
        self.assertEqual([tab.id for tab in kept_tabs.read()[1]], [THREAD])
        self._crash()
        self._opener()
        self._wait_shows(self.hosting.windows()[0].handle, f"BACK -P -m steer_it attach {THREAD} --tool codex --sandbox=read-only|{self.orchard}")

    def _consents(self, reads: bool) -> None:
        patched = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")})
        patched.start()
        self.addCleanup(patched.stop)
        consent.config_path().parent.mkdir(parents=True, exist_ok=True)
        consent.config_path().write_text(f"read_sessions = {str(reads).lower()}\n")

    def _tab_with_codex(self, reads: bool = True) -> opening.Opener:
        self._consents(reads)
        opener = self._opener()
        self._start(opener, "codex", "orchard", [self.python, "-c", CODEX, str(self.root / ".codex" / "thread-writer-locks")], False)
        return opener

    def _tab_with_copilot(self) -> opening.Opener:
        opener = self._opener()
        self._start(opener, "copilot", "pear", [self.python, "-c", TALKS, str(self.root / ".copilot" / "session-state"), "copilot"], True)
        return opener

    def _does(self, opener: opening.Opener, word: str, thread: str) -> tuple[str, tuple[str, ...]]:
        [window] = self.hosting.windows()
        self._engine("send-keys", "-R", "-t", window.handle, "-l", f"{word} {thread}")
        self._engine("send-keys", "-t", window.handle, "Enter")
        self._wait_shows(window.handle, f"DONE {word} {thread}")
        return self._kept(opener)

    def _kept(self, opener: opening.Opener) -> tuple[str, tuple[str, ...]]:
        self._refresh(opener)
        [tab] = kept_tabs.read()[1]
        return tab.id, tab.seen if len(tab.seen) > 1 else ()

    def _records(self, thread: str, **about: str) -> None:
        self._saved(thread)
        [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{thread}.jsonl")
        start = {"session_id": thread, "id": thread, "cwd": str(self.orchard), "originator": "codex-tui", "cli_version": "0.180.0", "source": "cli", "thread_source": "user", **about}
        place.write_text(json.dumps({"timestamp": "2026-12-25T14:29:00.000Z", "type": "session_meta", "payload": start}) + "\n")

    def _changes(self, **fields: object) -> None:
        saved = json.loads(self.file.read_text())
        saved["tabs"][0].update(fields)
        saved["tabs"][0] = {name: value for name, value in saved["tabs"][0].items() if value is not None}
        self.file.write_text(json.dumps(saved))

    def _names_all(self, kept: tuple[str, tuple[str, ...]], *threads: str) -> None:
        self.assertEqual((kept[0], sorted(kept[1])), ("", sorted(threads)))

    def test_a_tab_with_several_codex_conversations_opens_none_and_names_all_after_each_restart(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._does(opener, "opens", THREAD)
        self.assertEqual(self._does(opener, "opens", HELPER_THREAD), (THREAD, ()))
        self.assertEqual(self._does(opener, "opens", OTHER_THREAD), (THREAD, ()))
        self._records(OTHER_THREAD)
        self._names_all(self._kept(opener), THREAD, OTHER_THREAD)
        for _ in range(2):
            self._crash()
            opener = self._opener()
            [window] = self.hosting.windows()
            for thread in (THREAD, OTHER_THREAD):
                self._wait_shows(window.handle, f"steer attach {thread} --tool codex")
            self._wait_shows(window.handle, "steer: Codex had 2 conversations open in the tab orchard")
            wait_until(lambda: self.hosting.windows()[0].ended, "the tab to stay as ended")
            self._names_all(self._kept(opener), THREAD, OTHER_THREAD)
            self.assertIn("1 cannot go on, and its tab says why", opener.came_back())

    def test_no_order_of_openings_and_releases_chooses_one_of_several_codex_conversations(self):
        threads = (THREAD, OTHER_THREAD, HELPER_THREAD)
        opener = self._tab_with_codex()
        for thread in threads:
            self._records(thread)
            kept = self._does(opener, "opens", thread)
        self._names_all(kept, *threads)
        for order in itertools.permutations(threads):
            with self.subTest(order=order):
                for thread in order:
                    self._names_all(self._does(opener, "leaves", thread), *threads)
                for thread in reversed(order):
                    self._names_all(self._does(opener, "opens", thread), *threads)

    def _anew(self) -> None:
        self._crash()
        kept_tabs.forget()
        for folder in (".codex/thread-writer-locks", ".codex/sessions", ".copilot/session-state"):
            for path in (self.root / folder).rglob("*"):
                path.is_file() and path.unlink()

    def test_a_conversation_that_codex_opened_while_the_cockpit_was_down_makes_the_tab_name_both(self):
        for looks in (True, False):
            with self.subTest(looks=looks):
                opener = self._tab_with_codex()
                self._records(THREAD)
                self._records(OTHER_THREAD)
                self.assertEqual(self._does(opener, "opens", THREAD), (THREAD, ()))
                self._changes(seen=None)
                with mock.patch.object(opening.Opener, "refresh") if not looks else contextlib.nullcontext():
                    for word, thread in (("opens", OTHER_THREAD), ("opens", HELPER_THREAD), ("leaves", THREAD)):
                        self._does(opener, word, thread)
                self._names_all(self._kept(self._opener()), THREAD, OTHER_THREAD)
                self._anew()

    def test_a_tab_keeps_its_saved_conversation_when_codex_holds_only_one_that_it_did_not_save(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._does(opener, "opens", THREAD)
        self._does(opener, "opens", HELPER_THREAD)
        self.assertEqual(self._does(opener, "leaves", THREAD), (THREAD, ()))

    def test_a_saved_conversation_counts_whoever_started_it(self):
        for reads, about in itertools.product((True, False), ({"source": "exec"}, {"thread_source": "subagent", "parent_thread_id": OTHER_THREAD})):
            with self.subTest(reads=reads, about=about):
                opener = self._tab_with_codex(reads)
                self._records(THREAD, **about)
                self.assertEqual(self._does(opener, "opens", THREAD), (THREAD, ()))
                self.assertEqual(self._does(opener, "opens", OTHER_THREAD), (THREAD, ()))
                self._records(OTHER_THREAD)
                self._names_all(self._kept(opener), THREAD, OTHER_THREAD)
                self._names_all(self._does(opener, "leaves", THREAD), THREAD, OTHER_THREAD)
                self._anew()

    def _titles(self, **titles: str) -> None:
        lines = [json.dumps({"id": thread, "thread_name": title}) for thread, title in titles.items()]
        (self.root / ".codex" / "session_index.jsonl").write_text("\n".join(lines) + "\n")

    def _written(self, thread: str, minute: int) -> str:
        [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{thread}.jsonl")
        at = datetime(2026, 12, 25, 14, minute).timestamp()
        os.utime(place, (at, at))
        return f"2026-12-25 14:{minute}"

    def _list(self) -> list[str]:
        self._crash()
        self._opener()
        [window] = self.hosting.windows()
        wait_until(lambda: self.hosting.windows()[0].ended, "the list to end")
        self.given = self._engine("display-message", "-p", "-t", window.handle, "#{pane_start_command}")
        return [line for line in self._engine("capture-pane", "-p", "-J", "-t", window.handle).splitlines()[1:] if line.strip()]

    def test_the_list_shows_time_and_title_with_the_conversations_of_the_person_first_and_the_newest_on_top(self):
        opener = self._tab_with_codex()
        self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=THREAD)
        for thread in (THREAD, OTHER_THREAD):
            self._records(thread)
        for thread in (HELPER_THREAD, THREAD, OTHER_THREAD):
            self._does(opener, "opens", thread)
        self._titles(**{THREAD: "Paint the \x1b[31mshed", OTHER_THREAD: "Water the pear tree " + "x" * 80, HELPER_THREAD: "Count the plums"})
        older, newer, newest = self._written(THREAD, 10), self._written(OTHER_THREAD, 20), self._written(HELPER_THREAD, 30)
        self.assertEqual(self._list(), [
            f"{newer}  Water the pear tree {'x' * 40}",
            f"    steer attach {OTHER_THREAD} --tool codex",
            f"{older}  Paint the  [31mshed",
            f"    steer attach {THREAD} --tool codex",
            f"{newest}  Count the plums  (a helper of another conversation)",
            f"    steer attach {HELPER_THREAD} --tool codex",
            "This list has 3 conversations. When you see fewer, turn the wheel up or press F7.",
        ])
        for held in (self.given, self.file.read_text()):
            self.assertIn(THREAD, held)
            self.assertFalse(any(word in held for word in ("shed", "pear tree", "plums")))

    def test_the_list_says_when_it_cannot_tell_who_started_a_conversation(self):
        for reads in (True, False):
            with self.subTest(reads=reads):
                opener = self._tab_with_codex(reads)
                self._records(THREAD)
                self._saved(OTHER_THREAD)
                for thread in (THREAD, OTHER_THREAD):
                    self._does(opener, "opens", thread)
                self._titles(**{THREAD: "Paint the shed", OTHER_THREAD: "Water the pear tree"})
                older, newer = self._written(THREAD, 10), self._written(OTHER_THREAD, 20)
                unknown = "(who started it is not known)"
                both = [f"{older}  Paint the shed", f"{newer}  Water the pear tree  {unknown}"] if reads else [f"{newer}  no title  {unknown}", f"{older}  no title  {unknown}"]
                self.assertEqual(self._list()[:4:2], both)
                self._anew()

    def test_a_conversation_that_was_archived_or_deleted_still_counts_and_is_named_as_missing(self):
        gone = f"not found: archived or deleted. To bring back an archived one: codex unarchive {THREAD}"
        for before in (True, False):
            with self.subTest(before=before):
                opener = self._tab_with_codex()
                self._records(THREAD)
                self._does(opener, "opens", THREAD)
                [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{THREAD}.jsonl")
                away = self.root / "away.jsonl"
                before and place.rename(away)
                self._records(OTHER_THREAD)
                self._names_all(self._does(opener, "opens", OTHER_THREAD), THREAD, OTHER_THREAD)
                before or place.rename(away)
                at = self._written(OTHER_THREAD, 20)
                self.assertEqual(self._list(), [f"{at}  no title", f"    steer attach {OTHER_THREAD} --tool codex", gone, f"    steer attach {THREAD} --tool codex", "This list has 2 conversations. When you see fewer, turn the wheel up or press F7."])
                self._anew()

    def test_a_tab_whose_only_conversation_was_archived_says_so_and_opens_it_when_it_is_back(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._does(opener, "opens", THREAD)
        [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{THREAD}.jsonl")
        place.rename(self.root / "away.jsonl")
        for _ in range(2):
            self.assertEqual(self._list(), [f"not found: archived or deleted. To bring back an archived one: codex unarchive {THREAD}", f"    steer attach {THREAD} --tool codex"])
            self._wait_shows(self.hosting.windows()[0].handle, "steer: Codex does not have the conversation of the tab orchard any more")
        (self.root / "away.jsonl").rename(place)
        self._crash()
        self._opener()
        self._wait_shows(self.hosting.windows()[0].handle, f"BACK -P -m steer_it attach {THREAD} --tool codex --sandbox=read-only|{self.orchard}")

    def test_a_copilot_tab_with_several_conversations_opens_none_and_names_all_after_each_restart(self):
        opener = self._tab_with_copilot()
        self._does(opener, "opens", TALK)
        self.assertEqual(self._does(opener, "asks", TALK), (TALK, ()))
        self.assertEqual(self._does(opener, "opens", OTHER_TALK), (TALK, ()))
        chosen, others = self._does(opener, "asks", OTHER_TALK)
        self.assertEqual((chosen, set(others)), ("", {TALK, OTHER_TALK}))
        self.assertEqual(self._does(opener, "opens", TALK), ("", others))
        self.assertEqual(self._does(opener, "leaves", TALK), ("", others))
        for _ in range(2):
            self._crash()
            opener = self._opener()
            [window] = self.hosting.windows()
            for talk in (TALK, OTHER_TALK):
                self._wait_shows(window.handle, f"steer attach {talk} --tool copilot")
            self._wait_shows(window.handle, "steer: Copilot had 2 conversations open in the tab pear")
            wait_until(lambda: self.hosting.windows()[0].ended, "the tab to stay as ended")
            self.assertEqual(self._kept(opener), ("", others))
            self.assertIn("1 cannot go on, and its tab says why", opener.came_back())

    def test_a_copilot_tab_knows_a_conversation_that_other_processes_hold_too(self):
        opener = self._tab_with_copilot()
        self._does(opener, "opens", TALK)
        self.assertEqual(self._does(opener, "asks", TALK), (TALK, ()))
        held = self.root / ".copilot" / "session-state" / OTHER_TALK
        held.mkdir(parents=True)
        (held / "events.jsonl").touch()
        others = [subprocess.Popen([self.python, "-c", "import time; time.sleep(60)", "copilot"]) for _ in range(2)]
        for other in others:
            self.addCleanup(other.wait)
            self.addCleanup(other.kill)
        (held / f"inuse.{others[0].pid}.lock").touch()
        self._engine("send-keys", "-t", self.hosting.windows()[0].handle, f"opens {OTHER_TALK}", "Enter")
        self._wait_shows(self.hosting.windows()[0].handle, f"DONE opens {OTHER_TALK}")
        (held / f"inuse.{others[1].pid}.lock").touch()
        chosen, seen = self._kept(opener)
        self.assertEqual((chosen, set(seen)), ("", {TALK, OTHER_TALK}))

    def test_a_copilot_tab_keeps_a_conversation_that_two_of_its_processes_hold(self):
        held = self.root / ".copilot" / "session-state" / TALK
        held.mkdir(parents=True)
        other = shlex.join([self.python, "-c", "import time; time.sleep(60)", "copilot"])
        both = f"{other} & touch {shlex.quote(str(held))}/inuse.$!.lock; exec {shlex.join([self.python, '-c', TALKER, str(held), 'copilot'])}"
        opener = self._opener()
        self._start(opener, "copilot", "pear", ["sh", "-c", both], True)
        self.assertEqual(self._kept(opener), (TALK, ()))

    def test_a_copilot_list_stays_when_another_tab_of_its_name_starts_and_comes_back_again(self):
        opener = self._tab_with_copilot()
        for talk in (TALK, OTHER_TALK):
            self._does(opener, "opens", talk)
            self._does(opener, "asks", talk)
        self._crash()
        opener = self._opener()
        wait_until(lambda: self.hosting.windows()[0].ended, "the list to end")
        self._refresh(opener)
        opener.failed_starts([])
        [shown] = self.hosting.windows()
        for tool, keyed in (("copilot", True), ("copilot", True), ("codex", False), ("claude", True)):
            with self.subTest(tool):
                opener.start(tool, "pear", ["sh", "-c", "exit 3"], self.orchard, keyed)
                wait_until(lambda: all(window.ended for window in self.hosting.windows()), "the start to fail")
                with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
                    for _ in range(2):
                        self._refresh(opener)
                opener.failed_starts([])
                self.assertIn(shown.handle, [window.handle for window in self.hosting.windows()])
                self.assertEqual([set(tab.seen) for tab in kept_tabs.read()[1] if tab.seen], [{TALK, OTHER_TALK}])
        self._crash()
        self._opener()
        self.assertEqual(self._names(), ["pear"])

    def test_a_copilot_tab_comes_back_with_the_saved_conversation_beside_one_without_a_message(self):
        opener = self._tab_with_copilot()
        self._does(opener, "opens", TALK)
        self._does(opener, "asks", TALK)
        self.assertEqual(self._does(opener, "opens", OTHER_TALK), (TALK, ()))
        self.assertEqual(self._does(opener, "leaves", TALK), (TALK, ()))
        self._crash()
        opener = self._opener()
        self._wait_shows(self.hosting.windows()[0].handle, f"BACK -P -m steer_it attach {TALK} --tool copilot|{self.orchard}")

    def test_a_copilot_tab_whose_first_conversation_has_no_message_comes_back_with_the_second_one(self):
        opener = self._tab_with_copilot()
        self.assertEqual(self._does(opener, "opens", TALK), (TALK, ()))
        self._does(opener, "opens", OTHER_TALK)
        self.assertEqual(self._does(opener, "asks", OTHER_TALK), (OTHER_TALK, ()))

    def test_a_copilot_that_ends_and_leaves_its_conversations_one_by_one_does_not_change_the_tab(self):
        opener = self._tab_with_copilot()
        for talk in (TALK, OTHER_TALK):
            self._does(opener, "opens", talk)
            self._does(opener, "asks", talk)
        kept = self._kept(opener)
        self.assertEqual(self._does(opener, "leaves", OTHER_TALK), kept)
        self.assertEqual(self._does(opener, "leaves", TALK), kept)

    def _talk_written(self, talk: str, minute: int, name: str) -> str:
        folder = self.root / ".copilot" / "session-state" / talk
        (folder / "workspace.yaml").write_text(f"id: {talk}\nname: {name}\n")
        at = datetime(2026, 12, 25, 14, minute).timestamp()
        os.utime(folder / "events.jsonl", (at, at))
        return f"2026-12-25 14:{minute}"

    def test_the_list_of_a_copilot_tab_shows_time_and_title_and_masks_a_secret(self):
        secret = "ghp_" + "a1B2" * 9
        for reads in (True, False):
            with self.subTest(reads=reads):
                self._consents(reads)
                opener = self._tab_with_copilot()
                for talk in (TALK, OTHER_TALK):
                    self._does(opener, "opens", talk)
                    self._does(opener, "asks", talk)
                older = self._talk_written(TALK, 10, "Paint the shed")
                newer = self._talk_written(OTHER_TALK, 20, f"Use {secret} here")
                shown = self._list()
                self.assertEqual(shown[1::2], [f"    steer attach {OTHER_TALK} --tool copilot", f"    steer attach {TALK} --tool copilot"])
                self.assertNotIn(secret, "".join(shown) + self.given + self.file.read_text())
                self.assertEqual(shown[2], f"{older}  Paint the shed" if reads else f"{older}  no title")
                self.assertTrue(shown[0].startswith(f"{newer}  Use " if reads else f"{newer}  no title"))
                self._anew()

    def test_a_copilot_conversation_that_was_deleted_is_named_as_missing(self):
        gone = "not found: Copilot has no messages of it any more"
        for several in (True, False):
            with self.subTest(several=several):
                self._consents(True)
                opener = self._tab_with_copilot()
                for talk in (TALK, OTHER_TALK) if several else (TALK,):
                    self._does(opener, "opens", talk)
                    self._does(opener, "asks", talk)
                (self.root / ".copilot" / "session-state" / TALK / "events.jsonl").unlink()
                shown = self._list()
                self.assertEqual(shown[2:4] if several else shown, [gone, f"    steer attach {TALK} --tool copilot"])
                self._anew()

    def test_a_tab_with_two_codex_processes_names_the_conversations_of_both(self):
        self._consents(True)
        opener = self._opener()
        places = [self._writer(thread)[-1] for thread in (THREAD, OTHER_THREAD)]
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._start(opener, "codex", "orchard", [self.python, "-c", TWO, *places], False)
        self._names_all(self._kept(opener), THREAD, OTHER_THREAD)

    def test_a_tab_whose_folder_is_gone_says_so_and_is_kept_for_the_next_time(self):
        self._codex(self._opener())
        for _ in range(2):
            self._crash()
            self.orchard.exists() and self.orchard.rename(self.workspace / "moved")
            opener = self._opener()
            [window] = self.hosting.windows()
            self._wait_shows(window.handle, f"steer: the tab orchard cannot go on, because its folder {self.orchard} does not exist")
            wait_until(lambda: self.hosting.windows()[0].ended, "the tab to stay as ended")
            self._refresh(opener)

    def test_a_new_cockpit_in_an_engine_that_runs_opens_nothing_twice(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        before = self.hosting.windows()
        opener = self._opener()
        self.assertEqual(self.hosting.windows(), before)
        self.assertEqual(opener.came_back(), "")

    def test_a_tab_that_was_closed_does_not_come_back_but_one_that_ended_in_the_last_moment_does(self):
        for waits, left in ((True, []), (False, ["orchard"])):
            with self.subTest(waits=waits):
                opener = self._opener()
                handle = self._codex(opener)
                self.hosting.close(handle)
                with mock.patch.object(kept_tabs, "GONE_AFTER", 0 if waits else 60):
                    self._refresh(opener)
                    self._refresh(opener)
                self._crash()
                self._opener()
                self.assertEqual(self._names(), left)

    def test_a_second_codex_in_the_same_window_makes_the_tab_name_both_conversations(self):
        self._consents(True)
        opener = self._opener()
        both = "; ".join(shlex.join(self._writer(thread)) for thread in (THREAD, OTHER_THREAD))
        opener.start("codex", "orchard", ["sh", "-c", both], self.orchard, False)
        [window] = self.hosting.windows()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        for kept in ((THREAD, ()), ("", (THREAD, OTHER_THREAD))):
            wait_until(lambda kept=kept: self._kept(opener) == kept, f"the entry {kept}")
            self._engine("send-keys", "-t", window.handle, "Enter")
        self._crash()

    def test_full_access_does_not_come_back_by_itself(self):
        self._codex(self._opener(), THREAD, "--full-access")
        self._crash()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"attach {THREAD} --tool codex --sandbox=read-only|")
        self.assertEqual(opener.came_back(), "1 tab of the last time is open again; Codex is read-only in: orchard. To let it change files, type /permissions there")

    def test_full_access_of_copilot_does_not_come_back_by_itself(self):
        self._copilot(self._opener(), "--allow-all", "--full-access")
        self._crash()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"attach {TALK} --tool copilot|")
        self.assertEqual(opener.came_back(), "1 tab of the last time is open again; without full access: pear")

    def test_a_folder_that_became_a_link_opens_no_tool_and_says_why(self):
        opener = self._opener()
        self._codex(opener)
        self._copilot(opener)
        self._crash()
        self.orchard.rename(self.workspace / "elsewhere")
        self.orchard.symlink_to(self.workspace / "elsewhere")
        opener = self._opener()
        for window in self.hosting.windows():
            self._wait_shows(window.handle, f"steer: the tab {window.name} cannot go on: the path {self.orchard} goes through the link {self.orchard}")
        self.assertEqual(self._names(), ["orchard", "pear"])
        self.assertEqual(opener.came_back(), "0 tabs of the last time are open again; 2 cannot go on, and their tabs say why")

    def test_a_tab_waits_until_the_old_process_has_left_the_conversation(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        self._crash()
        with mock.patch.object(kept_tabs, "writers", return_value={THREAD: os.getpid()}):
            opener = self._opener()
            self.assertEqual(self._names(), [])
            self.assertEqual(opener.came_back(), "")
        self._refresh(opener)
        self.assertEqual(self._names(), ["orchard", "plum"])

    def test_a_cockpit_that_ends_half_way_leaves_the_rest_to_the_next_one(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        self._crash()
        real = engine.TmuxEngine.open

        def once(hosting, name, *rest):
            if name == "plum":
                raise engine.EngineError("tmux new-window failed: stopped here")
            return real(hosting, name, *rest)

        with mock.patch.object(engine.TmuxEngine, "open", once):
            self._opener()
        self.assertEqual(self._names(), ["orchard"])
        self._opener()
        self.assertEqual(self._names(), ["orchard", "plum"])

    def test_a_tab_that_opened_but_was_not_written_down_is_not_opened_twice(self):
        opener = self._opener()
        self._codex(opener)
        self._claude(opener)
        before = self.hosting.windows()
        kept = json.loads(self.file.read_text())
        for tab in kept["tabs"]:
            tab["handle"] = ""
        self.file.write_text(json.dumps(kept))
        self._opener()
        self.assertEqual(self.hosting.windows(), before)

    def test_the_tabs_of_another_engine_that_still_runs_are_left_alone(self):
        self._codex(self._opener())
        kept = self.file.read_bytes()
        other = self.root / "other"
        other.mkdir(mode=0o700)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(other)}):
            hosting = engine.TmuxEngine(engine.folder())
            hosting.start(["sleep", "600"])
            self.addCleanup(hosting.stop)
            opener = self._opener()
            self.assertEqual(hosting.windows(), [])
            self.assertIn("another STEER-IT", opener.came_back())
        self.assertEqual(self.file.read_bytes(), kept)

    def test_only_the_user_can_read_the_file(self):
        self._codex(self._opener())
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)

    def test_a_damaged_file_or_entry_opens_only_what_is_sound(self):
        sound = {"tool": "claude", "name": "plum", "key": "claude:plum42", "id": "plum42"}
        cases = {
            "no json": ("{", []),
            "a list": ("[]", []),
            "no list of tabs": (json.dumps({"engine": "x 2 3", "tabs": 5}), []),
            "wrong entries": (json.dumps({"engine": "x 2 3", "tabs": [5, {"tool": "claude"}, sound | {"id": "--help"}, sound | {"key": "a b"}, sound | {"tool": "rm"}, sound | {"place": 5}, sound | {"seen": "abc"}, sound]}), ["plum"]),
        }
        for case, (text, names) in cases.items():
            with self.subTest(case):
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.file.write_text(text)
                self._opener()
                self.assertEqual(self._names(), names)

    def _two_versions(self) -> tuple[Path, str, str]:
        opener = self._opener()
        self._claude(opener)
        older = self.file.read_text()
        self._copilot(opener)
        self._crash()
        before = self.file.with_name("tabs-before.json")
        self.assertEqual([tab["name"] for tab in json.loads(before.read_text())["tabs"]], ["plum"])
        self.assertEqual([tab["name"] for tab in json.loads(self.file.read_text())["tabs"]], ["plum", "pear"])
        self.assertEqual(json.loads(before.read_text())["tabs"][0]["id"], json.loads(older)["tabs"][0]["id"])
        return before, before.read_text(), self.file.read_text()

    def _aside(self) -> dict[str, str]:
        return {path.name: path.read_text() for path in self.file.parent.glob("tabs-unreadable-*.json")}

    def test_the_list_is_on_the_disk_before_it_takes_its_name_and_the_name_after(self):
        did = []
        flush, rename = os.fsync, os.replace

        def flushed(handle):
            what = Path(os.readlink(f"/proc/self/fd/{handle}"))
            did.append(("folder", what.name) if what.is_dir() else ("file", what.read_text()))
            flush(handle)

        def renamed(old, new):
            did.append(("name", Path(new).name))
            rename(old, new)

        kept_tabs._write("x 2 3", [kept_tabs.Tab("claude", "plum")], {})
        first = self.file.read_text()
        with mock.patch.object(os, "fsync", flushed), mock.patch.object(os, "replace", renamed):
            kept_tabs._write("x 2 3", [kept_tabs.Tab("claude", "pear")], {})
        folder = ("folder", self.file.parent.name)
        self.assertEqual(did, [("file", self.file.read_text()), ("name", "tabs-before.json"), ("name", "tabs.json"), folder])
        self.assertEqual(self.file.with_name("tabs-before.json").read_text(), first)
        self.assertEqual([stat.S_IMODE(path.stat().st_mode) for path in self.file.parent.glob("tabs*.json")], [0o600, 0o600])

    def test_a_list_that_cannot_be_read_is_put_aside_and_the_version_before_opens(self):
        for case, spoil in (("empty", lambda text: ""), ("cut", lambda text: text[: len(text) // 2]), ("another form", lambda text: "[]"), ("no list", lambda text: json.dumps({"engine": "x 2 3", "tabs": {}}))):
            with self.subTest(case):
                _, _, newest = self._two_versions()
                self.file.write_text(spoil(newest))
                opener = self._opener()
                self.assertEqual(self._names(), ["plum"])
                [(name, text)] = self._aside().items()
                self.assertEqual(text, spoil(newest))
                told = opener.came_back()
                self.assertIn("could not be read", told)
                self.assertIn(name, told)
                self.assertEqual([tab.name for tab in kept_tabs.read()[1]], ["plum"])
                self._crash()
                for path in self.file.parent.glob("tabs*.json"):
                    path.unlink()

    def test_a_list_that_is_gone_while_the_version_before_is_there_opens_that_one_and_says_so(self):
        self._two_versions()
        self.file.unlink()
        opener = self._opener()
        self.assertEqual(self._names(), ["plum"])
        self.assertIn("is gone", opener.came_back())

    def test_two_lists_that_cannot_be_read_are_both_put_aside_with_a_word(self):
        before, _, _ = self._two_versions()
        self.file.write_text("")
        before.write_text("{")
        opener = self._opener()
        self.assertEqual(self._names(), [])
        self.assertEqual(sorted(self._aside().values()), ["", "{"])
        told = opener.came_back()
        for name in self._aside():
            self.assertIn(name, told)

    def test_a_tab_whose_entry_cannot_be_read_is_told_and_the_file_is_kept(self):
        _, _, newest = self._two_versions()
        spoiled = json.loads(newest)
        spoiled["tabs"][1]["id"] = "--help"
        self.file.write_text(json.dumps(spoiled))
        opener = self._opener()
        self.assertEqual(self._names(), ["plum"])
        self.assertEqual([json.loads(text) for text in self._aside().values()], [spoiled])
        self.assertIn("1 tab of the last time could not be read", opener.came_back())

    def test_a_list_that_cannot_be_put_aside_is_not_written_over(self):
        _, _, newest = self._two_versions()
        self.file.write_text(newest[:20])
        self.file.parent.chmod(0o500)
        self.addCleanup(self.file.parent.chmod, 0o700)
        opener = self._opener()
        self.assertEqual(self.file.read_text(), newest[:20])
        self.assertIn("cannot save its list of tabs", opener.came_back())

    def test_a_list_that_is_damaged_while_the_cockpit_runs_is_kept_and_written_again(self):
        opener = self._opener()
        self._claude(opener)
        opener.came_back()
        self.file.write_text("{")
        self._copilot(opener)
        self.assertEqual([tab.name for tab in kept_tabs.read()[1]], ["plum", "pear"])
        self.assertEqual([*self._aside().values()], ["{"])
        self.assertIn("could not be read", opener.came_back())

    def _said_after(self, spoil) -> tuple[list[str], str]:
        spoil()
        opener = self._opener()
        return self._names(), opener.came_back()

    def test_the_version_before_is_told_as_older_with_the_name_of_each_tab(self):
        before, _, newest = self._two_versions()
        before.write_text(newest)
        names, told = self._said_after(lambda: self.file.write_text("{"))
        self.assertEqual(names, ["plum", "pear"])
        self.assertIn("older conversation", told)
        self.assertIn("plum, pear", told)
        self.assertIn("/resume", told)

    def test_the_names_of_the_older_tabs_stand_after_the_files_put_aside(self):
        before, _, newest = self._two_versions()
        before.write_text(newest)
        for number in (1, 2):
            self.file.with_name(f"tabs-unreadable-{number}.json").write_text("[" * number)
        _, told = self._said_after(lambda: self.file.write_text("{"))
        self.assertLess(told.rindex("tabs-unreadable-"), told.index("uses the version before"))
        self.assertLess(told.index("uses the version before"), told.index("older conversation"))

    def test_the_next_start_names_a_file_put_aside_until_the_person_deletes_it(self):
        before, _, _ = self._two_versions()
        self.file.write_text("")
        before.write_text("{")
        self._opener()
        for _ in range(2):
            told = self._opener().came_back()
            for name in self._aside():
                self.assertIn(shlex.join(["rm", "--", str(self.file.with_name(name))]), told)
        for name in self._aside():
            self.file.with_name(name).unlink()
        self.assertEqual(self._opener().came_back(), "")

    def test_the_start_names_only_the_newest_two_files_put_aside_and_deletes_none(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        for number in (1, 2, 9, 10):
            self.file.with_name(f"tabs-unreadable-{number}.json").write_text("{")
        told = self._opener().came_back()
        self.assertEqual([number for number in (1, 2, 9, 10) if f"tabs-unreadable-{number}.json" in told], [9, 10])
        self.assertEqual(len(self._aside()), 4)

    def test_a_stop_before_the_new_list_is_written_loses_no_tab_that_could_be_read(self):
        before, _, newest = self._two_versions()
        spoiled = json.loads(newest)
        spoiled["tabs"][1]["id"] = "--help"
        self.file.write_text(json.dumps(spoiled))
        before.unlink()
        for _ in range(2):
            with mock.patch.object(kept_tabs, "_write", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self._opener()
        names, told = self._said_after(lambda: None)
        self.assertEqual(names, ["plum"])
        self.assertIn("1 tab of the last time could not be read", told)
        self.assertEqual([json.loads(text) for text in self._aside().values()], [spoiled])

    def test_a_stop_loses_no_readable_tab_of_a_damaged_version_before(self):
        before, _, newest = self._two_versions()
        spoiled = json.loads(newest)
        spoiled["tabs"][1]["id"] = "--help"
        for case, spoil in (("gone", self.file.unlink), ("cannot be read", lambda: self.file.write_text("{"))):
            with self.subTest(case):
                before.write_text(json.dumps(spoiled))
                spoil()
                with mock.patch.object(kept_tabs, "_write", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    self._opener()
                names, told = self._said_after(lambda: None)
                self.assertEqual(names, ["plum"])
                self.assertIn("older conversation", told)
                self.assertEqual([text for text in self._aside().values() if text != "{"], [json.dumps(spoiled)])
                self._crash()

    def test_a_list_with_readable_tabs_stays_when_it_can_be_neither_linked_nor_copied(self):
        _, _, newest = self._two_versions()
        spoiled = json.loads(newest)
        spoiled["tabs"][1]["id"] = "--help"
        self.file.write_text(json.dumps(spoiled))
        with mock.patch.object(kept_tabs, "_double", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            names, told = self._said_after(lambda: None)
        self.assertEqual(names, ["plum"])
        self.assertIn("cannot save its list of tabs", told)
        self.assertEqual(json.loads(self.file.read_text()), spoiled)
        self.assertEqual(self._aside(), {})

    def test_a_version_before_that_nobody_can_read_is_put_aside_once(self):
        before, _, _ = self._two_versions()
        before.chmod(0)
        self.file.unlink()
        opener = self._opener()
        opener.kept.saved = None
        opener.kept._save()
        self.assertEqual(len([*self.file.parent.glob("tabs-unreadable-*.json")]), 1)

    def test_a_damaged_list_does_not_replace_the_version_before(self):
        before, older, _ = self._two_versions()
        self.file.write_text("{")
        kept_tabs._write("x 2 3", [kept_tabs.Tab("claude", "plum")], {})
        self.assertEqual(before.read_text(), older)
        self.assertEqual([tab.name for tab in kept_tabs.read()[1]], ["plum"])

    def test_the_list_is_saved_where_the_file_system_has_no_second_link(self):
        did, flush = [], os.fsync

        def flushed(handle):
            did.append(Path(os.readlink(f"/proc/self/fd/{handle}")).name)
            flush(handle)

        with mock.patch.object(os, "link", side_effect=OSError(errno.EXDEV, "Invalid cross-device link")), mock.patch.object(os, "fsync", flushed):
            before, older, newest = self._two_versions()
            self.assertTrue(any(name.endswith(".older") for name in did))
            self.assertEqual([stat.S_IMODE(path.stat().st_mode) for path in (self.file, before)], [0o600, 0o600])
            self.file.write_text("{")
            names, told = self._said_after(lambda: None)
        self.assertEqual(names, ["plum"])
        self.assertNotIn("cannot save", told)
        self.assertEqual([*self._aside().values()], ["{"])

    def test_an_ended_steer_it_leaves_no_version_that_brings_its_tabs_back(self):
        self._two_versions()
        kept_tabs.forget()
        self.assertEqual(kept_tabs.read(), ("", []))
        self._opener()
        self.assertEqual(self._names(), [])

    def test_a_name_with_control_letters_reaches_no_terminal_and_stops_no_other_tab(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        name = f"a{chr(27)}]52;c;QUJD{chr(7)}b{chr(0)}{chr(0xD800)}"
        tabs = [{"tool": "", "name": name}, {"tool": "claude", "name": "plum", "key": "claude:plum42", "id": "plum42"}]
        self.file.write_text(json.dumps({"engine": "x 2 3", "tabs": tabs}))
        self.assertEqual([tab.name for tab in kept_tabs.read()[1]], ["a]52;c;QUJDb", "plum"])
        self._opener()
        self.assertEqual(self._names(), ["a]52;c;QUJDb", "plum"])

    def test_a_real_cockpit_brings_the_tabs_back_and_says_so(self):
        self._codex(self._opener())
        self._crash(starts=False)
        with mock.patch.object(sys, "executable", self.python):
            cockpit = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._names() == ["orchard"], "the tab to come back")
        self._wait_shows(cockpit, "1 tab of the last time is open again")
        self.assertIsNone(self.hosting.shown())


class Identity(Started):
    def test_an_engine_of_another_start_of_the_computer_does_not_run(self):
        self._cockpit()
        mine = kept_tabs.identity(self.hosting)
        self.assertTrue(kept_tabs.lives(mine))
        boot, pid, began = mine.split()
        for other in (f"other {pid} {began}", f"{boot} {pid} 1", f"{boot} 999999999 {began}", "", "a", "a b c d", f"{boot} x {began}", f"{boot} {chr(178)} {began}", f"{boot} {pid} {chr(178)}"):
            with self.subTest(other):
                self.assertFalse(kept_tabs.lives(other))

    def test_the_file_is_in_the_state_folder(self):
        self.assertEqual(kept_tabs.place(), Path(self.state_home) / "steer-it" / "tabs.json")
