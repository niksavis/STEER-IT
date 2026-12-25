import contextlib
import itertools
import json
import os
import signal
import string
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, consent, copilot, delivery, engine, herdr, keepalive, kept_tabs, opening, own_delivery, wake
from steer_it.session import Group, Kind, Session
from tests.test_engine import Hosting, wait_until

STANDIN = Path(__file__).parent / "standin_tool.py"
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
TOOLS = ("claude", "copilot", "codex")
WORDS = "please count the pears"
ATTACHED = "0a1b2c3d"
READERS = {"claude": claude.read_running, "codex": codex.without_herdr, "copilot": copilot.without_herdr}


class Typed(Hosting):
    def setUp(self):
        super().setUp()
        state = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")})
        state.start()
        self.addCleanup(state.stop)
        self.running: list[Session] = []
        for tool, reads in ((claude, "read_running"), (codex, "without_herdr"), (copilot, "without_herdr")):
            reader = mock.patch.object(tool, reads, side_effect=lambda name=tool.__name__.rpartition(".")[2]: [one for one in self.running if one.tool == name])
            reader.start()
            self.addCleanup(reader.stop)
        for place, name, given in ((codex, "writers", {"return_value": {}}), (delivery, "_deliver", {"side_effect": AssertionError("Herdr was asked")}), (claude, "session_ids", {"return_value": []}), (kept_tabs, "_held", {"return_value": {}})):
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


    def test_a_tool_that_starts_work_after_the_paste_still_gets_the_text(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "works-at-paste", tool)
                self.assertEqual(delivery.send(tool, WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_separator_in_the_old_text_is_no_name_of_a_session(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "separator-above", tool)
                self.assertEqual(delivery.send(tool, WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_link_in_the_footer_hides_no_word_from_tmux(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "linked", tool)
                self.assertEqual(delivery.send(tool, WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_session_with_an_unusual_name_gets_the_text(self):
        for name in ("pear-2", "груша", "a_b 3", "\N{PEAR} pear", "-", "p" * 40, " ".join("abcdefghijklmnop"), "#{pane_id},}", *(f"a{sign}b" for sign in string.punctuation)):
            with self.subTest(name=name):
                self.tool(name="odd", shown=name)
                self.running[-1] = replace(self.running[-1], name=name)
                self.assertEqual(delivery.send(name, WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])

    def test_codex_and_copilot_get_the_text_from_their_own_files_and_nobody_asks_herdr(self):
        home = self.root / "home"
        asked = mock.patch.object(herdr, "_call", side_effect=AssertionError("Herdr was asked"))
        busy = {"codex": {"type": "event_msg", "payload": {"type": "task_started"}}, "copilot": {"type": "assistant.turn_start"}}
        ready = {"codex": {"type": "event_msg", "payload": {"type": "task_complete"}}, "copilot": {"type": "assistant.turn_end"}}
        for tool in (codex, copilot):
            name = tool.__name__.rpartition(".")[2]
            handle = self.tool(name, name=name, listed=False)
            lock = home / "session-state" / f"s-{name}" / f"inuse.{self.pid}.lock"
            lock.parent.mkdir(parents=True)
            lock.touch()
            ran = home / "sessions" / "rollout-1-s-codex.jsonl" if name == "codex" else lock.with_name("events.jsonl")
            ran.parent.mkdir(exist_ok=True)
            with (
                self.subTest(tool=name), asked,
                mock.patch.dict(os.environ, {"HERDR_ENV": "1", "XDG_CONFIG_HOME": str(self.root / "config")}),
                mock.patch.object(tool, "without_herdr", READERS[name]),
                mock.patch.object(codex, "writers", return_value={"s-codex": self.pid} if name == "codex" else {}),
                mock.patch.object(copilot, "_home", return_value=home),
                mock.patch.object(codex, "_home", return_value=home),
                mock.patch.object(copilot, "_runs", side_effect=lambda one: name == "copilot" and one == lock),
            ):
                self.assertEqual([session.group for session in tool.without_herdr()], [Group.UNKNOWN])
                self.assertIn("steer activity on", delivery.send(f"s-{name}", WORDS).reason)
                self.assertEqual(self.got(), [])
                with mock.patch.object(consent, "read_sessions", return_value=True):
                    ran.write_text(json.dumps(busy[name]) + "\n")
                    self.assertIn("does not know if", delivery.send(f"s-{name}", WORDS).reason)
                    self.assertEqual(self.got(), [])
                    ran.write_text("".join(json.dumps(line) + "\n" for line in (busy[name], ready[name])))
                    self.assertEqual(delivery.send(f"s-{name}", WORDS).reason, "")
                    self.assertEqual(self.got(), [{"message": WORDS}])
                    ran.unlink()
                    self.assertEqual([session.group for session in tool.without_herdr()], [Group.IDLE if name == "codex" else Group.UNKNOWN])
                self.assertRaisesRegex(AssertionError, "Herdr was asked", tool.read)
            self.hosting.close(handle)


class NothingTyped(Typed):
    def test_a_log_that_nobody_can_read_to_its_end_is_no_sign_of_an_idle_session(self):
        logs = {
            codex: ({"type": "session_meta", "payload": {}}, {"type": "event_msg", "payload": {"type": "task_complete"}}, "{\"type\": \"event_msg\", \"payload\": {\"type\": \"task_sta"),
            copilot: ({"type": "session.start"}, {"type": "assistant.turn_end"}, "{\"type\": \"user.message\", \"data\": {\"con"),
        }
        for tool, (first, done, torn) in logs.items():
            log = self.root / f"{tool.__name__}.jsonl"
            begun, ended = f"{json.dumps(first)}\n", f"{json.dumps(first)}\n{json.dumps(done)}\n"
            for text, group in ((begun, Group.IDLE), (ended, Group.IDLE), ("", Group.UNKNOWN), (torn, Group.UNKNOWN), (begun + torn, Group.UNKNOWN), (ended + torn, Group.UNKNOWN)):
                with self.subTest(tool=tool.__name__, text=text):
                    log.write_text(text)
                    self.assertEqual(tool._state(log)[0], group)
            with self.subTest(tool=tool.__name__, text="not readable"):
                log.write_text(ended)
                with mock.patch.object(Path, "open", side_effect=PermissionError):
                    self.assertEqual(tool._state(log)[0], Group.UNKNOWN)

    def test_a_codex_tab_whose_threads_nobody_can_place_gets_nothing(self):
        self.tool("codex", listed=False, key="codex:name:pear", ends=(codex.ALONE,))
        lead, helper = (Session(Group.UNKNOWN, "codex", one, str(self.root), "", None, id=one) for one in ("lead", "helper"))
        self.running += [lead, helper]
        for reads in (True, False):
            with (
                self.subTest(reads=reads), mock.patch.object(consent, "read_sessions", return_value=reads),
                mock.patch.object(codex, "writers", return_value={"lead": self.pid, "helper": self.pid}),
            ):
                self.refused("does not know if")
                self.assertEqual(self.got(), [])
        with mock.patch.object(codex, "writers", side_effect=codex.SourceError("no answer")):
            self.refused("does not know if")
        self.assertEqual(self.got(), [])

    def test_a_session_whose_state_nobody_knows_gets_nothing(self):
        for tool in TOOLS:
            for reads in (True, False):
                with self.subTest(tool=tool, reads=reads), mock.patch.object(consent, "read_sessions", return_value=reads):
                    name = f"{tool}-{reads}"
                    self.tool(tool, name=name, group=Group.UNKNOWN)
                    result = delivery.send(name, WORDS)
                    self.assertEqual((result.state, self.got()), (delivery.NOT_SENT, []))
                    self.assertIn("does not know if", result.reason)
                    self.assertEqual("steer activity on" in result.reason, tool != "claude" and not reads)

    def test_a_menu_above_an_open_input_is_left_to_the_person(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool(tool, "menu-above", tool)
                self.refused("menu above its input", tool)
                self.assertEqual(self.got(), [])

    def test_a_line_of_work_above_the_input_counts(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                self.tool(tool, "works-above", tool)
                self.refused("works", tool)
                self.assertEqual(self.got(), [])

    def test_a_name_that_only_looks_like_the_other_gets_no_paste_and_no_enter(self):
        for wanted, shown in (("pear-1", "pear-21"), ("pear-1", "pear_1"), ("a.b", "a/b"), ("pear", "pears"), ("pear", "a pear"), (" ".join("abcdefghijklmnop"), " ".join("abcdefghijklmnoq"))):
            with self.subTest(wanted=wanted, shown=shown):
                handle = self.tool(name="odd", shown=shown)
                screen = self.hosting.screen(handle)
                box = own_delivery.read_box("claude", screen.lines)
                looked = replace(screen, lines=[line.replace(f" {shown} ", f" {wanted} ") for line in screen.lines])
                marks = own_delivery._marks(looked, replace(box, name=wanted))
                self.assertTrue(marks)
                self.assertFalse(self.hosting.paste(WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(screen, marks))
                self.assertEqual(self.got(), [])
                self.assertTrue(self.hosting.enter(screen, own_delivery._marks(screen, box)))

    def test_a_name_that_changes_after_the_last_look_gets_no_paste_and_no_enter(self):
        for shown in ("pear", ""):
            with self.subTest(shown=shown):
                handle = self.tool(shown=shown)
                screen = self.hosting.screen(handle)
                marks = own_delivery._marks(screen, own_delivery.read_box("claude", screen.lines))
                os.kill(self.pid, signal.SIGUSR2)
                wait_until(lambda: self.hosting.screen(handle).lines != screen.lines, "the other name")
                self.assertEqual(self.hosting.screen(handle).cursor, screen.cursor)
                self.assertFalse(self.hosting.paste(WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(screen, marks))
                self.assertEqual(self.got(), [])

    def test_another_program_in_the_tab_gets_no_paste_and_no_enter(self):
        handle = self.tool()
        screen = self.hosting.screen(handle)
        marks = own_delivery._marks(screen, own_delivery.read_box("claude", screen.lines))
        other = replace(screen, pid=screen.pid + 1)
        self.assertFalse(self.hosting.paste(WORDS, other, marks))
        self.assertFalse(self.hosting.enter(other, marks))
        self.assertTrue(own_delivery.read_box("claude", self.hosting.screen(handle).lines).empty)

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
                self.assertFalse(self.hosting.paste(WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(screen, marks))
                self.assertEqual(self.got(), [])

    def test_words_that_stand_higher_up_too_hide_no_dialog_before_enter(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                handle = self.tool(tool, "still-cursor", tool)
                enter = self.hosting.enter.__func__

                def opens(hosting: engine.TmuxEngine, seen: engine.Screen, marks: list[engine.Mark], handle: engine.Handle = handle) -> bool:
                    os.kill(self.pid, signal.SIGUSR1)
                    wait_until(lambda: hosting.screen(handle).lines != seen.lines, "the dialog")
                    return enter(hosting, seen, marks)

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
        self.assertIn('stands unsent in tab 1 of the cockpit, "pear"', result.reason)

    def test_a_letter_that_the_person_types_after_the_last_look_stays_alone(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                handle = self.tool(tool, name=tool)
                screen = self.hosting.screen(handle)
                marks = own_delivery._marks(screen, own_delivery.read_box(tool, screen.lines))
                self._engine("send-keys", "-t", handle, "x")
                wait_until(lambda: not own_delivery.read_box(tool, self.hosting.screen(handle).lines).empty, "the letter")
                self.assertFalse(self.hosting.paste(WORDS, screen, marks))
                self.assertFalse(self.hosting.enter(screen, marks))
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
        self.assertIn('stands unsent in tab 1 of the cockpit, "pear"', result.reason)

    def test_a_view_that_changes_to_another_session_at_enter_is_not_sent(self):
        self.attached(mode="switches-at-enter")
        self.background()
        result = delivery.send("pear", WORDS)
        self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))
        self.assertIn("another session", result.reason)

    def test_a_session_that_nobody_can_prove_after_enter_is_not_sent(self):
        enter = self.hosting.enter.__func__
        for tool in TOOLS:
            with self.subTest(tool=tool), mock.patch.object(own_delivery, "WITHIN", 1.0):
                self.tool(tool, name=tool)

                def enters(hosting: engine.TmuxEngine, *given: object, at: int = len(self.running) - 1) -> bool:
                    done = enter(hosting, *given)
                    self.running[at] = replace(self.running[at], id="s-other")
                    return done

                with mock.patch.object(engine.TmuxEngine, "enter", enters):
                    result = delivery.send(tool, WORDS)
                self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, [{"message": WORDS}]))
                self.assertIn("prove", result.reason)

    def test_a_text_that_makes_the_tool_ask_or_work_is_sent(self):
        enter = self.hosting.enter.__func__
        for group in (Group.WAITING, Group.WORKING, Group.UNKNOWN):
            with self.subTest(group=group):
                handle = self.tool()

                def enters(hosting: engine.TmuxEngine, *given: object, group: Group = group) -> bool:
                    done = enter(hosting, *given)
                    self.running[-1] = replace(self.running[-1], group=group)
                    return done

                with mock.patch.object(engine.TmuxEngine, "enter", enters):
                    self.assertEqual(delivery.send("pear", WORDS).reason, "")
                self.assertEqual(self.got(), [{"message": WORDS}])
                self.hosting.close(handle)
                self.running.clear()

    def test_a_session_that_the_view_of_another_shows_is_not_left_to_herdr(self):
        self.background()
        self.background("plum", "4e5f6a7b")
        for shown, mode, why in (("pear", "idle", "opened for another session"), ("plum", "permission", "cannot read")):
            with self.subTest(shown=shown):
                handle = self.attached(shown, attached="4e5f6a7b", mode=mode)
                self.refused(why)
                self.assertEqual(self.got(), [])
                self.hosting.close(handle)

    def test_a_background_session_that_no_tab_shows_is_left_to_herdr(self):
        self.background()
        self.background("plum", "4e5f6a7b")
        self.attached("plum", attached="4e5f6a7b")
        self.assertIsNone(own_delivery.find("pear"))

    def test_a_list_of_tabs_that_nobody_can_read_is_not_left_to_herdr(self):
        self.tool()
        for failure in (engine.EngineError("tmux list-windows failed"), subprocess.TimeoutExpired("tmux", 5)):
            with self.subTest(failure=failure), mock.patch.object(engine.TmuxEngine, "windows", side_effect=failure):
                self.refused("list of its tabs")
        self.assertEqual(self.got(), [])

    def test_a_tab_that_the_list_leaves_out_is_not_left_to_herdr(self):
        handle = self.tool()
        self.hosting._must("set-option", "-w", "-t", handle, engine.KEY_OPTION, "no key")
        self.assertNotIn(handle, [window.handle for window in self.hosting.windows()])
        self.refused("list of its tabs")
        self.assertEqual(self.got(), [])

    def test_an_engine_that_has_ended_shows_no_tab(self):
        self.tool()
        self.hosting.stop()
        wait_until(lambda: not self.hosting.running(), "the end of the engine")
        self.hosting.socket.touch()
        self.assertIsNone(own_delivery.find("pear"))

    def test_a_codex_tab_whose_files_nobody_can_read_gets_nothing(self):
        self.tool("codex", listed=False, key="codex:name:pear", ends=(codex.ALONE,))
        with mock.patch.object(codex, "without_herdr", side_effect=codex.SourceError("no answer")):
            self.refused("does not know if")
        self.assertEqual(self.got(), [])

    def test_the_text_leaves_no_copy_in_tmux(self):
        handle = self.tool()
        screen = self.hosting.screen(handle)
        marks = own_delivery._marks(screen, own_delivery.read_box("claude", screen.lines))
        tmux = self.hosting.tmux

        def stalls(*given: str, **options: object) -> subprocess.CompletedProcess[str]:
            done = tmux(*given, **options)
            if given[0] == "load-buffer":
                raise subprocess.TimeoutExpired("tmux", 5)
            return done

        with mock.patch.object(self.hosting, "tmux", stalls), self.assertRaises(subprocess.TimeoutExpired):
            self.hosting.paste(WORDS, screen, marks)
        self.assertEqual(self.hosting.tmux("list-buffers").stdout, "")

    def test_the_text_goes_to_the_pane_that_was_read(self):
        read = self.hosting.screen(self.tool())
        marks = own_delivery._marks(read, own_delivery.read_box("claude", read.lines))
        self.assertRegex(read.pane, "%[0-9]+")
        self.hosting._must("split-window", "-d", "-b", "-l", "4", "-t", read.pane, "sleep", "60")
        wait_until(lambda: self.hosting._must("display-message", "-p", "-t", read.pane, "#{pane_index}") == "1", "the other pane")
        now = replace(read, cursor=self.hosting._must("display-message", "-p", "-t", read.pane, engine.CURSOR))
        self.assertTrue(self.hosting.paste(WORDS, now, marks))
        wait_until(lambda: WORDS in self.hosting._must("capture-pane", "-p", "-t", read.pane), "the text")

    def test_a_codex_session_with_another_title_has_the_name_of_its_tab(self):
        self.tool("codex", key="codex:name:pear", ends=(codex.ALONE,))
        self.running[0] = replace(self.running[0], name="count the pears")
        self.assertEqual(delivery.send("pear", WORDS).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

    def test_a_view_of_an_older_session_of_the_same_name_gets_nothing(self):
        self.attached(key="claude:name:pear", attached="4e5f6a7b")
        self.background()
        self.refused("opened for another session")
        self.assertEqual(self.got(), [])

    def test_two_background_sessions_of_one_name_get_nothing(self):
        self.attached()
        session = self.background()
        self.background(attached="4e5f6a7b")
        for one in (None, session.id):
            with self.subTest(session=one):
                result = delivery.send("pear", WORDS, session=one)
                self.assertEqual((result.state, self.got()), (delivery.NOT_SENT, []))
                self.assertIn("2 running sessions have the name pear", result.reason)

    def test_a_running_claude_session_without_a_state_counts_too(self):
        self.tool(listed=False)
        entries = [
            {"name": "pear", "pid": self.pid, "sessionId": "s-one", "status": "idle", "kind": "interactive", "cwd": "/"},
            {"name": "pear", "pid": 1, "sessionId": "s-two", "kind": "interactive", "cwd": "/"},
        ]
        with mock.patch.object(claude, "read_running", READERS["claude"]), mock.patch.object(claude, "_entries", return_value=entries):
            self.assertEqual([session.id for session in claude.read()], ["s-one"])
            self.refused("2 running sessions have the name pear")
            entries.pop()
            self.assertEqual(delivery.send("pear", WORDS).reason, "")
        self.assertEqual(self.got(), [{"message": WORDS}])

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

    def test_a_tab_that_changes_its_session_after_the_paste_gets_no_enter(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.tool("claude", name=f"other-{tool}")
                self.tool(tool, name=tool)
                paste = self.hosting.paste.__func__

                def pastes(hosting: engine.TmuxEngine, *given: object) -> bool:
                    done = paste(hosting, *given)
                    self.running[-1] = replace(self.running[-1], id=f"s-other-{tool}")
                    return done

                with mock.patch.object(engine.TmuxEngine, "paste", pastes):
                    result = delivery.send(tool, WORDS)
                self.assertEqual((result.state, self.got()), (delivery.NOT_KNOWN, []))
                self.assertIn("another session runs", result.reason)
                self.assertRegex(result.reason, f'stands unsent in tab [0-9] of the cockpit, "{tool}"')

    def test_a_session_that_changes_while_the_other_tools_are_read_gets_nothing(self):
        for tool, other, reads in (("claude", codex, "without_herdr"), ("codex", claude, "read_running"), ("copilot", codex, "without_herdr")):
            with self.subTest(tool=tool):
                self.tool(tool, name=tool)
                target = own_delivery.find(tool)

                def changes(at: int = len(self.running) - 1) -> list[Session]:
                    self.running[at] = replace(self.running[at], id="s-other")
                    return []

                with mock.patch.object(other, reads, side_effect=changes), self.assertRaisesRegex(own_delivery.Refused, "another session runs"):
                    own_delivery.deliver(target, tool, WORDS)
                self.assertEqual(self.got(), [])

    def test_a_tab_that_shows_another_session_before_the_paste_gets_nothing(self):
        paste = self.hosting.paste.__func__
        for shown in ("pear", ""):
            with self.subTest(shown=shown):
                handle = self.tool(shown=shown)

                def switches(hosting: engine.TmuxEngine, text: str, seen: engine.Screen, marks: list[engine.Mark]) -> bool:
                    os.kill(self.pid, signal.SIGUSR2)
                    wait_until(lambda: hosting.screen(handle).lines != seen.lines, "the other session")
                    self.running[0] = replace(self.running[0], id="s-other")
                    return paste(hosting, text, seen, marks)

                with mock.patch.object(engine.TmuxEngine, "paste", switches):
                    self.assertEqual(delivery.send("pear", WORDS).state, delivery.NOT_SENT)
                self.assertEqual(self.got(), [])
                self.assertTrue(own_delivery.read_box("claude", self.hosting.screen(handle).lines).empty)
                self.hosting.close(handle)
                self.running.clear()

    def test_a_view_of_a_session_without_a_name_gets_nothing(self):
        self.attached("")
        session = self.background("")
        result = delivery.send("pear", WORDS, session=session.id)
        self.assertEqual((result.state, self.got()), (delivery.NOT_SENT, []))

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
                    above = own_delivery._above(engine.Screen("", path.read_text().split("\n"), False, "0x0"), box)
                    self.assertEqual(bool(own_delivery.MENU.search(above)), what == "menu")


if __name__ == "__main__":
    unittest.main()
