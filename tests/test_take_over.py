import contextlib
import io
import json
import os
from unittest import mock

from steer_it import caller, delivery, entries, guard, move, own_tab, ready, restart, role_holder, seat, seen, take_over
from steer_it.session import SourceError
from tests.test_move import IDENTITY
from tests.test_own_tab import OwnTab


class TakeOver(OwnTab):
    def setUp(self):
        super().setUp()
        (self.root / ".git").mkdir()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("version = 1\n")

    def take(self, *answers, role="orchestrator", person=True):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(restart.sys, "stdin", mock.Mock(isatty=lambda: person)), mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = restart.take("plum", role=role)
        return code, out.getvalue(), err.getvalue()

    def as_agent(self, role):
        name = f"caller-{role}"
        old = entries.read(name)
        ticket = entries.again(name) if old and entries.state(old) == entries.ENDED else None
        if not old:
            ticket = entries.add(name, tool="claude", folder=str(self.root), role=role)
        if ticket:
            entries.enter(*ticket)
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.patched(restart.resolver, "workspace", return_value=self.root)

    def answers(self, err):
        code = err.partition("steer ready ")[2][:8]
        pid = entries.read("plum")["process"]["pid"] if entries.read("plum") else self.pid
        with mock.patch.object(caller, "find", return_value=caller.Caller(process=(pid, seat.started(pid)))), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return ready.answer(code)

    def taken(self, role="orchestrator"):
        self.pid = self.window_in_tab()
        self.assertEqual(self.take("y", role=role)[::2], (0, ""))
        entry = entries.read("plum")
        self.settles(entry["process"]["pid"])
        return entry

    def settles(self, pid):
        self.status(pid, move._began(pid))
        self.turn(mock.Mock(pid=pid))

    def test_a_person_takes_over_a_session_and_its_process_holds_the_role(self):
        entry = self.taken()
        process = (entry["process"]["pid"], entry["process"]["began"])
        self.assertEqual((entries.state(entry), entry["role"], entry["conversation"], entry["number"]), (entries.RUNS, "orchestrator", IDENTITY, 1))
        self.assertEqual(role_holder.who(process)["name"], "plum")
        ((_, *words),) = self.tab_calls()
        settings = json.loads(words[words.index("--settings") + 1])
        self.assertEqual(words[:2], ["--resume", IDENTITY])
        self.assertIn("--name=plum", words)
        self.assertEqual(settings["env"]["BASICLY_TRACKER_SESSION"], "plum")
        self.assertTrue({"SessionStart", "UserPromptSubmit", "Stop", "PreToolUse"} <= settings["hooks"].keys())
        self.assertNotIn(entry["key"] or "no key", " ".join(words))

    def test_only_the_proven_orchestrator_takes_over_and_never_another_orchestrator(self):
        self.pid = self.window_in_tab()
        self.patched(caller, "find", return_value=caller.Caller(process=(os.getpid(), seat.started(os.getpid()))))
        self.assertIn("only a person in a terminal, or the Orchestrator", self.take(role="worker", person=False)[2])
        for role in ("worker", "overseer"):
            self.as_agent(role)
            with self.subTest(role):
                self.assertIn("only a person in a terminal, or the Orchestrator", self.take(role="worker", person=False)[2])
            entries.place(f"caller-{role}").unlink()
        self.as_agent("orchestrator")
        self.assertIn("cannot take over another Orchestrator", self.take(role="orchestrator", person=False)[2])
        self.assertIsNotNone(move._began(self.pid) or None)
        self.assertIsNone(entries.read("plum"))

    def test_the_orchestrator_takes_over_a_worker_after_its_answer(self):
        self.pid = self.window_in_tab()
        self.screen.return_value = ("─────\n ❯ \n─────\n  ", True)
        self.as_agent("orchestrator")
        code, _, err = self.take(role="worker", person=False)
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.take(role="worker", person=False)
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual((entries.read("plum")["role"], entries.state(entries.read("plum"))), ("worker", entries.RUNS))

    def test_the_overseer_restarts_the_orchestrator_after_its_answer(self):
        first = self.taken()
        self.as_agent("overseer")
        code, _, err = self.run_it(person=False)
        self.assertEqual((code, len(self.tab_calls())), (1, 1))
        self.assertIn("nothing ended yet", err)
        self.assertEqual(self.run_it(person=False)[0], 1)
        self.assertEqual(self.answers(err), 1)
        code, _, err = self.run_it(person=False)
        self.assertEqual(self.answers(err), 0)
        code, out, err = self.run_it(person=False)
        self.assertEqual((code, err), (0, ""), out)
        now = entries.read("plum")
        self.assertEqual((now["number"], now["role"], entries.state(now)), (2, "orchestrator", entries.RUNS))
        self.assertNotEqual(now["process"], first["process"])
        self.assertEqual(self.tab_calls()[0][1:], self.tab_calls()[1][1:])
        self.assertNotIn("came back without", out)
        self.assertNotIn("cannot see", out)

    def test_a_worker_restarts_nothing(self):
        self.taken()
        self.as_agent("worker")
        self.assertIn("only a person in a terminal, the Orchestrator or the Overseer can restart", self.run_it(person=False)[2])

    def test_typed_text_or_an_unreadable_line_ends_nothing(self):
        entry = self.taken()
        self.as_agent("overseer")
        self.answers(self.run_it(person=False)[2])
        for screen in (("", False), delivery.Refused("no screen")):
            self.screen.side_effect = [screen] * 9 if isinstance(screen, tuple) else screen
            code, _, err = self.run_it(person=False)
            with self.subTest(screen=screen):
                self.assertEqual(code, 1)
                self.assertIn("text that was typed and not sent", err)
        self.assertEqual(entries.state(entries.read("plum")), entries.RUNS)
        self.assertEqual(entries.read("plum"), entry)

    def test_a_kill_between_the_end_and_the_new_start_opens_it_once(self):
        self.taken()
        with mock.patch.object(own_tab, "not_free", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_it("y")
        self.assertEqual(entries.state(entries.read("plum")), "ended, not opened again")
        self.assertEqual(len(self.tab_calls()), 1)
        code, out, err = self.run_it()
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("It goes on now with the same conversation in its tab", out)
        self.assertEqual((entries.state(entries.read("plum")), entries.read("plum")["number"], len(self.tab_calls())), (entries.RUNS, 2, 2))
        self.settles(entries.read("plum")["process"]["pid"])
        self.run_it("n")
        self.assertEqual((len(self.tab_calls()), self.notes()), (2, []))

    def test_a_late_command_of_a_killed_start_opens_nothing(self):
        ticket = entries.add("plum", tool="claude", folder=str(self.root))
        entries.give_up(ticket)
        given, err = json.dumps({"id": "x", "folder": str(self.root), "options": [], "ticket": ticket}).encode(), io.StringIO()
        with mock.patch.object(own_tab, "_taken", return_value=given), mock.patch.object(os, "chdir"), mock.patch.object(os, "execvp") as runs, contextlib.redirect_stderr(err):
            self.assertEqual(own_tab.go_on(self.root / "pipe"), 1)
        runs.assert_not_called()

    def test_a_takeover_that_ends_nothing_leaves_no_open_entry(self):
        self.window_in_tab()
        with mock.patch.object(restart, "_end", side_effect=SourceError("it still runs")):
            self.assertEqual(self.take("y")[0], 1)
        self.assertEqual(entries.state(entries.read("plum")), entries.CLOSED)

    def test_a_second_orchestrator_is_refused(self):
        self.window_in_tab()
        entries.add("other", tool="claude", folder=str(self.root), role="orchestrator")
        code, _, err = self.take("y")
        self.assertEqual((code, self.tab_calls()), (1, []))
        self.assertIn("other holds the role orchestrator already", err)

    def test_the_options_keep_what_the_session_had(self):
        given = ["--model", "small", "--settings", json.dumps({"env": {"A": "b"}, "hooks": {"Stop": [{"own": 1}]}}), "--append-system-prompt", "say sesame", "--strict-mcp-config"]
        with mock.patch.object(take_over.role, "task", return_value={"agent": "overseer"}):
            words = take_over.options(given, "overseer", str(self.root))
            again = take_over.options(words, "overseer", str(self.root))
        self.assertEqual(sorted(words), sorted(again))
        settings = json.loads(words[1])
        self.assertEqual((settings["env"], settings["hooks"]["Stop"][0], len(settings["hooks"]["Stop"])), ({"A": "b"}, {"own": 1}, 2))
        for part in ("small", "say sesame", "--strict-mcp-config", "overseer"):
            self.assertIn(part, words)

    def test_the_guard_of_the_overseer_lets_it_answer_and_nothing_more(self):
        self.assertTrue(guard._steer_it(["ready", "0a1b2c3d"], self.root))
        for words in (["ready"], ["ready", "--help"], ["ready", "0a1b2c3d", "x"], ["move", "plum", "--role", "overseer"]):
            with self.subTest(words):
                self.assertFalse(guard._steer_it(words, self.root))


for name in [each for each in dir(OwnTab) if each.startswith("test_")]:
    setattr(TakeOver, name, None)
del OwnTab


if __name__ == "__main__":
    import unittest

    unittest.main()
