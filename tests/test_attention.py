import re
import unittest
from dataclasses import replace
from unittest import mock

from steer_it import attention, consent, frames, letters, scene
from steer_it.cells import width_of
from steer_it.cockpit import Line, View
from steer_it.opening import Way
from steer_it.session import Group
from steer_it.stage import LIST, TYPE, Stage
from tests import test_team as crowds

COMMAND = "git push origin main"


def staged(count: int, waiting: int, columns: int, rows: int, mode: str = LIST, command: str = "", chosen: int = 0) -> Stage:
    view = crowds.view_of(crowds.crowd(count, waiting))
    if command:
        held = next(place for place, row in enumerate(view.rows) if row.waits)
        view.rows[held] = replace(view.rows[held], prompts=[{"id": "3", "tool": "Bash", "command": command, "answer": "http://localhost:8080/3"}])
        chosen = chosen or view.rows[held].number
    chosen = chosen or 1
    if view.rows:
        view.choose(view.rows[min(chosen, len(view.rows)) - 1].number)
    return Stage(view, crowds.feed_of(View()), crowds.NOW, columns, rows, mode)


def drawn(stage: Stage, above: int = 2) -> tuple[list[str], list[str]]:
    size = attention.height(stage)
    canvas = frames.Canvas(stage.columns, above + size + 2)
    shown = attention.draw(canvas, above, size, stage)
    lines = [line.text for line in canvas.lines()]
    outside = [*lines[:above], *lines[above + size :]]
    assert not "".join(outside).strip(), "a text stands outside of the area"
    return lines[above : above + size], shown


class Several(unittest.TestCase):
    def test_each_named_session_has_its_sign_and_a_low_window_keeps_the_keys_on_the_frame(self):
        for columns, rows in ((80, 23), (80, 24), (100, 33), (100, 34), (120, 40)):
            for count, waiting in ((4, 3), (20, 2), (50, 5)):
                with self.subTest(size=(columns, rows), waiting=waiting):
                    stage = staged(count, waiting, columns, rows)
                    lines, _ = drawn(stage)
                    named = [line for line in lines if re.match(r"┃! *\d+  \S", line)]
                    self.assertEqual(len(named), min(waiting, 2 if rows == 23 else waiting) if not attention.names_all(stage) else waiting)
                    keys = next(place for place, line in enumerate(lines) if "[w] next" in line)
                    self.assertEqual(lines[keys].startswith("┗"), rows < 34)


class QuestionOfSteerIt(unittest.TestCase):
    ASKED = {
        "open": (consent.QUESTION, ("[a] yes", "[n] no")),
        "more": (consent.QUESTION_MORE, ("[a] yes", "[n] no, only what it reads now")),
        "later": ("STEER-IT has a question for you.  [Esc] close this first", ("[Esc] close this first",)),
    }
    CALM = re.compile("nothing waiting|nobody", re.IGNORECASE)

    def screen(self, count: int, waiting: int, columns: int, rows: int, asks: str, **state: bool) -> list[str]:
        view = crowds.view_of(crowds.crowd(count, waiting)) if count else View()
        view.asks, self.view = asks, view
        for name, value in state.items():
            setattr(view, name, value)
        with mock.patch.object(letters, "draw", wraps=letters.draw) as drawn, mock.patch.object(letters, "cut_out", wraps=letters.cut_out) as cut:
            lines = crowds.texts(scene.draw(view, [], crowds.NOW, columns, rows, [Line("[?] all keys")], crowds.feed_of(View()), ""))
        return [*lines, *(word for call in [*drawn.call_args_list, *cut.call_args_list] for word in call.args if isinstance(word, str) and re.search("[A-Z]{4}", word))]

    def test_an_open_question_of_steer_it_takes_the_place_of_the_top(self):
        for columns, rows in ((60, 20), (71, 24), (72, 18), (80, 24), (100, 33), (109, 40), (110, 34), (120, 40), (149, 50), (150, 45), (150, 46), (168, 59), (240, 70)):
            for count in (0, 1, 3, 7, 12, 50, 100):
                for state in ({}, {"board": True}, {"details": True}, {"changes": True}, {"usage": False}):
                    for which, (asks, keys) in self.ASKED.items():
                        with self.subTest(columns=columns, rows=rows, count=count, state=state, which=which):
                            lines = self.screen(count, 0, columns, rows, asks, **state)
                            self.assertNotRegex("\n".join(lines), self.CALM)
                            self.assertRegex("\n".join(lines[:2]), "STEER-IT (?:ASKS|asks|has a question for you)|1 waiting, \\d+ not checked")
                            top = " ".join(re.sub("[┃│╷╵█▀▄▌]", " ", "\n".join(lines[: rows * 2 // 3])).split())
                            whole = columns >= 100 or which != "later"
                            for text in (*(asks.partition("  [")[0].split() if whole else ()), *keys):
                                self.assertIn(text, top)
                            if columns >= 72 and (unseen := len(self.view.unchecked())):
                                self.assertIn(f"1 waiting, {unseen} not checked", lines[0])

    def test_without_a_question_of_steer_it_the_counts_are_back(self):
        for columns, rows in ((80, 24), (120, 40), (168, 59)):
            lines = self.screen(7, 0, columns, rows, "")
            self.assertRegex(lines[0], r"^ +(?:STEER-IT! +)?front page +1 not checked +(?:7 sessions|● 3 work)")
            self.assertNotRegex("\n".join(lines), "(?i)nothing waiting")
            self.assertRegex(self.screen(7, 0, columns, rows, "", failed=True)[0], "sessions not checked")


class Attention(unittest.TestCase):
    def test_each_size_and_count_draws_whole_lines_inside_the_area(self):
        for columns in (12, 20, 40, 80, 81, 119, 120, 170, 250):
            for rows in (24, 40, 60):
                for count, waiting in ((0, 0), (1, 0), (1, 1), (12, 3), (50, 9)):
                    for mode in (LIST, TYPE):
                        lines, _ = drawn(staged(count, waiting, columns, rows, mode, COMMAND if waiting else ""))
                        self.assertEqual({width_of(line) for line in lines}, {columns}, (columns, rows, count, waiting))

    def test_a_held_command_counts_as_shown_only_when_all_of_it_can_be_read(self):
        lines, shown = drawn(staged(4, 1, 80, 24, command=COMMAND))
        self.assertIn(f"Bash: {COMMAND}", "\n".join(lines))
        self.assertEqual(shown, ["3"])
        long = " ".join(f"part{place}" for place in range(150))
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            lines, shown = drawn(staged(4, 1, columns, rows, command=long))
            self.assertNotIn("part149", "\n".join(lines))
            self.assertIn("…", "\n".join(lines))
            self.assertEqual(shown, [])

    def test_a_calm_area_is_one_line_and_each_wait_has_its_line_up_to_half_of_the_window(self):
        for columns, rows in ((80, 24), (120, 40), (170, 50)):
            with self.subTest(columns=columns, rows=rows):
                self.assertEqual(attention.height(staged(9, 0, columns, rows)), 1)
                for waiting in (2, 5, 8, 30):
                    stage = staged(40, waiting, columns, rows)
                    lines, _ = drawn(stage)
                    named = [line for line in lines if re.match(r"┃! *\d+  \S", line)]
                    self.assertLessEqual(len(lines), rows // 2)
                    if waiting <= 8:
                        self.assertEqual(len(named), waiting)
                    else:
                        more = re.search(r"also ([\d ]+) and (\d+) more", "\n".join(lines))
                        self.assertEqual(len(named) + len(more[1].split()) + int(more[2]), waiting)

    def test_each_way_to_answer_names_its_own_keys(self):
        stage = staged(4, 1, 120, 40, chosen=4)
        ways = ((Way("a tab", "press F12", hosted=True), "[Enter] open 3 to answer"), (Way("a tab", "press F12"), "[Enter] go to its window"), (None, "answer in its own window"))
        for way, said in ways:
            stage.view.way_of = lambda session, way=way: way
            text = "\n".join(drawn(stage)[0])
            self.assertIn(said, text)
            self.assertEqual("[Enter]" in text, way is not None)

    def test_a_wait_and_a_question_in_another_steer_it_never_leave_the_first_line(self):
        for columns, rows in ((72, 18), (76, 24), (80, 24), (88, 24), (100, 30), (120, 40), (150, 45)):
            for waiting in (0, 1, 3, 12):
                for asks in ("", consent.QUESTION, "A short question"):
                    for calls, asked, here in ((2, 1, 0), (1, 0, 0), (1, 1, 0), (12, 3, 1), (2, 1, 2)):
                        stage = staged(max(waiting + 3, 3) if waiting else 0 if here == 0 else 4, waiting, columns, rows)
                        view = stage.view
                        for row in [row for row in view.rows if not row.waits][:here]:
                            view.rows[view.rows.index(row)] = replace(row, session=replace(row.session, group=Group.IDLE, text="Shall I go on?", fault=""))
                        view.asks, view.elsewhere, view.waits_elsewhere, view.asked_elsewhere = asks, calls, calls, asked
                        here = sum(attention.cockpit.asked(row) != "" for row in view.rows)
                        first = crowds.texts(crowds.drawn(view, columns, rows))[0]
                        with self.subTest(size=(columns, rows), waiting=waiting, asks=asks[:9], calls=calls, asked=asked, here=here):
                            near = waiting + here + bool(asks)
                            apart = rf"(?<!\d){calls} waiting in another STEER-IT"
                            self.assertRegex(first, rf"(?<!\d){near + calls} waiting|{apart}" if near < 2 else rf"(?<!\d){near + calls} waiting|(?<!\d){near} waiting, {apart}")
                            if near == 1 and f"{near + calls} waiting" not in first:
                                self.assertRegex(first, r"\S (?:asks|waits), |(?<!\d)1 waiting, ")
                            if view.unchecked():
                                self.assertIn(f"{len(view.unchecked())} not checked", first)
                            if view.rows and "ESTION" not in first:
                                self.assertRegex(first, rf"(?<!\d){len(view.rows)} sessions?\b|…")

    def test_a_wait_in_another_steer_it_stands_before_the_page(self):
        stage = staged(4, 0, 80, 24)
        view = stage.view
        view.asks, view.elsewhere, view.waits_elsewhere, view.asked_elsewhere = consent.QUESTION, 2, 2, 1
        self.assertRegex(crowds.texts(crowds.drawn(view, 80, 24))[0], "STEER-IT asks, 2 waiting in another STEER-IT .* front page ")

    def test_a_count_that_has_no_room_leaves_a_sign(self):
        first = drawn(staged(12, 3, 72, 24))[0][0]
        self.assertRegex(first, r"front page .*…   \d\d:\d\d")

    def test_a_calm_screen_has_no_frame_and_a_question_has_its_own_line(self):
        made = crowds.crowd(6, 0)
        made[-1] = (replace(made[-1][0], group=Group.IDLE, name="tide", text="Shall I go on with the pages?"), {})
        stage = Stage(crowds.view_of(made), crowds.feed_of(View()), crowds.NOW, 120, 40)
        first, asked = drawn(stage)[0]
        self.assertRegex(first, r"^ front page   (?:tide asks|1 waiting, \d not checked)   6 sessions   ● \d work   .* +\d\d:\d\d $")
        self.assertRegex(asked, r"^ \? 6  tide asks  \d+m  Shall I go on with the pages\? +$")
        stage = staged(6, 0, 120, 40)
        self.assertRegex(*drawn(stage)[0], r"^ front page   (?:NOTHING WAITING|\d not checked)   6 sessions   ● \d work   .* +\d\d:\d\d $")
        stage.view.failed = True
        self.assertIn("sessions not checked", drawn(stage)[0][0])
        self.assertIn("No session runs now. [s] starts one.", drawn(staged(0, 0, 120, 40))[0][0])

    def test_a_window_without_a_session_cuts_no_word_beside_the_name_of_the_page(self):
        for columns in (80, 100, 120):
            for elsewhere in (0, 1, 9, 12):
                stage = staged(0, 0, columns, 24)
                stage.view.elsewhere = elsewhere
                first = drawn(stage)[0][0]
                with self.subTest(columns=columns, elsewhere=elsewhere):
                    self.assertRegex(first, rf"front page   No session runs {f'here, {elsewhere} in another STEER-IT' if elsewhere else 'now'}\.")
                    self.assertNotIn("…", first)

    def test_one_waiting_session_stands_large_with_its_question_and_keys(self):
        lines, _ = drawn(staged(9, 1, 168, 59, chosen=4))
        self.assertIn("┏━ 1 waiting, 1 not checked ━", lines[0])
        self.assertRegex(lines[0], r"━ front page   9 sessions   ● 4 work   ○ 3 idle   · 1 no signal   \d\d:\d\d ━┓$")
        self.assertIn("3  fix-login   waits 1 minute   claude in shop", lines[1])
        self.assertIn("Run the database migration now?", lines[2])
        self.assertIn("[3] choose   [Enter] open 3 to answer", lines[3])
        self.assertTrue(all("█" in line for line in lines[1:3]))

    def test_the_large_words_never_cut_the_time_of_the_wait(self):
        for columns in (72, 80, 88, 100, 120):
            for name in ("fig", "plum", "Orchestrator"):
                stage = staged(1, 1, columns, 24)
                stage.view.rows = [replace(row, session=replace(row.session, name=name, text="")) for row in stage.view.rows]
                with self.subTest(columns=columns, name=name):
                    self.assertRegex("\n".join(drawn(stage)[0]), rf"\d  {name}   waits \d+ minutes?\b")

    def test_a_narrow_window_says_what_enter_does(self):
        self.assertRegex(drawn(staged(4, 1, 80, 24, chosen=4))[0][3], r"\[3\](?: choose)?   \[Enter\] open 3 to answer")

    def test_several_waiting_sessions_have_one_line_each_the_longest_wait_first(self):
        lines, _ = drawn(staged(40, 7, 168, 59, chosen=2))
        self.assertIn(" 7 waiting, ", lines[0])
        self.assertEqual([line.split()[1] for line in lines[1:8]], ["12", "11", "10", "8", "6", "4", "3"])
        self.assertEqual([line.split()[3] for line in lines[1:8]], ["7m", "6m", "5m", "4m", "3m", "2m", "1m"])
        self.assertIn("[w] next   [number] choose", lines[8])
        lines, _ = drawn(staged(40, 7, 80, 24, chosen=12))
        self.assertEqual([line.split()[1] for line in lines[1:8]], ["12", "11", "10", "8", "6", "4", "3"])
        self.assertIn("[w] next   [Enter] open 12 to answer", lines[8])

    def test_a_held_command_in_a_line_counts_as_shown_only_when_it_is_whole(self):
        self.assertEqual(drawn(staged(9, 3, 168, 59, command=COMMAND))[1], ["3"])
        self.assertEqual(drawn(staged(9, 3, 168, 59, command="word " * 60))[1], [])

    def test_while_the_person_types_no_line_names_enter(self):
        for waiting in (1, 2):
            text = "\n".join(drawn(staged(4, waiting, 120, 40, TYPE, chosen=3))[0])
            self.assertIn("type your answer below", text)
            self.assertNotIn("[Enter]", text)
        self.assertIn("[F12] list   [3] choose", "\n".join(drawn(staged(4, 1, 120, 40, TYPE, chosen=1))[0]))


if __name__ == "__main__":
    unittest.main()
