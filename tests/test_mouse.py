import unittest

from steerly import cockpit, mouse


def click(row, column=10, end="M", button=0):
    return f"\x1b[<{button};{column};{row}{end}"


class MouseTest(unittest.TestCase):
    def setUp(self):
        self.mice = mouse.Mouse()
        self.lines = [cockpit.Line("title"), cockpit.Line("fig", row=4), cockpit.Line("lime", row=7), *cockpit.key_lines([("Enter", "open session"), ("↑↓", "select"), ("b", "goals")], 100, 1)]

    def act(self, token, now=1.0):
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
        self.assertEqual(self.act(click(4, text.index("open") + 1)), ("key", "\r"))
        self.assertEqual(self.act(click(4, text.index("[b]") + 1)), ("key", "b"))
        for token in (click(4, text.index("select") + 1), click(4, 99), click(1), click(40), click(0), click(2, button=2), click(2, button=32)):
            self.assertIsNone(self.act(token))

    def test_the_wheel_moves_and_a_session_text_is_no_key(self):
        self.assertEqual([self.act(click(2, button=button)) for button in (64, 65)], [("wheel", -1), ("wheel", 1)])
        self.lines[0] = cockpit._keyed(" a session that says [p] confirm")
        self.assertIsNone(self.act(click(1, 24)))

    def test_a_mouse_event_is_one_token(self):
        self.assertEqual(cockpit.tokens(f"{click(2)}b{click(2, end='m')}"), [click(2), "b", click(2, end="m")])


if __name__ == "__main__":
    unittest.main()
