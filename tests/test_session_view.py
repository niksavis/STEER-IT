import os
import re
import subprocess
import time
import unittest
from collections.abc import Callable
from unittest import mock

from steer_it import cells, cockpit, engine, live, opening, openings, scene, team, watch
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


def opened_screen(view, sessions, look, columns=100, rows=40, fill=None, opened=True, hosted=True):
    view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [], None)
    view.way_of = lambda session: opening.Way("a tab", "press F12", hosted=hosted)
    chosen = view.selected()
    below = openings.screen_of(chosen, hosted, lambda width, room: look(chosen.session, width, room)) if opened and chosen else None
    return scene.draw(view, [], NOW, columns, rows, cockpit.key_lines(team.keys(view, below is not None), columns, 1), fill, "", below)


def title_of(screen, name="fig"):
    return next(place for place, line in enumerate(screen.lines) if re.match(rf"[╶─]─ (?:SCREEN OF \d+  )?{name} ", line.text))


def inside(line):
    return line.text.strip("│").rstrip()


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
    def test_the_chosen_session_opens_its_screen_below_the_lanes(self):
        asked = []

        def look(session, columns, rows):
            asked.append((session.name, columns, rows))
            return ["\x1b[31mhello\x1b[39m" + RESET, "world" + RESET]

        screen = opened_screen(cockpit.View(), [one("fig")], look)
        texts = [line.text for line in screen.lines]
        title = title_of(screen)
        self.assertIn("you only read here", texts[title])
        self.assertIn("[Tab] write to it  [Esc] front page", texts[title])
        self.assertTrue(any("fig" in text for text in texts[1:title]))
        self.assertEqual([text.rstrip() for text in texts[title + 1 : title + 4]], ["hello", "world", ""])
        self.assertEqual(asked, [("fig", 101, 38 - title)])
        self.assertGreaterEqual(38 - title, 30)
        self.assertEqual(len(texts), 40)
        self.assertTrue(all(cells.width_of(text) <= 100 for text in texts))
        painted = cockpit.painted(screen.lines[title + 1], 100)
        self.assertIn("31mhello", painted)
        self.assertEqual(cells.width_of(cells.plain(painted)), 100)

    def test_without_colour_the_lanes_and_the_screen_have_no_escape(self):
        screen = opened_screen(cockpit.View(), [one("fig")], lambda session, columns, rows: ["\x1b[31mhello\x1b[39m" + RESET, "world"])
        painted = [cockpit.painted(line, 100, False) for line in screen.lines]
        self.assertIn("hello", "".join(painted))
        for line in painted:
            self.assertIsNone(ANY_ESCAPE.search(line))

    def test_a_screen_that_cannot_be_read_says_so_and_names_the_way_to_the_session(self):
        sessions = [one("fig"), one("kiwi")]
        closed = opened_screen(cockpit.View(), sessions, None, opened=False)
        screen = opened_screen(cockpit.View(), sessions, lambda session, columns, rows: None, hosted=False)
        title = title_of(screen)
        text = "\n".join(line.text for line in screen.lines[title:])
        self.assertRegex(screen.lines[-1].text, r"\[Esc\] front page.*\[Enter\] go to it")
        self.assertNotIn("[Tab]", text)
        self.assertIn("cannot read this screen from here", text)
        for name in ("fig", "kiwi"):
            for place, lines in (("closed", closed.lines), ("open", screen.lines[:title])):
                with self.subTest(name=name, place=place):
                    self.assertTrue(any(name in line.text for line in lines))

    def test_a_live_line_that_does_not_fit_ends_with_a_mark(self):
        for text, cut in (("x" * 200, True), ("水" * 100, True), ("short", False)):
            with self.subTest(text=text[:5]):
                screen = opened_screen(cockpit.View(), [one("fig")], lambda session, columns, rows, text=text: [text])
                line = inside(screen.lines[title_of(screen) + 1])
                self.assertLessEqual(cells.width_of(line), 100)
                self.assertEqual(line.endswith("…"), cut)

    def test_a_small_window_shows_the_last_lines_and_one_without_a_free_line_asks_for_none(self):
        screen = opened_screen(cockpit.View(), [one("fig")], lambda session, columns, rows: [f"line {number}" for number in range(40)], columns=60, rows=10)
        title = title_of(screen)
        self.assertEqual([line.text.rstrip() for line in screen.lines[title + 1 : -1]], [f"line {number}" for number in range(40 - (8 - title), 40)])
        self.assertGreaterEqual(8 - title, 5)
        opened_screen(cockpit.View(), [one("fig")], mock.Mock(side_effect=AssertionError("asked for a screen")), columns=60, rows=3)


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
            screen = opened_screen(view, [one("fig")], opener.screen_of, fill=feed)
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
        wait_until(lambda: self._shows(cockpit_window, "NEW SESSION"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        hosted = wait_until(lambda: self.hosting.shown(), "the started window")
        wait_until(lambda: self._shows(hosted, GREEN_LINE), "the coloured lines in the started window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._wait_long(lambda: self._shows(cockpit_window, "[l] look"), lambda: "the lane of the started session")
        self._press("l")
        self._wait_long(lambda: RED_LINE in self._below(cockpit_window), lambda: f"the screen below the lanes, which shows:\n{self._engine('capture-pane', '-p', '-t', cockpit_window)}")
        self.assertTrue(self._coloured(cockpit_window, RED_LINE, "31"))
        for turn in range(3):
            changed = f"{CHANGED}-{turn}"
            self.assertEqual(self._engine("send-keys", "-t", hosted, "-l", changed), "")
            self._engine("send-keys", "-t", hosted, "Enter")
            started = time.monotonic()
            wait_until(lambda changed=changed: self._coloured(cockpit_window, changed, "35"), "the change in the cockpit")
            self.assertLessEqual(time.monotonic() - started, CHANGE_LIMIT, turn)
        self._press("s")
        wait_until(lambda: self._shows(cockpit_window, "NEW SESSION"), "the start panel")
        time.sleep(2 * watch.CHECK_EVERY)
        self.assertFalse(self._shows(cockpit_window, RED_LINE))
        self._press("Escape")
        wait_until(lambda: RED_LINE in self._below(cockpit_window), "the screen after the start panel closes")
        self._press("Escape")
        wait_until(lambda: not self._shows(cockpit_window, RED_LINE) and self._shows(cockpit_window, "[l] look"), "the lanes alone after Esc")
        self._press("d")
        wait_until(lambda: self._shows(cockpit_window, "[Esc] front page"), "the details")
        self._press("l")
        self._wait_long(lambda: RED_LINE in self._below(cockpit_window), lambda: "the screen over the details")
        self._press("Escape")
        wait_until(lambda: not self._shows(cockpit_window, RED_LINE) and self._shows(cockpit_window, "[Esc] front page"), "the details after the screen closes")
        self._press("Tab")
        wait_until(lambda: "your keys go here" in self._whole(), "the session to take the keys")
        time.sleep(engine.ALL_KEYS_FOR)
        self._press("Escape")
        wait_until(lambda: "^[" in self._whole(), "Esc to reach the session")
        self.assertIn("your keys go here", self._whole())
        self._press("F12")
        wait_until(lambda: self._shows(cockpit_window, "[Esc] front page"), "the details after F12")
        self._press("Escape")
        wait_until(lambda: self._shows(cockpit_window, "[l] look") and not self._shows(cockpit_window, "[Esc]"), "the front page")

    def _attach_client(self) -> None:
        argv = ["env", "-u", "TMUX", "-u", "TMUX_PANE", "TERM=xterm-256color", "tmux", "-S", str(self.hosting.socket), "-f", str(self.hosting.config), "attach-session", "-t", "=steer-it"]
        self.assertEqual(self._outer("new-session", "-d", "-s", "outer", "-x", "160", "-y", "50", "--", *argv).returncode, 0)
        wait_until(lambda: self._engine("list-clients", "-F", "#{client_name}"), "the client to attach")

    def _whole(self) -> str:
        return self._outer("capture-pane", "-p", "-t", "outer").stdout

    def _below(self, handle: engine.Handle) -> list[str]:
        lines = [line.strip("│ ") for line in self._engine("capture-pane", "-p", "-t", handle).split("\n")]
        title = next((place for place, line in enumerate(lines) if re.match(r"╶─ SCREEN OF \d+  (◆ )?Orchestrator  ", line)), len(lines))
        return lines[title + 1 :]

    def _coloured(self, handle: engine.Handle, text: str, colour: str) -> bool:
        for line in self._engine("capture-pane", "-e", "-p", "-t", handle).split("\n"):
            plain, styles = styled(line)
            if plain.strip("│ ") == text and colour in styles[plain.index(text)]:
                return True
        return False

    def _wait_long(self, check, what: str | Callable[[], str]) -> None:
        deadline = time.monotonic() + 60
        while not check():
            self.assertLess(time.monotonic(), deadline, f"waited 60 s for {what() if callable(what) else what}")
            time.sleep(0.2)


if __name__ == "__main__":
    unittest.main()
