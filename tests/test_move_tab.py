import contextlib
import json
import os
import pty
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import move, move_tab

HERDR = '''#!%s
import json, sys
from pathlib import Path
root = Path(%r)
words = " ".join(sys.argv[1:3])
with (root / "calls").open("a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
answer = json.loads((root / "answers").read_text()).get(words)
if answer is None:
    sys.exit("herdr has no answer")
print(answer if isinstance(answer, str) else json.dumps({"result": answer}))
'''
IDENTITY = "11111111-2222-4333-8444-555555555555"


class OldTabs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        program = self.root / "herdr"
        program.write_text(HERDR % (sys.executable, str(self.root)))
        program.chmod(0o755)
        patch = mock.patch.dict(os.environ, {"PATH": f"{self.root}:/usr/bin:/bin", "HERDR_ENV": "1", "HERDR_TAB_ID": "w1:t9"})
        patch.start()
        self.addCleanup(patch.stop)

    def terminal(self, *command):
        pid, master = pty.fork()
        if pid == 0:
            os.execvpe(command[0], command, {"PATH": "/usr/bin:/bin", "PS1": "ready "})
        self.addCleanup(os.close, master)
        self.addCleanup(self.end, pid)
        self.until(lambda: move._stat(pid)[4:5] not in ([], ["0"]) and move_tab._program(pid) == Path(command[0]).name)
        return pid, master

    def end(self, pid):
        for one in (*move.bound_to(pid), pid):
            with contextlib.suppress(OSError):
                os.kill(one, signal.SIGKILL)
        os.waitpid(pid, 0)

    def until(self, true):
        end = time.monotonic() + 10
        while not true():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def answers(self, shell, **changes):
        answers = {
            "agent list": {"agents": []},
            "tab list": {"tabs": [{"tab_id": "w1:t1", "label": "plum"}, {"tab_id": "w1:t9", "label": "cockpit"}]},
            "tab get": {"tab": {"tab_id": "w1:t1", "pane_count": 1}},
            "pane list": {"panes": [{"pane_id": "w1:p1", "tab_id": "w1:t1"}, {"pane_id": "w1:p9", "tab_id": "w1:t9"}]},
            "pane process-info": {"process_info": {"shell_pid": shell, "foreground_processes": [{"pid": shell, "name": "sh"}]}},
            "tab close": {},
        } | {name.replace("_", " ", 1).replace("process_info", "process-info"): value for name, value in changes.items()}
        (self.root / "answers").write_text(json.dumps(answers))

    def old(self, shell, tab="w1:t1"):
        return move_tab.OldTab(tab, "w1:p1", shell, move._began(shell))

    def closes(self):
        calls = self.root / "calls"
        return [line for line in calls.read_text().splitlines() if line.startswith("tab close")] if calls.exists() else []

    def test_one_idle_shell_is_closed(self):
        shell, _ = self.terminal("sh", "-i")
        self.answers(shell)
        self.assertEqual(move_tab.why_stays(self.old(shell)), "")
        self.assertEqual(self.closes(), [])
        self.assertEqual(move_tab.close(self.old(shell), "plum"), move_tab.GONE)
        self.assertEqual(self.closes(), ["tab close w1:t1"])

    def test_what_herdr_says_can_keep_the_tab_open(self):
        shell, _ = self.terminal("sh", "-i")
        front = lambda *pids: {"process_info": {"shell_pid": shell, "foreground_processes": [{"pid": pid} for pid in pids]}}
        for changes, why in (
            ({"tab_get": {"tab": {"pane_count": 2}}}, "more than one pane"),
            ({"pane_list": {"panes": [{"pane_id": "w1:p1", "tab_id": "w1:t1"}, {"pane_id": "w1:p2", "tab_id": "w1:t1"}]}}, "more than one pane"),
            ({"pane_list": {"panes": [{"pane_id": "w1:p2", "tab_id": "w1:t1"}]}}, "more than one pane"),
            ({"agent_list": {"agents": [{"tab_id": "w1:t1", "pane_id": "w1:p1"}]}}, "another session runs in it"),
            ({"pane_process_info": front(os.getpid())}, "a program runs in it"),
            ({"pane_process_info": front(shell, os.getpid())}, "a program runs in it"),
            ({"pane_process_info": front()}, "a program runs in it"),
            ({"pane_process_info": {"process_info": {"shell_pid": os.getpid(), "foreground_processes": [{"pid": os.getpid()}]}}}, "not the one from before"),
        ):
            with self.subTest(changes):
                self.answers(shell, **changes)
                self.assertIn(why, move_tab.close(self.old(shell), "plum"))
        self.assertEqual(self.closes(), [])

    def test_no_or_a_strange_answer_of_herdr_keeps_the_tab_open(self):
        shell, _ = self.terminal("sh", "-i")
        for command in ("agent_list", "tab_list", "tab_get", "pane_list", "pane_process_info"):
            for answer in (None, "no json", {}, {"tab": None}, {"process_info": {"shell_pid": "x"}}):
                with self.subTest(command=command, answer=answer):
                    self.answers(shell, **{command: answer})
                    self.assertEqual(move_tab.close(self.old(shell), "plum"), move_tab.UNKNOWN)
        self.assertEqual(self.closes(), [])

    def test_a_command_in_the_background_of_the_shell_keeps_the_tab_open(self):
        for command in ("sleep 60 &", "(sleep 60; true) &"):
            with self.subTest(command):
                shell, master = self.terminal("bash", "--norc", "--noprofile", "-i")
                self.answers(shell)
                os.write(master, f"{command}\n".encode())
                self.until(lambda shell=shell: move.bound_to(shell))
                self.assertEqual(move_tab.close(self.old(shell), "plum"), "a command runs in its background")
        self.assertEqual(self.closes(), [])

    def test_a_tab_with_another_program_in_place_of_a_shell_stays(self):
        program, _ = self.terminal("cat")
        self.answers(program)
        self.assertEqual(move_tab.close(self.old(program), "plum"), "a program runs in it")
        self.assertEqual(self.closes(), [])

    def test_a_shell_that_is_not_the_same_or_cannot_be_seen_stays(self):
        shell, _ = self.terminal("sh", "-i")
        self.answers(shell)
        self.assertIn("not the one from before", move_tab.close(move_tab.OldTab("w1:t1", "w1:p1", shell, "1"), "plum"))
        for name, value in (("_terminal", "0"), ("_mine", False)):
            with self.subTest(name), mock.patch.object(move, name, return_value=value):
                self.assertIn("cannot see what runs in it", move_tab.close(self.old(shell), "plum"))
        self.assertEqual(self.closes(), [])

    def test_the_tab_of_the_cockpit_is_never_closed(self):
        shell, _ = self.terminal("sh", "-i")
        self.answers(shell)
        self.assertEqual(move_tab.close(self.old(shell, "w1:t9"), "plum"), "this cockpit runs in it")
        self.assertEqual(self.closes(), [])

    def test_a_tab_that_is_gone_or_does_not_close_is_said(self):
        shell, _ = self.terminal("sh", "-i")
        self.answers(shell, tab_close=None)
        self.assertIn("Herdr did not close it: herdr has no answer", move_tab.close(self.old(shell), "plum"))
        self.answers(shell, tab_list={"tabs": []})
        self.assertEqual(move_tab.why_stays(self.old(shell)), move_tab.GONE)

    def test_the_tab_of_a_session_is_found_with_its_shell(self):
        shell, _ = self.terminal("sh", "-i")
        agent = {"agent_session": {"value": IDENTITY}, "tab_id": "w1:t1", "pane_id": "w1:p1"}
        self.answers(shell, agent_list={"agents": [agent]})
        self.assertEqual(move_tab.find(IDENTITY), self.old(shell))
        self.assertIsNone(move_tab.find("other"))
        for changes in ({"agent_list": {"agents": [{**agent, "pane_id": ""}]}}, {"agent_list": {"agents": [agent]}, "pane_process_info": None}):
            with self.subTest(changes):
                self.answers(shell, **changes)
                self.assertIsNone(move_tab.find(IDENTITY))
        with mock.patch.dict(os.environ, {"HERDR_ENV": ""}):
            self.assertIsNone(move_tab.find(IDENTITY))


if __name__ == "__main__":
    unittest.main()
