import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import beside, caller, role_holder, seat
from tests import person

SOURCE = Path(__file__).parents[1] / "src"
STEER = (sys.executable, "-B", "-m", "steer_it")
NOBODY = "only a person in a terminal, the Orchestrator or the Overseer can {} a session, and STEER-IT does not know this session as one of them"
KNOWN = "plum did not stop: STEER-IT cannot prove which process it is"
CLAUDE = """#!{python}
import json, os, subprocess, sys
from pathlib import Path
root, words = Path({root!r}), sys.argv[1:]
if words[0] == "agents":
    print(json.dumps([json.loads(each.read_text()) for each in (root / "listed").glob("*.json")]))
elif words[0] == "session":
    beside = root / f"listed-{{os.getpid()}}"
    beside.write_text(json.dumps({{"pid": os.getpid(), "sessionId": words[1], "name": words[2], "kind": "interactive", "status": "busy", "cwd": str(root)}}))
    beside.replace(root / "listed" / f"{{os.getpid()}}.json")
    sys.exit(subprocess.run(words[3:]).returncode)
else:
    with (root / "calls").open("a") as out:
        out.write(" ".join(words) + "\\n")
"""


class WhoStops(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("bin", "listed", "home", "run"):
            (self.root / name).mkdir()
        self.tool("claude")
        self.plum = self.live("plum", kind="background", id="0a1b", status="idle")
        self.env = {
            "PATH": str(self.root / "bin"), "PYTHONPATH": str(SOURCE), "HOME": str(self.root), "CLAUDE_CONFIG_DIR": str(self.root / "home"),
            "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_RUNTIME_DIR": str(self.root / "run"),
        }

    def tool(self, name):
        program = self.root / "bin" / name
        program.write_text(CLAUDE.format(python=sys.executable, root=str(self.root)))
        program.chmod(0o755)
        return str(program)

    def live(self, name, **more):
        process = subprocess.Popen(["/bin/sleep", "600"], env={})
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        entry = {"pid": process.pid, "sessionId": f"id-{name}", "name": name, "kind": "interactive", "status": "busy", "cwd": str(self.root)}
        (self.root / "listed" / f"{process.pid}.json").write_text(json.dumps(entry | more))
        return process.pid

    def session(self, name, *commands, tool="claude", run=person.detached, **variables):
        words = [self.tool(tool), "session", f"id-{name}", name, "/bin/sh", "-c", "; ".join(commands)]
        return run(*words, cwd=self.root, env=self.env | {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": f"id-{name}"} | variables)

    def leads(self, kind, session, pid):
        with mock.patch.dict(os.environ, self.env):
            role_holder.begins(kind, session, pid)

    def calls(self):
        place = self.root / "calls"
        return place.read_text().splitlines() if place.exists() else []

    def assert_nobody(self, done, verb="stop"):
        self.assertIn(NOBODY.format(verb), done.stderr)
        self.assertIn(f"Run it in a terminal yourself: steer {verb} plum", done.stderr)
        self.assertEqual((done.returncode, self.calls()), (1, []))

    def test_a_stop_without_a_terminal_and_without_a_known_caller_is_refused(self):
        for verb in ("stop", "restart"):
            with self.subTest(verb):
                self.assert_nobody(person.detached(*STEER, verb, "plum", cwd=self.root, env=self.env), verb)

    def test_a_person_in_a_terminal_stops_a_session(self):
        done = person.in_a_terminal(*STEER, "stop", "plum", cwd=self.root, env=self.env)
        self.assertEqual((done.returncode, done.stderr, self.calls()), (0, "", ["stop 0a1b"]))

    def test_a_person_in_a_terminal_stops_a_session_with_a_pipe_or_a_redirect(self):
        stop = shlex.join([*STEER, "stop"])
        for command in (f"echo y | {stop} plum", f"echo plum | while read -r name; do {stop} $name; done", f"{stop} plum < /dev/null"):
            with self.subTest(command=command):
                done = person.in_a_terminal("/bin/sh", "-c", command, cwd=self.root, env=self.env)
                self.assertEqual((done.returncode, done.stderr, self.calls()), (0, "", ["stop 0a1b"]))
                (self.root / "calls").unlink()
                self.assert_nobody(person.detached("/bin/sh", "-c", command, cwd=self.root, env=self.env))

    def test_the_end_of_a_second_steer_it_needs_a_person_for_its_open_session(self):
        (self.root / "state/steer-it/beside/trial").mkdir(parents=True)
        plum = self.plum
        (place := self.root / "home/jobs/job").mkdir(parents=True)
        (place / "state.json").write_text(json.dumps({"respawnFlags": ["--settings", json.dumps({"env": {beside.VARIABLE: "trial"}})]}))
        (self.root / "home/sessions").mkdir()
        (self.root / f"home/sessions/{plum}.json").write_text(json.dumps({"sessionId": "id-plum", "pid": plum, "jobId": "job"}))
        (tmux := self.root / "bin/tmux").write_text("#!/bin/sh\nexit 1\n")
        tmux.chmod(0o755)
        end = (*STEER, "beside", "trial", "--end")
        done = person.detached(*end, cwd=self.root, env=self.env)
        self.assertEqual((done.returncode, self.calls()), (1, []))
        self.assertIn("Run it in a terminal yourself: steer stop plum", done.stderr)
        self.assertIn("trial still runs, because these sessions did not end: plum", done.stderr)
        done = person.in_a_terminal(*end, cwd=self.root, env=self.env)
        self.assertEqual((done.returncode, self.calls()), (0, ["stop 0a1b"]), done.stderr)
        self.assertIn("Ended plum", done.stdout)

    def test_a_command_that_an_agent_left_behind_in_the_terminal_is_no_person(self):
        orphan = f"import os, subprocess, time\nparent = os.getpid()\nif not os.fork():\n    while os.getppid() == parent:\n        time.sleep(0.01)\n    done = subprocess.run({[*STEER, 'stop', 'plum']!r}, stdin=subprocess.DEVNULL, capture_output=True, text=True)\n    open('part', 'w').write(done.stderr)\n    os.replace('part', 'left')"
        left = shlex.join(["/usr/bin/env", "-u", "CLAUDECODE", "-u", "CLAUDE_CODE_SESSION_ID", sys.executable, "-c", orphan])
        self.session("pear", left, "while [ ! -e left ]; do /bin/sleep 0.05; done", run=person.in_a_terminal)
        self.assertIn(NOBODY.format("stop"), (self.root / "left").read_text())
        self.assertEqual(self.calls(), [])

    def test_a_cockpit_is_known_by_its_own_program_and_not_by_a_word(self):
        python = "/usr/bin/python3"
        for words in (["steer"], ["/bin/steer", "watch"], [python, "/bin/steer", "watch"], [python, "-m", "steer_it"], [python, "-X", "dev", "-B", "-m", "steer_it", "watch"], ["steer", "--host"], ["steer", "--plain"]):
            with self.subTest(words=words):
                self.assertIn(caller._command(words), caller.COCKPITS)
        for words in ([], ["vim", "steer"], ["cat", "-m", "steer_it"], [python], [python, "notes.py", "steer"], [python, "-c", "pass", "steer"], ["steer", "stop", "plum"]):
            with self.subTest(words=words):
                self.assertNotIn(caller._command(words), caller.COCKPITS)

    def test_a_session_without_its_variables_is_no_person(self):
        bare = shlex.join(["/usr/bin/env", "-u", "CLAUDECODE", "-u", "CLAUDE_CODE_SESSION_ID", *STEER])
        deep = " ".join(["/bin/sh -c '\"$0\" \"$@\"; exit $?'"] * 10)
        for run in (person.detached, person.in_a_terminal):
            for command in (f"{bare} stop plum", f"{deep} {bare} stop plum"):
                with self.subTest(run=run.__name__, command=command):
                    self.assert_nobody(self.session("pear", command, run=run))

    def test_a_variable_of_another_session_gives_no_right(self):
        self.leads("orchestrator", "id-lead", self.live("lead"))
        for verb in ("stop", "restart"):
            with self.subTest(verb):
                self.assert_nobody(self.session("pear", shlex.join([*STEER, verb, "plum"]), CLAUDE_CODE_SESSION_ID="id-lead"), verb)

    def test_a_variable_of_an_agent_without_its_process_is_no_person(self):
        self.leads("orchestrator", "id-lead", self.live("lead"))
        given = self.env | {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "id-lead"}
        self.assert_nobody(person.in_a_terminal(*STEER, "stop", "plum", cwd=self.root, env=given))

    def test_a_seat_that_a_session_took_by_itself_gives_no_right(self):
        self.live("Orchestrator")
        for verb in ("stop", "restart"):
            with self.subTest(verb):
                done = self.session("pear", shlex.join([*STEER, "seat", "claim"]), shlex.join([*STEER, verb, "plum"]))
                self.assertIn("Overseer seat: held by id-pear", done.stdout)
                self.assert_nobody(done, verb)

    def test_an_event_with_the_id_of_an_ended_role_gives_a_worker_no_right(self):
        ended = subprocess.Popen(["/bin/sleep", "600"], env={})
        for kind in ("orchestrator", "overseer"):
            self.leads(kind, "id-lead", ended.pid)
        ended.kill()
        ended.wait(10)
        event = shlex.quote(json.dumps({"hook_event_name": "SessionStart", "session_id": "id-lead"}))
        own = event.replace("id-lead", "id-pear")
        steps = [f"echo {each} | {shlex.join([*STEER, 'hook', '--state'])}" for each in (event, own)]
        for verb in ("stop", "restart"):
            with self.subTest(verb):
                self.assert_nobody(self.session("pear", *steps, shlex.join([*STEER, "seat", "claim"]), shlex.join([*STEER, verb, "plum"])), verb)
        done = self.session("lead", steps[0], shlex.join([*STEER, "stop", "plum"]))
        self.assertIn(KNOWN, done.stderr)
        kept = json.loads((self.root / "state/steer-it" / role_holder.FILE).read_text())
        self.assertEqual(kept["id"], "id-lead")
        self.assertNotEqual(kept["process"][0], ended.pid)

    def test_a_worker_with_the_name_orchestrator_is_refused(self):
        for verb in ("stop", "restart"):
            with self.subTest(verb):
                done = self.session("Orchestrator", shlex.join([*STEER, "seat", "claim", "--session", "id-pear"]), shlex.join([*STEER, verb, "plum"]))
                self.assertIn("Overseer seat: held by id-pear", done.stdout)
                self.assert_nobody(done, verb)
                for place in (self.root / "listed").glob("*.json"):
                    if json.loads(place.read_text())["name"] == "Orchestrator":
                        place.unlink()

    def test_the_orchestrator_and_the_overseer_that_steer_it_started_are_known(self):
        begins = lambda kind, name: shlex.join([sys.executable, "-c", f"from steer_it import role_holder; role_holder.begins({kind!r}, 'id-{name}')"])
        stop = shlex.join([*STEER, "stop", "plum"])
        done = self.session("lead", begins("orchestrator", "lead"), stop, CLAUDE_CODE_SESSION_ID="an-old-id")
        self.assertIn(KNOWN, done.stderr)
        self.live("Orchestrator")
        self.assert_nobody(self.session("fig", begins("overseer", "fig"), stop))
        done = self.session("lime", begins("overseer", "lime"), shlex.join([*STEER, "seat", "claim"]), stop)
        self.assertIn(KNOWN, done.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_program_whose_environment_cannot_be_read_is_no_person(self):
        own = os.getpid()
        with mock.patch.object(caller.lifecycle, "ancestors", return_value=[1]), mock.patch.object(caller, "_leader_at_a_terminal", return_value=own), mock.patch.object(caller.seen, "vendor", return_value=None):
            for read, person_there in (({"return_value": b"TERM=xterm\0"}, True), ({"side_effect": PermissionError}, False)):
                with self.subTest(person=person_there), mock.patch.object(Path, "read_bytes", **read):
                    self.assertEqual(caller.of(own), caller.Caller(person=person_there))

    def test_codex_and_copilot_stop_nothing(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool):
                done = self.session("pear", "unset CLAUDECODE CLAUDE_CODE_SESSION_ID", shlex.join([*STEER, "stop", "plum"]), tool=tool)
                self.assertIn("steer stop does not run in a Codex or Copilot session", done.stderr)
                self.assertEqual((done.returncode, self.calls()), (1, []))


if __name__ == "__main__":
    unittest.main()
