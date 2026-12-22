import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / ".basicly" / "core"
CHECKS = ("secret-scan.py", "local_runs.py", "guard_related.py", "guard_shell.py", "guard_rules.json")
INSIDE = "steer_it/bundled/"
SESSION = "0a1b2c3d-made-up"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundled(wheel: Path) -> dict[str, str]:
    with zipfile.ZipFile(wheel) as held:
        return {name.removeprefix(INSIDE): sha(held.read(name)) for name in held.namelist() if name.startswith(INSIDE) and not name.endswith("/")}


class Built(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name).resolve()
        cls.direct = cls.build(ROOT, "direct", "--wheel")
        source = cls.build(ROOT, "source", "--sdist")
        shutil.unpack_archive(source, cls.base / "unpacked", filter="data")
        [unpacked] = (cls.base / "unpacked").iterdir()
        cls.from_source = cls.build(unpacked, "from-source", "--wheel")

    @classmethod
    def build(cls, project: Path, name: str, kind: str) -> Path:
        done = subprocess.run(["uv", "build", kind, "--out-dir", str(cls.base / name), str(project)], capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise AssertionError(done.stderr)
        [made] = [path for path in (cls.base / name).iterdir() if path.suffix in (".whl", ".gz")]
        return made

    def test_the_wheel_holds_the_tracker_and_the_checks_of_the_repository(self):
        kit = CORE / "kit" / "tracker"
        wanted = {f"tracker/{path.relative_to(kit).as_posix()}": path for path in kit.rglob("*") if path.is_file() and "__pycache__" not in path.parts}
        wanted |= {f"hooks/{name}": CORE / "hooks" / name for name in CHECKS} | {"LICENSE": ROOT / "LICENSE"}
        found = bundled(self.direct)
        with zipfile.ZipFile(self.direct) as held:
            manifest = json.loads(held.read(f"{INSIDE}manifest.json"))
        del found["manifest.json"]
        self.assertEqual(found, {name: sha(path.read_bytes()) for name, path in wanted.items()})
        self.assertEqual(manifest["files"], found)
        self.assertRegex(manifest["basicly"], r"^\d+\.\d+\.\d+$")

    def test_a_wheel_from_the_source_package_holds_the_same_files(self):
        self.assertEqual(bundled(self.from_source), bundled(self.direct))

    def test_an_installed_wheel_keeps_a_goal_with_no_basicly_on_the_machine(self):
        site, home, programs = self.base / "site", self.base / "home", self.base / "bin"
        with zipfile.ZipFile(self.from_source) as held:
            held.extractall(site)
        for folder in (home, programs):
            folder.mkdir()
        (programs / "git").symlink_to(shutil.which("git"))
        environment = {"PATH": str(programs), "HOME": str(home), "XDG_STATE_HOME": str(home / "state"), "PYTHONPATH": str(site), "CLAUDE_CONFIG_DIR": str(home), "CLAUDE_CODE_SESSION_ID": SESSION}
        place = self.base / "acme"

        def steer(*words, cwd=place, code=0):
            done = subprocess.run([sys.executable, "-B", "-m", "steer_it", *words], cwd=cwd, env=environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
            return done.stdout if code == 0 else done.stderr

        record = steer("workspace", "init", "acme", cwd=self.base).strip()
        started = json.loads(steer("ledger", "start", "--title", "Fix the pay button", "--why", "Two clicks make two charges.", "--check", "Two clicks make one charge."))
        child = started["record"]
        self.assertIn(f"steer ledger finish {child}", started["next"])
        day = datetime.now(UTC).date().isoformat()
        steer("ledger", "comment", record, "--text", f"[goal {day} acme]\nGoal: one click makes one charge on {child}\nProof: git -C acme log")
        self.assertIn("- acme: one click makes one charge", steer("brief", record))
        steer("report", child, "--state", "working", "--summary", "half done")
        token = "ghp_" + "Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z5A"
        self.assertIn("secret scanner flags", steer("report", child, "--state", "working", "--summary", token, code=1))
        shown = json.loads(steer("ledger", "show", child))
        self.assertEqual([note["text"].splitlines()[1:] for note in shown["comment_log"]], [["half done"]])
        read = "import json; from pathlib import Path; from steer_it import goal; print(json.dumps(goal.Ledger(Path.cwd()).held()))"
        done = subprocess.run([sys.executable, "-B", "-c", read], cwd=place, env=environment, capture_output=True, text=True, timeout=60)
        self.assertEqual({row["id"]: row["holder"] and row["holder"]["session"] for row in json.loads(done.stdout)}, {record: None, child: SESSION}, done.stderr)
        steer("ledger", "finish", child, "--result", "one charge", "--", "git", "--version")
        self.assertEqual(json.loads(steer("ledger", "show", child))["status"], "closed")
        thin = json.loads(steer("ledger", "child", record, "--title", "Made-up"))["record"]
        refused = steer("ledger", "claim", thin, code=1)
        self.assertIn("steer ledger claim", refused)
        self.assertNotIn("basicly-tracker", refused)
        check = "from steer_it import bundle; refuse = bundle.local_refusal(); print(bool(refuse('uv run pytest')), bool(refuse('git push origin main')))"
        done = subprocess.run([sys.executable, "-B", "-c", check], cwd=place, env=environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout, "True False\n", done.stderr)
        self.assertIn("it holds no record acme-none", steer("ledger", "show", "acme-none", code=1))
        (place / ".basicly" / "ledger" / ".kit-version").write_text("0.0.1\n")
        self.assertRegex(steer("ledger", "ready", code=1), r"made for tracker 0\.0\.1, and this STEER-IT brings tracker \d+\.\d+\.\d+, so nothing ran\. Install the STEER-IT version")


if __name__ == "__main__":
    unittest.main()
