import os
import shlex
import sys
import time
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import steer_it
from steer_it import cockpit, engine, home, opening, privacy, state, team
from steer_it.session import Group, Kind, Session, SourceError
from tests.test_cockpit import one, shown
from tests.test_engine import Folder, Hosting, wait_until

SESSION_ID = "5f0c2a1e-7b7d-4c55-9d1e-0a6c2b9e1f30"
ATTACH_ID = "plum42"
REAL_HERDR = types.SimpleNamespace(session_places=opening.herdr.session_places, tab_labels=opening.herdr.tab_labels)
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
        for name, value in (("inside", mock.Mock(return_value=True)), ("focus", mock.Mock(side_effect=AssertionError("host mode used Herdr"))), ("open_tab", mock.Mock(side_effect=AssertionError("host mode used Herdr"))), ("focus_pane", mock.Mock(side_effect=AssertionError("host mode used Herdr"))), ("session_places", mock.Mock(return_value={})), ("tab_labels", mock.Mock(return_value={})), ("saved_tabs", mock.Mock(return_value=[]))):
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
        self.assertIn("Alt+H", told)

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
        self.assertIsInstance(told, opening.NoWay)
        self.assertEqual((told.session.name, told.why), ("", opening.WHY_NOT[Kind.UNKNOWN]))

    def test_enter_on_a_session_in_a_herdr_tab_focuses_its_pane_also_in_the_tab_of_the_cockpit(self):
        self._cockpit()
        pear = Session(Group.IDLE, "claude", "pear", "orchard", "", None, id="0a1b", kind=Kind.WINDOW)
        for tab, where, back in (("w1:t2", "the tab garden", "select the tab team"), ("w1:t1", "its pane in this tab", "select the pane of this cockpit")):
            with (
                self.subTest(tab=tab),
                mock.patch.dict(os.environ, {"HERDR_TAB_ID": "w1:t1"}),
                mock.patch.object(opening.herdr, "session_places", return_value={"0a1b": (tab, "w1:p7")}),
                mock.patch.object(opening.herdr, "tab_labels", return_value={"w1:t1": "team", "w1:t2": "garden"}),
                mock.patch.object(opening.herdr, "focus_pane") as focused,
            ):
                opener = opening.Opener(self.hosting)
                opener.refresh()
                way = opener.way(pear)
                self.assertEqual((way.where, way.back, way.hosted), (where, back, False))
                told = self._enter(opener, pear)
                focused.assert_called_once_with("w1:p7")
                self.assertIn(back, told)
                self.assertEqual(self.hosting.windows(), [])

    def test_enter_reaches_the_herdr_pane_of_a_codex_session_that_steer_it_did_not_open(self):
        self._cockpit()
        raw = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="thread-1", place="/work/orchard", pid=7)
        agent = {"agent": "codex", "tab_id": "w1:t2", "pane_id": "w1:p7", "agent_session": {"value": "thread-1"}}
        with (
            mock.patch.object(opening.herdr, "_ask", side_effect=lambda *words, **_: {"agents": [agent], "tabs": [{"tab_id": "w1:t2", "label": "garden"}]}),
            mock.patch.object(opening.herdr, "focus_pane") as focused,
        ):
            (shown,), _ = privacy.hide(opening.herdr.with_waiting([raw], "codex"))
            self.assertEqual((shown.id, shown.tab), ("", ""))
            told = self._enter(session=shown)
        focused.assert_called_once_with("w1:p7")
        self.assertIn("opened the tab", told)

    def test_a_session_that_runs_in_a_window_of_the_cockpit_stays_there_also_with_a_herdr_pane(self):
        self._cockpit()
        self._enter()
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}):
            self.hosting.show_cockpit()
            self._enter()
        self.assertEqual(self.hosting.shown(), self.hosting.windows()[0].handle)

    def test_no_text_names_a_hidden_codex_session_that_the_start_panel_holds(self):
        self._cockpit()
        raw = Session(Group.IDLE, "codex", "secret-pear", "secret-orchard", "", None, id="secret-1", place="/work/secret-orchard", kind=Kind.WINDOW)
        told = self._enter(session=raw)
        self.assertNotIn("secret", " ".join((told.session.name, told.session.id, told.session.folder, told.session.place, told.why)))
        with mock.patch.object(opening.herdr, "session_places", return_value={"secret-1": ("w1:t2", "w1:p7")}), mock.patch.object(opening.herdr, "focus_pane"):
            self.assertNotIn("secret", self._enter(session=raw))

    def test_a_window_that_ended_gives_way_to_the_herdr_pane(self):
        self._stub("exit 3")
        self._cockpit()
        self._enter()
        wait_until(lambda: self.hosting.windows()[0].ended, "the ended window")
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}), mock.patch.object(opening.herdr, "focus_pane") as focused:
            self._enter()
        focused.assert_called_once_with("w1:p7")

    def test_a_herdr_that_does_not_answer_at_enter_opens_no_second_copy(self):
        self._cockpit()
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}):
            opener = opening.Opener(self.hosting)
            opener.refresh()
        with mock.patch.object(opening.herdr, "session_places", side_effect=SourceError("no answer")), mock.patch.object(opening.herdr, "focus_pane", side_effect=SourceError("no answer")):
            opener.herdr_read_at = None
            opener.refresh()
            told = self._enter(opener)
        self.assertIn("no answer", told.why)
        self.assertEqual(self.hosting.windows(), [])

    def test_a_herdr_that_hangs_holds_a_refresh_only_for_a_moment(self):
        self._cockpit()
        for name in ("session_places", "tab_labels"):
            patched = mock.patch.object(opening.herdr, name, getattr(REAL_HERDR, name))
            patched.start()
            self.addCleanup(patched.stop)
        herdr = self.bin / "herdr"
        herdr.write_text("#!/bin/sh\nexec sleep 30\n")
        herdr.chmod(0o755)
        self.addCleanup(opening.herdr.SILENT_UNTIL.clear)
        opener = opening.Opener(self.hosting)
        with mock.patch.object(opening.herdr, "QUICK_SECONDS", 0.2):
            began = time.monotonic()
            opener.refresh()
            took = time.monotonic() - began
            opener.refresh()
        self.assertLess(took, 2)
        self.assertLess(time.monotonic() - began - took, 0.2)

    def test_places_are_forgotten_when_herdr_stays_silent(self):
        self._cockpit()
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}):
            opener = opening.Opener(self.hosting)
            opener.refresh()
        self.assertEqual(opener.way(plum()).pane, "w1:p7")
        with mock.patch.object(opening.herdr, "session_places", side_effect=SourceError("no answer")):
            opener._read_herdr()
            self.assertEqual(opener.way(plum()).pane, "w1:p7")
            opener.herdr_answered_at -= opening.FORGET_AFTER
            opener._read_herdr()
        self.assertTrue(opener.way(plum()).hosted)

    def test_a_new_pane_counts_even_when_the_tab_names_do_not_arrive(self):
        self._cockpit()
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}):
            opener = opening.Opener(self.hosting)
            opener.refresh()
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p8")}), mock.patch.object(opening.herdr, "tab_labels", side_effect=SourceError("no answer")):
            opener.herdr_answered_at -= opening.FORGET_AFTER
            opener._read_herdr()
        self.assertEqual(opener.way(plum()).pane, "w1:p8")

    def test_only_a_tab_that_is_open_and_belongs_to_one_session_counts_as_known(self):
        self._cockpit()
        opener = opening.Opener(self.hosting)
        self.assertIsNotNone(opener.way(plum()))
        self.assertFalse(opener.has_tab(plum()))
        self._enter(opener)
        self.assertTrue(opener.has_tab(plum()))
        self.assertFalse(opener.has_tab(replace(plum(), group=Group.STOPPED)))
        opener.live_names[("claude", "plum")] = 2
        self.assertFalse(opener.has_tab(plum()))
        opener.live_names.clear()
        self.hosting.close(self.hosting.windows()[0].handle)
        opener.look()
        self.assertFalse(opener.has_tab(plum()))
        with mock.patch.object(opening.herdr, "session_places", return_value={SESSION_ID: ("w1:t2", "w1:p7")}):
            opener.look()
        self.assertTrue(opener.has_tab(plum()))

    def test_a_tab_that_only_has_the_name_of_the_session_does_not_count_as_known(self):
        self._cockpit()
        handle = self.hosting.open("plum", ["sleep", "600"], {}, "claude:name:plum")
        opener = opening.Opener(self.hosting)
        opener.look()
        named = replace(plum(), attach_id="", pid=os.getpid())
        opener.live_names[("claude", "plum")] = 1
        self.assertIsNotNone(opener._window(named))
        self.assertFalse(opener.has_tab(named))
        pane = next(window.pane_pid for window in self.hosting.windows() if window.handle == handle)
        self.assertTrue(opener.has_tab(replace(named, pid=pane)))
        with mock.patch.dict(os.environ, {"HERDR_TAB_ID": "w1:t1"}):
            opener = opening.Opener(None)
            opener.named = {("claude", "plum"): "w1:t2"}
            self.assertIsNotNone(opener._herdr_way(plum()))
            self.assertFalse(opener.has_tab(plum()))

    def test_an_ended_session_has_no_way_and_a_session_in_this_tab_gets_no_second_copy(self):
        ended = Session(Group.STOPPED, "claude", "pear", "orchard", "", None, id="0a1b")
        with (
            mock.patch.dict(os.environ, {"HERDR_TAB_ID": "w1:t1"}),
            mock.patch.object(opening.herdr, "session_places", return_value={"0a1b": ("w1:t2", "w1:p7"), SESSION_ID: ("w1:t1", "")}),
        ):
            opener = opening.Opener()
            self.assertEqual(opener.open(ended, no_aside).why, opening.ENDED_NOW)
            self.assertIsNone(opener.way(plum()))

    def test_a_focus_that_herdr_refuses_says_so(self):
        self._cockpit()
        pear = Session(Group.IDLE, "claude", "pear", "orchard", "", None, id="0a1b", kind=Kind.WINDOW)
        with (
            mock.patch.object(opening.herdr, "session_places", return_value={"0a1b": ("w1:t2", "w1:p7")}),
            mock.patch.object(opening.herdr, "focus_pane", side_effect=SourceError("no such pane")),
        ):
            told = self._enter(session=pear)
        self.assertIn("no such pane", told.why)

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
        self.assertIn(("Enter", "full screen"), team.keys(view))
        self.assertIn("[Enter] open", text)
        for key in ("F12", "Alt+H"):
            self.assertNotIn(key, text.splitlines()[-1])

    def test_outside_host_mode_enter_runs_the_attach_command_in_this_window_as_before(self):
        view = cockpit.View()
        opener = opening.Opener()
        view.way_of = opener.way
        with mock.patch.object(opening.herdr, "inside", return_value=False):
            shown(view, [one("fig", attach_id=ATTACH_ID)])
            ran: list[tuple[str, ...]] = []
            told = opener.open(one("fig", attach_id=ATTACH_ID), lambda command: ran.append(command) or 0)
            self.assertIn(("Enter", "go to it"), team.keys(view))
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
