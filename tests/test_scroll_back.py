import sys
import time

from steer_it import engine
from tests.test_engine import wait_until
from tests.test_host_tabs import PROBE, Tabs

LAST = "line 200."
LONG = 'i=1; while [ $i -le 200 ]; do echo "line $i."; i=$((i+1)); done; '
READS = LONG + 'exec cat -v > "$1/$0"'
FULL_SCREEN = "import sys, time; sys.stdout.write(chr(27) + '[?1049h' + 'WHOLE SCREEN'); sys.stdout.flush(); time.sleep(600)"
SETS = LONG + "printf '\\033]52;c;c2VjcmV0\\007'; exec sleep 600"
UP, DOWN = 64, 65
HOME, END = chr(27) + "[H", chr(27) + "[F"


class Scrolling(Tabs):
    def setUp(self):
        super().setUp()
        self._cockpit()

    def _long(self, name: str = "alpha", program: str = READS) -> engine.Handle:
        return self._hosted(name, program)

    def _shown(self, handle: engine.Handle, text: str = LAST) -> engine.Handle:
        if not self._engine("list-clients"):
            self._attach_client()
            self._outer("set", "-s", "set-clipboard", "on")
        self.hosting.show(handle)
        wait_until(lambda: self.hosting.shown() == handle and text in self._screen(), "the tab to show")
        self._released()
        return handle

    def _screen(self) -> str:
        return self._outer("capture-pane", "-p", "-t", "outer").stdout

    def _sent(self, text: str) -> None:
        self.assertEqual(self._outer("send-keys", "-t", "outer", "-l", text).returncode, 0)

    def _wheel(self, way: int, times: int = 1, row: int = 5) -> None:
        self._sent(f"\x1b[<{way};10;{row}M" * times)

    def _drag(self, row: int, columns: int) -> None:
        self._sent(f"\x1b[<0;1;{row}M\x1b[<32;4;{row}M\x1b[<32;{columns};{row}M")
        time.sleep(0.2)
        self._sent(f"\x1b[<0;{columns};{row}m")

    def _scrolls(self, handle: engine.Handle) -> bool:
        return self._engine("display-message", "-p", "-t", handle, "#{pane_in_mode}") == "1"

    def _back(self, handle: engine.Handle) -> None:
        wait_until(lambda: not self._scrolls(handle) and LAST in self._screen(), "the program to be back")

    def _reads(self, name: str, typed: str) -> None:
        place = self.root / name
        wait_until(lambda: place.exists() and place.read_text().endswith("\n"), f"{name} to read its line")
        self.assertEqual(place.read_text(), typed)

    def _copied(self) -> str:
        return self._outer("show-buffer").stdout

    def _top(self) -> str:
        return self._screen().split("\n")[0].split(" ")[1]

    def test_the_wheel_shows_the_earlier_output_and_goes_back_to_the_program(self):
        alpha = self._shown(self._long())
        self._wheel(UP, 4)
        wait_until(lambda: LAST not in self._screen() and "line 180." in self._screen(), "the earlier output")
        self._wheel(DOWN, 6)
        self._back(alpha)
        self._press("a", "Enter")
        self._reads("alpha", "a\n")

    def test_the_wheel_scrolls_also_while_the_keys_of_the_person_are_held_back(self):
        alpha = self._long()
        self._shown(alpha)
        self.hosting.show_cockpit()
        self.hosting.show(alpha)
        wait_until(lambda: self._engine("list-clients", "-F", "#{client_key_table}") == "same", "the hold of the same key")
        self._wheel(UP, 3)
        wait_until(lambda: LAST not in self._screen() and self._scrolls(alpha), "the earlier output")
        self._wheel(DOWN, 5)
        self._back(alpha)

    def test_f7_goes_back_page_by_page_and_escape_returns_to_the_program(self):
        alpha = self._shown(self._long())
        self._press("F7")
        wait_until(lambda: LAST not in self._screen(), "the first page")
        first = self._screen()
        self._press("F7")
        wait_until(lambda: self._screen() != first and "line 140." in self._screen(), "the second page")
        self._press("Escape")
        self._back(alpha)
        self._press("a", "Enter")
        self._reads("alpha", "a\n")

    def test_a_list_that_is_longer_than_an_ended_tab_scrolls_with_the_wheel_and_with_f7(self):
        alpha = self._shown(self._long(program=LONG + "exit 1"))
        wait_until(lambda: self._engine("display-message", "-p", "-t", alpha, "#{pane_dead}") == "1", "the program to end")
        self._wheel(UP, 4)
        wait_until(lambda: LAST not in self._screen() and "line 180." in self._screen(), "the earlier output")
        self._press("Escape")
        self._back(alpha)
        self._press("F7")
        self._sent(HOME)
        wait_until(lambda: "line 1." in self._screen(), "the first line")
        self._press("Escape")
        self._back(alpha)

    def test_the_keys_in_the_earlier_output_go_to_its_start_and_its_end(self):
        alpha = self._shown(self._long())
        self._press("F7")
        self._sent(HOME)
        wait_until(lambda: "line 1." in self._screen(), "the first line")
        self._press("PageDown")
        wait_until(lambda: "line 1." not in self._screen(), "the next page")
        self._sent(END)
        wait_until(lambda: LAST in self._screen(), "the last line")
        self._press("C-c")
        self._back(alpha)
        self.assertEqual((self.root / "alpha").read_text(), "")

    def test_text_marked_with_the_mouse_goes_to_the_clipboard_of_the_terminal(self):
        alpha = self._shown(self._long())
        self._wheel(UP, 4)
        wait_until(lambda: LAST not in self._screen(), "the earlier output")
        top = self._top()
        self._drag(1, 6)
        wait_until(lambda: self._copied(), "the clipboard")
        self.assertEqual(self._copied(), f"line {top}"[:6])
        wait_until(lambda: "Sent to the clipboard of your terminal" in self._screen(), "the words after the copy")
        self.assertTrue(self._scrolls(alpha))
        self.assertEqual(self._top(), top)

    def test_a_drag_in_the_newest_output_copies_and_the_program_goes_on(self):
        alpha = self._shown(self._long())
        self._drag(1, 6)
        wait_until(lambda: self._copied() == "line 1", "the clipboard")
        self._back(alpha)

    def _pulled(self, start: int, end: int, column: int = 6) -> None:
        self._sent(f"\x1b[<0;1;{start}M")
        for row in range(start, end, 1 if end > start else -1):
            self._sent(f"\x1b[<32;4;{row}M")
        self._sent(f"\x1b[<32;{column};{end}M")
        time.sleep(0.2)
        self._sent(f"\x1b[<0;{column};{end}m")

    def test_a_drag_that_ends_on_the_bar_copies_the_marked_text(self):
        alpha = self._shown(self._long())
        rows = int(self._outer("display-message", "-p", "-t", "outer", "#{pane_height}").stdout)
        for name, step in (("newest output", lambda: None), ("earlier output", lambda: self._wheel(UP, 4))):
            with self.subTest(start=name):
                step()
                wait_until(lambda: (LAST in self._screen()) == (name == "newest output"), "the output")
                top = self._screen().split("\n")[rows - 5]
                self._pulled(rows - 4, rows)
                wait_until(lambda: self._copied(), "the clipboard")
                self.assertTrue(self._copied().startswith(f"{top}\n"), self._copied())
                wait_until(lambda: "Sent to the clipboard of your terminal" in self._screen(), "the words after the copy")
                self._outer("delete-buffer")
        self._press("Escape")
        self._back(alpha)

    def test_a_drag_in_a_docked_session_that_ends_above_it_copies_the_marked_text(self):
        self._shown(self._long())
        alpha = self.hosting.windows()[0].handle
        self.hosting.dock(alpha)
        self._released()
        wait_until(lambda: LAST in self._screen(), "the program")
        shown = self._screen().split("\n")
        top = next(row for row, line in enumerate(shown, 1) if line.startswith("line "))
        for name, end in (("line", top - 1), ("cockpit", 2)):
            with self.subTest(end=name):
                wait_until(lambda: LAST in self._screen(), "the newest output")
                self._pulled(top + 2, end)
                wait_until(lambda: self._copied(), "the clipboard")
                self.assertIn(shown[top], self._copied())
                self._outer("delete-buffer")
                self._press("Escape")

    def test_a_drag_on_the_bar_copies_no_mark_of_the_keys(self):
        self._shown(self._long())
        rows = int(self._outer("display-message", "-p", "-t", "outer", "#{pane_height}").stdout)
        self._press("F7", "Space", "Up")
        self._pulled(rows, rows, 12)
        time.sleep(0.3)
        self.assertEqual(self._copied(), "")

    def test_a_drag_that_marks_nothing_goes_back_to_the_program(self):
        alpha = self._shown(self._long())
        self._sent("\x1b[<0;3;5M\x1b[<32;4;5M\x1b[<32;3;5M")
        time.sleep(0.2)
        self._sent("\x1b[<0;3;5m")
        wait_until(lambda: not self._scrolls(alpha), "the program to be back")
        self._press("a", "Enter")
        self._reads("alpha", "a\n")

    def test_escape_during_a_drag_ends_it_and_the_release_says_nothing(self):
        alpha = self._shown(self._long())
        self._sent("\x1b[<0;3;5M\x1b[<32;4;5M\x1b[<32;8;7M")
        wait_until(lambda: self._scrolls(alpha), "the drag")
        self._press("Escape")
        wait_until(lambda: not self._scrolls(alpha), "the program to be back")
        before = self._screen()
        self._sent("\x1b[<0;8;7m")
        time.sleep(0.3)
        self.assertEqual(self._screen(), before)
        self.assertEqual(self._engine("show-options", "-gqv", "@drag"), "")
        self.assertEqual(self._copied(), "")

    def test_the_wheel_and_f7_leave_a_tab_without_earlier_output_to_its_program(self):
        alpha = self._shown(self._long(program='echo "Sure?"; exec cat -v > "$1/$0"'), "Sure?")
        self._wheel(UP)
        self._press("y", "Enter")
        self._reads("alpha", "y\n")
        self._press("F7")
        wait_until(lambda: "This tab has no earlier output" in self._screen(), "the reason")
        self.assertFalse(self._scrolls(alpha))

    def test_f7_goes_on_when_the_program_fills_the_screen_meanwhile(self):
        alpha = self._shown(self._long(program=LONG + "while [ ! -e \"$1/go\" ]; do sleep 0.1; done; printf '\\033[?1049h'; exec sleep 600"))
        self._press("F7")
        wait_until(lambda: LAST not in self._screen(), "the first page")
        first = self._screen()
        (self.root / "go").touch()
        wait_until(lambda: self._engine("display-message", "-p", "-t", alpha, "#{alternate_on}") == "1", "the program to fill the screen")
        self._press("F7")
        wait_until(lambda: "line 140." in self._screen() and self._screen() != first, "the second page")

    def test_a_docked_session_that_the_person_looks_at_shows_its_newest_output(self):
        self._shown(self._long())
        alpha = self.hosting.windows()[0].handle
        self._press("F7")
        wait_until(lambda: LAST not in self._screen(), "the earlier output")
        self.hosting.dock(alpha, typing=False)
        wait_until(lambda: LAST in self._screen(), "the newest output")

    def test_text_marked_with_keys_goes_to_the_clipboard_of_the_terminal(self):
        alpha = self._shown(self._long())
        self._press("F7")
        self._sent(HOME)
        wait_until(lambda: "line 1." in self._screen(), "the first line")
        self._press("Space", "Down", *["Right"] * 6, "Enter")
        wait_until(lambda: self._copied(), "the clipboard")
        self.assertEqual(self._copied().rstrip("\n"), "line 1.\nline 2.")
        self._back(alpha)

    def test_a_mark_stays_when_the_person_goes_down_to_the_last_line(self):
        alpha = self._shown(self._long())
        for name, step in (("PageDown", lambda: self._press(*["PageDown"] * 4)), ("wheel", lambda: self._wheel(DOWN, 14))):
            with self.subTest(way=name):
                self._press("F7", "Space")
                step()
                wait_until(lambda: LAST in self._screen(), "the last line")
                self._press("Enter")
                wait_until(lambda: LAST in self._copied(), "the clipboard")
                self._back(alpha)
                self._outer("delete-buffer")

    def test_enter_without_a_mark_only_goes_back(self):
        alpha = self._shown(self._long())
        self._press("F7")
        wait_until(lambda: LAST not in self._screen(), "the earlier output")
        self._press("Enter")
        self._back(alpha)
        self.assertEqual(self._copied(), "")
        self.assertEqual((self.root / "alpha").read_text(), "")

    def test_a_program_in_a_tab_cannot_write_to_the_clipboard(self):
        self._shown(self._long("alpha", SETS))
        time.sleep(0.5)
        self.assertEqual(self._copied(), "")

    def test_the_keys_of_the_tabs_work_while_a_tab_shows_earlier_output(self):
        alpha, beta = self._long(), self._long("beta")
        for key, expected in (("F10", beta), ("F9", None), ("F12", None)):
            with self.subTest(key=key):
                self._shown(alpha)
                self._press("F7")
                wait_until(lambda: self._scrolls(alpha), "the earlier output")
                self._press(key)
                wait_until(lambda: self.hosting.shown() == expected, f"{key} to change the tab")

    def test_f6_reaches_the_cockpit_while_a_tab_shows_earlier_output(self):
        heard = self.root / "cockpit-heard"
        cockpit = self._engine("show-options", "-gqv", "@cockpit")
        self._engine("respawn-pane", "-k", "-t", f"{cockpit}.0", "--", sys.executable, "-c", PROBE, str(heard))
        wait_until(heard.exists, "the probe to start")
        alpha = self._shown(self._long())
        self._press("F7", "F6")
        wait_until(lambda: heard.read_bytes() == b"\x1b[17~", "F6 to reach the cockpit")
        self.assertTrue(self._scrolls(alpha))

    def test_a_tab_opened_from_the_cockpit_shows_its_program_and_not_the_earlier_output(self):
        alpha = self._shown(self._long())
        for opened in (self.hosting.show, self.hosting.dock):
            with self.subTest(opened=opened.__name__):
                self._press("F7")
                wait_until(lambda: LAST not in self._screen(), "the earlier output")
                self._press("F12")
                wait_until(lambda: self.hosting.shown() is None, "the cockpit")
                opened(alpha)
                wait_until(lambda: LAST in self._screen(), "the program")
                self._released()

    def test_a_docked_session_scrolls_with_the_wheel_and_with_f7(self):
        self._shown(self._long())
        alpha = self.hosting.windows()[0].handle
        self.hosting.dock(alpha)
        self._released()
        for name, step in (("wheel", lambda: self._wheel(UP, 2, 25)), ("F7", lambda: self._press("F7"))):
            with self.subTest(way=name):
                wait_until(lambda: LAST in self._screen(), "the program")
                step()
                wait_until(lambda: LAST not in self._screen(), "the earlier output")
                self._press("Escape")
        wait_until(lambda: LAST in self._screen(), "the program")

    def test_f7_and_the_wheel_open_nothing_in_the_cockpit(self):
        self._attach_client()
        cockpit = self._engine("show-options", "-gqv", "@cockpit")
        self._press("F7")
        self._wheel(UP, 3)
        self._drag(1, 5)
        time.sleep(0.3)
        self.assertFalse(self._scrolls(engine.Handle(cockpit)))

    def test_a_program_that_fills_the_screen_keeps_it_and_f7_says_why(self):
        whole = self.hosting.open("whole", [sys.executable, "-c", FULL_SCREEN], {})
        self._shown(whole, "WHOLE SCREEN")
        self._wheel(UP, 3)
        self._press("F7")
        wait_until(lambda: "shows its earlier output itself. To copy, hold Shift and drag" in self._screen(), "the reason")
        self.assertFalse(self._scrolls(whole))

    def test_a_drag_reaches_a_program_that_asked_for_the_mouse(self):
        heard = self.root / "heard"
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE.replace("?1000h", "?1002h"), str(heard)], {})
        self._shown(probe, "")
        wait_until(heard.exists, "the probe to start")
        self._drag(3, 9)
        wait_until(lambda: b"\x1b[<0;9;3m" in heard.read_bytes(), "the release to reach the probe")
        self.assertIn(b"\x1b[<32;9;3M", heard.read_bytes())
        self.assertFalse(self._scrolls(probe))

    def test_the_bar_names_the_keys_of_the_earlier_output(self):
        alpha = self._shown(self._long())
        self.assertNotIn("Esc: back", self._bar_text())
        self._press("F7")
        wait_until(lambda: "Space: mark  Enter: copy  Esc: back" in self._bar_text(), "the keys")
        self._press("Escape")
        self._back(alpha)
        wait_until(lambda: "F9 F10: tabs  F12: cockpit" in self._bar_text(), "the keys of the tabs")

    def test_a_wide_bar_names_f7_in_a_tab_and_not_in_the_cockpit(self):
        self._shown(self._long())
        self.assertNotIn("F7", self._bar_text())
        self._outer("resize-window", "-t", "outer", "-x", "120", "-y", "30")
        wait_until(lambda: "F12: cockpit  F7: scroll back" in self._bar_text(), "the key in the wide bar")
        self.hosting.show_cockpit()
        wait_until(lambda: "F12: cockpit" in self._bar_text() and "F7" not in self._bar_text(), "the bar of the cockpit")
