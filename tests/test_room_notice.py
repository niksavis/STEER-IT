import io
import time
from unittest import mock

from steer_it import caller, consent, exchange_notice, goal_propose, pace, room, room_command, room_notice, watch
from tests.test_room import Held


class Cockpit(Held):
    def setUp(self) -> None:
        super().setUp()
        for patch in (mock.patch.object(consent, "by_an_agent", return_value=False), mock.patch.object(room_notice.time, "localtime", time.gmtime)):
            patch.start()
            self.addCleanup(patch.stop)
        self.notice = exchange_notice.Notice()

    def shown(self, columns: int = 200) -> tuple[str, list]:
        self.notice.refresh(0)
        return self.notice.shown(lambda text: watch._fits(columns, text, watch.HELD_LINES))

    def test_the_line_names_the_end_and_what_is_used_and_an_unknown_usage(self) -> None:
        held = room.give("CHIEF", 8, 200)
        self.assertEqual(self.shown(), (f"CHIEF has room until {room_notice.clock(held.until)}: 0 of 200 messages used, usage unknown", []))
        self.usage(20)
        self.assertTrue(room.take("W3", "CHIEF", 3))
        self.assertEqual(self.shown()[0], f"CHIEF has room until {room_notice.clock(held.until)}: 3 of 200 messages used")

    def test_a_damaged_usage_file_leaves_the_line_and_the_messages(self) -> None:
        held = room.give("CHIEF", 8, 200)
        self.usage(20)
        place = pace.folder() / "statusline.json"
        good = place.read_text()
        for text in (good.replace("20", str(10**400), 1), "[" * 200_000):
            with self.subTest(text[:9]):
                place.write_text(text)
                self.assertEqual(self.shown()[0], f"CHIEF has room until {room_notice.clock(held.until)}: 0 of 200 messages used, usage unknown")
                self.assertEqual(room.left("W3", "CHIEF"), 200)

    def test_the_line_says_why_the_room_rests(self) -> None:
        room.give("CHIEF", 8, 200)
        for percent, says in ((97.9, False), (98, True), (100, True)):
            with self.subTest(percent):
                self.usage(percent)
                self.assertEqual(f"it rests: {percent:.0f}% of the 5-hour window is used" in self.shown()[0], says)

    def test_an_ended_room_shows_one_line_until_its_key_takes_it_away(self) -> None:
        for ends, why in ((lambda: self.later(8 * 3600), "ended at "), (lambda: mock.patch.object(room, "why_over", return_value=room.CLOSED), "its session ended")):
            with self.subTest(why):
                room.give("CHIEF", 8, 200)
                with ends():
                    text, items = self.shown()
                    self.assertTrue(text.startswith("! The room of CHIEF ended") and why in text, text)
                    self.assertEqual((len(items), self.notice.confirm(items), self.shown(), room.read()), (1, room_notice.NORMAL, ("", []), None))

    def test_a_room_given_after_the_line_was_drawn_stays(self) -> None:
        room.give("CHIEF", 8, 200)
        with self.later(9 * 3600):
            _, items = self.shown()
            room.give("CHIEF", 4, 100)
            self.notice.confirm(items)
            self.assertEqual(room.read().most, 100)

    def test_the_end_and_the_sessions_that_wait_share_the_line_and_the_key(self) -> None:
        room.give("CHIEF", 8, 200)
        waits = exchange_notice.Held(1, 1, "W3", ("CHIEF",))
        with mock.patch.object(exchange_notice, "held", return_value=[waits]), self.later(9 * 3600):
            text, items = self.shown(80)
        self.assertIn("The room of CHIEF ended", text)
        self.assertIn("W3 holds back new messages of CHIEF", text)
        self.assertEqual(items[1:], [waits])

    def test_a_running_room_shows_beside_a_passkey_that_waits(self) -> None:
        room.give("CHIEF", 8, 200)
        self.notice.refresh(0)
        with mock.patch.object(watch.passkey_notice.Notice, "shown", return_value=("! passkey added", [{"what": "added"}])):
            _, confirmable, line, holding, _ = watch._notices(watch.passkey_notice.Notice(), self.notice, goal_propose.Notice(), 200)
        self.assertEqual((len(confirmable), holding, line.startswith("CHIEF has room")), (1, [], True))

    def test_a_running_room_and_a_proposed_goal_show_together_and_the_line_of_an_ended_room_comes_first(self) -> None:
        room.give("CHIEF", 8, 200)
        self.notice.refresh(0)
        proposal = object()
        with mock.patch.object(goal_propose.Notice, "shown", return_value=("! An agent proposes a new goal: Ship it", proposal)):
            _, _, line, holding, proposed = watch._notices(watch.passkey_notice.Notice(), self.notice, goal_propose.Notice(), 80)
            shown = " ".join(one.text.strip() for one in watch._bottom([], 80, line, "", watch.HELD_LINES))
            self.assertEqual((holding, proposed), ([], proposal))
            self.assertIn("CHIEF has room until", shown)
            self.assertIn("An agent proposes a new goal: Ship it", shown)
            with self.later(9 * 3600):
                self.notice.checked_at = None
                self.notice.refresh(0)
                _, _, line, holding, proposed = watch._notices(watch.passkey_notice.Notice(), self.notice, goal_propose.Notice(), 80)
        self.assertEqual((len(holding), proposed, "The room of CHIEF ended" in line), (1, None, True))


class Question(Cockpit):
    def asked(self, name: str = "CHIEF") -> room_notice.Asking:
        asking = room_notice.Asking(0.0)
        self.assertEqual(asking.open(name), "")
        asking.drawn()
        return asking

    def test_a_yes_from_before_the_question_was_read_gives_nothing_also_when_it_is_handled_late(self) -> None:
        asking = room_notice.Asking(0.4)
        asking.open("CHIEF")
        asking.drawn()
        read = asking.seen_at or 0.0
        asking.pressed_at = lambda: read + 0.3
        with self.later(60):
            self.assertEqual(asking.press("y"), "")
        self.assertEqual((bool(asking.text), room_notice.running()), (True, None))
        asking.pressed_at = lambda: read + 0.5
        self.assertIn("CHIEF has room", asking.press("y"))

    def test_yes_gives_the_size_that_the_question_shows(self) -> None:
        for presses, hours, messages in ((0, 8, 200), (1, 4, 100), (2, 12, 400), (3, 8, 200)):
            with self.subTest(presses):
                room.end("CHIEF")
                asking = self.asked()
                for _ in range(presses):
                    self.assertEqual(asking.press("r"), "")
                    asking.drawn()
                self.assertIn(f"{hours} hours and {messages} messages", asking.text)
                self.assertIn("CHIEF has room", asking.press("y"))
                held = room.read()
                self.assertEqual((held.most, round(held.until - held.given), asking.text), (messages, hours * 3600, ""))

    def test_yes_counts_only_after_the_question_stood_on_the_screen(self) -> None:
        asking = room_notice.Asking(0.4)
        asking.open("CHIEF")
        self.assertEqual((asking.press("y"), room.read()), ("", None))
        asking.drawn()
        self.assertEqual((asking.press("y"), room.read()), ("", None))
        with mock.patch.object(room_notice.time, "monotonic", return_value=time.monotonic() + 1):
            asking.press("r")
            self.assertEqual((asking.press("y"), room.read()), ("", None))
            asking.drawn()
        with mock.patch.object(room_notice.time, "monotonic", return_value=time.monotonic() + 2):
            asking.covered()
            self.assertEqual((asking.press("y"), room.read()), ("", None))

    def test_any_other_key_changes_nothing(self) -> None:
        for key in ("n", "\x1b", "q", "\r"):
            asking = self.asked()
            self.assertEqual((asking.press(key), asking.text, room.read()), (room_notice.NOTHING, "", None))

    def test_it_ends_the_room_of_the_session_and_names_the_room_of_another(self) -> None:
        room.give("CHIEF", 8, 200)
        self.assertIn("This ends the room of CHIEF.", self.asked("W3").text)
        asking = self.asked()
        self.assertTrue(asking.text.startswith("End the room of CHIEF now?"))
        self.assertIn(room_notice.NORMAL, asking.press("y"))
        self.assertIsNone(room.read())

    def test_the_whole_question_shows_in_the_smallest_window(self) -> None:
        room.give("CHIEF", 12, 400)
        self.notice.refresh(0)
        running = self.notice.running()
        for name in ("W3", "CHIEF"):
            text = self.asked(name).text
            with self.subTest(name):
                self.assertTrue(watch.readable(text, watch._bottom([], 50, running, text, watch.HELD_LINES)))

    def test_an_agent_and_a_session_that_is_not_in_the_list_get_no_question(self) -> None:
        asking = room_notice.Asking(0.0)
        self.assertIn("not in the list", asking.open("NOBODY"))
        self.assertIn("not in the list", asking.open(""))
        with mock.patch.object(consent, "by_an_agent", return_value=True):
            self.assertEqual(asking.open("CHIEF"), room_notice.REFUSED)
        self.assertEqual(asking.text, "")


class Command(Held):
    def run_it(self, person: bool = True, terminal: bool = True, answer: str = "y", hours: int = 8, messages: int = 200, end: bool = False) -> tuple[int, str]:
        said = io.StringIO()
        with (
            mock.patch.object(caller, "find", return_value=caller.Caller(person=person)),
            mock.patch.object(room_command.sys, "stdin", mock.Mock(isatty=lambda: terminal)),
            mock.patch.object(room_command, "_answer", return_value=answer),
            mock.patch("sys.stdout", said),
            mock.patch("sys.stderr", said),
        ):
            return room_command.run("CHIEF", hours, messages, end), said.getvalue()

    def test_a_person_gives_and_ends_the_room(self) -> None:
        self.assertEqual(self.run_it(hours=4, messages=30)[0], 0)
        self.assertEqual(room.read().most, 30)
        self.assertEqual((self.run_it(end=True)[0], room.read()), (0, None))

    def test_an_agent_or_a_pipe_neither_gives_nor_extends_nor_ends_it(self) -> None:
        for person, terminal in ((False, True), (True, False)):
            for end in (False, True):
                room.give("CHIEF", 8, 200)
                before = room.read()
                code, said = self.run_it(person, terminal, messages=400, end=end)
                self.assertEqual((code, room.read()), (1, before))
                self.assertIn("only a person in a terminal", said)

    def test_another_answer_and_a_wrong_size_give_nothing(self) -> None:
        self.assertEqual((self.run_it(answer="n"), room.read()), ((0, "Nothing changed.\n"), None))
        for hours, messages in ((0, 200), (25, 200), (8, 0), (8, 401)):
            self.assertEqual((self.run_it(hours=hours, messages=messages)[0], room.read()), (1, None))
