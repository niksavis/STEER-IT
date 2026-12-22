import json
import os
import shlex
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cells, cockpit, opening, tab_screen, watch
from steer_it.session import Group, Session, SourceError
from tests.test_cockpit import one
from tests.test_engine import wait_until
from tests.test_host_start import Started
from tests.test_session_view import framed

SCREENS = Path(__file__).parent / "fixtures" / "herdr"
MADE_UP = "ghp_" + "abcdefgh" + "ijklmnopqrst" + "uvwxyz012345"
RULE = "─" * 40
CONVERSATION = "The orchard has nine trees."


def plain(screen):
    return [cells.plain(line).rstrip() for line in tab_screen.safe(screen)]


class Safe(unittest.TestCase):
    def test_a_secret_is_masked_in_one_line_over_two_lines_and_in_a_box(self):
        screens = {
            "one line": f"key {MADE_UP} end",
            "two colours": f"key \x1b[31m{MADE_UP[:12]}\x1b[32m{MADE_UP[12:]}\x1b[0m end",
            "two lines": f"key {MADE_UP[:14]}\n  {MADE_UP[14:]} end",
            "a box": f"│ key {MADE_UP[:14]} │\n│ {MADE_UP[14:]} end │",
            "a name before it": "export ORCHARD_PASSWORD=plum7 end",
            "a header": "Authorization: Bearer plum7plum7 end",
        }
        for name, screen in screens.items():
            with self.subTest(name=name):
                shown = "\n".join(plain(screen))
                for piece in (MADE_UP[:12], MADE_UP[14:22], MADE_UP[-8:], "plum7"):
                    self.assertNotIn(piece, shown)
                self.assertIn("*", shown)
                self.assertTrue(shown.rstrip(" │").endswith("end"))
                self.assertEqual([len(line) for line in shown.split("\n")], [len(cells.plain(line)) for line in screen.split("\n")])

    def test_text_without_a_secret_keeps_its_words_and_colours(self):
        screen = f"\x1b[31mred\x1b[39m \x1b[1;4m{CONVERSATION}\x1b[22m still\x1b[0m\n\x1b[38;2;1;2;3;48;5;7mdeep\x1b[49m half"
        self.assertEqual(plain(screen), [f"red {CONVERSATION} still", "deep half"])
        first, second = tab_screen.safe(screen)
        self.assertIn("\x1b[31mred", first)
        self.assertIn(f"\x1b[1;4m{CONVERSATION}", first)
        self.assertIn("\x1b[4m still", first)
        self.assertIn("\x1b[38;2;1;2;3;48;5;7mdeep", second)
        self.assertIn("\x1b[38;2;1;2;3m half", second)

    def test_a_line_after_a_word_like_token_stays_a_line(self):
        self.assertEqual(plain(f"it used one more token\n{RULE}\n❯ next"), ["it used one more token", RULE, "❯ next"])

    def test_many_colours_without_a_reset_stay_small(self):
        screen = "\n".join("".join(f"\x1b[{30 + cell % 8}mx" for cell in range(100)) for _ in range(60))
        self.assertLess(sum(map(len, tab_screen.safe(screen))), 60 * 100 * 12)

    def test_a_grey_suggestion_is_not_shown_and_typed_text_is(self):
        for name, shown in (("claude-empty", "❯"), ("claude-empty-named", "❯"), ("claude-half-typed", "❯ please look at the")):
            with self.subTest(name=name):
                lines = plain((SCREENS / f"{name}.ansi").read_text())
                self.assertEqual([line for line in lines if line.startswith("❯")], [shown])

    def test_a_suggestion_on_two_lines_or_behind_the_cursor_is_not_shown(self):
        for box in ("❯ \x1b[7mT\x1b[0m\x1b[2mry the pears\x1b[0m", "❯ \x1b[2mTry the pears\n  and the plums\x1b[0m"):
            with self.subTest(box=box):
                lines = plain(f"{CONVERSATION}\n{RULE}\n{box}\n{RULE}\n\x1b[2mhint\x1b[0m")
                self.assertEqual([line for line in lines if line and line != RULE], [CONVERSATION, "❯", "hint"])


class Reading(unittest.TestCase):
    def reader(self, read):
        return tab_screen.TabScreen(read)

    def test_the_screen_shows_after_the_read_and_a_new_choice_drops_the_old_one(self):
        screens = {"w1:p1": "pear text", "w1:p2": "plum text"}
        reader = self.reader(lambda pane, session: screens[pane])
        self.assertEqual(reader.look("w1:p1", "pear"), [tab_screen.READING])
        wait_until(lambda: "pear text" in "".join(reader.look("w1:p1", "pear")), "the first screen")
        self.assertEqual(reader.look("w1:p2", "plum"), [tab_screen.READING])
        wait_until(lambda: "plum text" in "".join(reader.look("w1:p2", "plum")), "the second screen")
        reader.forget()
        self.assertIsNone(reader.lines)

    def test_a_read_that_hangs_never_blocks_a_look_and_starts_no_second_read(self):
        release, calls = threading.Event(), []
        self.addCleanup(release.set)

        def read(pane, session):
            calls.append(pane)
            release.wait(30)
            return "late"

        reader = self.reader(read)
        with mock.patch.object(tab_screen, "READ_EVERY", 0.0), mock.patch.object(tab_screen, "STALE_AFTER", 0.2):
            began = time.monotonic()
            for _ in range(20):
                reader.look("w1:p1", "pear")
            self.assertLess(time.monotonic() - began, 0.2)
            self.assertEqual(calls, ["w1:p1"])
            wait_until(lambda: reader.look("w1:p1", "pear") == [tab_screen.NO_ANSWER], "the word that no answer came")

    def test_a_pane_that_no_longer_holds_the_claude_session_is_not_read(self):
        for agents in (
            [],
            [{"pane_id": "w1:p1", "agent": "codex", "agent_session": {"value": "pear"}}],
            [{"pane_id": "w1:p1", "agent": "claude", "agent_session": {"value": "plum"}}],
            [{"pane_id": "w1:p2", "agent": "claude", "agent_session": {"value": "pear"}}],
        ):
            with self.subTest(agents=agents), mock.patch.object(tab_screen.herdr, "agents", return_value=agents), mock.patch.object(tab_screen.herdr, "screen") as screen:
                self.assertRaises(SourceError, tab_screen.read_claude, "w1:p1", "pear")
                screen.assert_not_called()


class Chosen(unittest.TestCase):
    def setUp(self):
        self.opener = opening.Opener(mock.Mock())
        self.opener.places = {f"id-{name}": (f"w1:t{number}", f"w1:p{number}") for number, name in enumerate(("fig", "kiwi", "plum"), 2)}
        self.looks = []
        self.opener.tab_screen = mock.Mock(look=lambda pane, session: self.looks.append(pane) or [CONVERSATION])
        for target, name, value in ((opening.herdr, "inside", True), (opening.consent, "read_sessions", True)):
            patched = mock.patch.object(target, name, return_value=value)
            setattr(self, name, patched.start())
            self.addCleanup(patched.stop)

    def test_only_the_selected_session_is_read(self):
        view = cockpit.View()
        view.tabs, view.outside = True, self.opener.outside
        sessions = [one("fig"), one("kiwi"), one("plum")]
        framed(view, sessions, self.opener.screen_of)
        view.choose(2)
        self.looks.clear()
        screen = framed(view, sessions, self.opener.screen_of)
        self.assertEqual(self.looks, ["w1:p3"])
        self.assertTrue(any(CONVERSATION in line.text for line in screen.lines))
        view.press("l", 0)
        self.looks.clear()
        framed(view, sessions, self.opener.screen_of)
        self.assertEqual(self.looks, [])

    def test_no_other_tool_no_ended_session_and_no_session_without_a_yes_is_read(self):
        self.assertTrue(self.opener.outside(one("fig")))
        self.assertFalse(self.opener.outside(Session(Group.IDLE, "codex", "fig", "orchard", "", None, id="id-fig")))
        self.assertFalse(self.opener.outside(Session(Group.STOPPED, "claude", "fig", "orchard", "", None, id="id-fig")))
        self.assertFalse(self.opener.outside(one("pear")))
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p2"}):
            self.assertFalse(self.opener.outside(one("fig")))
        self.read_sessions.return_value = False
        self.assertFalse(self.opener.outside(one("fig")))
        self.assertIsNone(opening.Opener().screen_of(one("fig"), 40, 10))
        self.assertEqual(self.looks, [])

    def test_the_note_shows_once(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            self.assertEqual([tab_screen.TabScreen().note() for _ in range(2)], [tab_screen.NOTE, ""])


class InTheCockpit(Started):
    def setUp(self):
        super().setUp()
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("read_sessions = true\n")
        self.calls, self.screen, self.hang = self.root / "herdr-calls", self.root / "screen", self.root / "hang"
        listed = [{"pid": os.getpid(), "sessionId": f"id-{name}", "name": name, "cwd": str(self.workspace), "status": "idle", "kind": "interactive"} for name in ("fig", "kiwi")]
        (self.root / "agents.json").write_text(json.dumps(listed))
        agents = {"result": {"agents": [{"agent": "claude", "tab_id": f"w1:t{number}", "pane_id": f"w1:p{number}", "agent_session": {"value": f"id-{name}"}} for number, name in ((2, "fig"), (3, "kiwi"))]}}
        tabs = {"result": {"tabs": [{"tab_id": f"w1:t{number}", "label": f"tab {number}"} for number in (1, 2, 3)]}}
        for name, answer in (("herdr-agents", agents), ("herdr-tabs", tabs)):
            (self.root / name).write_text(json.dumps(answer))
        self.screen.write_text(f"{CONVERSATION}\nkey {MADE_UP}\n{RULE}\n❯ \x1b[2mTry the pears\x1b[0m\n{RULE}\n")
        place = {name: shlex.quote(str(self.root / name)) for name in ("herdr-agents", "herdr-tabs", "screen", "hang", "herdr-calls")}
        self._program(
            "herdr",
            f'echo "$*" >> {place["herdr-calls"]}\ncase "$1 $2" in\n"agent list") /bin/cat {place["herdr-agents"]} ;;\n"tab list") /bin/cat {place["herdr-tabs"]} ;;\n"pane read") [ -e {place["hang"]} ] && exec sleep 30; /bin/cat {place["screen"]} ;;\nesac',
        )
        inside = mock.patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_TAB_ID": "w1:t1", "HERDR_PANE_ID": "w1:p1"})
        inside.start()
        self.addCleanup(inside.stop)

    def test_the_cockpit_shows_the_selected_tab_masked_reads_no_other_and_takes_keys_while_a_read_hangs(self):
        cockpit_window = self._cockpit_program()
        self._attach_client()
        self._outer("resize-window", "-t", "outer", "-x", "120", "-y", "50")
        look = lambda: self._engine("capture-pane", "-p", "-t", cockpit_window)
        wait_until(lambda: "The screen of a Herdr tab" in look(), "the note at the first use")
        for _ in range(8):
            time.sleep(watch.PREVIEW_EVERY / 2)
            self.assertIn("The screen of a Herdr tab", look())
        self._press("Space")
        wait_until(lambda: CONVERSATION in look() and "The screen of a Herdr tab" not in look(), "the screen of the first tab")
        shown = look()
        self.assertNotIn(MADE_UP[4:12], shown)
        self.assertNotIn("Try the pears", shown)
        self.assertIn("[l] timeline", shown)
        chosen = "fig" if "SELECTED 1  fig" in shown or "┌─ fig" in shown else "kiwi"
        other = {"fig": "w1:p3", "kiwi": "w1:p2"}[chosen]
        self.assertFalse(any(line.startswith(f"pane read {other}") for line in self.calls.read_text().splitlines()))
        self.hang.touch()
        time.sleep(tab_screen.READ_EVERY)
        began = time.monotonic()
        self._press("b")
        wait_until(lambda: "goals" in look().lower() and CONVERSATION not in look(), "the board while a read hangs")
        self.assertLess(time.monotonic() - began, 1.5)
        self._press("b")
        self._press("Tab")
        wait_until(lambda: any(line.startswith("agent focus") for line in self.calls.read_text().splitlines()), "Tab to go to the pane")
        verbs = {" ".join(line.split()[:2]) for line in self.calls.read_text().splitlines()}
        self.assertLessEqual(verbs, {"agent list", "tab list", "pane read", "agent focus"})
        kept = [path for path in self.state_home.rglob("*") if path.is_file() and CONVERSATION.encode() in path.read_bytes()]
        self.assertEqual(kept, [])


if __name__ == "__main__":
    unittest.main()
