import contextlib
import errno
import json
import os
import signal
import subprocess
import sys
import uuid
from dataclasses import replace
from unittest import mock

from steer_it import control, half_way, move, needs, restart, role, seen
from steer_it.session import Group, Session, SourceError, state_folder
from tests import test_move, test_restart
from tests.test_move import ATTACH


def dies(*_, **__):
    os.kill(os.getpid(), signal.SIGKILL)


class Killing(test_restart.Restarting):
    def setUp(self):
        super().setUp()
        self.about = {}
        self.identity = str(uuid.uuid4())
        for owner in (test_move, test_restart):
            self.patched(owner, "IDENTITY", new=self.identity)
        self.saves(self.identity)

    def background(self, mode="default"):
        window = self.session(f"--permission-mode={mode}", kind="background", id=ATTACH)
        self.job(ATTACH, f"--permission-mode={mode}", f"--name={self.name}")
        self.status(window.pid, move._began(window.pid), jobId=ATTACH, **self.about)
        self.turn(window, mode)
        return window

    def killed(self, owner, name, step, **options):
        window = self.background()
        child = os.fork()
        if not child:
            try:
                with mock.patch.object(owner, name, step):
                    self.run_it("y", **options)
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


class Killed(Killing):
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

    def test_a_role_that_another_session_took_is_not_taken_again(self):
        for kind in ("worker", "orchestrator"):
            with self.subTest(kind):
                self.identity = str(uuid.uuid4())
                for owner in (test_move, test_restart):
                    self.patched(owner, "IDENTITY", new=self.identity)
                self.saves(self.identity)
                work = self.root / "work"
                (work / ".git").mkdir(exist_ok=True)
                with contextlib.chdir(work), control._event_log() as log:
                    for each in (self.identity, "other"):
                        control._write(log, "start", "claude", each, kind)
                self.killed(restart, "_still_ended", dies).wait(5)
                (place,) = self.notes()
                with subprocess.Popen(["sleep", "60"]) as pear:
                    other = Session(Group.IDLE, "claude", "pear", "", "", None, id="other", place=str(work), pid=pear.pid)
                    with mock.patch.object(role, "_live", return_value=[other]):
                        self.refuses("STEER-IT did not open plum again", "pear" if kind == "worker" else "a live Orchestrator session holds that role (other)", "The conversation is saved. Try again later (steer restart plum)", f"claude --resume {self.identity}")
                    pear.kill()
                self.assertEqual((self.run_it()[0], self.notes()), (0, []))
                self.assertEqual((len(self.running()), self.notes(), [*state_folder().glob("*-start*.json")]), (1, [], []))
                self.end_all()

    def test_a_conversation_that_went_on_by_hand_and_ended_is_not_opened(self):
        self.killed_before_the_start()
        (place,) = self.notes()
        with mock.patch.object(half_way.turn_end, "read", return_value={"at": seen.read(place)["at"] + half_way.LIVES_ON + 1}):
            self.refuses("a restart of plum stopped half way", f"claude --resume {self.identity}")

    def test_a_note_that_cannot_be_written_names_the_next_step(self):
        real = seen._replace

        def full(place, held):
            if held.get("given") is not None:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(place, held)

        self.background()
        with mock.patch.object(seen, "_replace", full):
            code, _, err = self.run_it("y")
            self.assertEqual((code, self.calls(), len(self.notes())), (1, [], 1))
            for part in ("plum ended, and STEER-IT opened nothing, because it could not write its note (No space left on device)", "The conversation is saved"):
                self.assertIn(part, err)
            self.refuses("STEER-IT opened nothing, because it could not write its note (No space left on device)", "Try again with: steer restart plum")
        self.opens_once()

    def test_a_command_that_outlives_a_hard_end_is_waited_for(self):
        for step in ("killed", "refused"):
            with self.subTest(step):
                self.touch("stubborn")
                if step == "killed":
                    self.killed(restart, "_clear", dies, hard=True).wait(5)
                else:
                    self.background()
                    with mock.patch.object(restart, "_tell"):
                        self.assertEqual(self.run_it("y", hard=True)[0], 1)
                (place,) = self.notes()
                left = [restart.Program(*each) for each in half_way.background(seen.read(place)).below]
                self.assertTrue(restart._living(left))
                numbers = " ".join(str(each.pid) for each in restart._living(left))
                self.refuses("plum ended, and STEER-IT opened nothing, because this still runs", f"End it yourself: kill {numbers}", "steer restart plum")
                for each in left:
                    restart._tell(each, signal.SIGKILL)
                self.assertEqual(self.run_it()[0], 0)
                self.assertEqual((len(self.running()), self.notes()), (1, []))
                self.end_all()

    def test_a_command_that_appeared_during_a_hard_end_is_waited_for(self):
        with subprocess.Popen(["sleep", "60"]) as new:
            program = restart.Program(new.pid, int(move._began(new.pid)), "sleep")
            looks = iter([{program}])
            self.killed(restart, "_new", lambda *_: next(looks, None) or dies(), hard=True).wait(5)
            self.refuses("because this still runs", f"End it yourself: kill {new.pid}")
            new.kill()
        self.opens_once()

    def test_a_stop_that_still_runs_is_waited_for(self):
        self.killed_before_the_start()
        stopper = subprocess.Popen([sys.executable, "-c", "import time; print(flush=True); time.sleep(60)", "stop", ATTACH], stdout=subprocess.PIPE)
        self.addCleanup(stopper.stdout.close)
        stopper.stdout.readline()
        try:
            self.refuses(f"the process {stopper.pid} still stops plum")
        finally:
            stopper.kill()
            stopper.wait()
        self.opens_once()

    @contextlib.contextmanager
    def side_by_side(self, before, after):
        work = self.root / "work"
        (work / ".git").mkdir(exist_ok=True)
        with mock.patch.object(role.needs, "role_of", return_value="worker"):
            with mock.patch.object(role, "_live", return_value=[replace(each, place=str(work)) for each in before]):
                self.killed(restart, "_still_ended", dies).wait(5)
            with mock.patch.object(role, "_live", return_value=[replace(each, place=str(work)) for each in after]):
                yield

    @contextlib.contextmanager
    def neighbor(self, tool, before, after):
        old, new = (Session(Group.IDLE, tool, "work-b", "", "", None, id=identity, pid=pid) for identity, pid in (before, after))
        with self.side_by_side([old], [new]):
            yield

    def test_a_session_that_ran_beside_it_before_still_may(self):
        with self.neighbor("claude", ("other", os.getpid()), ("other", os.getpid())):
            self.opens_once()

    def test_a_session_beside_it_without_a_known_process_still_may(self):
        with self.neighbor("copilot", ("other", None), ("other", None)):
            self.opens_once()

    def test_a_session_beside_it_that_was_restarted_since_then_still_may(self):
        with subprocess.Popen(["sleep", "60"]) as again:
            with self.neighbor("claude", ("other", os.getpid()), ("other", again.pid)):
                self.opens_once()
            again.kill()

    def test_a_later_session_in_an_older_process_does_not_count_as_beside_it(self):
        with self.side_by_side([], [Session(Group.IDLE, "claude", "work-c", "", "", None, id="later", pid=os.getpid())]):
            self.refuses("STEER-IT did not open plum again", "work-c", f"claude --resume {self.identity}")

    def test_only_the_later_one_of_two_sessions_is_named(self):
        old, new = (Session(Group.IDLE, "claude", name, "", "", None, id=name, pid=None) for name in ("work-b", "work-c"))
        with self.side_by_side([old], [old, new]):
            code, _, err = self.run_it()
        self.assertEqual((code, len(self.notes())), (1, 1))
        self.assertIn("work-c", err)
        self.assertNotIn("work-b", err)

    def test_when_the_list_could_not_be_read_before_each_session_counts(self):
        work = self.root / "work"
        (work / ".git").mkdir(exist_ok=True)
        other = Session(Group.IDLE, "claude", "work-b", "", "", None, id="other", place=str(work))
        with mock.patch.object(role.needs, "role_of", return_value="worker"):
            with mock.patch.object(role, "_live", side_effect=SourceError("no list")):
                self.killed(restart, "_still_ended", dies).wait(5)
            with mock.patch.object(role, "_live", return_value=[other]):
                self.refuses("work-b", f"claude --resume {self.identity}")
            with mock.patch.object(role, "_live", return_value=[]):
                self.opens_once()

    @contextlib.contextmanager
    def forgotten(self, about, kind):
        work = self.root / "work"
        (work / ".git").mkdir(exist_ok=True)
        with contextlib.chdir(work), control._event_log() as log:
            control._write(log, "start", "claude", "other", kind)
        self.about = about
        window = self.killed_before_the_start()
        (self.root / "home" / "sessions" / f"{window.pid}.json").unlink(missing_ok=True)
        with mock.patch.object(role, "_live", return_value=[Session(Group.IDLE, "claude", "pear", "", "", None, id="other", place=str(work))]):
            yield

    def test_a_role_that_only_the_old_process_knew_is_not_taken_again(self):
        for kind, said in (("worker", "pear"), ("orchestrator", "a live Orchestrator session holds that role (other)")):
            with self.subTest(kind):
                self.identity = str(uuid.uuid4())
                for owner in (test_move, test_restart):
                    self.patched(owner, "IDENTITY", new=self.identity)
                self.saves(self.identity)
                with self.forgotten({"agent": kind}, kind):
                    self.refuses("STEER-IT did not open plum again", said, f"claude --resume {self.identity}")
                self.assertEqual((self.run_it()[0], self.notes(), len(self.running())), (0, [], 1))
                self.end_all()
                (self.root / "calls").unlink()

    def test_a_name_that_claude_code_gave_is_no_role_after_the_end(self):
        with mock.patch.object(role.needs, "role_of", return_value="worker"), self.forgotten({"nameSource": sorted(role.UNNAMED)[0]}, "worker"):
            self.opens_once()

    def test_a_repository_that_cannot_be_read_opens_no_role(self):
        with self.forgotten({"agent": "worker"}, "worker"), mock.patch.object(role, "_git_folder_of", return_value=None):
            self.refuses("STEER-IT cannot read the repository of plum", f"claude --resume {self.identity}")

    def test_the_note_stays_while_the_next_restart_still_opens_it(self):
        self.killed_before_the_start()
        real, seen_there = move.run_tool, []

        def fails(*words, **more):
            if "--bg" not in words:
                return real(*words, **more)
            seen_there.append(half_way.waiting([Session(Group.IDLE, "claude", "plum", "", "", None, id=self.identity, pid=os.getpid())]))
            half_way.forget(self.identity)
            raise SourceError("it ended at once")

        self.patched(move, "OPENS_WITHIN", new=0.1)
        with mock.patch.object(move, "run_tool", fails):
            self.assertEqual(self.run_it()[0], 1)
        self.assertEqual((seen_there, len(self.notes())), ([[]], 1))

    def test_a_turn_that_begins_while_the_other_workers_are_read_ends_nothing(self):
        window = self.background()
        offer = restart.look("plum")
        entry = self.root / "listed" / f"{window.pid}.json"

        def begins(*_):
            entry.write_text(json.dumps(json.loads(entry.read_text()) | {"status": "busy"}))
            return []

        with mock.patch.object(role, "beside", begins), self.assertRaisesRegex(SourceError, "since you read this"):
            restart.again(offer, offer.session.mode, None, False)
        self.assertIsNone(window.poll())
        self.assertEqual((self.calls(), self.notes()), ([], []))

    def test_a_folder_that_is_gone_names_the_note_to_delete(self):
        self.killed_before_the_start()
        (place,) = self.notes()
        gone = str(self.root / "gone")
        seen._replace(place, seen.read(place) | {"place": gone})
        self.refuses(f"its folder {gone} is gone", "The conversation is saved", f"delete {place}")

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
        self.saves(self.identity)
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
                self.refuses(f"plum runs again or starts now in the process {starter.pid}", "steer restart plum", f"claude --resume {self.identity}")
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
            self.refuses(f"the old process {living.pid} of plum did not end yet", f"kill {living.pid}", "steer restart plum")
            with mock.patch.object(restart.seat, "runs", return_value=restart.seat.UNKNOWN):
                self.refuses(f"cannot see if the old process {living.pid} of plum ended", f"claude --resume {self.identity}")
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
        self.assertIn("Try again later (steer restart plum)", err)
        self.assertIn(f"claude --resume {self.identity}", err)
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
