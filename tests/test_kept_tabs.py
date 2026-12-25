import contextlib
import itertools
import json
import os
import shlex
import signal
import stat
import subprocess
import sys
from pathlib import Path
from unittest import mock

from steer_it import codex, consent, engine, kept_tabs, opening
from tests.test_engine import wait_until
from tests.test_host_start import Started

THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a80"
OTHER_THREAD = "01a2ad14-80ad-75e3-86da-d42eb9653a81"
TALK = "3ebe5f4e-6667-4651-91ff-f030721c8a6b"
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


class Back(Started):
    def setUp(self):
        super().setUp()
        self._program("claude", 'case "$1" in\nagents) echo "[]" ;;\nattach) echo "ATTACHED $2|$PWD"; read -r word ;;\nesac')
        self._program("program", 'echo "BACK $*|$PWD"; read -r word')
        self.python = sys.executable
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

    def _codex_does(self, opener: opening.Opener, word: str, thread: str) -> tuple[str, tuple[str, ...]]:
        [window] = self.hosting.windows()
        self._engine("send-keys", "-R", "-t", window.handle, "-l", f"{word} {thread}")
        self._engine("send-keys", "-t", window.handle, "Enter")
        self._wait_shows(window.handle, f"DONE {word} {thread}")
        return self._kept(opener)

    def _kept(self, opener: opening.Opener) -> tuple[str, tuple[str, ...]]:
        self._refresh(opener)
        [tab] = kept_tabs.read()[1]
        return tab.id, tab.others

    def _records(self, thread: str, **about: str) -> None:
        self._saved(thread)
        [place] = (self.root / ".codex" / "sessions").glob(f"**/*-{thread}.jsonl")
        start = {"session_id": thread, "id": thread, "cwd": str(self.orchard), "originator": "codex-tui", "cli_version": "0.180.0", "source": "cli", "thread_source": "user", **about}
        place.write_text(json.dumps({"timestamp": "2026-12-25T14:29:00.000Z", "type": "session_meta", "payload": start}) + "\n")

    def test_after_a_new_conversation_in_codex_the_tab_comes_back_with_it_and_names_the_one_before(self):
        opener = self._tab_with_codex()
        self._codex_does(opener, "opens", THREAD)
        self._records(THREAD)
        self.assertEqual(self._codex_does(opener, "opens", HELPER_THREAD), (THREAD, ()))
        self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD), (THREAD, ()))
        self._records(OTHER_THREAD)
        self.assertEqual(self._kept(opener), (OTHER_THREAD, (THREAD,)))
        self._crash()
        opener = self._opener()
        [window] = self.hosting.windows()
        self._wait_shows(window.handle, f"BACK -P -m steer_it attach {OTHER_THREAD} --tool codex --sandbox=read-only|{self.orchard}")
        self.assertIn(f"steer attach {THREAD} --tool codex", self._border(window.handle)[:80])
        self.assertIn(f"steer attach {THREAD} --tool codex", opener.came_back())

    def test_the_tab_follows_codex_to_another_conversation_and_back_to_one_that_is_still_open(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self.assertEqual(self._codex_does(opener, "opens", THREAD), (THREAD, ()))
        self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD), (OTHER_THREAD, (THREAD,)))
        self.assertEqual(self._codex_does(opener, "opens", THREAD), (THREAD, (OTHER_THREAD,)))
        self.assertEqual(self._codex_does(opener, "leaves", OTHER_THREAD), (THREAD, ()))

    def test_the_tab_follows_codex_back_to_an_older_conversation_whatever_was_released_before(self):
        chosen, older = OTHER_THREAD, THREAD
        for looks, before in ((True, [("leaves", older), ("leaves", chosen)]), (True, [("leaves", chosen)]), (False, [("leaves", chosen), ("leaves", older)]), (False, [])):
            with self.subTest(looks=looks, before=before):
                opener = self._tab_with_codex()
                self._records(older)
                self._records(chosen)
                self._codex_does(opener, "opens", older)
                self.assertEqual(self._codex_does(opener, "opens", chosen), (chosen, (older,)))
                self.assertEqual(self._codex_does(opener, "opens", HELPER_THREAD), (chosen, (older,)))
                with mock.patch.object(opening.Opener, "refresh") if not looks else contextlib.nullcontext():
                    for word, thread in before:
                        self.assertEqual(self._codex_does(opener, word, thread)[0], chosen)
                if not looks:
                    opener = self._opener()
                self.assertEqual(self._codex_does(opener, "opens", older)[0], older)
                self.assertEqual(self._codex_does(opener, "leaves", HELPER_THREAD)[0], older)
                self._anew()

    def _touch(self, thread: str, when: int) -> None:
        os.utime(self.root / ".codex" / "thread-writer-locks" / f"{thread}.lock", ns=(when, when))

    def _anew(self) -> None:
        self._crash()
        self.file.unlink()
        for lock in (self.root / ".codex" / "thread-writer-locks").iterdir():
            lock.unlink()

    def _two(self) -> tuple[opening.Opener, int]:
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._codex_does(opener, "opens", THREAD)
        self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD), (OTHER_THREAD, (THREAD,)))
        return opener, codex.opened([OTHER_THREAD])[OTHER_THREAD]

    def _changes(self, **fields: object) -> None:
        saved = json.loads(self.file.read_text())
        saved["tabs"][0].update(fields)
        saved["tabs"][0] = {name: value for name, value in saved["tabs"][0].items() if value is not None}
        self.file.write_text(json.dumps(saved))

    def test_a_time_that_is_equal_or_goes_back_opens_none_and_names_all(self):
        for name, step in (("equal", 0), ("back", -1)):
            with self.subTest(name):
                opener, when = self._two()
                self._touch(THREAD, when + step)
                for _ in range(2):
                    chosen, others = self._kept(opener)
                    self.assertEqual((chosen, set(others)), ("", {THREAD, OTHER_THREAD}))
                self.assertEqual(self._codex_does(opener, "leaves", OTHER_THREAD)[0], "")
                self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=THREAD)
                self.assertEqual(self._codex_does(opener, "opens", HELPER_THREAD)[0], "")
                self.assertEqual(self._codex_does(opener, "opens", THREAD), (THREAD, ()))
                self._anew()

    def test_a_time_that_goes_back_after_the_last_conversation_was_released_opens_none(self):
        opener, when = self._two()
        self._codex_does(opener, "leaves", OTHER_THREAD)
        self._touch(THREAD, when - 1)
        chosen, others = self._kept(opener)
        self.assertEqual((chosen, set(others)), ("", {THREAD, OTHER_THREAD}))

    def test_the_conversation_of_the_tab_that_is_opened_again_with_an_older_time_stays(self):
        opener, when = self._two()
        self._codex_does(opener, "leaves", THREAD)
        self._touch(OTHER_THREAD, when - 10**12)
        self.assertEqual(self._kept(opener), (OTHER_THREAD, ()))

    def test_a_time_that_cannot_be_read_keeps_the_tab_only_when_nothing_else_changed(self):
        opener, when = self._two()
        read = codex.opened
        with mock.patch.object(codex, "opened", lambda threads: {one: at for one, at in read(threads).items() if one != THREAD}):
            self.assertEqual(self._kept(opener), (OTHER_THREAD, (THREAD,)))
            self._records(HELPER_THREAD)
            chosen, others = self._codex_does(opener, "opens", HELPER_THREAD)
            self.assertEqual((chosen, set(others)), ("", {THREAD, OTHER_THREAD, HELPER_THREAD}))
        with mock.patch.object(codex, "opened", return_value={}):
            self.assertEqual(self._kept(opener)[0], "")

    def test_a_conversation_that_codex_opens_outside_the_tab_does_not_move_it(self):
        opener, _ = self._two()
        self._codex_does(opener, "leaves", THREAD)
        with subprocess.Popen(self._writer(THREAD), stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as outside:
            outside.stdout.readline()
            self.assertEqual(codex.writers()[THREAD], outside.pid)
            self.assertEqual(self._kept(opener), (OTHER_THREAD, ()))
            outside.communicate(b"\n")

    def test_an_entry_without_times_stays_after_an_upgrade_and_follows_the_next_opening(self):
        for released in (False, True):
            with self.subTest(released=released):
                opener, _ = self._two()
                self._codex_does(opener, "opens", HELPER_THREAD)
                if released:
                    with mock.patch.object(opening.Opener, "refresh"):
                        self._codex_does(opener, "leaves", OTHER_THREAD)
                        self._codex_does(opener, "leaves", THREAD)
                self._changes(id=THREAD, others=[OTHER_THREAD], opened=None)
                opener = self._opener()
                self.assertEqual(self._kept(opener), (THREAD, (OTHER_THREAD,)))
                self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD)[0], OTHER_THREAD)
                self._anew()

    def test_a_codex_that_no_longer_writes_the_time_opens_none_and_names_all(self):
        opener, when = self._two()
        self._codex_does(opener, "opens", HELPER_THREAD)
        self._records(HELPER_THREAD)
        self._touch(HELPER_THREAD, when - 10**12)
        chosen, others = self._kept(opener)
        self.assertEqual((chosen, set(others)), ("", {THREAD, OTHER_THREAD, HELPER_THREAD}))

    def test_a_codex_that_ends_and_leaves_its_last_conversation_first_does_not_change_the_tab(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._codex_does(opener, "opens", THREAD)
        self._codex_does(opener, "opens", OTHER_THREAD)
        with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
            self.assertEqual(self._codex_does(opener, "leaves", OTHER_THREAD), (OTHER_THREAD, (THREAD,)))
            self.assertEqual(self._kept(opener), (OTHER_THREAD, (THREAD,)))

    def test_a_tab_keeps_its_saved_conversation_when_codex_holds_only_one_that_it_did_not_save(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._codex_does(opener, "opens", THREAD)
        self._codex_does(opener, "opens", HELPER_THREAD)
        self.assertEqual(self._codex_does(opener, "leaves", THREAD), (THREAD, ()))

    def test_a_conversation_that_its_record_names_as_a_helper_never_takes_the_tab(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=THREAD)
        self._codex_does(opener, "opens", THREAD)
        self.assertEqual(self._codex_does(opener, "opens", HELPER_THREAD), (THREAD, ()))
        self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD), (THREAD, ()))
        self.assertEqual(self._codex_does(opener, "leaves", THREAD), (THREAD, ()))

    def test_an_older_conversation_and_a_helper_that_stay_do_not_take_the_tab(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=OTHER_THREAD)
        self._codex_does(opener, "opens", THREAD)
        self._codex_does(opener, "opens", OTHER_THREAD)
        self.assertEqual(self._codex_does(opener, "opens", HELPER_THREAD), (OTHER_THREAD, (THREAD,)))
        self.assertEqual(self._codex_does(opener, "leaves", OTHER_THREAD), (OTHER_THREAD, (THREAD,)))

    def test_no_order_in_which_codex_releases_its_conversations_moves_the_tab(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        whole = {THREAD, OTHER_THREAD, HELPER_THREAD}
        for readable in (True, False):
            self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=OTHER_THREAD) if readable else self._saved(HELPER_THREAD)
            for order in itertools.permutations((THREAD, OTHER_THREAD, HELPER_THREAD)):
                with self.subTest(readable=readable, order=order):
                    for thread in (THREAD, OTHER_THREAD, HELPER_THREAD):
                        after = self._codex_does(opener, "opens", thread)
                        self.assertEqual(after[0], "" if thread == HELPER_THREAD and not readable else OTHER_THREAD if thread == HELPER_THREAD else thread)
                    for thread in order:
                        chosen, others = self._codex_does(opener, "leaves", thread)
                        self.assertIn((chosen, {*others}), [(OTHER_THREAD, {THREAD}), (OTHER_THREAD, set())] if readable else [("", whole)])

    def test_the_tab_decides_again_when_a_record_that_could_not_be_read_is_complete(self):
        opener = self._tab_with_codex()
        self._records(THREAD)
        self._saved(OTHER_THREAD)
        self._codex_does(opener, "opens", THREAD)
        self.assertEqual(self._codex_does(opener, "opens", OTHER_THREAD)[0], "")
        self._records(OTHER_THREAD)
        self.assertEqual(self._kept(opener), (OTHER_THREAD, (THREAD,)))

    def test_a_helper_that_stays_last_does_not_take_the_tab_when_its_record_may_not_be_read(self):
        opener = self._tab_with_codex(reads=False)
        self._records(THREAD)
        self._records(HELPER_THREAD, thread_source="subagent", parent_thread_id=THREAD)
        self._codex_does(opener, "opens", THREAD)
        self._codex_does(opener, "opens", HELPER_THREAD)
        with mock.patch.object(kept_tabs, "GONE_AFTER", 0):
            chosen, others = self._codex_does(opener, "leaves", THREAD)
            self.assertEqual((chosen, set(others)), ("", {THREAD, HELPER_THREAD}))

    def test_two_codex_processes_in_one_tab_do_not_take_it_from_each_other(self):
        opener = self._opener()
        places = [self._writer(thread)[-1] for thread in (THREAD, OTHER_THREAD)]
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._start(opener, "codex", "orchard", [self.python, "-c", TWO, *places], False)
        self.assertEqual(self._kept(opener), ("", ()))

    def test_a_tab_whose_last_conversation_is_not_known_opens_none_and_names_all_after_each_restart(self):
        opener = self._tab_with_codex(reads=False)
        self._records(THREAD)
        self._records(OTHER_THREAD)
        self._codex_does(opener, "opens", THREAD)
        chosen, others = self._codex_does(opener, "opens", OTHER_THREAD)
        self.assertEqual((chosen, set(others)), ("", {THREAD, OTHER_THREAD}))
        for _ in range(2):
            self._crash()
            opener = self._opener()
            [window] = self.hosting.windows()
            for thread in (THREAD, OTHER_THREAD):
                self._wait_shows(window.handle, f"steer attach {thread} --tool codex")
            wait_until(lambda: self.hosting.windows()[0].ended, "the tab to stay as ended")
            self.assertEqual(self._kept(opener), ("", others))
            self.assertIn("1 cannot go on, and its tab says why", opener.came_back())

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

    def test_the_tab_follows_a_new_conversation_in_the_same_window(self):
        self._consents(True)
        opener = self._opener()
        both = "; ".join(shlex.join(self._writer(thread)) for thread in (THREAD, OTHER_THREAD))
        opener.start("codex", "orchard", ["sh", "-c", both], self.orchard, False)
        [window] = self.hosting.windows()
        self._records(THREAD)
        self._records(OTHER_THREAD)
        for thread in (THREAD, OTHER_THREAD):
            wait_until(lambda thread=thread: self._refresh(opener) or [tab.id for tab in kept_tabs.read()[1]] == [thread], f"the thread {thread}")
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
            "wrong entries": (json.dumps({"engine": "x 2 3", "tabs": [5, {"tool": "claude"}, sound | {"id": "--help"}, sound | {"key": "a b"}, sound | {"tool": "rm"}, sound | {"place": 5}, sound]}), ["plum"]),
        }
        for case, (text, names) in cases.items():
            with self.subTest(case):
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.file.write_text(text)
                self._opener()
                self.assertEqual(self._names(), names)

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
