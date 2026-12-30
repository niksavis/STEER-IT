import json
import os
import pty
import re
import select
import shlex
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, engine, opening, state, team, watch
from steer_it.session import Group, Session
from tests.test_cockpit import NOW, one, shown
from tests.test_engine import LIMIT, Hosting, wait_until
from tests.test_host_start import ORCHESTRATOR_PRESSED, SESSION_ID, STATE_LIMIT, Started

BAR_LIMIT = 1.0
COCKPIT_TICK = watch.CHECK_EVERY
SGR = re.compile(r"\x1b\[([0-9;]*)m")
BAR = "48;5;238"
SHOWN = {"1", "38;5;235", "48;5;252"}
WAITING = "38;5;209"
CODE = re.compile(r"[34]8;5;\d+|\d+")
ENDS = {"22": {"1", "2"}, "24": {"4"}, "27": {"7"}, "39": {str(code) for code in range(30, 39)}, "49": {str(code) for code in range(40, 49)}}
PROBE = "import os, sys, tty; out = open(sys.argv[1], 'ab', buffering=0); sys.stdout.write('\x1b[?1000h\x1b[?1006h'); sys.stdout.flush(); tty.setraw(0)\nwhile (read := os.read(0, 100)): out.write(read)"


def styled(line: str) -> tuple[str, list[frozenset[str]]]:
    plain: list[str] = []
    styles: list[frozenset[str]] = []
    active: set[str] = set()
    place = 0
    for found in SGR.finditer(line):
        for letter in line[place : found.start()]:
            plain.append(letter)
            styles.append(frozenset(active))
        for code in CODE.findall(found[1]) or ["0"]:
            if code == "0":
                active.clear()
            elif code in ENDS:
                active -= {one for one in active if one.partition(";")[0] in ENDS[code]}
            else:
                active -= {one for one in active if ";" in code and one.partition(";")[0] == code.partition(";")[0]}
                active.add(code)
        place = found.end()
    for letter in line[place:]:
        plain.append(letter)
        styles.append(frozenset(active))
    return "".join(plain), styles


def filled(style: frozenset[str] | None) -> bool:
    return any(code == "7" or code.startswith("48;") or code in ENDS["49"] for code in style or ())


def wait_within(limit: float, check, what: str):
    deadline = time.monotonic() + limit
    while True:
        if found := check():
            return found
        if time.monotonic() >= deadline:
            raise AssertionError(f"waited {limit} s for {what}")
        time.sleep(0.02)


class Tabs(Hosting):
    def _bar(self) -> str:
        return self._outer("capture-pane", "-e", "-p", "-t", "outer").stdout.split("\n")[29]

    def _style(self, text: str) -> frozenset[str] | None:
        plain, styles = styled(self._bar())
        place = plain.find(text)
        return styles[place] if place >= 0 else None

    def _bar_text(self) -> str:
        return styled(self._bar())[0]

    def _tabs(self) -> list[engine.Handle]:
        made = [self._hosted(name, f'cat -v > "$1/{name}"') for name in ("alpha", "beta")]
        self._attach_client()
        wait_until(lambda: " beta " in self._bar_text(), "the bar")
        return made

    def _click(self, text: str) -> None:
        column = self._bar_text().index(text) + len(text) // 2 + 1
        self.assertEqual(self._outer("send-keys", "-t", "outer", "-l", f"\x1b[<0;{column};30M\x1b[<0;{column};30m").returncode, 0)


class Keys(Tabs):
    def test_f10_and_f9_walk_the_tabs_from_the_cockpit_and_wrap_and_never_reach_the_program(self):
        self._cockpit()
        alpha, beta = self._tabs()
        for key, expected in (("F10", alpha), ("F10", beta), ("F10", None), ("F9", beta), ("F9", alpha), ("F9", None), ("F9", beta)):
            self._press(key)
            wait_until(lambda: self.hosting.shown() == expected or (expected is None and self.hosting.shown() is None), f"{key} to show {expected or 'the cockpit'}")
        self._press("b", "Enter")
        self.hosting.show(alpha)
        self._released()
        self._press("a", "Enter")
        for name, typed in (("alpha", "a\n"), ("beta", "b\n")):
            place = self.root / name
            wait_until(lambda: place.exists() and place.read_text().endswith("\n"), f"{name} to read its line")
            self.assertEqual(place.read_text(), typed)

    def test_f10_with_only_the_cockpit_stays_and_says_nothing(self):
        self._cockpit()
        self._attach_client()
        wait_until(lambda: "STEER-IT" in self._bar_text(), "the bar")
        self._press("F10")
        self._press("F9")
        time.sleep(0.5)
        self.assertIsNone(self.hosting.shown())
        self.assertNotIn("no next window", self._outer("capture-pane", "-p", "-t", "outer").stdout.lower())
        self.assertNotIn("no previous window", self._outer("capture-pane", "-p", "-t", "outer").stdout.lower())


class Bar(Tabs):
    def _grounds(self) -> list[set[str]]:
        _, styles = styled(self._outer("capture-pane", "-e", "-N", "-p", "-t", "outer").stdout.split("\n")[29])
        return [{code for code in style if filled(frozenset({code}))} for style in styles]

    def test_the_whole_width_has_one_background_in_the_cockpit_and_in_a_session_and_the_keys_are_not_dim(self):
        self._cockpit()
        alpha, _ = self._tabs()
        for show, name in ((self.hosting.show_cockpit, " STEER-IT! "), (lambda: self.hosting.show(alpha), " alpha ")):
            with self.subTest(shown=name):
                show()
                wait_within(BAR_LIMIT, lambda: SHOWN <= (self._style(name) or set()), "the bar to mark the shown tab")
                at, grounds = self._bar_text().index(name), self._grounds()
                self.assertEqual(len(grounds), 100)
                self.assertEqual(grounds[at : at + len(name)], [{"48;5;252"}] * len(name))
                self.assertEqual(grounds[:at] + grounds[at + len(name) :], [{BAR}] * (100 - len(name)))
                self.assertNotIn("2", self._style("F12: cockpit") or {"2"})

    def test_no_style_of_a_tab_holds_a_condition_since_tmux_3_2_draws_such_a_style_as_nothing(self):
        self._cockpit()
        for name in ("window-status-style", "window-status-current-style", "window-status-bell-style"):
            with self.subTest(style=name):
                self.assertNotIn("#{", self._engine("show-options", "-gv", name))

    def test_a_message_stands_on_the_same_background_over_the_whole_width(self):
        self._cockpit()
        self._tabs()
        self._engine("display-message", "-d", "5000", "-c", self._engine("list-clients", "-F", "#{client_name}"), "a word for you")
        wait_within(BAR_LIMIT, lambda: "a word for you" in self._bar_text(), "the message")
        self.assertEqual(self._grounds(), [{BAR}] * 100)

    def test_without_colours_the_bar_is_reversed_and_the_open_tab_and_a_waiting_one_still_differ(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self._cockpit()
            _, beta = self._tabs()
            self.hosting.mark_waiting(beta, True)
            wait_within(BAR_LIMIT, lambda: " ! beta " in self._bar_text(), "beta to be marked as waiting")
        found = {name: self._style(name) for name in (" STEER-IT! ", " alpha ", " ! beta ", "F12: cockpit")}
        self.assertEqual(found, {" STEER-IT! ": {"1"}, " alpha ": {"7"}, " ! beta ": {"1", "7"}, "F12: cockpit": {"7"}})
        self.assertEqual(self._grounds().count({"7"}), 100 - len(" STEER-IT! "))

    def test_a_terminal_with_few_colours_gets_the_reversed_bar_beside_one_with_all_colours(self):
        self._cockpit()
        self._tabs()
        near, far = pty.openpty()
        self.addCleanup(os.close, near)
        said = bytearray()
        environment = {name: value for name, value in os.environ.items() if name not in ("TMUX", "TMUX_PANE", "COLORTERM")} | {"TERM": "vt100"}
        client = subprocess.Popen(["tmux", "-S", str(self.hosting.socket), "attach-session", "-t", "=steer-it"], stdin=far, stdout=far, stderr=far, env=environment, start_new_session=True)
        os.close(far)
        self.addCleanup(client.wait)
        self.addCleanup(client.terminate)

        def shows() -> bool:
            if select.select([near], [], [], 0.05)[0]:
                said.extend(os.read(near, 65536))
            return re.search(rb"\x1b\[7m[^\x1b]*alpha", said) is not None

        wait_until(shows, "the reversed bar in the second terminal")
        self.assertNotIn(b"48;5;", said)
        self.assertIn(BAR, self._style(" alpha ") or set())

    def test_the_bar_lists_the_cockpit_first_and_every_session_in_order_and_marks_the_shown_one(self):
        self._cockpit()
        alpha, _ = self._tabs()
        text = self._bar_text()
        self.assertLess(text.index("STEER-IT"), text.index(" alpha "))
        self.assertLess(text.index(" alpha "), text.index(" beta "))
        self.assertTrue(SHOWN <= (self._style("STEER-IT") or set()))
        self.hosting.show(alpha)
        wait_within(BAR_LIMIT, lambda: SHOWN <= (self._style(" alpha ") or set()), "the bar to mark alpha")
        self.assertFalse(SHOWN & (self._style("STEER-IT") or set()))
        self.assertFalse(SHOWN & (self._style(" beta ") or set()))

    def test_a_waiting_session_shows_its_mark_and_colour_and_both_go_when_it_no_longer_waits(self):
        self._cockpit()
        _, beta = self._tabs()
        self.hosting.mark_waiting(beta, True)
        wait_within(BAR_LIMIT, lambda: WAITING in (self._style(" beta ") or set()) and " ! beta " in self._bar_text(), "beta to be marked as waiting")
        self.assertIn(BAR, self._style(" beta ") or set())
        self.assertNotIn("! alpha", self._bar_text())
        self.assertNotIn(WAITING, self._style(" alpha ") or set())
        self.hosting.mark_waiting(beta, False)
        wait_within(BAR_LIMIT, lambda: (style := self._style(" beta ")) is not None and WAITING not in style and "!" not in self._bar_text().replace("STEER-IT!", ""), "beta to lose its mark")

    def test_a_cockpit_that_starts_again_clears_a_waiting_mark_that_no_session_needs(self):
        self._cockpit()
        _, beta = self._tabs()
        self.hosting.mark_waiting(beta, True)
        wait_within(BAR_LIMIT, lambda: WAITING in (self._style(" beta ") or set()), "beta to be marked as waiting")
        opening.Opener(engine.TmuxEngine(engine.folder())).mark([])
        wait_within(BAR_LIMIT, lambda: (style := self._style(" beta ")) is not None and WAITING not in style, "the new cockpit to clear the mark")

    def test_the_shown_tab_is_marked_as_shown_also_when_its_session_waits(self):
        self._cockpit()
        _, beta = self._tabs()
        self.hosting.mark_waiting(beta, True)
        self.hosting.show(beta)
        wait_within(BAR_LIMIT, lambda: SHOWN <= (self._style(" beta ") or set()), "the bar to mark beta as shown")
        self.assertIn(" ! beta ", self._bar_text())
        self.assertNotIn(WAITING, self._style(" beta ") or set())
        self.hosting.show_cockpit()
        wait_within(BAR_LIMIT, lambda: WAITING in (self._style(" beta ") or set()), "beta to be marked as waiting again when another tab is shown")

    def test_a_tab_that_rings_the_bell_is_underlined_and_keeps_its_colour_on_the_bar(self):
        self._cockpit()
        self._tabs()
        ring = self._hosted("ring", f'until [ -e "{self.root}/now" ]; do sleep 0.05; done; printf "\\a"; exec sleep 600')
        self.hosting.mark_waiting(ring, True)
        wait_within(BAR_LIMIT, lambda: WAITING in (self._style(" ring ") or set()), "ring to be marked as waiting")
        self.assertNotIn("4", self._style(" ring ") or set())
        (self.root / "now").touch()
        wait_within(BAR_LIMIT, lambda: "4" in (self._style(" ring ") or set()), "the bell to underline the tab")
        self.assertIn(WAITING, self._style(" ring ") or set())
        self.assertIn(BAR, self._style(" ring ") or set())

    def test_the_bar_changes_within_one_second_when_a_session_starts_or_ends(self):
        self._cockpit()
        alpha, _ = self._tabs()
        gamma = self._hosted("gamma", "exec sleep 600")
        wait_within(BAR_LIMIT, lambda: " gamma " in self._bar_text(), "the bar to show gamma")
        self.hosting.close(alpha)
        wait_within(BAR_LIMIT, lambda: " beta " in self._bar_text() and " gamma " in self._bar_text() and "alpha" not in self._bar_text(), "the bar to drop alpha")
        self.hosting.close(gamma)
        wait_within(BAR_LIMIT, lambda: "gamma" not in self._bar_text(), "the bar to drop gamma")

    def test_a_name_in_the_bar_is_shown_as_written(self):
        self._cockpit()
        self.hosting.open("a#[bg=blue]b#{window_id}", ["sleep", "600"], {})
        self._attach_client()
        wait_until(lambda: " a#[bg=blue]b#{window_id} " in self._bar_text(), "the name as written")
        self.assertNotIn("44", self._style(" a#") or set())


class Mouse(Tabs):
    def test_a_click_on_a_tab_shows_its_session_and_a_quick_second_click_on_the_cockpit_tab_shows_the_cockpit(self):
        self._cockpit()
        _, beta = self._tabs()
        self._click(" beta ")
        wait_until(lambda: self.hosting.shown() == beta, "the click to show beta")
        self._click("STEER-IT")
        wait_until(lambda: self.hosting.shown() is None, "the click to show the cockpit")
        self.assertEqual(self._engine("display-message", "-p", "#{pane_in_mode}"), "0")

    def test_the_wheel_reaches_a_program_that_asked_for_the_mouse_and_no_copy_mode_opens(self):
        self._cockpit()
        heard = self.root / "heard"
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE, str(heard)], {})
        self._attach_client()
        self.hosting.show(probe)
        wait_until(lambda: heard.exists(), "the probe to start")
        time.sleep(engine.ALL_KEYS_FOR + 0.2)
        self.assertEqual(self._outer("send-keys", "-t", "outer", "-l", "\x1b[<64;10;5M\x1b[<65;10;5M").returncode, 0)
        wait_until(lambda: b"\x1b[<65;" in heard.read_bytes(), "the wheel to reach the probe")
        self.assertIn(b"\x1b[<64;", heard.read_bytes())
        self.assertEqual(self._engine("display-message", "-p", "-t", probe, "#{pane_in_mode}"), "0")


    def test_a_held_or_doubled_key_never_reaches_a_session_that_just_opened(self):
        self._cockpit()
        heard = self.root / "heard"
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE, str(heard)], {})
        self._attach_client()
        wait_until(lambda: heard.exists(), "the probe to start")
        for opened, key in ((self.hosting.show, "Enter"), (self.hosting.show, "1"), (self.hosting.dock, "Tab"), (self.hosting.dock, "Enter")):
            with self.subTest(opened=opened.__name__, key=key):
                heard.write_bytes(b"")
                opened(probe)
                self._press("x", key, key)
                for _ in range(12):
                    time.sleep(0.1)
                    self._press(key)
                time.sleep(0.3)
                self.assertEqual(heard.read_bytes(), b"")
                time.sleep(engine.RELEASED_AFTER * 2)
                self._press("Enter")
                wait_until(lambda: heard.read_bytes() == b"\r", "a new Enter to reach the session")
                self._press("1")
                wait_until(lambda: heard.read_bytes() == b"\r1", "the next key to reach the session")

    def test_the_keypad_and_enter_with_a_modifier_are_held_like_the_plain_keys(self):
        probe, heard = self._opened_probe()
        for name, sent in (("keypad 1", "\x1bOq"), ("Alt+Enter", "\x1b\r"), ("Shift+Enter", "\x1b[13;2u"), ("Ctrl+1", "\x1b[49;5u")):
            with self.subTest(key=name):
                self._released()
                heard.write_bytes(b"")
                self.hosting.show(probe)
                for _ in range(8):
                    self._sent(sent)
                    time.sleep(0.1)
                self.assertNotRegex(heard.read_bytes(), rb"[\r1]")

    def test_a_key_that_can_accept_reject_or_move_a_choice_is_dropped_right_after_a_session_opened(self):
        _, heard = self._opened_probe()
        self._press("BTab", "C-c", "Up", "Down", "Left", "Right", "Escape")
        time.sleep(0.1)
        self.assertNotRegex(heard.read_bytes(), rb"\x03|\x1b(?!\[[IO])")
        time.sleep(engine.ALL_KEYS_FOR)
        self._press("Down")
        wait_until(lambda: re.search(rb"\x1b[\[O]B", heard.read_bytes()), "an arrow to reach the session after that")

    def _opened_probe(self) -> tuple[engine.Handle, Path]:
        self._cockpit()
        heard = self.root / "heard"
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE.replace("?1006h", "?1006h\x1b[?2004h\x1b[?1004h"), str(heard)], {})
        self._attach_client()
        wait_until(lambda: heard.exists(), "the probe to start")
        self.hosting.show(probe)
        return probe, heard

    def _sent(self, text: str) -> None:
        self.assertEqual(self._outer("send-keys", "-t", "outer", "-l", text).returncode, 0)

    def test_text_pasted_right_after_a_session_opened_arrives_as_a_paste(self):
        _, heard = self._opened_probe()
        self._sent("\x1b[200~1\r\x1b[201~")
        wait_until(lambda: b"\x1b[201~" in heard.read_bytes(), "the paste")
        self.assertIn(b"\x1b[200~1\r\x1b[201~", heard.read_bytes())

    def test_a_focus_event_or_a_click_on_the_tab_does_not_end_the_hold(self):
        _, heard = self._opened_probe()
        time.sleep(engine.ALL_KEYS_FOR + 0.2)
        self._sent("\x1b[I")
        self._press("Enter")
        self._click(" probe ")
        self._press("Enter")
        self._press("F10", "Enter", "F9", "Enter", "F6", "Enter")
        time.sleep(0.3)
        self.assertNotIn(b"\r", heard.read_bytes())

    def test_a_session_that_only_docks_to_follow_the_selection_never_has_the_keys(self):
        cockpit = self._cockpit()
        first, second = (self._hosted(name, "exec sleep 600") for name in ("first", "second"))
        self._attach_client()
        own = self._engine("display-message", "-p", "-t", f"{cockpit}.0", "#{pane_id}")
        for handle in (first, second, second):
            self.hosting.dock(handle, typing=False)
            self.assertEqual(self._engine("display-message", "-p", "-t", cockpit, "#{pane_id}"), own)
            self.assertEqual(self._engine("list-clients", "-F", "#{client_key_table}"), "root")

    def test_a_tmux_call_that_fails_during_the_hold_does_not_block_the_keys_for_ever(self):
        self._cockpit()
        probe = self._hosted("probe", "exec sleep 600")
        self._attach_client()
        real, failed = self.hosting.tmux, []

        def tmux(*args: str, attached: bool = False):
            if args[0] == "switch-client" and args[-1] in ("same", "root") and args[-1] not in failed:
                failed.append(args[-1])
                raise subprocess.TimeoutExpired(args, engine.WAIT)
            return real(*args, attached=attached)

        with mock.patch.object(self.hosting, "tmux", side_effect=tmux):
            self.hosting.show(probe)
            self._released()
        self.assertEqual(failed, ["same", "root"])

    def test_the_cockpit_takes_enter_when_f12_comes_while_the_hold_of_keys_changes(self):
        at_cockpit, at_session = self.root / "at-cockpit", self.root / "at-session"
        self._cockpit(shlex.join(["exec", sys.executable, "-c", PROBE, str(at_cockpit)]))
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE, str(at_session)], {})
        self._attach_client()
        wait_until(lambda: at_cockpit.exists() and at_session.exists(), "the probes to start")
        real = self.hosting.tmux
        for opened in (self.hosting.show, self.hosting.dock):
            with self.subTest(opened=opened.__name__):
                changed = threading.Event()

                def tmux(*args: str, attached: bool = False):
                    if args[0] != "switch-client" or args[-1] != "same":
                        return real(*args, attached=attached)
                    self._press("F12")
                    wait_until(lambda: self.hosting.shown() is None and not self.hosting.typing(), "F12 to go to the cockpit")
                    said = real(*args, attached=attached)
                    changed.set()
                    return said

                with mock.patch.object(self.hosting, "tmux", side_effect=tmux):
                    opened(probe)
                    self.assertTrue(changed.wait(LIMIT), "the hold did not change")
                self.assertEqual(self._engine("list-clients", "-F", "#{client_key_table}"), "same")
                at_cockpit.write_bytes(b"")
                self._press("Enter")
                wait_until(lambda: at_cockpit.read_bytes().endswith(b"\r"), "Enter to reach the cockpit")
                self.assertNotIn(b"\r", at_session.read_bytes())
                opened(probe)
                wait_until(lambda: self._engine("list-clients", "-F", "#{client_key_table}") == "same", "the next hold")
                before = int(self._engine("show-options", "-gqv", "@again"))
                self._press("Enter")
                wait_until(lambda: int(self._engine("show-options", "-gqv", "@again")) == before + 1, "the engine to take a held Enter")
                self.assertNotIn(b"\r", at_session.read_bytes())
                self._released()

    def test_another_key_reaches_a_session_soon_after_it_opened_and_f12_leaves_it_at_once(self):
        self._cockpit()
        heard = self.root / "heard"
        probe = self.hosting.open("probe", [sys.executable, "-c", PROBE, str(heard)], {})
        self._attach_client()
        wait_until(lambda: heard.exists(), "the probe to start")
        self.hosting.show(probe)
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to leave the session at once")
        self.hosting.show(probe)
        time.sleep(engine.ALL_KEYS_FOR + 0.2)
        self._press("o", "k", "Enter")
        wait_until(lambda: heard.read_bytes() == b"ok\r", "typed text and its Enter to reach the session")


class Engine(Tabs):
    def test_a_second_start_brings_the_tab_bar_and_keys_to_an_engine_that_ran_before(self):
        self._cockpit()
        self._engine("set", "-g", "window-status-format", "#I:#W")
        for name, value in (("status-style", "default"), ("status-right-style", "dim"), ("window-status-current-style", "fg=colour221,bold")):
            self._engine("set", "-g", name, value)
        self._engine("unbind", "-n", "F10")
        self._engine("set", "-gu", "remain-on-exit-format")
        self.hosting.count_waiting(2)
        self._cockpit()
        self.assertEqual(self._engine("show", "-gv", "remain-on-exit-format").strip(), "")
        self.assertEqual(self._engine("show-options", "-gqv", engine.WAITS), "2")
        self.assertIn("STEER-IT", self._engine("show-options", "-gv", "window-status-format"))
        self.assertIn("F10", self._engine("list-keys", "-T", "root"))
        self._attach_client()
        wait_until(lambda: SHOWN <= (self._style(" STEER-IT! ") or set()), "the open tab to be a filled block")
        self.assertIn(BAR, self._style("F12: cockpit") or set())

    def test_a_tab_shows_the_words_of_the_front_page_while_the_cockpit_runs(self):
        stop = self.root / "stop"
        self._cockpit(f'while [ ! -e "{stop}" ]; do sleep 0.05; done')
        alpha, _ = self._tabs()
        words = "1 waiting, 2 not checked"
        self.hosting.say(words)
        self.hosting.show(alpha)
        wait_until(lambda: f" {words}  F9 F10: tabs  F12: cockpit" in self._bar_text(), "the bar of a tab to say the words")
        self.hosting.show_cockpit()
        wait_until(lambda: "F12: cockpit" in self._bar_text() and words not in self._bar_text(), "the bar of the cockpit to leave them out")
        self.hosting.show(alpha)
        self.hosting.count_waiting(3)
        self.hosting.say(f"#(touch {self.root / 'ran'})#[fg=red]3\n waiting")
        wait_until(lambda: "[fg=red]3 waiting  F6: next waiting  F12: cockpit" in self._bar_text(), "a name to stand there as text")
        self.assertFalse((self.root / "ran").exists())
        told = ("display-message", "-p", "-t", alpha, "#{E:@told}")
        self.assertIn("3 waiting", self._engine(*told))
        stop.touch()
        wait_until(lambda: self._engine(*told) == "", "a cockpit that ended to say nothing")
        self.assertFalse((self.root / "ran").exists())

    def test_a_cockpit_that_starts_again_in_a_new_window_is_the_first_tab_and_the_numbers_have_no_gap(self):
        cockpit = self._cockpit()
        alpha = self._hosted("alpha", "exec sleep 600")
        beta = self._hosted("beta", "exec sleep 600")
        self._engine("set", "-g", "renumber-windows", "off")
        self._engine("kill-window", "-t", cockpit)
        self._engine("kill-window", "-t", alpha)
        again = self._cockpit()
        self.assertNotEqual(again, cockpit)
        order = self._engine("list-windows", "-t", "=steer-it", "-F", "#{window_index} #{window_id}").splitlines()
        self.assertEqual(order, [f"0 {again}", f"1 {beta}"])


class Digits(Started):
    def test_a_digit_in_the_list_selects_its_session_and_opens_no_tab(self):
        cockpit_window = self._cockpit_program()
        self.hosting.open("alpha", ["sleep", "600"], {})
        self._attach_client()
        wait_until(lambda: self._shows(cockpit_window, "[s] new"), "the cockpit")
        self._press("1")
        self._press("?")
        wait_until(lambda: self._shows(cockpit_window, "ALL KEYS"), "the cockpit to take the keys after the digit")
        self.assertIsNone(self.hosting.shown())
        self.assertIsNone(self.hosting.docked())

    def test_in_host_mode_the_cockpit_asks_once_and_n_keeps_the_no(self):
        config = self.root / "config"
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}):
            cockpit_window = self._cockpit_program()
            self._attach_client()
            wait_until(lambda: self._shows(cockpit_window, "Show what each agent is doing?"), "the ask")
            self._press("1")
            wait_until(lambda: self._shows(cockpit_window, "No session has the number 1."), "the answer to a digit")
            self.assertFalse((config / "steer-it" / "config.toml").exists())
            self._press("y")
            self._press("n")
            wait_until(lambda: self._shows(cockpit_window, "activity off:"), "the no")
            self.assertFalse(self._shows(cockpit_window, "Show what each agent is doing?"))
        self.assertEqual((config / "steer-it" / "config.toml").read_text(), "read_sessions = false\n")

    def test_a_session_that_starts_waiting_marks_its_tab_as_waiting_within_one_second_after_the_cockpit_reads_it(self):
        self._steer('claude --bg --name="$2"')
        cockpit_window = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit_window, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit_window, "NEW SESSION"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        wait_until(lambda: self.hosting.shown(), "the started window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        agents = self.root / "agents.json"
        wait_until(lambda: json.loads(agents.read_text()), "the started session to be listed")
        self._wait_long(lambda: not self._shows(cockpit_window, "No session runs now."), "the row of the started session")
        self.assertNotIn(WAITING, self._tab_style(" Orchestrator ") or set())
        listed = json.loads(agents.read_text())
        listed[0] |= {"status": "waiting", "waitingFor": "permission to run a command"}
        agents.write_text(json.dumps(listed))
        started = time.monotonic()
        (self.claude_home / "sessions" / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": SESSION_ID, "status": "waiting"}))
        wait_until(lambda: WAITING in (self._tab_style(" Orchestrator ") or set()), "the tab of the waiting session to be marked")
        self.assertLessEqual(time.monotonic() - started, BAR_LIMIT + COCKPIT_TICK)

    def test_a_session_that_reports_needs_you_through_steer_state_set_marks_its_tab_as_waiting_within_two_seconds(self):
        self._steer('claude --bg --name="$2"')
        cockpit_window = self._cockpit_program()
        self._attach_client()
        wait_until(lambda: self._shows(cockpit_window, "[s] new"), "the cockpit")
        self._press("s")
        wait_until(lambda: self._shows(cockpit_window, "NEW SESSION"), "the start panel")
        self._press(*ORCHESTRATOR_PRESSED)
        wait_until(lambda: self.hosting.shown(), "the started window")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit")
        self._wait_long(lambda: not self._shows(cockpit_window, "No session runs now."), "the row of the started session")
        self.assertNotIn(WAITING, self._tab_style(" Orchestrator ") or set())
        waiting = self.hosting.windows()[0].handle
        took, parts = self._times_of_a_mark(waiting)
        self.assertLessEqual(took, BAR_LIMIT + COCKPIT_TICK, parts)
        self.hosting.show(self.hosting.open("alpha", ["sleep", "600"], {}))
        wait_until(lambda: "Orchestrator asks you  F6: next waiting  F12: cockpit" in self._outer("capture-pane", "-p", "-t", "outer").stdout.split("\n")[29], "the bar of a tab to name F6 and the way back")
        self._press("F6")
        wait_until(lambda: self.hosting.shown() == waiting, "F6 to show the waiting session")
        wait_until(lambda: "Orchestrator asks you  F9 F10: tabs  F12: cockpit" in self._outer("capture-pane", "-p", "-t", "outer").stdout.split("\n")[29], "the bar of the only waiting session to drop F6")
        self._press("F12")
        wait_until(lambda: self.hosting.shown() is None, "F12 to show the cockpit again")
        self._press("F6", "s")
        wait_until(lambda: self._shows(cockpit_window, "NEW SESSION"), "the key after an F6 that finds nobody else")

    def _times_of_a_mark(self, handle: engine.Handle) -> tuple[float, str]:
        clock = time.time() - time.monotonic()
        started = time.monotonic()
        subprocess.run([sys.executable, "-m", "steer_it", "state", "set", "--session", SESSION_ID, "--state", "needs-you", "--waiting", "please answer"], check=True, capture_output=True, timeout=engine.WAIT)
        ended = time.monotonic()
        saved = (state.folder("") / f"claude-{SESSION_ID}.json").stat().st_mtime - clock
        wait_until(lambda: self._engine("show-options", "-wqv", "-t", handle, engine.WAITS_HERE) == "1", "the cockpit to see the state of the session")
        seen = time.monotonic()
        wait_until(lambda: WAITING in (self._tab_style(" Orchestrator ") or set()), "the tab of the session that reported needs-you to be marked")
        marked = time.monotonic()
        parts = {"start of the command until the state is saved": saved - started, "end of the command": ended - saved, "until the cockpit saw it": seen - ended, "drawing of the tab": marked - seen}
        return marked - started, f"the mark took {marked - started:.3f} s: " + ", ".join(f"{part} {seconds:.3f} s" for part, seconds in parts.items())

    def _tab_style(self, text: str) -> frozenset[str] | None:
        plain, styles = styled(self._outer("capture-pane", "-e", "-p", "-t", "outer").stdout.split("\n")[29])
        place = plain.find(text)
        return styles[place] if place >= 0 else None

    def _wait_long(self, check, what: str) -> None:
        deadline = time.monotonic() + STATE_LIMIT
        while not check():
            self.assertLess(time.monotonic(), deadline, f"waited {STATE_LIMIT} s for {what}")
            time.sleep(0.2)


class Marks(unittest.TestCase):
    def _opener(self) -> tuple[opening.Opener, mock.Mock]:
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = [engine.Window(engine.Handle("@2"), "fig", False, None, None, "claude:fig1"), engine.Window(engine.Handle("@3"), "kiwi", False, None, None, "claude:kiwi1")]
        return opening.Opener(hosting), hosting

    def test_the_words_go_to_the_tabs_once_and_again_after_a_failure(self):
        opener, hosting = self._opener()
        hosting.say.side_effect = [engine.EngineError("gone"), None, None]
        for words in ("2 waiting", "2 waiting", "2 waiting", ""):
            opener.say(words)
        self.assertEqual(hosting.say.call_args_list, [mock.call("2 waiting"), mock.call("2 waiting"), mock.call("")])
        opening.Opener().say("2 waiting")

    def test_a_cockpit_marks_only_what_changed_and_clears_marks_left_by_an_earlier_cockpit(self):
        opener, hosting = self._opener()
        fig = Session(Group.WAITING, "claude", "fig", "orchard", "", None, id="fig1")
        opener.mark([fig])
        self.assertEqual(sorted(hosting.mark_waiting.call_args_list), sorted([mock.call(engine.Handle("@2"), True), mock.call(engine.Handle("@3"), False)]))
        hosting.mark_waiting.reset_mock()
        opener.mark([fig])
        hosting.mark_waiting.assert_not_called()
        opener.mark([])
        hosting.mark_waiting.assert_called_once_with(engine.Handle("@2"), False)

    def test_a_mark_that_fails_is_tried_again_and_never_stops_the_cockpit(self):
        opener, hosting = self._opener()
        hosting.mark_waiting.side_effect = engine.EngineError("gone")
        fig = Session(Group.WAITING, "claude", "fig", "orchard", "", None, id="fig1")
        opener.mark([fig])
        hosting.mark_waiting.side_effect = None
        hosting.mark_waiting.reset_mock()
        opener.mark([fig])
        hosting.mark_waiting.assert_called_once_with(engine.Handle("@2"), True)


class RowNumbers(unittest.TestCase):
    def test_the_tab_number_of_a_row_is_its_place_among_the_hosted_windows(self):
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = [
            engine.Window(engine.Handle("@4"), "plain", False, None, None, ""),
            engine.Window(engine.Handle("@2"), "kiwi", False, None, None, "claude:id-kiwi"),
            engine.Window(engine.Handle("@7"), "fig", False, None, None, "claude:id-fig"),
        ]
        opener = opening.Opener(hosting)
        opener.refresh()
        self.assertEqual(opener.tab_of(one("fig")), 3)
        self.assertEqual(opener.tab_of(one("kiwi")), 2)
        self.assertIsNone(opener.tab_of(one("lime")))


class KeyLine(unittest.TestCase):
    def test_in_host_mode_no_digit_is_offered_and_digits_leave_the_row(self):
        view = cockpit.View()
        view.tabs = True
        rows = [one("fig"), one("kiwi")]
        shown(view, rows)
        chosen = view.selected()
        self.assertFalse(any(key in ("1-9", "number") for key, _ in team.keys(view)))
        view.press("2", time.time())
        self.assertEqual(view.selected(), chosen)

    def test_f6_and_w_go_to_the_longest_other_wait_and_the_bar_names_f6_only_then(self):
        view = cockpit.View()
        rows = [one("fig"), one("lime", Group.WAITING, since=NOW - 90), one("kiwi", Group.WAITING, since=NOW - 300), one("plum", Group.WAITING, since=NOW - 30)]
        shown(view, rows)
        self.assertEqual([row.session.name for row in view.urgent()], ["kiwi", "lime", "plum", "fig"])
        went = [view.selected().session.name]
        for key in (cockpit.NEXT_WAIT, "w", cockpit.NEXT_WAIT):
            self.assertIn(("F6", "next waiting"), team.keys(view))
            view.press(key, NOW)
            went.append(view.selected().session.name)
        self.assertEqual(went, ["kiwi", "lime", "plum", "kiwi"])
        for left in ([one("fig"), one("kiwi", Group.WAITING)], [one("fig")]):
            view = cockpit.View()
            shown(view, left)
            before = view.chosen
            self.assertNotIn("F6", dict(team.keys(view)))
            view.press(cockpit.NEXT_WAIT, NOW)
            self.assertEqual(view.chosen, before)

    def test_the_place_that_f6_opens_depends_on_where_the_person_is(self):
        session = one("kiwi", Group.WAITING)
        for docked, in_tab, window, calls in (
            (None, None, True, []),
            (None, "@1", True, ["show"]),
            ("@1", None, True, ["dock"]),
            (None, "@1", False, ["undock", "show_cockpit"]),
        ):
            with self.subTest(docked=docked, in_tab=in_tab, window=window):
                hosting = mock.Mock()
                hosting.docked.return_value, hosting.shown.return_value = docked, in_tab
                opener = opening.Opener(hosting)
                with mock.patch.object(opener, "_window", return_value=mock.Mock(handle="@2", ended=False) if window else None):
                    self.assertEqual(opener.turn_to(session), "")
                done = [call[0] for call in hosting.method_calls if call[0] in ("show", "dock", "undock", "show_cockpit")]
                self.assertEqual(done, calls)


if __name__ == "__main__":
    unittest.main()
