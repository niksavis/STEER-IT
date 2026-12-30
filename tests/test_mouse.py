import unittest

from steer_it import cockpit, mouse, openings, scene, team
from tests.test_team import NOW, crowd, drawn, view_of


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

    def test_a_click_on_the_key_in_the_block_of_a_session_presses_it_and_beside_it_selects(self):
        view = view_of(crowd(3))
        self.lines = drawn(view, 170, 40).lines
        place = next(place for place, line in enumerate(self.lines) if "[Enter] open 1 to answer" in line.text)
        column = self.lines[place].text.index("[Enter] open") + 2
        self.assertEqual(self.act(click(place + 1, column), 1.0), ("key", "\r"))
        self.assertEqual(self.act(click(place + 1, 5), 3.0), ("row", 1))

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
        for opened, rows in ((False, 34), (True, 34), (True, 60)):
            view = view_of(crowd(50))
            below = openings.screen_of(view.rows[0], True, lambda width, room: ["press [b] to go on"] * room) if opened else None
            lines = scene.draw(view, [], NOW, 160, rows, cockpit.key_lines(team.keys(view, opened), 160, 1), opened=below).lines
            beside = [line for line in lines if len(line.places) > 1]
            self.assertTrue(beside or (opened and rows == 34))
            for place, line in enumerate(lines):
                for start, end, number in line.places or ([(0, len(line.text), line.row)] if line.row else []):
                    name = next(row.name for row in view.rows if row.number == number)
                    with self.subTest(name=name, opened=opened, rows=rows):
                        if line.places:
                            self.assertIn(name, line.text[start:end])
                        for at, column in enumerate((start + 1, start + 3, end)):
                            self.assertEqual(self.mice.act(click(place + 1, column), lines, 10.0 * place + at), ("row", number))
            for right in beside[:1]:
                column = right.places[1][1]
                self.assertGreater(right.places[1][0], right.places[0][1])
                self.assertGreater(right.places[-1][1], 80)
                self.assertEqual(self.mice.act(click(lines.index(right) + 1, column), lines, 9999.0), ("row", right.places[1][2]))
            screen = [place for place, line in enumerate(lines) if "press [b]" in line.text]
            self.assertEqual(bool(screen), opened)
            for at, place in enumerate(screen):
                for column in (2, lines[place].text.index("[b]") + 2, 150):
                    self.assertIsNone(self.mice.act(click(place + 1, column), lines, 20000.0 + 10 * at + column / 100))

    def test_a_click_on_a_page_key_pages_the_list(self):
        lines = [*cockpit.key_lines([("PgUp", "page"), ("PgDn", "page")], 100, 1)]
        text = lines[0].text
        self.assertEqual(self.mice.act(click(1, text.index("[PgUp]") + 2), lines, 1.0), ("key", PAGE_UP))
        self.assertEqual(self.mice.act(click(1, text.index("[PgDn]") + 2), lines, 2.0), ("key", PAGE_DOWN))

    def test_a_click_on_esc_and_tab_presses_the_real_key(self):
        lines = cockpit.key_lines([("Esc", "front page"), ("Tab", "write to it")], 100, 1)
        text = lines[0].text
        self.assertEqual(self.mice.act(click(1, text.index("[Esc]") + 2), lines, 1.0), ("key", "\x1b"))
        self.assertEqual(self.mice.act(click(1, text.index("[Tab]") + 2), lines, 2.0), ("key", "\t"))
        view = view_of(crowd(13))
        view.typed = "1"
        lines = drawn(view, 170, 48).lines
        at = next(at for at, line in enumerate(lines) if "Number: 1_" in line.text)
        self.assertEqual(self.mice.act(click(at + 1, lines[at].text.index("[Esc]") + 2), lines, 3.0), ("key", "\x1b"))

    def test_a_character_counts_the_columns_that_the_terminal_gives_it(self):
        for characters, width in (("\u261d\u26f9\u270c\u270d\u3248\u324f\U0001f3cb\U0001f3cc\U0001f574\U0001f575\U0001f590\u302e\u302f\U00016ff0\U00016ff1\u4eca", 2), ("\u1715\u1734\u1b44\u1baa\u1bf2\ua953\ua9c0\U000111c0\U0001134d\U0001d165\U0001d16d\U0001d172a", 1), ("\u0301\u05b0\u3099", 0)):
            for character in characters:
                with self.subTest(f"{ord(character):x}"):
                    self.assertEqual(cockpit.width_of(character), width)

    def test_a_mouse_event_is_one_token(self):
        self.assertEqual(cockpit.tokens(f"{click(2)}b{click(2, end='m')}"), [click(2), "b", click(2, end="m")])


if __name__ == "__main__":
    unittest.main()
