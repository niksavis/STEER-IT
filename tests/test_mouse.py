import unittest

from steer_it import cockpit, mouse
from tests.test_team import crowd, drawn, view_of


def click(row, column=10, end="M", button=0):
    return f"\x1b[<{button};{column};{row}{end}"


PAGE_UP, PAGE_DOWN = "\x1b[5~", "\x1b[6~"


class MouseTest(unittest.TestCase):
    def setUp(self):
        self.mice = mouse.Mouse()
        self.lines = [cockpit.Line("title"), cockpit.Line("fig", row=4), cockpit.Line("lime", row=7), *cockpit.key_lines([("Enter", "open session"), ("↑↓", "select"), ("b", "goals")], 100, 1)]

    def act(self, token, now=1.0, read=True):
        if read:
            self.mice.clean(token.encode(), True)
        return self.mice.act(token, self.lines, now)

    def test_a_click_names_the_row_and_a_quick_second_one_opens_it(self):
        self.assertEqual(self.act(click(2), 1.0), ("row", 4))
        self.assertIsNone(self.act(click(2, end="m"), 1.1))
        self.assertEqual(self.act(click(2), 1.3), ("open", 4))
        self.assertEqual(self.act(click(2), 1.4), ("row", 4))

    def test_a_slow_second_click_or_another_row_opens_nothing(self):
        self.act(click(2), 1.0)
        self.assertEqual(self.act(click(2), 1.5), ("row", 4))
        self.assertEqual(self.act(click(3), 1.6), ("row", 7))

    def test_the_second_click_opens_the_row_of_the_first_when_the_list_moved(self):
        self.act(click(2), 1.0)
        self.lines[1] = cockpit.Line("pear", row=9)
        self.assertEqual(self.act(click(2), 1.2), ("open", 4))

    def test_a_click_on_a_key_presses_it_and_other_places_do_nothing(self):
        text = self.lines[3].text
        self.assertEqual(self.act(click(4, text.index("open") + 1), 1.0), ("key", "\r"))
        self.assertEqual(self.act(click(4, text.index("[b]") + 1), 2.0), ("key", "b"))
        for at, token in enumerate((click(4, text.index("select") + 1), click(4, 99), click(1), click(40), click(0), click(2, button=2), click(2, button=32)), 3):
            self.assertIsNone(self.act(token, float(at)))

    def test_the_wheel_moves_and_a_session_text_is_no_key(self):
        self.assertEqual([self.act(click(2, button=button)) for button in (64, 65)], [("wheel", -1), ("wheel", 1)])
        self.lines[0] = cockpit._keyed(" a session that says [p] confirm")
        self.assertIsNone(self.act(click(1, 24)))

    def test_a_quick_second_click_on_a_key_presses_nothing(self):
        text = self.lines[3].text
        self.assertEqual(self.act(click(4, text.index("[b]") + 1), 1.0), ("key", "b"))
        self.lines[3] = cockpit.key_lines([("Enter", "open session")], 100, 1)[0]
        self.assertIsNone(self.act(click(4, 3), 1.2))

    def test_two_clicks_in_one_read_are_two_single_clicks(self):
        self.mice.clean(click(2).encode() * 2, True)
        self.assertEqual([self.act(click(2), 1.0, read=False), self.act(click(2), 1.0, read=False)], [("row", 4), ("row", 4)])

    def test_a_cut_or_old_mouse_report_never_becomes_keys(self):
        self.assertEqual(self.mice.clean(b"b\x1b[<0;15", True), b"b")
        self.assertEqual(self.mice.clean(b";3Mq", True), b"q")
        self.assertEqual(self.mice.clean(b"\x1b[M qAp", True), b"p")
        self.assertEqual(self.mice.clean(b"0;3M", True), b"0;3M")
        self.assertEqual(self.mice.clean(b"<0;15;3Mq", True), b"q")
        self.assertIsNone(mouse.WAIT.search(b"\x1b"))
        self.assertTrue(mouse.WAIT.search(b"\x1b[<0;1"))

    def test_a_click_selects_the_session_under_it_in_both_columns_and_in_the_block(self):
        for opened in (False, True):
            view = view_of(crowd(50))
            view.opened = opened
            lines = drawn(view, 160, 34).lines
            self.assertTrue(view.sides)
            for place, line in enumerate(lines):
                for start, end, number in line.places:
                    name = next(row.name for row in view.rows if row.number == number)
                    with self.subTest(name=name, opened=opened):
                        self.assertIn(name, line.text[start:end])
                        for at, column in enumerate((start + 1, start + 3, end)):
                            self.assertEqual(self.mice.act(click(place + 1, column), lines, 10.0 * place + at), ("row", number))
            right = next(line for line in lines if len(line.places) == 2)
            under = self.mice.act(click(lines.index(right) + 1, 150), lines, 9999.0)
            self.assertEqual(under, None if opened else ("row", right.places[1][2]))

    def test_a_click_on_a_page_key_pages_the_list(self):
        lines = [*cockpit.key_lines([("PgUp", "page"), ("PgDn", "page")], 100, 1)]
        text = lines[0].text
        self.assertEqual(self.mice.act(click(1, text.index("[PgUp]") + 2), lines, 1.0), ("key", PAGE_UP))
        self.assertEqual(self.mice.act(click(1, text.index("[PgDn]") + 2), lines, 2.0), ("key", PAGE_DOWN))

    def test_a_mouse_event_is_one_token(self):
        self.assertEqual(cockpit.tokens(f"{click(2)}b{click(2, end='m')}"), [click(2), "b", click(2, end="m")])


if __name__ == "__main__":
    unittest.main()
