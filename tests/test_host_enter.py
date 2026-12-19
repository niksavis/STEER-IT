import os
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import cockpit, engine, home, opening, state
from steer_it.session import Group, Session
from tests.test_cockpit import one, shown
from tests.test_engine import Folder, Hosting, wait_until

SESSION_ID = "5f0c2a1e-7b7d-4c55-9d1e-0a6c2b9e1f30"
ATTACH_ID = "plum42"
OWN_SESSION_VARIABLES = ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "CLAUDE_CODE_SESSION_ID")


def plum() -> Session:
    return Session(Group.IDLE, "claude", "plum", "orchard", "", None, id=SESSION_ID, attach_id=ATTACH_ID)


def no_aside(command: tuple[str, ...]) -> int:
    raise AssertionError(f"host mode ran {command} in the cockpit terminal")


class Stubbed(Hosting):
    def setUp(self):
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state_home = self.root / "state"
        source = str(Path(steer_it.__file__).resolve().parent.parent)
        environment = {name: value for name, value in os.environ.items() if name not in OWN_SESSION_VARIABLES}
        environment |= {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}", "XDG_STATE_HOME": str(self.state_home), "PYTHONPATH": source}
        patched = mock.patch.dict(os.environ, environment, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        for name, value in (("inside", mock.Mock(return_value=True)), ("focus", mock.Mock(side_effect=AssertionError("host mode used Herdr"))), ("open_tab", mock.Mock(side_effect=AssertionError("host mode used Herdr")))):
            herdr = mock.patch.object(opening.herdr, name, value)
            herdr.start()
            self.addCleanup(herdr.stop)
        self._stub('echo "HOSTED $*"; exec sleep 600')

    def _stub(self, body: str) -> None:
        claude = self.bin / "claude"
        claude.write_text(f"#!/bin/sh\n{body}\n")
        claude.chmod(0o755)

    def _enter(self, opener: opening.Opener | None = None, session: Session | None = None) -> str:
        return (opener or opening.Opener(self.hosting)).open(session or plum(), no_aside)

    def _shows(self, handle: engine.Handle, text: str) -> bool:
        return text in self._engine("capture-pane", "-p", "-t", handle)


class Enter(Stubbed):
    def test_enter_opens_one_window_with_the_attach_command_and_shows_it(self):
        self._cockpit()
        told = self._enter()
        windows = self.hosting.windows()
        self.assertEqual(len(windows), 1)
        self.assertEqual(self.hosting.shown(), windows[0].handle)
        wait_until(lambda: self._shows(windows[0].handle, f"HOSTED attach {ATTACH_ID}"), "the hosted claude attach line")
        self.assertIn("F12", told)

    def test_enter_again_shows_the_same_window_also_from_a_cockpit_that_started_again(self):
        self._cockpit()
        self._enter()
        first = self.hosting.windows()
        self.hosting.show_cockpit()
        self._enter()
        self.assertEqual(self.hosting.windows(), first)
        self.assertEqual(self.hosting.shown(), first[0].handle)
        self.hosting.show_cockpit()
        restarted = engine.TmuxEngine(engine.folder())
        self._enter(opening.Opener(restarted))
        self.assertEqual(restarted.windows(), first)
        self.assertEqual(restarted.shown(), first[0].handle)

    def test_f12_returns_to_the_cockpit_after_enter_and_back_to_the_session(self):
        self._cockpit()
        self._attach_client()
        self._enter()
        hosted = self.hosting.windows()[0].handle
        wait_until(lambda: self.hosting.shown() == hosted, "Enter to show the hosted window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() == hosted, "F12 to return to the hosted window")

    def test_enter_on_the_same_attach_target_under_another_session_id_shows_the_same_window(self):
        self._cockpit()
        self._enter()
        first = self.hosting.windows()
        self.hosting.show_cockpit()
        self._enter(session=Session(Group.STOPPED, "claude", "plum", "orchard", "", None, id=ATTACH_ID, attach_id=ATTACH_ID))
        self.assertEqual(self.hosting.windows(), first)
        self.assertEqual(self.hosting.shown(), first[0].handle)

    def test_a_window_with_a_name_that_breaks_lines_never_stops_the_cockpit(self):
        self._cockpit()
        for name in ("one\ntwo", "", "#{?0,x,}", "a\tb"):
            self.assertEqual(self.hosting.tmux("new-window", "-d", "-t", f"={engine.SESSION}:", "-n", name, "--", "sleep", "600").returncode, 0)
        opener = opening.Opener(self.hosting)
        opener.refresh()
        self._enter(opener)
        hosted = [window for window in self.hosting.windows() if window.key]
        self.assertEqual(len(hosted), 1)
        self.assertEqual(self.hosting.shown(), hosted[0].handle)
        self.assertEqual(self.hosting.start(["sh", "-c", "exec sleep 600"]), None)

    def test_a_session_name_without_a_printable_letter_names_the_window_after_the_tool(self):
        self._cockpit()
        self._enter(session=Session(Group.IDLE, "claude", "\n\x1b", "orchard", "", None, id=SESSION_ID, attach_id=ATTACH_ID))
        self.assertEqual([window.name for window in self.hosting.windows()], ["claude"])

    def test_enter_on_a_hosted_session_that_failed_opens_it_again_in_one_window(self):
        self._cockpit()
        self._stub(f'if [ ! -e {shlex.quote(str(self.root / "failed"))} ]; then touch {shlex.quote(str(self.root / "failed"))}; exit 3; fi; echo "HOSTED $*"; exec sleep 600')
        self._enter()
        wait_until(lambda: [window.ended for window in self.hosting.windows()] == [True], "the first attach to fail")
        self._enter()
        windows = self.hosting.windows()
        self.assertEqual([window.ended for window in windows], [False])
        self.assertEqual(self.hosting.shown(), windows[0].handle)
        wait_until(lambda: self._shows(windows[0].handle, f"HOSTED attach {ATTACH_ID}"), "the second attach line")

    def test_enter_on_a_session_with_no_command_opens_no_window(self):
        self._cockpit()
        told = self._enter(session=Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="thread-1"))
        self.assertEqual(self.hosting.windows(), [])
        self.assertIsNone(self.hosting.shown())
        self.assertIn(opening.ELSEWHERE, told)

    def test_a_state_that_the_hosted_session_sets_reaches_the_cockpit(self):
        self._cockpit()
        report = shlex.join([sys.executable, "-m", "steer_it", "state", "set", "--session", SESSION_ID, "--state", "needs-you", "--waiting", "hosted and waiting"])
        self._stub(f"{report}; exec sleep 600")
        self.assertEqual(state.reported(), {})
        self._enter()
        told = wait_until(lambda: state.reported().get(("claude", SESSION_ID)), "the hosted state to reach the state folder")
        self.assertEqual((told["state"], told["waiting"]), ("needs-you", "hosted and waiting"))
        self.assertTrue(state.folder("").is_relative_to(self.state_home))


class KeyLine(Folder):
    def setUp(self):
        super().setUp()
        claude = Path(self.root) / "claude"
        claude.write_text("#!/bin/sh\n")
        claude.chmod(0o755)
        patched = mock.patch.dict(os.environ, {"PATH": f"{self.root}{os.pathsep}{os.environ.get('PATH', '')}"})
        patched.start()
        self.addCleanup(patched.stop)

    def test_in_host_mode_the_key_line_says_enter_show_and_f12_back(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = []
        view = cockpit.View()
        view.way_of = opening.Opener(hosting).way
        text = "\n".join(line.text for line in shown(view, [one("fig", attach_id=ATTACH_ID)]).lines)
        self.assertIn(("Enter", "show"), view.bar())
        self.assertIn(("F12", "back"), view.bar())
        self.assertNotIn(("Enter", "open session"), view.bar())
        self.assertIn("[Enter] show", text)
        self.assertIn("[F12] back", text)

    def test_outside_host_mode_enter_runs_the_attach_command_in_this_window_as_before(self):
        view = cockpit.View()
        opener = opening.Opener()
        view.way_of = opener.way
        with mock.patch.object(opening.herdr, "inside", return_value=False):
            shown(view, [one("fig", attach_id=ATTACH_ID)])
            ran: list[tuple[str, ...]] = []
            told = opener.open(one("fig", attach_id=ATTACH_ID), lambda command: ran.append(command) or 0)
            self.assertIn(("Enter", "open session"), view.bar())
        self.assertEqual(ran, [("claude", "attach", ATTACH_ID)])
        self.assertEqual(told, "back from fig")

    def test_the_hosted_cockpit_hands_its_engine_to_the_cockpit_view(self):
        with (
            mock.patch.dict(os.environ, {engine.MARK: str(engine.folder() / "engine")}),
            mock.patch.object(home, "_enter_workspace", return_value=""),
            mock.patch.object(home, "_start_server", return_value=""),
            mock.patch.object(home.watch, "run", return_value=2) as cockpit_run,
        ):
            self.assertEqual(home.run(), 2)
        hosting = cockpit_run.call_args.args[1]
        self.assertIsInstance(hosting, engine.TmuxEngine)
        self.assertEqual(hosting.socket, engine.folder() / "engine")


if __name__ == "__main__":
    unittest.main()
