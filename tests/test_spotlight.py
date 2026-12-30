import re
import tempfile
import time
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import cockpit, frames, kept, live, scene, spotlight
from steer_it import stage as stage_module
from steer_it.cells import width_of
from steer_it.progress import Finished, Progress
from steer_it.session import Call, Group, Kind, Latest
from steer_it.stage import Stage, number
from tests import test_areas, test_team
from tests.test_attention import staged

SIZES = ((150, 46), (168, 59), (170, 56), (250, 80))
CROWDS = ((0, 0), (1, 0), (1, 1), (3, 1), (9, 0), (9, 1), (12, 1), (13, 0), (25, 2), (50, 3), (100, 1))


def painted(stage: Stage) -> tuple[frames.Canvas, list[str], list[str]]:
    canvas = frames.Canvas(stage.columns, stage.rows)
    shown = spotlight.draw(canvas, stage.rows - 2, stage)
    return canvas, [line.text for line in canvas.lines()], shown


def held(stage: Stage, command: str) -> Stage:
    row = stage.waiting[0]
    stage.view.rows[stage.view.rows.index(row)] = replace(row, prompts=[{"id": "3", "tool": "Bash", "command": command, "answer": "http://localhost:8080/3"}])
    return stage


class Spotlight(unittest.TestCase):
    def test_each_session_has_a_place_to_click_or_is_named_by_the_scroll_line(self):
        for columns, rows in SIZES:
            for count, waiting in CROWDS:
                with self.subTest(size=(columns, rows), count=count, waiting=waiting):
                    stage = staged(count, waiting, columns, rows)
                    canvas, lines, _ = painted(stage)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual("".join(lines[-2:]).strip(), "")
                    self.assertEqual(set(stage.view.order), {row.key for row in stage.view.rows})
                    clickable = {place for line in range(rows) for _, _, place in canvas.places[line]}
                    hidden = sum(int(every) - (int(last) - int(first) + 1) for line in lines for first, last, every in re.findall(r" (\d+)-(\d+) of (\d+) ", line))
                    hidden += sum(int(more) for line in lines for more in re.findall(r"[↑↓] (\d+) more", line))
                    self.assertGreaterEqual(len(clickable) + hidden, count)
                    self.assertLessEqual({row.number for row in stage.waiting}, clickable)

    def test_a_crowd_of_idle_sessions_is_drawn_and_counted_with_the_chosen_one_in_view(self):
        for columns, rows in ((150, 34), *SIZES):
            for count, waiting in ((100, 0), (100, 3), (220, 0)):
                for last in (False, True):
                    with self.subTest(size=(columns, rows), count=count, waiting=waiting, last=last):
                        stage = staged(count, waiting, columns, rows)
                        stage.view.rows = [row if row.waits else replace(row, session=replace(row.session, group=Group.IDLE, text="The change is made.")) for row in stage.view.rows]
                        chosen = stage.view.rows[-1 if last else 0]
                        stage.view.choose(chosen.number)
                        screen = scene.draw(stage.view, [], stage.now, columns, rows, [], stage.feed)
                        clickable = {place for line in screen.lines for _, _, place in line.places}
                        text = "\n".join(line.text for line in screen.lines)
                        self.assertEqual(len(clickable) + sum(int(found) for found in re.findall(r"\+(\d+) more idle", text)), count)
                        self.assertLessEqual({chosen.number, *(row.number for row in stage.waiting)}, clickable)

    def test_a_session_of_another_steer_it_is_named_at_each_size(self):
        for (columns, rows), here in product(((150, 46), (150, 34), (120, 40), (80, 24), (60, 16)), ("none", "works", "waits", "helper")):
            for waits, said in ((0, "1 in another STEER-IT"), (1, "1 waiting in another STEER-IT")):
                with self.subTest(size=(columns, rows), here=here, waits=waits):
                    stage = staged(int(here != "none"), int(here == "waits"), columns, rows)
                    test_team.all_read(stage.view)
                    if here == "helper":
                        stage.view.hidden, stage.view.rows = stage.view.rows, []
                    stage.view.elsewhere, stage.view.waits_elsewhere = 1, waits
                    screen = scene.draw(stage.view, [], stage.now, columns, rows, [], stage.feed)
                    self.assertIn("2 waiting" if waits and here == "waits" and columns == 60 else said, " ".join(line.text for line in screen.lines))

    def test_sessions_that_could_not_be_read_are_not_said_to_be_absent(self):
        stage = staged(0, 0, 150, 46)
        stage.view.failed = True
        text = "\n".join(painted(stage)[1])
        self.assertIn("sessions not checked", text)
        self.assertNotIn("no session yet", text)

    def test_the_question_of_the_oldest_wait_stands_whole_and_the_others_come_after_it(self):
        stage = held(staged(9, 3, 170, 56), "python3 tools/prices.py --apply")
        _, lines, shown = painted(stage)
        first, *others = stage.waiting
        text = "\n".join(lines)
        self.assertIn("3 waiting", text)
        self.assertIn("python3 tools/prices.py --apply", text)
        self.assertIn(f"[{number(first)}] choose", text)
        after = "\n".join(line[126:] for line in lines[: lines.index(next(line for line in lines if "THE LAST" in line))])
        for row in others:
            self.assertRegex(after, rf"!  ?{number(row)} ")
        self.assertEqual(shown, ["3"])

    def test_a_question_that_has_room_beside_the_name_stands_there_and_a_longer_one_stands_whole_below(self):
        for (columns, rows), read, tops in (((160, 48), True, (2, 6)), ((170, 56), True, (2, 6)), ((160, 48), False, (7, 7)), ((170, 56), False, (3, 6))):
            for command, top in zip(("ls", "git push origin main " * 5 + "now"), tops, strict=True):
                with self.subTest(size=(columns, rows), command=command[:20], read=read):
                    stage = staged(3, 1, columns, rows)
                    if read:
                        test_team.all_read(stage.view)
                    _, lines, shown = painted(held(stage, command))
                    self.assertEqual(next(place for place, line in enumerate(lines) if command[:20] in line), top)
                    self.assertEqual(shown, ["3"])
                    self.assertEqual(sum(line.count("since") for line in lines[:12]), 1)

    def test_a_question_that_is_longer_than_its_card_ends_inside_the_card_and_names_the_keys_to_read_it(self):
        words = "Do you want me to publish version 7 of the price list as a public page for all of the customers in the north?"
        aims = "Each part of the plan has an owner, a date and a check that a person can read without help. " * 2
        cut_at = set()
        questions = {"short": words, "short task": words, "long": " ".join([words] * 6), "quoted": f'{words[:-1]} and write "{words}"', "in brackets": f"{words[:-1]} and by post (or do you {words[7:]})", "wide": "\u4fa1\u683c\u8868\u3092\u516c\u958b\u3057\u307e\u3059\u304b" * 12 + "\uff1f"}
        for (columns, rows), count, projects, (group, is_chosen), (kind, asks) in product(((150, 46), (160, 50), (380, 58)), (4, 6, 8, 10, 12), (1, 3, 5), ((Group.IDLE, False), (Group.WORKING, True)), questions.items()):
            task, goal = ("Print the delivery note with the address of the customer", aims) if kind != "short task" else ("Print it", aims[:92])
            with self.subTest(size=(columns, rows), count=count, projects=projects, group=group, chosen=is_chosen, kind=kind):
                stage = test_areas.staged(count, projects, columns, rows)
                stage.view.goals = dict.fromkeys(stage.view.goals, goal)
                row = replace(stage.view.rows[3], told={**stage.view.rows[3].told, "task": task})
                stage.view.rows[3] = row = replace(row, session=replace(row.session, group=group, text=asks, question=asks, question_read=True))
                stage.view.choose((row if is_chosen else stage.view.rows[0]).number)
                canvas, _, _ = painted(stage)
                card = [(line, left, right) for line, places in enumerate(canvas.places) for left, right, place in places if place == row.number and right - left < columns // 2 and line > 11]
                if not card:
                    continue
                left, right = card[-1][1:]
                inside = ["".join(" " if glyph is None else glyph for glyph in canvas.glyphs[line][left:right]).strip(" ▌┃█━") for line, start, _ in card if start == left]
                text = " ".join(inside)
                below = "".join(glyph or " " for glyph in canvas.glyphs[card[-1][0] + 1][left:right])
                self.assertNotRegex(below, r"\w")
                self.assertIn(asks[:3], text)
                self.assertTrue("Print" in text or kind == "short task")
                self.assertEqual("● works" in text, group is Group.WORKING)
                if asks.replace(" ", "") in text.replace(" ", ""):
                    continue
                cut_at.add((columns, rows, kind))
                self.assertRegex(text, f"{asks[:3]}.*…")
                self.assertIn("[d]" if is_chosen else f"[{number(row)}] [d]", text)
                self.assertEqual(f"[{number(row)}]" in text, not is_chosen)
        self.assertEqual(len(cut_at), 18)

    def test_the_keys_that_a_cut_question_names_show_all_of_it(self):
        for (columns, rows), count, size in product(((150, 46), (160, 50), (380, 58)), (1, 4, 10, 12), (108, 230, 500, 900)):
            with self.subTest(size=(columns, rows), count=count, characters=size):
                asks = f"{' '.join(f'{place}th' for place in range(size // 5))} page too?"
                stage = test_areas.staged(count, 3, columns, rows)
                row = stage.view.rows[-1]
                stage.view.rows[-1] = replace(row, session=replace(row.session, group=Group.IDLE, text=asks, question=asks, question_read=True))
                stage.view.choose(row.number)
                stage.view.press("d", stage.now)
                screen = scene.draw(stage.view, [], stage.now, columns, rows, [], stage.feed)
                lines = [line.text[1:].partition("┃")[0].removeprefix(" Asked").strip() for line in screen.lines]
                asked = next(place for place, line in enumerate(screen.lines) if re.search(r"^┃ Asked +0th", line.text))
                self.assertIn(asks, " ".join(lines[asked:]))
                self.assertNotIn("No room", "".join(line.text for line in screen.lines) if size > 108 else "")

    def test_a_question_that_is_cut_allows_no_key(self):
        stage = held(staged(9, 1, 170, 56), "python3 tools/prices.py " + "--supplier north " * 200)
        self.assertEqual(painted(stage)[2], [])

    def test_the_cards_stay_where_they_are_when_a_session_starts_to_wait(self):
        for count in (3, 6, 9):
            places = []
            for waiting in (0, 1):
                lines = painted(staged(count, waiting, 170, 56))[1]
                axis = next(place for place, line in enumerate(lines) if "THE LAST" in line)
                places.append(next(place for place, line in enumerate(lines) if place > axis and line.strip()[:1] in ("┌", "┏")))
            self.assertEqual(places[0], places[1], count)

    def test_a_finish_of_another_day_says_the_day(self):
        stage = staged(3, 0, 170, 56)
        row = stage.view.rows[0]
        midnight = time.mktime((*time.localtime(stage.now)[:3], 0, 0, 0, 0, 0, -1))
        stage.view.progress = Progress(finished=[Finished(midnight - 60, row.session.name, "Undo", row.project, "r-1")], is_read=True)
        last = time.strftime("%H:%M", time.localtime(midnight - 60))
        self.assertIn(f"yesterday {last}", "\n".join(painted(stage)[1]))
        self.assertNotIn("1, last", "\n".join(painted(stage)[1]))

    def test_a_project_colour_is_no_colour_of_a_state(self):
        states = {found.rpartition(";")[2] for found in (frames.HOT, frames.WARM, frames.NOW, cockpit.ASKED, frames.PICK)}
        self.assertFalse(states & {str(colour) for pair in stage_module.TINTS for colour in pair})
        self.assertEqual(len(stage_module.TINTS), cockpit.COLOURS)

    def test_a_low_head_with_a_question_still_says_what_comes_next_and_counts_the_projects_that_it_does_not_show(self):
        stage = test_areas.staged(12, 6, 168, 59)
        stage.view.progress = replace(stage.view.progress, following={name: f"Plan {name}" for name in test_areas.PROJECTS})
        place = next(place for place, row in enumerate(stage.view.rows) if row.session.group is Group.IDLE)
        row = stage.view.rows[place]
        stage.view.rows[place] = replace(row, session=replace(row.session, text="Shall I also write the text for the export?"))
        lines = painted(stage)[1]
        lines = lines[: next(line for line, text in enumerate(lines) if "THE LAST" in text)]
        shown = sum(f"Plan {name}" in line for line in lines for name in test_areas.PROJECTS)
        hidden = [int(count) for line in lines for count in re.findall(r"NEXT TASKS +\+(\d+) more", line)]
        self.assertEqual(shown + sum(hidden), len(test_areas.PROJECTS))
        self.assertGreater(shown, 0)

    def test_the_next_tasks_are_one_list_that_shows_whole_tasks_and_counts_the_rest(self):
        title = "Plan the harvest of the north field with the team of"
        for columns, rows in SIZES:
            for projects in (1, 2, 4, 6):
                with self.subTest(size=(columns, rows), projects=projects):
                    stage = test_areas.staged(6, 6, columns, rows)
                    names = test_areas.PROJECTS[:projects]
                    stage.view.progress = replace(stage.view.progress, following={name: f"{title} {name}" for name in names})
                    lines = painted(stage)[1]
                    lines = lines[: next(line for line, text in enumerate(lines) if "THE LAST" in text)]
                    self.assertEqual(sum(line.count("NEXT") for line in lines), 1)
                    hidden = [int(count) for line in lines for count in re.findall(r"NEXT TASKS +\+(\d+) more", line)]
                    shown = sum(line.count("Plan the harvest") for line in lines)
                    self.assertEqual(shown + sum(hidden), projects)
                    head = next(line for line in lines if "NEXT TASKS" in line)
                    at = head.index("NEXT TASKS")
                    under = " ".join(" ".join(line[at:].split("│")[0].split()) for line in lines[lines.index(head) + 1 :])
                    self.assertIn(names[0], under)
                    self.assertIn("with the team of", under)


def told(stage: Stage, latest: Latest | None) -> Stage:
    stage.view.rows = [replace(row, session=replace(row.session, tool="claude", latest=latest)) for row in stage.view.rows]
    return stage


class OneToThree(unittest.TestCase):
    def latest(self, stage, lines=30, calls=40):
        said = tuple(f"line {place} of the answer" for place in range(lines))
        return Latest(said, stage.now - 60, tuple(Call(f"Bash: step {place}", stage.now - 90 * place, None if place == 0 else 7.0) for place in range(calls)))

    def test_the_card_shows_the_answer_the_calls_and_what_the_project_finished_today(self):
        for columns, rows in SIZES:
            for count in (1, 2, 3):
                with self.subTest(size=(columns, rows), count=count):
                    stage = staged(count, 0, columns, rows)
                    told(stage, self.latest(stage))
                    lines = painted(stage)[1]
                    text = "\n".join(lines)
                    self.assertEqual({width_of(line) for line in lines}, {columns})
                    self.assertEqual(text.count("LAST ANSWER"), count)
                    self.assertEqual(text.count("line 29 of the answer"), count)
                    self.assertEqual(text.count("Bash: step 1 "), count)
                    self.assertRegex(text, r"Bash: step 1 .* 7 s")
        stage = told(staged(1, 0, 170, 56), None)
        row = stage.view.rows[0]
        stage.view.progress = Progress(finished=[Finished(stage.now - 60, row.session.name, "Undo", row.project, "r-1")], is_read=True)
        lines = painted(stage)[1]
        place = next(place for place, line in enumerate(lines) if "DONE TODAY" in line and "✓" not in line)
        self.assertIn("Undo", lines[place + 1])
        self.assertIn("[a] shows its last answer", "\n".join(lines))
        stage.feed.reading = True
        self.assertNotIn("[a] shows its last answer", "\n".join(painted(stage)[1]))

    def test_a_long_answer_keeps_its_end_and_loses_no_word_in_the_middle(self):
        stage = staged(3, 0, 150, 46)
        words = [f"w{place}" for place in range(400)]
        told(stage, Latest((" ".join(words),), stage.now, self.latest(stage).calls))
        lines = painted(stage)[1]
        start = next(place for place, line in enumerate(lines) if "LAST ANSWER" in line) + 1
        end = next(place for place, line in enumerate(lines) if "LAST CALLS" in line)
        shown = re.findall(r"w\d+", " ".join(line[:50] for line in lines[start:end]))
        self.assertEqual(shown, words[-len(shown) :])
        self.assertIn("…", lines[start])

    def test_a_call_that_waits_says_so(self):
        stage = staged(1, 1, 170, 56)
        self.assertRegex("\n".join(painted(told(stage, self.latest(stage)))[1]), r"Bash: step 0 .* waits")

    def test_a_folder_without_a_tracker_gets_one_line_and_no_internal_word(self):
        for columns, rows in SIZES:
            stage = staged(1, 0, columns, rows)
            told(stage, self.latest(stage))
            stage.view.tracked, stage.view.goals, stage.view.progress = False, {}, Progress()
            text = "\n".join(painted(stage)[1])
            self.assertEqual(text.count("steer workspace init FOLDER"), 1)
            for word in ("ledger", "null", "DONE TODAY", "JUST FINISHED", "not read yet", "no record"):
                self.assertNotIn(word, text)

    def test_without_a_session_the_first_screen_says_how_to_start(self):
        for tracked in (True, False):
            stage = staged(0, 0, 170, 56)
            stage.view.tracked = tracked
            text = "\n".join(painted(stage)[1])
            self.assertIn("[s]  start a session", text)
            self.assertEqual("steer workspace init FOLDER" in text, not tracked)

    def test_the_goal_of_a_small_project_box_is_named_and_never_vanishes(self):
        long = " ".join(["keep each tree of the orchard green through the whole dry summer"] * 4)
        for goal in ("Ship it", long):
            stage = staged(13, 0, 170, 70)
            projects = [f"grove-{at}" for at in range(4)]
            stage.view.rows[:] = [replace(row, project=projects[at % 4]) for at, row in enumerate(stage.view.rows)]
            stage.view.goals = dict.fromkeys(projects, goal)
            stage.view.progress = Progress(done=dict.fromkeys(projects, (3, 9)))
            lines = painted(stage)[1]
            named = [line.count(f"goal: {goal.split()[0]}") for line in lines]
            self.assertEqual(sum(named), len(projects), goal)

    def test_no_more_than_three_empty_rows_follow_each_other(self):
        for columns, rows in SIZES[:3]:
            for count, waiting in ((1, 0), (2, 1), (3, 0)):
                stage = staged(count, waiting, columns, rows)
                lines = painted(told(stage, self.latest(stage)))[1][:-2]
                longest = max(len(run) for run in "".join("." if line.strip(" │┃▌") else " " for line in lines).split("."))
                self.assertLessEqual(longest, 3, (columns, rows, count, waiting))


class Colours(unittest.TestCase):
    def test_a_project_keeps_its_colour_when_others_come_and_go(self):
        view = cockpit.View()
        rows = staged(9, 0, 170, 56).view.rows
        view.rows = [replace(rows[0], project=name) for name in ("orchard", "harbor")]
        view._colour()
        first = dict(view.tints)
        self.assertEqual(len(set(first.values())), 2)
        view.rows = [replace(rows[0], project=name) for name in ("lantern", "harbor", "meadow")]
        view._colour()
        self.assertEqual({name: view.tints[name] for name in first}, first)
        self.assertEqual(len({view.tints[name] for name in ("lantern", "harbor", "meadow")}), 3)

    def test_the_colours_are_the_same_after_a_restart(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kept, "state_folder", return_value=Path(folder)):
            self.assertEqual(kept.tints(), {})
            kept.keep_tints({"orchard": 2, "harbor": 0})
            self.assertEqual(kept.tints(), {"orchard": 2, "harbor": 0})
            (Path(folder) / kept.TINTS).write_text("no list")
            self.assertEqual(kept.tints(), {})


    def test_eight_projects_on_one_screen_have_eight_colours(self):
        view = cockpit.View()
        row = staged(1, 0, 170, 56).view.rows[0]
        names = [f"project-{place}" for place in range(cockpit.COLOURS)]
        view.tints = dict.fromkeys(names[:3], 0)
        view.rows = [replace(row, project=name) for name in names]
        view._colour()
        self.assertEqual(sorted(view.tints[name] for name in names), list(range(cockpit.COLOURS)))

    def test_each_project_of_a_crowd_has_a_box_or_is_named_in_the_last_one(self):
        stage = test_areas.staged(50, 6, 168, 59)
        for count in (6, 8, 9, 12):
            names = [f"farm-{place}" for place in range(count)]
            stage.view.rows = [replace(row, project=names[place % count]) for place, row in enumerate(stage.view.rows)]
            stage.view.progress = Progress(is_read=True, done=dict.fromkeys(names, (3, 9)))
            text = "\n".join(painted(stage)[1][-14:])
            with self.subTest(count=count):
                framed = re.findall(r"┌ (farm-\d+) ─", text)
                more = re.search(r"\+(\d+) projects? ", text)
                self.assertEqual(len(framed) + int(more[1] if more else 0), count)
                self.assertTrue(count > 9 or all(re.search(rf"\b{name}\b", text) for name in names))


class Truth(unittest.TestCase):
    def test_a_small_window_names_who_asked_and_counts_each_hidden_session(self):
        for count in (12, 50):
            stage = staged(count, 0, 80, 24)
            place = next(place for place in range(count - 1, 0, -1) if stage.view.rows[place].session.group is Group.IDLE)
            row = stage.view.rows[place]
            stage.view.rows[place] = replace(row, session=replace(row.session, text="Shall I also write the text for the export?"))
            screen = scene.draw(stage.view, [], stage.now, 80, 24, [], stage.feed)
            lines = [line.text for line in screen.lines]
            hidden, states = next((found.groups() for line in lines if (found := re.search(r"(\d+) hidden: ([^━─╸\[]+)", line))), ("0", ""))
            seen = {place for line in screen.lines for _, _, place in line.places}
            with self.subTest(count=count):
                self.assertRegex(lines[0], rf"{re.escape(row.session.name)} asks|1 waiting, \d+ not checked")
                self.assertIn(f"? {number(row)} {row.session.name} asks", lines[0])
                self.assertEqual(int(hidden), count - len(seen))
                self.assertEqual(sum(int(one) for one in re.findall(r"\d+", states)), int(hidden))

    def test_a_session_with_the_name_of_the_orchestrator_is_the_orchestrator(self):
        sessions = [replace(row.session, name=name) for row, name in zip(staged(3, 0, 80, 24).view.rows, ("Orchestrator", "orchard", "harbor"), strict=True)]
        view = cockpit.View()
        view.update(sessions, cockpit.identities(sessions), lambda one: "home", lambda one: {}, lambda one: [], {})
        stage = replace(staged(3, 0, 80, 24), view=view)
        text = "\n".join(line.text for line in scene.draw(view, [], stage.now, 80, 24, [], stage.feed).lines)
        self.assertNotIn("No Orchestrator runs", text)
        self.assertIn("ORCHESTRATOR", text)

    def test_the_key_u_hides_the_usage_in_each_view(self):
        for on_board, usage in product((False, True), repeat=2):
            stage = staged(9, 0, 170, 56)
            stage.view.board, stage.view.usage = on_board, usage
            stage.feed.tools = lambda columns, now: [("claude", live.Meter(73, False, now + 8000, now - 60, ""), "")]
            text = "\n".join(line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [], stage.feed).lines)
            with self.subTest(board=on_board, usage=usage):
                self.assertEqual("73%" in text, usage)

    def test_a_key_without_an_effect_says_why(self):
        view = staged(3, 0, 170, 56).view
        for key in ("i", "h", "w", "e"):
            view.press(key, 0.0)
            self.assertRegex(view.said, r"^No .*\.$", key)
        view.press("d", 0.0)
        self.assertEqual(view.said, "")


class Runs(unittest.TestCase):
    def test_a_run_of_a_program_gets_no_number_and_is_counted(self):
        sessions = [row.session for row in staged(4, 0, 170, 56).view.rows]
        works = next(session for session in sessions if session.group is Group.WORKING)
        listed = [*sessions, *(replace(works, id=f"run-{place}", name=f"run-{place}", kind=Kind.RUN) for place in range(2))]
        listed.append(replace(works, id="run-9", name="run-9", kind=Kind.RUN, group=Group.STOPPED))
        view = cockpit.View()
        view.update(listed, cockpit.identities(listed), lambda one: "orchard", lambda one: {}, lambda one: [], {})
        self.assertEqual((len(view.rows), view.runs), (4, 2))
        self.assertFalse([key for key in view.numbers if "run-" in str(key)])
        stage = replace(staged(4, 0, 170, 56), view=view)
        self.assertIn("2 helper runs", painted(stage)[1][0])


class Switch(unittest.TestCase):
    def test_space_changes_between_the_two_views_and_l_opens_the_screen(self):
        stage = staged(9, 1, 170, 56)
        for on_board, word in ((False, "[Space] board"), (True, "[Esc] front page")):
            stage.view.board, stage.view.roomy = on_board, True
            lines = [line.text for line in scene.draw(stage.view, [], stage.now, 170, 56, [cockpit.Line("")], stage.feed, "").lines]
            self.assertIn(word, "\n".join(lines[-3:]))
            self.assertEqual(any("THE LAST" in line for line in lines), not on_board)

    def test_a_window_that_is_too_small_for_it_keeps_the_former_keys(self):
        stage = staged(9, 1, 120, 40)
        lines = [line.text for line in scene.draw(stage.view, [], stage.now, 120, 40, [cockpit.Line("")], stage.feed, "").lines]
        self.assertFalse(stage.view.big)
        self.assertNotIn("[Space] board", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
