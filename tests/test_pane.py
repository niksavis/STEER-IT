import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import hook, pane

PANE = "w1:p2"
HERDR = {"HERDR_ENV": "1", "HERDR_PANE_ID": PANE}


class Plan(unittest.TestCase):
    def test_each_event_gets_its_label(self):
        cases = {
            "SessionStart": pane.CLEAR,
            "UserPromptSubmit": pane.CLEAR,
            "PostToolUse": pane.CLEAR,
            "PreToolUse": None,
            "Notification": None,
        }
        for name, action in cases.items():
            with self.subTest(name=name):
                self.assertEqual(pane.plan({"hook_event_name": name}), action)

    def test_a_permission_request_names_the_tool_and_first_word(self):
        event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "  git push origin"}}
        self.assertEqual(pane.plan(event), pane.Action({"blocked": "needs you: Bash git"}, pane.BLOCKED_TTL_MS))
        bare = {"hook_event_name": "PermissionRequest", "tool_name": 7, "tool_input": "x"}
        self.assertEqual(pane.plan(bare), pane.Action({"blocked": "needs you: tool"}, pane.BLOCKED_TTL_MS))

    def test_a_stop_with_background_work_is_paused_and_without_is_cleared(self):
        busy = {"hook_event_name": "Stop", "background_tasks": [1, 2], "session_crons": {"a": 1}}
        text = "paused: 3 background"
        self.assertEqual(pane.plan(busy), pane.Action({"idle": text, "done": text}, pane.PAUSED_TTL_MS))
        self.assertEqual(pane.plan({"hook_event_name": "Stop", "background_tasks": "x"}), pane.CLEAR)


class Argv(unittest.TestCase):
    def test_labels_carry_a_ttl_and_clean_text(self):
        command = pane.argv("herdr", PANE, {"blocked": "a\x1bb\n" + "x" * 100}, 5, seq=9)
        self.assertEqual(command[:6], ["herdr", "pane", "report-metadata", PANE, "--source", "steer-it"])
        self.assertEqual(command[6:8], ["--state-label", "blocked=" + ("a b " + "x" * 100)[:80]])
        self.assertEqual(command[8:], ["--ttl-ms", "5", "--seq", "9"])

    def test_no_labels_clears(self):
        self.assertEqual(pane.argv("h", PANE, None, None, seq=1)[6:], ["--clear-state-labels", "--seq", "1"])

    def test_a_bad_pane_id_is_refused(self):
        for value in ("", "w1", "w1:p2;rm", "a" * 17 + ":p"):
            with self.subTest(value=value):
                self.assertIsNone(pane.pane_id({"HERDR_PANE_ID": value}))
        self.assertEqual(pane.pane_id({"HERDR_PANE_ID": PANE}), PANE)

    def test_the_binary_is_an_absolute_executable_or_herdr_on_path(self):
        with tempfile.TemporaryDirectory() as folder:
            found = Path(folder) / "herdr"
            found.write_text("")
            found.chmod(found.stat().st_mode | stat.S_IXUSR)
            self.assertEqual(pane.binary({"HERDR_BIN_PATH": str(found)}), str(found))
            self.assertEqual(pane.binary({"HERDR_BIN_PATH": "herdr", "PATH": folder}), str(found))
            self.assertIsNone(pane.binary({"PATH": os.path.join(folder, "none")}))


class Label(unittest.TestCase):
    event = {"hook_event_name": "UserPromptSubmit"}

    def test_nothing_runs_outside_herdr_or_without_a_pane(self):
        for environ in ({"HERDR_PANE_ID": PANE}, {"HERDR_ENV": "1"}, {"HERDR_ENV": "0", "HERDR_PANE_ID": PANE}):
            with self.subTest(environ=environ), mock.patch.object(pane.subprocess, "run") as run:
                pane.label(self.event, environ)
                run.assert_not_called()

    def test_inside_herdr_the_label_is_reported(self):
        with mock.patch.object(pane, "binary", return_value="/bin/herdr"), mock.patch.object(pane.subprocess, "run") as run:
            pane.label(self.event, HERDR)
        command = run.call_args.args[0]
        self.assertEqual(command[:7], ["/bin/herdr", "pane", "report-metadata", PANE, "--source", "steer-it", "--clear-state-labels"])
        self.assertEqual(run.call_args.kwargs["timeout"], pane.TIMEOUT_SECONDS)

    def test_a_failing_herdr_is_quiet(self):
        with (
            mock.patch.object(pane, "binary", return_value="/bin/herdr"),
            mock.patch.object(pane.subprocess, "run", side_effect=pane.subprocess.TimeoutExpired("herdr", 1)),
        ):
            pane.label(self.event, HERDR)


class Hook(unittest.TestCase):
    def run_hook(self, event):
        with (
            mock.patch.object(hook, "_input", return_value=event),
            mock.patch.object(hook.pane, "label") as label,
            mock.patch.object(hook, "_record") as record,
        ):
            self.assertEqual(hook.run(label=True), 0)
        return label, record

    def test_a_stop_is_labelled_and_not_recorded(self):
        label, record = self.run_hook({"hook_event_name": "Stop"})
        label.assert_called_once()
        record.assert_not_called()

    def test_a_permission_request_is_labelled_and_still_recorded(self):
        event = {"hook_event_name": "PermissionRequest", "session_id": "s", "tool_name": "Bash", "tool_input": {}}
        label, record = self.run_hook(event)
        label.assert_called_once()
        record.assert_called_once_with(event)

    def test_a_label_error_does_not_stop_the_record(self):
        event = {"hook_event_name": "PermissionRequest"}
        with (
            mock.patch.object(hook, "_input", return_value=event),
            mock.patch.object(hook.pane, "label", side_effect=RuntimeError),
            mock.patch.object(hook, "_record") as record,
        ):
            self.assertEqual(hook.run(label=True), 0)
        record.assert_called_once_with(event)


    def test_without_the_flag_no_label_is_set(self):
        event = {"hook_event_name": "PermissionRequest"}
        with (
            mock.patch.object(hook, "_input", return_value=event),
            mock.patch.object(hook.pane, "label") as label,
            mock.patch.object(hook, "_record") as record,
        ):
            self.assertEqual(hook.run(), 0)
        label.assert_not_called()
        record.assert_called_once_with(event)


if __name__ == "__main__":
    unittest.main()
