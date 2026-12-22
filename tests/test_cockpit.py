import os
import re
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cells, cockpit, scene, team
from steer_it.session import Group, Kind, Session

NOW = 10_000.0
UP, DOWN = "\x1b[A", "\x1b[B"
PAGE_UP, PAGE_DOWN = "\x1b[5~", "\x1b[6~"


def one(name, group=Group.WORKING, folder="orchard", since=NOW - 60, **more):
    return Session(group, "claude", name, folder, "prunes", since, id=f"id-{name}", **more)


def shown(view, sessions, columns=100, rows=28, goals=None, prompts=None, told=None):
    view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: (told or {}).get(session.name, {}), lambda session: (prompts or {}).get(session.name, []), goals)
    return scene.draw(view, [], NOW, columns, rows, cockpit.key_lines(team.keys(view), columns, 1))


def texts(screen):
    return "\n".join(line.text for line in screen.lines)


def trees(count):
    return [one(f"tree-{number:02}", since=NOW - number) for number in range(count)]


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
        self.view.press(DOWN, NOW)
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
        self.view.press(DOWN, NOW)
        for _ in range(2):
            screen = shown(self.view, sessions[:2])
            self.assertIsNone(self.view.selected())
        self.assertNotIn("►", texts(screen))
        self.view.press(DOWN, NOW)
        self.assertEqual(self.view.selected().session.name, "lime")
        screen = shown(self.view, [])
        self.assertIsNone(self.view.selected())
        self.assertIn("no session runs", texts(screen).lower())

    def test_comes_back_to_its_session_after_one_failed_read(self):
        sessions = [one(f"tree-{number}", since=NOW - number) for number in range(5)]
        other = Session(Group.IDLE, "codex", "pear", "orchard", "", NOW, id="pear")
        for left in ([], [other]):
            with self.subTest(left=len(left)):
                shown(self.view, [*sessions, *left])
                self.view.choose(4)
                chosen = self.view.selected().session.name
                shown(self.view, left)
                shown(self.view, [*sessions, *left])
                self.assertEqual(self.view.selected().session.name, chosen)

    def test_an_ended_session_stays_selected_after_one_failed_read(self):
        shown(self.view, [one("fig"), one("lime", since=NOW - 90)])
        self.view.choose(numbers(self.view)["lime"])
        ended = [one("fig"), one("lime", Group.STOPPED, since=NOW - 90)]
        for sessions in (ended, [], ended, ended):
            shown(self.view, sessions)
        self.assertEqual(self.view.selected().session.name, "lime")

    def test_a_digit_never_moves_the_selection(self):
        shown(self.view, trees(12))
        for digit in "0123456789":
            self.view.press(digit, NOW)
            self.assertEqual(self.view.selected().number, 1)

    def test_a_list_keeps_its_place_when_the_selected_row_is_gone(self):
        sessions = trees(40)
        shown(self.view, sessions, 100, 30)
        for _ in range(30):
            self.view.press(DOWN, NOW)
        shown(self.view, [session for session in sessions if session.name != "tree-30"], 100, 30)
        self.assertIsNone(self.view.selected())
        self.view.press(DOWN, NOW)
        self.assertEqual(self.view.selected().session.name, "tree-31")

    def test_two_sessions_with_one_name_are_two_rows(self):
        twins = [Session(Group.UNKNOWN, "codex", "", "", "", None) for _ in range(2)]
        shown(self.view, twins)
        self.view.press(DOWN, NOW)
        self.assertEqual((self.view.selected().number, len(self.view.rows)), (2, 2))

    def test_an_ended_session_is_folded_until_e_and_the_chosen_one_stays(self):
        sessions = [one("fig"), one("lime", Group.STOPPED)]
        screen = shown(self.view, sessions)
        self.assertEqual([row.session.name for row in self.view.rows], ["fig"])
        self.assertIn("× 1 ended", texts(screen))
        self.view.press("e", NOW)
        self.assertIn("lime", texts(shown(self.view, sessions)))
        self.assertEqual(len(self.view.rows), 2)
        self.view.press("e", NOW)
        shown(self.view, [one("fig", Group.STOPPED), one("kiwi")])
        self.assertEqual(self.view.selected().session.name, "fig")

    def test_e_does_nothing_when_no_session_ended(self):
        shown(self.view, [one("fig")])
        self.view.press("e", NOW)
        self.assertFalse(self.view.ended)

    def test_the_groups_stand_in_a_fixed_order_and_the_unclear_ones_longest_first(self):
        sessions = [one("idle", Group.IDLE), one("works"), one("maybe-new", Group.UNKNOWN), one("maybe-old", Group.UNKNOWN, since=NOW - 900), one("watcher", Group.IDLE), one("boss"), one("new-question", Group.WAITING), one("old-question", Group.WAITING, since=NOW - 500)]
        shown(self.view, sessions, told={"boss": {"role": "orchestrator"}, "watcher": {"role": "overseer"}})
        self.assertEqual([row.name for row in self.view.rows], ["old-question", "new-question", "boss", "watcher", "maybe-old", "maybe-new", "works", "idle"])


class Text(unittest.TestCase):
    def test_paint_keeps_the_width_of_wide_text(self):
        line = cockpit.Line(cockpit.fit("水水水水", 5) + "|")
        self.assertEqual((line.text, cockpit.painted(line, 8)), ("水水…|", "\x1b[0m水水…|  \x1b[0m"))

    def test_arrow_keys_are_one_key_and_escape_is_another(self):
        self.assertEqual(cockpit.tokens("a\x1b[B\x1bOA\x1b5"), ["a", "\x1b[B", "\x1bOA", "\x1b", "5"])

    def test_the_no_color_variable_turns_colour_off(self):
        for value, coloured in (("1", False), ("", True), (None, True)):
            with self.subTest(value=value), mock.patch.dict(os.environ):
                os.environ.pop("NO_COLOR", None)
                if value is not None:
                    os.environ["NO_COLOR"] = value
                self.assertEqual(cells.coloured(), coloured)

    def test_each_colour_on_a_coloured_background_is_readable(self):
        def light(number):
            levels = [0, 95, 135, 175, 215, 255]
            parts = [levels[(number - 16) // step % 6] / 255 for step in (36, 6, 1)]
            red, green, blue = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
            return 0.2126 * red + 0.7152 * green + 0.0722 * blue

        def grey(number):
            level = (8 + 10 * (number - 232)) / 255
            return ((level + 0.055) / 1.055) ** 2.4 if level > 0.04045 else level / 12.92

        states = [style for _, _, style in cockpit.STATES.values()]
        used = [cockpit.SELECTED_COLOURS.get(style, style) for style in (*states, cockpit.GREY, cockpit.NEEDS_LINE)]
        pairs = [(style, cockpit.SELECTED) for style in (cockpit.SELECTED, *used)]
        for style, behind in pairs:
            text, back = (int(re.search(rf"{layer};5;(\d+)", part).group(1)) for layer, part in ((38, style), (48, behind)))
            with self.subTest(text=text, back=back):
                self.assertGreaterEqual(((light(text) if text < 232 else grey(text)) + 0.05) / (light(back) + 0.05), 4.5)
        sources = {path.name: path.read_text(encoding="utf-8") for path in Path(cockpit.__file__).parent.glob("*.py")}
        filled = [(name, style) for name, source in sources.items() for style in re.findall(r'"([\d;]*48;5;\d+[\d;]*)"', source)]
        self.assertIn(("cockpit.py", cockpit.SELECTED), filled)
        for name, style in filled:
            with self.subTest(name=name, style=style):
                text = int(re.search(r"38;5;(\d+)", style).group(1))
                self.assertGreaterEqual(((light(text) if text < 232 else grey(text)) + 0.05) / 0.05, 4.5)
        for name, source in sources.items():
            with self.subTest(name=name):
                self.assertNotRegex(source, r"\bbg=|style [\w,=]*reverse")
                self.assertTrue(name == "tab_screen.py" or not re.search(r'"(?:1;)?7"', source))


class Shown(unittest.TestCase):
    def test_the_approval_key_shows_only_for_a_call_that_the_gate_holds(self):
        for prompt, key in (({"id": "gate-1", "answer": "answer on the page"}, True), ({"id": "other-1"}, False)):
            view = cockpit.View()
            shown(view, [one("fig", Group.WAITING)], prompts={"fig": [{"tool": "Bash", "command": "water", **prompt}]})
            self.assertEqual(("y", "approval page") in team.keys(view), key)

    def test_a_session_that_does_not_work_shows_the_question_that_it_saved(self):
        for group, asks in ((Group.WAITING, True), (Group.IDLE, True), (Group.WORKING, False)):
            with self.subTest(group=group):
                text = texts(shown(cockpit.View(), [one("fig", group)], told={"fig": {"question": "north or south?"}}))
                self.assertEqual("NEEDS YOU" in text and "north or south?" in text, asks)

    def test_a_session_that_asks_counts_at_the_top_with_the_time_of_its_question(self):
        view = cockpit.View()
        sessions = [one("fig"), one("lime", Group.WAITING, since=NOW - 300), one("kiwi", Group.IDLE), one("plum", Group.IDLE), one("pear")]
        told = {name: {"question": "north or south?", "asked_at": NOW - 130} for name in ("kiwi", "pear")}
        lines = shown(view, sessions, told=told).lines
        self.assertTrue(lines[0].text.startswith(" ! 2 NEED YOU    ● 2 work   - 1 idle"), lines[0].text)
        self.assertRegex(lines[2].text, r"^►██ ! lime +asks 5m")
        self.assertIn("prunes", lines[3].text)
        kiwi = next(place for place, line in enumerate(lines) if "! kiwi" in line.text)
        self.assertRegex(lines[kiwi].text, r"^ ██ ! kiwi +asks 2m")
        self.assertIn("north or south?", lines[kiwi + 1].text)
        self.assertTrue(shown(view, sessions).lines[0].text.startswith(" ! 1 NEEDS YOU"))

    def test_a_command_that_is_not_readable_is_not_marked_as_shown(self):
        sessions = [one("steer-it-cockpit-reader", Group.WAITING), one("steer-it-cockpit-writer", Group.WAITING, since=NOW - 90)]
        prompts = {session.name: [{"id": f"gate-{session.name}", "tool": "mcp__orchard__water_each_tree_in_the_north_field", "command": "north"}] for session in sessions}
        self.assertEqual(shown(cockpit.View(), sessions, 71, 24, prompts=prompts).shown, ["gate-steer-it-cockpit-writer"])
        self.assertEqual(len(shown(cockpit.View(), sessions, 200, 24, prompts=prompts).shown), 2)
        many = [one(f"tree-{number}", Group.WAITING, since=NOW - number) for number in range(9)]
        held = {session.name: [{"id": f"gate-{session.name}", "tool": "Bash", "command": f"{session.name}.py --apply"}] for session in many}
        for columns in range(60, 201, 5):
            for rows in (14, 24, 40):
                screen = shown(cockpit.View(), many, columns, rows, prompts=held)
                readable = [name for name in held if f"{name}.p" in texts(screen)]
                self.assertTrue(set(screen.shown) <= {f"gate-{name}" for name in readable}, (columns, rows))

    def test_a_cut_command_keeps_a_readable_start_in_a_narrow_window(self):
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number} " + "with the long hose " * 9} for number in range(3)]
        screen = shown(cockpit.View(), [one("fig", Group.WAITING)], 60, 24, prompts={"fig": calls})
        self.assertTrue(screen.shown)
        for number in range(len(screen.shown)):
            self.assertIn(f"water tree{number} with the long", texts(screen))

    def test_a_wide_window_shows_the_whole_command_and_every_session(self):
        command = " ".join(f"tree{number:03}" for number in range(70))
        sessions = [one("plum", Group.WAITING), *trees(6)]
        screen = shown(cockpit.View(), sessions, 140, 34, prompts={"plum": [{"id": "gate-1", "tool": "Bash", "command": command, "answer": "answer on the page"}]})
        self.assertIn("tree069", texts(screen))
        self.assertIn("answer on the page", texts(screen))
        self.assertTrue(all(session.name in texts(screen) for session in sessions))

    def test_the_details_name_goal_task_and_who_started_the_session(self):
        goal = "keep each tree of the orchard green through the whole dry summer and say when one of them needs more water"
        text = texts(shown(cockpit.View(), [one("fig", kind=Kind.STARTED, parent="Orchestrator")], 120, goals={"orchard": goal}, told={"fig": {"task": "orchard-7"}}))
        self.assertRegex(text, r"fig +(claude +)?.*of Orchestrator")
        side = " ".join(" ".join(line.split()) for line in text.splitlines())
        self.assertIn(f"Goal {goal}", side)
        self.assertIn("Task orchard-7", side)

    def test_wide_characters_stay_inside_the_window(self):
        for columns in (50, 80, 140):
            for line in shown(cockpit.View(), [one("水" * 30, Group.WAITING), one("fig")], columns, 24, goals={"orchard": "水" * 90}).lines:
                self.assertLessEqual(cockpit.width_of(line.text), columns)


if __name__ == "__main__":
    unittest.main()
