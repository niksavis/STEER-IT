import contextlib
import itertools
import json
import os
import signal
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, copilot, delivery, engine, keepalive, kept_tabs, opening, own_delivery, wake
from steer_it.session import Group, Kind, Session
from tests.test_engine import Hosting, wait_until

STANDIN = Path(__file__).parent / "standin_tool.py"
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
TOOLS = ("claude", "copilot", "codex")
WORDS = "please count the pears"
ATTACHED = "0a1b2c3d"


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
        for place, name, given in ((delivery, "_deliver", {"side_effect": AssertionError("Herdr was asked")}), (claude, "session_ids", {"return_value": []}), (kept_tabs, "_held", {"return_value": {}})):
            patch = mock.patch.object(place, name, **given)
            patch.start()
            self.addCleanup(patch.stop)
        self._cockpit()

    def tool(self, tool: str = "claude", mode: str = "idle", name: str = "pear", group: Group = Group.IDLE, listed: bool = True, key: str = "", shown: str = "", ends: tuple[str, ...] = ()) -> engine.Handle:
        log = self.root / f"{name}-{len(list(self.root.glob('*.log')))}.log"
        handle = self.hosting.open(name, [sys.executable, "-B", str(STANDIN), tool, mode, str(log), shown, *ends], {}, key)
        self.log = log
        wait_until(log.exists, "the stand-in to draw")
        self.pid = int(json.loads(log.read_text().splitlines()[0])["pid"])
        if listed:
            self.running.append(Session(group, tool, name, str(self.root), "", None, id=f"s-{log.stem}", pid=self.pid))
        return handle

    def attached(self, shown: str = "pear", key: str = f"claude:{ATTACHED}", attached: str = ATTACHED, mode: str = "idle") -> engine.Handle:
        return self.tool(mode=mode, listed=False, key=key, shown=shown, ends=("claude", "attach", attached))

    def background(self, name: str = "pear", attached: str = ATTACHED, group: Group = Group.IDLE) -> Session:
        session = Session(group, "claude", name, str(self.root), "", None, id=f"{attached}-1", pid=os.getpid(), attach_id=attached, kind=Kind.BACKGROUND)
        self.running.append(session)
        return session

    def got(self) -> list[dict[str, str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()[1:]]

    def refused(self, why: str, to: str = "pear", text: str = WORDS) -> None:
        result = delivery.send(to, text)
        self.assertEqual(result.state, delivery.NOT_SENT, result.reason)
        self.assertIn(why, result.reason)


class ToEachTool(Typed):
    def test_a_text_reaches_each_tool_as_one_message(self):
        for tool in TOOLS:
            for text in (WORDS, "count the pears\nthen the plums\nthen stop", "x" * 200, "1-" * 25 + "\n" + "1-" * 30, "say \"it's\" $HOME #{pane_id}; and - no more"):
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

    def test_words_that_stand_higher_up_too_hide_no_dialog_before_enter(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "still-cursor", tool)
                enter = self.hosting.enter.__func__

                def opens(hosting: engine.TmuxEngine, handle: engine.Handle, seen: engine.Screen, marks: list[engine.Mark]) -> bool:
                    os.kill(self.pid, signal.SIGUSR1)
                    wait_until(lambda: hosting.screen(handle).lines != seen.lines, "the dialog")
                    return enter(hosting, handle, seen, marks)

                with mock.patch.object(engine.TmuxEngine, "enter", opens):
                    result = delivery.send(tool, WORDS)
                self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))
                self.assertIn("pressed no Enter", result.reason)

    def test_a_footer_that_stands_higher_up_too_gets_nothing(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "footer-twice", tool)
                self.refused("cannot see if a dialog opens", tool)
                self.assertEqual(self.got(), [])

    def test_the_sender_reads_that_the_text_stands_there_unsent(self):
        self.tool(mode="box-and-dialog-at-paste")
        result = delivery.send("pear", WORDS)
        self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))
        self.assertIn("stands unsent in the input of pear", result.reason)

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
        for key in ("", "codex:name:pear"):
            with self.subTest(key=key):
                handle = self.tool("codex", listed=False, key=key, ends=(codex.ALONE,))
                self.assertEqual(delivery.send("pear", WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])
                self.hosting.close(handle)

    def test_the_name_of_a_tab_counts_only_while_its_own_process_is_codex(self):
        self.tool("codex", listed=False, key="codex:name:pear")
        self.assertIsNone(own_delivery.find("pear"))

    def test_a_tab_started_for_one_session_gives_nothing_to_another(self):
        for tool in ("claude", "copilot"):
            with self.subTest(tool=tool):
                self.tool(tool, name="plum", key=opening.started_key(tool, "pear"))
                self.assertIsNone(own_delivery.find("pear"))
                self.assertEqual(delivery.send("pear", WORDS).state, delivery.NOT_SENT)
                self.assertEqual(self.got(), [])

    def test_a_tab_whose_session_no_longer_runs_gets_nothing(self):
        for tool in ("claude", "copilot"):
            with self.subTest(tool=tool):
                self.tool(tool, listed=False, key=opening.started_key(tool, "pear"))
                self.assertEqual(delivery.send("pear", WORDS).state, delivery.NOT_SENT)
                self.assertEqual(self.got(), [])

    def test_a_background_session_gets_the_text_in_the_tab_that_shows_it(self):
        for key in ("claude:name:pear", f"claude:{ATTACHED}"):
            with self.subTest(key=key):
                handle = self.attached(key=key)
                session = self.background()
                self.assertTrue(own_delivery.hosts(session.id))
                for one in (None, session.id):
                    result = delivery.send("pear", WORDS, session=one)
                    self.assertEqual((result.reason, result.session), ("", session.id))
                self.assertEqual(self.got(), [{"message": WORDS}] * 2)
                self.hosting.close(handle)
                self.running.clear()

    def test_a_view_that_shows_another_session_gets_nothing(self):
        session = self.background()
        self.background("plum", "4e5f6a7b")
        for shown in ("plum", ""):
            with self.subTest(shown=shown):
                handle = self.attached(shown)
                for one in (None, session.id):
                    result = delivery.send("pear", WORDS, session=one)
                    self.assertEqual((result.state, self.got()), (delivery.NOT_SENT, []))
                    self.assertIn("does not show the name pear", result.reason)
                self.hosting.close(handle)

    def test_a_view_that_changes_to_another_session_after_the_paste_gets_no_enter(self):
        self.attached(mode="switches-at-paste")
        self.background()
        result = delivery.send("pear", WORDS)
        self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))
        self.assertIn("does not show the name pear", result.reason)
        self.assertIn("may be typed", result.reason)

    def test_a_codex_session_with_another_title_has_the_name_of_its_tab(self):
        self.tool("codex", key="codex:name:pear", ends=(codex.ALONE,))
        self.running[0] = replace(self.running[0], name="count the pears")
        self.assertEqual(delivery.send("pear", WORDS).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_view_of_an_older_session_of_the_same_name_gets_nothing(self):
        self.attached(key="claude:name:pear", attached="4e5f6a7b")
        self.background()
        self.assertIsNone(own_delivery.find("pear"))

    def test_two_background_sessions_of_one_name_get_nothing(self):
        self.attached()
        session = self.background()
        self.background(attached="4e5f6a7b")
        for one in (None, session.id):
            with self.subTest(session=one):
                result = delivery.send("pear", WORDS, session=one)
                self.assertEqual((result.state, self.got()), (delivery.NOT_SENT, []))
                self.assertIn("2 running sessions have the name pear", result.reason)

    def test_two_sessions_of_one_process_get_nothing(self):
        self.tool("codex")
        self.running.append(replace(self.running[0], name="plum", id="s-other"))
        self.refused("2 sessions run in the tab of pear")
        self.assertEqual(self.got(), [])

    def test_a_copilot_session_has_the_name_from_its_start(self):
        self.tool("copilot", name="a title")
        with mock.patch.object(copilot, "started", return_value={self.running[0].id: "pear"}):
            self.assertEqual(delivery.send("pear", WORDS).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_tab_that_changes_its_session_before_the_paste_gets_nothing(self):
        self.tool()
        target = own_delivery.find("pear")
        self.running[0] = replace(self.running[0], id="s-other")
        with self.assertRaisesRegex(own_delivery.Refused, "another session runs"):
            own_delivery.deliver(target, "pear", WORDS)
        self.running[0] = replace(self.running[0], id=target.session, group=Group.WORKING)
        with self.assertRaisesRegex(own_delivery.Refused, "works"):
            own_delivery.deliver(target, "pear", WORDS)
        self.assertEqual(self.got(), [])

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
