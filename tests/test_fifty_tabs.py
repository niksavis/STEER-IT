import json
import sys
import unittest

from steer_it import engine, watch
from tests.test_engine import Hosting, wait_until
from tests.test_host_start import Started
from tests.test_host_tabs import SHOWN, styled

SESSIONS = 50
NAMES = [f"orchard-{number:02}" for number in range(1, SESSIONS + 1)]
SLOWER_REST = 2.5
PLACES = (0, SESSIONS // 2, SESSIONS - 1)


class OneLine(Hosting):
    def _screen(self) -> list[str]:
        height = int(self._outer("display-message", "-p", "-t", "outer", "#{window_height}").stdout)
        return self._outer("capture-pane", "-e", "-p", "-t", "outer").stdout.split("\n")[:height]

    def _marked(self) -> str:
        return "".join(letter for letter, style in zip(*styled(self._screen()[-1]), strict=True) if SHOWN <= style).strip()

    def test_the_tab_bar_with_50_sessions_stays_on_one_line_and_names_the_current_one(self):
        self._cockpit()
        handles = [self.hosting.open(name, ["sleep", "600"], {}) for name in NAMES]
        self._attach_client()
        for width in (100, 80):
            self.assertEqual(self._outer("resize-window", "-t", "outer", "-x", str(width), "-y", "30").returncode, 0)
            for waiting, words in ((0, ""), (3, "w" * watch.TAB_ROOM)):
                self.hosting.count_waiting(waiting)
                self.hosting.say(words)
                self.hosting.show_cockpit()
                with self.subTest(width=width, waiting=waiting, shown="cockpit"):
                    wait_until(lambda: self._marked().startswith("STEER-IT"), "the bar to name the cockpit")
                for place in PLACES:
                    with self.subTest(width=width, waiting=waiting, shown=NAMES[place]):
                        self.hosting.show(handles[place])
                        wait_until(lambda: self._marked() == NAMES[place], f"the bar to name {NAMES[place]}")
                        self.assertIn(words, styled(self._screen()[-1])[0])
                        self.assertEqual([line for line in self._screen()[:-1] if "orchard-" in line], [])


class OneDock(Started):
    def _sessions(self) -> list[engine.Handle]:
        listed = [{"pid": self.stand_in.pid, "sessionId": f"id-{name}", "name": name, "cwd": str(self.workspace), "status": "idle", "kind": "background", "id": name} for name in NAMES]
        (self.root / "agents.json").write_text(json.dumps(listed))
        return [self.hosting.open(name, ["sleep", "600"], {}, key=f"claude:{name}") for name in NAMES]

    def _cockpit_pane(self) -> str:
        return self._engine("capture-pane", "-p", "-t", f"{self._engine('show-options', '-gqv', '@cockpit')}.0")

    def test_moving_across_50_sessions_in_the_cockpit_docks_once_when_the_selection_rests(self):
        program = "import sys; from pathlib import Path; from steer_it import engine, watch; watch.Rest.__init__.__defaults__ = (REST,); sys.exit(watch.run('', engine.TmuxEngine(Path(sys.argv[1]))))"
        self.hosting.start(["env", "-C", str(self.workspace), sys.executable, "-B", "-c", program.replace("REST", str(SLOWER_REST)), str(self.hosting.folder)])
        handles = self._sessions()
        self._attach_client()
        wait_until(lambda: "orchard-01" in self._cockpit_pane(), "the list")
        self._press("n")
        wait_until(lambda: "activity off" in self._cockpit_pane(), "the note after the answer")
        self._press("Space")
        wait_until(lambda: "activity off" not in self._cockpit_pane(), "the note to close")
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
        self.assertEqual(self._engine("show-options", "-gqv", "@docks"), "x")


if __name__ == "__main__":
    unittest.main()
