import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import uuid
from pathlib import Path
from unittest import mock

from steer_it import bring, codex, control, copilot, role, role_holder, session, tracker, up, workspace
from steer_it.session import SourceError
from tests.test_repository import git, put

GONE_PROCESS = 4194305


class Vendors(unittest.TestCase):
    def vendors(self, base: Path) -> None:
        self.user = base / "user-home"
        self.entries: list[dict] = []
        self.processes = base / "proc"
        (base / "config" / "steer-it").mkdir(parents=True)
        (base / "config" / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        environment = {"HOME": str(self.user), "XDG_CONFIG_HOME": str(base / "config"), "XDG_STATE_HOME": str(base / "state"), "CODEX_HOME": str(self.user / ".codex"), "COPILOT_HOME": str(self.user / ".copilot"), "CLAUDE_CONFIG_DIR": str(self.user / ".claude")}
        self.claude_entries = role.claude._entries
        for patch in (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(role.claude, "_entries", side_effect=lambda **_: self.entries),
            mock.patch.object(role.claude.asked, "read", return_value={}),
            mock.patch.object(copilot, "PROCESSES", self.processes),
            mock.patch.object(session, "PROCESSES", self.processes),
            mock.patch.object(control.herdr, "inside", return_value=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for variable in tracker.AGENTS:
            os.environ.pop(variable, None)

    def claude_session(self, name: str, folder: object, about: dict | None = None, **state) -> None:
        entry = {"pid": 5000 + len(self.entries), "sessionId": f"id-{name}", "name": name, "cwd": str(folder), "status": "idle", **state}
        self.entries.append(entry)
        if about is not None:
            kept = self.user / ".claude" / "sessions"
            kept.mkdir(parents=True, exist_ok=True)
            (kept / f"{entry['pid']}.json").write_text(json.dumps({"sessionId": entry["sessionId"], "name": name, **about}))

    def codex_session(self, thread: str, folder: object, name: str | None = None) -> None:
        home = self.user / ".codex"
        for part in ("sessions", "thread-writer-locks"):
            (home / part).mkdir(parents=True, exist_ok=True)
        if folder:
            (home / "sessions" / f"rollout-2030-{thread}.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(folder)}}) + "\n")
        if name:
            (home / "session_index.jsonl").write_text(json.dumps({"id": thread, "thread_name": name}) + "\n")
        lock = (home / "thread-writer-locks" / f"{thread}.lock").open("w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)

    def copilot_session(self, name: str, folder: object, pid: int = 4242) -> None:
        saved = self.user / ".copilot" / "session-state" / f"id-{name}"
        saved.mkdir(parents=True)
        (saved / f"inuse.{pid}.lock").write_text(str(pid))
        (saved / "workspace.yaml").write_text(f"id: 1\nname: {name}\ncwd: {folder}\n")
        (self.processes / str(pid)).mkdir(parents=True, exist_ok=True)
        (self.processes / str(pid) / "cmdline").write_bytes(b"copilot")

    def started(self, tool: str, kind: str, session: str, folder: object) -> None:
        with contextlib.chdir(str(folder)), control._event_log() as log:
            control._write(log, "start", tool, session, kind)


class Role(Vendors):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.repo = self.base / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.base / ".steer-it").mkdir()
        (self.base / ".steer-it" / "workspace.toml").write_text("")
        self.home = Path(folder.name) / "copilot-home"
        self.environ = {"COPILOT_HOME": str(self.home)}
        self.vendors(self.base)

    def put(self, relative, text="made-up role text"):
        path = self.repo / relative if not Path(relative).is_absolute() else Path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def check(self, tool, name, agent=None, cwd=None):
        return role.check(tool, name, "plum", agent, cwd or self.repo, self.environ)

    def refused(self, tool, name, agent=None):
        with self.assertRaises(SourceError) as caught:
            self.check(tool, name, agent)
        return str(caught.exception)

    def without_guard(self, kind):
        told = role.task("claude", {"role": kind}, self.repo)
        self.assertEqual("hooks" in told, kind == "orchestrator")
        return {option: value for option, value in told.items() if option != "hooks"}

    def test_claude_takes_a_role_that_only_claude_agents_holds(self):
        found = self.put(".claude/agents/reviewer.md")
        self.assertEqual(self.check("claude", "reviewer"), found)
        self.assertEqual(role.task("claude", {"role": "reviewer", "model": "opus"}, self.repo), {"agent": "reviewer", "model": "opus"})

    def test_claude_takes_a_role_that_only_the_user_agents_folder_holds(self):
        found = self.put(self.user / ".claude" / "agents" / "mine.md")
        self.assertEqual(self.check("claude", "mine"), found)

    def test_a_claude_refusal_names_the_user_agents_folder_too(self):
        said = self.refused("claude", "nosuch")
        self.assertIn(f"{self.repo / '.agents/roles/nosuch.md'}, {self.user / '.claude/agents/nosuch.md'}. Write the role in {self.repo / '.claude/agents/nosuch.md'}", said)

    def test_a_claude_agent_of_the_repository_wins_and_then_its_role_file_and_then_the_home(self):
        self.put(self.user / ".claude" / "agents" / "orchestrator.md")
        self.assertEqual(self.without_guard("orchestrator"), {"agent": "orchestrator"})
        shared = self.put(".agents/roles/orchestrator.md", "own text")
        self.assertEqual(self.check("claude", "orchestrator"), shared)
        self.assertEqual(self.without_guard("orchestrator"), {"system": "own text"})
        near = self.put(".claude/agents/orchestrator.md")
        self.assertEqual(self.check("claude", "orchestrator"), near)
        self.assertEqual(self.without_guard("orchestrator"), {"agent": "orchestrator"})

    def test_copilot_does_not_take_a_home_file_in_place_of_a_role_file_that_it_cannot_read(self):
        self.put(self.home / "agents" / "worker.agent.md")
        self.check("copilot", "worker")
        self.put(".agents/roles/worker.md")
        self.assertIn("Copilot does not read", self.refused("copilot", "worker"))

    def test_a_role_file_that_no_tool_can_take_as_text_is_refused(self):
        place = self.put(".agents/roles/reviewer.md")
        for held in (b"", b" \n", b"a\0b", b"a\x7fb", b"\xff\xfe", b"x" * 60_001, b"\n" + b'"' * 30_000, "ж".encode() * 30_001):
            place.write_bytes(held)
            for tool in ("claude", "codex"):
                with self.subTest(held=held[:4], tool=tool):
                    self.assertIn(str(place), self.refused(tool, "reviewer"))
        place.write_bytes(b"x" * 59_998)
        self.check("claude", "reviewer")

    def test_a_role_text_in_any_alphabet_fits_one_argument_of_a_program(self):
        for held in ("ж" * 29_000, "é" * 29_000, "\U0001f600" * 14_000):
            self.put(".agents/roles/overseer.md", held)
            for tool in ("claude", "codex"):
                with self.subTest(held=held[0], tool=tool):
                    self.check(tool, "overseer")
                    given = role.task(tool, {"role": "overseer"}, self.repo)
                    value = given["agents"] if tool == "claude" else given["instructions"]
                    self.assertEqual(subprocess.run(["true", value], check=False).returncode, 0)
                    self.assertEqual(json.loads(value)["overseer"]["prompt"] if tool == "claude" else tomllib.loads(f"a = {value}")["a"], held)

    def test_copilot_starts_no_role_that_the_repository_and_the_home_both_hold(self):
        near, far = self.put(".github/agents/worker.agent.md"), self.home / "agents" / "worker.agent.md"
        self.check("copilot", "worker")
        self.put(far)
        said = self.refused("copilot", "worker")
        self.assertIn(f"Copilot takes {far} in place of {near}", said)

    def test_a_role_found_in_neither_place_is_refused_with_both_paths(self):
        said = self.refused("claude", "nosuch")
        self.assertIn("steer start refuses --role nosuch: no role file for claude. Looked for: ", said)
        self.assertIn(str(self.repo / ".agents/roles/nosuch.md"), said)
        self.assertIn(str(self.repo / ".claude/agents/nosuch.md"), said)

    def test_codex_needs_the_role_file_and_gets_its_text(self):
        self.put(".claude/agents/reviewer.md")
        said = self.refused("codex", "reviewer")
        self.assertIn(f"Looked for: {self.repo / '.agents/roles/reviewer.md'}. Write the role in {self.repo / '.agents/roles/reviewer.md'}", said)
        self.put(".agents/roles/reviewer.md", 'one "quoted" line\nand a second')
        self.check("codex", "reviewer")
        self.assertEqual(role.task("codex", {"role": "reviewer"}, self.repo), {"instructions": json.dumps('one "quoted" line\nand a second')})

    def test_copilot_takes_the_agent_files_that_copilot_reads(self):
        sub = self.repo / "pkg"
        sub.mkdir()
        for relative in (".github/agents/plain.md", "pkg/.github/agents/near.agent.md", ".claude/agents/shared.md"):
            self.put(relative)
        self.put(self.home / "agents" / "mine.agent.md")
        for name in ("plain", "near", "shared", "mine"):
            self.assertTrue(role.check("copilot", name, "plum", None, sub, self.environ).is_file(), name)
        self.assertEqual(role.task("copilot", {"role": "shared"}, self.repo), {"role": "shared"})

    def test_copilot_refuses_a_role_it_cannot_find_and_names_the_paths(self):
        said = self.refused("copilot", "nosuch")
        for path in (".agents/roles/nosuch.md", ".github/agents/nosuch.agent.md", ".github/agents/nosuch.md", ".claude/agents/nosuch.agent.md"):
            self.assertIn(str(self.repo / path), said)
        self.assertIn(str(self.home / "agents" / "nosuch.md"), said)

    def test_overseer_and_worker_start_with_steer_it_from_their_role_files(self):
        overseer = self.put(".agents/roles/overseer.md")
        worker = self.put(".agents/roles/worker.md")
        self.assertEqual(self.check("claude", "overseer"), overseer)
        self.assertEqual(self.check("codex", "worker"), worker)

    def test_a_repository_without_a_worker_file_starts_the_built_in_worker(self):
        for tool in ("claude", "codex", "copilot"):
            with self.subTest(tool=tool):
                self.assertIsNone(self.check(tool, "worker"))
                self.assertIn("no role file", self.refused(tool, "Worker"))
        self.assertIn("--state needs-you --item RECORD --waiting", role.built_in("worker"))
        with contextlib.chdir(self.repo):
            told = role.task("claude", {"role": "worker", "model": "opus"})
            self.assertEqual(told, {"system": role.built_in("worker"), "model": "opus"})
            self.assertEqual(role.task("codex", {"role": "worker"}), {"instructions": json.dumps(role.built_in("worker"))})
            self.assertEqual(role.task("copilot", {"role": "worker"}), {"role": "steer-it:worker", "plugin": str(role.ROLES)})

    def test_a_role_file_of_the_user_wins_over_the_built_in_text(self):
        for kind in ("orchestrator", "overseer", "worker"):
            with self.subTest(kind), contextlib.chdir(self.repo):
                shared = self.put(f".agents/roles/{kind}.md", "own text")
                self.assertEqual(self.check("claude", kind), shared)
                self.assertEqual(role.task("codex", {"role": kind}), {"instructions": json.dumps("own text")})
                told = role.task("claude", {"role": kind})
                self.assertEqual(json.loads(told["agents"])[kind]["prompt"] if kind == "overseer" else told["system"], "own text")
                self.assertIn(f"Copilot does not read {shared}. Write the role in {self.repo / '.github/agents' / kind}.agent.md", self.refused("copilot", kind))
                self.put(f".claude/agents/{kind}.md")
                self.check("copilot", kind)
                self.assertEqual((self.without_guard(kind), role.task("copilot", {"role": kind})), ({"agent": kind}, {"role": kind}))

    def test_the_orchestrator_and_the_overseer_start_in_a_repository_without_role_files(self):
        for tool in ("claude", "codex", "copilot"):
            for kind in ("orchestrator", "overseer"):
                with self.subTest(tool=tool, kind=kind):
                    self.assertIsNone(self.check(tool, kind))
        self.assertEqual(self.without_guard("orchestrator"), {"system": role.built_in("orchestrator")})
        self.assertEqual(role.task("codex", {"role": "overseer"}, self.repo), {"instructions": json.dumps(role.built_in("overseer"))})

    def test_the_overseer_in_claude_starts_with_the_seat_and_the_guard_on_each_call(self):
        with mock.patch("sys.argv", ["/made up/steer"]):
            told = role.task("claude", {"role": "overseer", "model": "opus"}, self.repo)
        self.assertEqual((told["agent"], told["model"]), ("overseer", "opus"))
        made = json.loads(told["agents"])["overseer"]
        self.assertEqual(made["prompt"], role.built_in("overseer"))
        self.assertTrue(made["description"])
        [start], [each] = made["hooks"]["SessionStart"], made["hooks"]["PreToolUse"]
        self.assertEqual([hook["command"] for hook in start["hooks"]], ["'/made up/steer' overseer hook || exit 2"])
        self.assertEqual((each["matcher"], [hook["command"] for hook in each["hooks"]]), ("*", ["'/made up/steer' overseer hook || exit 2", "'/made up/steer' overseer guard || exit 2"]))
        self.put(".agents/roles/Overseer.md", "own text")
        with mock.patch("sys.argv", ["/made up/steer"]):
            told = role.task("claude", {"role": "Overseer"}, self.repo)
        self.assertEqual((told["agent"], json.loads(told["agents"])["overseer"]["prompt"]), ("overseer", "own text"))

    def test_a_refusal_names_the_file_to_write(self):
        for tool, path in (("claude", ".claude/agents/nosuch.md"), ("codex", ".agents/roles/nosuch.md"), ("copilot", ".github/agents/nosuch.agent.md")):
            with self.subTest(tool):
                self.assertIn(f"Write the role in {self.repo / path}, a Markdown file", self.refused(tool, "nosuch"))
                self.put(path, "---\nname: nosuch\ndescription: made-up\n---\nmade-up role text")
                self.assertEqual(self.check(tool, "nosuch"), self.repo / path)
                (self.repo / path).unlink()

    def test_a_missing_role_file_is_refused_without_a_word_of_another_tool(self):
        for tool, kind in (("claude", "reviewer"), ("copilot", "tester")):
            with self.subTest(kind):
                said = self.refused(tool, kind)
            self.assertIn(f"steer start refuses --role {kind}: no role file", said)
            self.assertNotIn("orch", said.replace(str(self.repo), "").replace(str(self.home), ""))

    def test_the_refusals_that_the_start_panel_reads_have_their_own_types(self):
        with self.assertRaises(role.NoRoleFile):
            self.check("copilot", "reviewer")
        self.claude_session("repo-plum", self.repo)
        with self.assertRaises(role.SecondWorker) as caught:
            self.check("claude", "worker")
        self.assertEqual([session.name for session in caught.exception.held], ["repo-plum"])

    def other(self, *parts: str) -> Path:
        other = self.base.joinpath(*parts)
        (other / ".git").mkdir(parents=True)
        return other

    def test_a_second_worker_in_a_subfolder_is_refused_and_named_for_each_vendor(self):
        self.put(".agents/roles/worker.md")
        sub = self.repo / "src"
        sub.mkdir()
        shows = {
            "claude": lambda: self.claude_session("repo-plum", sub),
            "codex": lambda: self.codex_session("t-1", sub, "codex-repo-fig"),
            "copilot": lambda: self.copilot_session("repo-lime", sub),
        }
        names = []
        for (tool, show), name in zip(shows.items(), ("repo-plum", "codex-repo-fig", "repo-lime")):
            show()
            names.append(name)
            with self.subTest(tool):
                self.assertEqual(
                    self.refused("claude", "worker"),
                    f"steer start refuses a second worker: a live worker session holds repo ({', '.join(names)}); send the order to it with steer send instead of starting a second one",
                )

    def test_two_repositories_with_the_same_folder_name_do_not_block_each_other(self):
        found = self.put(".agents/roles/worker.md")
        twin = self.other("elsewhere", "repo")
        self.claude_session("repo-plum", twin)
        self.codex_session("t-1", twin, "codex-repo-fig")
        self.copilot_session("repo-lime", twin)
        with contextlib.chdir(self.base):
            self.assertEqual(self.check("claude", "worker"), found)
        with self.assertRaisesRegex(SourceError, "repo-plum, codex-repo-fig, repo-lime"):
            role.check("claude", "worker", "repo-pear", None, twin, self.environ)

    def test_sessions_that_are_no_worker_do_not_block(self):
        found = self.put(".agents/roles/worker.md")
        for name in ("Orchestrator", "Overseer", "reviewer", "0a1b-unnamed"):
            self.claude_session(name, self.repo)
        self.claude_session("repo-review", self.repo)
        self.started("claude", "reviewer", "id-repo-review", self.repo)
        self.claude_session("repo-a3", self.repo, {"nameSource": "derived"})
        self.claude_session("repo-prune-the-trees", self.repo, {"nameSource": "auto"})
        self.claude_session("repo-check", self.repo, {"nameSource": "user", "agent": "reviewer"})
        self.claude_session("repo-lost", "?")
        self.codex_session("t-1", None)
        self.assertEqual(self.check("claude", "worker"), found)

    def test_a_session_started_as_worker_blocks_under_any_name(self):
        self.put(".agents/roles/worker.md")
        self.claude_session("plum", self.repo)
        self.started("claude", "worker", "id-plum", self.repo)
        self.copilot_session("lime", self.repo)
        self.started("copilot", "Worker", "id-lime", self.repo)
        self.assertIn("(plum, lime)", self.refused("claude", "worker"))

    def test_a_claude_worker_with_a_new_session_id_blocks(self):
        self.put(".agents/roles/worker.md")
        self.started("claude", "worker", "id-before", self.repo)
        self.claude_session("plum", self.repo, {"nameSource": "user", "agent": "worker"})
        self.assertIn("(plum)", self.refused("claude", "worker"))

    def test_a_named_session_with_the_default_agent_counts_by_its_name(self):
        self.put(".agents/roles/worker.md")
        self.claude_session("repo-plum", self.repo, {"agent": "claude"})
        self.assertIn("(repo-plum)", self.refused("claude", "worker"))

    def test_with_activity_off_a_copilot_worker_that_steer_started_still_blocks(self):
        (self.base / "config" / "steer-it" / "config.toml").write_text("read_sessions = false\n")
        self.put(".agents/roles/worker.md")
        self.copilot_session("lime", self.repo)
        self.started("copilot", "Worker", "id-lime", self.repo)
        self.assertIn("(id-lime)", self.refused("claude", "worker"))

    def test_a_worker_blocks_also_when_this_computer_uses_its_process_number_for_another_program(self):
        (self.base / "config" / "steer-it" / "config.toml").write_text("read_sessions = false\n")
        self.put(".agents/roles/worker.md")
        self.copilot_session("lime", self.repo, os.getpid())
        self.started("copilot", "Worker", "id-lime", self.repo)
        self.assertIn("(id-lime)", self.refused("claude", "worker"))

    def test_a_codex_worker_without_a_conversation_blocks(self):
        self.put(".agents/roles/worker.md")
        self.codex_session("t-1", None)
        self.started("codex", "worker", "", self.repo)
        self.assertIn("(t-1)", self.refused("claude", "worker"))

    def reopened(self, thread: str, runs: bool = True, home: Path | None = None, here: Path | None = None, by: str | None = None) -> None:
        saved = self.user / ".codex" / "sessions"
        saved.mkdir(parents=True, exist_ok=True)
        (saved / f"rollout-2030-{thread}.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(home or self.repo)}}) + "\n")
        if by:
            (self.user / ".codex" / "session_index.jsonl").write_text(json.dumps({"id": thread, "thread_name": by}) + "\n")
        with mock.patch.object(codex, "_open") as opened, contextlib.chdir(here or self.repo):
            self.assertEqual(control.attach(by or thread, "codex", None), 0)
        opened.assert_called_once()
        if runs:
            self.codex_session(thread, home or self.repo)

    def thread_born(self, seconds: float) -> str:
        return str(uuid.UUID(int=(int((time.time() + seconds) * 1000) << 80) | (7 << 76) | (2 << 62) | 5))

    def codex_start(self, seconds: float, kind: str | None = None, folder: Path | None = None, process: int = GONE_PROCESS) -> None:
        with mock.patch.object(control.time, "time", return_value=time.time() + seconds), mock.patch.object(control.os, "getpid", return_value=process), contextlib.chdir(folder or self.repo), control._event_log() as log:
            control._write(log, "start", "codex", "", kind)

    def codex_ended(self, seconds: float, process: int = GONE_PROCESS) -> None:
        session = control.lifecycle.key("codex", f"p{process}")
        with control.lifecycle.book() as book:
            book.create(session, pid=process)
            book.start(session, [], {})
            book.end(session, control.lifecycle.UNDO)
        os.utime(control.lifecycle.folder() / f"{session}.json", (time.time() + seconds,) * 2)

    def other_repo(self) -> Path:
        other = self.base / "other"
        (other / ".git").mkdir(parents=True)
        (other / ".agents" / "roles").mkdir(parents=True)
        (other / ".agents" / "roles" / "worker.md").write_text("made-up role text")
        return other

    def activity_off(self) -> None:
        (self.base / "config" / "steer-it" / "config.toml").write_text("read_sessions = false\n")

    def test_a_codex_worker_that_steer_attach_opened_again_blocks(self):
        self.put(".agents/roles/worker.md")
        self.codex_start(-60, "worker")
        thread = self.thread_born(-50)
        self.codex_start(-40, "reviewer")
        self.reopened(thread)
        self.assertIn(thread, self.refused("claude", "worker"))

    def test_a_codex_worker_that_was_opened_again_by_its_name_blocks(self):
        self.put(".agents/roles/worker.md")
        self.codex_start(-60, "worker")
        self.reopened(self.thread_born(-50), by="fix-the-tests")
        self.assertIn("(fix-the-tests)", self.refused("claude", "worker"))

    def test_a_codex_worker_that_was_opened_again_from_another_folder_blocks_its_own_repository(self):
        self.put(".agents/roles/worker.md")
        other = self.other_repo()
        self.activity_off()
        self.codex_start(-60, "worker")
        self.reopened(self.thread_born(-50), here=other)
        with mock.patch.object(codex, "process_folder", return_value=str(other)):
            self.assertIn("second worker", self.refused("claude", "worker"))
            self.assertEqual(self.check("claude", "worker", cwd=other), other / ".agents" / "roles" / "worker.md")

    def test_a_worker_that_was_opened_again_twice_still_blocks(self):
        self.put(".agents/roles/worker.md")
        self.codex_start(-60, "worker")
        thread = self.thread_born(-50)
        with mock.patch.object(control.os, "getpid", return_value=GONE_PROCESS):
            self.reopened(thread, runs=False)
        self.codex_start(-40, "reviewer")
        self.reopened(thread)
        self.assertIn(thread, self.refused("claude", "worker"))

    def test_a_later_start_that_ended_or_ran_in_another_repository_hides_no_worker(self):
        self.put(".agents/roles/worker.md")
        other = self.other_repo()
        for name, folder in {"ended": self.repo, "another repository": other}.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as state, mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}):
                self.codex_start(-60, "worker")
                self.codex_start(-40, "reviewer", folder, GONE_PROCESS + 1)
                if name == "ended":
                    self.codex_ended(-30, GONE_PROCESS + 1)
                thread = self.thread_born(-20)
                self.reopened(thread)
                self.assertIn(thread, self.refused("claude", "worker"))
                self.unlock()

    def unlock(self) -> None:
        for lock in (self.user / ".codex" / "thread-writer-locks").iterdir():
            lock.unlink()

    def test_a_codex_session_of_another_role_that_was_opened_again_does_not_block(self):
        worker = self.put(".agents/roles/worker.md")
        for name, starts in {
            "another role": ((-70, "worker"), (-60, "reviewer")),
            "no role": ((-70, "worker"), (-60, None)),
            "started before the worker": ((-10, "worker"),),
            "not started by STEER-IT": (),
        }.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as state, mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}):
                for seconds, kind in starts:
                    self.codex_start(seconds, kind)
                self.reopened(self.thread_born(-50))
                self.assertEqual(self.check("claude", "worker"), worker)
                self.unlock()

    def test_an_old_start_gives_its_role_to_no_session_of_another_repository(self):
        self.put(".agents/roles/worker.md")
        other = self.other_repo()
        for kind in ("worker", "orchestrator"):
            for activity in ("on", "off"):
                with self.subTest(kind, activity=activity), tempfile.TemporaryDirectory() as state, mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}):
                    (self.base / "config" / "steer-it" / "config.toml").write_text(f"read_sessions = {'true' if activity == 'on' else 'false'}\n")
                    self.codex_start(-3 * 86400, kind)
                    self.reopened(self.thread_born(-50), home=other, here=other)
                    role._one_orchestrator()
                    self.check("claude", "worker", cwd=other)
                    self.check("claude", "worker")
                    self.unlock()

    def test_with_activity_off_no_session_is_taken_for_the_orchestrator_by_its_time(self):
        self.activity_off()
        self.codex_start(-60, "orchestrator")
        self.reopened(self.thread_born(-50))
        role._one_orchestrator()

    def test_a_session_born_after_the_worker_process_ended_does_not_block(self):
        worker = self.put(".agents/roles/worker.md")
        self.codex_start(-60, "worker")
        self.codex_ended(-55)
        self.reopened(self.thread_born(-50))
        self.assertEqual(self.check("claude", "worker"), worker)

    def test_a_broken_start_in_the_log_hides_no_worker(self):
        self.put(".agents/roles/worker.md")
        for broken in ({"pid": "a b/.."}, {"pid": 10**70}, {"pid": None}, {"time": float("nan")}, {"time": "noon"}, {"folder": 7}):
            with self.subTest(broken), tempfile.TemporaryDirectory() as state, mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}):
                self.codex_start(-60, "worker")
                with control._event_log() as log:
                    log.write(json.dumps({"time": time.time() - 55, "event": "start", "tool": "codex", "id": "", "role": "worker", "folder": str(self.repo), "pid": GONE_PROCESS} | broken) + "\n")
                thread = self.thread_born(-50)
                self.reopened(thread)
                self.assertIn(thread, self.refused("claude", "worker"))
                self.unlock()

    def test_a_codex_start_of_an_earlier_process_with_the_same_id_does_not_count(self):
        found = self.put(".agents/roles/worker.md")
        self.codex_session("t-1", self.repo)
        with mock.patch.object(control.time, "time", return_value=1.0):
            self.started("codex", "worker", "", self.repo)
        self.assertEqual(self.check("claude", "worker"), found)

    def test_a_worker_named_by_the_projects_of_the_workspace_blocks(self):
        self.put(".agents/roles/worker.md")
        (self.base / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "garden"\n')
        self.claude_session("garden-plum", self.repo)
        self.assertIn("(garden-plum)", self.refused("claude", "worker"))

    def test_a_claude_worker_without_a_status_yet_blocks(self):
        self.claude_session("repo-plum", self.repo, status=None)
        self.assertIn("repo-plum", self.refused("claude", "worker"))

    def test_a_stopped_worker_does_not_block(self):
        found = self.put(".agents/roles/worker.md")
        self.claude_session("repo-plum", self.repo, pid=None, state="blocked")
        self.assertEqual([session.group.name for session in role.claude.read()], ["STOPPED"])
        self.assertEqual(self.check("claude", "worker"), found)

    def test_a_worker_in_a_linked_worktree_counts_as_the_same_repository(self):
        self.put(".agents/roles/worker.md")
        (self.repo / ".git" / "worktrees" / "lane").mkdir(parents=True)
        lane = self.base / "lane"
        lane.mkdir()
        self.claude_session("repo-lane", lane)
        for target in (self.repo / ".git" / "worktrees" / "lane", "../repo/.git/worktrees/lane"):
            with self.subTest(target=target):
                (lane / ".git").write_text(f"gitdir: {target}\n")
                self.assertIn("(repo-lane)", self.refused("claude", "worker"))

    def test_a_worktree_of_a_submodule_counts_as_the_submodule(self):
        module = self.repo / ".git" / "modules" / "garden"
        sub, lane = self.repo / "garden", self.base / "lane"
        for folder, target in ((sub, "../.git/modules/garden"), (lane, module / "worktrees" / "lane")):
            folder.mkdir()
            (folder / ".git").write_text(f"gitdir: {target}\n")
        self.claude_session("garden-plum", lane)
        with self.assertRaisesRegex(SourceError, r"holds garden \(garden-plum\)"):
            role.check_agent("worker", sub)
        role.check_agent("worker", self.repo)

    def test_files_that_cannot_be_read_give_a_refusal_or_count_as_empty(self):
        found = self.put(".agents/roles/worker.md")
        (self.base / ".steer-it" / "workspace.toml").write_bytes(b"\xff\xfe")
        self.assertEqual(self.check("claude", "worker"), found)
        with mock.patch.object(role, "_git_folder", side_effect=PermissionError("made-up")):
            said = self.refused("claude", "worker")
        self.assertEqual(said, "steer start refuses a worker: the .git file of this repository could not be read (PermissionError)")

    def test_the_refusal_prints_no_control_character_of_a_session_name(self):
        self.put(".agents/roles/worker.md")
        self.claude_session("repo-\x1b[2J\nplum", self.repo)
        self.assertIn("(repo- [2J plum)", self.refused("claude", "worker"))

    def test_up_opens_no_second_worker_in_this_window(self):
        self.claude_session("repo-plum", self.repo)
        entry = {"name": "repo-pear", "folder": str(self.repo), "agent": "worker"}
        with mock.patch.object(up.sys, "stdin") as stdin, mock.patch.object(up.sys, "stdout") as stdout, mock.patch.object(up.claude, "open_here") as opened:
            stdin.isatty.return_value = stdout.isatty.return_value = True
            with self.assertRaisesRegex(SourceError, "repo-plum"):
                up._open_here(entry, False)
            opened.assert_not_called()
            up._open_here({**entry, "agent": "reviewer"}, False)
            up._open_here({"name": "repo-fig", "folder": str(self.repo)}, False)
        self.assertEqual([call.args for call in opened.call_args_list], [("repo-pear",), ("repo-fig",)])
        for call in opened.call_args_list:
            self.assertEqual([words in call.kwargs["hooks"] for words in ("hook --state", "mail wait")], [True, True])

    def test_one_reader_that_breaks_does_not_stop_the_check(self):
        found = self.put(".agents/roles/worker.md")
        with mock.patch.object(codex, "read", side_effect=KeyError("made-up")):
            self.assertEqual(self.check("claude", "worker"), found)
            self.claude_session("repo-plum", self.repo)
            self.assertIn("(repo-plum)", self.refused("claude", "worker"))

    def test_a_worker_is_refused_when_no_reader_works_and_each_is_named(self):
        self.put(".agents/roles/worker.md")
        with mock.patch.object(role.claude, "_entries", side_effect=KeyError("made-up")):
            said = self.refused("claude", "worker")
        self.assertIn("a live worker cannot be ruled out", said)
        self.assertIn("claude: its session list could not be read (KeyError)", said)
        self.assertIn("codex: Codex: not shown, because its folder .codex does not exist.", said)
        self.assertIn("copilot: Copilot: not shown, because its folder .copilot does not exist.", said)
        self.assertNotIn("made-up", said)

    def test_agent_worker_is_checked_like_role_worker(self):
        self.claude_session("repo-plum", self.repo)
        started = mock.Mock()
        said = io.StringIO()
        with mock.patch.object(control, "_start", started), contextlib.redirect_stderr(said), contextlib.chdir(self.repo):
            self.assertEqual(control.start("repo-pear", "claude", None, agent="worker"), 1)
            started.assert_not_called()
            self.assertEqual(control.start("repo-pear", "claude", None, agent="reviewer"), 0)
        self.assertIn("a live worker session holds repo (repo-plum)", said.getvalue())
        started.assert_called_once()

    def test_role_and_agent_together_are_refused(self):
        self.put(".claude/agents/reviewer.md")
        self.assertIn("takes --role or --agent, not both", self.refused("claude", "reviewer", agent="tester"))

    def assert_coordinator_held(self):
        for tool in ("claude", "codex", "copilot"):
            with self.subTest(tool=tool):
                self.assertIn("a live Orchestrator", self.refused(tool, "orchestrator"))

    def test_claude_orchestrator_blocks_each_tool(self):
        self.put(".agents/roles/orchestrator.md")
        self.claude_session("Orchestrator", self.repo)
        self.assert_coordinator_held()

    def test_unnamed_codex_orchestrator_blocks_each_tool(self):
        self.put(".agents/roles/orchestrator.md")
        self.codex_session("t-1", self.repo)
        self.started("codex", "orchestrator", "", self.repo)
        self.assert_coordinator_held()

    def test_renamed_copilot_orchestrator_blocks_each_tool(self):
        self.put(".agents/roles/orchestrator.md")
        self.copilot_session("garden", self.repo)
        self.started("copilot", "orchestrator", "id-garden", self.repo)
        self.assert_coordinator_held()

    def test_first_orchestrator_without_claude(self):
        found = self.put(".agents/roles/orchestrator.md")
        self.codex_session("t-1", self.repo, "gardener")
        self.started("codex", "worker", "", self.repo)
        self.copilot_session("worker", self.repo)
        with mock.patch.object(role.claude, "_entries", self.claude_entries), mock.patch.object(role.claude, "COMMAND", [str(self.base / "missing")]):
            self.assertEqual(self.check("codex", "orchestrator"), found)
            agent = self.put(".github/agents/orchestrator.agent.md")
            self.assertTrue(agent.is_file())
            self.assertIsNotNone(self.check("copilot", "orchestrator"))

    def test_orchestrator_needs_at_least_one_session_source(self):
        self.put(".agents/roles/orchestrator.md")
        with mock.patch.object(role.claude, "_entries", side_effect=role.claude.NotInstalled("missing")):
            self.assertIn("no tool could list its sessions", self.refused("codex", "orchestrator"))

    def test_renamed_claude_orchestrator_blocks_each_tool(self):
        self.put(".agents/roles/orchestrator.md")
        self.claude_session("garden", self.repo)
        self.started("claude", "orchestrator", "id-garden", self.repo)
        self.assert_coordinator_held()

    def test_stopped_orchestrator_does_not_block_a_replacement(self):
        found = self.put(".agents/roles/orchestrator.md")
        self.entries.append({"name": "Orchestrator", "state": "blocked", "sessionId": "gone"})
        self.assertEqual(self.check("claude", "orchestrator"), found)

    def test_unreadable_claude_sessions_are_not_treated_as_an_absent_tool(self):
        self.put(".agents/roles/orchestrator.md")
        self.codex_session("t-1", self.repo)
        with mock.patch.object(role.claude, "_entries", side_effect=SourceError("failed to list")):
            self.assertIn("failed to list", self.refused("codex", "orchestrator"))

    def test_a_second_orchestrator_is_refused_while_one_is_live(self):
        self.put(".agents/roles/orchestrator.md")
        self.check("claude", "orchestrator")
        live = [{"name": "Orchestrator", "pid": 10, "sessionId": "0rch0000-made-up"}, {"name": "Orchestrator", "sessionId": "gone0000-made-up"}]
        with mock.patch.object(role.claude, "_entries", return_value=live):
            said = self.refused("claude", "orchestrator")
        self.assertEqual(said, "steer start refuses --role orchestrator: a live Orchestrator session holds that role (0rch0000); send the request to it instead of starting a second one")

    def test_a_second_orchestrator_is_refused_by_agent_as_by_role(self):
        started = mock.Mock()
        said = io.StringIO()
        with mock.patch.object(control, "_start", started), contextlib.redirect_stderr(said), contextlib.chdir(self.repo):
            self.assertEqual(control.start("garden", "claude", None, agent="orchestrator"), 0)
            self.claude_session("plum", self.repo)
            self.assertEqual(control.start("garden", "claude", None, agent="orchestrator"), 0)
            role_holder.begins("orchestrator", "id-plum")
            for given in ({"agent": "orchestrator"}, {"agent": "Orchestrator"}, {"role": "orchestrator"}):
                self.assertEqual(control.start("garden", "claude", None, **given), 1)
        self.assertEqual(started.call_count, 2)
        self.assertEqual(said.getvalue().count("a live Orchestrator session holds that role"), 3)
        with contextlib.chdir(self.repo), mock.patch.object(role, "_live", return_value=[]), role.one_start(None, agent="orchestrator"):
            for given in ({"kind": None, "agent": "orchestrator"}, {"kind": "orchestrator"}):
                with self.assertRaisesRegex(SourceError, "another Orchestrator starts now"), role.one_start(**given):
                    self.fail("a second Orchestrator started")

    def start_orchestrator(self, tool, action):
        return self.start_one("orchestrator", tool, action)

    def start_one(self, kind, tool, action, option="role"):
        said = io.StringIO()
        with mock.patch.object(control, "_action", return_value=action), mock.patch.object(control, "_clear"), mock.patch.object(control, "_book"), mock.patch.object(control, "_event_log", lambda: contextlib.nullcontext(io.StringIO())), contextlib.redirect_stderr(said):
            code = control.start(kind.capitalize() if tool == "claude" else None, tool, None, **{option: kind})
        return code, said.getvalue()

    def test_only_one_of_two_orchestrators_that_start_together_runs(self):
        self.put(".agents/roles/orchestrator.md")
        self.put(".github/agents/orchestrator.agent.md")
        for first in ("claude", "codex", "copilot"):
            for second in ("claude", "codex", "copilot"):
                with self.subTest(first=first, second=second), contextlib.chdir(self.repo):
                    seen = []

                    def begin(name, sandbox, started, **task):
                        seen.append(self.start_orchestrator(second, lambda *_, **__: self.fail("a second Orchestrator started")))

                    self.assertEqual(self.start_orchestrator(first, begin)[0], 0)
                    self.assertEqual(seen[0][0], 1)
                    self.assertIn("another Orchestrator starts", seen[0][1])

    def test_a_start_that_failed_or_ended_holds_no_place(self):
        self.put(".agents/roles/orchestrator.md")
        begun = mock.Mock(side_effect=SourceError("no luck"))
        with contextlib.chdir(self.repo):
            self.assertEqual(self.start_orchestrator("codex", begun), (1, "steer: no luck\n"))
            code = "import os, sys; from steer_it import role; role._hold(); os._exit(0)"
            subprocess.run([sys.executable, "-B", "-c", code], check=True, env=os.environ | {"PYTHONPATH": str(Path(role.__file__).parents[1])})
            begun = mock.Mock()
            self.assertEqual(self.start_orchestrator("codex", begun)[0], 0)
        begun.assert_called_once()

    def test_the_place_stays_with_the_tool_that_replaces_the_start_and_ends_with_it(self):
        code = "from unittest import mock; from steer_it import role; from steer_it.session import run_as_itself\nwith mock.patch.object(role, '_live', return_value=[]), role.one_start('orchestrator'):\n    run_as_itself('sh', '-c', 'echo ready; read line')"
        with subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {"PYTHONPATH": str(Path(role.__file__).parents[1])}) as tool, mock.patch.object(role, "_live", return_value=[]):
            self.assertEqual(tool.stdout.readline(), "ready\n")
            with self.assertRaisesRegex(SourceError, "another Orchestrator starts now or waits for its first message"), role.one_start("orchestrator"):
                self.fail("a second Orchestrator started")
            tool.stdin.close()
            os.waitid(os.P_PID, tool.pid, os.WEXITED | os.WNOWAIT)
            with role.one_start("orchestrator"):
                pass

    def test_starts_of_two_processes_at_the_same_moment_give_one_place(self):
        code = "import sys, time; from unittest import mock; from steer_it import role; role._live = lambda *_: []; started = role.seat.started; role.seat.started = lambda pid: time.sleep(0.2) or started(pid)\ntry:\n    with role.one_start('orchestrator'):\n        print('started', flush=True); time.sleep(3)\nexcept role.SourceError: print('refused')"
        found = [subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, text=True, env=os.environ | {"PYTHONPATH": str(Path(role.__file__).parents[1])}) for _ in range(4)]
        self.assertEqual(sorted(one.communicate(timeout=30)[0].strip() for one in found), ["refused", "refused", "refused", "started"])

    def test_a_worker_that_starts_holds_its_project_and_no_other_one(self):
        self.put(".agents/roles/worker.md")
        other = self.base / "other"
        (other / ".git").mkdir(parents=True)
        for given in ({"kind": "worker"}, {"kind": "Worker"}, {"kind": None, "agent": "worker"}):
            with self.subTest(given), contextlib.chdir(self.repo):
                with role.one_start(**given):
                    self.assertIn("another worker starts now in repo, or the tool of one still runs", self.refused("claude", "worker"))
                    with self.assertRaisesRegex(SourceError, "another worker starts now in repo"), role.one_start("worker"):
                        self.fail("a second worker started")
                    with self.assertRaisesRegex(SourceError, "another worker starts now in repo"):
                        role.check_agent("worker", self.repo)
                    with contextlib.chdir(other), role.one_start("worker"), role.one_start("orchestrator"):
                        pass
                self.check("claude", "worker")

    def test_a_worker_start_that_failed_or_ended_holds_no_project(self):
        self.put(".agents/roles/worker.md")
        with contextlib.chdir(self.repo):
            self.assertEqual(self.start_one("worker", "codex", mock.Mock(side_effect=SourceError("no luck"))), (1, "steer: no luck\n"))
            self.check("claude", "worker")
            code = "import os; from unittest import mock; from steer_it import role; role._live = lambda *_: []; start = role.one_start('worker'); start.__enter__(); os._exit(0)"
            subprocess.run([sys.executable, "-B", "-c", code], check=True, env=os.environ | {"PYTHONPATH": str(Path(role.__file__).parents[1])})
            self.assertEqual(len([*role.state_folder().glob("worker-start-*.json")]), 1)
            self.check("claude", "worker")

    def test_a_worktree_of_the_same_project_is_held_too(self):
        lane = self.base / "lane"
        lane.mkdir()
        (self.repo / ".git" / "worktrees" / "lane").mkdir(parents=True)
        (lane / ".git").write_text(f"gitdir: {self.repo / '.git' / 'worktrees' / 'lane'}\n")
        with contextlib.chdir(self.repo), role.one_start("worker"), contextlib.chdir(lane), self.assertRaisesRegex(SourceError, "another worker starts now in repo"), role.one_start("worker"):
            self.fail("a second worker started")

    def test_an_agent_without_a_repository_starts_and_holds_nothing(self):
        with tempfile.TemporaryDirectory() as made, contextlib.chdir(made), role.one_start(None, agent="worker"), role.one_start(None, agent="worker"):
            self.assertEqual([place for place in role.state_folder().glob("worker-start-*.json")], [])

    def test_starts_of_two_workers_at_the_same_moment_give_one_worker(self):
        code = "import sys, time; from unittest import mock; from steer_it import role; role._live = lambda *_: []; started = role.seat.started; role.seat.started = lambda pid: time.sleep(0.2) or started(pid)\ntry:\n    with role.one_start('worker'):\n        print('started', flush=True); sys.stdin.readline()\nexcept role.SourceError: print('refused', flush=True)"
        found = [subprocess.Popen([sys.executable, "-B", "-c", code], cwd=self.repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {"PYTHONPATH": str(Path(role.__file__).parents[1])}) for _ in range(4)]
        said = [one.stdout.readline().strip() for one in found]
        for one in found:
            one.communicate(timeout=30)
        self.assertEqual(sorted(said), ["refused", "refused", "refused", "started"])

    def test_each_start_of_a_worker_takes_the_place_of_its_project(self):
        self.put(".agents/roles/worker.md")
        self.put(".github/agents/worker.agent.md")
        seen = []

        def begin(*_, **__):
            seen.append(self.refused("claude", "worker"))

        for first, option in (("claude", "role"), ("codex", "role"), ("copilot", "role"), ("claude", "agent")):
            with self.subTest(first, option=option), contextlib.chdir(self.repo):
                self.assertEqual(self.start_one("worker", first, begin, option), (0, ""))
                self.assertIn("another worker starts now in repo", seen.pop())
                self.check("claude", "worker")
        for option in ("role", "agent"):
            with self.subTest("steer up, here = true", option=option), mock.patch.object(up.claude, "open_here", begin), mock.patch.object(up.sys, "stdin") as given, mock.patch.object(up.sys, "stdout") as shown:
                given.isatty.return_value = shown.isatty.return_value = True
                up._open_here({"name": "plum", "folder": str(self.repo), option: "worker"}, False)
                self.assertIn("another worker starts now in repo", seen.pop())
                self.check("claude", "worker")

    def test_a_start_from_the_cockpit_names_no_hidden_session(self):
        for kind in ("orchestrator", "worker"):
            self.put(f".agents/roles/{kind}.md")
        for tool, thread in (("codex", "c0dec-secret"), ("copilot", "secret-lime")):
            for kind, typed in (("orchestrator", thread[:8] if tool == "codex" else "id-secre"), ("worker", thread)):
                with self.subTest(tool=tool, kind=kind), tempfile.TemporaryDirectory() as made:
                    session = role.needs.Session(role.Group.IDLE, tool, thread, "repo", "", None, id=thread if tool == "codex" else f"id-{thread}", place=str(self.repo))
                    self.started(tool, kind, session.id, self.repo)
                    with mock.patch.object(role, "_live", return_value=[session]), mock.patch.object(role.codex, "process", return_value=os.getpid()):
                        self.assertIn(f"({typed})", self.refused("claude", kind))
                        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}), self.assertRaises(SourceError) as caught:
                            role.check("claude", kind, None, None, self.repo, self.environ, in_cockpit=True)
                        self.assertIn(f"(a {tool} session (name not shown in this terminal))", str(caught.exception))
                        self.assertNotIn("secre", str(caught.exception))
                        if kind == "orchestrator":
                            role._hold()
                            self.assertIn(f"({typed})", self.refused("claude", kind))
                            for hosted, here in ((True, False), (False, True), (False, False)):
                                said = io.StringIO()
                                marks = {"HERDR_ENV": "1", control.engine.FROM_COCKPIT: "1"} | ({control.engine.HOSTED: "1"} if hosted else {})
                                with mock.patch.dict(os.environ, marks), mock.patch.object(control.herdr, "inside", return_value=True), mock.patch.object(role, "check"), mock.patch.object(control, "_start_one", side_effect=self.fail), contextlib.chdir(self.repo), contextlib.redirect_stderr(said):
                                    self.assertEqual(control.start("Orchestrator", "claude", None, here, role=kind), 1)
                                self.assertIn("name not shown in this terminal", said.getvalue())
                                self.assertNotIn("secre", said.getvalue())

    def test_the_mark_of_the_cockpit_reaches_the_check_and_not_the_session(self):
        for marked in (True, False):
            with self.subTest(marked=marked), mock.patch.dict(os.environ, {control.engine.FROM_COCKPIT: "1"} if marked else {}), mock.patch.object(control.role, "check", side_effect=SourceError("no")) as checked, contextlib.chdir(self.repo):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(control.start("plum", "claude", None, role="worker"), 1)
                self.assertEqual(checked.call_args.kwargs["in_cockpit"], marked)
                self.assertNotIn(control.engine.FROM_COCKPIT, os.environ)

    def test_the_mark_of_the_cockpit_reaches_the_start_in_a_new_herdr_tab(self):
        for marked in (True, False):
            environment = {control.engine.FROM_COCKPIT: "1"} if marked else {}
            with self.subTest(marked=marked), mock.patch.dict(os.environ, environment), contextlib.chdir(self.repo), contextlib.redirect_stdout(io.StringIO()):
                with mock.patch.object(control.role, "check"), mock.patch.object(control.herdr, "inside", return_value=True), mock.patch.object(copilot, "check"), mock.patch.object(control.herdr, "open_tab") as opened:
                    self.assertEqual(control.start("plum", "copilot", None, role="worker"), 0)
            command = opened.call_args.args[2:]
            self.assertEqual(command[:2] == ("env", f"{control.engine.FROM_COCKPIT}=1"), marked)
            self.assertIn("--here", command)

    def test_a_role_that_is_not_a_plain_name_is_refused(self):
        for name in ("../roles/x", "a/b", "", ".hidden"):
            self.assertIn("a role is letters, digits, - and _ only", self.refused("claude", name))

    def test_no_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as bare, self.assertRaises(SourceError) as caught:
            role.check("claude", "reviewer", "plum", None, Path(bare), self.environ)
        self.assertIn("steer start --role needs a git repository", str(caught.exception))


class Drivers(unittest.TestCase):
    def test_copilot_starts_with_the_agent_of_the_role(self):
        with mock.patch.object(copilot, "_saved", return_value=False), mock.patch.object(copilot, "_hidden_from_copilot", return_value=["copilot"]), mock.patch.object(copilot, "_open") as opened:
            copilot.start("plum", None, lambda session: None, role="reviewer")
        self.assertIn("--agent=reviewer", opened.call_args.args)

    def test_codex_starts_with_the_role_text_as_developer_instructions(self):
        text = json.dumps("made-up role text")
        with mock.patch.object(codex.wall, "around", return_value=["codex"]), mock.patch.object(codex, "_limits", return_value=[]), mock.patch.object(codex, "run_as_itself") as run:
            codex.start(None, None, lambda thread: None, instructions=text)
        self.assertEqual(run.call_args.args, ("codex", codex.ALONE, *codex.ASKS, "-c", f"developer_instructions={text}"))

    def test_codex_still_refuses_a_claude_option(self):
        with self.assertRaises(SourceError):
            codex.start(None, None, lambda thread: None, agent="reviewer")



class WorkspaceStart(Vendors):
    def test_an_overseer_and_one_worker_start_in_a_workspace_made_by_init(self):
        from tests.test_workspace import FakeTools

        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vendors(base)
        tools = FakeTools()
        root = base / "acme"
        workspace.init(root, run=tools.run, ledger=tools.ledger)
        project = root / "orchard"
        (project / ".git").mkdir(parents=True)
        for folder, kind in ((root, "overseer"), (project, "worker")):
            (folder / ".agents" / "roles").mkdir(parents=True)
            (folder / ".agents" / "roles" / f"{kind}.md").write_text("made-up role text", encoding="utf-8")
        calls = []

        def launch(name, sandbox, started, **task):
            calls.append((name, task.get("agent") or task["system"], Path(os.getcwd()).resolve()))
            self.claude_session(name, os.getcwd())
            started(f"id-{name}")

        said = io.StringIO()
        with mock.patch.object(role.claude, "start", launch), mock.patch.object(control, "_book"), contextlib.redirect_stderr(said):
            with contextlib.chdir(root):
                self.assertEqual(control.start("Overseer", "claude", None, role="overseer"), 0)
            with contextlib.chdir(project):
                self.assertEqual(control.start("kiwi", "claude", None, role="worker"), 0)
                self.assertEqual(control.start("pear", "claude", None, role="worker"), 1)
        self.assertEqual(calls, [("Overseer", "overseer", root.resolve()), ("kiwi", f"made-up role text\n{bring.TOLD}", project.resolve())])
        self.assertIn("a live worker session holds orchard (kiwi)", said.getvalue())

    def test_a_worker_starts_in_a_project_without_a_role_file(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vendors(base)
        root = base / "acme"
        project = root / "orchard"
        (project / ".git").mkdir(parents=True)
        (root / ".steer-it").mkdir()
        (root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n')
        calls = []

        def run(*argv):
            calls.append(argv)
            self.claude_session("orchard-kiwi", project)

        said = io.StringIO()
        with mock.patch.object(role.claude, "run_tool", run), mock.patch.object(control, "_book"), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said), contextlib.chdir(project):
            self.assertEqual(control.start("orchard-kiwi", "claude", None, role="worker"), 0, said.getvalue())
            self.assertEqual(control.start("orchard-pear", "claude", None, role="worker"), 1)
        self.assertEqual(len(calls), 1)
        told = [part for part in calls[0] if part.startswith("--append-system-prompt=")]
        self.assertTrue(told and told[0].startswith(f"--append-system-prompt={role.built_in('worker')}\n"), calls)
        self.assertFalse([part for part in calls[0] if part.startswith("--agent")])
        self.assertIn("a live worker session holds orchard (orchard-kiwi)", said.getvalue())

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_a_worker_starts_in_a_project_or_a_worktree_and_not_in_the_folder_of_the_workspace(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.vendors(base)
        root = base / "acme"
        put(root / ".steer-it" / "workspace.toml", "version = 1\n")
        for folder in (root, root / "apple pie"):
            put(folder / "code", "one\n")
            git(folder, "init", "-q", "-b", "main")
            git(folder, "add", "code")
            git(folder, "commit", "-q", "-m", "one")
        git(root, "worktree", "add", "-q", str(base / "lane"))
        git(root / "apple pie", "worktree", "add", "-q", str(root / "apple.lanes" / "one"))
        (root / "notes").mkdir()
        (base / "lane" / "inner").mkdir()
        (root / "way").symlink_to(base / "lane" / "inner")

        def refused(folder, tool="claude"):
            try:
                role.check(tool, "worker", "kiwi", None, cwd=folder)
            except role.SourceError as error:
                return str(error)
            return ""

        self.assertEqual(refused(root), "")
        put(root / ".steer-it" / "workspace.toml", '[[project]]\npath = "plum"\n[[project]]\npath = "apple pie"\n')
        git(root, "add", ".steer-it")
        git(root, "commit", "-q", "-m", "two")
        git(root, "worktree", "add", "-q", str(base / "later"))
        (root / "apple pie two").mkdir()
        for folder in (root, root / "notes", root / "apple pie two"):
            for tool in ("claude", "codex", "copilot"):
                with self.subTest(folder=folder.name, tool=tool):
                    self.assertIn("refuses a worker in the workspace folder acme", refused(folder, tool))
                    self.assertIn(f"Run cd '{root / 'apple pie'}' and start again. Projects: plum, apple pie.", refused(folder, tool))
        self.assertTrue(refused(root).endswith("For work on the workspace itself, start the worker in a Git worktree of it"))
        for tool in ("codex", "copilot"):
            self.assertTrue(refused(root, tool).endswith("start a Claude Code worker in a Git worktree of it. Codex and Copilot do not start there"))
        put(root / "plum" / "deep" / "code", "one\n")
        for folder in (root / "apple pie", root / "apple.lanes" / "one", base / "lane", base / "later", root / "way", root / "plum", root / "plum" / "deep"):
            self.assertEqual(refused(folder), "", folder)
        put(root / ".steer-it" / "workspace.toml", '[[project]]\npath = "gone"\n')
        self.assertIn("None of the listed projects is there. Projects: gone.", refused(root))
        self.assertEqual(role.check("claude", "overseer", "Overseer", None, cwd=root), None)


if __name__ == "__main__":
    unittest.main()
