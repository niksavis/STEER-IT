import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import caller, claude, decide_premise, decision, role_holder, seat, seen
from steer_it.session import SourceError
from tests.test_goal import FakeLedger

STAMP = "2026-12-10T21:43:15+00:00"
NOW = datetime(2026, 12, 10, 21, 50, tzinfo=UTC)
HEAD = "abc123" + "0" * 34
ACTION = f"gh pr merge 7 --repo made-up/orchard --merge --match-head-commit {HEAD}"
OPEN = json.dumps({"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": [{"name": "gates", "status": "COMPLETED", "conclusion": "SUCCESS"}]})


NOT_PROVEN = "steer decide runs only in the session that STEER-IT proves as Orchestrator; this is {who}. Send the request to the Orchestrator. When this session has to be the Orchestrator, a person gives it the role once, in a terminal, and it goes on: steer move {step} --role orchestrator"


def own_process():
    return os.getpid(), seat.started(os.getpid())


def proves(session, process):
    seen._replace(role_holder._place(), {"id": session, "process": process})


def relay(stamp=STAMP, action=ACTION, record="plum-4", repo="orchard", entry=None, rule=True, landed=False):
    lines = [
        f"[decision {stamp}] Orchestrator decision on an ask-first item.",
        "Session: Orchestrator (made-up)",
        *(['Rule that lets the orchestrator decide ask-first items (2026-11-18): "made-up rule"'] if rule else []),
        f"Entry stamp: {stamp if entry is None else entry}",
        "Record: dev-1",
        f"Project record: {record}",
        "Item: push",
        f"Target repository: {repo}",
        "Exact action:",
        action,
        "Reason: made-up",
        "Condition: made-up",
        decision.UNTIL_LANDED if landed else "Good for one use, within 60 minutes of " + stamp + ".",
    ]
    return "\n".join(lines)


class Check(unittest.TestCase):
    def check(self, text, action=ACTION, notes=(), now=NOW, record="plum-4"):
        return decision.check(text, record, "orchard", action, list(notes), now)

    def test_the_same_action_is_accepted_once(self):
        said, use = self.check(relay())
        self.assertEqual(said, "accepted decision for plum-4 in orchard: good for one use until 2026-12-10T22:43+00:00")
        self.assertEqual(use, f"[accepted {STAMP}] plum-4 orchard")
        with self.assertRaisesRegex(SourceError, f"^{re.escape(f'steer accept refuses: the relay of {STAMP} was already accepted at 2026-12-10T21:45:00Z; ask the Orchestrator for a new relay')}$"):
            self.check(relay(), notes=[{"id": "dev-1#ev-9", "at": "2026-12-10T21:45:00Z", "text": use}])

    def test_a_different_action_is_refused_and_named(self):
        with self.assertRaises(SourceError) as refused:
            self.check(relay(), action=ACTION.replace("abc123", "def456"))
        self.assertEqual(str(refused.exception), f"steer accept refuses: the relay names exact action {ACTION!r}, not {ACTION.replace('abc123', 'def456')!r}; ask the Orchestrator for a new relay")

    def test_a_different_repository_or_record_is_refused(self):
        with self.assertRaisesRegex(SourceError, "the relay names target repository 'grove', not 'orchard'"):
            self.check(relay(repo="grove"))
        with self.assertRaisesRegex(SourceError, "the relay names record 'dev-1', not 'plum-9'"):
            self.check(relay(), record="plum-9")

    def test_a_voided_decision_is_refused_with_the_reason(self):
        notes = [{"text": f"[void {STAMP}] the head moved"}]
        with self.assertRaisesRegex(SourceError, re.escape(f"the relay of {STAMP} was voided: the head moved;")):
            self.check(relay(), notes=notes)

    def test_time_bounds(self):
        with self.assertRaisesRegex(SourceError, "it expired at 2026-12-10T22:43\\+00:00"):
            self.check(relay(), now=NOW + timedelta(hours=1))
        with self.assertRaisesRegex(SourceError, "is in the future"):
            self.check(relay(), now=NOW - timedelta(minutes=20))
        said, use = self.check(relay(landed=True), now=NOW + timedelta(days=2))
        self.assertEqual((said, use), ("accepted decision for plum-4 in orchard: good for this exact diff until it lands", None))

    def test_a_malformed_relay_is_refused(self):
        for text, why in (
            ("hello", "the text is not a relayed decision or approval"),
            (relay(rule=False), "the decision names no rule and its date"),
            (relay(entry="2026-12-10T21:00:00+00:00"), "the entry stamp is missing or differs from the decision line"),
            (relay(stamp="2026-12-10T21:43:15", entry="2026-12-10T21:43:15"), "has no time zone"),
            (relay().replace("Exact action:\n" + ACTION + "\n", ""), "the relay names no exact action"),
        ):
            with self.assertRaisesRegex(SourceError, why):
                self.check(text)


class Accept(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "decision.txt"
        self.notes, self.written = [], []

    def ledger(self, root):
        return FakeLedger({"dev-1": ("orchestration-record: made-up", "in_progress")}, self.notes, self.written)

    def run_accept(self, text, action=ACTION):
        self.file.write_text(text)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decision.accept("plum-4", "orchard", action, str(self.file), self.ledger, lambda line: None, NOW, Path("/made-up"))
        return code, out.getvalue() + err.getvalue()

    def test_accept_records_the_use_on_the_orchestration_record_only_once(self):
        self.assertEqual(self.run_accept(relay())[0], 0)
        self.assertEqual(self.written, [("dev-1", f"[accepted {STAMP}] plum-4 orchard")])
        self.notes.append({"at": "2026-12-10T21:50:01Z", "text": self.written[0][1]})
        code, said = self.run_accept(relay())
        self.assertEqual(code, 1)
        self.assertIn("was already accepted at 2026-12-10T21:50:01Z", said)
        self.assertEqual(len(self.written), 1)

    def test_a_refused_accept_writes_nothing(self):
        code, said = self.run_accept(relay(), action="git push")
        self.assertEqual(code, 1)
        self.assertIn("steer: steer accept refuses: the relay names exact action", said)
        self.assertEqual(self.written, [])


class DecideAndVoid(unittest.TestCase):
    def setUp(self):
        self.notes, self.written = [], []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.who = caller.Caller(process=own_process())
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}), mock.patch.object(caller, "find", side_effect=lambda: self.who)):
            patch.start()
            self.addCleanup(patch.stop)
        proves("0rch-made-up", [*own_process()])

    def ledger(self, root):
        led = FakeLedger({"dev-1": ("orchestration-record: made-up", "in_progress")}, self.notes, self.written)
        original = led.comment

        def comment(name, text):
            original(name, text)
            self.notes.append({"id": f"dev-1#ev-{len(self.notes) + 1}", "at": "2026-12-10T21:44:00Z", "text": text})

        led.comment = comment
        return led

    def quiet(self, call, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = call(*args, ledger=self.ledger, scan=lambda line: None, workspace=Path("/made-up"), **kwargs)
        return code, out.getvalue() + err.getvalue()

    def run_decide(self, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        kwargs = {"environ": {"CLAUDE_CODE_SESSION_ID": "0rch-made-up"}, "entries": self.listed(), "refusal": lambda line: "a made-up local set" if "pytest tests" in line and ".py" not in line else None, "which": lambda word: None if word == "the" else f"/made-up/bin/{word}", "probe": lambda argv, folder: 0, "parents": lambda folder, commit: [], "read": lambda argv, folder: decide_premise.Done(0, OPEN, ""), "repository": Path("/made-up"), **kwargs}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decision.decide(*args, ledger=self.ledger, scan=lambda line: None, workspace=Path("/made-up"), **kwargs)
        return code, out.getvalue() + err.getvalue()

    def listed(self, name="Orchestrator", **more):
        return [{"sessionId": "0rch-made-up", "name": name, "pid": os.getpid(), **more}]

    def decide(self, **changes):
        given = {"item": "push", "record": None, "project_record": "plum-4", "repo": "orchard", "action": ACTION, "rule": "made-up rule", "rule_date": "2026-11-18", "reason": "made-up", "condition": "head abc123", "proof": "CI green", "if_proof_fails": "repair"}
        given.update(changes)
        extra = {key: given.pop(key) for key in ("council", "risk", "pr_head", "pr_base", "fact", "environ", "entries", "git_diff", "git_diff_in", "probe", "read", "hook") if key in given}
        return self.run_decide(*given.values(), now=NOW - timedelta(minutes=6, seconds=45), **extra)

    def test_a_decision_is_accepted_and_a_void_refuses_it_with_the_reason(self):
        code, text = self.decide()
        self.assertEqual(code, 0)
        self.assertEqual(self.written[0][0], "dev-1")
        self.assertTrue(text.startswith(f"[decision {STAMP}] Orchestrator decision on an ask-first item.\nSession: Orchestrator (0rch-mad)\n"))
        said, _ = decision.check(self.written[0][1], "plum-4", "orchard", ACTION, self.notes, NOW)
        self.assertTrue(said.startswith("accepted decision for plum-4 in orchard"))
        self.assertEqual(self.quiet(decision.void, STAMP, "  the head   moved ", None)[0], 0)
        self.assertEqual(self.written[1], ("dev-1", f"[void {STAMP}] the head moved"))
        with self.assertRaisesRegex(SourceError, re.escape(f"the relay of {STAMP} was voided: the head moved;")):
            decision.check(self.written[0][1], "plum-4", "orchard", ACTION, self.notes, NOW)

    def test_an_incomplete_decision_writes_nothing(self):
        code, said = self.decide(reason=" ", proof="")
        self.assertEqual(code, 1)
        self.assertIn("steer decide refuses an incomplete message; give --reason, --proof", said)
        self.assertIn("refuses --rule-date: write it as YYYY-MM-DD", self.decide(rule_date="18 Nov")[1])
        self.assertIn("refuses --condition: it holds the placeholder 'TODO'", self.decide(condition="TODO")[1])
        self.assertEqual(self.written, [])

    def test_a_wrong_void_writes_nothing(self):
        self.assertIn("refuses --stamp '2026-12-10 21:43'", self.quiet(decision.void, "2026-12-10 21:43", "moved", None)[1])
        self.assertIn("refuses an empty --reason", self.quiet(decision.void, STAMP, " ", None)[1])
        self.assertEqual(self.written, [])


    def test_a_stamp_that_matches_no_decision_writes_nothing(self):
        self.decide()
        other = "2026-12-10T21:43:16+00:00"
        self.notes += [{"text": f"[accepted {other}] plum-4 orchard"}, {"text": f"see\n[decision {other}] quoted"}, {"text": f"[void {other}] typed wrong"}, {"text": "[decision soon] made-up"}, {"text": f"[decision {other}] a note of the day"}, {"text": 5}]
        for record in (None, "dev-1"):
            code, said = self.quiet(decision.void, other, "moved", record)
            self.assertEqual(code, 1)
            self.assertIn(f"steer void refuses --stamp '{other}': dev-1 holds no decision or approval with it", said)
        self.assertEqual(len(self.written), 1)

    def test_a_relayed_approval_is_voided_also_when_it_names_utc_as_z(self):
        for head in (STAMP, STAMP.replace("+00:00", "Z")):
            self.notes[:], self.written[:] = [{"text": "[decision soon] made-up\nRule that lets the orchestrator decide ask-first items (x): x"}, {"text": f"[approval {head}] The person's approval, relayed by the orchestrator.\nThe person's words at {head}: go"}], []
            self.assertEqual(self.quiet(decision.void, STAMP, "moved", None)[0], 0)
            self.assertEqual(self.written, [("dev-1", f"[void {STAMP}] moved")])

    def test_a_relay_on_another_record_is_voided_on_the_orchestration_record(self):
        held = [{"text": relay()}]
        led = self.ledger(None)
        shown = led.show
        led.show = lambda name: {"comment_log": held} if name == "dev-2" else shown(name)
        for record, code in ((None, 1), ("dev-1", 1), ("dev-2", 0)):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(decision.void(STAMP, "moved", record, ledger=lambda root: led, scan=lambda line: None, workspace=Path("/made-up")), code)
        self.assertEqual(self.written, [("dev-1", f"[void {STAMP}] moved")])
        with self.assertRaisesRegex(SourceError, "was voided: moved;"):
            decision.check(relay(), "plum-4", "orchard", ACTION, self.notes, NOW)


class DecideText(DecideAndVoid):
    def refused(self, why, **changes):
        code, said = self.decide(**changes)
        self.assertEqual(code, 1, said)
        self.assertIn(why, said)
        self.assertEqual(self.written, [])

    def test_the_name_alone_does_not_decide(self):
        named = NOT_PROVEN.format(who="the session named 'Orchestrator'", step="Orchestrator")
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        proves("0ther", [other.pid, seat.started(other.pid)])
        self.refused(named)
        proves("0ther", [])
        self.refused(named)
        ended = subprocess.Popen(["true"])
        ended.wait()
        proves("0ther", [ended.pid, None])
        self.refused(named)
        role_holder._place().unlink()
        self.refused(named)

    def test_the_proven_session_decides_under_each_name_and_after_a_new_start(self):
        ended = subprocess.Popen(["true"])
        ended.wait()
        for name, session, kept in (("plum", "0rch-made-up", [*own_process()]), (None, "0rch-made-up", [*own_process()]), ("plum", "0ld-made-up", [*own_process()]), ("Orchestrator", "0rch-made-up", [ended.pid, 1])):
            with self.subTest(name=name, session=session, kept=kept):
                proves(session, kept)
                code, said = self.decide(entries=self.listed(name))
                self.assertEqual(code, 0, said)
                self.assertIn("\nSession: Orchestrator (0rch-mad)\n", said)

    def test_the_process_and_the_session_of_the_command_both_have_to_be_the_orchestrator(self):
        self.refused(NOT_PROVEN.format(who="an unregistered session", step="NAME"), environ={})
        self.refused(NOT_PROVEN.format(who="an unregistered session", step="NAME"), environ={"CLAUDE_CODE_SESSION_ID": "0ther"})
        self.refused(NOT_PROVEN.format(who="the session named 'Orchestrator'", step="Orchestrator"), entries=self.listed(pid=1))
        for who in (caller.Caller(), caller.Caller(person=True), caller.Caller(process=(1, seat.started(1)))):
            with self.subTest(who=who):
                self.who = who
                self.refused(NOT_PROVEN.format(who="the session named 'Orchestrator'", step="Orchestrator"))
        self.who = caller.Caller(codex_or_copilot=True)
        self.refused("steer decide does not run in a Codex or Copilot session")

    def test_a_proof_that_cannot_be_read_decides_nothing_and_names_the_file_or_the_session(self):
        for text in ("{", "[]", '{"id": 5, "process": []}', '{"id": "0rch-made-up"', '{"id": "0rch-made-up", "process": "x"}', '{"process": []}'):
            with self.subTest(text=text):
                role_holder._place().write_text(text)
                self.refused(f"cannot read {role_holder._place()}")
        for session in ("0rch-made-up", "0ther-made-up"):
            proves(session, [1, None])
            self.refused(f"STEER-IT cannot tell if the Orchestrator {session[:8]} still runs in process 1")
            proves(session, [1, 5])
            with mock.patch.object(seat, "started", return_value=None), mock.patch.object(seat, "gone", return_value=False):
                self.refused(f"STEER-IT cannot tell if the Orchestrator {session[:8]} still runs in process 1")
        with mock.patch.object(claude, "_entries", side_effect=SourceError("claude agents --json failed")):
            self.refused("claude agents --json failed", entries=None)

    def test_item_classes(self):
        self.refused("unknown item 'merge'; name one of: ci-edit,", item="merge")
        self.refused("steer decide refuses 'deploy': it is an item the person approves in the orchestrator window", item="deploy")
        self.refused("steer decide refuses 'gate-bypass' without --council: name the council run", item="gate-bypass")
        code, text = self.decide(item="gate-bypass", council="run-7: 3 of 3 for")
        self.assertEqual(code, 0)
        self.assertIn("\nCouncil run: run-7: 3 of 3 for\nGood for one use", text)

    def test_a_local_test_set_is_refused(self):
        self.refused("steer decide refuses --proof: it names a local test set (a made-up local set); a decision never orders one", proof="uv run pytest tests")

    def test_risks_must_map_to_a_check_line(self):
        self.refused("steer decide refuses --risk: risk 'red CI' maps to no check line of the action; add 'gh run watch' as a line of --action", risk=["red CI => gh run watch"])
        self.refused("risk 'no check' names no check", risk=["no check"])
        code, text = self.decide(action=ACTION + "\ngh run watch", risk=["red CI => gh run watch"], fact=["made-up fact"])
        self.assertEqual(code, 0)
        self.assertIn("\nRisks and their checks:\n- risk: red CI; check: gh run watch\nReason: made-up\nFacts it rests on:\n- made-up fact\n", text)

    def test_a_push_to_a_pull_request_needs_its_head(self):
        action = "git push origin fix-7\nfor PR 7"
        self.refused("steer decide refuses a push to pull request 7 without --pr-head: run gh pr view 7 --json headRefName", action=action)
        self.refused("steer decide refuses the push of fix-7: pull request 7 has the head branch other", action=action, pr_head="other")
        code, text = self.decide(action=action, pr_head="fix-7")
        self.assertEqual(code, 0)
        self.assertIn("\nPull request head: fix-7\n", text)


class DecideRepository(DecideAndVoid):
    refused = DecideText.refused

    def test_landing_and_prose_are_refused_before_the_text_checks(self):
        self.refused("steer decide refuses basicly worktree merge: basicly no longer lands a branch", action="basicly worktree merge lane-7", reason=" ")
        self.refused("steer decide refuses --action line 2: its first word 'the' is not a command on PATH: 'the head is green'", action=ACTION + "\nthe head is green")
        self.refused("steer decide refuses --action line 1: gh pr merge --help exits 1 in /made-up", probe=lambda argv, folder: 1)
        self.refused("steer decide refuses git revert -m 1 abc123: --action does not name the full id of parent 1", action="git revert -m 1 abc123")

    def test_the_premise_and_the_commit_dry_run_come_before_the_text_checks(self):
        merged = json.dumps({"state": "MERGED", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": []})
        self.refused("steer decide refuses the merge of pull request 7: it is merged, not open", read=lambda argv, folder: decide_premise.Done(0, merged, ""), reason=" ")
        code, said = self.decide(action="gh pr view 7\ngit commit -m Bad", reason=" ")
        self.assertEqual((code, said), (1, "steer decide: no commit-msg checks in /made-up; the message is not dry-run\nsteer: steer decide refuses an incomplete message; give --reason\n"))

    def test_the_git_diff_hash_is_written_into_the_decision(self):
        with tempfile.TemporaryDirectory() as made:
            lane = Path(made)
            env = {**{key: value for key, value in os.environ.items() if not key.startswith("GIT_")}, "GIT_AUTHOR_NAME": "made-up", "GIT_AUTHOR_EMAIL": "made-up@example.invalid", "GIT_COMMITTER_NAME": "made-up", "GIT_COMMITTER_EMAIL": "made-up@example.invalid"}
            for args in (["init", "-q"], ["add", "plum.txt"], ["commit", "-q", "-m", "one"]):
                if args[0] == "add":
                    (lane / "plum.txt").write_text("one\n")
                subprocess.run(["git", *args], cwd=lane, env=env, check=True)
            (lane / "plum.txt").write_text("two\n")
            out = subprocess.run(["git", "diff", "--", "plum.txt"], cwd=lane, env=env, capture_output=True, check=True).stdout
            self.refused("steer decide needs --git-diff FILE and --git-diff-in LANE together", git_diff="plum.txt", reason=" ")
            code, text = self.decide(git_diff="plum.txt", git_diff_in=lane)
        self.assertEqual(code, 0, text)
        self.assertIn(f"\n{ACTION}\nExact diff (sha256 {hashlib.sha256(out).hexdigest()}), the output of: git diff -- plum.txt | sha256sum\nRun that command in the lane;", text)
        said, _ = decision.check(self.written[0][1], "plum-4", "orchard", ACTION, self.notes, NOW)
        self.assertTrue(said.startswith("accepted decision for plum-4 in orchard"))


if __name__ == "__main__":
    unittest.main()
