import random
import unittest

from steer_it.scrolling import THUMB, TRACK, WAITS, Item, Scroll, Window, bar, words


def listed(*sizes: int, waits: tuple[int, ...] = ()) -> list[Item]:
    items, number = [], 0
    for place, size in enumerate(sizes):
        items.append(Item(0, f"project-{place}"))
        for _ in range(size):
            number += 1
            items.append(Item(number, f"project-{place}", number in waits))
    return items


def numbers(items: list[Item], window: Window) -> list[int]:
    return [item.number for item in items[window.first : window.last] if item.number]


def rows(window: Window) -> int:
    return window.last - window.first + (window.title >= 0)


class Scrolling(unittest.TestCase):
    def check(self, items: list[Item], window: Window, room: int) -> None:
        self.assertLessEqual(rows(window), room)
        if window.scrolls and room > 1:
            self.assertGreaterEqual(rows(window), room - 1)
            top = items[window.first]
            if top.number:
                self.assertEqual((items[window.title].number, items[window.title].project), (0, top.project))
                self.assertLess(window.title, window.first - 1)
            else:
                self.assertEqual(window.title, -1)

    def test_a_list_that_fits_does_not_scroll(self):
        items = listed(3, 4)
        scroll = Scroll()
        self.assertEqual(scroll.window(items, 9, 7), Window(0, 9))
        self.assertEqual((bar(items, Window(0, 9), 9), words(items, Window(0, 9), 7)), ([], ([], [])))
        self.assertTrue(scroll.window(items, 8, 7).scrolls)

    def test_the_title_of_the_project_at_the_top_stays(self):
        items = listed(40, 10)
        scroll = Scroll()
        window = scroll.window(items, 10, 30)
        self.assertEqual((window.title, numbers(items, window)), (0, list(range(22, 31))))
        scroll.choose()
        self.assertIn(1, numbers(items, scroll.window(items, 10, 1)))
        self.assertEqual(scroll.window(items, 10, 1), Window(0, 10, -1, True))

    def test_the_choice_moves_the_view_only_as_far_as_needed(self):
        items = listed(30)
        scroll = Scroll()
        first = scroll.window(items, 10, 5)
        self.assertEqual(scroll.window(items, 10, 9), first)
        self.assertEqual(numbers(items, scroll.window(items, 10, 10)), list(range(2, 11)))
        self.assertEqual(numbers(items, scroll.window(items, 10, 3)), list(range(2, 11)))

    def test_pages_show_each_session_and_choose_the_first_new_one(self):
        items = listed(17, 1, 1, 25, 8)
        scroll = Scroll()
        for room in (2, 3, 7, 12):
            chosen = scroll.edge(False) or 1
            window = scroll.window(items, room, chosen)
            found = set(numbers(items, window))
            for _ in range(60):
                chosen = scroll.page(1, chosen)
                scroll.choose()
                window = scroll.window(items, room, chosen)
                self.check(items, window, room)
                self.assertIn(chosen, numbers(items, window))
                found |= set(numbers(items, window))
            self.assertEqual((chosen, found), (52, set(range(1, 53))))
            found = set(numbers(items, window))
            for _ in range(60):
                chosen = scroll.page(-1, chosen)
                scroll.choose()
                window = scroll.window(items, room, chosen)
                found |= set(numbers(items, window))
            self.assertEqual((chosen, window.first, found), (1, 0, set(range(1, 53))))

    def test_home_and_end_name_the_first_and_the_last_session(self):
        items = listed(9, 30)
        scroll = Scroll()
        scroll.window(items, 10, 1)
        self.assertEqual((scroll.edge(True), scroll.edge(False)), (39, 1))
        self.assertEqual(scroll.window(items, 10, 39).last, len(items))
        self.assertEqual((Scroll().edge(True), Scroll().page(1, 4)), (0, 4))

    def test_the_wheel_moves_the_view_and_not_the_choice_until_the_next_key(self):
        items = listed(50)
        scroll = Scroll()
        scroll.window(items, 10, 1)
        scroll.wheel(1)
        window = scroll.window(items, 10, 1)
        self.assertNotIn(1, numbers(items, window))
        self.assertEqual(scroll.window(items, 10, 1), window)
        for _ in range(40):
            scroll.wheel(1)
        self.assertEqual(scroll.window(items, 10, 1).last, len(items))
        scroll.wheel(-1)
        self.assertLess(scroll.window(items, 10, 1).last, len(items))
        scroll.choose()
        self.assertIn(1, numbers(items, scroll.window(items, 10, 1)))

    def test_new_ended_and_changed_sessions_do_not_move_the_rows_in_view(self):
        items = listed(20, 20, 20)
        scroll = Scroll()
        before = numbers(items, scroll.window(items, 12, 35))
        more = [items[0], Item(90, "project-0"), Item(91, "project-0", True), *items[1:]]
        self.assertEqual(numbers(more, scroll.window(more, 12, 35)), before)
        less = [item for item in items if item.number not in (3, 4, 5)]
        self.assertEqual(numbers(less, scroll.window(less, 12, 35)), before)
        changed = [Item(item.number, item.project, item.number == 40) for item in items]
        self.assertEqual(numbers(changed, scroll.window(changed, 12, 35)), before)

    def test_the_next_session_takes_the_place_of_an_ended_one_at_the_top(self):
        items = listed(60)
        scroll = Scroll()
        top, *rest = numbers(items, scroll.window(items, 12, 40))
        left = [item for item in items if item.number != top]
        self.assertEqual(numbers(left, scroll.window(left, 12, 40))[:-1], rest)

    def test_random_moves_keep_every_rule(self):
        chance = random.Random(7)
        for _ in range(150):
            sizes = [chance.randint(0, 12) for _ in range(chance.randint(1, 9))]
            items, room, scroll = listed(*sizes), chance.randint(1, 25), Scroll()
            chosen = 1
            for _ in range(25):
                move, wheeled = chance.randint(0, 6), False
                if move == 0:
                    chosen = scroll.page(chance.choice((-1, 1)), chosen)
                elif move == 1:
                    chosen = scroll.edge(chance.random() < 0.5)
                elif move == 2:
                    scroll.wheel(chance.choice((-1, 1)))
                    wheeled = True
                elif move == 3:
                    items = [item for item in items if not item.number or chance.random() < 0.9]
                elif move == 4:
                    room = chance.randint(1, 25)
                elif move == 5:
                    chosen = chance.randint(1, sum(sizes) + 1)
                    scroll.choose()
                window = scroll.window(items, room, chosen)
                self.check(items, window, room)
                if chosen and scroll.follows and not wheeled and any(item.number == chosen for item in items):
                    self.assertIn(chosen, numbers(items, window))
                for size in (1, 2, room):
                    self.assertEqual(len(bar(items, window, size)), size if window.scrolls else 0)

    def test_a_session_of_two_rows_is_drawn_whole_or_not_at_all(self):
        items = [Item(item.number, item.project, item.waits, 2 if item.number else 1) for item in listed(9, 9)]
        scroll = Scroll()
        self.assertFalse(scroll.window(items, 38, 1).scrolls)
        for room in (3, 8, 9):
            chosen, found = 1, set()
            for _ in range(20):
                window = scroll.window(items, room, chosen)
                used = sum(item.rows for item in items[window.first : window.last]) + (window.title >= 0)
                self.assertLessEqual(used, room)
                self.assertIn(chosen, numbers(items, window))
                found |= set(numbers(items, window))
                chosen = scroll.page(1, chosen)
            self.assertEqual(found, set(range(1, 19)))
            scroll.edge(False)

    def test_the_bar_shows_the_part_in_view_and_each_waiting_session(self):
        items = listed(99, waits=(50, 99))
        middle = bar(items, Window(45, 65, 0, True), 20)
        self.assertEqual((middle.count(THUMB), middle[10], middle[19], middle[0]), (3, WAITS, WAITS, TRACK))
        plain = listed(99)
        top, end = bar(plain, Window(0, 20, -1, True), 20), bar(plain, Window(80, 100, 0, True), 20)
        self.assertEqual(([top[0], top[-1]], [end[0], end[-1]]), ([THUMB, TRACK], [TRACK, THUMB]))
        almost = bar(plain, Window(2, 21, 0, True), 20)
        self.assertEqual(almost[0], TRACK)

    def test_the_edges_name_the_part_in_view_and_the_hidden_waiting_sessions(self):
        items = listed(98, waits=(5, 57, 81))
        top, bottom = words(items, Window(11, 35, 0, True), 100)
        self.assertEqual(top, [("10 above", False), ("1 waiting above: 5", True)])
        self.assertEqual(bottom, [("13-36 of 100", False), ("2 waiting below: 57, 81", True)])
        many = listed(60, waits=tuple(range(41, 50)))
        self.assertEqual(words(many, Window(0, 10, -1, True), 60)[1][1], ("9 waiting below: 41, 42, 43, 44, 45 and 4 more", True))


if __name__ == "__main__":
    unittest.main()
