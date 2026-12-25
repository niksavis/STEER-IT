import contextlib
import itertools
import json
import os
import signal
import sys
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, copilot, delivery, engine, keepalive, own_delivery, wake
from steer_it.session import Group, Kind, Session
from tests.test_engine import Hosting, wait_until

STANDIN = Path(__file__).parent / "standin_tool.py"
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
TOOLS = ("claude", "copilot", "codex")
WORDS = "please count the pears"


class Typed(Hosting):
    def setUp(self):
        super().setUp()
        state = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")})
        state.start()
        self.addCleanup(state.stop)
        self.running: list[Session] = []
        for tool in (claude, codex, copilot):
            reader = mock.patch.object(tool, "read", side_effect=lambda name=tool.__name__.rpartition(".")[2]: [one for one in self.running if one.tool == name])
            reader.start()
            self.addCleanup(reader.stop)
        herdr = mock.patch.object(delivery, "_deliver", side_effect=AssertionError("Herdr was asked"))
        herdr.start()
        self.addCleanup(herdr.stop)
        self._cockpit()

    def tool(self, tool: str = "claude", mode: str = "idle", name: str = "pear", group: Group = Group.IDLE, listed: bool = True) -> engine.Handle:
        log = self.root / f"{name}-{len(list(self.root.glob('*.log')))}.log"
        handle = self.hosting.open(name, [sys.executable, "-B", str(STANDIN), tool, mode, str(log)], {})
        self.log = log
        wait_until(log.exists, "the stand-in to draw")
        self.pid = int(json.loads(log.read_text().splitlines()[0])["pid"])
        if listed:
            self.running.append(Session(group, tool, name, str(self.root), "", None, id=f"s-{log.stem}", pid=self.pid))
        return handle

    def got(self) -> list[dict[str, str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()[1:]]

    def refused(self, why: str, to: str = "pear", text: str = WORDS) -> None:
        result = delivery.send(to, text)
        self.assertEqual(result.state, delivery.NOT_SENT, result.reason)
        self.assertIn(why, result.reason)


class ToEachTool(Typed):
    def test_a_text_reaches_each_tool_as_one_message(self):
        for tool in TOOLS:
            for text in (WORDS, "count the pears\nthen the plums\nthen stop", "x" * 200, "say \"it's\" $HOME #{pane_id}; and - no more"):
                with self.subTest(tool=tool, text=text[:20]):
                    handle = self.tool(tool, name=f"{tool}-{len(text)}")
                    result = delivery.send(f"{tool}-{len(text)}", text)
                    self.assertEqual((result.reason, result.tool, result.pane), ("", tool, handle))
                    self.assertEqual(self.got(), [{"message": text}])

    def test_a_long_text_that_the_tool_folds_is_sent_whole(self):
        for tool in ("claude", "copilot"):
            with self.subTest(tool=tool):
                self.tool(tool, "folds", name=tool)
                text = "\n".join(f"line {number}" for number in range(60))
                self.assertEqual(delivery.send(tool, text).reason, "")
                self.assertEqual(self.got(), [{"message": text}])

    def test_the_part_for_claude_reaches_no_other_tool(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, name=tool)
                self.assertEqual(delivery.send(tool, WORDS, for_claude="\nprivate goal").reason, "")
                self.assertEqual(self.got(), [{"message": WORDS + ("\nprivate goal" if tool == "claude" else "")}])

    def test_control_letters_never_reach_the_tool(self):
        self.tool()
        self.assertEqual(delivery.send("pear", "one\x1b[201~\rtwo\x03 three").reason, "")
        self.assertEqual(self.got(), [{"message": "one[201~\ntwo three"}])


class NothingTyped(Typed):
    def test_a_dialog_gets_no_key(self):
        for tool in TOOLS:
            for mode in ("permission", "permission-over-box"):
                with self.subTest(tool=tool, mode=mode):
                    name = f"{tool}-{mode}"
                    self.tool(tool, mode, name)
                    self.refused("only the person answers", name)
                    self.assertEqual(self.got(), [])

    def test_a_dialog_that_opens_after_the_paste_gets_no_enter(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "permission-at-paste", tool)
                result = delivery.send(tool, WORDS)
                self.assertEqual(result.state, delivery.NOT_KNOWN)
                self.assertIn("pressed no Enter", result.reason)
                self.assertEqual(self.got(), [])

    def test_a_dialog_that_opens_after_the_last_look_gets_no_paste_and_no_enter(self):
        for tool, mode in itertools.product(TOOLS, ("idle", "still-cursor")):
            with self.subTest(tool=tool, mode=mode):
                handle = self.tool(tool, mode, f"{tool}-{mode}")
                screen = self.hosting.screen(handle)
                box = own_delivery.read_box(tool, screen.lines)
                marks = own_delivery._marks(screen, box)
                os.kill(self.pid, signal.SIGUSR1)
                wait_until(lambda: self.hosting.screen(handle).lines != screen.lines, "the dialog")
                self.assertFalse(self.hosting.paste(handle, WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(handle, screen, marks))
                self.assertEqual(self.got(), [])

    def test_a_letter_that_the_person_types_after_the_last_look_stays_alone(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                handle = self.tool(tool, name=tool)
                screen = self.hosting.screen(handle)
                marks = own_delivery._marks(screen, own_delivery.read_box(tool, screen.lines))
                self._engine("send-keys", "-t", handle, "x")
                wait_until(lambda: not own_delivery.read_box(tool, self.hosting.screen(handle).lines).empty, "the letter")
                self.assertFalse(self.hosting.paste(handle, WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(handle, screen, marks))
                self.assertEqual(self.got(), [])
                self.assertEqual(own_delivery.read_box(tool, self.hosting.screen(handle).lines).text, "x")

    def test_typed_text_and_work_are_left_alone(self):
        for tool in TOOLS:
            for mode, why in (("typed", "holds text"), ("works", "works")):
                with self.subTest(tool=tool, mode=mode):
                    name = f"{tool}-{mode}"
                    self.tool(tool, mode, name)
                    self.refused(why, name)
                    self.assertEqual(self.got(), [])

    def test_a_session_that_waits_or_works_by_its_own_file_is_refused(self):
        for group, why in ((Group.WAITING, "waits for the person"), (Group.WORKING, "works")):
            with self.subTest(group=group):
                self.tool(name=group.name.lower(), group=group)
                self.refused(why, group.name.lower())
                self.assertEqual(self.got(), [])

    def test_a_text_that_the_tool_reads_as_a_command_is_refused(self):
        self.tool()
        for text in ("!rm notes", "/clear", " #note", "&job", "@file", "$skill"):
            with self.subTest(text=text):
                self.refused("would read it as a command", text=text)
        self.refused("the text is empty", text=" \n")
        self.assertEqual(self.got(), [])

    def test_a_tab_that_the_person_scrolls_is_left_alone(self):
        handle = self.tool()
        self._engine("copy-mode", "-t", handle)
        self.refused("the person scrolls")
        self.assertEqual(self.got(), [])

    def test_a_text_that_the_tool_does_not_show_gets_no_enter(self):
        self.tool(mode="drops")
        with mock.patch.object(own_delivery, "WITHIN", 0.5):
            result = delivery.send("pear", WORDS)
        self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))

    def test_two_senders_do_not_type_at_the_same_time(self):
        self.tool()
        with own_delivery._alone(own_delivery.find("pear")):
            self.refused("another STEER-IT types")
        self.assertEqual(self.got(), [])


class WhoGetsIt(Typed):
    def test_two_running_sessions_of_one_name_get_nothing_without_an_id(self):
        self.tool()
        self.tool("copilot")
        self.refused("2 running sessions have the name pear")
        self.assertEqual(delivery.send("pear", WORDS, session=self.running[1].id).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_finished_session_of_the_same_name_does_not_count(self):
        self.tool()
        self.running.append(Session(Group.STOPPED, "claude", "pear", "", "", None, id="s-old"))
        self.running.append(Session(Group.IDLE, "claude", "pear", "", "", None, id="s-saved", kind=Kind.STARTED))
        self.assertEqual(delivery.send("pear", WORDS).reason, "")

    def test_a_session_that_no_tab_shows_is_left_to_herdr(self):
        self.tool(name="plum")
        self.assertIsNone(own_delivery.find("pear"))
        self.assertFalse(own_delivery.hosts("s-gone"))
        self.assertTrue(own_delivery.hosts(self.running[0].id))

    def test_a_codex_tab_without_a_session_yet_is_found_by_its_tab_name(self):
        self.tool("codex", listed=False)
        self.assertEqual(delivery.send("pear", WORDS).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

    def test_no_engine_starts_when_none_runs(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root / "none")}), contextlib.suppress(engine.EngineError):
            self.assertIsNone(own_delivery.find("pear"))
        self.assertFalse((self.root / "none").exists())


class FromTheOtherSenders(Typed):
    def test_the_keepalive_ping_reaches_the_tab(self):
        self.tool()
        (session,) = self.running
        self.assertEqual(keepalive._send([session]), ([session], []))
        self.assertEqual(self.got(), [{"message": keepalive.TEXT}])

    def test_the_wake_of_the_overseer_reaches_the_tab(self):
        handle = self.tool()
        (session,) = self.running
        seat = {"session": session.id, "lease_until": "2027-01-01T00:00:00+00:00"}
        entry = {"name": session.name, "pid": session.pid, "sessionId": session.id}
        with mock.patch.object(wake.seat, "read", return_value=seat), mock.patch.object(claude, "_entries", return_value=[entry]):
            self.assertEqual(wake._wake(session.id), (f"wake sent to STEER-IT tab {handle}: {wake.TICK!r}", True))
        self.assertEqual(self.got(), [{"message": wake.TICK}])


class RealScreens(unittest.TestCase):
    def test_each_recorded_screen_reads_as_what_it_was(self):
        for path in sorted(FIXTURES.glob("*.ansi")):
            tool, _, what = path.stem.partition("-")
            with self.subTest(screen=path.stem):
                box = own_delivery.read_box(tool, path.read_text().split("\n"))
                if what in ("permission", "question", "approval", "trust"):
                    self.assertIsNone(box)
                else:
                    self.assertEqual(box.empty, what != "half-typed")


if __name__ == "__main__":
    unittest.main()
