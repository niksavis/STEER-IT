import os
import re
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cells, cockpit, frames, scene, spotlight, team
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
        self.assertRegex(texts(screen), r"\b1 ended")
        self.view.press("e", NOW)
        self.assertIn("lime", texts(shown(self.view, sessions)))
        self.assertEqual(len(self.view.rows), 2)
        self.view.press("e", NOW)
        shown(self.view, [one("fig", Group.STOPPED), one("kiwi")])
        self.assertEqual(self.view.selected().session.name, "fig")

    def test_esc_goes_back_to_the_front_page_from_each_view(self):
        sessions = [one("fig"), one("kiwi", Group.IDLE), one("lime", Group.STOPPED)]
        for columns, rows in ((160, 48), (80, 24)):
            for opened in ("d", "t", "e", "td", "te"):
                with self.subTest(columns=columns, rows=rows, keys=opened):
                    view = cockpit.View()
                    front = texts(shown(view, sessions, columns, rows))
                    self.assertNotIn("[Esc]", front)
                    for key in opened:
                        view.press(key, NOW)
                    away = texts(shown(view, sessions, columns, rows))
                    self.assertNotEqual(away, front)
                    self.assertRegex(away.splitlines()[-1], r"\[Esc\] (front page|back)")
                    view.press("\x1b", NOW)
                    self.assertEqual((view.details, view.changes, view.ended), (False, False, False))
                    self.assertEqual(texts(shown(view, sessions, columns, rows)), front)

    def test_esc_on_the_front_page_changes_no_choice_of_the_person(self):
        shown(self.view, [one("fig"), one("kiwi")])
        self.view.usage, self.view.board, self.view.helpers = False, True, True
        self.view.choose(2)
        self.view.press("\x1b", NOW)
        self.assertEqual((self.view.usage, self.view.board, self.view.helpers, self.view.selected().number), (False, True, True, 2))

    def test_e_does_nothing_when_no_session_ended(self):
        shown(self.view, [one("fig")])
        self.view.press("e", NOW)
        self.assertFalse(self.view.ended)


    def test_the_rows_stand_by_number_and_never_move_when_a_state_changes(self):
        sessions = [one("idle", Group.IDLE), one("works"), one("maybe-new", Group.UNKNOWN), one("maybe-old", Group.UNKNOWN, since=NOW - 900), one("watcher", Group.IDLE), one("boss"), one("new-question", Group.WAITING), one("old-question", Group.WAITING, since=NOW - 500)]
        roles = {"boss": {"role": "orchestrator"}, "watcher": {"role": "overseer"}}
        shown(self.view, sessions, told=roles)
        before = [row.name for row in self.view.rows]
        self.assertEqual(before[:2], ["boss", "watcher"])
        self.assertEqual([row.number for row in self.view.rows[2:]], sorted(row.number for row in self.view.rows[2:]))
        self.assertEqual([row.name for row in self.view.urgent()][:2], ["old-question", "new-question"])
        turned = {Group.IDLE: Group.WAITING, Group.WAITING: Group.WORKING, Group.WORKING: Group.IDLE}
        shown(self.view, [replace(session, group=turned.get(session.group, session.group), since=NOW - place) for place, session in enumerate(reversed(sessions))], told=roles)
        self.assertEqual([row.name for row in self.view.rows], before)

    def test_each_row_of_a_held_command_has_the_bar_in_a_small_window(self):
        prompts = {"fig": [{"id": "gate-1", "tool": "Bash", "command": "water tree " * 8, "answer": "answer on the page"}]}
        lines = [line.text for line in shown(cockpit.View(), [one("fig", Group.WAITING), one("lime")], 60, 24, prompts=prompts).lines[1:]]
        block = lines[next(place for place, line in enumerate(lines) if "gate-1" in line) : next(place for place, line in enumerate(lines) if "answer on the page" in line) + 1]
        self.assertGreater(len(block), 2)
        self.assertTrue(all(line.startswith(" █ ") for line in block), block)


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

    def test_each_colour_is_readable_and_no_style_needs_a_background(self):
        def light(number):
            levels = [0, 95, 135, 175, 215, 255]
            parts = [levels[(number - 16) // step % 6] / 255 for step in (36, 6, 1)]
            red, green, blue = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
            return 0.2126 * red + 0.7152 * green + 0.0722 * blue

        def grey(number):
            level = (8 + 10 * (number - 232)) / 255
            return ((level + 0.055) / 1.055) ** 2.4 if level > 0.04045 else level / 12.92

        states = [style for _, _, style in cockpit.STATES.values()]
        for style in (*states, cockpit.GREY, cockpit.NEEDS_LINE, cockpit.SELECTED_LINE, frames.WHITE, frames.TEXT, frames.SOFT, frames.DIM, frames.IDLE, frames.NAME, frames.USED, spotlight.CALM, frames.PICK, frames.NEED, frames.NOW, frames.WARM, frames.HOT):
            text = int(re.search(r"38;5;(\d+)", style).group(1))
            with self.subTest(text=text):
                self.assertGreaterEqual(((light(text) if text < 232 else grey(text)) + 0.05) / (grey(234) + 0.05), 4.5)
        sources = {path.name: path.read_text(encoding="utf-8") for path in Path(cockpit.__file__).parent.glob("*.py")}
        for name, source in sources.items():
            with self.subTest(name=name):
                self.assertNotRegex(source, r"\bbg=|\breverse\b(?!=)|48;5;\d")
                self.assertTrue(name == "tab_screen.py" or not re.search(r'"(?:1;)?7"(?!:)', source))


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
        for columns, rows in ((100, 28), (170, 55)):
            screen = shown(view, sessions, columns, rows, told=told)
            self.assertRegex(screen.lines[0].text, r"(?i)\b2 sessions need you\b.* 2 work.* 1 idle")
            above = " ".join(line.text for line in screen.lines[:10])
            for said in (r"\b5  lime +5m\b.*\b4  kiwi +2m\b",) if columns == 100 else (r"\bfor 5 min\b", r"\b4 kiwi +2 min\b"):
                self.assertRegex(above, said)
            self.assertIn("prunes", above)
            kiwi = next(place for place, line in enumerate(screen.lines) if re.search(r"\b4 +kiwi\b", line.text))
            self.assertIn("north or south?", screen.lines[kiwi].text if columns == 100 else screen.lines[kiwi + 1].text)
            if columns == 100:
                self.assertRegex(screen.lines[1].text, r"\b5  lime +5m +prunes")
        alone = shown(view, sessions)
        self.assertIn("━ NEEDS YOU ━", alone.lines[0].text)
        self.assertIn("5  lime   waits 5 minutes", alone.lines[1].text)

    def test_a_command_that_is_not_readable_is_not_marked_as_shown(self):
        sessions = [one("steer-it-cockpit-reader", Group.WAITING), one("steer-it-cockpit-writer", Group.WAITING, since=NOW - 90)]
        prompts = {session.name: [{"id": f"gate-{session.name}", "tool": "mcp__orchard__water_each_tree_in_the_north_field", "command": "north"}] for session in sessions}
        view = cockpit.View()
        shown(view, sessions, 71, 24, prompts=prompts)
        for name in ("reader", "writer"):
            view.choose(numbers(view)[f"steer-it-cockpit-{name}"])
            self.assertEqual(shown(view, sessions, 71, 24, prompts=prompts).shown, [f"gate-steer-it-cockpit-{name}"])
        self.assertEqual(len(shown(cockpit.View(), sessions, 200, 24, prompts=prompts).shown), 2)
        many = [one(f"tree-{number}", Group.WAITING, since=NOW - number) for number in range(9)]
        held = {session.name: [{"id": f"gate-{session.name}", "tool": "Bash", "command": f"{session.name}.py --apply"}] for session in many}
        for columns in range(60, 201, 5):
            for rows in (14, 24, 40):
                screen = shown(cockpit.View(), many, columns, rows, prompts=held)
                readable = [name for name in held if f"{name}.p" in texts(screen)]
                self.assertTrue(set(screen.shown) <= {f"gate-{name}" for name in readable}, (columns, rows))

    def test_a_cut_command_keeps_a_readable_start_in_a_narrow_window(self):
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number} " + "with the long hose " * 30} for number in range(3)]
        screen = shown(cockpit.View(), [one("fig", Group.WAITING)], 60, 24, prompts={"fig": calls})
        self.assertEqual(screen.shown, [])
        for number in range(len(calls)):
            self.assertIn(f"water tree{number} with the long", texts(screen))
        self.assertIn("full text: steer prompts --json", texts(screen))

    def test_a_long_command_that_fits_a_narrow_window_stands_whole_and_counts_as_shown(self):
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number} " + "with the long hose " * 9 + "now"} for number in range(3)]
        screen = shown(cockpit.View(), [one("fig", Group.WAITING)], 60, 24, prompts={"fig": calls})
        said = " ".join(re.sub("[┃│█]", " ", texts(screen)).split())
        for call in calls:
            self.assertIn(call["command"], said)
        self.assertEqual(screen.shown, ["gate-0", "gate-1", "gate-2"])

    def test_a_wide_window_shows_the_whole_command_and_every_session(self):
        command = " ".join(f"tree{number:03}" for number in range(70))
        sessions = [one("plum", Group.WAITING), *trees(6)]
        prompts = {"plum": [{"id": "gate-1", "tool": "Bash", "command": command, "answer": "answer on the page"}]}
        screen = shown(cockpit.View(), sessions, 140, 34, prompts=prompts)
        self.assertIn("tree069", texts(screen))
        self.assertIn("answer on the page", texts(screen))
        self.assertTrue(all(session.name in texts(screen) for session in sessions))

    def test_the_details_name_goal_task_and_who_started_the_session(self):
        goal = "keep each tree of the orchard green through the whole dry summer and say when one of them needs more water"
        sessions = [one("fig", kind=Kind.STARTED, parent="Orchestrator")]
        text = texts(shown(cockpit.View(), sessions, 120, goals={"orchard": goal}, told={"fig": {"task": "orchard-7"}}))
        self.assertRegex(text, r"fig +(claude +)?.*of Orchestrator")
        side = " ".join(" ".join(line.split()) for line in text.splitlines())
        self.assertIn(f"Goal {goal}", side)
        self.assertIn("Task orchard-7", side)
        for columns in (120, 170):
            view = cockpit.View()
            shown(view, sessions, columns, 40, goals={"orchard": goal}, told={"fig": {"task": "orchard-7"}})
            view.press("d", NOW)
            lines = texts(shown(view, sessions, columns, 40, goals={"orchard": goal}, told={"fig": {"task": "orchard-7"}})).splitlines()
            top = next(place for place, line in enumerate(lines) if line.startswith("┏━ 1  fig"))
            with self.subTest(columns=columns):
                self.assertIn("      helper of Orchestrator ", " ".join(lines[:top]))
                self.assertIn(" helper of Orchestrator, in orchard ", lines[top])
                box = " ".join(" ".join(line.split("┃")[1] for line in lines[top + 1 :] if line.startswith("┃")).split())
                self.assertIn("Task orchard-7", box)
                self.assertIn(f"Goal {goal}", box)

    def test_wide_characters_stay_inside_the_window(self):
        for columns in (50, 80, 140):
            for line in shown(cockpit.View(), [one("水" * 30, Group.WAITING), one("fig")], columns, 24, goals={"orchard": "水" * 90}).lines:
                self.assertLessEqual(cockpit.width_of(line.text), columns)


if __name__ == "__main__":
    unittest.main()
