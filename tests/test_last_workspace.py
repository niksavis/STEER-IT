import contextlib
import io
import os
import sys
import time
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
        self._make_workspace(self.other)
        for change in (mock.patch.object(home.version, "number", return_value=VERSION), contextlib.chdir(self.nowhere)):
            change.__enter__()
            self.addCleanup(change.__exit__, None, None, None)

    def _make_workspace(self, folder: Path, settings: str = "") -> None:
        (folder / ".steer-it").mkdir(parents=True)
        (folder / ".git").mkdir()
        (folder / ".steer-it" / "workspace.toml").write_text(settings)

    def _real_cockpit_in(self, folder: Path) -> tuple[engine.Cockpit, engine.Handle]:
        found = self._cockpit_in(folder, [sys.executable, "-B", "-c", COCKPIT, str(self.hosting.folder)])
        cockpit = engine.Handle(self._engine("show-options", "-gqv", "@cockpit"))
        wait_until(lambda: self._shows(cockpit, "STEER"), "the first picture of the cockpit")
        return found, cockpit

    def _cockpit_in(self, folder: Path, program: list[str], number: str = VERSION) -> engine.Cockpit:
        with contextlib.chdir(folder):
            self.hosting.start(program, number)
        found = self.hosting.cockpit()
        wait_until(lambda: self._folder_of(found) == folder.resolve(), "the cockpit to run in its folder")
        return found

    def _folder_of(self, found: engine.Cockpit) -> Path:
        return Path(f"/proc/{found.pid}/cwd").resolve()

    def _steer_in(self, folder: Path, answer: object = "", code: int = 0) -> tuple[bool, str]:
        said = io.StringIO()
        with (
            contextlib.chdir(folder),
            mock.patch.object(engine.TmuxEngine, "attach", return_value=0) as attach,
            mock.patch("builtins.input", side_effect=[answer]),
            contextlib.redirect_stderr(said),
            contextlib.redirect_stdout(said),
        ):
            self.assertEqual(home.host(), code)
        return attach.called, said.getvalue()

    def _saved(self) -> Path | None:
        try:
            return resolver.saved()
        except OSError:
            return None

    def test_a_cockpit_without_a_workspace_uses_the_one_in_which_the_person_runs_steer(self):
        found, cockpit = self._real_cockpit_in(self.nowhere)
        tab = self._hosted("plum", "exec sleep 600")
        self.assertEqual(self._folder_of(found), self.nowhere)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        wait_until(lambda: self._folder_of(found) == self.workspace, "the cockpit to use the workspace")
        wait_until(lambda: self._shows(cockpit, "now shows the workspace"), "the word about the workspace")
        self.assertEqual(self.hosting.cockpit(), found)
        self.assertEqual([window.handle for window in self.hosting.windows()], [tab])

    def test_a_cockpit_uses_its_own_folder_when_that_becomes_a_workspace(self):
        _, cockpit = self._real_cockpit_in(self.nowhere)
        self._make_workspace(self.nowhere)
        self.assertEqual(self._steer_in(self.nowhere), (True, ""))
        wait_until(lambda: self._shows(cockpit, "now shows the workspace"), "the word about the workspace")

    def test_a_cockpit_in_a_damaged_workspace_does_not_move_to_the_one_of_an_earlier_day(self):
        damaged = self.root / "damaged"
        self._make_workspace(damaged, "[[")
        last_workspace.save(self.other)
        found, cockpit = self._real_cockpit_in(damaged)
        attached, said = self._steer_in(damaged)
        self.assertTrue(attached)
        for word in ("workspace.toml", home.NOTHING):
            self.assertIn(word, said)
        for name in ("plum", "pear", "quince"):
            self._list_the_new_session(name)
            wait_until(lambda name=name: self._shows(cockpit, name), "the next picture of the cockpit")
            self.assertEqual(self._folder_of(found), damaged)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        wait_until(lambda: self._folder_of(found) != damaged, "the cockpit to change once")
        self.assertEqual(self._folder_of(found), self.workspace)

    def test_steer_in_a_damaged_workspace_names_the_fault_and_the_cockpit_keeps_its_workspace(self):
        found, _ = self._real_cockpit_in(self.nowhere)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        wait_until(lambda: self._folder_of(found) == self.workspace, "the cockpit to use the workspace")
        damaged = self.root / "damaged"
        self._make_workspace(damaged, "[[")
        attached, said = self._steer_in(damaged)
        self.assertTrue(attached)
        for word in ("workspace.toml", str(self.workspace)):
            self.assertIn(word, said)
        self.assertEqual(self._folder_of(found), self.workspace)
        self.assertEqual(self._saved(), self.workspace)

    def test_a_clock_that_goes_back_neither_hides_a_new_choice_nor_brings_an_old_one(self):
        day = 24 * 3600
        file = last_workspace.state_folder() / resolver.SAVED
        for moved in (-day, day):
            with self.subTest(moved=moved):
                last_workspace.save(self.other)
                os.utime(file, (time.time() - moved, time.time() - moved))
                seen = last_workspace.mark()
                self.assertIsNone(last_workspace.follow(seen, None))
                last_workspace.save(self.workspace)
                os.utime(file, (time.time() + moved, time.time() + moved))
                self.assertEqual(last_workspace.follow(seen, None), self.workspace)
                os.chdir(self.nowhere)

    def test_a_question_about_the_version_names_the_other_workspace_too(self):
        for number, in_view in (("0.0.9", False), ("0.0.4", True)):
            with self.subTest(number=number), mock.patch.object(engine.TmuxEngine, "attached", return_value=in_view):
                self._cockpit_in(self.workspace, QUIET, number)
                attached, said = self._steer_in(self.other, KeyboardInterrupt())
                self.assertFalse(attached)
                for word in (number, str(self.workspace), str(self.other)):
                    self.assertIn(word, said)
                self._engine("kill-server")
                wait_until(lambda: not self.hosting.running(), "the engine to end")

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
        with mock.patch.object(home.lifecycle, "ancestors", return_value=[self._tab()]):
            attached, said = self._steer_in(self.other)
        self.assertFalse(attached)
        self.assertIn(home.IN_A_TAB.format(back="Alt+H or F12"), said)
        self.assertIn(str(self.workspace), said)
        self.assertEqual(self._saved(), self.other)

    def test_steer_that_would_open_inside_itself_keeps_the_saved_workspace(self):
        self._cockpit_in(self.workspace, QUIET)
        self.assertEqual(self._steer_in(self.workspace), (True, ""))
        tab = self._tab()
        for when, looks in (("at the first look", [{tab}]), ("after the question", [set(), {tab}])):
            with self.subTest(when=when), mock.patch.object(home, "_looking_on", side_effect=looks):
                attached, said = self._steer_in(self.other, code=1)
                self.assertFalse(attached)
                self.assertIn(home.SHOWN_IN_A_TAB, said)
                self.assertEqual(self._saved(), self.workspace)

    def _tab(self) -> int:
        handle = self._hosted("plum", "exec sleep 600")
        return next(window.pane_pid for window in self.hosting.windows() if window.handle == handle)

    def test_the_cockpit_changes_to_the_last_workspace_when_the_person_leaves_it_with_q(self):
        runs = []

        def run(told: str, _hosting: engine.TmuxEngine, _seen: tuple[int, ...], *_: object) -> int:
            runs.append((Path.cwd(), told))
            if len(runs) == 2:
                last_workspace.save(self.other)
            return 0 if len(runs) < 4 else 1

        with contextlib.chdir(self.workspace), mock.patch.object(home.watch, "run", run), mock.patch.object(self.hosting, "detach"):
            self.assertEqual(home._hosted(self.hosting, "first", last_workspace.mark()), 1)
        self.assertEqual([place for place, _ in runs], [self.workspace, self.workspace, self.other, self.other])
        self.assertEqual([told for _, told in runs][:2], ["first", ""])
        self.assertIn(str(self.other), runs[2][1])
        self.assertEqual(runs[3][1], "")

    def test_a_saved_workspace_that_is_gone_changes_nothing(self):
        seen = last_workspace.mark()
        last_workspace.save(self.root / "gone")
        with contextlib.chdir(self.workspace):
            self.assertIsNone(last_workspace.follow(seen, self.workspace))
            self.assertEqual(Path.cwd(), self.workspace)
