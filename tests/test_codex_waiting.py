import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import codex, copilot, herdr, needs, role
from steer_it.session import Group, Kind, Session

PANE = {"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "cwd": "/work/orchard"}


class BeforeTheFirstMessage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        for kept in (herdr.SILENT_UNTIL, herdr.LAST, herdr.PROGRAMS):
            self.addCleanup(kept.clear)
            kept.clear()
        self.agents, self.running, self.silent = [PANE], {}, set()
        self.processes = [{"pid": 41, "name": "node"}, {"pid": 42, "name": "codex"}]
        for changed in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}),
            mock.patch.object(herdr, "inside", side_effect=lambda: self.inside),
            mock.patch.object(codex, "_running", side_effect=lambda: self.running),
            mock.patch.object(codex.consent, "read_sessions", side_effect=lambda: self.reads),
            mock.patch.object(codex, "on_terminal", return_value=True),
            mock.patch.object(herdr.subprocess, "run", side_effect=self.herdr),
        ):
            changed.start()
            self.addCleanup(changed.stop)
        self.inside, self.reads, self.limits = True, False, []

    def herdr(self, command, timeout, **_):
        asked = " ".join(command[1:3])
        if asked in self.silent or command[-1] in self.silent:
            raise subprocess.TimeoutExpired(command, timeout)
        if asked == "pane process-info":
            self.limits.append(timeout)
        told = {"agent list": {"agents": self.agents}, "tab list": {"tabs": [{"tab_id": "w1:t1", "label": "plum"}]}, "pane process-info": {"process_info": {"foreground_processes": self.processes}}}
        return subprocess.CompletedProcess(command, 0, json.dumps({"result": told[asked]}), "")

    def rows(self):
        return [(row.name, row.folder, row.group, row.pid, row.pane, row.kind) for row in codex.read()]

    def test_a_codex_pane_without_a_session_has_a_row(self):
        self.assertEqual(self.rows(), [("no message yet", "orchard", Group.WAITING, 42, "w1:p1", Kind.WINDOW)])
        self.assertEqual(self.limits, [herdr.QUICK_SECONDS])
        for told, group in (("idle", Group.IDLE), ("working", Group.WORKING), ("unknown", Group.UNKNOWN)):
            self.agents = [PANE | {"agent_status": told}]
            with self.subTest(told):
                self.assertEqual([row[2] for row in self.rows()], [group])

    def test_the_row_has_the_name_of_the_tab_that_steer_it_opened(self):
        herdr.state_folder().mkdir(parents=True)
        (herdr.state_folder() / "tabs.jsonl").write_text(json.dumps({"id": "w1:t1", "name": "plum", "tool": "codex"}) + "\n")
        self.assertEqual([(row.name, row.tab, row.tab_name) for row in codex.read()], [("plum", "w1:t1", "plum")])

    def test_the_folder_name_does_not_make_it_a_worker(self):
        self.assertIsNone(needs.role_of(codex.read()[0].name, ["orchard"]))
        self.assertEqual(needs.role_of("orchard", ["orchard"]), "worker")

    def test_a_session_that_wrote_its_file_has_one_row(self):
        session = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear")
        self.running = {session: 42}
        for told in ({}, {"agent_session": {"value": "id-pear"}}):
            self.agents = [PANE | told]
            with self.subTest(told=told):
                self.assertEqual([(row.id, row.group, row.pane) for row in codex.read()], [("id-pear", Group.WAITING, "w1:p1")])

    def test_a_second_codex_that_waits_has_its_own_row(self):
        self.running = {Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear"): 7}
        self.agents = [PANE | {"pane_id": "w1:p2", "tab_id": "w1:t2", "agent_session": {"value": "id-pear"}}, PANE]
        self.assertEqual([(row.id, row.pane) for row in codex.read()], [("id-pear", "w1:p2"), ("", "w1:p1")])

    def test_a_session_that_a_server_of_codex_holds_has_one_row(self):
        self.agents = [PANE | {"agent_status": "idle"}]
        for self.reads, place, shown in ((True, "/work/orchard", ["id-pear"]), (True, "/work/plum", ["id-pear", ""]), (False, "/work/orchard", ["id-pear"]), (False, "/work/plum", ["id-pear"])):
            self.running = {Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear", place=place): 900}
            with self.subTest(reads=self.reads, place=place), mock.patch.object(codex, "on_terminal", return_value=False):
                self.assertEqual([row.id for row in codex.read()], shown)

    def test_a_blocked_pane_that_steer_it_cannot_tell_is_a_waiting_session(self):
        pear = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear", place="/work/orchard")
        server = {pear: 900}
        for case, pane, changed in (
            ("its programs give no answer", {}, {"silent": {"pane process-info"}}),
            ("a program with another name", {}, {"processes": [{"pid": 41, "name": "node"}]}),
            ("Herdr names a session that is not listed", {"agent_session": {"value": "id-fig"}}, {}),
            ("a session in the same folder", {}, {"running": server, "reads": True}),
            ("folders that may not be read", {"cwd": "/work/plum"}, {"running": server}),
            ("a process with two sessions", {}, {"running": {pear: 42, replace(pear, name="fig", id="id-fig"): 42}}),
            ("no pane", {"pane_id": None}, {}),
            ("no tab", {"tab_id": None}, {}),
        ):
            herdr.LAST.clear()
            herdr.SILENT_UNTIL.clear()
            herdr.PROGRAMS.clear()
            blocked = PANE | pane
            tab = blocked["tab_id"] and f"tab {blocked['tab_id']}"
            with self.subTest(case), mock.patch.multiple(self, **{"agents": [blocked]} | changed), mock.patch.object(codex, "on_terminal", return_value=False):
                *others, row = codex.read()
                self.assertEqual((row.group, row.tool, row.name, row.tab_name, row.pane), (Group.WAITING, "codex", tab or "", tab or "", blocked["pane_id"] or ""))
                self.assertEqual([(other.id, other.group) for other in others], [(session.id, Group.IDLE) for session in self.running])
                self.agents = [blocked | {"agent_status": "idle"}]
                self.assertNotIn(Group.WAITING, [each.group for each in codex.read()])

    def copilot_waits(self, *names):
        for name in names:
            folder = self.state / "session-state" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"inuse.{900 + len(name)}.lock").touch()
            (folder / "workspace.yaml").write_text("cwd: /work/orchard\n")
            (folder / "events.jsonl").write_text(json.dumps({"type": "permission.requested", "data": {"requestId": "1"}}) + "\n")
        with mock.patch.object(copilot, "_home", return_value=self.state), mock.patch.object(copilot, "_runs", return_value=True), mock.patch.object(copilot, "on_terminal", return_value=False):
            return [(row.id, row.pane) for row in copilot.read() if row.group is Group.WAITING]

    def test_a_blocked_copilot_pane_is_a_waiting_session(self):
        pane = PANE | {"agent": "copilot"}
        self.agents = [pane]
        self.processes = [{"pid": 42, "name": "copilot"}]
        self.assertEqual(self.copilot_waits(), [("", "w1:p1")])
        self.processes = [{"pid": 43, "name": "-zsh"}]
        self.assertEqual(self.copilot_waits(), [])
        self.agents, self.limits = [pane | {"agent_status": "idle"}], []
        self.assertEqual((self.copilot_waits(), self.limits), ([], []))

    def test_a_copilot_session_that_says_itself_that_it_waits_has_one_row(self):
        self.reads = True
        self.processes = [{"pid": 42, "name": "copilot"}]
        self.agents = [PANE | {"agent": "copilot"}]
        self.assertEqual(self.copilot_waits("fig"), [("fig", "")])
        self.agents.append(PANE | {"agent": "copilot", "pane_id": "w1:p2", "tab_id": "w1:t2"})
        self.assertEqual(self.copilot_waits("fig"), [("fig", ""), ("", "w1:p2")])
        self.processes = [{"pid": 903, "name": "copilot"}]
        self.agents = [PANE | {"agent": "copilot", "cwd": "/work/plum"}]
        self.assertEqual(self.copilot_waits("fig"), [("fig", "w1:p1")])

    def test_a_slow_pane_hides_no_row(self):
        self.agents = [PANE, PANE | {"pane_id": "w1:p2", "tab_id": "w1:t2"}]
        self.processes = [{"pid": os.getpid(), "name": "codex"}]
        self.assertEqual([row.pane for row in codex.read()], ["w1:p1", "w1:p2"])
        self.silent = {"w1:p1"}
        for _ in range(2):
            self.assertEqual([row.pane for row in codex.read()], ["w1:p1", "w1:p2"])

    def test_panes_that_hang_cost_one_wait_in_each_read(self):
        for read_before in (True, False):
            herdr.LAST.clear()
            herdr.SILENT_UNTIL.clear()
            herdr.PROGRAMS.clear()
            self.silent = set()
            with self.subTest(read_before=read_before):
                self.panes_that_hang(read_before)

    def panes_that_hang(self, read_before):
        clock = [1000.0]
        self.agents = [PANE | {"pane_id": f"w1:p{number}", "tab_id": f"w1:t{number}"} for number in range(4)]
        self.processes = [{"pid": os.getpid(), "name": "codex"}]
        with mock.patch.object(herdr.time, "monotonic", side_effect=lambda: clock[0]):
            if read_before:
                self.assertEqual(len(codex.read()), 4)
            self.silent = {f"w1:p{number}" for number in range(4)}
            answer = self.herdr

            def slow(command, timeout, **rest):
                clock[0] += timeout if command[-1] in self.silent else 0
                return answer(command, timeout, **rest)

            with mock.patch.object(herdr.subprocess, "run", side_effect=slow):
                for _ in range(4):
                    before = clock[0]
                    self.assertEqual(len(codex.read()), 4)
                    self.assertLessEqual(clock[0] - before, herdr.QUICK_SECONDS)

    def test_half_an_answer_to_a_quick_read_is_not_kept(self):
        self.silent = {"tab list"}
        self.assertEqual([row.name for row in codex.read()], ["no message yet"])
        self.assertEqual(herdr.LAST, {})

    def test_a_slow_herdr_holds_nobody_when_no_codex_is_known(self):
        self.silent = {"agent list", "tab list"}
        self.assertEqual(codex.read(), [])
        self.assertEqual({asked.kwargs["timeout"] for asked in herdr.subprocess.run.call_args_list}, {herdr.QUICK_SECONDS})

    def test_the_role_of_its_start_counts_before_its_first_message(self):
        row = codex.read()[0]
        starts = [{"tool": "codex", "role": "reviewer", "pid": 42, "time": 1.0}]
        with mock.patch.object(role.lifecycle, "ancestors", return_value=[]), mock.patch.object(role.lifecycle, "started_by", return_value=True):
            self.assertEqual(role._start_of(row, starts), starts[0])

    def test_nothing_is_added_when_no_codex_waits_or_herdr_does_not_tell(self):
        for case, changed in (
            ("another tool", {"agents": [PANE | {"agent": "claude"}]}),
            ("Codex ended", {"processes": []}),
            ("only a shell is left", {"processes": [{"pid": 43, "name": "zsh"}]}),
            ("outside Herdr", {"inside": False}),
            ("no answer at all", {"silent": {"agent list", "tab list"}}),
        ):
            herdr.LAST.clear()
            herdr.SILENT_UNTIL.clear()
            herdr.PROGRAMS.clear()
            with self.subTest(case), mock.patch.multiple(self, **changed):
                self.assertEqual(codex.read(), [])


if __name__ == "__main__":
    unittest.main()
