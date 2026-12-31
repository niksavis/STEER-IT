import contextlib
import os
import pty
import subprocess
import threading
from unittest import mock

from steer_it import cockpit_tab, cockpit_words, engine
from tests import test_cockpit_tab
from tests.test_engine import wait_until
from tests.test_move import NAME

REAL = {name: getattr(engine.TmuxEngine, name) for name in ("press_enter", "close_unseen", "type_text", "tmux")}


class UnseenTab(test_cockpit_tab.TabOfASession):
    vars().update({name: None for name in dir(test_cockpit_tab.TabOfASession) if name.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.opens()
        self.joins()
        self.pane = next(pane.id for pane in self.hosting.panes() if pane.window == self.handle)
        self.pid = self.hosting.windows()[0].pane_pid

    def joins(self):
        near, far = pty.openpty()
        outside = {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE")} | {"TERM": "xterm-256color"}
        client = subprocess.Popen(["tmux", "-S", str(self.hosting.socket), "attach-session", "-t", "=steer-it"], stdin=far, stdout=far, stderr=far, env=outside, start_new_session=True)
        os.close(far)

        def drain():
            with contextlib.suppress(OSError):
                while os.read(near, 65536):
                    pass

        threading.Thread(target=drain, daemon=True).start()
        self.person = near
        self.addCleanup(lambda: (client.terminate(), client.wait(5), os.close(near)))
        wait_until(self.hosting.attached, "the person")

    def goes(self, place):
        {"away": self.away, "own": lambda: self.hosting.show(self.handle), "docked": lambda: self.hosting.dock(self.handle)}[place]()

    def away(self):
        self.hosting.undock()
        self.hosting.show_cockpit()

    def before(self, name, move):
        def moved(hosting, *words):
            move()
            return REAL[name](hosting, *words)

        return mock.patch.object(engine.TmuxEngine, name, moved)

    def after_the_text(self, *places):
        def typed(hosting, pane, text):
            REAL["type_text"](hosting, pane, text)
            for place in places:
                self.goes(place)

        return mock.patch.object(engine.TmuxEngine, "type_text", typed)

    def test_no_enter_goes_into_a_tab_that_the_person_opens_after_the_last_look(self):
        for place in ("own", "docked"):
            with self.subTest(place), self.before("press_enter", lambda place=place: self.goes(place)):
                answer = self.told(cockpit_tab.send, NAME, "pear")
                self.assertEqual((answer["code"], self.taken()), (cockpit_words.TYPED, ""))
                self.assertIn(cockpit_tab.SAW, answer["reason"])
                self.away()
                self.hosting.tmux("send-keys", "-t", self.pane, "C-u")
                wait_until(lambda: "pear" not in self.text(self.handle), "the empty input")

    def test_no_enter_goes_into_a_tab_that_the_person_opened_and_left_after_the_text(self):
        with self.after_the_text("docked", "away"):
            self.assertEqual(self.told(cockpit_tab.send, NAME, "pear")["code"], cockpit_words.TYPED)
        self.assertEqual(self.taken(), "")

    def presses(self, keys, seen):
        os.write(self.person, keys)
        wait_until(lambda: self.hosting.tmux("display-message", "-p", "-t", self.handle, "#{window_active_clients}").stdout.strip() == seen, f"{keys!r} to give {seen}")

    def test_no_enter_goes_into_a_tab_that_the_person_opened_and_left_with_the_keys_or_the_mouse_after_the_text(self):
        self.hosting.tmux("set", "-g", "mouse", "on")
        click = b"\x1b[<0;14;24M\x1b[<0;14;24m"
        for keys in (b"\x1b[21~", b"\x1b[20~", click):
            def typed(hosting, pane, text, keys=keys):
                REAL["type_text"](hosting, pane, text)
                self.presses(keys, "1")
                self.presses(b"plum", "1")
                self.presses(b"\x1b[24~", "0")

            with self.subTest(keys), mock.patch.object(engine.TmuxEngine, "type_text", typed):
                answer = self.told(cockpit_tab.send, NAME, "pear")
                self.assertEqual((answer["code"], self.taken()), (cockpit_words.TYPED, ""))
                self.assertIn(cockpit_tab.SAW, answer["reason"])
                self.assertIn("pear plum", self.text(self.handle))
            self.hosting.tmux("send-keys", "-t", self.pane, "C-u")
            wait_until(lambda: "pear" not in self.text(self.handle), "the empty input")

    def test_the_text_goes_in_when_the_person_opens_another_tab_after_it(self):
        other = self.hosting.tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=steer-it:", "cat").stdout.strip()

        def typed(hosting, pane, text):
            REAL["type_text"](hosting, pane, text)
            self.hosting.tmux("select-window", "-t", other)
            self.hosting.show_cockpit()

        with mock.patch.object(engine.TmuxEngine, "type_text", typed):
            self.assertIsNone(self.told(cockpit_tab.send, NAME, "pear")["code"])

    def test_no_enter_goes_into_a_tab_that_a_new_terminal_showed_after_the_text(self):
        def typed(hosting, pane, text):
            REAL["type_text"](hosting, pane, text)
            self.hosting.tmux("detach-client", "-s", "=steer-it")
            self.hosting.tmux("select-window", "-t", self.handle)
            self.hosting.tmux("set", "-wu", "-t", self.handle, engine.OPENINGS)
            self.hosting.tmux("set", "-p", "-t", self.pane, "-F", engine.UNSEEN, engine.AS_OPENED)
            self.joins()
            self.hosting.tmux("detach-client", "-s", "=steer-it")
            wait_until(lambda: not self.hosting.attached(), "nobody")

        with mock.patch.object(engine.TmuxEngine, "type_text", typed):
            self.assertEqual(self.told(cockpit_tab.send, NAME, "pear")["code"], cockpit_words.TYPED)
        self.assertEqual(self.taken(), "")

    def test_a_hook_that_stood_there_before_still_runs_and_each_opening_counts_once(self):
        for event in ("session-window-changed", "client-session-changed"):
            self.hosting.tmux("set-hook", "-g", event, f"set -ag @before ' {event}'")
        for _ in range(2):
            self.hosting.nobody_sees(self.pane)
        self.hosting.tmux("select-window", "-t", self.handle)
        self.assertEqual(self.hosting.tmux("show-options", "-wqv", "-t", self.handle, engine.OPENINGS).stdout.strip(), "1")
        self.joins()
        wait_until(lambda: self.hosting.tmux("show-options", "-gqv", "@before").stdout.split() == ["session-window-changed", "client-session-changed"], "both hooks from before")

    def test_a_tab_behind_the_cockpit_takes_the_text_and_closes_while_the_person_looks_at_the_cockpit(self):
        for place in ("own", "docked"):
            self.goes(place)
            self.away()
        self.assertIsNone(self.told(cockpit_tab.send, NAME, "pear")["code"])
        wait_until(lambda: self.taken().count("\n") == 1, "the text")
        self.assertIsNone(self.told(cockpit_tab.close, NAME)["code"])
        self.assertEqual(self.keys(), [])

    def test_a_tab_that_the_person_opens_after_the_last_look_stays_open(self):
        for place in ("own", "docked"):
            with self.subTest(place), self.before("close_unseen", lambda place=place: self.goes(place)):
                self.refused(cockpit_words.IN_FRONT, cockpit_tab.close, NAME)
            self.away()

    def test_nothing_happens_at_any_step_of_a_move_between_the_two_places(self):
        pressing = engine.TmuxEngine(self.hosting.folder)
        for start, end in (("docked", "own"), ("own", "docked")):
            self.goes(start)
            self.hosting.nobody_sees(self.pane)
            steps = []

            def step(hosting, *words):
                said = REAL["tmux"](hosting, *words)
                if hosting is self.hosting:
                    steps.append((REAL["press_enter"](pressing, self.pane), REAL["close_unseen"](pressing, self.handle, self.pane)))
                return said

            with self.subTest(end), mock.patch.object(engine.TmuxEngine, "tmux", step):
                self.goes(end)
            self.assertGreater(len(steps), 4)
            self.assertEqual({word for each in steps[2:] for word in each}, {False})
            self.assertEqual(self.taken(), "")

    def test_nothing_happens_when_tmux_does_not_say_who_sees_the_tab(self):
        with mock.patch.object(engine, "VIEWERS", "#{no_such_name}"):
            answer = self.told(cockpit_tab.send, NAME, "pear")
            self.assertEqual((answer["code"], self.taken()), (cockpit_words.TYPED, ""))
            self.assertIn("tmux does not say", answer["reason"])
            self.hosting.tmux("send-keys", "-t", self.pane, "C-u")
            wait_until(lambda: "pear" not in self.text(self.handle), "the empty input")
            self.refused(cockpit_words.NO_TABS, cockpit_tab.close, NAME)

    def test_each_read_during_a_move_gives_the_process_of_the_session(self):
        reading = engine.TmuxEngine(self.hosting.folder)
        for move in (lambda: self.hosting.dock(self.handle), self.hosting.undock):
            found = []

            def step(hosting, *words):
                said = REAL["tmux"](hosting, *words)
                if hosting is self.hosting:
                    found.append((reading.windows()[0].pane_pid, next(pane.window for pane in reading.panes() if pane.id == self.pane)))
                return said

            with mock.patch.object(engine.TmuxEngine, "tmux", step):
                move()
            self.assertGreater(len(found), 1)
            self.assertEqual(set(found), {(self.pid, self.handle)})

    def test_a_move_after_a_step_of_a_read_does_not_change_the_answer(self):
        moving = engine.TmuxEngine(self.hosting.folder)
        for start, end in ((moving.dock, lambda _: moving.undock()), (lambda _: moving.undock(), moving.dock)):
            for read in (lambda: self.hosting.windows()[0].pane_pid, lambda: next(pane.window for pane in self.hosting.panes() if pane.id == self.pane)):
                start(self.handle)
                first = []

                def step(hosting, *words):
                    said = REAL["tmux"](hosting, *words)
                    if hosting is self.hosting and not first:
                        first.append(1)
                        end(self.handle)
                    return said

                with mock.patch.object(engine.TmuxEngine, "tmux", step):
                    self.assertIn(read(), (self.pid, self.handle))
                self.assertEqual(first, [1])
