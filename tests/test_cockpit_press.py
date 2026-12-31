import dataclasses
import json
from functools import partial
from unittest import mock

from steer_it import cells, cockpit, cockpit_log, cockpit_press, cockpit_reach, cockpit_rules, cockpit_turn, cockpit_words as words, controls, engine, front_task, opening, scene
from steer_it.person_box import DECIDE, Task
from tests import test_cockpit_act, test_cockpit_change, test_cockpit_state, test_cockpit_tab
from tests.test_caller import STEER
from tests.test_cockpit import NOW, one, shown, texts

BOXES = ("number", "panel", "goal", "goal-question", "stop", "question", "session-question", "room", "docked", "keys", "note")


class Pressing(test_cockpit_act.Choosing):
    def setUp(self):
        super().setUp()
        self.view.tabs = True
        self.view.tab_of = lambda session: 1
        self.hosting = mock.Mock(**{"given.return_value": "1", "attached.return_value": False})
        self.opener = mock.Mock(hosting=self.hosting, **{"attend.return_value": "", "opens.return_value": False})
        self.page = cockpit_press.Page(self.view, self.goals, self.opener, "cards", None, False)

    def others(self, action):
        raise AssertionError(action)

    def press(self, name, still_waits=lambda: True, place=None):
        self.asked.clear()
        got = []
        asking = test_cockpit_act.threading.Thread(target=lambda: got.append(self.actions.ask(test_cockpit_act.Asked({"op": "press", "key": name}, "Orchestrator", still_waits))))
        asking.start()
        self.assertTrue(self.asked.wait(10))
        self.acting.take(self.view, lambda: place or test_cockpit_act.Place(), partial(cockpit_press.plan, page=self.page, others=self.others))
        self.draw()
        self.acting.drawn(self.view, {"page": "cards"})
        asking.join(10)
        return got[0]

    def state(self):
        return self.view.chosen, self.view.board, self.view.usage, self.page.reading, dict(vars(self.goals)), cockpit_log.last(), self.opener.attend.mock_calls

    def keeps(self, name, code, row="", **more):
        before = self.state()
        reply = self.press(name, **more)
        self.assertEqual((reply["code"], reply.get("row", "")), (code, row), name)
        self.assertEqual(self.state(), before, name)

    def test_a_key_opens_the_screen_of_the_session_and_a_key_closes_it(self):
        for close in ("Esc", "l", "Space"):
            with self.subTest(close):
                self.page.page, self.page.reading = "cards", False
                self.assertTrue(self.press("l")["changed"])
                self.assertTrue(self.page.reading)
                self.now += 100
                self.page.page = "screen"
                self.assertTrue(self.press(close)["changed"])
                self.assertFalse(self.page.reading)
                self.now += 100
        self.assertEqual({each["value"] for each in cockpit_log.last()}, {"l", "Esc", "Space"})

    def test_a_cockpit_of_a_person_and_one_that_a_terminal_shows_refuse_each_key(self):
        for given, attached, code in (("", False, words.PERSONS), ("1", True, words.SEEN)):
            self.hosting.given.return_value, self.hosting.attached.return_value = given, attached
            for name in controls.KEYS:
                self.keeps(name, code)
        self.hosting.given.side_effect = engine.EngineError("gone")
        self.keeps("l", words.NO_TABS)
        self.opener.hosting = None
        self.keeps("l", words.PERSONS)

    def test_each_key_in_each_state_does_only_what_a_row_with_this_command_says(self):
        allowed = {(row.state, name) for row in controls.ACTIONS if row.command == controls.PRESS for name in row.keys}
        for page, box in (*((each, None) for each in ("cards", "board", "goals", "tasks", "docked", "beside", "screen")), *(("cards", box) for box in BOXES)):
            states = (box,) if box else cockpit_press.UNDER.get(page, ("sessions",))
            for name in controls.KEYS:
                with self.subTest(page=page, box=box, name=name):
                    self.page.page, self.page.box, self.page.reading = page, box, page == "screen"
                    planned = cockpit_press.plan({"op": "press", "key": name}, self.page, self.others)
                    if planned is None or isinstance(planned, cockpit_turn.Turn):
                        self.assertTrue({(state, name) for state in states} & allowed)

    def test_while_a_session_waits_only_the_open_screen_closes(self):
        for hidden in (False, True):
            self.draw()
            waiting = one("lime", test_cockpit_act.Group.WAITING)
            self.sessions = [one("fig"), waiting, one("plum")]
            self.draw()
            if hidden:
                self.view.hidden, self.view.rows = [row for row in self.view.rows if row.waits], [row for row in self.view.rows if not row.waits]
            self.view.choose(next(row.number for row in self.view.rows if not row.waits))
            self.assertTrue([*self.view.rows, *self.view.hidden])
            for page in ("cards", "goals"):
                self.page.page = page
                for row in controls.ACTIONS:
                    if row.command == controls.PRESS and row.state == {"cards": "sessions"}.get(page, page):
                        for name in set(row.keys) & set(controls.KEYS):
                            with self.subTest(page=page, name=name, hidden=hidden):
                                self.assertEqual(cockpit_press.plan({"op": "press", "key": name}, self.page, self.others), words.HELD)
            self.page.page, self.page.reading = "screen", True
            self.assertIsInstance(cockpit_press.plan({"op": "press", "key": "Esc"}, self.page, self.others), cockpit_turn.Turn)
            for name in ("y", "n", "1", "Enter", "f"):
                planned = cockpit_press.plan({"op": "press", "key": name}, self.page, self.others)
                self.assertNotIsInstance(planned, cockpit_turn.Turn)
                self.assertIsNotNone(planned)
            self.page.reading = False

    def test_a_question_for_the_person_gets_no_answer_from_f_or_a_number(self):
        answered = {"tasks": "tasks-answer", "docked": "above-answer"}
        for waits in (False, True):
            self.sessions = [one("fig"), one("lime", test_cockpit_act.Group.WAITING if waits else test_cockpit_act.Group.WORKING)]
            self.draw()
            question = Task(DECIDE, "Which seed first?", options=("the herbs", "the trees"))
            self.view.tasks = (cockpit.Given(question, next(row.key for row in self.view.rows if row.session.name == "fig"), "fig"),)
            self.view.for_you = self.view.questions = 1
            self.assertEqual(front_task.meant(self.view), question)
            for page in ("cards", "board", "tasks", "docked"):
                self.page.page = page
                for name in ("f", *(str(number) for number in range(10))):
                    with self.subTest(waits=waits, page=page, name=name):
                        before = self.state()
                        planned = cockpit_press.plan({"op": "press", "key": name}, self.page, self.others)
                        self.assertNotIsInstance(planned, cockpit_turn.Turn)
                        self.assertIsNotNone(planned)
                        if name == "f" and page in ("cards", "board"):
                            self.assertEqual(planned, cockpit_rules.Refusal(words.ONLY_PERSON, row="tasks-open"))
                        elif name in ("1", "2") and page in answered:
                            self.assertEqual(planned.code, words.ONLY_PERSON)
                        elif name in ("1", "2"):
                            self.assertEqual(planned, cockpit_rules.Refusal(words.NOT_BY_PRESS, row="choose-number"))
                        self.assertEqual(self.state(), before)
        self.keeps("f", words.ONLY_PERSON, "docked-write")

    def test_a_session_that_begins_to_wait_after_the_call_and_before_the_step_gets_no_key(self):
        self.asked.clear()
        got = []
        asking = test_cockpit_act.threading.Thread(target=lambda: got.append(self.actions.ask(test_cockpit_act.Asked({"op": "press", "key": "l"}, "Orchestrator", lambda: True))))
        asking.start()
        self.assertTrue(self.asked.wait(10))
        self.sessions[1] = one("lime", test_cockpit_act.Group.WAITING)
        self.draw()
        before = self.state()
        self.acting.take(self.view, test_cockpit_act.Place, partial(cockpit_press.plan, page=self.page, others=self.others))
        asking.join(10)
        self.assertEqual((got[0]["code"], self.state()), (words.HELD, before))

    def test_a_key_with_another_command_names_its_row(self):
        self.keeps("b", words.NOT_BY_PRESS, "goals-open")
        self.keeps("y", words.ONLY_PERSON, "approve")
        self.keeps("Backspace", words.NO_MEANING)
        self.view.outside = lambda session: True
        self.keeps("Tab", words.ONLY_PERSON, "write-in-herdr")
        self.view.outside = lambda session: False
        self.keeps("Tab", words.NOT_BY_PRESS, "write")
        for box, name, code, row in (("room", "y", words.ONLY_PERSON, "room-yes"), ("room", "l", words.NOT_BY_PRESS, "room-no"), ("docked", "y", words.ONLY_PERSON, "docked-write"), ("note", "l", words.ONLY_PERSON, "note-close"), ("session-question", "1", words.ONLY_PERSON, "session-question-answer"), ("session-question", "9", words.ONLY_PERSON, "session-question-answer"), ("session-question", "f", words.ONLY_PERSON, "session-question-tasks"), ("session-question", "Esc", words.ONLY_PERSON, "session-question-close"), ("session-question", "Enter", words.NO_MEANING, ""), ("session-question", "y", words.NO_MEANING, ""), ("question", "l", words.NO_MEANING, "")):
            with self.subTest(box=box, name=name):
                self.page.box = box
                self.keeps(name, code, row)

    def test_the_text_of_a_codex_session_and_a_screen_that_does_not_open_stay_closed(self):
        self.opener.attend.return_value = "it did not open"
        self.assertEqual(self.press("l")["code"], words.NOT_SHOWN)
        self.assertFalse(self.page.reading)
        self.sessions = [test_cockpit_act.codex("pear")]
        self.draw()
        self.view.choose(self.view.rows[0].number)
        self.now += 100
        self.assertEqual(self.press("l")["code"], words.PRIVATE)
        self.assertFalse(self.page.reading)

    def test_the_keys_of_the_goals_change_the_goals_and_a_key_at_the_end_changes_nothing(self):
        self.goals.open, self.page.page = True, "goals"
        self.goals.rows = [mock.Mock(place=place) for place in ("orchard", "orchard", "pond")]
        for name, place in (("Down", 1), ("End", 2), ("Up", 1), ("Home", 0), ("Right", 2), ("Left", 0)):
            with self.subTest(name):
                self.assertTrue(self.press(name)["changed"])
                self.assertEqual(self.goals.place, place)
                self.now += 100
        self.assertFalse(self.press("Home")["changed"])
        self.assertTrue(self.press("Enter")["changed"])
        self.assertTrue(self.goals.entered)

    def test_a_new_row_that_names_no_right_or_has_no_function_is_refused(self):
        new = controls.Action("new-one", "sessions", ("Backspace",), "do something new", controls.PERSON, why="a new reason")
        for row in (new, dataclasses.replace(new, command="steer new"), dataclasses.replace(new, command=controls.PRESS), dataclasses.replace(new, command="")):
            with self.subTest(row.command), mock.patch.object(controls, "ACTIONS", (*controls.ACTIONS, row)):
                self.keeps("Backspace", words.ONLY_PERSON if row.command == controls.PERSON else words.NOT_BY_PRESS, "new-one")

    def test_each_row_with_this_command_has_a_function_for_each_named_key(self):
        rows = {(row.name, name) for row in controls.ACTIONS if row.command == controls.PRESS for name in row.keys if name in controls.KEYS}
        self.assertEqual(rows, set(cockpit_press.DOES))

    def test_the_lines_of_a_page_of_the_person_are_not_told(self):
        lines = [cockpit.Line("one"), cockpit.Line("two")]
        plain = {"box": None, "page": "cards", "chosen": None}
        self.assertEqual(cockpit_press.told(lines, plain), ["one", "two"])
        for more in ({"box": "question"}, {"page": "tasks"}, {"page": "docked"}, {"page": "beside"}, {"page": "screen", "chosen": {"tool": "codex"}}):
            with self.subTest(more):
                self.assertIsNone(cockpit_press.told(lines, plain | more))
        tasks = [cockpit.Line("FOR YOU 2"), cockpit.Line("Pay the bill")]
        self.assertEqual([line.text for line in cockpit_press.without_tasks([lines[0], *tasks, lines[1]], tasks, 2)], ["one", " FOR YOU 2", "", "two"])


class WhatAnAgentReads(test_cockpit_act.unittest.TestCase):
    def test_the_texts_of_a_task_and_of_a_permission_request_stay_away_from_each_page(self):
        waiting = test_cockpit_act.Group.WAITING
        sessions = [
            one("fig", test_cockpit_act.Group.IDLE),
            one("lime", waiting, asked="Bash: deploy the orchard"),
            one("plum", waiting, open_call="Bash: burn the orchard", action="Bash: burn the orchard"),
            one("rose", waiting, action="Bash: flood the orchard"),
            one("pear"),
        ]
        told = {"fig": {"question": "Pay the gardener", "open": True}, "pear": {"question": "Pay the gardener", "open": True}}
        logged = {"id": "a", "session": "id-lime", "tool": "Bash", "command": "deploy the orchard", "asked_at": NOW, "place": "orchard"}
        prompts = {"lime": [logged]}
        texts_of = ("Pay the", "deploy", "burn", "flood")
        for columns, rows in ((60, 16), (120, 40), (200, 50)):
            for details in (False, True):
                found = {False: "", True: ""}
                for number in range(1, 6):
                    view = cockpit.View()
                    shown(view, sessions, columns, rows, prompts=prompts, told=told)
                    view.details = details
                    view.choose(number)
                    for public in found:
                        page = cockpit_press.public(view) if public else view
                        found[public] += texts(scene.draw(page, [], NOW, columns, rows, []))
                with self.subTest(columns=columns, rows=rows, details=details):
                    seen = [text for text in texts_of if text in found[False]]
                    self.assertTrue(seen if columns == 60 else seen == list(texts_of), f"the page of the person shows only {seen}")
                    self.assertFalse([text for text in texts_of if text in found[True]])
                    self.assertIn("fig", found[True])
                    self.assertIn(cockpit_press.A_TASK[:17], found[True])

    def test_a_call_that_steer_it_holds_shows_and_a_logged_request_does_not(self):
        logged = {"id": "a", "session": "id-vine", "tool": "Bash", "command": "water the orchard", "asked_at": NOW, "place": "orchard"}
        for prompt, shows in ((logged, False), (logged | {"answer": "answer on a page"}, True)):
            view = cockpit.View()
            shown(view, [one("vine", test_cockpit_act.Group.WAITING)], 200, 50, prompts={"vine": [prompt]})
            with self.subTest(shows=shows):
                self.assertIn("water the orchard", texts(scene.draw(view, [], NOW, 200, 50, [])))
                self.assertEqual("water the orchard" in texts(scene.draw(cockpit_press.public(view), [], NOW, 200, 50, [])), shows)

    def test_a_secret_stays_hidden_when_its_name_is_above_the_part_that_shows(self):
        screen = [*(f"row {number}" for number in range(10)), "The password is:", "", "  plum7shed", *(f"row {number}" for number in range(6)), "", ""]
        hosting = mock.create_autospec(engine.TmuxEngine, instance=True)
        hosting.windows.return_value = [engine.Window(engine.Handle("@7"), "fig", False, None, None, "claude:id-fig")]
        hosting.capture.side_effect = lambda handle, columns, rows: cells.bottom(screen, columns, rows, True)
        opener = opening.Opener(hosting)
        opener.refresh()
        self.assertIn("plum7shed", "".join(opener.screen_of(one("fig"), 30, 8)))
        opener.by_agent = True
        for rows in (7, 8, 9, 10, 40):
            with self.subTest(rows=rows):
                lines = opener.screen_of(one("fig"), 30, rows)
                self.assertNotIn("plum7shed", "".join(lines))
                self.assertEqual((len(lines), lines[-1].removesuffix(cells.RESET)), (min(rows, 19), "row 5"))


for name in [name for name in dir(test_cockpit_act.Choosing) if name.startswith("test_")]:
    setattr(Pressing, name, None)


class InACockpitOfAnAgent(test_cockpit_tab.WithoutAPerson):
    says = test_cockpit_change.Change.says
    crowd = test_cockpit_change.Change.crowd

    def settled(self, agent, *asked):
        return self.until(lambda: found if (found := self.answer(agent, *asked))["code"] not in (cockpit_rules.KEY, cockpit_rules.LIMIT, words.UNSURE) else None, "no answer", 40)

    def test_an_agent_reads_the_page_presses_its_keys_and_a_waiting_session_stops_them(self):
        lead, worker = test_cockpit_tab.Agent(self, "lead"), test_cockpit_tab.Agent(self, "worker")
        lead.begins("orchestrator", "lead")
        worker.run("true")
        self.crowd(2)
        self.assertEqual(lead.run(*STEER, "activity", "off")[1], 0)
        self.assertTrue(self.answer(lead, "open")["changed"])
        read = self.until(lambda: found if "tree-0" in "\n".join((found := self.answer(lead, "read"))["lines"] or []) else None, "the page lists no session")
        self.assertEqual((read["code"], read["refused"], len(read["lines"])), (None, None, read["screen"]["size"]["rows"]))
        self.assertNotIn("\x1b", "".join(read["lines"]))
        self.assertIsNone(self.settled(lead, "show", "goals")["code"])
        pressed = self.settled(lead, "press", "Enter")
        self.assertEqual((pressed["code"], pressed["screen"]["page"]), (None, "goals"))
        self.says("tree-0", status="waiting", waitingFor="permission prompt")
        self.until(lambda: self.settled(lead, "press", "Down")["code"] == words.HELD, "a key works while a session waits")
        self.assertIsNone(self.settled(lead, "back")["code"])
        refused = self.settled(lead, "press", "y")
        self.assertEqual((refused["refused"], refused["next"], refused["changed"]), ("only-a-person", controls.PERSON, False))
        self.assertEqual(self.answer(lead, "press", "F99")["refused"], "wrong-use")
        self.assertEqual(self.answer(worker, "press", "l")["code"], words.ONLY_LEAD)
        self.assertIsNone(self.answer(lead, "close")["code"])


for name in [name for name in dir(test_cockpit_tab.WithoutAPerson) if name.startswith("test_")]:
    setattr(InACockpitOfAnAgent, name, None)


class InACockpitOfAPerson(test_cockpit_state.InAWorkspace):
    def test_both_commands_are_refused_for_the_orchestrator_and_change_nothing(self):
        lead = test_cockpit_state.Agent(self, "lead")
        lead.begins("orchestrator", "lead")
        test_cockpit_state.Cockpit(self)
        for asked in (("read",), ("press", "l"), ("press", "y")):
            text, code = lead.run(*STEER, "cockpit", *asked)
            told = json.loads(text)
            with self.subTest(asked):
                self.assertEqual((code, told["code"], told["screen"], told["next"]), (1, words.PERSONS, None, "steer cockpit state"))
        self.assertEqual(self.send(b'{"op": "press", "key": "l", "more": 1}\n').count(b"not-known"), 1)


class Answers(test_cockpit_act.unittest.TestCase):
    def test_only_lines_without_control_marks_are_taken(self):
        self.assertEqual(cockpit_reach.lines(["a", ""]), ["a", ""])
        for bad in (None, "a", [1], ["a\x1b"], ["a\nb"], [""] * (cockpit_reach.MOST + 1)):
            with self.subTest(str(bad)[:20]):
                self.assertIsNone(cockpit_reach.lines(bad))
