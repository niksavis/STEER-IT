import os
import pty
import select
import threading
import time
import tty
import unittest
from unittest import mock

from steer_it import engine, opening, watch
from steer_it.session import Group, Session


SESSION = Session(Group.IDLE, "claude", "plum", "orchard", "", None, id="1")


class KeyRelease(unittest.TestCase):
    def setUp(self):
        self.keyboard, terminal = pty.openpty()
        self.addCleanup(os.close, self.keyboard)
        self.terminal = os.fdopen(terminal, "r", closefd=True)
        self.addCleanup(self.terminal.close)
        tty.setcbreak(terminal)
        for name, value in (("stdin", self.terminal), ("stdout", mock.Mock())):
            patched = mock.patch.object(watch.sys, name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def _open(self, way: opening.Way) -> tuple[bool, float]:
        opener = mock.Mock()
        opener.way.return_value = way
        found = []

        def opens(session, aside):
            found.append((bool(select.select([self.terminal], [], [], 0)[0]), time.monotonic()))
            return "opened"

        opener.open.side_effect = opens
        self.assertEqual(watch._open(opener, SESSION, [], ""), "opened")
        self.assertFalse(select.select([self.terminal], [], [], 0)[0], "a key is left for the cockpit")
        return found[0]

    def test_a_held_enter_is_used_up_before_a_herdr_tab_or_the_own_terminal_opens(self):
        for way in (opening.Way("its Herdr tab", tab="w1:t2"), opening.Way("this window", command=("claude", "attach", "1"))):
            with self.subTest(way=way.where):
                pressed = []

                def hold():
                    for _ in range(8):
                        os.write(self.keyboard, b"\r")
                        pressed.append(time.monotonic())
                        time.sleep(0.1)

                os.write(self.keyboard, b"\r\r")
                held = threading.Thread(target=hold)
                held.start()
                left, opened_at = self._open(way)
                held.join()
                self.assertFalse(left)
                self.assertGreaterEqual(opened_at - pressed[-1], engine.RELEASED_AFTER / 2)

    def test_a_window_of_the_engine_opens_at_once_and_keys_in_the_queue_are_dropped(self):
        os.write(self.keyboard, b"\r\r")
        with mock.patch.object(watch, "_until_released", side_effect=AssertionError("waited for the key")):
            self._open(opening.Way("a tab", command=("claude",), hosted=True))
