import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import codex, herdr, needs
from steer_it.session import Group, Kind, Session

PANE = {"pane_id": "w1:p1", "agent": "codex", "agent_status": "blocked", "tab_id": "w1:t1", "cwd": "/work/orchard"}


class BeforeTheFirstMessage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        for kept in (herdr.SILENT_UNTIL, herdr.LAST):
            self.addCleanup(kept.clear)
            kept.clear()
        self.agents, self.running, self.silent = [PANE], {}, set()
        self.processes = [{"pid": 41, "name": "node"}, {"pid": 42, "name": "codex"}]
        for changed in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name}),
            mock.patch.object(herdr, "inside", side_effect=lambda: self.inside),
            mock.patch.object(codex, "_running", side_effect=lambda: self.running),
            mock.patch.object(codex.consent, "read_sessions", return_value=False),
            mock.patch.object(codex, "on_terminal", return_value=True),
            mock.patch.object(herdr.subprocess, "run", side_effect=self.herdr),
        ):
            changed.start()
            self.addCleanup(changed.stop)
        self.inside, self.limits = True, []

    def herdr(self, command, timeout, **_):
        asked = " ".join(command[1:3])
        if asked in self.silent:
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
                self.assertEqual([row.id for row in codex.read()], ["id-pear"])

    def test_a_second_codex_that_waits_has_its_own_row(self):
        self.running = {Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear"): 7}
        self.agents = [PANE | {"pane_id": "w1:p2", "tab_id": "w1:t2", "agent_session": {"value": "id-pear"}}, PANE]
        self.assertEqual([(row.id, row.pane) for row in codex.read()], [("id-pear", "w1:p2"), ("", "w1:p1")])

    def test_nothing_is_added_when_no_codex_waits_or_herdr_does_not_tell(self):
        for case, changed in (
            ("another tool", {"agents": [PANE | {"agent": "claude"}]}),
            ("Codex ended", {"processes": []}),
            ("outside Herdr", {"inside": False}),
            ("no answer for the pane", {"silent": {"pane process-info"}}),
            ("no answer at all", {"silent": {"agent list", "tab list"}}),
        ):
            herdr.LAST.clear()
            herdr.SILENT_UNTIL.clear()
            with self.subTest(case), mock.patch.multiple(self, **changed):
                self.assertEqual(codex.read(), [])


if __name__ == "__main__":
    unittest.main()
