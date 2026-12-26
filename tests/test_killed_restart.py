import os
import signal
import subprocess
import sys
import uuid
from unittest import mock

from steer_it import half_way, move, needs, restart, seen
from steer_it.session import SourceError
from tests import test_move, test_restart

ATTACH = "c0c0c0c0"


def dies(*_, **__):
    os.kill(os.getpid(), signal.SIGKILL)


class Killed(test_restart.Restarting):
    def setUp(self):
        super().setUp()
        self.identity = str(uuid.uuid4())
        for owner in (test_move, test_restart):
            self.patched(owner, "IDENTITY", new=self.identity)

    def background(self, mode="default"):
        window = self.session(f"--permission-mode={mode}", kind="background", id=ATTACH)
        self.job(ATTACH, f"--permission-mode={mode}", "--name=plum")
        self.status(window.pid, move._began(window.pid), jobId=ATTACH)
        self.turn(window, mode)
        return window

    def killed(self, owner, name, step):
        window = self.background()
        child = os.fork()
        if not child:
            try:
                with mock.patch.object(owner, name, step):
                    self.run_it("y")
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), -signal.SIGKILL)
        self.assertEqual(len(self.notes()), 1)
        return window

    def killed_before_the_start(self):
        window = self.killed(restart, "_still_ended", dies)
        window.wait(5)
        self.assertEqual(self.calls(), [])
        return window

    def killed_as_it_starts(self):
        real = move.run_tool
        self.killed(move, "run_tool", lambda *words, **more: dies() if "--bg" in words else real(*words, **more)).wait(5)
        self.assertEqual(self.calls(), [])

    def killed_after_the_start(self):
        real = move.run_tool

        def step(*words, **more):
            real(*words, **more)
            if "--bg" in words:
                dies()

        self.killed(move, "run_tool", step).wait(5)
        self.assertEqual(len(self.calls()), 1)

    def running(self):
        return [entry for entry in move.claude._entries(5) if entry["sessionId"] == self.identity]

    def refuses(self, *parts, **options):
        starts = len(self.calls())
        code, out, err = self.run_it(**options)
        self.assertEqual((code, out, self.asked, len(self.calls()), len(self.notes())), (1, "", [], starts, 1))
        for part in parts:
            self.assertIn(part, err)

    def opens_once(self):
        code, out, err = self.run_it()
        self.assertEqual((code, err, self.asked), (0, "", []))
        self.assertEqual([call[1:] for call in self.calls()], [["--bg", "--resume", self.identity]])
        self.assertEqual((len(self.running()), self.notes()), (1, []))
        self.assertFalse((self.root / "copy").exists())
        return out

    def test_the_next_restart_opens_it_once_and_the_one_after_asks_as_always(self):
        self.killed_before_the_start()
        out = self.opens_once()
        for part in ("plum had ended in a restart that stopped half way", "It goes on now with the same conversation in manual mode, in the background", "steer attach plum"):
            self.assertIn(part, out)
        self.assertEqual(self.run_it("n")[0], 0)
        self.assertEqual((len(self.asked), len(self.calls()), len(self.running())), (1, 1, 1))

    def test_a_start_that_was_given_is_not_given_again_before_its_time_is_over(self):
        self.killed_as_it_starts()
        self.refuses("plum was started", "Claude Code does not list it yet", "Try again in", "seconds: steer restart plum")
        self.patched(restart, "LISTED_WITHIN", new=0)
        self.opens_once()

    def test_a_start_before_a_restart_of_the_computer_does_not_count(self):
        self.killed_as_it_starts()
        (place,) = self.notes()
        seen._replace(place, seen.read(place) | {"given": restart._clock() + 5000})
        self.opens_once()

    def test_a_start_that_came_through_counts_and_the_note_goes(self):
        self.killed_after_the_start()
        self.assertEqual(self.run_it("n")[0], 0)
        self.assertEqual((len(self.asked), len(self.calls()), len(self.running()), self.notes()), (1, 1, 1, []))

    def test_a_session_that_runs_and_is_not_listed_is_not_opened_again(self):
        self.killed_after_the_start()
        self.patched(restart, "LISTED_WITHIN", new=0)
        with mock.patch.object(restart.claude, "_entries", return_value=[]):
            self.refuses("plum runs again or starts now in the process")

    def test_a_second_kill_at_the_new_start_still_ends_with_one_session(self):
        self.killed_before_the_start()
        real, child = move.run_tool, os.fork()
        if not child:
            try:
                with mock.patch.object(move, "run_tool", lambda *words, **more: dies() if "--bg" in words else real(*words, **more)):
                    self.run_it()
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), -signal.SIGKILL)
        self.refuses("plum was started", "Try again in")
        self.patched(restart, "LISTED_WITHIN", new=0)
        self.opens_once()

    def test_another_session_with_that_name_goes_first(self):
        self.killed_before_the_start()
        self.identity, old = str(uuid.uuid4()), self.identity
        for owner in (test_move, test_restart):
            self.patched(owner, "IDENTITY", new=self.identity)
        self.turn(self.session("--permission-mode=default"))
        code, out, _ = self.run_it("n")
        self.assertEqual((code, len(self.asked), self.calls(), len(self.notes())), (0, 1, [], 1))
        self.assertIn(f"claude --resume {old}", out)

    def test_a_living_starter_is_waited_for(self):
        self.killed_as_it_starts()
        self.patched(restart, "LISTED_WITHIN", new=0)
        for words in (["--resume", self.identity], [f"--resume={self.identity}"]):
            starter = subprocess.Popen([sys.executable, "-c", "import time; print(flush=True); time.sleep(60)", *words], stdout=subprocess.PIPE)
            self.addCleanup(starter.stdout.close)
            starter.stdout.readline()
            try:
                self.refuses(f"plum runs again or starts now in the process {starter.pid}")
            finally:
                starter.kill()
                starter.wait()
        self.opens_once()

    def test_an_old_process_that_still_ends_is_waited_for(self):
        self.killed_before_the_start()
        (place,) = self.notes()
        note = seen.read(place)
        living = subprocess.Popen(["sleep", "60"])
        try:
            seen._replace(place, note | {"process": [living.pid, move._began(living.pid)]})
            self.refuses(f"the old process {living.pid} of plum did not end yet", "steer restart plum")
        finally:
            living.kill()
            living.wait()
        seen._replace(place, note | {"process": "?"})
        self.refuses("a restart of plum stopped half way", "claude --resume")
        seen._replace(place, note)
        self.opens_once()

    def test_a_mode_that_changed_opens_nothing_and_names_the_way(self):
        self.killed_before_the_start()
        self.job(ATTACH, "--permission-mode=acceptEdits", "--name=plum")
        self.refuses("from manual mode to acceptEdits mode", f"claude --resume {self.identity}")

    def test_a_size_is_refused_because_the_session_keeps_its_own(self):
        self.killed_before_the_start()
        self.refuses("Run it without --autocompact: steer restart plum", autocompact="300k")
        self.opens_once()

    def test_an_agent_is_sent_to_a_person_as_before(self):
        self.killed_before_the_start()
        with mock.patch.object(restart, "_caller"), mock.patch.object(restart.ready, "use", return_value={}):
            self.refuses("A person can go on with it in a terminal: steer restart plum", person=False)

    def test_a_list_that_fails_opens_nothing(self):
        self.killed_before_the_start()
        with mock.patch.object(restart.claude, "_entries", side_effect=SourceError("no list now")):
            self.refuses("no list now")
        self.opens_once()

    def test_a_start_that_fails_keeps_the_note_and_names_the_same_command(self):
        self.killed_before_the_start()
        (self.root / "refuses").touch()
        self.patched(move, "OPENS_WITHIN", new=0.1)
        code, _, err = self.run_it()
        self.assertEqual((code, len(self.notes())), (1, 1))
        self.assertIn("no room for a session", err)
        self.assertIn("steer restart plum", err)
        (self.root / "refuses").unlink()
        self.refuses("Try again in")

    def test_a_note_of_an_older_version_shows_the_command_as_before(self):
        self.killed_before_the_start()
        (place,) = self.notes()
        note = seen.read(place)
        del note["background"]
        seen._replace(place, note)
        self.refuses("a restart of plum stopped half way", f"claude --resume {self.identity}")

    def test_the_list_says_that_the_command_opens_it(self):
        self.killed_before_the_start()
        (entry,) = [session for session in needs.collect((restart.claude,), every=True)[0] if session.name == "plum"]
        self.assertIn("steer restart plum in a terminal opens it again", entry.text)
        self.assertTrue(half_way.is_entry(entry))
