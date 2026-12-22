import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import brief, claude, cli, goal, goal_request, goal_set, report, resolver
from steer_it.session import SourceError

NOW = datetime(2026, 11, 29, 18, 30, tzinfo=UTC)
DAY = "2026-11-29"
GOAL = "deliver the goal command (acme-51.2)"
PROOF = "gh pr list --repo owner/orchard --state merged"
ORCH_DIGEST = "58b96614c9317135650f7d6028ede8b07673d47a37e6f3c5fe4fb10992d685d7"
ORCH_DIGEST_OF_A_REPLACEMENT = "bc7e31a4cd9ed2c726df6ff67a6cf8f454d2f747bb6966158350f1de2573d6ff"
GOALS = "## Context\nOne goal.\n\n## Repository goals\n\n- orchard: ship it (anchor: acme-50)\n\n## Principles\n\n- see acme-60 (anchor: acme-60)\n"
SETTINGS = 'version = 1\n\n[goal]\nrecord = "acme-9"\nconfirm = "bin/confirm"\n\n[[project]]\npath = "orchard"\n'
PLAIN = 'version = 1\n\n[[project]]\npath = "orchard"\n'
ANCHORS = ". Name a record under an anchor of acme-9 in --goal; the anchors are acme-50"


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "acme"
        for path in (".git", ".steer-it", "bin", "orchard/.git"):
            (self.root / path).mkdir(parents=True)
        self.settings(SETTINGS)
        self.confirm = self.root / "bin" / "confirm"
        self.confirm.write_text("made-up")
        self.confirm.chmod(0o755)
        (self.root / "orchard" / ".basicly-tracker.toml").write_text('prefix = "plum"\n')
        self.records = {
            "acme-9": {"fields": {"description": GOALS}},
            "acme-50": {"ancestors": []},
            "acme-51.2": {"ancestors": [{"id": "acme-51"}, {"id": "acme-50"}]},
            "acme-60": {"ancestors": []},
            "plum-4": {"ancestors": [{"id": "acme-50"}]},
        }
        self.notes, self.ran, self.reply, self.code = [], [], {}, 0
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")}
        case = self

        class Ledger:
            def __init__(self, root):
                self.prefix = {case.root: "acme", case.root / "orchard": "plum"}[root]

            def active(self):
                return [{"record": "acme-1", "fields": {"title": "orchestration-record: acme"}}]

            def show(self, name):
                if name == "acme-1":
                    return {"comment_log": list(case.notes)}
                if name not in case.records or not name.startswith(self.prefix):
                    raise SourceError("no such record")
                return case.records[name]

            def comment(self, name, text):
                case.notes.append({"id": f"{name}#ev-{len(case.notes) + 1}", "text": text})

        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name, "CLAUDE_CODE_SESSION_ID": "0rch-made-up"}, clear=True),
            mock.patch.object(goal, "Ledger", Ledger),
            mock.patch.object(goal_set, "_now", return_value=NOW),
            mock.patch.object(goal_set.subprocess, "run", side_effect=self.run_program),
            mock.patch.object(report, "_scanner", return_value=lambda line: None),
            mock.patch.object(claude, "_entries", side_effect=lambda: [{"sessionId": "0rch-made-up", "name": self.name}]),
            mock.patch.object(Path, "cwd", return_value=self.root),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.name = "Orchestrator"

    def settings(self, text):
        (self.root / resolver.FILE).write_text(text)

    def run_program(self, argv, **options):
        self.ran.append((argv, options.get("cwd")))
        if argv[0] != str(self.confirm):
            return subprocess.CompletedProcess(argv, self.code, "", "")
        reply = {"state": "confirmed", "digest": argv[argv.index("--digest") + 1], "source": "made-up-board", "at": "2026-11-29T18:29:00+00:00", "words": "yes, this goal", **self.reply}
        return subprocess.CompletedProcess(argv, self.code, json.dumps(reply), "the board is down")

    def steer_it(self, action, *flags, text=GOAL, proof=PROOF, code=0):
        output, errors = io.StringIO(), io.StringIO()
        argv = ["steer-it", "goal", action, "--repo", "orchard", "--goal", text, "--proof", proof, *flags]
        with mock.patch("sys.argv", argv), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), code, errors.getvalue())
        return output.getvalue() + errors.getvalue()

    def refused(self, why, action="set", *flags, **changes):
        before = list(self.notes)
        self.assertIn(why, self.steer_it(action, *flags, code=1, **changes))
        self.assertEqual(self.notes, before)

    def lines(self, number=0):
        return self.notes[number]["text"].splitlines()


class Check(Case):
    def test_check_prints_the_digest_of_orch_and_writes_nothing(self):
        said = self.steer_it("check", text=f" {GOAL} ").splitlines()
        self.assertEqual(said[:2], [f"goal check passed for orchard on {DAY}; no goal was written", f"Digest: {ORCH_DIGEST}"])
        self.assertEqual((self.notes, self.ran), ([], []))

    def test_check_of_a_replacement_prints_the_digest_of_orch_and_names_the_event(self):
        self.steer_it("set")
        self.refused("orchard has a goal of today (acme-1#ev-1)", "check")
        said = self.steer_it("check", "--replace").splitlines()
        self.assertEqual(said[:2], [f"goal check passed for orchard on {DAY} replaces acme-1#ev-1; no goal was written", f"Digest: {ORCH_DIGEST_OF_A_REPLACEMENT}"])
        self.assertEqual(len(self.notes), 1)

    def test_a_bad_proof_is_refused_by_check_and_set(self):
        for proof, why in (
            ("true orchard", "starts with true"),
            ("echo orchard", "starts with echo"),
            ("git -C orchard status; true", "shell operator"),
            ("git -C orchard log | head", "shell operator"),
            ("git -C orchard log $(id)", "shell operator"),
            ("ls orchard", "runs ls"),
            ("orchard/git status orchard", "runs orchard/git"),
            ("git -C other status", "does not name the repository orchard"),
            ("git -C /srv/work/orchard status", "absolute path"),
            ("git --git-dir=~/orchard status", "absolute path"),
            ("git -C 'orchard status", "does not parse"),
            ("", "--proof needs one line"),
        ):
            for action in ("check", "set"):
                with self.subTest(proof=proof, action=action):
                    self.refused(why, action, proof=proof)
        self.assertEqual(self.ran, [])

    def test_a_goal_text_is_one_line_of_at_most_600_characters(self):
        for text in (" ", "deliver acme-50\nnow", "deliver acme-50" + chr(0x2028) + "Proof: x", "acme-50 " + "x" * 593):
            self.refused("--goal needs one line of 1 to 600 characters", "check", text=text)
        self.steer_it("check", text="acme-50 " + "x" * 592)

    def test_the_project_is_a_repository_of_the_workspace(self):
        for name, why in (("a b", "--repo 'a b' is not a project name; run: steer goal set --repo NAME"), ("fig", "--repo fig: it is not a git repository of the workspace")):
            self.refused(why, "check", "--repo", name, proof="git -C fig log")

    def test_only_the_orchestrator_session_runs_it(self):
        self.name = "plum"
        for action in ("check", "set"):
            self.refused(f"steer goal {action} runs only in the session named Orchestrator; this is the session named 'plum'", action)
        self.assertEqual(self.ran, [])

    def test_a_missing_setting_names_the_workspace_file_and_the_line_to_write(self):
        why = '.steer-it/workspace.toml has no goal record. Write record = "ID" under [goal]'
        self.settings(SETTINGS.replace('record = "acme-9"\n', ""))
        for action in ("check", "set"):
            self.refused(why, action)
        self.settings(PLAIN)
        self.refused(why, "set", "--by-orchestrator")
        outside = self.root.parent / "confirm"
        outside.write_text("made-up")
        outside.chmod(0o755)
        self.settings(SETTINGS.replace("bin/confirm", "../confirm"))
        self.refused("../confirm is not a program inside the workspace")
        self.settings(SETTINGS)
        self.confirm.chmod(0o644)
        self.refused("bin/confirm is not a program inside the workspace")


class Set(Case):
    def test_a_confirmed_goal_is_written_and_steer_it_reads_it_as_the_goal_of_today(self):
        self.steer_it("set")
        self.assertEqual(self.ran, [([str(self.confirm), "goal", "--repo", "orchard", "--day", DAY, "--goal", GOAL, "--proof", PROOF, "--digest", ORCH_DIGEST], None)])
        self.assertEqual(self.lines(), [
            f"[goal {DAY} orchard]", f"Goal: {GOAL}", f"Proof: {PROOF}", f"Digest: {ORCH_DIGEST}",
            "Confirmed: made-up-board at 2026-11-29T18:29:00+00:00", "Words: yes, this goal",
        ])
        self.assertEqual(goal.goal_repos(self.notes, DAY), {"orchard"})
        self.assertEqual(brief.goals(self.notes, DAY), [f"- orchard: {GOAL} | proof: {PROOF} | state: set"])

    def test_an_answer_that_is_no_confirmation_writes_nothing(self):
        self.reply = {"state": "pending"}
        self.assertIn("the owner has not confirmed this goal yet", self.steer_it("set", code=2))
        self.assertEqual(self.notes, [])
        for reply, why in (
            ({"state": "refused"}, "the owner refused this goal"),
            ({"digest": "0" * 64}, "the digest differs"),
            ({"state": "maybe"}, "the state 'maybe'"),
            ({"state": ["confirmed"]}, "the state ['confirmed']"),
            ({"extra": 1}, "exactly the keys"),
            ({"words": " "}, "no usable words"),
            ({"words": "yes" + chr(0x2028) + "Proof: git -C orchard push"}, "no usable words"),
            ({"at": "soon"}, "the time 'soon'"),
            ({"source": 5}, "no usable source"),
        ):
            with self.subTest(reply=reply):
                self.reply = reply
                self.refused(why)

    def test_a_confirmation_program_that_fails_writes_nothing(self):
        self.code = 3
        self.refused("exited 3: the board is down; no goal was written")
        for error, why in ((OSError(8, "Exec format error"), "cannot start: Exec format error"), (subprocess.TimeoutExpired("confirm", 30), "gave no answer in 30 seconds")):
            with mock.patch.object(goal_set.subprocess, "run", side_effect=error):
                self.refused(why)
        with mock.patch.object(goal_set.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "not json", "")) as run:
            self.refused("no goal was written")
            self.assertEqual(run.call_args.kwargs["timeout"], 30)
            run.return_value.stdout = "[" * 100_000
            self.refused("no goal was written")

    def test_a_missing_scanner_refuses_before_the_owner_is_asked(self):
        with mock.patch.object(report, "_scanner", side_effect=SourceError("the scanner is missing")):
            self.refused("the scanner is missing")
        self.assertEqual(self.ran, [])

    def test_one_goal_a_day_and_a_replacement_names_the_event(self):
        self.refused("orchard has no goal of today to replace", "set", "--replace")
        self.steer_it("set")
        self.refused("orchard has a goal of today (acme-1#ev-1)", text="a new goal (acme-50)")
        self.steer_it("set", "--replace", text="a new goal (acme-50)")
        argv = self.ran[-1][0]
        self.assertEqual(argv[argv.index("--replaces") + 1], "acme-1#ev-1")
        self.assertEqual(self.lines(1)[:2], [f"[goal {DAY} orchard replaces acme-1#ev-1]", "Goal: a new goal (acme-50)"])

    def test_a_scanner_hit_or_a_text_over_the_tracker_limit_writes_nothing(self):
        with mock.patch.object(report, "_scanner", return_value=lambda line: "made-up-rule" if "Words" in line else None):
            self.refused("the secret scanner flags this text (made-up-rule)")
        wide = chr(0x4E16)
        self.reply = {"words": wide * 600, "source": wide * 600}
        self.refused("over the tracker limit of 4096 bytes", text="acme-50 " + wide * 300)


class Anchors(Case):
    def test_a_goal_under_no_anchor_is_refused_and_the_anchors_are_named(self):
        for action in ("check", "set"):
            for text, why in (
                ("deliver the end-to-end parser", "the goal names no record"),
                ("deliver acme-60", "acme-60 is not under an anchor of acme-9 (acme-50)"),
                ("deliver acme-50 and acme-60", "acme-60 is not under an anchor of acme-9 (acme-50)"),
                ("deliver acme-77", "acme-77 cannot be read in its ledger"),
            ):
                with self.subTest(action=action, text=text):
                    self.refused(f"steer goal {action} refuses orchard: {why}{ANCHORS}", action, text=text)
        self.assertEqual(self.ran, [])

    def test_a_record_of_the_workspace_or_of_a_project_under_an_anchor_passes(self):
        for text in ("deliver acme-50", "deliver acme-51.2", "deliver plum-4"):
            self.steer_it("check", text=text)

    def test_a_goal_record_without_anchors_or_that_cannot_be_read_is_refused(self):
        self.records["acme-9"] = {"fields": {"description": "no goals"}}
        self.refused("steer goal set refuses orchard: acme-9 names no anchor")
        del self.records["acme-9"]
        self.refused("steer goal set refuses orchard: acme-9 cannot be read (no such record)")


class ByOrchestrator(Case):
    def test_the_orchestrator_confirms_a_goal_under_an_anchor_without_the_program(self):
        self.settings(SETTINGS.replace('confirm = "bin/confirm"\n', ""))
        for text, why in (("deliver acme-60", "acme-60 is not under an anchor of acme-9 (acme-50)"), ("deliver it", "the goal names no record"), ("deliver acme-77", "acme-77 cannot be read in its ledger")):
            self.refused(f"steer goal set --by-orchestrator refuses orchard: {why}{ANCHORS}", "set", "--by-orchestrator", text=text)
        self.steer_it("set", "--by-orchestrator", text="deliver acme-51.2 under acme-50")
        self.assertEqual(self.ran, [])
        self.assertEqual(self.lines()[4:], [f"Confirmed: Orchestrator (0rch-mad) at {NOW.isoformat()}", "Words: every record is under an anchor of acme-9: acme-51.2 (acme-50), acme-50"])
        self.steer_it("set", "--by-orchestrator", "--replace", text="deliver acme-50")
        self.assertEqual(self.ran, [])
        self.assertEqual(self.lines(1)[0], f"[goal {DAY} orchard replaces acme-1#ev-1]")

    def test_the_orchestrator_replaces_a_goal_of_the_owner_only_when_its_proof_passes(self):
        self.steer_it("set")
        self.ran.clear()
        self.code = 1
        again = ("set", "--by-orchestrator", "--replace")
        self.refused("does not replace acme-1#ev-1, a goal the owner confirmed: its proof exited 1", *again)
        self.code = 0
        self.steer_it(*again)
        self.assertEqual(self.ran, [(PROOF.split(), self.root)] * 2)
        self.assertTrue(self.lines(1)[5].endswith(f"; replaces a goal of the owner whose proof exited 0: {PROOF}"))
        self.notes[:] = [{"id": "acme-1#ev-1", "text": f"[goal {DAY} orchard]\nGoal: g\nProof: true"}]
        self.refused("its proof is no valid gh, git or basicly command", *again)


class Owner(Case):
    def setUp(self):
        super().setUp()
        self.settings(PLAIN)
        self.said, self.asked = "yes", []
        for name, stub in (("terminal", lambda: self.screen), ("ask", lambda question: self.asked.append(question) or self.said)):
            patch = mock.patch.object(goal_request, name, side_effect=stub)
            patch.start()
            self.addCleanup(patch.stop)
        self.screen = True

    def session(self, **variables):
        for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(name, None)
        os.environ.update(variables)

    def confirm_it(self, code=0):
        self.session()
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["steer-it", "goal", "confirm"]), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), code, errors.getvalue())
        return output.getvalue() + errors.getvalue()

    def requests(self):
        return sorted(self.root.parent.glob("steer-it/**/goals/*.json"))

    def test_each_tool_asks_and_only_the_owner_writes_the_goal(self):
        for variable, tool in (("CLAUDE_CODE_SESSION_ID", "claude"), ("CODEX_THREAD_ID", "codex"), ("COPILOT_AGENT_SESSION_ID", "copilot")):
            with self.subTest(tool=tool):
                self.notes.clear()
                self.session(**{variable: "0rch-made-up"})
                self.assertIn("The owner runs this in a terminal in the workspace: steer goal confirm", self.steer_it("set", code=2))
                self.assertEqual((self.notes, self.asked), ([], []))
                self.assertEqual([place.stem for place in self.requests()], [ORCH_DIGEST])
                self.assertIn(f"Asked by: {tool} session 0rch-mad", self.confirm_it())
                self.assertEqual(self.lines(), [
                    f"[goal {DAY} orchard]", f"Goal: {GOAL}", f"Proof: {PROOF}", f"Digest: {ORCH_DIGEST}",
                    f"Confirmed: the owner in a terminal at {NOW.isoformat()}", "Words: yes",
                ])
                self.assertEqual(self.requests(), [])
                self.session(**{variable: "0rch-made-up"})
                self.assertIn("orchard has this goal today already (acme-1#ev-1). the owner in a terminal", self.steer_it("set"))
                self.assertEqual(len(self.notes), 1)
                self.asked.clear()

    def test_a_coding_agent_and_a_run_without_a_terminal_cannot_confirm(self):
        self.steer_it("set", code=2)
        for variable in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            self.session(**{variable: "1"})
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(goal_set.confirm(), 1)
            self.assertIn("refuses inside a coding agent", errors.getvalue())
        self.screen = False
        self.assertIn("it needs a terminal", self.confirm_it(code=1))
        self.refused("it needs a terminal")
        self.assertEqual((self.notes, self.asked, len(self.requests())), ([], [], 1))

    def test_no_refuses_the_goal_and_another_word_leaves_it_waiting(self):
        self.steer_it("set", code=2)
        self.said = "maybe"
        self.assertIn("still waits", self.confirm_it(code=2))
        self.said = "no"
        self.assertIn("you refused the goal for orchard", self.confirm_it())
        self.assertIn("No goal waits for you in acme", self.confirm_it())
        self.session(CODEX_THREAD_ID="0rch-made-up")
        self.steer_it("set", code=2, text="another goal")
        self.session(CLAUDE_CODE_SESSION_ID="0rch-made-up")
        self.refused("the owner refused this goal")
        self.assertEqual(self.notes, [])

    def test_a_changed_request_is_refused_and_writes_nothing(self):
        for change, why in (({"goal": "drop the orchard"}, "does not match its digest"), ({"proof": "true orchard"}, "starts with true"), ({"goal": f"{GOAL}{chr(0x202E)}"}, "characters that a terminal does not show")):
            with self.subTest(change=change):
                self.session(CODEX_THREAD_ID="0rch-made-up")
                self.steer_it("set", code=2)
                place = self.requests()[0]
                found = json.loads(place.read_text()) | change
                found["digest"] = goal_set.digest("orchard", DAY, found["goal"], PROOF, "") if chr(0x202E) in found["goal"] else found["digest"]
                place.unlink()
                place.with_name(f"{found['digest']}.json").write_text(json.dumps(found))
                self.assertIn(why, self.confirm_it(code=1))
                self.assertEqual((self.notes, self.asked, self.requests()), ([], [], []))

    def test_the_owner_sets_and_replaces_a_goal_in_a_terminal(self):
        self.session()
        self.assertNotIn("Asked by", self.steer_it("set"))
        self.assertIn(f"Replaces: {GOAL}", self.steer_it("set", "--replace", text="a new goal"))
        self.assertEqual(self.lines(1)[:2], [f"[goal {DAY} orchard replaces acme-1#ev-1]", "Goal: a new goal"])
        self.said = "no"
        self.refused("you refused the goal", "set", "--replace", text="a third goal")

    def test_a_request_of_another_day_or_workspace_does_not_wait(self):
        self.steer_it("set", code=2)
        self.assertEqual(goal_request.lines(DAY), ["1 goal waits for you: steer goal confirm"])
        self.assertEqual(goal_request.lines("2026-11-30"), [])
        place = self.requests()[0]
        found = json.loads(place.read_text())
        place.write_text(json.dumps(found | {"asked_by": f"{chr(27)}[2J{chr(27)}[31mthe owner"}))
        self.said = ""
        self.assertNotIn(chr(27), self.confirm_it(code=2))
        self.said = "yes"
        place.write_text(json.dumps(found | {"root": "made-up"}))
        self.assertIn("No goal waits", self.confirm_it())
        place.write_text(json.dumps(found | {"day": "2026-11-28"}))
        self.assertIn("No goal waits", self.confirm_it())
        self.assertEqual(self.requests(), [])

    def test_a_goal_record_still_holds_the_goal_to_its_anchors(self):
        self.settings(SETTINGS.replace('confirm = "bin/confirm"\n', ""))
        self.refused(f"steer goal set refuses orchard: acme-60 is not under an anchor of acme-9 (acme-50){ANCHORS}", text="deliver acme-60")
        self.steer_it("set", code=2)
        self.confirm_it()
        self.assertEqual(len(self.notes), 1)


if __name__ == "__main__":
    unittest.main()
