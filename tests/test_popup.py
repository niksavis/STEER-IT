import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import frames, mouse, openings, room_notice, scene, team, watch
from steer_it.session import Group
from tests.test_front_task import OPTIONS, QUESTION, front
from tests.test_team import NOW, crowd, feed_of, view_of

SIZES = ((80, 24), (100, 30), (160, 45))
BREAKS = "orchard-gate-of-the-second-half-of-the-year-with-one-long-name"


class Popup(unittest.TestCase):
    def setUp(self):
        self.view = view_of(crowd(8, 2))
        self.feed = feed_of(self.view)
        self.starter = watch.Starter(Path("."))
        self.sizing = room_notice.Asking(0.5)

    def stops(self, name=""):
        chosen = self.view.rows[4].session
        self.starter.stopping = replace(chosen, name=name) if name else chosen
        return self.starter.stopping.name

    def asks_for_room(self, name="orchard-gate"):
        self.sizing.name = name
        self.sizing._ask()

    def over(self, columns, rows):
        return watch._popup(self.starter, self.sizing, self.view, columns, rows)

    def page(self, columns, rows, over=None):
        return scene.draw(self.view, [], NOW, columns, rows, watch._bottom(team.front_keys(self.view), columns), self.feed, "", None, over)

    def drawn(self, columns, rows):
        over = self.over(columns, rows)
        self.assertIsNotNone(over)
        return self.page(columns, rows, over)

    def box(self, screen):
        top = next(place for place, line in enumerate(screen.lines) if any(style.endswith(frames.PICK) and line.text[start:end].isupper() for start, end, style in line.marks))
        left = screen.lines[top].text.rindex("┌", 0, screen.lines[top].text.index(self.title))
        right = screen.lines[top].text.index("┐", left)
        bottom = next(place for place in range(top + 1, len(screen.lines)) if screen.lines[place].text[left] == "└")
        return top, bottom, left, right

    def opened(self):
        return {"STOP A SESSION": self.stops, "ROOM FOR MESSAGES": self.asks_for_room, "NOTE": lambda: setattr(self.starter, "popup", ("Note", "First line.", "", "Second line."))}

    def each(self):
        for self.title, opens in self.opened().items():
            for columns, rows in SIZES:
                with self.subTest(self.title, columns=columns, rows=rows):
                    self.setUp()
                    opens()
                    yield columns, rows

    def test_the_page_behind_stays_where_it_was_and_the_box_stands_in_the_middle(self):
        for columns, rows in self.each():
            before = self.page(columns, rows)
            after = self.drawn(columns, rows)
            top, bottom, left, right = self.box(after)
            self.assertEqual(len(after.lines), len(before.lines))
            self.assertLessEqual(abs(left - (columns - 1 - right)), 1)
            self.assertLessEqual(abs(top - (rows - 1 - bottom)), 1)
            for place, (old, new) in enumerate(zip(before.lines, after.lines)):
                old, new = old.text.ljust(columns), new.text.ljust(columns)
                if top <= place <= bottom:
                    self.assertEqual((new[: left - 1], new[right + 2 :]), (old[: left - 1], old[right + 2 :]))
                else:
                    self.assertEqual(new, old)

    def test_everything_behind_the_box_is_dim(self):
        for columns, rows in self.each():
            screen = self.drawn(columns, rows)
            top, bottom, left, right = self.box(screen)
            for place, line in enumerate(screen.lines):
                for start, end, style in line.marks:
                    if place < top or place > bottom or end <= left or start > right:
                        self.assertTrue(style.endswith((frames.BEHIND, frames.NEED_BEHIND)) or not style, (style, line.text[start:end]))

    def test_nothing_behind_the_box_can_be_clicked_and_no_call_counts_as_shown(self):
        for columns, rows in self.each():
            screen = self.drawn(columns, rows)
            top, bottom, left, right = self.box(screen)
            self.assertEqual(screen.shown, [])
            self.assertEqual(self.view.page(), "")
            for place, line in enumerate(screen.lines):
                self.assertFalse(line.row or line.places)
                for start, end, _ in line.keys:
                    self.assertTrue(place == bottom and left < start < end <= right)

    def test_a_question_of_the_front_page_stays_behind_the_box_dim_and_dead(self):
        for columns, rows in self.each():
            self.view, _ = front([(QUESTION, "herb-garden")], count=8)
            self.feed = feed_of(self.view)
            self.opened()[self.title]()
            page = self.page(columns, rows)
            self.assertIn(OPTIONS[0], " ".join(line.text for line in page.lines))
            screen = self.drawn(columns, rows)
            top, bottom, left, right = self.box(screen)
            for place, (behind, line) in enumerate(zip(page.lines, screen.lines, strict=True)):
                if place < top or place > bottom:
                    self.assertEqual(line.text.rstrip(), behind.text.rstrip())
                    self.assertEqual((line.row, line.places, line.keys), (0, (), ()))
                    self.assertTrue(all(style.endswith((frames.BEHIND, frames.NEED_BEHIND)) or not style for _, _, style in line.marks))

    def test_the_box_is_as_large_as_its_text(self):
        for (columns, rows), words in ((size, words) for size in SIZES for words in ("Short text.", "A text that is a good deal longer than that.")):
            with self.subTest(columns=columns, words=words):
                self.title = "NOTE"
                self.starter.popup = ("Note", words)
                top, bottom, left, right = self.box(self.drawn(columns, rows))
                self.assertEqual(right - left + 1, max(len(words) + 1, len(" [any key] close ")) + 5)
                self.assertEqual(bottom - top + 1, 5)

    def test_the_question_names_the_session_above_and_its_keys_below(self):
        for columns, rows in SIZES:
            self.title = "STOP A SESSION"
            name = self.stops()
            screen = self.drawn(columns, rows)
            top, bottom, left, right = self.box(screen)
            inside = [line.text[left : right + 1] for line in screen.lines[top : bottom + 1]]
            self.assertIn(name, inside[0])
            self.assertIn("[y] yes, stop it", inside[-1])
            self.assertIn("[n] no, let it run", inside[-1])
            self.assertIn(f"Stop {name}?", " ".join(inside))
            self.assertNotIn("y/n", " ".join(inside))
            self.starter.again = True
            self.assertIn(f"Press y again to stop {name}.", "\n".join(line.text for line in self.drawn(columns, rows).lines))
            self.starter.again = False
            self.starter.stopping = None

    def test_a_click_presses_a_key_of_the_room_and_the_note_and_no_key_of_the_stop(self):
        for (title, opens), keys in zip(self.opened().items(), ([], ["y", "r", "n"], ["any key"])):
            with self.subTest(title):
                self.setUp()
                self.title = title
                opens()
                screen = self.drawn(80, 24)
                bottom = self.box(screen)[1]
                pressed = []
                for place, line in enumerate(screen.lines):
                    for column in range(80):
                        act = mouse.Mouse().act(f"\x1b[<0;{column + 1};{place + 1}M", screen.lines, 1.0)
                        if act:
                            self.assertEqual((act[0], place), ("key", bottom))
                            pressed.append(act[1])
                self.assertEqual(list(dict.fromkeys(pressed)), keys)

    def test_a_window_without_room_gets_the_box_of_today(self):
        self.stops()
        for columns, rows in ((71, 24), (80, 17), (40, 10)):
            with self.subTest(columns=columns, rows=rows):
                self.assertIsNone(self.over(columns, rows))
        opened, bar = self.today(71, 24)
        self.assertEqual((opened.title, bar), ("Stop a session", watch.STOP_BAR))

    def test_a_text_that_does_not_fit_gets_the_box_of_today(self):
        self.starter.popup = ("Note", *[f"Line {number}." for number in range(30)])
        self.assertIsNone(self.over(80, 24))
        self.assertIsNotNone(self.over(160, 45))
        self.assertEqual(self.today(80, 24)[0].title, "Note")

    def test_a_name_that_does_not_fit_in_the_edge_gets_the_box_of_today(self):
        self.stops("orchard gate with a name of many words that goes on for a line")
        self.assertIsNone(self.over(80, 24))
        self.assertIn("orchard gate", "\n".join(line.text for line in self.today(80, 24)[0].fill(80, 10)))

    def test_a_name_that_breaks_the_question_gets_the_box_of_today(self):
        self.stops(BREAKS)
        self.assertIsNone(self.over(80, 24))
        self.assertIsNotNone(self.over(160, 45))

    def test_a_word_or_an_address_is_never_cut_in_the_box(self):
        address = "http://localhost:8799/#call-" + "a" * 50
        self.starter.popup = ("Note", "Open this address:", address)
        self.assertIsNone(self.over(80, 24))
        self.assertIn(f" {address} ", "\n".join(line.text for line in self.page(160, 45, self.over(160, 45)).lines))

    def test_the_whole_question_stands_in_the_box(self):
        for name, sizes in (("Overseer", SIZES), ("orchard gate with a name of many words that goes on for a line", SIZES[1:])):
            for columns, rows in sizes:
                with self.subTest(name=name, columns=columns):
                    self.title = "STOP A SESSION"
                    self.stops(name)
                    screen = self.drawn(columns, rows)
                    top, bottom, left, right = self.box(screen)
                    inside = " ".join(" ".join(line.text[left + 1 : right] for line in screen.lines[top + 1 : bottom]).split())
                    self.assertIn(self.starter.sentence(), inside)
                    self.assertTrue(any(self.starter.sentence()[:12] in line.text for line in screen.lines))

    def test_marks_that_steer_a_terminal_stay_visible_in_the_box(self):
        self.title = "NOTE"
        self.starter.popup = ("Note", "red \x1b[31m and \u202e turned")
        text = "\n".join(line.text for line in self.drawn(80, 24).lines)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)

    def test_the_name_of_the_session_stays_when_the_list_is_read_again(self):
        self.title = "STOP A SESSION"
        for columns, rows in SIZES:
            for gone in (False, True):
                with self.subTest(columns=columns, gone=gone):
                    self.setUp()
                    row = self.view.rows[4]
                    session = replace(row.session, tool="codex", name="orchard", id="", tab="tab-7")
                    self.view.rows[4] = replace(row, session=session)
                    self.starter.stopping = session
                    before = self.drawn(columns, rows)
                    self.view.rows[4] = replace(row, session=replace(session, group=Group.STOPPED if gone else session.group))
                    after = self.drawn(columns, rows)
                    top, _, left, right = self.box(after)
                    self.assertIn("orchard", after.lines[top].text[left:right])
                    if not gone:
                        self.assertEqual(self.box(after), self.box(before))

    def test_a_form_and_the_list_of_keys_keep_their_page(self):
        self.stops()
        self.starter.panel = mock.Mock()
        self.assertIsNone(self.over(160, 45))
        self.starter.panel, self.starter.stopping, self.starter.popup = None, None, (openings.HELP,)
        self.assertIsNone(self.over(160, 45))

    def today(self, columns, rows):
        return watch._opened(self.starter, self.view, self.view.selected(), mock.Mock(open=False), mock.Mock(open=False), mock.Mock(), mock.Mock(), [], columns, False, False, False, mock.Mock(), mock.Mock(on=False), self.over(columns, rows) is not None)


if __name__ == "__main__":
    unittest.main()
