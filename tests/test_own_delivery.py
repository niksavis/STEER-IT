import json
import os
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import claude, engine, goal_yes, host_tab, own_delivery, own_prompt, own_proof, person_answer, person_box, person_give, processes, up_tab
from steer_it.person_answer import CHOSEN, REMOVED, WORDS
from steer_it.person_box import DECIDE, Task
from steer_it.session import Group, Kind, Session, SourceError
from tests.test_engine import wait_until
from tests.test_person_answer import Answers
from tests.test_person_box import FIG

NAME = "fig"
WIDE = 80
WINDOW = engine.Handle("fig-tab")
DELETE = Task(DECIDE, "May I remove the scratch folder?", options=("go", "not now"), commands=("rm -r /tmp/plum", "echo done"))
HOSTILE = Task(DECIDE, "Look\r/exit\r\n\x1b[A\x03 @/etc/hosts\n!ls \u202e\ufe0f", options=("go\r1\r", "no"), commands=("printf 'a\\n' ; ls;",))


class Room:
    def __init__(self):
        self.status, self.line, self.entered, self.pieces = "idle", "", [], []
        self.dialog = self.front = self.beside = self.in_keys = False
        self.shows, self.said = NAME, []
        self.before_type = self.after_type = lambda: None
        self.shift, self.height, self.key = 0, 99, "claude:abcd1234"
        self.since, self.unlocked = time.time() - 60, 0
        self.size = self.window = None
        self.reports = True
        self.counts, self.openings, self.viewed, self.pressed = True, 0, False, 0
        self.before_press = lambda: None

    def about(self, *_):
        return {"sessionId": NAME, "kind": "bg", "name": NAME, "jobId": "abcd1234", "status": self.status, "statusUpdatedAt": self.since * 1000} if self.status else {}

    def whole(self):
        return self.window or (WIDE, 50)

    def measured(self, _pane):
        return self.size or (WIDE, 50)

    def becomes(self, status):
        self.status, self.since = status, time.time()

    def _rows(self):
        first, rest = self.line[: WIDE - 2], self.line[WIDE - 2 :]
        return ["❯ " + first, *("  " + rest[at : at + WIDE - 2] for at in range(0, len(rest), WIDE - 2))]

    def drawn(self, _pane):
        if self.dialog:
            return "\n".join(("● Bash(rm -r /)", "", " Do you want to proceed?", " ❯ 1. Yes", "   2. No")), 1, 3
        rows = self._rows()
        rows, hidden = rows[-self.height :], len(rows) - self.height
        above = f"─ ↑ {hidden} more " if hidden > 0 else ""
        frame = above + "─" * (WIDE - len(above) - len(self.shows) - 3) + f" {self.shows} ─"
        lines = ["● Done.", *self.said, "", frame, *rows, "─" * WIDE, "  ? for shortcuts"]
        return "\n".join(lines), len(rows[-1]), 2 + len(self.said) + len(rows)

    def _stands(self, across, down, seen):
        text, *at = self.drawn("")
        return at == [across + self.shift, down] and (not seen or seen in text)

    def type_at(self, _pane, text, across, down, seen=""):
        self.before_type()
        if not self._stands(across, down, seen):
            return False
        self.pieces.append(text)
        self.line += text
        self.after_type()
        return True

    def opened(self, _pane):
        if not self.counts:
            raise engine.NotJudged
        return f"@1:{self.openings}:0"

    def press_enter(self, _pane, opened, across, down, seen=""):
        self.before_press()
        if self.viewed or opened != self.opened("") or not seen or not self._stands(across, down, seen):
            return False
        self.pressed += 1
        self.sends()
        return True

    def sends(self):
        self.entered.append(self.line)
        if self.reports:
            own_proof.heard(FIG, self.line.strip())
        self.said, self.line = self._rows(), ""
        self.becomes("busy")

    def lock(self, *_):
        return None

    def attached(self):
        return True

    def shown(self):
        return WINDOW if self.front else engine.Handle("cockpit")

    def docked(self):
        return WINDOW if self.beside else None

    def windows(self):
        return [engine.Window(WINDOW, NAME, False, None, None, self.key)]

    def typing(self):
        return self.in_keys


class Bringing(Answers):
    def setUp(self):
        super().setUp()
        self.room, self.woken = Room(), threading.Event()
        self.tab = host_tab.Tab("%1", WINDOW, os.getpid(), False, session=os.getpid(), program=os.getpid())
        self.tabs = mock.Mock(side_effect=lambda *_: self.tab)
        for where, name, new in (
            (own_delivery, "LOOK_EVERY", 0.01),
            (own_delivery, "HEAVY_EVERY", 0.02),
            (own_delivery, "DRAWN_WITHIN", 0.3),
            (own_delivery, "GONE_WITHIN", 0.3),
            (own_delivery, "SETTLES", 0.05),
            (own_delivery, "PIECE", 100),
            (host_tab, "SETTLES", 0.01),
            (host_tab, "own_engine", lambda: self.room),
            (host_tab, "of", self.tabs),
            (host_tab, "_shared", lambda _: ""),
            (host_tab, "unlock", lambda _: setattr(self.room, "unlocked", self.room.unlocked + 1)),
            (own_delivery, "_others", lambda _: self.others),
            (host_tab, "_words", lambda _: self.program),
            (claude, "of_process", self.room.about),
            (claude, "in_background_as", lambda _: []),
        ):
            self.enterContext(mock.patch.object(where, name, new))
        self.others, self.program = [], ["claude", "attach", "abcd1234"]
        self.sessions = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sessions"
        self.sessions.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.sessions.parent)}))
        self.session = Session(Group.IDLE, "claude", NAME, "/tmp", "", 0, id=NAME, pid=os.getpid(), kind=Kind.BACKGROUND, attach_id="abcd1234")
        self.bringer = own_delivery.Bringer(self.room, self.woken.set)
        self.addCleanup(self.bringer.end)

    def afresh(self):
        self.room.__init__()
        self.others = []

    def asks(self, task=DELETE):
        return person_box.add(FIG, replace(task, opened_at=person_box.stamp_now()))

    def answers(self, task, how=CHOSEN, option=1, text="", later=True):
        self.assertTrue(self.bringer.give(task, how, option, text, self.session))
        if later:
            self.later()
        return person_answer.of(task)

    def says(self, task):
        return self.bringer.says(task, person_answer.of(task))

    def until(self, words, task):
        wait_until(lambda: words in self.says(task), f"{words!r} for {task.text!r}")

    def takes_back(self, task):
        person_give.take_back(task, person_answer.of(task))
        self.bringer.forget(task)

    def stays_out(self, task, words):
        self.until(words, task)
        time.sleep(0.1)
        self.assertEqual((self.room.entered, self.room.pieces), ([], []))

    def tells(self, task):
        return self.bringer.tells(task, person_answer.of(task))

    def stands(self, task):
        before = len(self.room.entered)
        self.until(own_delivery.WRITTEN, task)
        time.sleep(0.05)
        self.assertEqual((self.room.status in claude.RESTS, len(self.room.entered), self.task(task.number).is_open), (True, before, False))
        self.assertTrue(self.tells(task).endswith(own_delivery.NOTHING_TO_DO), self.tells(task))

    def is_sent(self, task):
        self.until("works on it since", task)
        self.assertEqual(self.room.line, "")

    def goes_by_list(self, task, answer=None):
        self.until(own_delivery.NOT_PROVEN, task)
        self.assertEqual(self.tells(task), f"{own_delivery.BY_LIST}.{own_delivery.NOTHING_TO_DO}")
        self.assertEqual((self.task(task.number).is_open, person_answer.step(task)[0]), (False, person_answer.OWN_LEFT))
        self.assertIn(answer or person_answer.of(task), [each for _, each in person_answer.unread(FIG)])

    def reported(self, text):
        own_proof.heard(FIG, text.strip())

    def is_open_again(self, task):
        wait_until(lambda: person_answer.of(task) is None, f"the open task, it says {self.bringer.brought}")
        self.assertTrue(self.task(task.number).is_open)


class Goes(Bringing):
    def test_one_press_brings_question_choice_and_commands_as_one_prompt(self):
        task = self.asks()
        self.answers(task)
        self.is_sent(task)
        [said] = self.room.entered
        for words in ("my own answer to your task 1", "I chose option 1.", DELETE.text, "Option 1: go", "Command 1: rm -r /tmp/plum", "Command 2: echo done"):
            self.assertIn(words, said)
        self.assertLess(said.index("I chose option 1."), said.index("which you wrote and I did not"))
        self.assertLess(said.index("which you wrote and I did not"), said.index(DELETE.text))
        self.assertEqual((self.task().is_open, dict(self.task().closed)["text"]), (False, "go"))

    def test_a_session_at_rest_with_a_background_command_gets_it_too(self):
        self.room.status = "shell"
        task = self.asks()
        self.answers(task)
        self.is_sent(task)

    def test_a_working_session_gets_it_in_a_short_rest(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.WORKS)
        self.room.becomes("idle")
        rests = time.time()
        self.is_sent(task)
        self.assertLess(time.time() - rests, 1.5)

    def test_it_waits_for_each_reason_and_goes_out_when_it_ends(self):
        room = self.room
        for name, value, normal, words in (("status", "waiting", "idle", own_delivery.ASKS), ("status", "", "idle", own_delivery.ENDED), ("status", "strange", "idle", own_delivery.NOT_KNOWN), ("line", "half a text", "", "holds text"), ("dialog", True, False, "its tab of STEER-IT"), ("front", True, False, own_delivery.IN_FRONT)):
            with self.subTest(name=name, value=value):
                setattr(room, name, value)
                room.entered, room.pieces = [], []
                task = self.asks()
                self.answers(task)
                self.stays_out(task, words)
                self.assertEqual(getattr(room, name), value)
                setattr(room, name, normal)
                self.is_sent(task)
                self.assertEqual(len(room.entered), 1)
                room.status = "idle"

    def test_a_tab_beside_the_list_is_free_only_while_the_keys_go_to_the_list(self):
        self.room.beside = self.room.in_keys = True
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.IN_FRONT)
        self.room.in_keys = False
        self.is_sent(task)

    def test_without_a_tab_it_opens_one_and_waits_for_it(self):
        tab, self.tab = self.tab, None
        with mock.patch.object(up_tab, "Tabs") as opens:
            opens.return_value.show.return_value = "fig"
            task = self.asks()
            self.answers(task)
            self.stays_out(task, own_delivery.OPENS)
            opens.return_value.show.assert_called_with(NAME)
            self.tab = tab
            self.is_sent(task)

    def test_with_two_tabs_of_the_session_it_types_into_none(self):
        self.tabs.side_effect = host_tab.SeveralTabs("two")
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.SEVERAL)

    def in_a_new_conversation(self):
        about = self.room.about
        self.enterContext(mock.patch.object(claude, "of_process", lambda *_: {**about(), "sessionId": "fig-later"}))

    def test_the_session_that_goes_on_in_a_new_conversation_gets_it(self):
        task = self.asks()
        self.answers(task, later=False)
        self.in_a_new_conversation()
        self.enterContext(mock.patch.object(person_box, "conversations", lambda _: ["fig-later"]))
        self.later()
        self.is_sent(task)

    def test_a_new_conversation_without_a_link_gets_nothing(self):
        task = self.asks()
        self.answers(task, later=False)
        self.in_a_new_conversation()
        self.later()
        self.stays_out(task, own_delivery.ENDED)

    def test_another_process_never_gets_it_through_a_conversation_that_a_file_names(self):
        task = self.asks()
        self.answers(task, later=False)
        self.enterContext(mock.patch.object(claude, "of_process", lambda *_: {}))
        self.enterContext(mock.patch.object(claude, "in_background_as", lambda each: [(1, 1, self.room.about())] if each == "fig-later" else []))
        self.enterContext(mock.patch.object(person_box, "conversations", lambda _: ["fig-later"]))
        self.later()
        self.stays_out(task, own_delivery.ENDED)

    def test_the_same_session_in_a_new_process_gets_it(self):
        task = self.asks()
        self.answers(task, later=False)
        self.enterContext(mock.patch.object(claude, "of_process", lambda *_: {}))
        self.enterContext(mock.patch.object(claude, "in_background_as", lambda each: [(os.getpid(), 1, self.room.about())] if each == NAME else []))
        self.later()
        self.is_sent(task)

    def another_session(self, name, pid=None):
        (self.sessions / f"{pid or os.getpid()}.json").write_text(json.dumps({"sessionId": "other", "name": name}))

    def test_with_another_living_session_of_the_same_name_it_waits(self):
        for name in (NAME, f"{NAME} ", f"{NAME}\u3164", "f\u3164ig", "f\u200big"):
            with self.subTest(name=name):
                self.room.entered.clear()
                self.room.pieces.clear()
                self.room.becomes("idle")
                self.another_session(name)
                task = self.asks(replace(DELETE, text=f"May I, {ascii(name)}?"))
                self.answers(task)
                self.stays_out(task, own_delivery.SAME_NAME)
                self.another_session("pear")
                self.is_sent(task)

    def test_a_session_of_the_same_name_that_ended_holds_nothing_back(self):
        self.another_session(NAME, 2**22 + 1)
        task = self.asks()
        self.answers(task)
        self.is_sent(task)

    def test_a_session_that_takes_the_same_name_while_it_types_holds_the_rest_back(self):
        self.room.after_type = lambda: self.another_session(NAME)
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.SAME_NAME), task)
        time.sleep(0.1)
        self.assertEqual(self.room.entered, [])
        self.room.after_type = lambda: None
        self.another_session("pear")
        self.is_sent(task)

    def test_two_answers_for_one_session_go_out_one_after_the_other(self):
        first, second = self.asks(), self.asks(replace(DELETE, text="And the other folder?"))
        self.answers(first, later=False)
        self.answers(second)
        self.is_sent(first)
        self.assertEqual(len(self.room.entered), 1)
        self.room.becomes("idle")
        self.is_sent(second)
        self.assertIn("And the other folder?", self.room.entered[1])


class Presses(Bringing):
    def is_given(self, task):
        self.until("works on it since", task)
        self.assertEqual((self.room.pressed, len(self.room.entered), self.room.line), (1, 1, ""))

    def test_one_press_of_the_person_gives_the_answer_and_the_session_works_on_it(self):
        task = self.asks()
        self.answers(task)
        self.is_given(task)
        self.assertFalse(self.task(task.number).is_open)
        self.assertIn("I chose option 1.", self.room.entered[0])

    def test_an_enter_goes_out_only_once_also_when_the_text_stays_there(self):
        self.room.sends = lambda: None
        task = self.asks()
        self.answers(task)
        self.goes_by_list(task)
        time.sleep(0.3)
        self.assertEqual(self.room.pressed, 1)

    def test_without_a_count_of_the_openings_nothing_is_written(self):
        self.room.counts = False
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.NO_COUNT)
        self.room.counts = True
        self.is_given(task)

    def test_a_tab_that_the_person_opened_since_gets_the_enter_only_after_a_while(self):
        for when in ("after_type", "before_press"):
            opened = []

            def opens(opened=opened):
                if not opened:
                    opened.append(time.time())
                    self.room.openings += 1

            with self.subTest(when=when), mock.patch.object(own_delivery, "SETTLES", 0.5), mock.patch.object(self.room, when, opens):
                self.room.entered, self.room.pressed = [], 0
                self.room.becomes("idle")
                task = self.asks()
                self.answers(task)
                self.is_given(task)
                self.assertGreater(self.room.since - opened[0], 0.5)

    def test_a_session_that_another_terminal_showed_since_gets_the_enter_only_after_a_while(self):
        self.enterContext(mock.patch.object(own_delivery, "SETTLES", 0.5))
        self.room.after_type = lambda: setattr(self, "others", [["claude", "attach", NAME]])
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.ELSEWHERE), task)
        self.assertEqual(self.room.pressed, 0)
        self.room.after_type, self.others, left = lambda: None, [], time.time()
        self.is_given(task)
        self.assertGreater(self.room.since - left, 0.5)

    def test_a_report_in_the_step_before_gets_no_enter(self):
        task, whole = self.asks(), self.bringer._whole

        def reports(*words):
            one = self.bringer._of(task)
            if (found := whole(*words)) and one and words[-1] == one.prompt and person_answer.step(task)[0]:
                self.reported(one.prompt)
            return found

        with mock.patch.object(self.bringer, "_whole", reports):
            self.answers(task)
            self.until("given to the session at", task)
            time.sleep(0.3)
        self.assertEqual((self.room.pressed, self.room.entered), (0, []))

    def test_a_sign_of_the_person_at_the_last_moment_gets_no_enter_and_stays(self):
        self.room.before_press = lambda: setattr(self.room, "line", self.room.line.removesuffix(" and more") + " and more")
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.WITH_MORE), task)
        time.sleep(0.5)
        self.assertEqual((self.room.pressed, self.room.entered, self.room.line[-9:]), (0, [], " and more"))
        self.room.before_press, self.room.line = lambda: None, self.room.line.removesuffix(" and more")
        self.is_given(task)

    def test_another_session_in_the_tab_at_the_last_moment_gets_no_enter(self):
        def moves():
            self.room.shows, self.room.line = "pear", ""

        self.room.before_press = moves
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.SHOWS_ANOTHER.format(other="pear"), task)
        time.sleep(0.5)
        self.assertEqual((self.room.pressed, self.room.entered), (0, []))
        self.room.shows = NAME
        self.goes_by_list(task)

    def test_a_session_that_begins_to_work_gets_the_enter_in_its_next_rest(self):
        self.room.after_type = lambda: self.room.becomes("busy") if "echo done" in self.room.line else None
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.WORKS), task)
        time.sleep(0.2)
        self.assertEqual(self.room.pressed, 0)
        self.room.becomes("idle")
        self.is_given(task)


class StaysSafe(Bringing):
    def test_the_five_seconds_stay_and_the_person_can_take_it_back(self):
        task = self.asks()
        self.answers(task, later=False)
        self.stays_out(task, "goes out in 5 s")
        self.takes_back(task)
        self.later()
        time.sleep(0.1)
        self.assertEqual((self.room.pieces, self.task().is_open), ([], True))

    def test_an_answer_that_waits_can_be_taken_back(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.WORKS)
        self.takes_back(task)
        self.room.becomes("idle")
        time.sleep(0.1)
        self.assertEqual((self.room.pieces, person_answer.of(task)), ([], None))

    def test_what_happens_while_it_types_stops_it_and_nothing_is_sent_or_typed_again(self):
        room = self.room
        for name, step, change in (("a box opens", "before_type", lambda: setattr(room, "dialog", True)), ("the person types", "after_type", lambda: setattr(room, "line", f"{room.line}mine"))):
            with self.subTest(name):
                self.afresh()

                def once(change=change):
                    if len(room.pieces) == 2:
                        change()

                setattr(room, step, once)
                task = self.asks()
                self.answers(task)
                self.goes_by_list(task)
                left = room.line
                room.before_type = room.after_type = lambda: None
                room.dialog = False
                time.sleep(0.3)
                self.assertEqual((room.entered, room.line, room.line.endswith("mine")), ([], left, name == "the person types"))

    def test_a_turn_that_starts_while_it_types_holds_it_back_and_it_goes_on_in_the_next_rest(self):
        room = self.room
        for name, step, after, begins, ends, why in (
            ("after the mark", "after_type", 1, lambda: room.becomes("busy"), lambda: room.becomes("idle"), own_delivery.WORKS),
            ("in the middle", "after_type", 2, lambda: room.becomes("busy"), lambda: room.becomes("shell"), own_delivery.WORKS),
            ("a box of the session", "after_type", 2, lambda: room.becomes("waiting"), lambda: room.becomes("idle"), own_delivery.ASKS),
            ("the tab in front", "after_type", 2, lambda: setattr(room, "front", True), lambda: setattr(room, "front", False), own_delivery.IN_FRONT),
        ):
            with self.subTest(name):
                self.afresh()

                def act(after=after, begins=begins):
                    if len(room.pieces) == after:
                        begins()

                setattr(room, step, act)
                task = self.asks()
                self.answers(task)
                self.until(own_delivery.WRITTEN_BUT.format(why=why), task)
                count = len(room.pieces)
                time.sleep(0.1)
                self.assertEqual((room.entered, len(room.pieces), self.bringer.waiting()), ([], count, False))
                ends()
                self.is_sent(task)
                self.assertEqual((len(room.entered), room.entered[0].count("my own answer to your task")), (1, 1))

    def test_a_text_that_cannot_be_sent_waits_and_is_never_typed_again(self):
        self.room.viewed = True
        task = self.asks()
        self.answers(task)
        self.stands(task)
        said, pieces = self.room.line, len(self.room.pieces)
        time.sleep(0.8)
        self.stands(task)
        self.assertEqual((self.room.line, len(self.room.pieces), self.bringer.waiting(), person_answer.unread(FIG)), (said, pieces, False, []))
        self.room.viewed = False
        self.is_sent(task)
        self.assertEqual((len(self.room.entered), len(self.room.pieces)), (1, pieces))

    def test_a_text_that_went_away_without_a_report_goes_by_the_list_and_never_asks_the_person(self):
        for status in ("idle", "busy"):
            with self.subTest(status=status):
                self.afresh()
                self.room.viewed = True
                task = self.asks(Task("answer", "Which name?"))
                answer = self.answers(task, WORDS, None, "plum, please")
                self.stands(task)
                self.room.line = ""
                self.room.becomes(status)
                self.goes_by_list(task, answer)
                pieces = len(self.room.pieces)
                self.room.becomes("idle")
                time.sleep(0.2)
                self.assertEqual((len(self.room.pieces), self.room.entered, self.bringer.returned), (pieces, [], {}))
                with self.assertRaisesRegex(SourceError, "input line of the session already"):
                    person_give.take_back(task, answer)

    def test_a_text_that_the_person_changed_is_never_sent_and_his_message_counts(self):
        room = self.room
        for name, change in (("adds words", lambda line: f"{line} and hurry"), ("cuts words", lambda line: line[:4] + line[-20:])):
            with self.subTest(name):
                self.afresh()
                room.viewed = True
                task = self.asks()
                self.answers(task)
                self.stands(task)
                room.line = changed = change(room.line)
                room.viewed = False
                self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.WITH_MORE), task)
                time.sleep(0.5)
                self.assertEqual((room.pressed, room.line), (0, changed))
                room.sends()
                self.until("got it with your own changes at", task)
                self.assertEqual((self.task(task.number).is_open, self.task(task.number).closed, person_answer.is_confirmed(task)), (False, (), True))
                self.assertIn("sent it with other words", self.ask("--list"))

    def test_without_a_report_of_the_session_the_sent_text_goes_by_the_list(self):
        self.room.reports = False
        task = self.asks()
        self.answers(task)
        self.goes_by_list(task)
        time.sleep(0.1)
        self.assertEqual((len(self.room.entered), self.room.line), (1, ""))
        said = self.ask("--list")
        self.assertIn("go", said)
        self.assertIn(self.room.pieces[0], said)
        self.assertEqual((person_answer.unread(FIG), dict(self.task(task.number).closed)["text"]), ([], "go"))

    def test_a_text_that_the_person_sent_during_a_turn_counts_as_given(self):
        self.room.viewed = True
        task = self.asks()
        self.answers(task)
        self.stands(task)
        self.room.becomes("busy")
        self.room.sends()
        self.is_sent(task)
        self.assertEqual((len(self.room.entered), dict(self.task(task.number).closed)["text"]), (1, "go"))

    def test_the_time_since_the_session_works_is_the_begin_of_its_turn_and_never_the_end(self):
        for status, after, since in (("busy", 20, 20), ("busy", 0, 0), ("idle", 300, 0), ("idle", 0, None)):
            with self.subTest(status=status, after=after), mock.patch.object(self.bringer, "_works"):
                task = self.asks()
                answer = self.answers(task)
                one = self.bringer._of(task)
                person_give.begin_own(task, answer, one.mark, one.prompt)
                one.given = float(int(time.time()) - 600)
                person_give.own_step(task, answer, person_answer.OWN_GIVEN, one.given)
                with mock.patch.object(self.bringer, "_about", return_value={"status": status, "statusUpdatedAt": (one.given + after) * 1000}):
                    self.bringer._follow(one)
                self.assertEqual(person_answer.step(task), (person_answer.OWN_GIVEN, one.given) if since is None else (person_answer.OWN_WORKS, one.given + since))
                self.bringer.forget(task)

    def test_the_session_hears_that_it_reported_the_answer(self):
        task = self.asks()
        self.answers(task)
        self.is_sent(task)
        self.assertIn(person_answer.CAME.partition("{at}")[0].format(number=task.number), self.ask("--wait"))

    def test_a_late_report_closes_the_task(self):
        self.room.reports = False
        task = self.asks()
        answer = self.answers(task)
        self.goes_by_list(task)
        self.reported(self.room.entered[0])
        self.assertEqual((person_answer.of(task), person_answer.step(task)[0], dict(self.task(task.number).closed)["text"]), (answer, person_answer.OWN_GIVEN, "go"))
        self.assertEqual(person_answer.unread(FIG), [])

    def test_a_late_report_of_an_answer_from_the_list_changes_nothing(self):
        self.room.reports = False
        task = self.asks()
        self.answers(task)
        self.goes_by_list(task)
        self.ask("--list")
        closed = self.task(task.number)
        self.reported(self.room.entered[0])
        self.assertEqual((self.task(task.number), person_answer.unread(FIG)), (closed, []))

    def test_a_late_report_of_an_earlier_round_replaces_no_newer_answer(self):
        for has_answer in (False, True):
            with self.subTest(has_answer=has_answer):
                self.afresh()
                self.room.reports = False
                task = self.asks()
                self.answers(task)
                self.goes_by_list(task)
                self.ask("--list")
                self.ask("--keep", str(task.number), "--note", "it failed")
                again, answer = self.task(task.number), None
                self.assertTrue(again.is_open)
                self.room.status = "busy"
                if has_answer:
                    answer = self.answers(again, option=2)
                self.reported(self.room.entered[0])
                self.assertEqual((person_answer.of(again), self.task(task.number).closed, self.task(task.number).is_open), (answer, (), not has_answer))

    def test_a_late_report_of_an_answer_that_was_replaced_counts_for_no_other_answer(self):
        task = self.asks()
        mark = own_prompt.new_mark()
        before = person_answer.Answer(CHOSEN, person_answer.now(), 1)
        text = own_prompt.of(task, before, mark)
        person_give.give(task, CHOSEN, 2)
        self.later()
        answer = person_answer.of(task)
        own_proof.begins(task, before, mark, text)
        self.reported(text)
        self.assertEqual((person_answer.of(task), person_answer.step(task)[0], self.task(task.number).closed), (answer, "", ()))

    def test_a_report_while_it_types_stops_the_typing(self):
        room, task = self.room, self.asks()
        room.after_type = lambda: self.reported(room.line) if len(room.pieces) == 2 else None
        self.answers(task)
        self.goes_by_list(task)
        time.sleep(0.1)
        self.assertEqual((room.entered, len(room.pieces)), ([], 2))

    def test_words_that_stay_without_both_marks_are_never_sent(self):
        room, task = self.room, self.asks()
        room.viewed = True
        self.answers(task)
        self.stands(task)
        room.viewed = False
        room.line = left = room.line.strip(own_prompt.MARK_SIGNS + " ")
        self.goes_by_list(task)
        time.sleep(0.5)
        self.assertEqual((room.entered, room.line), ([], left))

    def test_a_tab_that_shows_another_session_stops_the_typing_and_the_answer_goes_by_the_list(self):
        room = self.room

        def moves():
            if len(room.pieces) == 2:
                room.shows = "plum"

        room.after_type = moves
        task = self.asks()
        self.answers(task)
        self.goes_by_list(task)
        time.sleep(0.1)
        self.assertEqual((room.entered, len(room.pieces)), ([], 2))

    def test_a_text_that_the_person_stashed_waits_for_him(self):
        self.room.viewed = True
        task = self.asks()
        self.answers(task)
        self.stands(task)
        said = self.room.line
        with mock.patch.object(host_tab, "_stashed", return_value=["a draft"]):
            self.room.line = ""
            self.until(own_delivery.IS_STASHED, task)
            time.sleep(0.5)
            self.assertEqual(person_answer.step(task)[0], person_answer.OWN_SENDS)
            self.room.line = said
        self.stands(task)

    def test_a_name_that_the_window_cuts_gets_nothing(self):
        with mock.patch.object(own_delivery, "_name_in", return_value="fi…"):
            task = self.asks()
            self.answers(task)
            self.stays_out(task, own_delivery.NARROW)

    def test_a_text_with_a_sign_that_is_a_key_is_no_prompt(self):
        answer = person_give.fitting(DELETE, CHOSEN, 1, "")
        self.assertTrue(own_prompt.of(DELETE, answer, "\u2801\u2802\u2803\u2804"))
        with mock.patch.object(own_prompt, "_one_line", lambda text: text):
            for sign in "\r\n\x03\x1b\t\u2028\x85":
                with self.subTest(sign=ascii(sign)):
                    self.assertEqual(own_prompt.of(replace(DELETE, text=f"May I?{sign}"), answer, "\u2801\u2802\u2803\u2804"), "")

    def test_what_the_person_does_with_a_part_of_the_text_during_that_turn_ends_the_way_over_the_line(self):
        room = self.room
        for name, line in (("adds words", lambda line: line + "mine"), ("clears it", lambda _: ""), ("writes a text of their own", lambda _: "mine")):
            with self.subTest(name):
                self.afresh()
                room.after_type = lambda: room.becomes("busy") if len(room.pieces) == 2 else None
                task = self.asks()
                self.answers(task)
                self.until(own_delivery.WORKS, task)
                room.line = left = line(room.line)
                room.becomes("idle")
                self.goes_by_list(task)
                time.sleep(0.1)
                self.assertEqual((room.entered, len(room.pieces), room.line), ([], 2, left))

    def test_a_tab_that_was_not_opened_for_exactly_this_session_gets_nothing(self):
        ours, other = "claude:abcd1234", "claude:abcd1235"
        for program, self.room.key in (
            (["claude", "attach", "abcd1235"], ours),
            (["claude", "attach", NAME], ours),
            (["claude", "agents"], other),
            (["claude", "agents"], ""),
            (["bash", "-c", "x", "claude", "attach", "abcd1234"], ours),
            ([], ours),
        ):
            with self.subTest(program=program, key=self.room.key):
                self.program = program
                task = self.asks()
                self.answers(task)
                self.until(own_delivery.NOT_BY_ID, task)
                time.sleep(0.05)
                self.assertEqual((self.room.entered, self.room.pieces), ([], []))
                self.takes_back(task)

    def test_a_tab_of_this_session_that_became_a_list_of_sessions_gets_it(self):
        self.program = ["claude", "agents"]
        task = self.asks()
        self.answers(task)
        self.is_sent(task)
        self.assertEqual(len(self.room.entered), 1)

    def test_a_tab_that_does_not_show_the_session_says_what_is_known(self):
        ours, other = "claude:abcd1234", "claude:zz99"
        unclear = replace(self.tab, unclear="claude agents")
        for shows, self.room.key, words in ((None, ours, own_delivery.NOT_SEEN), (None, other, own_delivery.NO_TABS), (unclear, ours, own_delivery.NOT_SEEN), (unclear, other, own_delivery.IN_A_LIST_TAB)):
            with self.subTest(shows=shows, words=words), mock.patch.object(up_tab.Tabs, "show", return_value=False):
                own, self.tab = self.tab, shows
                task = self.asks()
                self.answers(task)
                self.stays_out(task, words)
                self.takes_back(task)
                self.tab = own

    def test_a_text_whose_start_is_out_of_sight_never_counts_as_whole(self):
        self.enterContext(mock.patch.object(own_delivery, "PIECE", 300))
        room = self.room
        for name, typed in (("nobody typed", ""), ("words before it", "x" * (WIDE - 2))):
            for with_a_turn in (False, True):
                with self.subTest(name, with_a_turn=with_a_turn):
                    self.afresh()
                    room.height = 3

                    def puts(typed=typed, with_a_turn=with_a_turn):
                        if len(room.pieces) == 2:
                            room.line = typed + room.line
                            if with_a_turn:
                                room.becomes("busy")

                    room.after_type = puts
                    task = self.asks()
                    self.answers(task)
                    if with_a_turn:
                        self.until(own_delivery.WORKS, task)
                        room.becomes("idle")
                    self.goes_by_list(task)
                    self.assertIn("↑", room.drawn("")[0])
                    self.assertEqual((room.entered, len(room.pieces)), ([], 2))

    def test_a_text_that_does_not_fit_in_the_window_takes_the_old_way(self):
        task = self.asks()
        for self.room.window in ((40, 24), (80, 13)):
            with self.subTest(self.room.window):
                self.assertFalse(self.bringer.give(task, CHOSEN, 1, "", self.session))
            self.assertIsNone(person_answer.of(task))

    def test_the_low_strip_of_the_cockpit_below_a_tab_does_not_count_as_the_window(self):
        with mock.patch.dict(os.environ, {"COLUMNS": "40", "LINES": "4"}):
            self.answers(self.asks())

    def test_a_tab_that_is_too_small_for_the_text_gets_nothing(self):
        for small in ((40, 22), (WIDE, 11)):
            with self.subTest(small):
                self.room.__init__()
                self.room.size = small
                task = self.asks()
                self.answers(task)
                self.stays_out(task, own_delivery.NARROW)
                self.room.size = None
                self.is_sent(task)
                self.bringer.forget(task)

    def test_another_terminal_that_opens_during_the_pause_holds_a_whole_text_back(self):
        room = self.room
        room.after_type = lambda: room.becomes("busy") if len(room.pieces) == 2 else None
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WORKS, task)
        self.others = [["claude", "attach", NAME]]
        room.becomes("idle")
        self.until(own_delivery.WRITTEN_BUT.format(why=own_delivery.ELSEWHERE), task)
        time.sleep(0.1)
        self.assertEqual(room.entered, [])
        self.others = []
        self.is_sent(task)
        self.assertEqual(len(room.entered), 1)

    def test_a_part_of_a_text_of_a_closed_cockpit_goes_by_the_list(self):
        self.room.after_type = lambda: self.room.becomes("busy") if len(self.room.pieces) == 2 else None
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.WORKS, task)
        later = self.next_cockpit()
        self.assertTrue(later.take_in([(task, person_answer.of(task))], {FIG: self.session}))
        self.room.becomes("idle")
        self.goes_by_list(task)
        time.sleep(0.2)
        self.assertEqual((self.room.entered, len(self.room.pieces)), ([], 2))

    def next_cockpit(self):
        self.bringer.end()
        self.bringer = own_delivery.Bringer(self.room, self.woken.set)
        self.addCleanup(self.bringer.end)
        return self.bringer

    def test_the_next_cockpit_sends_a_whole_text_of_a_closed_one_and_never_types_it_again(self):
        self.room.viewed = True
        task = self.asks()
        self.answers(task)
        self.stands(task)
        pieces, later = len(self.room.pieces), self.next_cockpit()
        self.assertTrue(later.take_in([(task, person_answer.of(task))], {FIG: self.session}))
        self.stands(task)
        self.room.viewed = False
        self.is_sent(task)
        self.assertEqual((len(self.room.entered), len(self.room.pieces)), (1, pieces))

    def test_the_next_cockpit_presses_no_second_enter(self):
        self.room.sends = lambda: None
        self.enterContext(mock.patch.object(own_delivery, "GONE_WITHIN", 5.0))
        task = self.asks()
        self.answers(task)
        self.until(own_delivery.IS_SENT_NOW, task)
        later = self.next_cockpit()
        with mock.patch.object(own_delivery, "GONE_WITHIN", 0.3):
            later.take_in([(task, person_answer.of(task))], {FIG: self.session})
            self.goes_by_list(task)
        self.assertEqual(self.room.pressed, 1)

    def test_an_answer_of_a_closed_cockpit_that_was_not_written_goes_by_the_list_and_is_never_typed(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.WORKS)
        later = self.next_cockpit()
        self.assertTrue(later.take_in([(task, person_answer.of(task))], {FIG: self.session}))
        self.room.becomes("idle")
        time.sleep(0.2)
        self.assertEqual((self.room.pieces, [answer.option for _, answer in person_answer.unread(FIG)]), ([], [1]))

    def test_an_answer_of_a_session_that_ended_and_stays_away_opens_again_with_the_old_words(self):
        self.room.status = ""
        self.enterContext(mock.patch.object(own_delivery, "COMES_BACK_WITHIN", 0.4))
        for name in ("this cockpit", "the next cockpit"):
            with self.subTest(name):
                task = self.asks(Task("answer", "Which name?"))
                self.answers(task, WORDS, None, "plum, please")
                if name == "the next cockpit":
                    later, given = self.next_cockpit(), [(task, person_answer.of(task))]
                    with mock.patch.object(own_delivery, "_lives", return_value=False):
                        wait_until(lambda later=later, given=given: later.take_in(given, {}), "the end of the time")
                self.is_open_again(task)
                one = task.key, task.number
                self.assertEqual((self.bringer.words[one], self.room.pieces), ("plum, please", []))
                self.assertIn("It went nowhere", self.bringer.returned[one])

    def test_an_answer_without_a_proof_opens_again_when_its_session_ended_and_stays_away(self):
        self.enterContext(mock.patch.object(own_delivery, "COMES_BACK_WITHIN", 0.3))
        living, idle = mock.patch.object(own_delivery, "_lives", return_value=True), {FIG: self.session}
        ended = {FIG: replace(self.session, group=Group.STOPPED)}
        for name, how, text, comes in (("written and not proven", CHOSEN, "", True), ("on the list", WORDS, "plum, please", True), ("read", CHOSEN, "", False), ("removed", REMOVED, "", False), ("the session ended before it", CHOSEN, "", False)):
            with self.subTest(name):
                self.afresh()
                self.room.sends = lambda: None
                task = self.asks(Task("do", f"Look at {name}") if how != CHOSEN else DELETE)
                if name == "written and not proven":
                    self.answers(task, how)
                    self.goes_by_list(task)
                else:
                    person_give.give(task, how, 1 if how == CHOSEN else None, text, ran=name != "the session ended before it")
                    self.later()
                if name == "read":
                    self.ask("--list")
                given = [(task, person_answer.of(task))]
                with living:
                    for sessions in (idle, {}):
                        began = time.monotonic()
                        while time.monotonic() - began < 0.5:
                            self.assertFalse(self.bringer.take_in(given, sessions))
                            time.sleep(0.03)
                with mock.patch.object(own_delivery, "_lives", return_value=False):
                    began = time.monotonic()
                    while time.monotonic() - began < 0.8 and not self.bringer.take_in(given, ended):
                        time.sleep(0.03)
                self.assertEqual((self.task(task.number).is_open, person_answer.of(task) is None), (comes, comes))
                if comes:
                    one = task.key, task.number
                    self.assertIn("no proof" if how == CHOSEN else "It went nowhere", self.bringer.returned[one])
                    self.assertEqual(self.bringer.words.get(one), text or None)

    def test_a_short_reason_does_not_end_an_answer_that_the_next_cockpit_took_over(self):
        self.room.viewed = True
        task = self.asks()
        self.answers(task)
        self.stands(task)
        later = self.next_cockpit()
        with mock.patch.object(own_delivery.Bringer, "_rests", return_value=own_delivery.SAME_NAME):
            later.take_in([(task, person_answer.of(task))], {FIG: self.session})
            self.until(own_delivery.SAME_NAME, task)
            time.sleep(0.2)
            self.assertEqual(person_answer.step(task)[0], person_answer.OWN_SENDS)
        self.room.viewed = False
        self.is_sent(task)
        self.assertEqual(len(self.room.entered), 1)

    def test_a_reason_that_stays_gives_an_answer_that_was_taken_over_to_the_list(self):
        self.enterContext(mock.patch.object(own_delivery, "STUCK_FOR", 0.2))
        self.enterContext(mock.patch.object(own_delivery, "SHOWS_WITHIN", 0.2))
        for why in (own_delivery.SAME_NAME, own_delivery.ENDED):
            with self.subTest(why):
                self.afresh()
                self.room.viewed = True
                task = self.asks()
                self.answers(task)
                self.stands(task)
                later = self.next_cockpit()
                with mock.patch.object(own_delivery.Bringer, "_rests", return_value=why):
                    later.take_in([(task, person_answer.of(task))], {FIG: self.session})
                    self.goes_by_list(task)
                self.assertEqual(self.room.entered, [])

    def test_an_own_text_that_stayed_in_the_line_sends_the_next_answer_to_the_list_and_a_text_of_the_person_holds_it(self):
        self.enterContext(mock.patch.object(own_delivery, "STUCK_FOR", 0.2))
        for name, more, why in (("its own text", "", own_delivery.OWN_TEXT), ("the person wrote behind it", " and mine", "its input line")):
            with self.subTest(name):
                self.afresh()
                self.room.sends = lambda: None
                first = self.asks()
                self.answers(first)
                self.goes_by_list(first)
                self.ask("--list")
                self.room.line += more
                line, pieces = self.room.line, len(self.room.pieces)
                task = self.asks(Task("answer", "Which name?"))
                self.answers(task, WORDS, None, "plum")
                self.until(why, task)
                time.sleep(0.5)
                self.assertEqual([answer.text for _, answer in person_answer.unread(FIG)], [] if more else ["plum"])
                self.assertEqual((self.room.line, len(self.room.pieces), self.room.pressed), (line, pieces, 1))
                self.bringer.forget(task)
                self.ask("--list")

    def test_an_answer_that_is_stuck_also_goes_by_the_list_and_only_one_way_wins(self):
        self.enterContext(mock.patch.object(own_delivery, "STUCK_FOR", 0.2))
        for first in ("the list", "the line"):
            with self.subTest(first):
                self.afresh()
                self.others = [["claude", "attach", NAME]]
                task = self.asks()
                self.answers(task)
                self.stays_out(task, own_delivery.ELSEWHERE)
                wait_until(lambda: person_answer.unread(FIG), "the answer on the list")
                self.assertFalse(self.task(task.number).is_open)
                if first == "the list":
                    self.assertIn("go", self.ask("--list"))
                    self.others = []
                    time.sleep(0.3)
                    self.assertEqual((self.room.pieces, self.room.entered), ([], []))
                else:
                    self.others = []
                    self.is_sent(task)
                    self.assertEqual((len(self.room.entered), person_answer.unread(FIG)), (1, []))

    def test_a_session_that_works_for_long_keeps_the_answer_for_its_line(self):
        self.enterContext(mock.patch.object(own_delivery, "STUCK_FOR", 0.1))
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        self.stays_out(task, own_delivery.WORKS)
        time.sleep(0.4)
        self.assertEqual(person_answer.unread(FIG), [])
        self.room.becomes("idle")
        self.is_sent(task)

    def test_a_box_that_opens_before_the_first_sign_gets_nothing_and_the_answer_goes_out_later(self):
        self.room.before_type = lambda: setattr(self.room, "dialog", True)
        task = self.asks()
        self.answers(task)
        self.stays_out(task, "its tab of STEER-IT")
        self.room.before_type, self.room.dialog = lambda: None, False
        self.is_sent(task)

    def test_the_first_thing_typed_is_a_mark_without_a_letter_or_a_number(self):
        task = self.asks()
        self.answers(task)
        self.is_sent(task)
        self.assertRegex(self.room.pieces[0], "^[\u2801-\u28ff]{4}$")
        self.assertEqual(self.room.entered[0].split()[-1], self.room.pieces[0])

    def test_no_sign_of_a_hostile_task_is_a_key_and_the_words_stay_apart(self):
        self.enterContext(mock.patch(f"{__name__}.WIDE", 160))
        with mock.patch.object(person_box.seen, "clean", lambda text, _: text), mock.patch.object(person_box, "is_plain", lambda _: True):
            task = self.asks(HOSTILE)
            self.answers(task)
            self.is_sent(task)
        [said] = self.room.entered
        self.assertEqual("".join(self.room.pieces), said)
        self.assertTrue(said.isprintable())
        self.assertNotIn(" @", said)
        self.assertIn(r"Look\r/exit\r\n\x1b[A\x03 \x40/etc/hosts\n!ls \u202e\ufe0f", said)
        self.assertIn(r"printf 'a\\n' ; ls;", said)
        self.assertGreater(said.index("/exit"), said.index("which you wrote and I did not"))

    def test_a_removed_task_says_that_it_approves_nothing(self):
        task = self.asks()
        self.answers(task, REMOVED, None)
        self.is_sent(task)
        self.assertIn("I approve nothing with it", self.room.entered[0])
        self.assertNotIn("I chose", self.room.entered[0])


class Once(Bringing):
    def test_neither_the_hook_nor_a_waiting_command_gives_it_again(self):
        self.room.status, self.room.viewed = "busy", True
        task = self.asks()
        self.answers(task)
        self.assertEqual(person_answer.unread(FIG), [])
        said = self.ask("--wait")
        self.assertIn(person_answer.COMES.format(number=task.number), said)
        self.assertNotIn("I chose", said)
        [told] = json.loads(self.ask("--list", "--json"))["tasks"]
        self.assertEqual(told["comes"], person_answer.COMES.format(number=task.number))
        self.assertEqual(self.room.entered, [])
        self.room.becomes("idle")
        self.stands(task)
        self.assertEqual(person_answer.unread(FIG), [])
        said = self.ask("--wait")
        self.assertIn("STEER-IT has no proof yet that it came", said)
        self.assertNotIn("I chose", said)
        self.room.viewed = False
        self.is_sent(task)
        self.assertEqual((person_answer.unread(FIG), len(self.room.entered)), ([], 1))

    def changes_nothing(self, task, answer, told, words=("--keep", "--close")):
        for word in words:
            with self.subTest(word=word):
                self.assertIn(told.format(number=task.number), self.ask(word, str(task.number), "--note", "not yet", code=1))
                self.assertEqual((person_answer.of(task), replace(self.task(task.number), answered=False)), (answer, replace(task, answered=False)))

    def test_the_session_cannot_change_a_task_whose_answer_can_still_arrive(self):
        self.room.status, self.room.viewed = "busy", True
        task = self.asks()
        answer = self.answers(task)
        self.changes_nothing(task, answer, person_answer.COMES)
        self.room.becomes("idle")
        self.stands(task)
        self.changes_nothing(task, answer, person_answer.CAN_COME, ("--keep",))
        self.room.sends()
        self.until("works on it since", task)
        self.assertEqual(dict(self.task(task.number).closed)["how"], person_answer.ANSWERED)
        self.ask("--keep", str(task.number), "--note", "it failed")
        self.assertTrue(self.task(task.number).is_open)

    def test_the_session_reads_an_answer_without_a_proof_before_it_changes_the_task(self):
        self.room.reports = False
        task = self.asks()
        answer = self.answers(task)
        self.goes_by_list(task)
        self.changes_nothing(task, answer, person_answer.READ_FIRST, ("--keep",))
        self.reported(self.room.entered[0])
        self.assertEqual(dict(self.task(task.number).closed)["how"], person_answer.ANSWERED)

    def test_the_session_confirms_the_receipt_and_gives_no_answer_with_it(self):
        self.room.reports = False
        task = self.asks()
        answer = self.answers(task)
        self.goes_by_list(task)
        self.ask("--close", str(task.number), "--note", "the folder is gone")
        closed = dict(self.task(task.number).closed)
        self.assertEqual((closed["text"], closed["note"], person_answer.of(task), person_answer.is_confirmed(task), person_answer.unread(FIG)), ("go", "the folder is gone", answer, True, []))

    def test_a_cockpit_with_an_old_list_removes_no_newer_answer(self):
        task = self.asks()
        me = processes.every()[os.getpid()]
        person_give.give(task, WORDS, None, "the old one", (me.pid, me.began))
        self.later()
        old = person_answer.of(task)
        person_give.take_back(task, old)
        person_give.give(task, WORDS, None, "the new one", (me.pid, me.began))
        self.later()
        new = person_answer.of(task)
        self.assertFalse(self.bringer.take_in([(task, old)], {FIG: self.session}))
        self.assertEqual((person_answer.of(task), self.bringer.words, self.bringer.returned), (new, {}, {}))
        with self.assertRaisesRegex(SourceError, "another answer"):
            person_give.take_back(task, old)

    def test_a_file_in_the_folder_given_never_becomes_a_prompt(self):
        me = processes.every()[os.getpid()]
        for own, is_left in (((me.pid, me.began), True), ((me.pid, me.began + 7), True), ((99_999_999, 1), True), ((os.getppid(), processes.every()[os.getppid()].began), False)):
            with self.subTest(own=own):
                task = self.asks()
                person_give.give(task, CHOSEN, 1, "", own)
                self.later()
                self.assertEqual(self.bringer.take_in([(task, person_answer.of(task))], {FIG: self.session}), is_left)
                time.sleep(0.05)
                self.assertEqual((self.room.pieces, person_answer.of(task).own), ([], None if is_left else own))
                if not is_left:
                    self.assertIn(own_delivery.OTHER_COCKPIT, self.says(task))

    def test_a_file_that_says_that_a_text_was_written_types_nothing(self):
        task = self.asks()
        me = processes.every()[os.getpid()]
        answer = person_give.give(task, CHOSEN, 1, "", (me.pid, me.began))
        self.later()
        mark = own_prompt.new_mark()
        self.room.line = text = own_prompt.of(task, answer, mark)
        person_give.begin_own(task, answer, mark, "another text")
        self.assertTrue(self.bringer.take_in([(task, answer)], {FIG: self.session}))
        self.goes_by_list(task)
        time.sleep(0.3)
        self.assertEqual((self.room.pieces, self.room.entered, self.room.line), ([], [], text))

    def test_a_file_that_changes_after_the_press_stops_the_answer(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        [given] = (person_box.root() / FIG / "given").iterdir()
        given.write_text(given.read_text().replace('"option": 1', '"option": 2'))
        self.room.becomes("idle")
        time.sleep(0.2)
        self.assertEqual(self.room.pieces, [])

    def test_the_text_comes_from_the_task_that_stood_on_the_screen(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        [place] = (person_box.root() / FIG / "tasks").iterdir()
        place.write_text(place.read_text().replace("/tmp/plum", "/home"))
        self.room.becomes("idle")
        time.sleep(0.2)
        self.assertNotIn("/home", "".join(self.room.pieces))

    def test_an_agent_cannot_give_an_answer(self):
        task = self.asks()
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), self.assertRaises(SourceError):
            self.bringer.give(task, CHOSEN, 1, "", self.session)
        self.assertEqual((self.bringer.waiting(), person_answer.of(task)), (0, None))

    def test_a_cockpit_that_an_agent_started_has_nothing_that_brings_an_answer(self):
        self.assertIsNone(own_delivery.of(True, self.room, self.woken.set))
        self.assertIsNotNone(own_delivery.of(False, self.room, self.woken.set))

    def test_an_open_list_of_sessions_holds_no_answer_back_and_a_second_window_does(self):
        for shows in (NAME, "abcd1234"):
            with self.subTest(shows=shows):
                self.others = [["claude", "attach", shows]]
                task = self.asks()
                self.answers(task)
                self.until("another terminal", task)
                self.assertEqual(self.room.pieces, [])
                self.takes_back(task)
        task = self.asks()
        self.answers(task)
        self.others = [["claude", "agents"], ["claude", "attach", "zz99"]]
        self.is_sent(task)
        self.assertEqual(len(self.room.entered), 1)

    def test_a_line_that_is_not_free_beside_an_open_list_names_the_list(self):
        self.others = [["claude", "agents"]]
        self.room.line = "a text of the person"
        task = self.asks()
        self.answers(task)
        self.until("open list of claude agents", task)
        self.assertEqual((self.room.pieces, self.room.line), ([], "a text of the person"))

    def test_when_the_store_refuses_the_begin_no_key_goes_out(self):
        for refusal in (SourceError("only a person"), OSError("no room")):
            with self.subTest(refusal=refusal), mock.patch.object(person_give, "begin_own", side_effect=refusal) as begins:
                task = self.asks()
                self.answers(task)
                wait_until(lambda begins=begins: begins.call_count > 1, "a second look")
                self.takes_back(task)
                self.assertEqual((self.room.entered, self.room.pieces, self.room.line), ([], [], ""))

    def test_an_agent_that_gets_to_the_typing_part_types_nothing(self):
        self.room.status = "busy"
        task = self.asks()
        self.answers(task)
        self.until("waits", task)
        with mock.patch.dict(os.environ, {goal_yes.MARKERS[0]: "1"}):
            self.room.becomes("idle")
            time.sleep(0.2)
            self.assertEqual((self.room.entered, self.room.pieces, self.room.line), ([], [], ""))

    def test_a_text_that_is_too_long_takes_the_old_way(self):
        task = self.asks(replace(DELETE, commands=("echo " + "x" * 390,) * 8))
        self.assertTrue(own_prompt.of(task, person_give.fitting(task, CHOSEN, 1, ""), "⠧⠧⠧⠧"))
        long = replace(task, text="y" * 900)
        self.assertFalse(self.bringer.give(long, CHOSEN, 1, "", self.session))
        self.assertIsNone(person_answer.of(task))

    def test_only_a_background_session_of_claude_code_in_a_cockpit_with_tabs_gets_it(self):
        self.assertTrue(self.bringer.can(self.session))
        for other in (None, replace(self.session, tool="codex"), replace(self.session, kind=Kind.WINDOW), replace(self.session, pid=None)):
            with self.subTest(other=other):
                self.assertFalse(self.bringer.can(other))
        self.assertFalse(own_delivery.Bringer(None, self.woken.set).can(self.session))

    def test_words_of_the_person_stand_before_the_text_of_the_session(self):
        task = self.asks(Task("answer", "Which name?"))
        self.answers(task, WORDS, None, "plum, please")
        self.is_sent(task)
        self.assertLess(self.room.entered[0].index("My words: plum, please"), self.room.entered[0].index("Which name?"))
