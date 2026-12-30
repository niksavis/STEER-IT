import os
import unittest
from unittest import mock

from steer_it import privacy
from steer_it.session import Group, Session

VENDORS = [Session(Group.IDLE, tool, "secret", "secret", "secret", None) for tool in ("codex", "copilot")]
ENGINE = {"TMUX": "/run/steer-it/host/engine,1,0", "TMUX_PANE": "%1", "TERM": "tmux-256color"}


class OwnView(unittest.TestCase):
    def setUp(self):
        self.addCleanup(privacy.show_in_own_view, False)

    def _hides(self, variables: dict[str, str], terminal: bool = True) -> bool:
        with mock.patch("sys.stdout.isatty", return_value=terminal), mock.patch.dict(os.environ, variables, clear=True):
            shown, notes = privacy.hide([*VENDORS])
        self.assertEqual("secret" not in str(shown), notes == [privacy.HIDDEN])
        return "secret" not in str(shown)

    def test_the_text_stays_hidden_in_the_engine_until_the_cockpit_says_that_it_is_safe(self):
        self.assertFalse(privacy.own_view())
        self.assertTrue(self._hides(ENGINE))
        privacy.show_in_own_view(True)
        self.assertFalse(self._hides(ENGINE))
        self.assertFalse(self._hides({**ENGINE, "HERDR_ENV": "1"}))
        privacy.show_in_own_view(False)
        self.assertTrue(self._hides(ENGINE))

    def test_every_multiplexer_hides_the_text_while_no_cockpit_says_that_it_is_safe(self):
        self.assertIn("HERDR_ENV", privacy.MULTIPLEXER_VARIABLES)
        for name in privacy.MULTIPLEXER_VARIABLES:
            with self.subTest(name):
                self.assertTrue(self._hides({"TERM": "xterm", name: "1"}))
        self.assertFalse(self._hides({"TERM": "xterm"}))

    def test_an_output_that_is_no_terminal_still_hides_the_text(self):
        privacy.show_in_own_view(True)
        self.assertTrue(self._hides(ENGINE, terminal=False))


if __name__ == "__main__":
    unittest.main()
