import contextlib
import io
import os
import sys
from pathlib import Path
from unittest import mock

from steer_it import engine, home, last_workspace, resolver
from tests.test_engine import wait_until
from tests.test_host_start import COCKPIT, Started

VERSION = "0.0.5"
QUIET = ["sleep", "600"]


class LastWorkspace(Started):
    def setUp(self):
        super().setUp()
        self.nowhere = self.root / "nowhere"
        self.nowhere.mkdir()
        self.other = self.root / "a-second-workspace-with-a-long-name-that-no-line-may-cut"
        (self.other / ".steer-it").mkdir(parents=True)
        (self.other / ".git").mkdir()
        (self.other / ".steer-it" / "workspace.toml").write_text("")
        for change in (mock.patch.object(home.version, "number", return_value=VERSION), contextlib.chdir(self.nowhere)):
            change.__enter__()
            self.addCleanup(change.__exit__, None, None, None)

    def _cockpit_in(self, folder: Path, program: list[str]) -> engine.Cockpit:
        with contextlib.chdir(folder):
            self.hosting.start(program, VERSION)
        found = self.hosting.cockpit()
        wait_until(lambda: self._folder_of(found) == folder.resolve(), "the cockpit to run in its folder")
        return found

    def _folder_of(self, found: engine.Cockpit) -> Path:
        return Path(f"/proc/{found.pid}/cwd").resolve()

    def _steer_in(self, folder: Path, answer: object = "") -> tuple[bool, str]:
        said = io.StringIO()
        with (
            contextlib.chdir(folder),
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0) as attach,
            mock.patch("builtins.input", side_effect=[answer]),
            contextlib.redirect_stderr(said),
            contextlib.redirect_stdout(said),
        ):
            self.assertEqual(home.host(), 0)
        return attach.called, said.getvalue()

    def _saved(self) -> Path | None:
        try:
            return resolver.saved()
        except OSError:
            return None

    def test_a_cockpit_without_a_workspace_uses_the_one_in_which_the_person_runs_steer(self):
        found = self._cockpit_in(self.nowhere, [sys.executable, "-B", "-c", COCKPIT, str(self.hosting.folder)])
        cockpit = engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))
        tab = self._hosted("plum", "exec sleep 600")
        wait_until(lambda: self._shows(cockpit, "STEER"), "the first picture of the cockpit")
        self.assertEqual(self._folder_of(found), self.nowhere)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        wait_until(lambda: self._folder_of(found) == self.workspace, "the cockpit to use the workspace")
        wait_until(lambda: self._shows(cockpit, "now shows the workspace"), "the word about the workspace")
        self.assertEqual(self.hosting.cockpit(), found)
        self.assertEqual([window.handle for window in self.hosting.windows()], [tab])

    def test_steer_in_another_workspace_says_which_one_the_cockpit_shows_and_how_to_change(self):
        found = self._cockpit_in(self.workspace, QUIET)
        attached, said = self._steer_in(self.other)
        self.assertTrue(attached)
        self.assertEqual(len(said.splitlines()), 1, said)
        for word in (str(self.workspace), str(self.other), "press q"):
            self.assertIn(word, said)
        self.assertEqual(self._saved(), self.other)
        self.assertEqual(self.hosting.cockpit(), found)

    def test_a_person_who_leaves_at_the_question_changes_no_workspace(self):
        self._cockpit_in(self.workspace, QUIET)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        attached, said = self._steer_in(self.other, KeyboardInterrupt())
        self.assertFalse(attached)
        self.assertIn(str(self.workspace), said)
        self.assertEqual(self._saved(), self.workspace)

    def test_steer_outside_every_workspace_opens_the_cockpit_without_a_question(self):
        self._cockpit_in(self.workspace, QUIET)
        self.assertEqual(self._steer_in(self.nowhere), (True, ""))
        self.assertIsNone(self._saved())

    def test_steer_in_a_tab_says_which_workspace_the_cockpit_shows(self):
        self._cockpit_in(self.workspace, QUIET)
        with mock.patch.object(home, "_in_a_tab", return_value=True):
            attached, said = self._steer_in(self.other)
        self.assertFalse(attached)
        self.assertIn(home.IN_A_TAB, said)
        self.assertIn(str(self.workspace), said)

    def test_the_cockpit_changes_to_the_last_workspace_when_the_person_leaves_it_with_q(self):
        runs = []

        def run(told: str, _hosting: engine.TmuxEngine) -> int:
            runs.append((Path.cwd(), told))
            if len(runs) == 2:
                last_workspace.save(self.other)
            return 0 if len(runs) < 4 else 1

        with contextlib.chdir(self.workspace), mock.patch.object(home.watch, "run", run), mock.patch.object(self.hosting, "detach"):
            self.assertEqual(home._hosted(self.hosting, "first"), 1)
        self.assertEqual([place for place, _ in runs], [self.workspace, self.workspace, self.other, self.other])
        self.assertEqual([told for _, told in runs][:2], ["first", ""])
        self.assertIn(str(self.other), runs[2][1])
        self.assertEqual(runs[3][1], "")

    def test_a_saved_workspace_that_is_gone_changes_nothing(self):
        last_workspace.save(self.root / "gone")
        with contextlib.chdir(self.workspace):
            self.assertIsNone(last_workspace.follow())
            self.assertEqual(Path.cwd(), self.workspace)
