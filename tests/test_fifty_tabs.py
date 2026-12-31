import json
import os
import sys
import time
import unittest
from unittest import mock

from steer_it import engine, watch
from tests.test_engine import Hosting, wait_until
from tests.test_host_start import Started
from tests.test_host_tabs import SHOWN, styled

SESSIONS = 50
NAMES = [f"orchard-{number:02}" for number in range(1, SESSIONS + 1)]
SLOWER_REST = 2.5
LONG_KEYS = '[keys]\ncockpit = ["Shift+Home"]\nwaiting = ["Shift+PgDn"]\n'
PLACES = (0, SESSIONS // 2, SESSIONS - 1)


class OneLine(Hosting):
    def _screen(self) -> list[str]:
        height = int(self._outer("display-message", "-p", "-t", "outer", "#{window_height}").stdout)
        return self._outer("capture-pane", "-e", "-p", "-t", "outer").stdout.split("\n")[:height]

    def _marked(self) -> str:
        return "".join(letter for letter, style in zip(*styled(self._screen()[-1]), strict=True) if SHOWN <= style).strip()

    def test_the_tab_bar_with_50_sessions_stays_on_one_line_and_names_the_current_one(self):
        settings = self.root / "config" / "steer-it" / "config.toml"
        settings.parent.mkdir(parents=True)
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}))
        self._cockpit()
        handles = [self.hosting.open(name, ["sleep", "600"], {}) for name in NAMES]
        self._attach_client()
        for width, keys in ((100, ""), (80, ""), (80, LONG_KEYS)):
            settings.write_text(keys)
            self.hosting.lay_keys()
            self.assertEqual(self._outer("resize-window", "-t", "outer", "-x", str(width), "-y", "30").returncode, 0)
            for waiting, words in ((0, ""), (3, "w" * watch.tab_room())):
                self.hosting.count_waiting(waiting)
                self.hosting.say(words)
                self.hosting.show_cockpit()
                with self.subTest(width=width, keys=keys, waiting=waiting, shown="cockpit"):
                    wait_until(lambda: self._marked().startswith("STEER-IT"), "the bar to name the cockpit")
                for place in PLACES:
                    with self.subTest(width=width, keys=keys, waiting=waiting, shown=NAMES[place]):
                        self.hosting.show(handles[place])
                        wait_until(lambda: self._marked() == NAMES[place], f"the bar to name {NAMES[place]}")
                        self.assertIn(words, styled(self._screen()[-1])[0])
                        self.assertEqual([line for line in self._screen()[:-1] if "orchard-" in line], [])


class OneDock(Started):
    def _no_question(self) -> None:
        settings = self.root / "config" / "steer-it" / "config.toml"
        settings.parent.mkdir(parents=True)
        settings.write_text("read_sessions = false\n")
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}))

    def test_a_selection_that_moves_on_each_key_repeat_does_not_rest_with_the_time_of_the_cockpit(self):
        rest = watch.Rest()
        looks = [(name, step * 0.05 + later) for step, name in enumerate(NAMES) for later in (0, 0.04)]
        self.assertEqual([rest.settled(name, now) for name, now in looks], [False] * len(looks))

    def _sessions(self) -> list[engine.Handle]:
        listed = [{"pid": self.stand_in.pid, "sessionId": f"id-{name}", "name": name, "cwd": str(self.workspace), "status": "idle", "kind": "background", "id": name} for name in NAMES]
        (self.root / "agents.json").write_text(json.dumps(listed))
        return [self.hosting.open(name, ["sleep", "600"], {}, key=f"claude:{name}") for name in NAMES]

    def _cockpit_pane(self) -> str:
        return self._engine("capture-pane", "-p", "-t", f"{self._engine('show-options', '-gqv', '@cockpit')}.0")

    def test_moving_across_50_sessions_in_the_cockpit_docks_once_when_the_selection_rests(self):
        program = "import sys, time; from pathlib import Path; from steer_it import engine, watch\nwhile not Path('ready').exists(): time.sleep(0.02)\nwatch.Rest.__init__.__defaults__ = (REST,); sys.exit(watch.run('', engine.TmuxEngine(Path(sys.argv[1]))))"
        self._no_question()
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", program.replace("REST", str(SLOWER_REST)), str(self.hosting.folder)])
        handles = self._sessions()
        (self.workspace / "ready").touch()
        self._attach_client()
        wait_until(lambda: "orchard-01" in self._cockpit_pane(), "the list")
        self._press("Tab")
        wait_until(lambda: self.hosting.docked() == handles[0], "the first session to dock")
        self._released()
        self.hosting.focus_cockpit()
        self._engine("set-hook", "-g", "after-split-window", "set -ag @docks x")
        for name in NAMES:
            wait_until(lambda: f"── {name}  its screen" in self._cockpit_pane(), f"the selection on {name}")
            if name != NAMES[-1]:
                self._press("Down")
        self.assertEqual((self._engine("show-options", "-gqv", "@docks"), self.hosting.docked()), ("", handles[0]))
        wait_until(lambda: self.hosting.docked() == handles[-1], "the last session to dock")
        time.sleep(SLOWER_REST + 1)
        self.assertEqual((self._engine("show-options", "-gqv", "@docks"), self.hosting.docked()), ("x", handles[-1]))


if __name__ == "__main__":
    unittest.main()
