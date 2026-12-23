import contextlib
import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, control, copilot, role, up
from tests.test_role_choice import Workspace


class StateFolder(Workspace):
    def setUp(self):
        super().setUp()
        self.begun = []
        for tool in (claude, codex, copilot):
            for name in ("start", "attach"):
                replaced = mock.patch.object(tool, name, side_effect=lambda *_, tool=tool, **__: self.begun.append(tool))
                replaced.start()
                self.addCleanup(replaced.stop)

    def places(self):
        file, link, inside = self.root / "file", self.root / "link", self.root / "inside"
        file.touch()
        link.symlink_to(self.root / "gone")
        inside.mkdir()
        (inside / "steer-it").touch()
        for about, place in (("a file", file), ("a broken link", link), ("a file as the folder itself", inside)):
            yield about, place, "a file or a broken link stands in its way. Move it away, or name another place"
        if os.geteuid() != 0:
            closed, made = self.root / "closed", self.root / "made"
            closed.mkdir()
            (made / "steer-it").mkdir(parents=True)
            for folder in (closed, made / "steer-it"):
                folder.chmod(0o500)
                self.addCleanup(folder.chmod, 0o700)
            yield "cannot be made", closed, "Permission denied"
            yield "read-only", made, "Permission denied"

    def refused(self, run, place, reason):
        said, printed = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(place)}), contextlib.redirect_stderr(said), contextlib.redirect_stdout(printed):
            self.assertEqual(run(), 1)
        self.assertEqual((said.getvalue().count("\n"), printed.getvalue(), self.begun), (1, "", []))
        self.assertIn(f"cannot write in its state folder {place / 'steer-it'}: {reason}", said.getvalue())

    def test_a_start_and_a_list_say_in_one_line_that_the_state_folder_cannot_be_written(self):
        listed = self.repo / "steer-it.toml"
        for about, place, reason in self.places():
            for tool in control.DRIVERS:
                for kind in ("orchestrator", "overseer", "worker", None):
                    with self.subTest(about, tool=tool, kind=kind):
                        self.refused(lambda: control.start("plum", tool, None, role=kind), place, reason)
                        listed.write_text(f'[[session]]\nname = "plum"\ntool = "{tool}"\n' + (f'role = "{kind}"\n' if kind else ""))
                        self.refused(lambda: up.run(str(listed)), place, reason)
                if tool != "claude":
                    with self.subTest(about, tool=tool, attach=True):
                        self.refused(lambda: control.attach("plum", tool, None), place, reason)

    def test_a_running_claude_session_opens_without_the_state_folder(self):
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.repo / ".steer-it" / "workspace.toml")}):
            self.assertEqual(control.attach("plum", "claude", None), 0)
        self.assertEqual(self.begun, [claude])

    def test_a_full_disk_is_named(self):
        full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        with mock.patch.object(tempfile, "TemporaryFile", side_effect=full):
            self.refused(lambda: control.start("plum", "claude", None), self.root / "state", "No space left on device")

    def test_the_check_leaves_no_file_and_the_start_goes_on(self):
        with mock.patch.object(role, "check"), mock.patch.object(role, "_live", return_value=[]), mock.patch.object(control.herdr, "inside", return_value=False), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(control.start("plum", "claude", None, role="worker"), 0)
        self.assertEqual(self.begun, [claude])
        self.assertFalse([entry for entry in Path(self.root / "state" / "steer-it").iterdir() if entry.name.startswith("tmp")])


if __name__ == "__main__":
    unittest.main()
