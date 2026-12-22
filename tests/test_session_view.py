import os
import re
import subprocess
import time
import unittest
from collections.abc import Callable
from unittest import mock

from steer_it import cells, cockpit, engine, live, opening, team, watch
from tests.test_cockpit import NOW, one
from tests.test_engine import Folder, Hosting, wait_until
from tests.test_host_start import ORCHESTRATOR_PRESSED, Started
from tests.test_host_tabs import styled
from tests.test_no_network import Opened

SGR = re.compile(r"\x1b\[[0-9;:]*m")
ANY_ESCAPE = re.compile(r"\x1b")
RESET = "\x1b[0m"
CHANGE_LIMIT = 1.0
RED_LINE = "RED-LINE-5c1"
GREEN_LINE = "GREEN-LINE-5c1"
CHANGED = "CHANGED-5c1"
PRINTER = f"printf '\\033[31m{RED_LINE}\\033[0m\\n\\033[1;32m{GREEN_LINE}\\033[0m\\n'; while read line; do printf '\\033[35m%s\\033[0m\\n' \"$line\"; done"


def framed(view, sessions, glimpse, columns=100, rows=40, fill=None, opened=True):
    view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [], None)
    view.opened = opened
    view.way_of = lambda session: opening.Way("a tab", "press F12", hosted=True)
    return team.draw(view, [], NOW, columns, rows, cockpit.key_lines(team.keys(view), columns, 1), fill, glimpse)


class Crop(unittest.TestCase):
    def test_a_cut_line_keeps_each_escape_whole_and_ends_with_a_reset(self):
        line = "\x1b[31mab\x1b[1;4:3mcd\x1b[38;2;10;20;30m日本\x1b[39m e"
        whole = SGR.findall(line)
        for columns in range(12):
            with self.subTest(columns=columns):
                cut = cells.crop(line, columns, True)
                self.assertTrue(cut.endswith(RESET))
                self.assertTrue(set(SGR.findall(cut)) <= {*whole, RESET})
                self.assertEqual(SGR.sub("", cut).count("\x1b"), 0)
                self.assertLessEqual(cells.width_of(cells.plain(cut)), columns)
        self.assertEqual(cells.plain(cells.crop(line, 5, True)), "abcd")
        self.assertEqual(cells.plain(cells.crop(line, 6, True)), "abcd日")

    def test_an_escape_that_is_not_a_colour_is_dropped(self):
        line = "a\x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\ \x1b[2Jb\x07c\x0e"
        self.assertEqual(cells.crop(line, 40, True), "alink bc" + RESET)

    def test_without_colour_a_line_has_no_escape(self):
        self.assertEqual(cells.crop("\x1b[31mred\x1b[0m", 10, False), "red")

    def test_the_bottom_rows_that_fit_are_taken_after_the_blank_rows_at_the_end(self):
        lines = ["one", "two", "\x1b[31mthree\x1b[39m", "", "\x1b[0m  "]
        self.assertEqual([cells.plain(line) for line in cells.bottom(lines, 10, 2, True)], ["two", "three"])
        self.assertEqual(cells.bottom(lines, 10, 0, True), [])


class Capture(Folder):
    def _engine(self, said: str):
        calls = []

        def run(argv, env, **_options):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, said, "")

        return engine.TmuxEngine(engine.folder(), run=run), calls

    def test_capture_reads_the_window_through_the_own_socket_with_colours(self):
        hosting, calls = self._engine("\x1b[31mred\x1b[39m\nplain\n")
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            lines = hosting.capture(engine.Handle("@4"), 20, 5)
        self.assertEqual(calls, [["tmux", "-S", str(hosting.socket), "-f", str(hosting.config), "capture-pane", "-p", "-e", "-t", "@4"]])
        self.assertEqual(lines, ["\x1b[31mred\x1b[39m" + RESET, "plain" + RESET])

    def test_no_color_gives_no_escape(self):
        hosting, calls = self._engine("\x1b[31mred\x1b[39m\nplain\n")
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            lines = hosting.capture(engine.Handle("@4"), 20, 5)
        self.assertNotIn("-e", calls[0])
        self.assertEqual(lines, ["red", "plain"])

    def test_a_handle_that_is_not_a_window_id_is_refused_before_tmux_runs(self):
        hosting, calls = self._engine("")
        for handle in ("@4;kill-server", "%1", "=steer-it", "@", "4"):
            with self.subTest(handle=handle), self.assertRaises(engine.EngineError):
                hosting.capture(engine.Handle(handle), 20, 5)
        self.assertEqual(calls, [])


class Frame(unittest.TestCase):
    def test_a_hosted_selection_fills_the_middle_with_its_framed_screen_below_the_detail(self):
        asked = []

        def glimpse(session, columns, rows):
            asked.append((session.name, columns, rows))
            return ["\x1b[31mhello\x1b[39m" + RESET, "world" + RESET]

        view = cockpit.View()
        screen = framed(view, [one("fig")], glimpse)
        texts = [line.text for line in screen.lines]
        self.assertIn("┬─ fig · Claude Code · live screen ─", texts[1])
        edge = texts[1].index("┬")
        self.assertEqual([text[edge:] for text in texts[2:4]], [f"│ {word}{' ' * (100 - edge - 8)}│" for word in ("hello", "world")])
        self.assertEqual(asked, [("fig", 100 - edge - 1, 36)])
        self.assertTrue(all(cells.width_of(text) == 100 for text in texts[1:39]))
        self.assertTrue(screen.framed)
        painted = cockpit.painted(screen.lines[2], 100)
        self.assertIn("31mhello", painted)
        self.assertEqual(cells.width_of(cells.plain(painted)), 100)

    def test_without_colour_the_frame_and_its_screen_have_no_escape(self):
        screen = framed(cockpit.View(), [one("fig")], lambda session, columns, rows: ["hello", "world"])
        for line in screen.lines:
            self.assertIsNone(ANY_ESCAPE.search(cockpit.painted(line, 100, False)))

    def test_a_selection_that_is_not_hosted_keeps_the_middle_as_it_was(self):
        before = framed(cockpit.View(), [one("fig")], None)
        after = framed(cockpit.View(), [one("fig")], lambda session, columns, rows: None)
        self.assertEqual(after.lines, before.lines)
        self.assertFalse(after.framed)

    def test_a_live_line_that_does_not_fit_ends_with_a_mark(self):
        for text, cut in (("x" * 200, True), ("水" * 100, True), ("short", False)):
            with self.subTest(text=text[:5]):
                screen = framed(cockpit.View(), [one("fig")], lambda session, columns, rows, text=text: [cells.cropped(text, columns)] if hasattr(cells, "cropped") else [text])
                self.assertEqual("…│" in screen.lines[2].text or "… │" in screen.lines[2].text, cut)
                self.assertEqual(cells.width_of(screen.lines[2].text), 100)

    def test_a_window_too_small_for_a_live_screen_asks_for_none(self):
        framed(cockpit.View(), [one("fig")], mock.Mock(side_effect=AssertionError("asked for a screen")), columns=60, rows=10)


class Lookup(unittest.TestCase):
    def test_the_opener_captures_only_the_window_of_a_hosted_session_and_never_fails(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = [engine.Window(engine.Handle("@7"), "fig", False, None, None, "claude:id-fig")]
        hosting.capture.return_value = ["seen"]
        opener = opening.Opener(hosting)
        opener.refresh()
        self.assertEqual(opener.screen_of(one("fig"), 30, 4), ["seen"])
        hosting.capture.assert_called_once_with(engine.Handle("@7"), 30, 4)
        hosting.capture.reset_mock()
        self.assertIsNone(opener.screen_of(one("kiwi"), 30, 4))
        hosting.capture.assert_not_called()
        hosting.capture.side_effect = engine.EngineError("gone")
        self.assertIsNone(opener.screen_of(one("fig"), 30, 4))

    def test_without_the_engine_the_opener_has_no_screen(self):
        self.assertIsNone(opening.Opener().screen_of(one("fig"), 30, 4))


class Real(Hosting):
    def test_a_capture_of_a_hosted_window_keeps_its_colours_and_opens_no_file(self):
        self._cockpit()
        hosted = self.hosting.open("fig", ["sh", "-c", f"{PRINTER}"], {}, "claude:id-fig")
        wait_until(lambda: GREEN_LINE in self._engine("capture-pane", "-p", "-t", hosted), "the coloured lines")
        opener = opening.Opener(self.hosting)
        opener.refresh()
        view = cockpit.View()
        feed = live.Feed(NOW)
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}), Opened.recorded() as opened:
            screen = framed(view, [one("fig")], opener.screen_of, fill=feed)
            painted = [cockpit.painted(line, 100) for line in screen.lines]
        self.assertEqual(opened, [])
        red = next(line for line in painted if RED_LINE in line)
        plain, styles = styled(red)
        self.assertIn("31", styles[plain.index(RED_LINE)])
        green = next(line for line in painted if GREEN_LINE in line)
        plain, styles = styled(green)
        self.assertTrue({"1", "32"} <= styles[plain.index(GREEN_LINE)])
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            lines = self.hosting.capture(hosted, 40, 10)
        self.assertEqual([line for line in lines if line], [RED_LINE, GREEN_LINE])

    def test_the_audit_hook_sees_a_file_that_is_opened(self):
        with Opened.recorded() as opened, open(os.devnull, "rb"):
            pass
        self.assertEqual(opened, [os.devnull])


class Cockpit(Started):
    def test_the_cockpit_shows_the_screen_of_the_selected_hosted_session_within_one_second_of_a_change(self):
        coloured = mock.patch.dict(os.environ, {"NO_COLOR": ""})
        coloured.start()
        self.addCleanup(coloured.stop)
        self._steer(f'claude --bg --name="$2"; {PRINTER}')
        cockpit_window = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit_window, "[s] new session"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit_window, "New session"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        hosted = wait_until(lambda: self.hosting.shown(), "the started window")
        wait_until(lambda: self._shows(hosted, GREEN_LINE), "the coloured lines in the started window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._press("l")
        self._wait_long(lambda: self._shows(cockpit_window, f"│ {RED_LINE}"), lambda: f"the framed screen in the cockpit, which shows:\n{self._engine('capture-pane', '-p', '-t', cockpit_window)}")
        self.assertTrue(self._shows(cockpit_window, " Orchestrator · "))
        self.assertTrue(self._coloured(cockpit_window, RED_LINE, "31"))
        for turn in range(3):
            changed = f"{CHANGED}-{turn}"
            self.assertEqual(self._engine("send-keys", "-t", hosted, "-l", changed), "")
            self._engine("send-keys", "-t", hosted, "Enter")
            started = time.monotonic()
            wait_until(lambda changed=changed: self._coloured(cockpit_window, changed, "35"), "the change in the cockpit")
            self.assertLessEqual(time.monotonic() - started, CHANGE_LIMIT, turn)
        self._press("s")
        wait_until(lambda: self._shows(cockpit_window, "New session"), "the start panel")
        time.sleep(2 * watch.CHECK_EVERY)
        self.assertFalse(self._shows(cockpit_window, "· live screen"))
        self._press("Escape")
        wait_until(lambda: self._shows(cockpit_window, "· live screen"), "the framed screen after the start panel closes")

    def _attach_client(self) -> None:
        argv = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "-f", str(self.hosting.config), "attach-session", "-t", "=steer-it"]
        self.assertEqual(self._outer("new-session", "-d", "-s", "outer", "-x", "160", "-y", "50", "--", *argv).returncode, 0)
        wait_until(lambda: self._engine("list-clients", "-F", "#{client_name}"), "the client to attach")

    def _coloured(self, handle: engine.Handle, text: str, colour: str) -> bool:
        for line in self._engine("capture-pane", "-e", "-p", "-t", handle).split("\n"):
            plain, styles = styled(line)
            if f"│ {text}" in plain and colour in styles[plain.index(f"│ {text}") + 2]:
                return True
        return False

    def _wait_long(self, check, what: str | Callable[[], str]) -> None:
        deadline = time.monotonic() + 60
        while not check():
            self.assertLess(time.monotonic(), deadline, f"waited 60 s for {what() if callable(what) else what}")
            time.sleep(0.2)


if __name__ == "__main__":
    unittest.main()
