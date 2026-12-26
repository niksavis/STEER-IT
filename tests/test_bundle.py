import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from steer_it import bundle, tracker_run

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / ".basicly" / "core"
CHECKS = ("secret-scan.py", "local_runs.py", "guard_related.py", "guard_shell.py", "guard_rules.json")
INSIDE = "steer_it/bundled/"
PACK = "steer_it/pack/"
SESSION = "0a1b2c3d-made-up"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundled(wheel: Path, inside: str = INSIDE) -> dict[str, str]:
    with zipfile.ZipFile(wheel) as held:
        return {name.removeprefix(inside): sha(held.read(name)) for name in held.namelist() if name.startswith(inside) and not name.endswith("/")}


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

    def test_each_wheel_holds_all_skills_and_agents_with_their_licences(self):
        for wheel in (self.direct, self.from_source):
            with self.subTest(wheel.parent.name), zipfile.ZipFile(wheel) as held:
                found = bundled(wheel, PACK)
                del found["manifest.json"]
                self.assertEqual(found, json.loads(held.read(f"{PACK}manifest.json"))["files"])
                self.assertEqual({"LICENSE", "THIRD_PARTY_NOTICES.md"} - found.keys(), set())

    def test_the_build_keeps_a_licence_that_differs_from_the_one_of_this_repository(self):
        changed = shutil.copytree(next((self.base / "unpacked").iterdir()), self.base / "changed")
        (changed / "src" / PACK / "LICENSE").write_text("Made-up licence\n", encoding="utf-8")
        self.assertEqual(bundled(self.build(changed, "from-changed", "--wheel"), PACK)["LICENSE"], sha(b"Made-up licence\n"))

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


START = ("ledger", "start", "--title", "Fix the pay button", "--why", "Two clicks make two charges.", "--check", "Two clicks make one charge.")


class Shared(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.programs = self.base / "bin"
        self.programs.mkdir()
        (self.programs / "git").symlink_to(shutil.which("git"))
        self.environment = {"PATH": str(self.programs), "HOME": str(self.base), "PYTHONPATH": str(ROOT / "src"), "CLAUDE_CONFIG_DIR": str(self.base)}
        self.project = self.base / "acme"
        self.run_in(self.base, "git", "init", "-q", "--bare", "-b", "main", "vault.git")
        self.run_in(self.base, "git", "init", "-q", "acme")
        for name, value in (("user.name", "made-up"), ("user.email", "made-up@example.invalid")):
            self.run_in(self.project, "git", "config", name, value)

    def run_in(self, folder, *command, code=0, **changes):
        done = subprocess.run(command, cwd=folder, env=self.environment | changes, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout if code == 0 else done.stderr

    def steer(self, *words, folder=None, code=0, **changes):
        return self.run_in(folder or self.project, sys.executable, "-B", "-m", "steer_it", *words, code=code, **changes)

    def ask(self, code):
        return self.run_in(self.project, sys.executable, "-B", "-c", code).strip()

    def test_a_shared_vault_gets_the_chosen_holder_and_lists_the_claim(self):
        self.run_in(self.project, "git", "config", "basicly.holder", "dev-plum")
        self.run_in(self.project, sys.executable, "-B", str(CORE / "kit" / "tracker" / "cli.py"), "vault-init", "--vault", str(self.base / "vault.git"), "--prefix", "acme", "--yes")
        started = json.loads(self.steer("ledger", "start", "--title", "Fix the pay button", "--why", "Two clicks make two charges.", "--check", "Two clicks make one charge.", CLAUDE_CODE_SESSION_ID=SESSION))["record"]
        rows = json.loads(self.ask("import json; from pathlib import Path; from steer_it import goal; print(json.dumps(goal.Ledger(Path.cwd()).held()))"))
        self.assertEqual([(row["id"], row["project"], row["status"], row["holder"]["session"]) for row in rows], [(started, "acme", "in_progress", SESSION)])
        self.assertIn('"dev-plum"', self.steer("ledger", "show", started))
        vault = Path(self.ask("from steer_it import tracker; print(tracker._here())"))
        self.assertEqual(vault.parent, self.base / ".local" / "state" / "basicly-tracker" / "vaults")
        refused = self.steer("ledger", "claim", started, code=1)
        self.assertIn(f"steer ledger claim {started} --session", refused)
        self.assertNotIn("basicly-tracker", refused)
        self.assertEqual(refused.count("--session"), 1)
        self.steer("ledger", "sync", CLAUDE_CODE_SESSION_ID=SESSION)

    def test_a_held_record_in_a_vault_names_commands_that_run(self):
        self.run_in(self.project, "git", "config", "basicly.holder", "dev-plum")
        self.run_in(self.project, sys.executable, "-B", str(CORE / "kit" / "tracker" / "cli.py"), "vault-init", "--vault", str(self.base / "vault.git"), "--prefix", "acme", "--yes")
        held = json.loads(self.steer(*START, CLAUDE_CODE_SESSION_ID=SESSION))["record"]
        refused = self.steer("ledger", "claim", held, code=1, CLAUDE_CODE_SESSION_ID="made-up-2")
        self.assertIn(f"run steer ledger unassign {held} --take, then steer ledger claim {held}", refused)
        self.assertNotIn("--vault", refused)
        self.steer("ledger", "unassign", held, "--take", CLAUDE_CODE_SESSION_ID="made-up-2")
        self.steer("ledger", "claim", held, CLAUDE_CODE_SESSION_ID="made-up-2")

    def test_a_local_claim_holds_the_session_also_after_a_person_worked_there(self):
        mine = json.loads(self.steer(*START))["record"]
        person = self.run_in(self.project, "git", "config", "--get", "basicly.holder").strip()
        self.assertEqual(self.assignee(mine), person)
        theirs = json.loads(self.steer(*START, CLAUDE_CODE_SESSION_ID=SESSION))["record"]
        self.assertEqual(self.assignee(theirs), SESSION)
        finish = ("--result", "it passed", "--", "git", "--version")
        self.assertIn(SESSION, self.steer("ledger", "finish", theirs, *finish, code=1, CLAUDE_CODE_SESSION_ID="made-up-2"))
        self.assertIn(person, self.steer("ledger", "claim", mine, code=1, CLAUDE_CODE_SESSION_ID=SESSION))
        self.steer("ledger", "finish", "--result", "it passed", mine, "--", "git", "--version", CLAUDE_CODE_SESSION_ID=SESSION)
        self.steer("ledger", "finish", theirs, *finish, CLAUDE_CODE_SESSION_ID=SESSION)

    def test_the_title_of_a_person_stays_as_written(self):
        said = self.steer("ledger", "start", "--title", "Make basicly-tracker claim faster", *START[4:])
        self.assertIn("steer ledger finish", said)
        done = self.steer("ledger", "finish", json.loads(said)["record"], "--result", "it passed", "--", "git", "--version")
        self.assertIn("make basicly-tracker claim faster", json.loads(done)["next"].lower())

    def test_a_refusal_keeps_each_step_once(self):
        said = {"refused": "acme-1 is not claimed", "fix": "run claim acme-1", "next": "the task exists, so do not run start again; run: basicly-tracker claim .basicly/ledger acme-1"}
        told = bundle.reason(subprocess.CompletedProcess([], 1, json.dumps(said), ""))
        self.assertEqual(told, "acme-1 is not claimed; run steer ledger claim acme-1; the task exists, so do not run start again; run: steer ledger claim acme-1")
        held = {"refused": "acme-1 is held by plum; run unassign acme-1 --take", "next": "unassign acme-1 --take"}
        self.assertEqual(bundle.reason(subprocess.CompletedProcess([], 1, json.dumps(held), "")), "acme-1 is held by plum; run steer ledger unassign acme-1 --take")

    def test_a_vault_hidden_from_the_session_is_not_fetched_again(self):
        self.run_in(self.project, sys.executable, "-B", str(CORE / "kit" / "tracker" / "cli.py"), "vault-init", "--vault", str(self.base / "vault.git"), "--prefix", "acme", "--yes")
        inner = self.project / "docs"
        (inner / ".basicly" / "ledger").mkdir(parents=True)
        real = self.base / "real"
        real.mkdir()
        vaults = self.base / ".local" / "state" / "basicly-tracker" / "vaults"
        vaults.parent.mkdir(parents=True)
        vaults.symlink_to(real)
        other = self.base / "older"
        (other / ".basicly" / "ledger").mkdir(parents=True)
        self.run_in(other, "git", "init", "-q")
        (other / ".basicly" / "ledger" / "redirect").write_text(f"{self.project}\n")
        create = ["create", ".basicly/ledger", "--title", "Fix the pay button", "--prefix", "acme"]
        for folder, words in ((self.project, tracker_run.HELD), (self.project, create), (inner, ["list", ".basicly/ledger"]), (other, ["list", ".basicly/ledger"])):
            refused = self.behind([(str(real), "tmpfs")], folder, words, code=1)
            self.assertIn("is closed for this session, so nothing was read or fetched", refused)
            self.assertEqual(list(real.iterdir()), [])
        opened = str(real / Path(self.ask("from steer_it import tracker; print(tracker._here())")).name)
        self.behind([(opened, "ext4"), (str(real), "tmpfs")], self.project, tracker_run.HELD, code=1)
        for places in ([(str(real), "tmpfs"), (opened, "ext4")], [(str(real), "ext4")], []):
            self.assertEqual(json.loads(self.behind(places, self.project, tracker_run.HELD))["records"], [])

    def behind(self, places, folder, words, code=0):
        call = f"import sys; from steer_it import bundle, tracker_run; tracker_run.mounts = lambda: {places}; sys.exit(tracker_run.main([str(bundle.part('tracker')), *{words}]))"
        done = subprocess.run([sys.executable, "-B", "-c", call], cwd=folder, env=self.environment, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout

    def test_the_mounts_name_the_file_system_of_each_place(self):
        self.assertIn(("/proc", "proc"), tracker_run.mounts())

    def test_no_command_takes_another_vault_or_state_folder(self):
        for words in (("sync", "--vault", "made-up"), ("list", "--vau=made-up"), ("sync", "--state", "made-up")):
            self.assertIn("it uses the vault that this repository names", self.steer("ledger", *words, code=1))

    def test_sync_without_a_vault_says_so(self):
        self.steer(*START)
        self.assertIn("this ledger has no vault", self.steer("ledger", "sync", code=1))

    def assignee(self, record):
        return json.loads(self.steer("ledger", "show", record))["fields"]["assignee"]

    def test_a_write_from_a_subfolder_makes_the_ledger_at_the_top(self):
        inner = self.project / "src"
        inner.mkdir()
        self.steer("ledger", "create", "--title", "Fix the pay button", "--prefix", "acme", folder=inner)
        self.assertEqual(list(inner.iterdir()), [])
        self.assertEqual(json.loads(self.steer("ledger", "list"))["count"], 1)


if __name__ == "__main__":
    unittest.main()
