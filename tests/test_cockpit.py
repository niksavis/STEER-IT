import re
import unittest
from dataclasses import replace

from steerly import cockpit, watch
from steerly.session import Group, Session

NOW = 10_000.0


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
        for symbol, word, color in (("!", "WAITS", cockpit.NEEDS_YOU), ("●", "works", "38;5;114"), ("○", "idle", "38;5;75")):
            line = next(line for line in lines if re.search(rf"\d {re.escape(symbol)} {word}", line.text))
            if line.style != cockpit.SELECTED:
                start, end, style = line.marks[0]
                self.assertEqual((line.text[start:end].split(), style), ([symbol, word], color))

    def test_a_heavy_line_starts_each_project_and_a_thin_line_parts_its_rows(self):
        sessions = [one("fig"), one("lime"), one("kiwi", folder="meadow"), one("plum", Group.WAITING)]
        for columns in (100, 170):
            lines = shown(cockpit.View(), sessions, columns, 40, {"orchard": "keep each tree green " * 12}).lines
            places = {line.row: place for place, line in enumerate(lines) if line.row}
            orchard = next(place for place, line in enumerate(lines) if line.title == "ORCHARD")
            first, second = sorted(places.values())[2:4]
            self.assertEqual(first, orchard + 1)
            self.assertEqual((lines[first + 1].text, second), (cockpit.THIN * columns, first + 2))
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

    def test_a_project_line_is_green_when_one_session_works_and_blue_when_all_are_idle(self):
        view = cockpit.View()
        sessions = [one("fig", Group.IDLE), one("lime"), one("kiwi", Group.IDLE, "meadow"), one("plum", Group.WAITING, "meadow"), one("pear", Group.UNKNOWN, "barn"), one("peach", Group.IDLE, "barn")]
        lines = {line.title: line.style for line in shown(view, sessions, 100, 40).lines}
        self.assertEqual([lines[title] for title in ("ORCHARD", "MEADOW", "BARN")], [cockpit.GREEN, cockpit.BLUE, cockpit.STATES[Group.UNKNOWN][2]])
        sessions[1] = replace(sessions[1], group=Group.IDLE)
        self.assertEqual(next(line.style for line in shown(view, sessions, 100, 40).lines if line.title == "ORCHARD"), cockpit.BLUE)

    def test_each_colored_background_has_white_text_that_is_readable(self):
        def light(number):
            levels = [0, 95, 135, 175, 215, 255]
            parts = [levels[(number - 16) // step % 6] / 255 for step in (36, 6, 1)]
            red, green, blue = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
            return 0.2126 * red + 0.7152 * green + 0.0722 * blue

        for style in (cockpit.NEEDS_YOU, cockpit.SELECTED):
            text, back = re.fullmatch(r"1;38;5;(\d+);48;5;(\d+)", style).groups()
            self.assertEqual(text, "231")
            self.assertGreaterEqual((light(231) + 0.05) / (light(int(back)) + 0.05), 4.5)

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
                self.assertEqual((len([line for line in lines if line.row]), len(lines)), (7, rows))
                if rows >= 30:
                    self.assertTrue(any("tree069" in line.text for line in lines))
        self.assertIn("", [line.text for line in lines])

    def test_a_small_window_drops_the_space_and_no_row(self):
        sessions = [one(f"tree-{number}", since=NOW - number) for number in range(5)]
        for rows in range(17, 30):
            with self.subTest(rows=rows):
                lines = shown(cockpit.View(), sessions, 100, rows).lines
                self.assertEqual(len([line for line in lines if line.row]), 5)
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

    def test_the_selected_row_sets_both_of_its_colors_and_no_other(self):
        line = next(line for line in shown(cockpit.View(), [one("fig")]).lines if line.row)
        self.assertRegex(line.style, r"38;5;\d+;48;5;\d+")
        self.assertEqual((line.marks, line.text[0]), ((), "▶"))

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
        self.assertEqual([row.session.name for row in view.rows][:2], ["kiwi", "lime"])
        self.assertRegex(lines[4].text, r"^▶ +\d ! ASKS +kiwi .*asks: north or south\? .* 2m")
        self.assertTrue(shown(view, sessions).lines[0].text.startswith(" ! 1 WAITS FOR YOU"))

    def test_the_detail_shows_the_whole_goal_that_the_list_cuts(self):
        goal = "keep each tree of the orchard green through the whole dry summer and say when one of them needs more water"
        text = " ".join(" ".join(line.text.split()) for line in shown(cockpit.View(), [one("fig")], goals={"orchard": goal}).lines)
        self.assertIn(f"goal of orchard: {goal}", text)

    def test_a_command_that_is_not_readable_is_not_marked_as_shown(self):
        sessions = [one("steerly-cockpit-reader", Group.WAITING), one("steerly-cockpit-writer", Group.WAITING, since=NOW - 90)]
        prompts = {session.name: [{"id": f"gate-{session.name}", "tool": "mcp__orchard__water_each_tree", "command": "north"}] for session in sessions}
        self.assertEqual(shown(cockpit.View(), sessions, 50, 24, prompts=prompts).shown, ["gate-steerly-cockpit-reader"])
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

    def test_paint_keeps_the_width_of_wide_text(self):
        line = cockpit.Line(cockpit.fit("水水水水", 5) + "|")
        self.assertEqual((line.text, cockpit.painted(line, 8)), ("水水…|", "\x1b[0m水水…|  \x1b[0m"))

    def test_arrow_keys_are_one_key_and_escape_is_another(self):
        self.assertEqual(cockpit.tokens("a\x1b[B\x1bOA\x1b5"), ["a", "\x1b[B", "\x1bOA", "\x1b", "5"])


if __name__ == "__main__":
    unittest.main()
