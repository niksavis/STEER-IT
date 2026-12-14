import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import codex, control, copilot, role, workspace
from steerly.session import Group, Session, SourceError


class Role(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.repo = self.base / "repo"
        (self.repo / ".git").mkdir(parents=True)
        self.home = Path(folder.name) / "copilot-home"
        self.environ = {"COPILOT_HOME": str(self.home)}
        self.user = Path(folder.name) / "user-home"
        home = mock.patch.dict(os.environ, {"HOME": str(self.user)})
        home.start()
        self.addCleanup(home.stop)
        patch = mock.patch.object(role.claude, "_entries", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)
        nobody = mock.patch.object(role, "_live", return_value=[])
        nobody.start()
        self.addCleanup(nobody.stop)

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

    def test_claude_takes_a_role_that_only_claude_agents_holds(self):
        found = self.put(".claude/agents/reviewer.md")
        self.assertEqual(self.check("claude", "reviewer"), found)
        self.assertEqual(role.task("claude", {"role": "reviewer", "model": "opus"}), {"agent": "reviewer", "model": "opus"})

    def test_claude_takes_a_role_that_only_the_user_agents_folder_holds(self):
        found = self.put(self.user / ".claude" / "agents" / "mine.md")
        self.assertEqual(self.check("claude", "mine"), found)

    def test_a_claude_refusal_names_the_user_agents_folder_too(self):
        said = self.refused("claude", "nosuch")
        self.assertTrue(said.endswith(f"{self.repo / '.claude/agents/nosuch.md'}, {self.user / '.claude/agents/nosuch.md'}"), said)

    def test_the_role_file_wins_over_the_claude_agent(self):
        found = self.put(".agents/roles/orchestrator.md")
        self.put(".claude/agents/orchestrator.md")
        self.assertEqual(self.check("claude", "orchestrator"), found)

    def test_a_role_found_in_neither_place_is_refused_with_both_paths(self):
        said = self.refused("claude", "nosuch")
        self.assertIn("steerly start refuses --role nosuch: no role file for claude. Looked for: ", said)
        self.assertIn(str(self.repo / ".agents/roles/nosuch.md"), said)
        self.assertIn(str(self.repo / ".claude/agents/nosuch.md"), said)

    def test_codex_needs_the_role_file_and_gets_its_text(self):
        self.put(".claude/agents/reviewer.md")
        said = self.refused("codex", "reviewer")
        self.assertTrue(said.endswith(f"Looked for: {self.repo / '.agents/roles/reviewer.md'}"), said)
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
        self.assertEqual(role.task("copilot", {"role": "mine"}), {"role": "mine"})

    def test_copilot_refuses_a_role_it_cannot_find_and_names_the_paths(self):
        said = self.refused("copilot", "nosuch")
        for path in (".agents/roles/nosuch.md", ".github/agents/nosuch.agent.md", ".github/agents/nosuch.md", ".claude/agents/nosuch.agent.md"):
            self.assertIn(str(self.repo / path), said)
        self.assertIn(str(self.home / "agents" / "nosuch.md"), said)

    def test_overseer_and_worker_start_with_steerly_from_their_role_files(self):
        overseer = self.put(".agents/roles/overseer.md")
        worker = self.put(".agents/roles/worker.md")
        self.assertEqual(self.check("claude", "overseer"), overseer)
        with mock.patch.object(role, "_live", return_value=[]):
            self.assertEqual(self.check("codex", "worker"), worker)

    def test_a_missing_overseer_or_worker_role_file_names_a_steerly_command(self):
        for kind in ("overseer", "worker"):
            with self.subTest(kind), mock.patch.object(role, "_live", return_value=[]):
                said = self.refused("claude", kind)
            self.assertIn(f"steerly start refuses --role {kind}: no role file", said)
            self.assertNotIn("orch", said.replace(str(self.repo), "").replace(str(self.home), ""))

    def live(self, name: str, folder: Path, tool: str = "claude") -> Session:
        return Session(Group.WORKING, tool, name, str(folder), "", None)

    def test_a_second_worker_in_the_same_repository_is_refused_and_named(self):
        self.put(".agents/roles/worker.md")
        sub = self.repo / "src"
        sub.mkdir()
        for tool in ("claude", "codex", "copilot"):
            with self.subTest(tool), mock.patch.object(role, "_live", return_value=[self.live("plum-old", sub, tool)]):
                said = self.refused("claude", "worker")
            self.assertEqual(
                said,
                f"steerly start refuses --role worker: a live worker session holds {self.repo.name} (plum-old); send the order to it instead of starting a second one",
            )

    def test_a_worker_of_another_repository_or_a_role_session_does_not_block(self):
        found = self.put(".agents/roles/worker.md")
        other = self.base / "other"
        (other / ".git").mkdir(parents=True)
        sessions = [self.live("pear-1", other), self.live("Orchestrator", self.repo), self.live("Overseer", self.repo), self.live("", self.repo)]
        with mock.patch.object(role, "_live", return_value=sessions):
            self.assertEqual(self.check("claude", "worker"), found)

    def test_an_ended_worker_does_not_block(self):
        found = self.put(".agents/roles/worker.md")
        with mock.patch.object(role, "_live", return_value=[]):
            self.assertEqual(self.check("claude", "worker"), found)

    def test_a_worker_in_a_linked_worktree_counts_as_the_same_repository(self):
        self.put(".agents/roles/worker.md")
        lane = self.base / "lane"
        lane.mkdir()
        (lane / ".git").write_text(f"gitdir: {self.repo / '.git' / 'worktrees' / 'lane'}\n")
        with mock.patch.object(role, "_live", return_value=[self.live("plum-lane", lane)]):
            said = self.refused("claude", "worker")
        self.assertIn("(plum-lane)", said)

    def test_role_and_agent_together_are_refused(self):
        self.put(".claude/agents/reviewer.md")
        self.assertIn("takes --role or --agent, not both", self.refused("claude", "reviewer", agent="tester"))

    def test_a_second_orchestrator_is_refused_while_one_is_live(self):
        self.put(".agents/roles/orchestrator.md")
        self.check("claude", "orchestrator")
        live = [{"name": "Orchestrator", "pid": 10, "sessionId": "0rch0000-made-up"}, {"name": "Orchestrator", "sessionId": "gone0000-made-up"}]
        with mock.patch.object(role.claude, "_entries", return_value=live):
            said = self.refused("claude", "orchestrator")
        self.assertEqual(said, "steerly start refuses --role orchestrator: a live Orchestrator session holds that role (0rch0000); send the request to it instead of starting a second one")

    def test_a_role_that_is_not_a_plain_name_is_refused(self):
        for name in ("../roles/x", "a/b", "", ".hidden"):
            self.assertIn("a role is letters, digits, - and _ only", self.refused("claude", name))

    def test_no_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as bare, self.assertRaises(SourceError) as caught:
            role.check("claude", "reviewer", "plum", None, Path(bare), self.environ)
        self.assertIn("steerly start --role needs a git repository", str(caught.exception))


class Drivers(unittest.TestCase):
    def test_copilot_starts_with_the_agent_of_the_role(self):
        with mock.patch.object(copilot, "_saved", return_value=False), mock.patch.object(copilot, "_hidden_from_copilot", return_value=["copilot"]), mock.patch.object(copilot, "_open") as opened:
            copilot.start("plum", None, lambda session: None, role="reviewer")
        self.assertIn("--agent=reviewer", opened.call_args.args)

    def test_codex_starts_with_the_role_text_as_developer_instructions(self):
        text = json.dumps("made-up role text")
        with mock.patch.object(codex, "_open") as opened:
            codex.start(None, None, lambda thread: None, instructions=text)
        self.assertEqual(opened.call_args.args, (None, ["-c", f"developer_instructions={text}"]))

    def test_codex_still_refuses_a_claude_option(self):
        with self.assertRaises(SourceError):
            codex.start(None, None, lambda thread: None, agent="reviewer")



class WorkspaceStart(unittest.TestCase):
    def test_an_overseer_and_one_worker_start_in_a_workspace_made_by_init(self):
        from tests.test_workspace import FakeTools

        with tempfile.TemporaryDirectory() as base:
            tools = FakeTools()
            root = Path(base) / "acme"
            workspace.init(root, run=tools.run, ledger=tools.ledger)
            project = root / "orchard"
            (project / ".git").mkdir(parents=True)
            for folder, kind in ((root, "overseer"), (project, "worker")):
                (folder / ".agents" / "roles").mkdir(parents=True)
                (folder / ".agents" / "roles" / f"{kind}.md").write_text("made-up role text", encoding="utf-8")
            started = []

            def launch(name, tool, sandbox, task, folder):
                started.append((name, tool, task.get("role"), Path(os.getcwd()).resolve()))
                return 0

            said = io.StringIO()
            with (
                mock.patch.object(control.herdr, "inside", return_value=False),
                mock.patch.object(control, "_start", launch),
                mock.patch.object(role.claude, "_entries", return_value=[]),
                mock.patch.object(role, "_live", return_value=[]),
                contextlib.redirect_stderr(said),
            ):
                with contextlib.chdir(root):
                    self.assertEqual(control.start("Overseer", "claude", None, role="overseer"), 0)
                with contextlib.chdir(project):
                    self.assertEqual(control.start("orchard-kiwi", "codex", None, role="worker"), 0)
                live = [Session(Group.WORKING, "codex", "orchard-kiwi", str(project), "", None)]
                with mock.patch.object(role, "_live", return_value=live), contextlib.chdir(project):
                    self.assertEqual(control.start("orchard-pear", "claude", None, role="worker"), 1)
            self.assertEqual(
                started,
                [("Overseer", "claude", "overseer", root.resolve()), ("orchard-kiwi", "codex", "worker", project.resolve())],
            )
            self.assertIn("a live worker session holds orchard (orchard-kiwi)", said.getvalue())


if __name__ == "__main__":
    unittest.main()
