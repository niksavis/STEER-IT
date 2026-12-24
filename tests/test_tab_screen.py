import json
import os
import random
import re
import shlex
import string
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cells, cockpit, live, opening, tab_screen, watch
from steer_it.session import Group, Session, SourceError
from tests.test_cockpit import one
from tests.test_engine import wait_until
from tests.test_host_start import Started
from tests.test_session_view import opened_screen

SCREENS = Path(__file__).parent / "fixtures" / "herdr"
MADE_UP = "ghp_" + "abcdefgh" + "ijklmnopqrst" + "uvwxyz012345"
RULE = "─" * 40
CONVERSATION = "The orchard has nine trees."
NOTE_TITLE = tab_screen.TITLE.upper()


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

    def test_the_end_of_a_wrapped_secret_is_masked_below_a_line_that_ends_in_a_letter(self):
        screens = (
            "This is the key\nsk-ant-made-up-plum-pear-\nfigs-kiwi-lime-date",
            "│ use this key    │\n│ ghp_abcdefghijk │\n│ figs-kiwi-limed │",
            "▎ use this key\n▎ ghp_abcdefghijk\n▎ figs-kiwi-limed",
            "run it --password\nplum-pear-orch-kiwi-\nfigs-lime-orch",
            "the token\npassword\nplum-pear-orch-kiwi-\nfigs-lime-orch",
            "a token password plum-pear-orch-kiwi-\nfigs-lime-orch",
            "the password\n  ⎿ plum-pear-orch-kiwi-\n    figs-lime-orch",
            "mysql -h orchard \\\n  -u fig \\\n  -pplum-pear-figs-\n  kiwi-lime-date",
            "12  -u fig:plum-pear-\n13  figs-kiwi-lime",
            "7  mysql -h orchard \\\n8    -u fig \\\n9    -pplum-pear-figs-\n10   kiwi-lime-date",
            "12 + ghp_abcdefghijk\n   + figs-kiwi-limed",
            "12 +ghp_abcdefghijk\n13 +figs-kiwi-limed",
            "> ghp_abcdefghijk\n> figs-kiwi-limed",
            "# ghp_abcdefghijk\n# figs-kiwi-limed",
            "  7→ghp_abcdefghijk\n  8→figs-kiwi-limed",
            "7  ghp_abcdefghijk\n8  figs-kiwi-limed",
        )
        for screen in screens:
            with self.subTest(screen=screen):
                last = plain(screen)[-1]
                self.assertNotRegex(last, "[a-z]")
                self.assertIn("*", last)

    def test_no_row_of_a_long_wrapped_key_shows(self):
        chosen = random.Random(7)
        for columns in (60, 80, 100):
            for _ in range(20):
                key = "sk-ant-api03-" + "".join(chosen.choices(string.ascii_letters + string.digits + "-_", k=108))
                rows = [key[start : start + columns] for start in range(0, len(key), columns)]
                with self.subTest(columns=columns, key=key):
                    self.assertEqual({character for row in plain("\n".join(["here is the key", *rows]))[1:] for character in row}, {"*"})

    def test_a_blank_row_ends_a_secret(self):
        self.assertEqual(plain("sk-ant-made-up-plum\n\nfigs and pears"), ["*" * 19, "", "figs and pears"])

    def test_a_long_random_word_is_masked(self):
        self.assertEqual(plain("use aB3dE6gH9jK2mN5pQ8sT1v now"), [f"use {'*' * 22} now"])

    def test_a_tab_or_a_wide_space_still_parts_a_name_from_its_value(self):
        for space in ("\t", chr(0x3000), chr(0x2003)):
            with self.subTest(space=space):
                self.assertNotIn("plum7", plain(f"password{space}plum7plum7")[0])

    def test_a_password_that_a_sentence_names_shows_in_no_row(self):
        for screen in ("● The password is:\n\n  plum7shed", "● The password is plum7shed", "● Here is the password for the shed:\n  plum7shed", "│ The password is: │\n│                  │\n│ plum7shed        │", "The password is:\n┌───────────┐\n│ plum7shed │\n└───────────┘", "● Here is the password for the\n  shed:\n\n  plum7shed"):
            with self.subTest(screen=screen):
                self.assertIn("plum7shed", screen)
                self.assertNotIn("plum7shed", "\n".join(plain(screen)))

    def test_a_full_screen_without_a_blank_row_is_ready_before_the_next_read(self):
        screen = "\n".join(("orchard token " * 15)[:200] for _ in range(60))
        began = time.monotonic()
        tab_screen.safe(screen)
        self.assertLess(time.monotonic() - began, tab_screen.READ_EVERY)

    def test_the_rule_for_sentences_reads_a_block_of_rows_a_few_times_and_not_once_for_each_row(self):
        screen = "\n".join(f" {number} + the token is x" for number in range(60))
        with mock.patch.object(tab_screen.masking, "named", wraps=tab_screen.masking.named) as named:
            tab_screen.safe(screen)
        self.assertIn(named.call_count, range(1, 10))

    def test_typed_text_stays_with_the_cursor_on_it_and_a_suggestion_beside_it_goes(self):
        for box, shown in (("❯ \x1b[7mp\x1b[0m", "❯ p"), ("❯ pe\x1b[7ma\x1b[0m", "❯ pea"), ("❯ pears\x1b[7m \x1b[0m\x1b[2mand plums\x1b[0m", "❯ pears")):
            with self.subTest(box=box):
                self.assertEqual(plain(f"{CONVERSATION}\n{RULE}\n{box}\n{RULE}")[2], shown)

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

    def test_a_read_that_ends_after_a_new_choice_shows_nothing_of_the_old_one(self):
        release, done = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def read(pane, session):
            if session == "pear":
                release.wait(30)
                done.set()
            return f"text of {session}"

        reader = self.reader(read)
        reader.look("w1:p1", "pear")
        reader.look("w1:p2", "plum")
        release.set()
        self.assertTrue(done.wait(10))
        wait_until(lambda: not reader.busy, "the end of the old read")
        self.assertNotIn("pear", "".join(reader.look("w1:p2", "plum")))

    def test_a_screen_is_read_once_in_a_second(self):
        calls = []
        reader = self.reader(lambda pane, session: calls.append(pane) or "text")
        now = time.monotonic()
        for after, reads in ((0, 1), (0.5, 1), (0.9, 1), (1.1, 2)):
            with self.subTest(after=after):
                with mock.patch.object(tab_screen.time, "monotonic", return_value=now + after):
                    reader.look("w1:p1", "pear")
                wait_until(lambda: not reader.busy, "the end of the read")
                self.assertEqual(len(calls), reads)

    def test_nothing_is_read_while_the_note_waits(self):
        calls = []
        reader = self.reader(lambda pane, session: calls.append(pane) or "text")
        reader.paused = True
        self.assertEqual(reader.look("w1:p1", "pear"), [tab_screen.READING])
        self.assertEqual((calls, reader.busy), ([], False))

    def test_a_first_look_after_a_long_note_does_not_blame_herdr(self):
        release, now = threading.Event(), time.monotonic()
        self.addCleanup(release.set)
        reader = self.reader(lambda pane, session: release.wait(30) and "later")
        reader.paused = True
        for after in range(0, 60, 2):
            with mock.patch.object(tab_screen.time, "monotonic", return_value=now + after):
                reader.look("w1:p1", "pear")
        reader.paused = False
        with mock.patch.object(tab_screen.time, "monotonic", return_value=now + 59):
            self.assertEqual(reader.look("w1:p1", "pear"), [tab_screen.READING])

    def test_a_read_with_an_unusable_answer_says_so_and_the_next_one_can_start(self):
        for error in (SourceError("no"), OSError(), ValueError(), KeyError("pane_id"), TypeError()):
            with self.subTest(error=error):
                reader = self.reader(mock.Mock(side_effect=error))
                reader.look("w1:p1", "pear")
                wait_until(lambda: not reader.busy, "the end of the read")
                self.assertEqual(reader.look("w1:p1", "pear"), [tab_screen.NO_ANSWER])

    def test_a_pane_is_not_read_when_the_choice_or_the_yes_is_gone_after_the_check(self):
        agents = [{"pane_id": "w1:p1", "agent": "claude", "agent_session": {"value": "pear"}}]
        for name, wanted, yes, reads in (("still wanted", ("w1:p1", "pear"), True, 1), ("another choice", ("", ""), True, 0), ("turned off", ("w1:p1", "pear"), False, 0)):
            with (
                self.subTest(name=name),
                mock.patch.object(tab_screen.consent, "read_sessions", return_value=yes),
                mock.patch.object(tab_screen.herdr, "agents", return_value=agents),
                mock.patch.object(tab_screen.herdr, "screen", return_value="text") as screen,
            ):
                reader = tab_screen.TabScreen()
                reader.wanted = wanted
                reader._read("w1:p1", "pear")
                self.assertEqual(screen.call_count, reads)

    def test_a_look_after_a_pause_does_not_blame_herdr(self):
        release = threading.Event()
        self.addCleanup(release.set)
        reader = self.reader(lambda pane, session: "first text")
        reader.look("w1:p1", "pear")
        wait_until(lambda: "first text" in "".join(reader.look("w1:p1", "pear")), "the first screen")
        reader.read = lambda pane, session: release.wait(30) and "later"
        with mock.patch.object(tab_screen.time, "monotonic", return_value=time.monotonic() + 60):
            self.assertNotEqual(reader.look("w1:p1", "pear"), [tab_screen.NO_ANSWER])

    def test_a_pane_that_changes_hands_during_the_read_is_not_shown(self):
        held = lambda session: [{"pane_id": "w1:p1", "agent": "claude", "agent_session": {"value": session}}]
        with mock.patch.object(tab_screen.herdr, "agents", side_effect=[held("pear"), held("plum")]), mock.patch.object(tab_screen.herdr, "screen", return_value="text of plum"):
            self.assertRaises(SourceError, tab_screen.read_claude, "w1:p1", "pear")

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
        opened_screen(view, sessions, self.opener.screen_of)
        view.choose(2)
        self.looks.clear()
        screen = opened_screen(view, sessions, self.opener.screen_of)
        self.assertEqual(self.looks, ["w1:p3"])
        self.assertTrue(any(CONVERSATION in line.text for line in screen.lines))
        self.looks.clear()
        opened_screen(view, sessions, self.opener.screen_of, fill=live.Feed(0.0), opened=False)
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

    def test_a_session_with_a_live_window_of_the_cockpit_is_not_read(self):
        for window, outside in ((None, True), (mock.Mock(ended=True), True), (mock.Mock(ended=False), False)):
            with self.subTest(window=window), mock.patch.object(self.opener, "_window", return_value=window):
                self.assertEqual(self.opener.outside(one("fig")), outside)

    def test_the_text_is_dropped_when_another_session_is_shown(self):
        self.opener.screen_of(Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="id-pear"), 40, 10)
        self.opener.tab_screen.forget.assert_called_once()

    def test_the_note_waits_for_another_box_and_holds_the_read(self):
        chosen = mock.Mock(session=one("fig"))
        for popup, mode, named in (((), "", tab_screen.TITLE), (("Note", "text", ""), "", "Note"), ((), "stop", None)):
            with self.subTest(popup=popup, mode=mode):
                self.opener.tab_screen = mock.Mock(note=lambda: "text")
                starter = mock.Mock(popup=popup, mode=mode)
                watch._first_look(starter, self.opener, chosen)
                self.assertEqual(starter.popup[0] if starter.popup else None, named)
                self.assertTrue(self.opener.tab_screen.paused)
        self.opener.tab_screen = mock.Mock(note=lambda: "")
        for popup, paused in (((), False), ((tab_screen.TITLE, "text", ""), True)):
            with self.subTest(popup=popup):
                watch._first_look(mock.Mock(popup=popup, mode=""), self.opener, chosen)
                self.assertEqual(self.opener.tab_screen.paused, paused)

    def test_the_note_shows_until_a_person_closes_it(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            self.assertEqual([tab_screen.TabScreen().note() for _ in range(2)], [tab_screen.NOTE] * 2)
            tab_screen.TabScreen().closed()
            self.assertEqual(tab_screen.TabScreen().note(), "")
            self.assertEqual(tab_screen.state_folder().joinpath(tab_screen.NOTE_FILE).stat().st_mode & 0o777, 0o600)

    def test_the_note_file_follows_no_link(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder}):
            place, target = tab_screen.state_folder(), Path(folder) / "orchard"
            place.mkdir(parents=True)
            (place / tab_screen.NOTE_FILE).symlink_to(target)
            reader = tab_screen.TabScreen()
            reader.closed()
            self.assertFalse(target.exists())
            self.assertEqual(reader.note(), "")

    def test_only_a_in_this_box_turns_the_reads_off(self):
        for title, key, closed, off in ((tab_screen.TITLE, "a", 1, True), (tab_screen.TITLE, " ", 1, False), ("Note", "a", 0, False)):
            with self.subTest(title=title, key=key):
                self.opener.tab_screen = mock.Mock()
                starter = mock.Mock(popup=(title, "text", ""))
                self.assertEqual(watch._box_closed(starter, self.opener, key), off)
                self.assertEqual((starter.popup, self.opener.tab_screen.closed.call_count), ((), closed))

    def test_a_long_list_leaves_room_for_the_screen_of_a_herdr_tab(self):
        view = cockpit.View()
        view.tabs, view.outside = True, self.opener.outside
        screen = opened_screen(view, [one("fig"), *(one(f"tree {number}") for number in range(40))], self.opener.screen_of)
        self.assertTrue(any(CONVERSATION in line.text for line in screen.lines))


class InTheCockpit(Started):
    def setUp(self):
        super().setUp()
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("read_sessions = true\n")
        stand_in = subprocess.Popen(["/bin/sleep", "600"])
        self.addCleanup(stand_in.wait, 15)
        self.addCleanup(stand_in.kill)
        self.calls, self.screen, self.hang = self.root / "herdr-calls", self.root / "screen", self.root / "hang"
        listed = [{"pid": stand_in.pid, "sessionId": f"id-{name}", "name": name, "cwd": str(self.workspace), "status": "idle", "kind": "interactive"} for name in ("fig", "kiwi")]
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
        inside = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / ".config"), "HERDR_ENV": "1", "HERDR_TAB_ID": "w1:t1", "HERDR_PANE_ID": "w1:p1"})
        inside.start()
        self.addCleanup(inside.stop)

    def test_the_cockpit_shows_the_selected_tab_masked_reads_no_other_and_takes_keys_while_a_read_hangs(self):
        cockpit_window = self._cockpit_program()
        self._attach_client()
        self._outer("resize-window", "-t", "outer", "-x", "120", "-y", "50")
        look = lambda: self._engine("capture-pane", "-p", "-t", cockpit_window)
        wait_until(lambda: "[l] look" in look(), "the main view")
        self.assertNotIn(NOTE_TITLE, look())
        self._press("l")
        wait_until(lambda: NOTE_TITLE in look(), "the note at the first use")
        for _ in range(8):
            time.sleep(watch.PREVIEW_EVERY / 2)
            self.assertIn(NOTE_TITLE, look())
        self.assertNotIn("pane read", self.calls.read_text())
        self._press("l")
        wait_until(lambda: CONVERSATION in look() and NOTE_TITLE not in look(), "the screen of the first tab")
        shown = look()
        self.assertNotIn(MADE_UP[4:12], shown)
        self.assertNotIn("Try the pears", shown)
        title = re.search(r"\n╶─ SCREEN OF \d+  (fig|kiwi)  ", shown)
        self.assertIsNotNone(title, shown)
        self.assertRegex(shown, r"\[Esc\] front page[^\n]*\[Enter\] go to it")
        for key, page in (("b", "─ GOALS AND TASKS "), ("?", " ALL KEYS ")):
            self._press(key)
            wait_until(lambda page=page: page in look() and CONVERSATION not in look(), "a page over the screen")
            self.assertRegex(look(), r"\[Esc\] close, then front page")
            self._press("Escape")
            wait_until(lambda: CONVERSATION in look(), "the screen below the page")
            self.assertRegex(look(), r"\[Esc\] front page")
        chosen = title.group(1)
        other = {"fig": "w1:p3", "kiwi": "w1:p2"}[chosen]
        self.assertFalse(any(line.startswith(f"pane read {other}") for line in self.calls.read_text().splitlines()))
        self._press("s")
        wait_until(lambda: "─ NEW SESSION " in look() and CONVERSATION not in look(), "the start panel")
        time.sleep(watch.PREVIEW_EVERY)
        reads = self.calls.read_text().count("pane read")
        time.sleep(tab_screen.READ_EVERY * 1.5)
        self.assertEqual(self.calls.read_text().count("pane read"), reads)
        self._press("Escape")
        wait_until(lambda: CONVERSATION in look(), "the screen after the start panel")
        self.hang.touch()
        time.sleep(tab_screen.READ_EVERY)
        began = time.monotonic()
        self._press("b")
        wait_until(lambda: "─ GOALS AND TASKS " in look() and CONVERSATION not in look(), "the goals while a read hangs")
        self.assertLess(time.monotonic() - began, 1.5)
        self._press("b")
        self._press("Tab")
        wait_until(lambda: any(line.startswith("agent focus") for line in self.calls.read_text().splitlines()), "Tab to go to the pane")
        verbs = {" ".join(line.split()[:2]) for line in self.calls.read_text().splitlines()}
        self.assertLessEqual(verbs, {"agent list", "tab list", "pane read", "agent focus"})
        kept = [path for path in self.state_home.rglob("*") if path.is_file() and CONVERSATION.encode() in path.read_bytes()]
        self.assertEqual(kept, [])

    def test_a_in_the_note_turns_the_read_off_before_the_first_read(self):
        self._turned_off("read_sessions = true\n")

    def test_a_in_the_note_never_turns_the_read_on(self):
        self._turned_off("read_sessions = false\n")

    def _turned_off(self, meanwhile):
        cockpit_window = self._cockpit_program()
        self._attach_client()
        self._outer("resize-window", "-t", "outer", "-x", "120", "-y", "50")
        look = lambda: self._engine("capture-pane", "-p", "-t", cockpit_window)
        wait_until(lambda: "[l] look" in look(), "the main view")
        self._press("l")
        wait_until(lambda: NOTE_TITLE in look(), "the note at the first use")
        config = self.root / ".config" / "steer-it" / "config.toml"
        config.write_text(meanwhile)
        self._press("a")
        wait_until(lambda: NOTE_TITLE not in look(), "the end of the note")
        wait_until(lambda: "read_sessions = false" in config.read_text(), "the choice in the config file")
        time.sleep(tab_screen.READ_EVERY * 1.5)
        self.assertIn("read_sessions = false", config.read_text())
        self.assertNotIn("pane read", self.calls.read_text())


if __name__ == "__main__":
    unittest.main()
