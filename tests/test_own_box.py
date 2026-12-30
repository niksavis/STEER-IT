import contextlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import entries, own_box, person_answer, person_box, person_give, seat
from steer_it.person_answer import CHOSEN

ENDS = "@end "
TOOL = f"""#!/bin/sh
while read -r line; do
  eval "$line"
  echo "{ENDS}$?"
done
"""
WAITS = """
import sys
from pathlib import Path
from steer_it import cli, person_answer

place, wait = Path(sys.argv.pop()), person_answer.wait


def waits(name):
    place.with_suffix(".new").write_text(name + "\\n")
    place.with_suffix(".new").rename(place)
    return wait(name)


person_answer.wait = waits
sys.argv[1:] = ["ask", "--wait"]
raise SystemExit(cli.main())
"""


class Tool:
    def __init__(self, test: unittest.TestCase, top: Path) -> None:
        self.top = top
        place = top / "bin" / "claude"
        place.parent.mkdir(exist_ok=True)
        place.write_text(TOOL)
        place.chmod(0o700)
        self.runs = subprocess.Popen([place], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        test.addCleanup(self.end)
        self.session = ""

    def end(self) -> None:
        with contextlib.suppress(OSError):
            self.runs.stdin.close()
        self.runs.wait(20)
        self.runs.stdout.close()

    def is_in(self, session: str) -> None:
        self.session = session
        place = self.top / "config" / "sessions" / f"{self.runs.pid}.json"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps({"pid": self.runs.pid, "procStart": str(seat.started(self.runs.pid)), "sessionId": session}))

    def run(self, line: str) -> tuple[int, str]:
        self.runs.stdin.write(line + "\n")
        self.runs.stdin.flush()
        said = ""
        while not (row := self.runs.stdout.readline()).startswith(ENDS):
            if not row:
                raise AssertionError(said)
            said += row
        return int(row.removeprefix(ENDS)), said

    def steer(self, *words: str, session: str = "") -> tuple[int, str]:
        return self.run(f"CLAUDE_CODE_SESSION_ID={session or self.session} {shlex.join([sys.executable, '-m', 'steer_it', *words])} </dev/null")

    def hears(self, name: str, session: str = "", **more: str) -> None:
        event = json.dumps({"hook_event_name": name, "session_id": session or self.session, "cwd": str(self.top), **more})
        code, said = self.run(f"printf %s {shlex.quote(event)} | {shlex.join([sys.executable, '-m', 'steer_it', 'hook', '--state'])}")
        if code or said:
            raise AssertionError(said)

    def begins(self, session: str, source: str) -> None:
        self.is_in(session)
        self.hears("SessionStart", source=source)

    def asks(self, record: str = "ws-1") -> None:
        code, said = self.steer("ask", "--record", record, "--question", "Which lane?", "--options", "keep|remove")
        if code:
            raise AssertionError(said)


class OwnBox(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": f"{folder.name}/state", "CLAUDE_CONFIG_DIR": f"{folder.name}/config"})
        patch.start()
        self.addCleanup(patch.stop)

    def tool(self, session: str = "plum", source: str = "startup") -> Tool:
        made = Tool(self, self.top)
        made.begins(session, source)
        return made

    def open(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for task in person_box.every():
            if task.is_open:
                found.setdefault(task.key, []).append(task.record or task.text)
        return found


class Cleared(OwnBox):
    def test_the_session_closes_its_own_question_after_a_clear(self) -> None:
        for before, after, words in (("plum", "fig", ("--resolve", "ws-1", "--words", "keep")), ("pear", "quince", ("--withdraw", "ws-1"))):
            with self.subTest(words[0]):
                tool = self.tool(before)
                tool.asks()
                tool.begins(after, "clear")
                self.assertEqual(self.open(), {f"claude-{before}": ["ws-1"]})
                code, said = tool.steer("ask", *words)
                self.assertEqual((code, self.open()), (0, {}), said)

    def test_a_task_that_has_only_a_number_and_an_answer_go_along_through_two_clears(self) -> None:
        tool = self.tool()
        self.assertEqual(tool.steer("ask", "--do", "Restart it")[0], 0)
        tool.asks()
        tool.begins("fig", "clear")
        with mock.patch.object(person_give.goal_yes, "in_agent", return_value=False):
            person_give.give(next(task for task in person_box.tasks("claude-plum") if task.asks), CHOSEN, 1)
        tool.begins("pear", "clear")
        self.assertEqual(tool.steer("ask", "--close", "1", "--note", "Not needed")[0], 0)
        self.assertEqual([(task.record, answer.option) for task, answer in person_answer.unread("claude-plum")], [("ws-1", 1)])
        self.assertEqual(person_box.keys(), ["claude-plum"])
        self.assertEqual(person_box.conversations("claude-plum"), ["pear", "fig", "plum"])

    def test_a_session_that_was_opened_again_keeps_its_question_through_a_clear(self) -> None:
        first = self.tool()
        first.asks()
        first.end()
        second = self.tool(source="resume")
        second.begins("fig", "clear")
        self.assertEqual(second.steer("ask", "--withdraw", "ws-1")[0], 0)

    def test_the_conversation_that_asked_and_the_one_after_the_clear_keep_the_question(self) -> None:
        tool = self.tool()
        tool.asks()
        tool.begins("fig", "clear")
        for session in ("plum", "fig", "plum"):
            tool.begins(session, "resume")
            self.assertIn("Which lane?", tool.steer("ask", "--list")[1])
            tool.asks()
            self.assertEqual(self.open(), {"claude-plum": ["ws-1"]})
        tool.begins("pear", "clear")
        tool.end()
        later = self.tool("pear", "resume")
        self.assertEqual((later.steer("ask", "--withdraw", "ws-1")[0], self.open()), (0, {}))

    def test_a_wait_that_runs_through_a_clear_brings_the_answer(self) -> None:
        tool = self.tool()
        tool.asks()
        said = self.top / "said"
        found, waits = self.top / "found", self.top / "waits.py"
        waits.write_text(WAITS)
        tool.run(f"CLAUDE_CODE_SESSION_ID=plum {shlex.join([sys.executable, str(waits), str(found)])} </dev/null >{shlex.quote(str(said))} 2>&1 & waits=$!")
        self.assertEqual(tool.run(f"while kill -0 $waits && [ ! -e {shlex.quote(str(found))} ]; do sleep 0.05; done; cat {shlex.quote(str(found))}"), (0, "claude-plum\n"))
        tool.begins("fig", "clear")
        self.assertEqual(tool.run("kill -0 $waits")[0], 0)
        at = person_answer.now() - person_answer.CAN_TAKE_BACK
        with mock.patch.object(person_give.goal_yes, "in_agent", return_value=False), mock.patch.object(person_give, "now", return_value=at):
            person_give.give(person_box.tasks("claude-plum")[0], CHOSEN, 1)
        self.assertEqual(tool.run("wait $waits")[0], 0)
        self.assertIn("option 1", said.read_text())


class Refused(OwnBox):
    def refuses(self, tool: Tool, session: str = "", ways: int = 1) -> None:
        for words in (("--withdraw", "ws-1"), ("--resolve", "ws-1", "--words", "keep"), ("--close", "1", "--note", "x"))[:ways]:
            with self.subTest(words[0]):
                self.assertEqual(tool.steer("ask", *words, session=session)[0], 1)
        self.assertEqual(self.open(), {"claude-plum": ["ws-1"]})

    def test_another_session_with_and_without_the_id_of_the_first(self) -> None:
        self.tool().asks()
        other = self.tool("fig")
        self.refuses(other, ways=3)
        self.refuses(other, session="plum", ways=3)
        other.begins("pear", "clear")
        self.refuses(other)

    def test_a_second_window_of_the_conversation_after_its_clear_while_the_first_one_runs(self) -> None:
        first = self.tool()
        first.asks()
        second = self.tool(source="resume")
        second.begins("fig", "clear")
        self.refuses(second)
        first.begins("pear", "clear")
        self.assertEqual((first.steer("ask", "--withdraw", "ws-1")[0], self.open()), (0, {}))

    def test_a_clear_that_another_process_only_tells(self) -> None:
        self.tool().asks()
        other = self.tool("fig")
        for session in ("plum", "pear", "fig"):
            other.hears("SessionStart", session, source="clear")
            self.refuses(other)

    def test_a_clear_that_the_file_of_the_tool_does_not_confirm(self) -> None:
        tool = self.tool()
        tool.asks()
        tool.hears("SessionStart", "fig", source="clear")
        self.assertEqual(self.open(), {"claude-plum": ["ws-1"]})

    def test_another_conversation_in_the_same_process(self) -> None:
        tool = self.tool()
        for source in ("resume", "startup", "compact"):
            with self.subTest(source):
                tool.begins("plum", "resume")
                tool.asks()
                tool.begins("fig", source)
                self.refuses(tool)
                tool.begins("pear", "clear")
                self.refuses(tool)

    def test_a_resume_that_the_file_shows_too_late_and_a_clear_right_after_it(self) -> None:
        tool = self.tool()
        tool.asks()
        tool.hears("SessionStart", "fig", source="resume")
        tool.begins("pear", "clear")
        self.refuses(tool)

    def test_a_conversation_that_has_a_box_takes_no_other(self) -> None:
        tool = self.tool()
        tool.asks()
        person_box.make("claude-fig")
        tool.begins("fig", "clear")
        self.assertEqual(self.open(), {"claude-plum": ["ws-1"]})


class Listed(OwnBox):
    def listed(self) -> Tool:
        tool = self.tool()
        entries.add("lane", tool="claude", folder=str(self.top), conversation="plum")
        entries._write({**entries.read("lane"), "process": entries.process(tool.runs.pid), "starter": None, "unseen": False})
        return tool

    def test_a_listed_session_closes_its_question_after_a_clear_and_a_second_window(self) -> None:
        first = self.listed()
        first.asks()
        first.begins("fig", "clear")
        self.tool(source="resume").asks("ws-2")
        self.assertEqual((first.steer("ask", "--withdraw", "ws-1")[0], self.open()), (0, {"claude-plum": ["ws-2"]}))

    def test_a_listed_session_keeps_one_box_through_clear_and_resume_in_both_directions(self) -> None:
        tool = self.listed()
        tool.begins("fig", "clear")
        tool.asks()
        tool.begins("plum", "resume")
        tool.asks("ws-2")
        tool.asks()
        self.assertEqual(self.open(), {"claude-plum": ["ws-2", "ws-1"]})
        tool.begins("fig", "resume")
        self.assertEqual((tool.steer("ask", "--resolve", "ws-1", "--words", "keep")[0], self.open()), (0, {"claude-plum": ["ws-2"]}))

    def test_a_listed_session_without_the_hook_keeps_its_question_through_two_clears(self) -> None:
        tool = self.listed()
        tool.is_in("fig")
        tool.asks()
        tool.is_in("pear")
        self.assertEqual((tool.steer("ask", "--withdraw", "ws-1")[0], self.open()), (0, {}))

    def test_a_stated_id_counts_only_without_a_file_of_the_tool(self) -> None:
        tool = self.tool()
        self.assertEqual(own_box.of((tool.runs.pid, seat.started(tool.runs.pid)), "stale"), "claude-plum")
        self.assertEqual((own_box.of(None, "stale"), own_box.of(None)), ("claude-stale", ""))


if __name__ == "__main__":
    unittest.main()
