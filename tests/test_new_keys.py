import contextlib
import os
import pty
import subprocess
import sys
import threading
import time
from unittest import mock

from steer_it import cockpit, consent, engine, keys, openings, team
from tests import test_above_real
from tests.test_engine import Hosting, wait_until
from tests.test_team import NOW, crowd, view_of

HOME, END, PAGE_UP, PAGE_DOWN = "\x1b[1;3H", "\x1b[1;3F", "\x1b[5;3~", "\x1b[6;3~"
COCKPIT, PREVIOUS, NEXT, WAITING = (HOME, "\x1bh"), (PAGE_UP, "\x1bk"), (PAGE_DOWN, "\x1bj"), (END, "\x1bi")
F6, F9, F10, F12 = "\x1b[17~", "\x1b[20~", "\x1b[21~", "\x1b[24~"
ANSWERS = {b"\x1b[c": b"\x1b[?62;22c", b"\x1b[>c": b"\x1b[>0;276;0c", b"\x1b[>q": b"\x1bP>|a terminal\x1b\\", b"\x1b]10;?": b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\", b"\x1b]11;?": b"\x1b]11;rgb:0000/0000/0000\x1b\\"}
ALONE = ("\x1b[1~", "\x1b[4~", "\x1b[5~", "\x1b[6~")
ALT_GR = "ł€§@{}[]\\|čćšđžČĆŠĐŽ"
APART, REPEATS = 0.1, 0.03
READS = "import os, sys, tty; out = open(sys.argv[1], 'ab', buffering=0); sys.stdout.write('\x1b[?2004h' + sys.argv[2]); sys.stdout.flush(); tty.setraw(0)\nwhile (read := os.read(0, 1000)): out.write(read)"


class NewKeys(Hosting):
    def setUp(self):
        super().setUp()
        settings = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")})
        settings.start()
        self.addCleanup(settings.stop)

    def _reads(self, name: str) -> list[str]:
        return [sys.executable, "-c", READS, str(self.root / name), f"{name} is ready"]

    def _starts(self, *names: str) -> list[engine.Handle]:
        self.hosting.start(self._reads("page"))
        made = [self.hosting.open(name, self._reads(name), {}) for name in names]
        for name in ("page", *names):
            wait_until(lambda name=name: (self.root / name).exists(), f"{name} to read")
        self._joins()
        return made

    def _joins(self) -> None:
        near, far = pty.openpty()
        outside = engine.bare_environment() | {"TERM": "xterm-256color"}
        client = subprocess.Popen(["tmux", "-S", str(self.hosting.socket), "attach-session", "-t", "=steer-it"], stdin=far, stdout=far, stderr=far, env=outside, start_new_session=True)
        os.close(far)

        def drain():
            with contextlib.suppress(OSError):
                while told := os.read(near, 65536):
                    for question, answer in ANSWERS.items():
                        if question in told:
                            os.write(near, answer)

        threading.Thread(target=drain, daemon=True).start()
        self.person = near
        self.addCleanup(lambda: (client.terminate(), client.wait(5), os.close(near)))
        wait_until(self.hosting.attached, "the person")

    def _types(self, text: str) -> None:
        os.write(self.person, text.encode())

    def _got(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    def _comes(self, name: str, text: str) -> None:
        wait_until(lambda: self._got(name).endswith(text), f"{text!r} in {name}, it has {self._got(name)!r}")

    def _shows(self, handle: engine.Handle | None) -> None:
        wait_until(lambda: self.hosting.shown() == handle, f"{handle or 'the cockpit'} on the screen")

    def _table(self) -> str:
        return self._engine("list-clients", "-F", "#{client_key_table}")

    def _opens(self, handle: engine.Handle) -> None:
        self.hosting.show(handle)
        wait_until(lambda: self._table() == "root", "the session to take every key")

    def _sets(self, text: str) -> None:
        consent.config_path().parent.mkdir(parents=True, exist_ok=True)
        consent.config_path().write_text(text, encoding="utf-8")

    def _bar(self) -> str:
        return self._engine("display-message", "-p", "-t", "=steer-it:", "#{T:status-right}")

    def test_each_new_key_does_what_its_f_key_does_and_reaches_no_program(self):
        alpha, beta = self._starts("alpha", "beta")
        for back, forward, home in zip((F9, *PREVIOUS), (F10, *NEXT), (F12, *COCKPIT), strict=True):
            with self.subTest(forward):
                self._shows(None)
                for key, expected in ((forward, alpha), (forward, beta), (forward, None), (back, beta), (back, alpha), (home, None), (home, alpha), (home, None)):
                    time.sleep(0.8 if key == home else 0)
                    self._types(key)
                    self._shows(expected)
        for key in (F6, *WAITING):
            with self.subTest(key):
                before = self._got("page")
                self._opens(alpha)
                self._types(key)
                wait_until(lambda before=before: self._got("page") != before, "the page to hear of it")
                self.assertEqual(self._got("page"), before + F6)
        self.assertEqual((self._got("alpha"), self._got("beta")), ("", ""))

    def test_the_new_keys_work_while_a_session_that_just_opened_holds_the_keys(self):
        alpha, beta = self._starts("alpha", "beta")
        for key, expected in ((NEXT[1], beta), (PREVIOUS[1], None), (COCKPIT[1], None), (COCKPIT[0], None)):
            with self.subTest(key):
                time.sleep(0.8)
                self.hosting.show(alpha)
                self.assertEqual(self._table(), "opened")
                self._types(key)
                self._shows(expected)
        self.assertEqual((self._got("alpha"), self._got("page")), ("", ""))

    def test_home_end_and_the_page_keys_alone_and_alt_gr_letters_reach_the_program(self):
        [alpha] = self._starts("alpha")
        self._opens(alpha)
        for text in (*ALONE, "\x1b[5;5~", ALT_GR):
            self._types(text)
            self._comes("alpha", text)
        self.assertEqual(self.hosting.shown(), alpha)

    def test_esc_before_a_letter_and_a_pasted_text_reach_the_program(self):
        [alpha] = self._starts("alpha")
        self._opens(alpha)
        for letter in "hijk":
            self._types("\x1b")
            time.sleep(APART)
            self._types(letter)
            self._comes("alpha", f"\x1b{letter}")
        pasted = f"\x1b[200~one\x1bh two\x1bj {HOME}\x1b[201~"
        self._types(pasted)
        self._comes("alpha", pasted)
        self.assertEqual((self.hosting.shown(), self._got("page")), (alpha, ""))

    def test_esc_and_a_letter_in_one_piece_change_the_tab_and_no_typed_text_is_lost(self):
        [alpha] = self._starts("alpha")
        self._opens(alpha)
        self._types("pear plum\x1bh")
        self._shows(None)
        self._opens(alpha)
        self._types(" fig")
        self._comes("alpha", "pear plum fig")
        self.assertEqual(self._got("alpha"), "pear plum fig")

    def test_a_held_key_for_the_cockpit_acts_once_and_a_held_key_for_the_tabs_repeats(self):
        alpha, beta = self._starts("alpha", "beta")
        for key in COCKPIT:
            with self.subTest(key):
                time.sleep(1.3)
                self._opens(alpha)
                for _ in range(40):
                    self._types(key)
                    time.sleep(REPEATS)
                self._shows(None)
                time.sleep(0.4)
                self.assertIsNone(self.hosting.shown())
        for _ in range(5):
            self._types(NEXT[1])
            time.sleep(REPEATS)
        self._shows(beta)
        self.assertEqual((self._got("alpha"), self._got("page")), ("", ""))

    def test_a_second_press_goes_back_and_a_held_second_press_acts_once(self):
        [alpha] = self._starts("alpha")
        self._opens(alpha)
        self._types(COCKPIT[1])
        self._shows(None)
        time.sleep(0.5)
        self._types(COCKPIT[1])
        self._shows(alpha)
        time.sleep(1.3)
        for _ in range(20):
            self._types(COCKPIT[1])
            time.sleep(REPEATS)
        time.sleep(0.4)
        self.assertIsNone(self.hosting.shown())

    def test_no_new_key_arrives_in_the_cockpit_as_esc_and_a_letter_also_when_it_is_turned_off(self):
        self._starts("alpha")
        for text, arrives in (("", f"{F6}{F6}."), ("[keys]\ncockpit = []\nprevious_tab = []\nnext_tab = []\nwaiting = []\n", f"{F6}{F6}..")):
            with self.subTest(text):
                self._sets(text)
                self.hosting.lay_keys()
                for key in (*WAITING, *COCKPIT, *PREVIOUS, *NEXT):
                    time.sleep(0.8)
                    self.hosting.show_cockpit()
                    self._types(key)
                    time.sleep(0.2)
                self.hosting.show_cockpit()
                self._types(".")
                self._comes("page", arrives)
                self.assertEqual(self._got("page"), arrives)

    def test_in_a_session_below_the_lanes_the_new_key_goes_back_to_the_lanes_as_f12_does(self):
        [alpha] = self._starts("alpha")
        for key in (F12, *COCKPIT):
            with self.subTest(key):
                time.sleep(1.2)
                before = self._got("page")
                self.hosting.dock(alpha)
                self._types(key)
                self._comes("page", before + F12)

    def test_another_key_in_the_settings_takes_the_place_and_the_old_one_reaches_the_program(self):
        [alpha] = self._starts("alpha")
        self._opens(alpha)
        self.assertIn("Alt+H", self._bar())
        self._sets('[keys]\ncockpit = ["Alt+Q"]\nnext_tab = []\n')
        self.hosting.lay_keys()
        wait_until(lambda: "Alt+Q: cockpit" in self._bar() and "Alt+K F10: tabs" in self._bar(), f"the new key in the bar, it has {self._bar()}")
        for key in (COCKPIT[1], *NEXT, HOME):
            self._types(key)
            self._comes("alpha", key)
        self._types("\x1bq")
        self._shows(None)
        self._sets("")
        self.hosting.lay_keys()
        self._opens(alpha)
        self._types("\x1bq")
        self._comes("alpha", "\x1bq")
        self._types(COCKPIT[1])
        self._shows(None)


class Settings(NewKeys):
    vars().update({name: None for name in dir(NewKeys) if name.startswith("test_")})

    def test_a_wrong_key_gives_a_message_and_the_default_stays(self):
        for text, said in (
            ('[keys]\ncockpit = ["Enter"]\n', "cockpit in [keys] is ['Enter']"),
            ('[keys]\ncockpit = "Alt+Q"\n', "cockpit in [keys] is 'Alt+Q'"),
            ('[keys]\ncockpit = ["Alt+0"]\n', "cockpit in [keys] is ['Alt+0']"),
            ('[keys]\ncockpit = ["Alt+K"]\n', "Alt+K in [keys] is for cockpit and for previous_tab"),
            ('[keys]\ncockpitt = ["Alt+Q"]\n', "[keys] has no setting 'cockpitt'"),
            ("keys = 3\n", "keys is 3"),
            ("[keys\n", "cannot read"),
            (f"x = {'[' * 3000}\n", "cannot read"),
        ):
            with self.subTest(text):
                self._sets(text)
                self.assertIn(said, keys.now().told())
                self.assertEqual(keys.now().own, keys.DEFAULTS)

    def test_no_settings_file_and_a_good_one_give_no_message(self):
        self.assertEqual((keys.now().own, keys.now().told()), (keys.DEFAULTS, ""))
        self._sets('[keys]\ncockpit = ["alt+q", "SHIFT+home", "f11"]\nwaiting = []\n')
        found = keys.now()
        self.assertEqual((found.own[keys.COCKPIT], found.own[keys.WAITING], found.told()), (("Alt+Q", "Shift+Home", "F11"), (), ""))
        self.assertEqual((found.short(keys.COCKPIT), found.others(keys.COCKPIT), found.short(keys.WAITING)), ("F11", ("Alt+Q", "Shift+Home", "F12"), "F6"))

    def test_the_page_names_the_keys_that_work_and_takes_a_click_on_each_of_them(self):
        for text, tabs, shown, told in (
            ("", True, "Alt+I", "next waiting; Alt+End F6"),
            ("", False, "F6", "next one waiting"),
            ('[keys]\nwaiting = ["Alt+Q"]\n', True, "Alt+Q", "next waiting; F6"),
            ('[keys]\nwaiting = ["Alt+Q"]\n', False, "F6", "next one waiting"),
            ("[keys]\nwaiting = []\n", True, "F6", "next waiting"),
        ):
            with self.subTest(text=text, tabs=tabs):
                self._sets(text)
                view = view_of(crowd(3, 2))
                view.tabs = tabs
                self.assertIn((shown, "next waiting"), team.keys(view, True))
                helped = [row for _, rows in openings.groups(view, "turn off", "mark text", 100) for row in rows]
                self.assertIn((shown, told), helped)
                self.assertEqual("Alt+H" in dict(helped), tabs)
                self.assertEqual((cockpit.clicked(shown), cockpit.clicked("F6")), (cockpit.NEXT_WAIT, cockpit.NEXT_WAIT))

    def test_k_and_j_select_like_the_arrows(self):
        for letter, arrow in (("k", cockpit.UP[0]), ("j", cockpit.DOWN[0])):
            for start in (1, 2, 3):
                chosen = []
                for key in (letter, arrow):
                    view = view_of(crowd(3, 0))
                    view.choose(start)
                    view.press(key, NOW)
                    chosen.append(view.selected().number)
                self.assertEqual(chosen[0], chosen[1], (letter, start))


class OnTheRealPage(test_above_real.InTheCockpit):
    vars().update({name: None for name in dir(test_above_real.InTheCockpit) if name.startswith("test_")})

    def _sets(self, text: str) -> None:
        place = consent.config_path()
        place.write_text(self.page + text, encoding="utf-8")

    def _presses_the_eight(self) -> None:
        for own in keys.DEFAULTS.values():
            for key in own:
                self.press(keys.in_tmux(key))
                time.sleep(0.3)

    def test_an_open_form_keeps_its_text_and_a_change_of_the_settings_needs_no_new_start(self):
        self.page = consent.config_path().read_text(encoding="utf-8")
        (self.root / ".basicly/ledger").mkdir(parents=True)
        (self.root / ".basicly/ledger/events-1.jsonl").touch()
        self.begins(150, 40)
        self.sees("Alt+H: cockpit")
        self.press("n")
        self.sees("[Enter] open", without=("STEER-IT asks",))
        self.press("b")
        self.sees("GOALS AND TASKS", "[a] add")
        self.press("a")
        self.sees("NEW GOAL")
        self.press(*"pear")
        self.sees("pear▏")
        self._presses_the_eight()
        self.press(*"plum")
        self.sees("NEW GOAL", "pearplum▏")
        self._sets('[keys]\ncockpit = []\nprevious_tab = []\nnext_tab = []\nwaiting = []\n')
        self.sees("F12: cockpit", "pearplum▏")
        self._presses_the_eight()
        self.press(*"fig")
        self.sees("NEW GOAL", "pearplumfig▏")
        self._sets('[keys]\ncockpit = ["Alt+Q", "Enter"]\nwaiting = ["Alt+W"]\n')
        self.sees("Alt+H: cockpit", "cockpit in [keys] is", "pearplumfig▏")


if __name__ == "__main__":
    import unittest

    unittest.main()
