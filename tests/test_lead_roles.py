import contextlib
import io
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from unittest import mock

from steer_it import aside, caller, claude, control, entries, restart, role, role_holder, seat, up
from steer_it.session import Group, Session, SourceError, state_folder
from tests.test_move import IDENTITY
from tests.test_take_over import TakeOver

LEADS = ("orchestrator", "overseer")
START, UP, MOVE, AGAIN = "steer start", "steer up", "steer move", "steer restart of an ended entry"
ALLOWED = ""
ONE = """import contextlib, sys, time
from steer_it import role
from steer_it.session import Group, Session
way, lead, name = sys.argv[1:]
role._live = lambda *_: []
began = role.seat.started
role.seat.started = lambda pid: time.sleep(0.2) or began(pid)
held = Session(Group.IDLE, "claude", name, "", "", None, id=name, place=".")
try:
    with role.one_start(lead, name=name) if way == "start" else role.kept(held, lead):
        print("has it", flush=True)
        sys.stdin.read()
except role.SourceError as error:
    print(error, flush=True)
"""


class LeadRoles(TakeOver):
    def setUp(self):
        super().setUp()
        self.pid = self.window_in_tab()
        self.other = subprocess.Popen(["sleep", "600"])
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)
        self.lives = [self.other.pid, seat.started(self.other.pid)]
        self.patched(role_holder, "begins")

    def clear(self):
        for place in (*entries.place("x").parent.glob("*.json"), role_holder._place(), role_holder._overseers(), state_folder() / seat.FILE, *map(role._lead_place, LEADS)):
            place.unlink(missing_ok=True)
        for place in (self.root / "listed").glob("*.json"):
            if place.stem != str(self.pid):
                place.unlink()
        self.codex.return_value = self.copilot.return_value = []

    def nobody(self, lead):
        return None

    def listed_and_runs(self, lead):
        entries.enter(*entries.add("other", tool="claude", folder=str(self.root), role=lead, conversation="other-one"))

    def listed_and_ended(self, lead):
        entries.give_up(entries.add("other", tool="claude", folder=str(self.root), role=lead, conversation="other-one"))

    def listed_and_damaged(self, lead):
        entries.give_up(entries.add("other", tool="claude", folder=str(self.root), role="worker"))
        entries.place("other").write_text("{")

    def older(self, lead, process, session="older-one"):
        state_folder().mkdir(parents=True, exist_ok=True)
        if lead == "orchestrator":
            role_holder._place().write_text(json.dumps({"id": session, "process": process}))
            return
        role_holder._overseers().write_text(json.dumps({session: process}))
        until = (seat._now() + timedelta(hours=1)).isoformat()
        (state_folder() / seat.FILE).write_text(json.dumps({"session": session, "host": seat.here(), "lease_until": until, "pid": process[0] if process else None, "pid_start": process[1] if process else None}))

    def older_and_runs(self, lead):
        self.older(lead, self.lives)

    def older_and_listed_by_claude(self, lead):
        self.older(lead, self.lives if lead == "overseer" else [])
        (self.root / "listed" / f"{self.other.pid}.json").write_text(json.dumps({"pid": self.other.pid, "sessionId": "older-one", "name": "elder", "kind": "interactive", "status": "idle", "cwd": str(self.root)}))

    def older_and_unknown(self, lead):
        self.older(lead, [self.other.pid, None])

    def older_and_ended(self, lead):
        self.older(lead, [self.other.pid, self.lives[1] - 1])

    def older_is_itself(self, lead):
        self.older(lead, [self.pid, seat.started(self.pid)], IDENTITY)

    def older_cannot_be_read(self, lead):
        self.older(lead, self.lives)
        (role_holder._place() if lead == "orchestrator" else role_holder._overseers()).write_text("{")

    def seat_cannot_be_read(self, lead):
        self.older(lead, self.lives)
        (state_folder() / seat.FILE).write_text("{")

    def older_without_the_seat(self, lead):
        self.older(lead, self.lives)
        (state_folder() / seat.FILE).unlink()

    def listed_by_claude(self, **about):
        (self.root / "listed" / f"{self.other.pid}.json").write_text(json.dumps({"pid": self.other.pid, "sessionId": "new-one", "name": "new", "kind": "interactive", "status": "idle", "cwd": str(self.root)} | about))

    def another_claude_session_has_its_name(self, lead):
        self.listed_by_claude(name="Orchestrator")

    def a_codex_session_leads(self, lead):
        self.codex.return_value = [Session(Group.IDLE, "codex", "Orchestrator", "", "", None, id="codex-one", place=str(self.root))]

    def a_copilot_session_leads(self, lead):
        self.copilot.return_value = [Session(Group.IDLE, "copilot", "Orchestrator", "", "", None, id="copilot-one", place=str(self.root))]

    def starts_now(self, lead):
        state_folder().mkdir(parents=True, exist_ok=True)
        role._lead_place(lead).write_text(json.dumps({"pid": self.lives[0], "pid_start": self.lives[1], "name": "other"}))

    def asks(self, way, lead, name="pear"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if way == START:
                with mock.patch.object(control, "_start_one") as opened, mock.patch.object(control.herdr, "inside", return_value=False):
                    code = control.start(name, "claude", None, role=lead)
                done = opened.called
            elif way == UP:
                with mock.patch.object(up.claude, "open_here") as opened, mock.patch.object(up.sys, "stdin") as given, mock.patch.object(up.sys, "stdout") as shown:
                    given.isatty.return_value = shown.isatty.return_value = True
                    try:
                        code = int(up._open_here({"name": "pear", "folder": str(self.root), "role": lead}, False))
                    except up.SourceError as error:
                        code = 1
                        err.write(str(error))
                done = opened.called
            else:
                done = None
        if way == MOVE:
            code, shown, wrong = self.take("n", role=lead)
            self.assertEqual(entries.now(entries.process(self.pid)), entries.RUNS)
            return "Nothing changed." in shown and code == 0, wrong
        if way == AGAIN:
            return self.opens_again(lead)
        self.assertEqual(done, code == 0, err.getvalue())
        return done, err.getvalue()

    def opens_again(self, lead):
        given = {**dict.fromkeys(entries.GIVEN), "tool": "claude", "folder": str(self.root), "role": lead, "conversation": "ended-one", "start": [], "tab": {"pane": "x", "shell": 1, "began": "1"}}
        with entries._lock():
            entries._begin({**given, "name": "pear", "number": 1})
            entries._write(entries.read("pear") | {"starter": None, "key": None})
        opened, out, err = mock.Mock(), io.StringIO(), io.StringIO()
        with mock.patch.object(restart.own_tab, "not_free", return_value=""), mock.patch.object(restart, "_start_in_tab", opened), mock.patch("sys.stdin.isatty", return_value=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = restart.run("pear")
        self.assertEqual(opened.called, code == 0, err.getvalue())
        return code == 0, err.getvalue()

    def rows(self, lead):
        path = role_holder._place() if lead == "orchestrator" else role_holder._overseers()
        nothing = dict.fromkeys((START, UP, MOVE, AGAIN), ALLOWED)
        still = "still runs, says the file"
        held = f"other holds the role {lead} already"
        by_seat = {START: ALLOWED, UP: ALLOWED} if lead == "overseer" else {}
        yield self.nobody, nothing
        yield self.listed_and_runs, dict.fromkeys(nothing, held)
        yield self.listed_and_ended, dict.fromkeys(nothing, "steer set-aside other")
        yield self.listed_and_damaged, dict.fromkeys(nothing, "steer set-aside other")
        yield self.older_and_runs, {**dict.fromkeys(nothing, still), **by_seat, AGAIN: ALLOWED}
        yield self.older_and_listed_by_claude, {START: "a live Orchestrator session holds that role", UP: "a live Orchestrator session holds that role", MOVE: "elder holds the role", AGAIN: ALLOWED, **by_seat}
        yield self.older_and_unknown, {**dict.fromkeys(nothing, "STEER-IT cannot tell if"), **by_seat, AGAIN: ALLOWED}
        yield self.older_and_ended, nothing
        yield self.older_is_itself, {**({START: "holds that role", UP: "holds that role"} if lead == "orchestrator" else {START: ALLOWED, UP: ALLOWED}), MOVE: ALLOWED}
        yield self.older_cannot_be_read, {**dict.fromkeys(nothing, f"STEER-IT cannot read {path}"), AGAIN: ALLOWED}
        yield self.starts_now, {**dict.fromkeys((START, UP), "starts now"), **dict.fromkeys((AGAIN,), "another session starts now in its role (other)")}
        if lead == "orchestrator":
            live = "a live Orchestrator session holds that role"
            for each in (self.another_claude_session_has_its_name, self.a_codex_session_leads, self.a_copilot_session_leads):
                yield each, {START: live, UP: live, MOVE: "a live session holds the role orchestrator already"}
        if lead == "overseer":
            yield self.seat_cannot_be_read, {**dict.fromkeys(nothing, "STEER-IT cannot read"), AGAIN: ALLOWED}
            yield self.older_without_the_seat, nothing

    def test_each_way_to_a_lead_role_against_each_holder(self):
        for lead in LEADS:
            for holder, expected in self.rows(lead):
                for way, words in expected.items():
                    with self.subTest(role=lead, holder=holder.__name__, asks=way):
                        self.clear()
                        holder(lead)
                        done, err = self.asks(way, lead)
                        self.assertEqual(done, words == ALLOWED, err)
                        self.assertIn(words, err)

    def test_a_takeover_that_was_confirmed_is_refused_while_another_session_starts_in_the_role(self):
        for lead in LEADS:
            with self.subTest(lead):
                self.clear()
                self.starts_now(lead)
                code, _, err = self.take("y", role=lead)
                self.assertEqual((code, entries.read("plum"), entries.now(entries.process(self.pid))), (1, None, entries.RUNS))
                self.assertIn("another session starts now in its role (other)", err)

    def test_an_older_file_proves_nobody_while_the_list_has_the_role(self):
        claude = [{"pid": self.other.pid, "sessionId": "older-one"}]
        for lead in LEADS:
            for listed, holds in ((self.nobody, True), (self.listed_and_runs, False), (self.listed_and_ended, False), (self.listed_and_damaged, False)):
                with self.subTest(role=lead, listed=listed.__name__):
                    self.clear()
                    self.older(lead, self.lives)
                    listed(lead)
                    self.assertEqual(role_holder.holds(tuple(self.lives), claude), holds)
                    if lead == "orchestrator":
                        self.assertEqual(role_holder.leads(tuple(self.lives), claude), holds)

    def test_the_other_role_in_the_list_takes_nothing_from_an_older_file(self):
        claude = [{"pid": self.other.pid, "sessionId": "older-one"}]
        for lead, listed in (LEADS, LEADS[::-1]):
            with self.subTest(lead):
                self.clear()
                self.older(lead, self.lives)
                self.listed_and_runs(listed)
                self.assertTrue(role_holder.holds(tuple(self.lives), claude))

    def test_two_at_the_same_moment_give_one_holder_and_the_other_hears_its_name(self):
        path = {"PYTHONPATH": str(Path(role.__file__).parents[1])}
        for lead in LEADS:
            for ways in (("start", "start"), ("start", "move"), ("move", "move")):
                with self.subTest(role=lead, ways=ways):
                    self.clear()
                    names = ("fig", "lime")
                    both = [subprocess.Popen([sys.executable, "-B", "-c", ONE, way, lead, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | path) for way, name in zip(ways, names, strict=True)]
                    said = [one.stdout.readline().strip() for one in both]
                    for one in both:
                        one.communicate(timeout=30)
                    self.assertEqual(said.count("has it"), 1, said)
                    winner = said.index("has it")
                    self.assertIn(f"({names[winner]})", said[1 - winner])

    def put_away(self, person=True):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=person, process=None if person else tuple(self.lives))), mock.patch.object(aside.sys, "stdin", mock.Mock(isatty=lambda: person)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return aside.run("other"), out.getvalue(), err.getvalue()

    def test_a_person_frees_the_role_of_a_session_that_ended(self):
        for lead in LEADS:
            with self.subTest(lead):
                self.clear()
                self.listed_and_ended(lead)
                self.assertFalse(self.asks(START, lead)[0])
                self.assertEqual(self.put_away(person=False)[0], 1)
                self.assertTrue(entries.read("other")["open"])
                code, out, err = self.put_away()
                self.assertEqual((code, err), (0, ""))
                self.assertIn("claude --resume other-one", out)
                for way in (START, UP, MOVE):
                    self.assertEqual(self.asks(way, lead), (True, ""))

    def test_a_new_start_after_a_normal_end_needs_one_more_command(self):
        for lead in LEADS:
            with self.subTest(lead):
                self.clear()
                self.listed_and_ended(lead)
                done, err = self.asks(START, lead, "other")
                self.assertFalse(done)
                self.assertIn("steer set-aside other", err)
                self.assertEqual(self.put_away()[0], 0)
                self.assertEqual(self.asks(START, lead, "other"), (True, ""))

    def test_a_role_is_not_free_while_claude_code_shows_the_session_again(self):
        for lead in LEADS:
            for shown, way_on in (({"sessionId": "other-one", "name": "other"}, f"steer move other --role {lead}"), ({"sessionId": "other-one", "name": "new"}, "with its conversation (new, process"), ({"name": "other"}, "with its name (other, process")):
                with self.subTest(role=lead, shown=shown):
                    self.clear()
                    self.listed_and_ended(lead)
                    before = entries.read("other")
                    self.listed_by_claude(**shown)
                    code, out, err = self.put_away()
                    self.assertEqual((code, out, entries.read("other")), (1, "", before))
                    self.assertIn(way_on, err)
                    self.assertIn("steer set-aside other", err)
                    for way in (START, UP, MOVE):
                        self.assertFalse(self.asks(way, lead)[0])
                    (self.root / "listed" / f"{self.other.pid}.json").unlink()
                    self.assertEqual(self.put_away()[0], 0)
                    self.assertEqual(self.asks(MOVE, lead), (True, ""))

    def test_a_role_is_not_free_when_claude_code_does_not_answer(self):
        for lead in LEADS:
            for wrong in (SourceError("no answer"), claude.NotInstalled("not there"), PermissionError("not yours")):
                with self.subTest(role=lead, wrong=wrong):
                    self.clear()
                    self.listed_and_ended(lead)
                    before = entries.read("other")
                    with mock.patch.object(claude, "_entries", side_effect=wrong):
                        code, out, err = self.put_away()
                    self.assertEqual((code, out, entries.read("other")), (1, "", before))
                    self.assertIn("steer set-aside other", err)

    def test_nobody_takes_a_session_off_the_list_that_runs_or_may_run(self):
        self.listed_and_runs("overseer")
        before = entries.read("other")
        self.assertEqual(self.put_away()[0], 1)
        with mock.patch.object(entries, "now", return_value=entries.UNKNOWN):
            self.assertEqual(self.put_away()[0], 1)
        self.assertEqual(entries.read("other"), before)

    def test_a_file_that_was_moved_away_blocks_no_longer(self):
        for lead in LEADS:
            for holder in (self.older_and_unknown, self.older_cannot_be_read):
                with self.subTest(role=lead, holder=holder.__name__):
                    self.clear()
                    holder(lead)
                    done, err = self.asks(MOVE, lead)
                    self.assertFalse(done)
                    while not done:
                        next(each for each in (role_holder._place(), role_holder._overseers(), state_folder() / seat.FILE) if str(each) in err).unlink()
                        done, err = self.asks(MOVE, lead)
                    self.assertEqual(err, "")

    def test_a_start_in_the_cockpit_names_no_session(self):
        for holder in (self.listed_and_runs, self.listed_and_ended, self.listed_and_damaged, self.older_and_runs):
            with self.subTest(holder.__name__), contextlib.chdir(self.root):
                self.clear()
                holder("orchestrator")
                with self.assertRaises(role.SourceError) as refused:
                    role.check("claude", "orchestrator", "pear", None, in_cockpit=True)
                self.assertNotRegex(str(refused.exception), "other|older-on")
                self.assertIn("steer status", str(refused.exception))


for name in [each for each in dir(TakeOver) if each.startswith("test_")]:
    setattr(LeadRoles, name, None)
del TakeOver


if __name__ == "__main__":
    import unittest

    unittest.main()
