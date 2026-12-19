import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, control, herdr

NAME = "worker.one_2-b"


class TrackerSession(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / ".steer-it").mkdir()
        (Path(folder.name) / ".steer-it" / "workspace.toml").write_text("")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name, claude.TRACKER_SESSION: NAME})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_herdr_tab_gets_its_own_name_as_tracker_session(self):
        made = {"tab": {"tab_id": "w1:t9"}, "root_pane": {"pane_id": "w1:p9"}}
        with mock.patch.object(herdr, "_ask", return_value=made) as ask, mock.patch.object(herdr, "_call"):
            herdr.open_tab("plum", "codex", "steer-it", "start")
        arguments = list(ask.call_args.args)
        self.assertEqual(arguments[arguments.index(f"{claude.TRACKER_SESSION}=plum") - 1], "--env")
        self.assertNotIn(f"{claude.TRACKER_SESSION}={NAME}", arguments)

    def test_the_background_session_gets_its_own_name_as_tracker_session(self):
        with (
            mock.patch.object(claude, "_named", side_effect=[[], [{"sessionId": "s1"}]]),
            mock.patch.object(claude, "run_tool") as run,
            mock.patch("sys.stdout"),
        ):
            claude.start("plum", None, lambda session: None)
        given = [part for part in run.call_args.args if part.startswith("--settings=")]
        self.assertEqual([json.loads(part.removeprefix("--settings="))["env"] for part in given], [{claude.TRACKER_SESSION: "plum"}])

    def test_a_starter_without_a_tracker_session_still_names_the_new_one(self):
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(claude, "_named", side_effect=[[], [{"sessionId": "s1"}]]),
            mock.patch.object(claude, "run_tool") as run,
            mock.patch("sys.stdout"),
        ):
            del os.environ[claude.TRACKER_SESSION]
            claude.start("plum", None, lambda session: None)
        given = [part for part in run.call_args.args if str(part).startswith("--settings=")]
        self.assertEqual([json.loads(part.removeprefix("--settings="))["env"] for part in given], [{claude.TRACKER_SESSION: "plum"}])

    def test_a_bad_tracker_session_is_refused_before_the_start(self):
        for value in ("", "-lead", "has space", "a" * 129, "a/b"):
            with (
                self.subTest(value=value),
                mock.patch.dict(os.environ, {claude.TRACKER_SESSION: value}),
                mock.patch.object(control, "_start") as start,
                mock.patch.object(control.herdr, "inside", return_value=False),
                mock.patch("sys.stderr"),
            ):
                self.assertEqual(control.start("plum", "claude", None), 1)
                start.assert_not_called()

    def test_a_good_tracker_session_starts(self):
        with mock.patch.object(control, "_start") as start, mock.patch.object(control.herdr, "inside", return_value=False):
            self.assertEqual(control.start("plum", "claude", None), 0)
        start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
