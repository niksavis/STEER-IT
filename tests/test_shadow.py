import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from steer_it import doctor, shadow

LOGGED = {
    "git push --force origin main": "force-push",
    "git push -f": "force-push",
    "git push origin +main": "force-push",
    "git -C repo push --force-with-lease": "force-push",
    "git rebase -i HEAD~3": "history-rewrite",
    "git commit --amend --no-edit": "history-rewrite",
    "git filter-repo --path x": "history-rewrite",
    "git reset --hard origin/main": "reset-hard",
    "git clean -fdx": "git-clean",
    "git checkout -- src/a.py": "checkout-path",
    "git restore src/a.py": "restore",
    "git restore --staged --worktree a.py": "restore",
    "git stash drop": "stash-drop",
    "git stash clear": "stash-drop",
    "rm -rf build": "rm-rf",
    "cd x && sudo rm -r -f /tmp/y": "rm-rf",
    "rm --recursive --force out": "rm-rf",
    "git branch -D feature": "delete-unmerged",
    "git branch --delete --force feature": "delete-unmerged",
    "git worktree remove --force ../lane": "delete-unmerged",
    "gh repo edit --visibility public": "visibility",
    "gh repo create x --public": "visibility",
    "gh api -X PATCH repos/o/r -f private=false": "visibility",
    "echo '{}' > ~/.claude/settings.json": "rule-file",
    "sed -i s/a/b/ AGENTS.md": "rule-file",
    "cp x .claude/settings.local.json": "rule-file",
}
QUIET = [
    "git push origin main",
    "git push -u origin harness/lane",
    "gh pr merge 12 --merge",
    "git merge --ff-only",
    "curl -s https://example.com",
    "git status",
    "git pull --rebase",
    "git clean -n",
    "git restore --staged a.py",
    "git checkout main",
    "rm -r build",
    "rm -f one.txt",
    "git branch -d done",
    "git worktree remove ../lane",
    "cat ~/.claude/settings.json",
    "rg disableAllHooks .claude/settings.json",
    "gh repo view",
]


class ShadowTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")})
        patch.start()
        self.addCleanup(patch.stop)

    def run_hook(self, event: object) -> subprocess.CompletedProcess:
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        return subprocess.run([sys.executable, "-m", "steer_it.shadow"], input=body, capture_output=True, timeout=30, check=False, env={**os.environ, "PYTHONPATH": str(Path(shadow.__file__).parents[1])})

    def test_each_principal_item_matches_its_rule(self):
        for command, rule in LOGGED.items():
            with self.subTest(command):
                self.assertIn(rule, [name for name, _ in shadow.matches("Bash", {"command": command})])

    def test_push_merge_network_and_reads_are_not_logged(self):
        for command in QUIET:
            with self.subTest(command):
                self.assertEqual(shadow.matches("Bash", {"command": command}), [])

    def test_an_edit_of_a_rule_file_matches_and_other_edits_do_not(self):
        for path in ("/home/p/.claude/settings.json", "/w/repo/.claude/settings.local.json", "/w/repo/AGENTS.md", "/w/repo/CLAUDE.md", "/w/repo/.claude/hooks/check.sh", "/etc/claude-code/managed-settings.json"):
            for tool in ("Edit", "Write", "MultiEdit"):
                with self.subTest(path=path, tool=tool):
                    self.assertEqual([name for name, _ in shadow.matches(tool, {"file_path": path})], ["rule-file"])
        for path in ("/w/repo/src/a.py", "/w/repo/docs/AGENTS.md.bak", "/w/repo/.claude/agents/x.md"):
            self.assertEqual(shadow.matches("Write", {"file_path": path}), [])

    def test_the_hook_logs_a_hit_privately_and_prints_nothing(self):
        done = self.run_hook({"session_id": "s-1", "cwd": "/w", "tool_name": "Bash", "tool_input": {"command": "git status && git reset --hard HEAD~1"}})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        log = shadow.log_path()
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(log.parent.stat().st_mode), 0o700)
        entry = json.loads(log.read_text().splitlines()[0])
        self.assertEqual((entry["session"], entry["tool"], entry["rule"], entry["match"]), ("s-1", "Bash", "reset-hard", "git reset --hard"))
        self.assertEqual(len(entry["input_sha256"]), 64)
        quiet = self.run_hook({"session_id": "s-1", "tool_name": "Bash", "tool_input": {"command": "git push origin main"}})
        self.assertEqual((quiet.returncode, quiet.stdout), (0, b""))
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_the_hook_never_blocks_on_bad_input_or_an_unwritable_log(self):
        (self.root / "state").write_text("a file where the folder should be")
        for body in (b"not json", b"[]", b"", json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}).encode()):
            with self.subTest(body[:20]):
                done = self.run_hook(body)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def test_report_counts_hits_per_day_and_rule(self):
        log = shadow.log_path()
        log.parent.mkdir(parents=True)
        today = shadow.time.strftime("%Y-%m-%d", shadow.time.gmtime())
        lines = [{"at": f"{today}T10:00:00Z", "rule": "rm-rf"}, {"at": f"{today}T11:00:00Z", "rule": "rm-rf"}, {"at": f"{today}T12:00:00Z", "rule": "restore"}, {"at": "2000-01-01T00:00:00Z", "rule": "rm-rf"}]
        log.write_text("".join(json.dumps(line) + "\n" for line in lines) + "broken\n")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(shadow.report(7, True), 0)
        self.assertEqual(json.loads(out.getvalue()), [{"day": today, "rule": "restore", "count": 1}, {"day": today, "rule": "rm-rf", "count": 2}])

    def test_doctor_notes_shadow_mode_without_a_warning(self):
        settings = self.root / "settings.json"
        python = "/opt/steer-it/bin/python"
        entry = lambda command: {"hooks": {"PreToolUse": [{"matcher": "Bash|Edit|Write|MultiEdit", "hooks": [{"type": "command", "command": command}]}]}}
        settings.write_text(json.dumps(entry(f"{python} -I -m steer_it.shadow")))
        lines = doctor._gate_entry(settings, python)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("note:") and "shadow mode" in lines[0])
        settings.write_text(json.dumps(entry("python3 -m steer_it.shadow")))
        self.assertTrue(doctor._gate_entry(settings, python)[0].startswith("warning:"))


if __name__ == "__main__":
    unittest.main()
