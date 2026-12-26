import json
import os
from pathlib import Path
from unittest import mock

from steer_it import last_project
from steer_it.session import state_folder
from tests.test_start_panel import ENTER, ESC, RIGHT, TAB, Workspace


class FirstFolder(Workspace):
    def first(self, near: str = "") -> str:
        starter = self.starter()
        self.press(starter, "s", near=near)
        return self.said(starter)

    def use(self, *keys: str, near: str = "") -> None:
        starter = self.starter()
        self.press(starter, "s", *keys, near=near)
        self.started(starter)

    def held(self, content: bytes) -> Path:
        file = state_folder() / last_project.FILE
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        return file

    def inside(self, folder: Path) -> None:
        before = Path.cwd()
        self.addCleanup(os.chdir, before)
        os.chdir(folder)

    def test_the_form_starts_with_the_project_of_the_last_start(self):
        self.use(RIGHT, ENTER)
        self.assertEqual(self.first(), "will run: claude in plum as plum")
        self.use(RIGHT, RIGHT, ENTER)
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_a_project_whose_path_was_typed_counts_as_used(self):
        self.use(*str(self.workspace / "plum"), ENTER)
        self.assertEqual(self.first(), "will run: claude in plum as plum")

    def test_the_last_project_wins_over_the_folder_in_which_it_started(self):
        self.use(ENTER, near="orchard")
        self.inside(self.workspace / "plum")
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_before_the_first_use_the_form_starts_with_the_project_around_the_start_folder(self):
        deep = self.workspace / "plum" / "src"
        deep.mkdir()
        self.inside(deep)
        self.assertEqual(self.first(), "will run: claude in plum as plum")

    def test_a_folder_outside_every_project_leaves_the_first_project(self):
        self.inside(self.workspace)
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_a_project_inside_another_one_wins_over_the_outer_one(self):
        (self.workspace / "plum" / "stone").mkdir()
        listed = self.workspace / ".steer-it" / "workspace.toml"
        listed.write_text(listed.read_text() + '[[project]]\npath = "plum/stone"\n')
        self.inside(self.workspace / "plum" / "stone")
        self.assertEqual(self.first(), "will run: claude in plum/stone as stone")

    def test_the_last_project_wins_over_the_selected_row(self):
        self.use(RIGHT, ENTER)
        self.assertEqual(self.first("orchard"), "will run: claude in plum as plum")

    def test_the_start_folder_wins_over_the_selected_row(self):
        self.inside(self.workspace / "plum")
        self.assertEqual(self.first("orchard"), "will run: claude in plum as plum")

    def test_the_selected_row_counts_when_nothing_else_is_known(self):
        self.inside(self.workspace)
        self.assertEqual(self.first("plum"), "will run: claude in plum as plum")

    def test_a_deeply_nested_file_does_not_stop_a_start(self):
        self.held(b'{"x": ' + b"[" * 2000 + b"]" * 2000 + b"}")
        self.use(RIGHT, ENTER)
        self.assertEqual(self.first(), "will run: claude in plum as plum")

    def test_a_link_to_another_file_is_neither_read_nor_changed(self):
        other = self.root / "other.json"
        other.write_text(json.dumps({"sign": "pear", str(self.workspace): "plum"}))
        file = self.held(b"")
        file.unlink()
        file.symlink_to(other)
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")
        self.use(RIGHT, ENTER)
        self.assertEqual(json.loads(file.read_text()), {str(self.workspace): "plum"})
        self.assertIn("pear", other.read_text())

    def test_a_pipe_in_the_place_of_the_file_does_not_stop_the_form(self):
        file = self.held(b"")
        file.unlink()
        os.mkfifo(file)
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_a_closed_form_and_a_pasted_line_break_change_nothing(self):
        starter = self.starter()
        self.press(starter, "s", RIGHT, TAB, TAB, TAB, "\x1b[200~one\ntwo", ESC)
        self.assertIsNone(starter.panel)
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_each_workspace_keeps_its_own_project(self):
        last_project.save(self.workspace, "plum")
        last_project.save(self.root / "other", "orchard")
        self.assertEqual(last_project.of(self.workspace), "plum")
        self.assertEqual(last_project.of(self.root / "other"), "orchard")
        self.assertEqual((state_folder() / last_project.FILE).stat().st_mode & 0o777, 0o600)

    def test_a_kept_name_that_is_no_project_any_more_is_left_out(self):
        last_project.save(self.workspace, "sold")
        self.assertEqual(self.first(), "will run: claude in orchard as orchard")

    def test_a_file_that_cannot_be_read_leaves_the_first_project(self):
        file = state_folder() / last_project.FILE
        file.parent.mkdir(parents=True, exist_ok=True)
        for held in (b"", b"{", b"[]", json.dumps({str(self.workspace): 3}).encode(), b"[" * 100000, bytes([255])):
            with self.subTest(held[:9]):
                file.write_bytes(held)
                self.assertEqual(self.first(), "will run: claude in orchard as orchard")
        self.use(RIGHT, ENTER)
        self.assertEqual(self.first(), "will run: claude in plum as plum")

    def test_a_session_starts_when_the_project_cannot_be_kept(self):
        starter = self.starter()
        with mock.patch.object(last_project.os, "replace", side_effect=OSError(28, "No space left on device")):
            self.press(starter, "s", RIGHT, ENTER)
        self.assertEqual(self.started(starter), [f"start plum --tool claude --role worker|{self.workspace / 'plum'}"])
        self.assertEqual([place.name for place in state_folder().iterdir() if place.name.startswith(".last-project-")], [])

    def test_a_start_folder_that_is_gone_leaves_the_first_project(self):
        with mock.patch.object(last_project.Path, "cwd", side_effect=FileNotFoundError):
            self.assertEqual(self.first(), "will run: claude in orchard as orchard")
