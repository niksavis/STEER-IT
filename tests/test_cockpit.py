import os
import re
import time
import unittest
from dataclasses import replace
from unittest import mock

from steer_it import cockpit, watch
from steer_it.session import Group, Kind, Session

NOW = 10_000.0
CARD = "      │ "
WIDE_CARD = "      │         "


def card_start(columns):
    return WIDE_CARD if columns >= 80 else CARD
PAGE_UP, PAGE_DOWN = "\x1b[5~", "\x1b[6~"


def one(name, group=Group.WORKING, folder="orchard", since=NOW - 60, **more):
    return Session(group, "claude", name, folder, "prunes", since, id=f"id-{name}", **more)


def shown(view, sessions, columns=100, rows=28, goals=None, prompts=None, told=None):
    view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: (told or {}).get(session.name, {}), lambda session: (prompts or {}).get(session.name, []), goals)
    bottom = cockpit.key_lines([*view.bar(), *watch.COMMON_KEYS], columns, cockpit.most_key_lines(rows))
    return cockpit.draw(view, [], NOW, columns, rows, bottom)


def numbers(view):
    return {row.session.name: row.number for row in view.rows}


class Selection(unittest.TestCase):
    def setUp(self):
        self.view = cockpit.View()

    def test_starts_on_the_first_session_that_waits(self):
        shown(self.view, [one("fig"), one("lime", Group.WAITING), one("kiwi", Group.IDLE)])
        self.assertEqual(self.view.selected().session.name, "lime")

    def test_stays_on_its_session_and_keeps_its_number_when_the_list_changes(self):
        sessions = [one("fig"), one("lime"), one("kiwi")]
        shown(self.view, sessions)
        before = numbers(self.view)
        self.view.press("\x1b[B", NOW)
        chosen = self.view.selected().session.name
        waits = [one("apple", Group.WAITING)] + [replace(session, group=Group.WAITING) if session.name == "kiwi" else session for session in reversed(sessions)]
        shown(self.view, waits)
        self.assertEqual(self.view.selected().session.name, chosen)
        self.assertEqual({name: numbers(self.view)[name] for name in before}, before)
        self.assertEqual(numbers(self.view)["apple"], 4)

    def test_a_number_is_never_used_again(self):
        shown(self.view, [one("fig"), one("lime")])
        shown(self.view, [one("lime")])
        shown(self.view, [one("lime"), one("pear")])
        self.assertEqual(numbers(self.view)["pear"], 3)

    def test_selects_nothing_when_its_session_is_gone_until_the_person_chooses(self):
        sessions = [one("fig", since=3), one("lime", since=2), one("kiwi", since=1)]
        shown(self.view, sessions)
        self.view.press("\x1bOB", NOW)
        self.view.press("\x1b[B", NOW)
        for _ in range(2):
            screen = shown(self.view, sessions[:2])
            self.assertIsNone(self.view.selected())
        text = "\n".join(line.text for line in screen.lines)
        self.assertIn("NO ROW SELECTED", text)
        self.assertNotIn("▶", text)
        self.assertNotIn(cockpit.SELECTED, [line.style for line in screen.lines])
        self.view.press("\x1b[B", NOW)
        self.assertEqual(self.view.selected().session.name, "lime")
        screen = shown(self.view, [])
        self.assertIsNone(self.view.selected())
        self.assertTrue(any("No session runs now" in line.text for line in screen.lines))

    def test_comes_back_to_its_session_after_one_failed_read(self):
        sessions = [one(f"tree-{number}", since=NOW - number) for number in range(5)]
        other = Session(Group.IDLE, "codex", "pear", "orchard", "", NOW, id="pear")
        for left in ([], [other]):
            with self.subTest(left=len(left)):
                shown(self.view, [*sessions, *left])
                self.view.press("4", NOW)
                chosen = self.view.selected().session.name
                shown(self.view, left)
                shown(self.view, [*sessions, *left])
                self.assertEqual(self.view.selected().session.name, chosen)

    def test_an_ended_session_stays_selected_after_one_failed_read(self):
        shown(self.view, [one("fig"), one("lime", since=NOW - 90)])
        self.view.press("2", NOW)
        ended = [one("fig"), one("lime", Group.STOPPED, since=NOW - 90)]
        for sessions in (ended, [], ended, ended):
            shown(self.view, sessions)
        self.assertEqual(self.view.selected().session.name, "lime")

    def test_a_number_goes_to_its_row_also_with_two_digits(self):
        shown(self.view, [one(f"tree-{number:02}", since=NOW - number) for number in range(12)])
        self.view.press("1", NOW)
        self.assertEqual(self.view.selected().number, 1)
        self.view.press("2", NOW + 0.2)
        self.assertEqual(self.view.selected().number, 12)
        self.view.press("3", NOW + 5)
        self.assertEqual(self.view.selected().number, 3)

    def test_a_slow_second_digit_still_counts_and_the_screen_asks_for_it(self):
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(12)]
        shown(self.view, sessions)
        self.assertIn(("number", "go to row (10: 1, then 0)"), self.view.bar())
        self.view.press("1", NOW)
        self.assertTrue(any("typed 1: type the next digit for row 10" in line.text for line in shown(self.view, sessions).lines))
        self.view.press("2", NOW + 4)
        self.assertEqual(self.view.selected().number, 12)
        self.view.press("1", NOW + 20)
        self.view.press("\x1b[B", NOW + 21)
        self.view.press("2", NOW + 22)
        self.assertEqual(self.view.selected().number, 2)

    def test_a_list_keeps_its_place_when_the_selected_row_is_gone(self):
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(40)]
        shown(self.view, sessions, 100, 30)
        for _ in range(30):
            self.view.press("\x1b[B", NOW)
        screen = shown(self.view, [session for session in sessions if session.name != "tree-30"], 100, 30)
        self.assertIsNone(self.view.selected())
        self.assertIn(32, [line.row for line in screen.lines])

    def test_two_sessions_with_one_name_are_two_rows(self):
        twins = [Session(Group.UNKNOWN, "codex", "", "", "", None) for _ in range(2)]
        shown(self.view, twins)
        self.view.press("\x1b[B", NOW)
        self.assertEqual((self.view.selected().number, len(self.view.rows)), (2, 2))

    def test_an_ended_session_is_folded_until_e_and_the_chosen_one_stays(self):
        sessions = [one("fig"), one("lime", Group.STOPPED)]
        screen = shown(self.view, sessions)
        self.assertEqual([row.session.name for row in self.view.rows], ["fig"])
        self.assertTrue(any("× 1 ended  [e] show  lime" in line.text for line in screen.lines))
        self.view.press("e", NOW)
        shown(self.view, sessions)
        self.assertEqual(len(self.view.rows), 2)
        self.view.press("e", NOW)
        shown(self.view, [one("fig", Group.STOPPED), one("kiwi")])
        self.assertEqual(self.view.selected().session.name, "fig")


def card_lines(lines):
    return [line for line in lines if line.row and line.text[1:].startswith(CARD[1:])]


def where(lines):
    found = [re.search(r"rows (\d+)-(\d+) of (\d+)", line.text) for line in lines]
    return [tuple(map(int, one.groups())) for one in found if one]


class Cards(unittest.TestCase):
    def test_a_session_shows_what_it_does_now_on_a_second_line(self):
        sessions = [one("fig"), one("lime", Group.WAITING), replace(one("kiwi", Group.IDLE), text="water each tree of the north field " * 6)]
        prompts = {"lime": [{"id": "gate-1", "tool": "Bash", "command": "gh pr merge 41 --squash"}]}
        doing = {"fig": ("prunes", cockpit.GREEN), "lime": ("Bash: gh pr merge 41 --squash", cockpit.NEEDS_LINE), "kiwi": (sessions[2].text, cockpit.IDLE_GREY)}
        for columns in (50, 80, 100, 140):
            with self.subTest(columns=columns):
                lines = shown(cockpit.View(), sessions, columns, 30, prompts=prompts).lines
                heads = next(line for line in lines if "SESSION" in line.text)
                self.assertNotIn("DOING NOW", heads.text)
                for name, (text, color) in doing.items():
                    place = next(place for place, line in enumerate(lines) if line.row and name in line.text)
                    row, card = lines[place], lines[place + 1]
                    self.assertEqual(card.row, row.row)
                    chosen = row.style == cockpit.SELECTED
                    start = card_start(columns)
                    self.assertEqual(card.text, cockpit.clip(("▌" + start[1:] if chosen else start) + text, columns))
                    self.assertEqual(card.marks[-1], (6, 7, cockpit.SELECTED_COLOURS.get(color, color) if chosen else color))
                    self.assertEqual(card.style, row.style)
                    self.assertNotIn(text[:20], row.text)
                self.assertTrue(card_lines(lines)[-1].text.endswith("…"))
                self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in lines))
                self.assertEqual(len(card_lines(lines)), 3)

    def test_cards_that_do_not_fit_fall_back_to_one_line_per_session(self):
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(8)]
        for columns in (50, 100):
            carded = {}
            for rows in range(14, 50):
                view = cockpit.View()
                lines = shown(view, sessions, columns, rows).lines
                carded[rows] = bool(card_lines(lines))
                if not carded[rows]:
                    rowed = [line for line in lines if line.row]
                    self.assertEqual(len(rowed), len({line.row for line in rowed}), (columns, rows))
                    self.assertTrue(all("prunes" in line.text for line in rowed), (columns, rows))
                    self.assertTrue(any("DOING NOW" in line.text for line in lines), (columns, rows))
                    self.assertEqual(len(rowed), 8 if rows >= 24 else len(rowed))
            self.assertIn(True, carded.values(), columns)
            first = min(rows for rows, cards in carded.items() if cards)
            self.assertTrue(all(cards == (rows >= first) for rows, cards in carded.items()), (columns, carded))
            bottom = len(cockpit.key_lines([*view.bar(), *watch.COMMON_KEYS], columns, cockpit.most_key_lines(first)))
            self.assertEqual(first, 3 + (1 + 2 * len(sessions)) + cockpit.DETAIL_AT_LEAST + 1 + bottom)

    def test_page_keys_move_the_list_by_a_page_and_keep_the_selected_row_visible(self):
        view = cockpit.View()
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(70)]
        lines = shown(view, sessions, 100, 30).lines
        self.assertEqual([found[::2] for found in where(lines)], [(1, 70)])
        self.assertIn(("PgDn", "page"), view.bar())
        self.assertNotIn(("PgUp", "page"), view.bar())
        self.assertTrue(any(re.fullmatch(r"  ↓ \d+ more   \[PgDn\] page   rows 1-\d+ of 70", line.text) for line in lines))
        pages = []
        for key in [PAGE_DOWN] * 6 + [PAGE_UP] * 6:
            order = [row.number for row in view.rows]
            seen = [order.index(line.row) + 1 for line in lines if line.row]
            self.assertEqual(where(lines), [(seen[0], seen[-1], 70)])
            self.assertIn(view.selected().number, [line.row for line in lines if line.style == cockpit.SELECTED])
            pages.append((seen[0], seen[-1]))
            view.press(key, NOW)
            lines = shown(view, sessions, 100, 30).lines
        down, up = pages[:7], pages[6:]
        self.assertEqual(down[-1][1], 70)
        self.assertGreaterEqual(len(set(down)), 4)
        self.assertEqual(up[-1][0], 1)
        for (start, end), (later, last) in zip(down, down[1:]):
            self.assertTrue(start < later <= end + 1 or start == later == down[-1][0], down)
        for (start, end), (earlier, last) in zip(up, up[1:]):
            self.assertTrue(earlier < start and last >= start - 1 or start == earlier == 1, up)
        self.assertNotIn(("PgUp", "page"), view.bar())


class Screen(unittest.TestCase):
    def test_the_chosen_row_is_on_the_screen_at_each_size(self):
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(30)]
        for columns, rows in ((100, 28), (50, 24), (200, 60), (44, 5), (30, 3)):
            view = cockpit.View()
            shown(view, sessions, columns, rows)
            for place in range(30):
                with self.subTest(columns=columns, rows=rows, place=place):
                    screen = shown(view, sessions, columns, rows)
                    chosen = [line for line in screen.lines if line.style == cockpit.SELECTED]
                    self.assertEqual([line.row for line in chosen], [place + 1])
                    self.assertLessEqual(len(screen.lines), rows)
                    self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen.lines), columns)
                view.press("\x1b[B", NOW)

    def test_the_bottom_line_names_each_key_that_works(self):
        sessions = [one("fig"), one("lime", Group.STOPPED), one("kiwi")]
        for columns, rows in ((100, 28), (50, 24), (40, 14), (80, 9), (30, 24)):
            text = "\n".join(line.text for line in shown(cockpit.View(), sessions, columns, rows).lines[-6:])
            for key in ("[↑↓] select", "[number] go to row", "[e] show ended", "[s] start session", "[b] goals, tasks", "[q] quit"):
                self.assertIn(key, text)

    def test_the_bottom_line_names_no_key_without_an_effect(self):
        view = cockpit.View()
        shown(view, [one("fig")])
        self.assertEqual(view.bar(), [])
        view.press("e", NOW)
        self.assertFalse(view.ended)
        alone = cockpit.View()
        shown(alone, [one("lime", Group.IDLE)])
        shown(alone, [one("lime", Group.STOPPED)])
        self.assertEqual(alone.bar(), [])

    def test_the_approval_key_shows_only_for_a_call_that_the_gate_holds(self):
        for prompt, key in (({"id": "gate-1", "answer": "answer on the page"}, True), ({"id": "other-1"}, False)):
            view = cockpit.View()
            shown(view, [one("fig", Group.WAITING)], prompts={"fig": [{"tool": "Bash", "command": "water", **prompt}]})
            self.assertEqual(("y", "approval page") in view.bar(), key)

    def test_a_session_that_does_not_work_shows_the_question_that_it_saved(self):
        for group, asks in ((Group.WAITING, True), (Group.IDLE, True), (Group.WORKING, False)):
            view = cockpit.View()
            session = one("fig", group)
            view.update([session], cockpit.identities([session]), lambda one: one.folder, lambda one: {"question": "north or south?"}, lambda one: [])
            text = "\n".join(line.text for line in cockpit.draw(view, [], NOW, 100, 28, []).lines)
            with self.subTest(group=group):
                self.assertEqual(text.count("asks: north or south?"), 2 if asks else 0)
                self.assertEqual("prunes; asks: north or south?" in text, group is Group.WAITING)

    def test_a_state_shows_with_a_symbol_a_word_and_a_color(self):
        lines = shown(cockpit.View(), [one(name, group) for name, group in (("fig", Group.WAITING), ("lime", Group.WAITING), ("kiwi", Group.WORKING), ("plum", Group.IDLE))]).lines
        lines = [line for line in lines if line.style != cockpit.SELECTED]
        for symbol, word, color in (("!", "WAITS", cockpit.NEEDS_YOU), ("●", "works", "38;5;114"), ("○", "idle", "38;5;248")):
            line = next(line for line in lines if re.search(rf"\d +{re.escape(symbol)} {word}", line.text))
            if line.style != cockpit.SELECTED:
                start, end, style = line.marks[0]
                self.assertEqual((line.text[start:end].split(), style), ([symbol, word], color))

    def test_a_heavy_line_starts_each_project_and_a_card_holds_each_row(self):
        sessions = [one("fig"), one("lime"), one("kiwi", folder="meadow"), one("plum", Group.WAITING)]
        for columns in (100, 170):
            lines = shown(cockpit.View(), sessions, columns, 40, {"orchard": "keep each tree green " * 12}).lines
            places = {line.row: place for place, line in enumerate(lines) if line.row}
            starts = {line.row: place for place, line in reversed(list(enumerate(lines))) if line.row}
            orchard = next(place for place, line in enumerate(lines) if line.title == "ORCHARD")
            first, second = sorted(starts.values())[2:4]
            self.assertEqual(first, orchard + 1)
            self.assertEqual((lines[first + 1].row, lines[first + 1].text, second), (lines[first].row, WIDE_CARD + "prunes", first + 2))
            self.assertEqual([line.title for line in lines if line.title][:3], ["! NEEDS YOU", "MEADOW", "ORCHARD"])
            for line in lines:
                if line.title:
                    self.assertTrue(line.text.startswith("━━ ") and line.text.endswith("━━"))
                    self.assertEqual(cockpit.width_of(line.text), columns)
            self.assertFalse(any("keep each tree" in line.text for line in lines[: max(places.values()) + 1]))

    def test_a_project_line_has_the_color_of_its_state_and_its_text_has_the_text_color_of_the_terminal(self):
        view = cockpit.View()
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(40)]
        first = next(line for line in shown(view, sessions, 100, 30).lines if line.title == "ORCHARD")
        for _ in range(35):
            view.press("\x1b[B", NOW)
        scrolled = next(line for line in shown(view, sessions, 100, 30).lines if line.title == "ORCHARD")
        self.assertEqual({first.style, scrolled.style}, {cockpit.GREEN})
        self.assertIn("\x1b[0;38;5;114;1;39m ORCHARD ", cockpit.painted(first, 100))
        self.assertRegex(cockpit.painted(scrolled, 100), r"\x1b\[0;38;5;114;1;39m ORCHARD \x1b\[0;38;5;114m\x1b\[0;38;5;114;39m↑ \d+ more \x1b\[0;38;5;114m━")

    def test_a_project_line_is_green_when_one_session_works_and_grey_when_all_are_idle(self):
        view = cockpit.View()
        sessions = [one("fig", Group.IDLE), one("lime"), one("kiwi", Group.IDLE, "meadow"), one("plum", Group.WAITING, "meadow"), one("pear", Group.UNKNOWN, "barn"), one("peach", Group.IDLE, "barn")]
        lines = {line.title: line.style for line in shown(view, sessions, 100, 40).lines}
        self.assertEqual([lines[title] for title in ("ORCHARD", "MEADOW", "BARN")], [cockpit.GREEN, cockpit.IDLE_GREY, cockpit.STATES[Group.UNKNOWN][2]])
        sessions[1] = replace(sessions[1], group=Group.IDLE)
        self.assertEqual(next(line.style for line in shown(view, sessions, 100, 40).lines if line.title == "ORCHARD"), cockpit.IDLE_GREY)

    def test_each_colour_on_a_coloured_background_is_readable(self):
        def light(number):
            levels = [0, 95, 135, 175, 215, 255]
            parts = [levels[(number - 16) // step % 6] / 255 for step in (36, 6, 1)]
            red, green, blue = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
            return 0.2126 * red + 0.7152 * green + 0.0722 * blue

        def grey(number):
            level = (8 + 10 * (number - 232)) / 255
            return ((level + 0.055) / 1.055) ** 2.4 if level > 0.04045 else level / 12.92

        states = [style for _, _, style in cockpit.STATES.values() if style != cockpit.NEEDS_YOU]
        cells = [cockpit.SELECTED_COLOURS.get(style, style) for style in (*states, *cockpit.TOOL_COLOURS.values(), cockpit.SESSION_NAME, cockpit.GREY, cockpit.NEEDS_LINE)]
        pairs = [(cockpit.NEEDS_YOU, cockpit.NEEDS_YOU), *((style, cockpit.SELECTED) for style in (cockpit.SELECTED, *cells))]
        for style, behind in pairs:
            text, back = (int(re.search(rf"{layer};5;(\d+)", part).group(1)) for layer, part in ((38, style), (48, behind)))
            with self.subTest(text=text, back=back):
                self.assertGreaterEqual(((light(text) if text < 232 else grey(text)) + 0.05) / (light(back) + 0.05), 4.5)

    def test_a_thin_line_and_space_part_the_table_from_the_selected_session(self):
        for count, rows in ((1, 24), (5, 30), (5, 40), (20, 60)):
            for gone in (False, True):
                with self.subTest(count=count, rows=rows, gone=gone):
                    view = cockpit.View()
                    sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(count)]
                    shown(view, sessions, 100, rows)
                    if gone:
                        view.wanted = ("claude", "gone", "", 1)
                    lines = shown(view, sessions, 100, rows).lines
                    head = next(place for place, line in enumerate(lines) if line.title.startswith(("SELECTED", "NO ROW")))
                    self.assertEqual([line.text for line in lines[head - 2 : head]], [cockpit.THIN * 100, ""])
                    self.assertNotIn(lines[head - 3].text, ("", cockpit.THIN * 100))
                    self.assertEqual(len(lines), rows)

    def test_a_full_window_drops_the_space_and_shows_each_session_and_the_whole_prompt(self):
        command = " ".join(f"tree{number:03}" for number in range(70))
        sessions = [one("plum", Group.WAITING), *[one(f"tree-{number}", since=NOW - number) for number in range(6)]]
        for rows in range(26, 50):
            with self.subTest(rows=rows):
                lines = shown(cockpit.View(), sessions, 140, rows, prompts={"plum": [{"id": "gate-1", "tool": "Bash", "command": command, "answer": "answer on the page"}]}).lines
                self.assertEqual((len({line.row for line in lines if line.row}), len(lines)), (7, rows))
                if rows >= 30:
                    self.assertTrue(any("tree069" in line.text for line in lines))
        self.assertIn("", [line.text for line in lines])

    def test_a_small_window_drops_the_space_and_no_row(self):
        sessions = [one(f"tree-{number}", since=NOW - number) for number in range(5)]
        for rows in range(17, 30):
            with self.subTest(rows=rows):
                lines = shown(cockpit.View(), sessions, 100, rows).lines
                self.assertEqual(len({line.row for line in lines if line.row}), 5)
                self.assertTrue(any(line.title.startswith("SELECTED") for line in lines))
                self.assertIn("[q] quit", lines[-1].text)

    def test_a_list_that_is_too_long_for_lines_underlines_each_row_and_stays_so(self):
        view = cockpit.View()
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(40)]
        for _ in range(40):
            lines = shown(view, sessions, 100, 30, {"orchard": "keep each tree green " * 12}).lines
            rows = [line for line in lines if line.row]
            self.assertEqual({line.style for line in rows}, {cockpit.SELECTED, cockpit.UNDERLINED})
            self.assertEqual([line.row for line in rows], list(range(rows[0].row, rows[0].row + len(rows))))
            self.assertIn("\x1b[0;4;38;5;114m", cockpit.painted(next(line for line in rows if line.style == cockpit.UNDERLINED), 100))
            view.press("\x1b[B", NOW)

    def test_the_row_style_does_not_change_with_the_selection(self):
        sessions = [one("fig", Group.WAITING), one("lime")]
        prompts = {"fig": [{"id": "gate-1", "tool": "Bash", "command": "water", "answer": "answer on the page"}]}
        for rows in range(14, 30):
            view = cockpit.View()
            styles = []
            for _ in range(2):
                lines = shown(view, sessions, 100, rows, prompts=prompts).lines
                styles.append({line.style for line in lines if line.row})
                view.press("\x1b[B", NOW)
            self.assertEqual(styles[0], styles[1], rows)

    def test_the_selected_name_has_the_accent_of_the_heading_and_each_cell_keeps_its_colour(self):
        for group, symbol, colour in ((Group.WORKING, "●", cockpit.GREEN), (Group.WAITING, "!", cockpit.NEEDS_YOU), (Group.IDLE, "○", "38;5;252")):
            with self.subTest(group=group):
                lines = shown(cockpit.View(), [one("fig", group), one("lime", group, since=NOW - (30 if group is Group.WAITING else 90))], 100, 40).lines
                row, card = [line for line in lines if line.style == cockpit.SELECTED]
                heading = next(line for line in lines if line.title.startswith("SELECTED"))
                accent = heading.marks[0][2]
                self.assertEqual((heading.style, style_at(row, row.text.index("fig")), style_at(row, 0), style_at(card, 0)), (accent,) * 4)
                self.assertEqual((row.text[0], card.text[0]), ("▶", "▌"))
                self.assertEqual(style_at(row, row.text.index(symbol)), colour)
                self.assertEqual(style_at(row, row.text.index("claude")), cockpit.TOOL_COLOURS["claude"])
                painted = cockpit.painted(row, 100)
                self.assertIn(f"\x1b[0;{cockpit.SELECTED};{accent}mfig", painted)
                self.assertNotRegex(painted.split("fig")[0].rsplit("\x1b[", 1)[1], r"(^|;)(231|39)m")
                self.assertTrue(cockpit.painted(row, 100, colour=False).startswith("▶"))

    def test_a_scrolled_list_names_the_project_of_its_first_row(self):
        view = cockpit.View()
        sessions = [one(f"tree-{number:02}", since=NOW - number) for number in range(40)]
        shown(view, sessions, 100, 30)
        for _ in range(35):
            view.press("\x1b[B", NOW)
        top = shown(view, sessions, 100, 30).lines[3]
        hidden = next(line.row for line in shown(view, sessions, 100, 30).lines if line.row) - 1
        self.assertIn(f"ORCHARD ↑ {hidden} more ━━", top.text)

    def test_a_session_that_asks_counts_at_the_top_and_stands_with_the_waiting_ones(self):
        view = cockpit.View()
        sessions = [one("fig"), one("lime", Group.WAITING, since=NOW - 300), one("kiwi", Group.IDLE), one("plum", Group.IDLE), one("pear")]
        told = {name: {"question": "north or south?", "asked_at": NOW - 130} for name in ("kiwi", "pear")}
        lines = shown(view, sessions, told=told).lines
        self.assertTrue(lines[0].text.startswith(" ! 2 WAIT FOR YOU   ● 2 work   ○ 1 idle"))
        self.assertEqual([row.session.name for row in view.rows][:2], ["lime", "kiwi"])
        self.assertRegex(lines[4].text, r"^▶. +\d +! WAITS +lime .* 5m")
        asks = next(place for place, line in enumerate(lines) if "! ASKS" in line.text)
        self.assertRegex(lines[asks].text, r"^ . *\d +! ASKS +kiwi .* 2m")
        self.assertEqual((lines[asks + 1].row, lines[asks + 1].text), (lines[asks].row, WIDE_CARD + "asks: north or south?"))
        self.assertTrue(shown(view, sessions).lines[0].text.startswith(" ! 1 WAITS FOR YOU"))

    def test_the_detail_shows_the_whole_goal_that_the_list_cuts(self):
        goal = "keep each tree of the orchard green through the whole dry summer and say when one of them needs more water"
        text = " ".join(" ".join(line.text.split()) for line in shown(cockpit.View(), [one("fig")], goals={"orchard": goal}).lines)
        self.assertIn(f"goal of orchard: {goal}", text)

    def test_a_command_that_is_not_readable_is_not_marked_as_shown(self):
        sessions = [one("steer-it-cockpit-reader", Group.WAITING), one("steer-it-cockpit-writer", Group.WAITING, since=NOW - 90)]
        prompts = {session.name: [{"id": f"gate-{session.name}", "tool": "mcp__orchard__water_each_tree_in_the_north_field", "command": "north"}] for session in sessions}
        self.assertEqual(shown(cockpit.View(), sessions, 50, 24, prompts=prompts).shown, ["gate-steer-it-cockpit-writer"])
        self.assertEqual(len(shown(cockpit.View(), sessions, 200, 24, prompts=prompts).shown), 2)

    def test_a_cut_command_keeps_a_readable_start_in_a_narrow_window(self):
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number} " + "with the long hose " * 9} for number in range(3)]
        screen = shown(cockpit.View(), [one("fig", Group.WAITING)], 50, 24, prompts={"fig": calls})
        text = "\n".join(line.text for line in screen.lines)
        for number in range(len(screen.shown)):
            self.assertIn(f"water tree{number} with the long", text)

    def test_wide_goals_end_with_a_mark_inside_the_window(self):
        for line in shown(cockpit.View(), [one("fig")], 50, 24, goals={"orchard": "水" * 90}).lines:
            self.assertLessEqual(cockpit.width_of(line.text), 50)

    def test_two_records_that_differ_at_the_end_look_different(self):
        sessions = [one("fig"), one("lime")]
        told = {"fig": {"task": "orchard-u1elm.21040"}, "lime": {"task": "orchard-u1elm.21041"}}
        for columns in (100, 140):
            rows = {line.row: line.text for line in shown(cockpit.View(), sessions, columns, 30, told=told).lines if line.row and "│" not in line.text}
            cells = {text[text.index("claude") + 9 :].split()[0] for text in rows.values()}
            self.assertEqual(len(cells), 2, (columns, rows))
            self.assertTrue(all(cell.startswith("orchard") and cell.endswith(("21040", "21041")) for cell in cells), cells)

    def test_paint_keeps_the_width_of_wide_text(self):
        line = cockpit.Line(cockpit.fit("水水水水", 5) + "|")
        self.assertEqual((line.text, cockpit.painted(line, 8)), ("水水…|", "\x1b[0m水水…|  \x1b[0m"))

    def test_arrow_keys_are_one_key_and_escape_is_another(self):
        self.assertEqual(cockpit.tokens("a\x1b[B\x1bOA\x1b5"), ["a", "\x1b[B", "\x1bOA", "\x1b", "5"])


class Brand(unittest.TestCase):
    def amber_marks(self, line):
        return [(start, end) for start, end, style in line.marks if "38;5;221" in style]

    def test_a_wide_cockpit_title_ends_with_the_amber_badge_and_the_clock(self):
        clock = time.strftime("%H:%M", time.localtime(NOW))
        title = shown(cockpit.View(), [one("fig")], 100, 30).lines[0]
        self.assertTrue(title.text.endswith(f"» STEER-IT!  {clock} "), title.text)
        start = title.text.index("» STEER-IT!")
        self.assertEqual(self.amber_marks(title), [(start, start + len("» STEER-IT!"))])
        self.assertIn("m» STEER-IT!\x1b[0m", cockpit.painted(title, 100))

    def test_a_narrow_cockpit_title_shows_only_the_clock(self):
        clock = time.strftime("%H:%M", time.localtime(NOW))
        title = shown(cockpit.View(), [one("fig")], 50, 30).lines[0]
        self.assertNotIn("STEER", title.text)
        self.assertTrue(title.text.endswith(f" {clock} "), title.text)
        self.assertEqual(self.amber_marks(title), [])

    def test_the_board_title_carries_the_same_badge_when_wide_and_only_the_clock_when_narrow(self):
        clock = time.strftime("%H:%M:%S", time.localtime(NOW))
        wide = watch.board([], [], NOW, 100, 30, False, True)[0][0]
        self.assertTrue(wide.text.endswith(f"» STEER-IT!  {clock} "), wide.text)
        start = wide.text.index("» STEER-IT!")
        self.assertEqual(self.amber_marks(wide), [(start, start + len("» STEER-IT!"))])
        narrow = watch.board([], [], NOW, 50, 30, False, True)[0][0]
        self.assertNotIn("STEER", narrow.text)
        self.assertEqual(self.amber_marks(narrow), [])

    def test_the_badge_never_costs_a_count_or_the_clock(self):
        clock = time.strftime("%H:%M", time.localtime(NOW))
        sessions = [one("a", Group.UNKNOWN), *(one(name) for name in "bcd"), *(one(name, Group.IDLE) for name in "ef")]
        for columns in range(50, 80):
            title = shown(cockpit.View(), sessions, columns, 30).lines[0].text
            self.assertIn(clock, title, columns)
            if "STEER-IT" in title:
                self.assertTrue(all(count in title for count in ("● 3 work", "○ 2 idle")), (columns, title))

    def test_a_long_board_title_keeps_its_clock_at_every_width(self):
        clock = time.strftime("%H:%M:%S", time.localtime(NOW))
        for columns in range(50, 80):
            title = watch.board([], [f"note {number}" for number in range(140)], NOW, columns, 30, False, True)[0][0].text
            self.assertIn("lines 1-28 of 14", title, columns)
            self.assertIn(clock, title, columns)
            self.assertLessEqual(len(title), columns)


def tool_session(name, tool, group=Group.WORKING, **more):
    return Session(group, tool, name, "orchard", "prunes", NOW - 60, id=f"id-{name}", **more)


def style_at(line, index):
    return next((style for start, end, style in line.marks if start <= index < end), line.style)


def column(text, index):
    return cockpit.width_of(text[:index])


def row_line(lines, name):
    return next(line for line in lines if line.row and f" {name} " in line.text)


MARKS = {Kind.WINDOW: "▣", Kind.BACKGROUND: "◌", Kind.STARTED: "↳", Kind.UNKNOWN: "┆"}


class SessionKinds(unittest.TestCase):
    def sessions(self):
        return [one("fig", kind=Kind.WINDOW), one("lime", kind=Kind.BACKGROUND), one("kiwi", kind=Kind.STARTED, parent="Orchestrator"), one("plum")]

    def test_each_row_shows_its_kind_in_the_second_column_of_its_first_line(self):
        for columns, rows in ((60, 30), (100, 30), (100, 12), (200, 40)):
            lines = shown(cockpit.View(), self.sessions(), columns, rows).lines
            for session in self.sessions():
                with self.subTest(columns=columns, rows=rows, name=session.name):
                    self.assertEqual(row_line(lines, session.name).text[1], MARKS[session.kind])

    def test_a_session_of_unknown_kind_is_not_marked_as_a_window(self):
        lines = shown(cockpit.View(), [one("fig"), one("plum")], 100, 30).lines
        self.assertEqual(row_line(lines, "plum").text[1], "┆")
        self.assertNotIn("▣", "".join(line.text for line in lines))
        self.assertIn("unknown", row_line(lines, "plum").text)

    def test_each_kind_has_its_word_on_the_first_line_of_a_card(self):
        lines = shown(cockpit.View(), self.sessions(), 120, 40).lines
        words = {"fig": "window", "lime": "background", "kiwi": "sub of Orchestrator", "plum": "unknown"}
        for name, word in words.items():
            self.assertIn(f"  {word}", row_line(lines, name).text, name)

    def test_a_started_session_names_the_session_that_started_it(self):
        for columns, rows in ((100, 12), (100, 30), (200, 40)):
            with self.subTest(columns=columns, rows=rows):
                view = cockpit.View()
                lines = shown(view, self.sessions(), columns, rows).lines
                started = next(row.number for row in view.rows if row.session.name == "kiwi")
                self.assertTrue(any("Orchestrator" in line.text for line in lines if line.row == started))

    def test_a_started_session_that_does_nothing_names_its_parent_without_a_colon(self):
        idle = replace(one("kiwi", Group.IDLE, kind=Kind.STARTED, parent="Orchestrator"), text="")
        for rows in (12, 30):
            with self.subTest(rows=rows):
                view = cockpit.View()
                lines = shown(view, [one("fig"), idle], 100, rows).lines
                number = next(row.number for row in view.rows if row.session.name == "kiwi")
                texts = [line.text.rstrip() for line in lines if line.row == number]
                self.assertTrue(any(text.endswith("started by Orchestrator") or "started by Orchestrator " in text for text in texts), texts)
                self.assertFalse(any("Orchestrator:" in text for text in texts), texts)

    def test_the_detail_names_the_kind_of_the_selected_session(self):
        for session, told in ((one("fig", kind=Kind.WINDOW), "window session"), (one("fig", kind=Kind.STARTED, parent="Orchestrator"), "started by Orchestrator"), (one("fig"), "kind unknown")):
            heading = next(line.text for line in shown(cockpit.View(), [session], 120, 30).lines if line.text.startswith("━━ SELECTED"))
            self.assertIn(told, heading)


class Columns(unittest.TestCase):
    HEADS = ("#", "STATE", "SESSION", "TOOL", "RECORD", "KIND", "DOING NOW", "FOR")

    def sessions(self, count):
        listed = [tool_session(f"tree-{number:02}", ("claude", "codex", "copilot")[number % 3], kind=Kind.WINDOW) for number in range(count)]
        return [*listed, tool_session("水水", "copilot", kind=Kind.BACKGROUND)]

    def values(self, row, line):
        text = line.text
        return {
            "#": lambda: text.index(str(row.number), 2),
            "STATE": lambda: text.index("●"),
            "SESSION": lambda: text.index(row.session.name),
            "TOOL": lambda: text.index(f" {row.session.tool} ") + 1,
            "RECORD": lambda: text.index("rec-7"),
            "KIND": lambda: text.index(" window") + 1 if " window" in text else text.index(" background") + 1,
            "DOING NOW": lambda: text.index("prunes"),
            "FOR": lambda: text.rindex("1m"),
        }

    def test_each_header_starts_in_the_column_of_its_values(self):
        for columns in (60, 80, 120, 200):
            for count, rows in ((2, 40), (12, 20)):
                with self.subTest(columns=columns, count=count):
                    view = cockpit.View()
                    lines = shown(view, self.sessions(count), columns, rows, told={session.name: {"task": "rec-7"} for session in self.sessions(count)}).lines
                    heads = next(line for line in lines if "SESSION" in line.text and not line.row)
                    rows_of = {row.number: row for row in view.rows}
                    checked = 0
                    for line in lines:
                        if not line.row or line.style == cockpit.SELECTED or "│" in line.text:
                            continue
                        row = rows_of[line.row]
                        for head, index in self.values(row, line).items():
                            if f" {head} " in f" {heads.text} ":
                                self.assertEqual(column(line.text, index()), column(heads.text, heads.text.index(head)), (head, line.text, heads.text))
                                checked += 1
                    self.assertGreater(checked, 6)

    def test_line_two_starts_under_session_from_80_columns(self):
        for columns, start in ((60, 8), (80, None), (120, None), (200, None)):
            with self.subTest(columns=columns):
                lines = shown(cockpit.View(), [one("fig"), one("lime")], columns, 30).lines
                heads = next(line for line in lines if "SESSION" in line.text and not line.row)
                card = next(line for line in lines if line.row and "│" in line.text)
                self.assertEqual(column(card.text, card.text.index("prunes")), start or column(heads.text, heads.text.index("SESSION")))
                self.assertEqual(card.text.index("│"), heads.text.index("STATE"))


class Colours(unittest.TestCase):
    def lines(self):
        view = cockpit.View()
        sessions = [one("plum", Group.WAITING), tool_session("fig", "claude"), tool_session("kiwi", "copilot", Group.IDLE), tool_session("pear", "codex")]
        shown(view, sessions, 120, 40, told={"fig": {"task": "rec-7"}})
        view.choose(next(row.number for row in view.rows if row.session.name == "pear"))
        return shown(view, sessions, 120, 40, told={"fig": {"task": "rec-7"}}).lines

    def test_the_tool_the_record_and_the_name_have_their_colours(self):
        lines = self.lines()
        fig, kiwi = row_line(lines, "fig"), row_line(lines, "kiwi")
        self.assertEqual(style_at(fig, fig.text.index(" claude ") + 1), "38;5;173")
        self.assertEqual(style_at(kiwi, kiwi.text.index(" copilot ") + 1), "38;5;141")
        self.assertEqual(style_at(fig, fig.text.index("rec-7")), "38;5;244")
        self.assertEqual(style_at(fig, fig.text.index("fig")), "1;38;5;117")
        self.assertIn("\x1b[0;1;38;5;117mfig", cockpit.painted(fig, 120))
        self.assertNotIn("38;5;117", cockpit.painted(fig, 120, colour=False))
        self.assertIn("\x1b[0;38;5;173mclaude", cockpit.painted(fig, 120))

    def test_codex_keeps_the_text_colour_of_the_terminal(self):
        line = next(line for line in shown(cockpit.View(), [tool_session("fig", "claude"), tool_session("pear", "codex")], 120, 40).lines if line.row and " pear " in line.text)
        self.assertNotEqual(line.style, cockpit.SELECTED)
        self.assertEqual(style_at(line, line.text.index(" codex ") + 1), "")

    def test_each_state_has_the_colour_of_its_meaning(self):
        lines = self.lines()
        for name, word, colour in (("plum", "WAITS", cockpit.NEEDS_YOU), ("fig", "works", "38;5;114")):
            line = row_line(lines, name)
            self.assertEqual(style_at(line, line.text.index(word)), colour, name)
        kiwi = row_line(lines, "kiwi")
        self.assertRegex(style_at(kiwi, kiwi.text.index("idle")), r"^38;5;(23[2-9]|24[0-9]|25[0-5])$")

    def test_no_colour_draws_no_escape_at_all(self):
        for line in self.lines():
            self.assertNotIn("\x1b", cockpit.painted(line, 120, colour=False))
            self.assertEqual(cockpit.painted(line, 120, colour=False).rstrip(), line.text.rstrip())

    def test_the_no_color_variable_turns_colour_off(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(cockpit.coloured())
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            self.assertTrue(cockpit.coloured())
        with mock.patch.dict(os.environ):
            os.environ.pop("NO_COLOR", None)
            self.assertTrue(cockpit.coloured())


if __name__ == "__main__":
    unittest.main()
