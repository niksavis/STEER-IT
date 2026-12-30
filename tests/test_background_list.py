import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import background_list, bring, control, copilot_list, entries, role_holder, seen


class Background(unittest.TestCase):
    def setUp(self) -> None:
        place = tempfile.TemporaryDirectory(prefix="steer-it-background-")
        self.addCleanup(place.cleanup)
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("HERDR", "XDG_", "STEER", "CLAUDE"))}
        there = mock.patch.dict(os.environ, kept | {"HOME": place.name, "XDG_STATE_HOME": f"{place.name}/state"}, clear=True)
        there.start()
        self.addCleanup(there.stop)
        self.shown: dict[str, int] = {}
        listed = mock.patch.object(role_holder.claude, "_entries", side_effect=lambda *_: [{"sessionId": session, "pid": pid} for session, pid in self.shown.items()])
        listed.start()
        self.addCleanup(listed.stop)
        self.root = Path(place.name)

    def session(self, conversation: str) -> subprocess.Popen:
        one = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL)
        self.addCleanup(self.end, one)
        self.shown[conversation] = one.pid
        return one

    def end(self, one: subprocess.Popen) -> None:
        one.kill()
        one.wait()
        self.shown = {session: pid for session, pid in self.shown.items() if pid != one.pid}

    def begin(self, name: str, conversation: str) -> str:
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            background_list.begin(name, conversation)
        return said.getvalue()

    def who(self, one: subprocess.Popen) -> tuple[str, str] | None:
        found = role_holder.who((one.pid, entries.process(one.pid)["began"]))
        return found and (found["name"], found["conversation"])

    def event(self, one: subprocess.Popen, conversation: str) -> None:
        vendor = (one.pid, entries.process(one.pid)["began"], "claude")
        with mock.patch.object(seen, "vendor_process", return_value=vendor):
            background_list.at_event({"hook_event_name": "UserPromptSubmit", "session_id": conversation})


class Entry(Background):
    def test_the_session_is_proven_and_holds_no_role(self) -> None:
        one = self.session("oak")
        self.assertEqual(self.begin("CHIEF", "oak"), "")
        self.assertEqual(self.who(one), ("CHIEF", "oak"))
        self.assertIsNone(entries.read("CHIEF")["role"])

    def test_a_session_without_a_process_is_told_and_leaves_the_name_free(self) -> None:
        self.assertIn("CHIEF runs, but it takes no messages of other sessions", self.begin("CHIEF", "oak"))
        one = self.session("elm")
        self.assertEqual((self.begin("CHIEF", "elm"), self.who(one)), ("", ("CHIEF", "elm")))

    def test_a_name_that_runs_is_not_taken_from_its_session(self) -> None:
        one = self.session("oak")
        self.begin("CHIEF", "oak")
        self.session("elm")
        self.assertIn("CHIEF runs already", self.begin("CHIEF", "elm"))
        self.assertEqual(self.who(one), ("CHIEF", "oak"))

    def test_an_ended_session_gives_its_name_to_the_next_start_of_each_tool(self) -> None:
        for name, starts in (("CHIEF", lambda: self.begin("CHIEF", "elm")), ("FIRST", lambda: copilot_list._enter("FIRST", "fir"))):
            with self.subTest(name=name):
                one = self.session("oak")
                self.assertEqual(self.begin(name, "oak"), "")
                self.end(one)
                self.session("elm")
                starts()
                self.assertEqual((entries.state(entries.read(name)), entries.read(name)["number"]), (entries.RUNS, 2))


class Events(Background):
    def test_the_same_conversation_in_a_new_process_keeps_the_entry(self) -> None:
        one = self.session("oak")
        self.begin("CHIEF", "oak")
        self.end(one)
        other = self.session("oak")
        self.assertIsNone(self.who(other))
        self.event(other, "oak")
        self.assertEqual(self.who(other), ("CHIEF", "oak"))

    def test_a_new_conversation_in_the_same_process_keeps_the_entry(self) -> None:
        one = self.session("oak")
        self.begin("CHIEF", "oak")
        self.shown = {"elm": one.pid}
        self.event(one, "elm")
        self.assertEqual(self.who(one), ("CHIEF", "elm"))

    def test_another_session_takes_nothing(self) -> None:
        one = self.session("oak")
        self.begin("CHIEF", "oak")
        other = self.session("elm")
        for conversation in ("elm", "oak"):
            self.event(other, conversation)
            self.assertEqual((self.who(one), self.who(other)), (("CHIEF", "oak"), None))


class Guest(Background):
    def setUp(self) -> None:
        super().setUp()
        chief = self.session("oak")
        self.begin("CHIEF", "oak")
        role_holder.begins("orchestrator", "oak")
        self.end(chief)

    def opens(self, one: subprocess.Popen, conversation: str, source: str, listed: bool = True) -> None:
        self.shown = {session: pid for session, pid in self.shown.items() if pid != one.pid} | ({conversation: one.pid} if listed else {})
        vendor = (one.pid, entries.process(one.pid)["began"], "claude")
        with mock.patch.object(seen, "vendor_process", return_value=vendor):
            for keep in (seen.write, role_holder.at_event, background_list.at_event):
                keep({"hook_event_name": "SessionStart", "source": source, "session_id": conversation, "cwd": str(self.root)})

    def leads(self, one: subprocess.Popen) -> bool:
        return role_holder.leads((one.pid, entries.process(one.pid)["began"]), [{"sessionId": session, "pid": pid} for session, pid in self.shown.items()])

    def visit(self) -> subprocess.Popen:
        mine = self.session("elm")
        self.opens(mine, "elm", "startup")
        self.assertEqual((self.who(mine), self.leads(mine)), (None, False))
        self.opens(mine, "oak", "resume")
        self.assertEqual((self.who(mine), self.leads(mine)), (("CHIEF", "oak"), True))
        return mine

    def test_a_session_that_leaves_the_conversation_again_keeps_nothing_of_it(self) -> None:
        for back_to, listed in (("elm", True), ("elm", False), ("ash", True)):
            with self.subTest(back_to=back_to, listed=listed):
                mine = self.visit()
                self.opens(mine, back_to, "resume", listed)
                self.assertEqual((self.who(mine), self.leads(mine)), (None, False))
                self.opens(mine, "fig", "clear")
                self.assertEqual((self.who(mine), self.leads(mine)), (None, False))
                self.end(mine)

    def test_the_conversation_gets_its_entry_back_in_the_next_process(self) -> None:
        mine = self.visit()
        self.opens(mine, "elm", "resume")
        other = self.session("oak")
        self.opens(other, "oak", "resume")
        self.assertEqual((self.who(other), self.leads(other), self.who(mine)), (("CHIEF", "oak"), True, None))

    def test_a_new_conversation_after_it_keeps_the_entry(self) -> None:
        for source in ("clear", "fork"):
            with self.subTest(source=source):
                mine = self.visit()
                self.opens(mine, "fig", source)
                self.assertEqual((self.who(mine), self.leads(mine)), (("CHIEF", "fig"), True))
                self.end(mine)
                again = self.session("fig")
                self.opens(again, "fig", "resume")
                self.opens(again, "oak", "resume")
                self.assertEqual(self.who(again), ("CHIEF", "oak"))
                self.end(again)


class Starts(Background):
    def start(self, name: str | None, tool: str = "claude", **task: str) -> dict:
        given: dict = {}

        def begin(_name: object, _sandbox: object, started: object, **words: object) -> None:
            given.update(words)
            started("oak")

        with (
            mock.patch.object(control, "_action", return_value=begin),
            mock.patch.object(control.resolver, "workspace", return_value=self.root),
            mock.patch.object(control, "_book"),
            mock.patch.object(control, "_end_kept"),
            mock.patch.object(copilot_list, "begin", return_value=None),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            control._start_one(name, tool, None, dict(task), str(self.root), began=lambda: None)
        return given

    def waits(self, given: dict) -> bool:
        return "mail wait" in (given.get("hooks") or "") and bring.TOLD in (given.get("system") or "")

    def test_a_named_orchestrator_or_worker_of_claude_code_takes_messages(self) -> None:
        for number, task in enumerate(({"role": "orchestrator"}, {"role": "worker"}, {"role": "Worker"}, {"agent": "worker"})):
            with self.subTest(task=task):
                one = self.session("oak")
                given = self.start(f"W{number}", **task)
                self.assertTrue(self.waits(given))
                self.assertEqual(self.who(one), (f"W{number}", "oak"))
                self.assertIn("Stop", json.loads(given["hooks"]))
                self.end(one)

    def test_each_other_claude_code_session_hears_answers_and_gets_no_box(self) -> None:
        one = self.session("oak")
        for task in ({}, {"agent": "gardener"}, {"role": "reviewer"}, {"role": "overseer"}):
            with self.subTest(task=task):
                given = self.start("W1", **task)
                commands = {event: [hook["command"] for each in entries for hook in each["hooks"]] for event, entries in json.loads(given["hooks"]).items()}
                for event in ("SessionStart", "UserPromptSubmit", "Stop"):
                    self.assertEqual([sum(words in command for command in commands[event]) for words in ("hook --state", "mail wait")], [1, 1], event)
                self.assertNotIn(bring.TOLD, given.get("system") or "")
                self.assertIsNone(self.who(one))
        for tool in ("codex", "copilot"):
            self.assertNotIn("hooks", self.start("W1", tool))

    def test_no_other_start_takes_messages(self) -> None:
        one = self.session("oak")
        for name, tool, task in (("W1", "claude", {}), (None, "claude", {"role": "orchestrator"}), (None, "claude", {"role": "worker"}), ("W1", "codex", {"role": "worker"}), ("CHIEF", "copilot", {"role": "orchestrator"})):
            with self.subTest(name=name, tool=tool):
                self.assertFalse(self.waits(self.start(name, tool, **task)))
                self.assertIsNone(self.who(one))


if __name__ == "__main__":
    unittest.main()
