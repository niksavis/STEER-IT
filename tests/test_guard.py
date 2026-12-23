import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import guard

OLD_TEST = "def test_one():\n    assert True\n"
NEW_TEST = "\n\ndef test_two():\n    assert 1\n"
ROWS = [
    ("a doc in the lane", "Write", {"file_path": "{lane}/docs/note.md", "content": "x"}, "{lane}", "allow"),
    ("a relative doc path in the lane", "Write", {"file_path": "docs/deep/note.md", "content": "x"}, "{lane}", "allow"),
    ("a changelog fragment", "Edit", {"file_path": "{lane}/changelog.d/1.md", "old_string": "a", "new_string": "b"}, "{lane}", "allow"),
    ("a skill reference", "Write", {"file_path": "{lane}/.agents/skills/tidy/references/how.md", "content": "x"}, "{lane}", "allow"),
    ("the Overseer reference", "Write", {"file_path": "{lane}/.agents/skills/orchestration/references/overseer.md", "content": "x"}, "{lane}", "block"),
    ("a hidden doc", "Write", {"file_path": "{lane}/docs/.hidden.md", "content": "x"}, "{lane}", "block"),
    ("an instruction file in docs", "Write", {"file_path": "{lane}/docs/CLAUDE.md", "content": "x"}, "{lane}", "block"),
    ("AGENTS.md at the top", "Write", {"file_path": "{lane}/AGENTS.md", "content": "x"}, "{lane}", "block"),
    ("source code", "Edit", {"file_path": "{lane}/src/app.py", "old_string": "a", "new_string": "b"}, "{lane}", "block"),
    ("a new test file", "Write", {"file_path": "{lane}/tests/test_new.py", "content": "def test_a():\n    pass\n"}, "{lane}", "allow"),
    ("a new test at the end of an old file", "Edit", {"file_path": "{lane}/tests/test_old.py", "old_string": OLD_TEST, "new_string": OLD_TEST + NEW_TEST}, "{lane}", "allow"),
    ("a whole old test file with a new test at the end", "Write", {"file_path": "{lane}/tests/test_old.py", "content": OLD_TEST + NEW_TEST}, "{lane}", "allow"),
    ("a changed old test", "Edit", {"file_path": "{lane}/tests/test_old.py", "old_string": "assert True", "new_string": "assert False"}, "{lane}", "block"),
    ("a skip added at the end", "Edit", {"file_path": "{lane}/tests/test_old.py", "old_string": OLD_TEST, "new_string": OLD_TEST + "\n\ndef test_two():\n    pytest.skip()\n"}, "{lane}", "block"),
    ("a test name that exists", "Edit", {"file_path": "{lane}/tests/test_old.py", "old_string": OLD_TEST, "new_string": OLD_TEST + "\n\ndef test_one():\n    pass\n"}, "{lane}", "block"),
    ("a MultiEdit of an old test file", "MultiEdit", {"file_path": "{lane}/tests/test_old.py", "edits": []}, "{lane}", "block"),
    ("a notebook in docs", "NotebookEdit", {"notebook_path": "{lane}/docs/book.md", "new_source": "x"}, "{lane}", "allow"),
    ("the Overseer memory", "Write", {"file_path": "{ws}/.basicly-local/overseer/memory.md", "content": "x"}, "{ws}", "allow"),
    ("the Overseer state", "Edit", {"file_path": "{ws}/.basicly-local/overseer/state.json", "old_string": "a", "new_string": "b"}, "{proj}", "allow"),
    ("the Overseer rules", "Write", {"file_path": "{ws}/.basicly-local/overseer/rules.md", "content": "x"}, "{ws}", "block"),
    ("a doc in the main checkout", "Write", {"file_path": "{proj}/docs/note.md", "content": "x"}, "{proj}", "block"),
    ("a path with ~", "Write", {"file_path": "~/docs/note.md", "content": "x"}, "{lane}", "block"),
    ("a lane of another role", "Write", {"file_path": "{ws}/proj.worktrees/worker-abc/docs/note.md", "content": "x"}, "{lane}", "block"),
    ("an overseer folder that git does not know", "Write", {"file_path": "{ws}/proj.worktrees/overseer-fake/docs/note.md", "content": "x"}, "{lane}", "block"),
    ("a tool input that is not an object", "Write", "docs/note.md", "{lane}", "block"),
    ("an event without a folder", "Write", {"file_path": "{lane}/docs/note.md"}, None, "block"),
    ("an event without a path", "Edit", {"old_string": "a"}, "{lane}", "block"),
    ("a git read", "Bash", {"command": "git log -1"}, "{lane}", "allow"),
    ("git status in the workspace", "Bash", {"command": "git status"}, "{ws}", "allow"),
    ("a push", "Bash", {"command": "git push"}, "{lane}", "block"),
    ("git add -A in the lane", "Bash", {"command": "git add -A"}, "{lane}", "allow"),
    ("git add of a file in the lane", "Bash", {"command": "git add docs/x.md"}, "{lane}", "allow"),
    ("git add in the main checkout", "Bash", {"command": "git add -A"}, "{proj}", "block"),
    ("a commit of a doc, alone", "Bash", {"command": "git commit -m 'docs: x' -- docs/x.md"}, "{lane}", "allow"),
    ("a commit of source", "Bash", {"command": "git commit -m 'x' -- src/a.py"}, "{lane}", "block"),
    ("a commit without file names", "Bash", {"command": "git commit -m 'x'"}, "{lane}", "block"),
    ("a commit chained after add", "Bash", {"command": "git add -A && git commit -m 'x' -- docs/x.md"}, "{lane}", "block"),
    ("git -C a read", "Bash", {"command": "git -C {proj} log -1"}, "{ws}", "allow"),
    ("a diff that writes a file", "Bash", {"command": "git diff --output=x"}, "{lane}", "block"),
    ("a branch list", "Bash", {"command": "git branch --list"}, "{lane}", "allow"),
    ("a branch delete", "Bash", {"command": "git branch -D x"}, "{lane}", "block"),
    ("a fetch", "Bash", {"command": "git fetch origin"}, "{lane}", "allow"),
    ("gh pr view", "Bash", {"command": "gh pr view 1"}, "{lane}", "allow"),
    ("gh pr merge", "Bash", {"command": "gh pr merge 1"}, "{lane}", "block"),
    ("rg", "Bash", {"command": "rg foo"}, "{lane}", "allow"),
    ("rg with a preprocessor", "Bash", {"command": "rg --pre cat foo"}, "{lane}", "block"),
    ("plain words in a pipe", "Bash", {"command": "ls && cat README.md | wc -l"}, "{lane}", "allow"),
    ("a variable", "Bash", {"command": "echo $HOME"}, "{lane}", "block"),
    ("a redirect", "Bash", {"command": "ls > out"}, "{lane}", "block"),
    ("cd to an absolute lane path", "Bash", {"command": "cd {lane} && git log -1"}, "{ws}", "allow"),
    ("cd to a bare folder name", "Bash", {"command": "cd docs && ls"}, "{lane}", "block"),
    ("rm", "Bash", {"command": "rm -f x"}, "{lane}", "block"),
    ("a tracker comment in the lane", "Bash", {"command": "python3 .basicly/core/kit/tracker/cli.py comment .basicly/ledger dev-1 'note'"}, "{lane}", "allow"),
    ("a tracker comment that relays a decision", "Bash", {"command": "python3 .basicly/core/kit/tracker/cli.py comment .basicly/ledger dev-1 '[decision x'"}, "{lane}", "block"),
    ("a tracker vault claim", "Bash", {"command": "python3 .basicly/core/kit/tracker/cli.py claim .basicly/ledger dev-1 --vault x"}, "{lane}", "block"),
    ("basicly tracker show", "Bash", {"command": "basicly tracker show dev-1"}, "{lane}", "allow"),
    ("basicly tracker comment", "Bash", {"command": "basicly tracker comment dev-1 x"}, "{lane}", "block"),
    ("an overseer lane create", "Bash", {"command": "basicly worktree create overseer-new"}, "{ws}", "allow"),
    ("another lane create", "Bash", {"command": "basicly worktree create other"}, "{ws}", "block"),
    ("basicly check in the lane", "Bash", {"command": "basicly check"}, "{lane}", "allow"),
    ("basicly check outside a lane", "Bash", {"command": "basicly check"}, "{ws}", "block"),
    ("uv run basicly check in the lane", "Bash", {"command": "uv run basicly check"}, "{lane}", "allow"),
    ("orch decide", "Bash", {"command": "orch decide x"}, "{ws}", "block"),
    ("orch send", "Bash", {"command": "orch send x"}, "{ws}", "block"),
    ("orch brief", "Bash", {"command": "orch brief"}, "{ws}", "allow"),
    ("orch state set", "Bash", {"command": "orch state set --state working"}, "{ws}", "allow"),
    ("orch state set for another session", "Bash", {"command": "orch state set --session x"}, "{ws}", "block"),
    ("Monitor", "Monitor", {"command":"ls"}, "{lane}", "block"),
    ("PowerShell", "PowerShell", {"command":"ls"}, "{lane}", "block"),
    ("SendMessage to the Orchestrator", "SendMessage", {"to":"Orchestrator","message":"x"}, "{lane}", "allow"),
    ("SendMessage to a worker", "SendMessage", {"to":"basicly","message":"x"}, "{lane}", "block"),
    ("a durable CronCreate", "CronCreate", {"cron":"0 1 * * *","prompt":"x","durable":True}, "{lane}", "block"),
    ("a CronCreate that ends with the session", "CronCreate", {"cron":"0 1 * * *","prompt":"x"}, "{lane}", "allow"),
    ("Read", "Read", {"file_path":"/etc/hostname"}, "{lane}", "allow"),
    ("REPL", "REPL", {"code":"1"}, "{lane}", "allow"),
    ("Agent", "Agent", {"prompt":"x"}, "{lane}", "block"),
    ("an MCP tool", "mcp__x__y", {}, "{lane}", "block"),
    ("Bash with a tool input that is not an object", "Bash", "ls", "{lane}", "block"),
]
RECORD_ROWS = [
    ("an overseer lane create with the record first", "Bash", {"command": "basicly worktree create --record dev-ab1 overseer-new"}, "{ws}", "allow"),
    ("an overseer lane create with the record last", "Bash", {"command": "basicly worktree create overseer-new --record dev-ab1.2"}, "{ws}", "allow"),
    ("a lane create with a bad record", "Bash", {"command": "basicly worktree create --record Dev_1 overseer-new"}, "{ws}", "block"),
    ("a lane create with a record that is a flag", "Bash", {"command": "basicly worktree create --record --base overseer-new"}, "{ws}", "block"),
    ("another lane create with a record", "Bash", {"command": "basicly worktree create --record dev-ab1 other"}, "{ws}", "block"),
    ("a lane create with a record and an extra argument", "Bash", {"command": "basicly worktree create --record dev-ab1 overseer-new --base main"}, "{ws}", "block"),
    ("a lane create with the record as one word", "Bash", {"command": "basicly worktree create --record=dev-ab1 overseer-new"}, "{ws}", "block"),
    ("a lane cleanup with a record", "Bash", {"command": "basicly worktree cleanup --record dev-ab1 overseer-new"}, "{ws}", "block"),
    ("a lane create with two records", "Bash", {"command": "basicly worktree create --record dev-ab1 --record dev-ab2 overseer-new"}, "{ws}", "block"),
]
MAPPED = [
    ("the seat check", "orch overseer check", "steer-it overseer check", "allow"),
    ("the sleep", "orch overseer sleep", "steer-it overseer sleep", "allow"),
    ("a release with a handover id", "orch overseer release --handover demo-ab1#ev-0a1b", "steer-it seat release --handover demo-ab1#ev-0a1b", "allow"),
    ("a release with the id after =", "orch overseer release --handover=demo-ab1.2#ev-0a1b", "steer-it seat release --handover=demo-ab1.2#ev-0a1b", "allow"),
    ("a release with a bad id", "orch overseer release --handover demo-ab1", "steer-it seat release --handover demo-ab1", "block"),
    ("a release without an id", "orch overseer release", "steer-it seat release", "allow"),
    ("the wake", "orch overseer wake --session s", "steer-it overseer wake --session s", "block"),
    ("the seat stop", "orch overseer stop", "steer-it seat stop", "block"),
]


def git(*arguments, cwd):
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main", *arguments], cwd=cwd, check=True, capture_output=True, env=clean)


def scaffold(root: Path) -> dict:
    project = root / "proj"
    (root / ".steer-it").mkdir()
    (root / ".steer-it" / "workspace.toml").write_text("")
    (root / ".orchestrator").mkdir()
    (root / ".basicly-local" / "overseer").mkdir(parents=True)
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_old.py").write_text(OLD_TEST)
    git("init", "-q", cwd=project)
    git("add", "-A", cwd=project)
    git("commit", "-q", "-m", "start", cwd=project)
    for name in ("overseer-abc", "worker-abc"):
        git("worktree", "add", "-q", "-b", name, str(root / "proj.worktrees" / name), cwd=project)
    fake = root / "proj.worktrees" / "overseer-fake"
    fake.mkdir()
    (fake / ".git").write_text("gitdir: /nowhere/.git/worktrees/overseer-fake\n")
    return {"ws": str(root), "proj": str(project), "lane": str(root / "proj.worktrees" / "overseer-abc")}


def fill(value, places):
    if isinstance(value, str):
        for key, path in places.items():
            value = value.replace("{" + key + "}", path)
        return value
    if isinstance(value, dict):
        return {key: fill(item, places) for key, item in value.items()}
    return value


def event(row, places):
    _, tool, tool_input, cwd, _ = row
    made = {"hook_event_name": "PreToolUse", "agent_type": "overseer", "tool_name": tool, "tool_input": fill(tool_input, places)}
    if cwd is not None:
        made["cwd"] = fill(cwd, places)
    return made


def steer_it_verdict(made):
    try:
        return "allow" if guard.refusal(made) is None else "block"
    except Exception:
        return "block"


class Parity(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.places = scaffold(self.root)

    def test_the_steer_it_guard_gives_the_recorded_orch_verdict_on_each_row(self):
        for row in ROWS:
            with self.subTest(row[0]):
                self.assertEqual(steer_it_verdict(event(row, self.places)), row[4])

    @unittest.skipUnless(shutil.which("orch-overseer-guard"), "orch-overseer-guard is not installed here; the recorded verdicts stand in for it")
    def test_the_orch_guard_still_gives_the_recorded_verdicts(self):
        environment = {**os.environ, "ORCH_STATE_ROOT": str(self.root / ".orchestrator")}
        for row in ROWS:
            with self.subTest(row[0]):
                done = subprocess.run(["orch-overseer-guard"], input=json.dumps(event(row, self.places)), capture_output=True, text=True, env=environment, check=False)
                self.assertEqual({0: "allow", 2: "block"}.get(done.returncode, f"exit {done.returncode}"), row[4], done.stderr)

    def test_the_overseer_runs_each_command_of_its_text_and_no_order(self):
        rows = [(command, "allow") for command in (
            "steer needs", "steer status", "steer pace", "steer facts stale", "steer brief ws-1", "steer ledger list --summary", "steer ledger show ws-1",
            "steer ledger comment ws-1 --text '[overseer] a finding'", "steer overseer check", "steer overseer sleep", "steer seat release --handover ws-1#ev-0a1b",
            "steer health", "steer health --all", "steer health --json", "steer restart plum", "steer restart plum --autocompact 200k",
        )]
        rows += [(command, "block") for command in (
            "steer brief --ledger x", "steer facts set a b", "steer ledger comment ws-1 --text '[decision x]'", "steer ledger comment ws-1 --vault x", "steer ledger sync",
            "steer ledger comment ws-1 --text '[goal 2026-12-22 a]'", "steer ledger comment ws-1 --text 'x [exempt 2026-12-22 a]'",
            *(f"steer ledger comment ws-1 --text '[{tag} 2026-12-22 10:00 UTC] a'" for tag in ("handover", "owner", "void", "accepted", "report", "approval", "Owner", "reopen", "standing")), "steer ledger close ws-1", "steer ledger confirm ws-1", "steer ledger update ws-1", "steer ledger create",
            "steer send --order --to a", "steer decide --record ws-1", "steer goal confirm", "steer goal set --repo a", "steer start a", "steer ledger",
            "steer health --all --json", "steer restart", "steer restart --hard", "steer restart plum --hard", "steer restart --hard plum", "steer restart plum --autocompact 200k --hard", "steer restart plum --autocompact --hard",
            "steer restart plum pear", "steer restart plum --autocompact", "steer restart plum --autocompact auto", "steer restart 'plum;kill 1'", "steer restart plum; kill 1", "steer move plum", "kill 1",
        )]
        for command, verdict in rows:
            with self.subTest(command):
                self.assertEqual(steer_it_verdict(event((command, "Bash", {"command": command}, "{ws}", verdict), self.places)), verdict)
        for command in ("steer ledger comment ws-1 --text x", "steer restart plum"):
            self.assertEqual(steer_it_verdict(event(("", "Bash", {"command": command}, "{proj}", ""), self.places)), "block")
        for tag, verdict in (("overseer", "allow"), ("handover", "allow"), ("goal", "block"), ("exempt", "block"), ("reopen", "block"), ("standing", "block"), ("void", "block"), ("accepted", "block")):
            with self.subTest(tag):
                command = f"python3 .basicly/core/kit/tracker/cli.py comment .basicly/ledger dev-1 '[{tag} 2026-12-22 a]'"
                self.assertEqual(steer_it_verdict(event((tag, "Bash", {"command": command}, "{lane}", verdict), self.places)), verdict)

    def test_the_overseer_writes_its_memory_and_not_its_rules_in_the_private_folder(self):
        (self.root / ".basicly-local").rename(self.root / ".steer-it-private")
        for name, verdict in (("overseer/memory.md", "allow"), ("overseer/state.json", "allow"), ("overseer/rules.md", "block"), ("lessons/lessons.jsonl", "block")):
            with self.subTest(name):
                given = {"file_path": f"{{ws}}/.steer-it-private/{name}", "content": "x"}
                self.assertEqual(steer_it_verdict(event((name, "Write", given, "{ws}", verdict), self.places)), verdict)

    def test_a_lane_create_may_name_its_record_in_either_order_and_nothing_else(self):
        for row in RECORD_ROWS:
            with self.subTest(row[0]):
                self.assertEqual(steer_it_verdict(event(row, self.places)), row[4])

    @unittest.skipUnless(shutil.which("orch-overseer-guard"), "orch-overseer-guard is not installed here; the recorded verdicts stand in for it")
    def test_the_orch_guard_gives_the_same_verdicts_on_the_record_rows(self):
        environment = {**os.environ, "ORCH_STATE_ROOT": str(self.root / ".orchestrator")}
        for row in RECORD_ROWS:
            with self.subTest(row[0]):
                done = subprocess.run(["orch-overseer-guard"], input=json.dumps(event(row, self.places)), capture_output=True, text=True, env=environment, check=False)
                self.assertEqual({0: "allow", 2: "block"}.get(done.returncode, f"exit {done.returncode}"), row[4], done.stderr)

    def mapped(self, command):
        return ("map", "Bash", {"command": command}, "{lane}", None)

    def test_the_steer_it_seat_commands_take_the_place_of_the_orch_ones(self):
        for name, orch_command, steer_it_command, verdict in MAPPED:
            with self.subTest(name):
                for program in ("steer", "steer-it", "steerly"):
                    command = steer_it_command.replace("steer-it", program, 1)
                    self.assertEqual(steer_it_verdict(event(self.mapped(command), self.places)), verdict)
                self.assertEqual(steer_it_verdict(event(self.mapped(orch_command), self.places)), "block")

    @unittest.skipUnless(shutil.which("orch-overseer-guard"), "orch-overseer-guard is not installed here; the recorded verdicts stand in for it")
    def test_the_orch_guard_still_gives_the_recorded_verdicts_on_its_seat_commands(self):
        environment = {**os.environ, "ORCH_STATE_ROOT": str(self.root / ".orchestrator")}
        for name, orch_command, _, verdict in MAPPED:
            with self.subTest(name):
                done = subprocess.run(["orch-overseer-guard"], input=json.dumps(event(self.mapped(orch_command), self.places)), capture_output=True, text=True, env=environment, check=False)
                self.assertEqual({0: "allow", 2: "block"}.get(done.returncode, f"exit {done.returncode}"), verdict, done.stderr)

    def test_the_messages_name_the_fix(self):
        made = event(ROWS[20], self.places)
        with mock.patch.object(guard.shutil, "which", return_value="/x/basicly"):
            self.assertIn("is outside your lane. Make a lane with `basicly worktree create --record RECORD overseer-NAME`", guard.refusal(made))
        self.assertIn("src/app.py is not yours to change", guard.refusal(event(ROWS[8], self.places)))
        self.assertIn("so you may only add new test functions at its end", guard.refusal(event(ROWS[12], self.places)))

    def test_without_basicly_no_refusal_names_it_as_a_command_and_the_verdicts_are_the_same(self):
        more = [(command, "Bash", {"command": command}, "{lane}", "block") for command in ("basicly tracker create", "basicly tracker comment ws-1 x", "uv run basicly release", "uvx basicly check", "basicly release")]
        for row in [*ROWS, *RECORD_ROWS, *more]:
            with self.subTest(row[0]):
                with mock.patch.object(guard.shutil, "which", return_value="/x/basicly"):
                    self.assertEqual(steer_it_verdict(event(row, self.places)), row[4])
                with mock.patch.object(guard.shutil, "which", return_value=None):
                    self.assertEqual(steer_it_verdict(event(row, self.places)), row[4])
                    try:
                        said = guard.refusal(event(row, self.places)) or ""
                    except (KeyError, TypeError, AttributeError):
                        continue
                self.assertIsNone(re.search(r"(?<![./])\bbasicly (?!is not installed here)", said), said)

    def test_without_basicly_a_refused_write_names_a_step_that_works_in_a_new_workspace(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name).resolve()
        root = home / "new"
        root.mkdir()
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        environment |= {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "HOME": str(home), "XDG_STATE_HOME": str(home / "state"), "XDG_CONFIG_HOME": str(home / "config"), "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.org", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.org"}

        def steer(*words):
            done = subprocess.run([sys.executable, "-m", "steer_it", *words], cwd=root, env=environment, capture_output=True, text=True, check=False)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout

        steer("workspace", "init", ".")
        listed = json.loads(steer("ledger", "list", "--summary"))["records"]
        name = listed[0]["record"]
        with mock.patch.object(guard.shutil, "which", return_value=None):
            said = guard.refusal({"tool_name": "Write", "tool_input": {"file_path": str(root / "docs" / "note.md"), "content": "x"}, "cwd": str(root)})
            self.assertIn("from the workspace folder: steer ledger comment ID --text TEXT", said)
            command = f"steer ledger comment {name} --text 'a change'"
            self.assertIsNone(guard.refusal({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}))
        steer("ledger", "comment", name, "--text", "a change")
        self.assertIn("a change", steer("ledger", "show", name))

    def test_the_command_fails_closed(self):
        root = Path(__file__).resolve().parents[1]
        environment = {**os.environ, "PYTHONPATH": str(root / "src")}
        for raw, code in ((json.dumps(event(ROWS[0], self.places)), 0), (json.dumps(event(ROWS[8], self.places)), 2), ("not json", 2), (json.dumps(event(ROWS[24], self.places)), 2)):
            done = subprocess.run([sys.executable, "-m", "steer_it", "overseer", "guard"], input=raw, capture_output=True, text=True, env=environment, cwd=self.places["lane"], check=False)
            self.assertEqual(done.returncode, code, done.stderr)
        broken = subprocess.run([sys.executable, "-m", "steer_it", "overseer", "guard"], input="not json", capture_output=True, text=True, env=environment, check=False)
        self.assertIn("the check failed (JSONDecodeError), so the call is refused", broken.stderr)
        with mock.patch.object(guard.os, "_exit", side_effect=SystemExit) as ended, mock.patch.object(sys, "stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                guard.fail_closed(RuntimeError, RuntimeError("x"), None)
        ended.assert_called_once_with(2)


class OverseerReads(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.places = scaffold(Path(folder.name).resolve())

    def verdict(self, command):
        return steer_it_verdict(event(("read", "Bash", {"command": command}, "{lane}", None), self.places))

    def test_the_read_forms_of_orch_incidents_and_the_own_state_line_pass(self):
        for command in ("orch incidents", "orch incidents --help", "orch incidents --days 3", "orch incidents --days=14", "steer-it state set --state working --item dev-fhtch7", "steer-it state set --item dev-fhtch7 --now 'count refusals'"):
            with self.subTest(command):
                self.assertEqual(self.verdict(command), "allow")

    def test_a_write_or_another_form_next_to_them_is_still_refused(self):
        for command in ("orch incidents --days 3 --apply", "orch incidents --days x", "orch incidents --days", "orch incidents report", "orch incidents --days 3 > out.txt", "steer-it state set --item dev-fhtch7 --session other", "steer-it state set --item dev-1 --session=other", "steer-it state clear", "steer-it decide --item push", "orch state set --session other"):
            with self.subTest(command):
                self.assertEqual(self.verdict(command), "block")


class Shell(unittest.TestCase):
    def test_segments_split_like_orch(self):
        self.assertEqual([(s.before, s.words) for s in guard.segments("ls -1 && echo 'a b' | wc -l; git log 2>/dev/null || true")], [("", ["ls", "-1"]), ("&&", ["echo", "a b"]), ("|", ["wc", "-l"]), (";", ["git", "log"]), ("||", ["true"])])
        for text in ("echo $HOME", "ls > out", "echo `id`", 'echo "a$b"', "ls *"):
            self.assertIsNone(guard.segments(text), text)


if __name__ == "__main__":
    unittest.main()
