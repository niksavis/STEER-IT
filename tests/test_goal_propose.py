import contextlib
import io
import os
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from steer_it import cli, cockpit, goal_form, goal_propose, goals
from tests.test_goal_form import FARM, HISTORY, SHOP, START, WATER, Cockpit

AGENT = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0f0f0f-aaaa-4bbb-8ccc-000000000001"}
SESSION = AGENT["CLAUDE_CODE_SESSION_ID"]
NAMES = {SESSION: "W1"}


class Proposing(Cockpit):
    def setUp(self):
        super().setUp()
        for patch in (
            mock.patch.object(goal_propose.resolver, "workspace", side_effect=lambda _: self.root),
            mock.patch.object(goal_propose.goals, "read", side_effect=lambda *_: self.found.history),
            mock.patch.object(goal_propose.bundle, "secret_scan", return_value=lambda _: None),
            mock.patch.object(goal_form, "ledger_write"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.notice = goal_propose.Notice()

    def propose(self, *words, agent=AGENT):
        words = words if "--reason" in words else (*words, "--reason", "r")
        out, wrong = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, agent), mock.patch.object(sys, "argv", ["steer", "goal", "propose", *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(wrong):
            code = cli.main()
        return code, out.getvalue() + wrong.getvalue()

    def proposed(self, *words, agent=AGENT):
        code, said = self.propose(*words, agent=agent)
        self.assertEqual((code, said.strip()), (0, goal_propose.KEPT))

    def refused(self, *words, agent=AGENT):
        code, said = self.propose(*words, agent=agent)
        self.assertEqual(code, 1)
        return said

    def waits(self):
        return goal_propose.waiting(self.root, self.found.history)

    def agrees(self):
        self.picture()
        while self.form.scroll < self.form.last:
            self.press(cockpit.PAGE_DOWN)
        self.yes()

    def asks(self):
        self.notice.refresh(0, self.root, self.found.history)
        text, proposal = self.notice.shown(lambda _: True)
        if proposal:
            self.starter.answer(proposal, self.notice, self.goals, self.found.history, NAMES)
        return text


class ByAnAgent(Proposing):
    def test_a_new_goal_waits_and_is_no_goal(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year", "--next", "Buy a stone", "--records", "farm-3, farm-4", "--since", "2026-12-02", "--part-of", START.title, "--reason", "Bread is short")
        (one,) = self.waits()
        event = one.event
        self.assertEqual((event.action, event.title, event.text, event.next, event.records, event.since, event.parent, event.reason), (goals.STARTS, "The mill grinds", "Flour for a year", "Buy a stone", ("farm-3", "farm-4"), "2026-12-02", FARM, "Bread is short"))
        self.assertEqual((one.session, self.stored()), (SESSION, []))

    def test_a_change_and_an_end_name_the_event_that_they_follow(self):
        self.proposed("--goal", START.title, "--text", "The farm feeds two towns", "--reason", "It grows")
        self.proposed("--goal", SHOP, "--stopped", "--reason", "Nobody buys")
        first, second = self.waits()
        self.assertEqual({(one.event.action, one.event.goal) for one in (first, second)}, {(goals.CHANGES, FARM), (goals.STOPS, SHOP)})
        self.assertIn(START.id, {first.event.previous, second.event.previous})

    def test_a_person_and_a_wrong_command_get_the_reason_and_nothing_waits(self):
        self.assertIn("only a coding agent proposes a goal", self.refused("--title", "T", "--text", "x", agent={}))
        for words, told in (
            (("--goal", "Nothing", "--reason", "r"), "no goal has the title or the id 'Nothing'"),
            (("--goal", START.title, "--reason", "r"), "has this text already"),
            (("--goal", START.title, "--title", "New", "--reached", "--reason", "r"), "one after the other"),
            (("--goal", START.title, "--title", "New", "--project", "shop", "--reason", "r"), "a goal keeps its place"),
            (("--goal", WATER.title, "--stopped", "--reason", "r"), "is reached already"),
            (("--reached", "--reason", "r"), "name the goal that ends with --goal"),
            (("--title", "T", "--text", "x", "--project", "shop", "--part-of", FARM), "not both"),
            (("--title", "T", "--text", "x", "--project", "nowhere"), "has no git repository with the name 'nowhere'"),
            (("--title", "T", "--text", "x", "--since", "soon"), "is no day such as"),
            (("--title", "T", "--text", "x", "--since", (date.today() + timedelta(days=2)).isoformat()), "has not come yet"),
            (("--title", START.title, "--text", "x"), "runs here already"),
        ):
            with self.subTest(words=words):
                self.assertIn(told, self.refused(*words))
        self.assertEqual(self.waits(), [])

    def test_a_text_with_a_secret_is_not_kept(self):
        with mock.patch.object(goal_propose.bundle, "secret_scan", return_value=lambda text: "a key" if "hidden" in text else None):
            self.refused("--title", "T", "--text", "hidden words")
        self.assertEqual(self.waits(), [])

    def test_a_newer_proposal_of_the_same_goal_takes_the_place_of_the_older_one(self):
        for text in ("Feed two towns", "Feed ten towns"):
            self.proposed("--goal", START.title, "--text", text, "--reason", "r")
        self.assertEqual([one.event.text for one in self.waits()], ["Feed ten towns"])

    def test_there_is_a_limit_and_the_program_names_it(self):
        for number in range(goal_propose.MOST_WAITING):
            self.proposed("--title", f"Goal {number}", "--text", "x")
        self.assertIn("20 proposals wait for an answer already", self.refused("--title", "One more", "--text", "x"))
        self.proposed("--title", "Goal 3", "--text", "another text")


class ByThePerson(Proposing):
    def test_a_yes_stores_the_goal_with_the_name_of_the_session_and_the_question_is_gone(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year", "--reason", "Bread is short")
        self.assertEqual(self.asks(), "! An agent proposes a new goal: The mill grinds")
        self.assertRegex(self.said(100, 40), "PROPOSED GOAL.*The Claude session W1 proposed this on.*The mill grinds.*Flour for a year.*Reason: Bread is short.*Store this goal\\?")
        self.assertEqual(self.stored(), [])
        self.agrees()
        (new,) = self.stored()
        self.assertEqual((new.title, new.by, new.proposed_by), ("The mill grinds", "cockpit", "the Claude session W1"))
        self.assertEqual((self.form, self.waits(), self.asks()), (None, [], ""))

    def test_a_yes_counts_only_after_the_last_line_was_on_the_screen(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year " * 60, "--reason", "Then the farm ends")
        self.asks()
        self.yes()
        self.assertIn(goal_form.READ_FIRST, self.said())
        self.assertEqual(self.stored(), [])
        self.agrees()
        self.assertEqual(len(self.stored()), 1)

    def test_a_change_shows_the_old_and_the_new_text(self):
        self.proposed("--goal", START.title, "--text", "The farm feeds two towns", "--reason", "It grows")
        self.assertEqual(self.asks(), f"! An agent proposes to change the goal: {START.title}")
        self.assertRegex(self.said(100, 40), f"Goal before: {START.text}.*Goal after: The farm feeds two towns.*Reason: It grows.*Store this change\\?")
        self.yes()
        (new,) = self.stored()
        self.assertEqual((new.action, new.text, new.previous), (goals.CHANGES, "The farm feeds two towns", START.id))

    def test_an_end_shows_the_state_before_and_after(self):
        for words, action, told in (("--reached", goals.REACHES, "reached"), ("--stopped", goals.STOPS, "stopped")):
            with self.subTest(action=action), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / action)}):
                self.proposed("--goal", START.title, words, "--reason", "The town is full")
                self.assertIn(START.title, self.asks())
                self.assertRegex(self.said(), f"PROPOSED END OF A GOAL.*State before: running.*State after: {told}.*End this goal\\?")
                self.agrees()
                self.assertEqual([one.action for one in self.stored()], [action])

    def test_a_no_changes_nothing_and_the_same_text_cannot_come_back(self):
        words = ("--title", "The mill grinds", "--text", "Flour for a year")
        self.proposed(*words)
        self.asks()
        self.picture()
        self.starter.seen()
        self.press("n")
        self.assertIn(goal_form.AGAIN[goal_form.NO], self.said())
        self.clock += 1
        self.press("n")
        self.assertEqual((self.form, self.starter.told, self.stored(), self.asks()), (None, goal_form.REFUSED, [], ""))
        self.assertIn("a person refused this proposal", self.refused(*words))
        self.proposed("--title", "The mill grinds", "--text", "Flour for a week")

    def test_esc_leaves_the_question_for_later(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        self.asks()
        self.press("\x1b")
        self.assertIsNone(self.form)
        self.assertIn("The mill grinds", self.asks())

    def test_a_proposal_for_a_goal_that_changed_after_it_is_not_offered(self):
        self.proposed("--goal", START.title, "--text", "The farm feeds two towns", "--reason", "It grows")
        self.asks()
        newer = replace(START, action=goals.CHANGES, id=goals.new_yes(), previous=START.id, reason="r", text="Another text", at="2026-12-10T10:00:00Z")
        self.looks(goals.History((goals.Goal(FARM, (newer,), (newer, START)),)))
        self.form.sees(self.found.history)
        self.yes()
        self.assertIn("Nothing was stored: this goal was changed in the meantime", self.form.said)
        self.assertEqual((self.stored(), self.waits()), ([], []))

    def test_a_yes_in_two_cockpits_counts_once(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        (one,) = self.waits()
        first, second = (goal_form.proposed(one, HISTORY, self.root, NAMES, scan=lambda: lambda _: None).event for _ in range(2))
        self.assertEqual(first.key, second.key)

    def test_a_cockpit_inside_an_agent_asks_nothing(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        with mock.patch.dict(os.environ, AGENT):
            self.asks()
        self.assertEqual((self.form, self.starter.told), (None, goal_form.ONLY_A_PERSON))

    def test_the_number_of_other_proposals_shows_when_it_fits(self):
        for number in range(3):
            self.proposed("--title", f"Goal {number}", "--text", "x")
        self.notice.refresh(0, self.root, self.found.history)
        self.assertTrue(self.notice.shown(lambda _: True)[0].endswith("2 more wait"))
        self.assertNotIn("more", self.notice.shown(lambda text: "more" not in text)[0])

    def test_the_question_fits_in_the_small_and_in_the_large_window(self):
        self.proposed("--goal", START.title, "--title", "The farm feeds the towns", "--text", "word " * 390, "--next", "Open more shops", "--reason", "r" * 300)
        self.asks()
        for size in ((80, 24), (160, 48), (62, 20)):
            with self.subTest(size=size):
                self.assertIn("Store this change?", self.said(*size))


class Kept(Proposing):
    def folder(self):
        return next(self.root.parent.rglob(goal_propose.FOLDER))

    def test_a_changed_or_damaged_file_is_not_offered(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        (place,) = self.folder().iterdir()
        good = place.read_text()
        for bad in (good.replace("Flour", "Stone"), "no json", "[]", good.replace('"v": 1', '"v": 2')):
            with self.subTest(bad=bad[:20]):
                self.assertNotEqual(bad, good)
                place.write_text(bad)
                self.assertEqual(self.waits(), [])
        place.write_text(good)
        self.assertEqual(len(self.waits()), 1)

    def test_a_proposal_of_another_workspace_is_not_offered(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        self.assertEqual(goal_propose.waiting(self.root.parent, HISTORY), [])

    def test_only_old_answers_and_old_texts_that_do_not_fit_are_removed(self):
        old = (datetime.now(UTC) - goal_propose.OLD - timedelta(days=1)).isoformat()
        for title in ("Waits", "Refused", "New refusal"):
            self.proposed("--title", title, "--text", "x")
        waits, refused, new = sorted(self.waits(), key=lambda one: ("Waits", "Refused", "New refusal").index(one.event.title))
        goal_propose._write(waits.store, replace(waits, at=old))
        goal_propose.refuse(replace(refused, at=old))
        goal_propose.refuse(new)
        goal_propose.tidy(self.root, HISTORY)
        left = {(one.event.title, one.state) for store in goal_propose.state.STORES for one in goal_propose._of(store)}
        self.assertEqual(left, {("Waits", goal_propose.WAITS), ("New refusal", goal_propose.REFUSED)})
