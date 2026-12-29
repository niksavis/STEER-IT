import contextlib
import io
import json
import os
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from steer_it import cli, cockpit, goal_form, goal_propose, goals
from tests.test_goal_form import FARM, HISTORY, SHOP, START, WATER, Cockpit

AGENT = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "0f0f0f0f-aaaa-4bbb-8ccc-000000000001"}
SESSION = AGENT["CLAUDE_CODE_SESSION_ID"]
CODEX = {"CODEX_THREAD_ID": "0e0e0e0e-aaaa-4bbb-8ccc-000000000002"}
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

    def asks(self, names=NAMES):
        self.notice.refresh(0, self.root, self.found.history)
        text, proposal = self.notice.shown(lambda _: True)
        if proposal:
            self.starter.answer(proposal, self.notice, self.goals, self.found.history, names)
        return text

    def no(self):
        self.picture()
        self.starter.seen()
        self.clock += 1
        self.press("n")

    def read(self, *size):
        pages = [self.said(*size)]
        while self.form.scroll < self.form.last:
            self.press(cockpit.DOWN[0])
            pages.append(self.said(*size))
        return " ".join(pages)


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


class ByTwoTools(Proposing):
    def test_the_newer_proposal_takes_the_place_of_the_older_one_of_another_tool(self):
        self.proposed("--goal", START.title, "--text", "Feed two towns")
        self.proposed("--goal", START.title, "--text", "Feed ten towns", agent=CODEX)
        self.assertEqual([one.event.text for one in self.waits()], ["Feed ten towns"])
        self.assertIn("Feed ten towns", (self.asks(), self.read())[1])
        self.no()
        self.assertEqual(self.waits(), [])
        self.assertEqual([one.state for store in goal_propose.state.STORES for one in goal_propose._of(store)], [goal_propose.REFUSED] * 2)

    def test_the_limit_counts_the_proposals_of_both(self):
        for number in range(goal_propose.MOST_WAITING):
            self.proposed("--title", f"Goal {number}", "--text", "x", agent=CODEX if number % 2 else AGENT)
        for agent in (AGENT, CODEX):
            self.assertIn("20 proposals wait for an answer already", self.refused("--title", "One more", "--text", "x", agent=agent))
        self.proposed("--title", "Goal 3", "--text", "another text")

    def test_a_refused_text_is_refused_for_the_other_tool_too(self):
        for first, second in ((AGENT, CODEX), (CODEX, AGENT)):
            with self.subTest(first=first), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / next(iter(first)))}):
                self.proposed("--title", "The mill grinds", "--text", "Flour for a year", agent=first)
                self.asks()
                self.no()
                self.assertIn("a person refused this proposal", self.refused("--title", "The mill grinds", "--text", "Flour for a year", agent=second))

    def test_a_refused_text_of_a_tool_that_cannot_see_the_refusal_hides_no_other(self):
        self.proposed("--goal", START.title, "--text", "Feed two towns")
        (refused,) = self.waits()
        self.asks()
        self.no()
        self.proposed("--goal", START.title, "--text", "Feed four towns")
        goal_propose._write(goal_propose.state.OWN[1][2], replace(refused, at=datetime.now(UTC).isoformat()))
        self.assertEqual([one.event.text for one in self.waits()], ["Feed four towns"])

    def test_a_time_that_has_not_come_yet_hides_no_other(self):
        self.proposed("--goal", START.title, "--text", "Feed two towns", agent=CODEX)
        (one,) = self.waits()
        for at in ("9999-12-01T00:00:00Z", (datetime.now(UTC) + timedelta(hours=2)).isoformat(), "0001-01-01T00:00:00+23:00", "9999-12-31T23:59:59-23:00"):
            with self.subTest(at=at):
                goal_propose._write(one.store, replace(one, at=at))
                self.proposed("--goal", START.title, "--text", "Feed four towns")
                self.assertEqual([one.event.text for one in self.waits()], ["Feed four towns"])

    def test_a_store_that_cannot_be_written_stops_nothing(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year", agent=CODEX)
        (one,) = self.waits()
        goal_propose._write(one.store, replace(one, at="2020-01-01T00:00:00Z", state=goal_propose.REFUSED))
        write = goal_propose._write
        with mock.patch.object(goal_propose.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            self.assertIn("The mill grinds", self.asks())
            with mock.patch.object(goal_propose, "_write", side_effect=lambda store, said: self.fail_for(store, one.store) or write(store, said)):
                self.no()
        self.assertEqual((self.form, self.starter.told, self.waits()), (None, goal_form.REFUSED, []))

    def test_a_yes_to_the_newer_proposal_of_a_new_goal_ends_the_older_one_for_good(self):
        for title, newer in (("Open the shop", CODEX), ("open the Shop", CODEX), ("Open the shop", AGENT), ("open the Shop", AGENT)):
            with self.subTest(title=title, newer=newer), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / title / next(iter(newer)))}):
                self.looks(HISTORY)
                self.proposed("--title", title, "--text", "It sells bread", agent=AGENT if newer is CODEX else CODEX)
                self.proposed("--title", "Open the shop", "--text", "It sells bread and milk", agent=newer)
                self.asks()
                self.agrees()
                made = replace(self.stored()[-1], at=goal_propose._now())
                for ending in ({"action": goals.CHANGES}, {"action": goals.REACHES}, {"action": goals.CHANGES, "title": "Open two shops"}):
                    after = replace(made, id=goals.new_yes(), previous=made.id, reason="r", at=goal_propose._now(), **ending)
                    self.looks(goals.History((*HISTORY.goals, goals.Goal(made.goal, (after,), (after, made)))))
                    self.assertEqual((self.waits(), self.asks()), ([], ""))
                self.proposed("--title", "Open the shop", "--text", "It sells bread")
                self.assertEqual([one.event.text for one in self.waits()], ["It sells bread"])

    def test_a_no_to_the_newer_proposal_holds_for_an_older_one_that_cannot_be_removed(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year", agent=CODEX)
        self.proposed("--title", "The mill grinds", "--text", "Flour for two years")
        self.asks()
        with mock.patch.object(goal_propose.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            self.no()
        self.assertEqual((self.waits(), self.asks()), ([], ""))

    def test_a_refusal_that_no_person_gave_stops_no_other_tool(self):
        self.proposed("--title", "The mill grinds", "--text", "x", agent=CODEX)
        (one,) = self.waits()
        goal_propose._write(one.store, replace(one, state=goal_propose.REFUSED))
        self.proposed("--title", "The mill grinds", "--text", "x")

    def fail_for(self, store, closed):
        if store == closed:
            raise PermissionError(13, "Permission denied")

    def test_a_proposal_that_does_not_fit_any_more_does_not_count_for_the_limit(self):
        for number in range(goal_propose.MOST_WAITING):
            self.proposed("--title", f"Goal {number}", "--text", "x")
        self.looks(goals.History((*self.found.history.goals, *(goals.Goal(f"{number:012x}", (made := replace(START, id=goals.new_yes(), goal=f"{number:012x}", title=f"Goal {number}", text="x"),), (made,)) for number in range(3)))))
        self.proposed("--title", "One more", "--text", "x")


class AtTheLimit(Proposing):
    def longest(self):
        low, high = 1, goals.LONGEST["text"]
        while low < high:
            middle = (low + high + 1) // 2
            with mock.patch.object(goal_propose, "_keep"):
                low, high = (middle, high) if self.propose("--title", "The mill grinds", "--text", "\u6c34" * middle)[0] == 0 else (low, middle - 1)
        return "\u6c34" * low

    def test_every_text_that_is_taken_can_be_stored_whatever_the_name_of_the_session_is(self):
        text = self.longest()
        self.assertLess(len(text), goals.LONGEST["text"])
        for name, asker in (("W1", "the Claude session"), ("\u6c34" * 60, "the Claude session 0f0f0f0f"), ("fix /home/somebody/farm", "the Claude session 0f0f0f0f")):
            with self.subTest(name=name), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / name[:3].strip())}):
                self.proposed("--title", "The mill grinds", "--text", text)
                self.asks({SESSION: name})
                self.agrees()
                (new,) = self.stored()
                self.assertEqual(new.text, text)
                self.assertTrue(new.proposed_by.startswith(asker), new.proposed_by)

    def test_a_proposal_that_cannot_be_stored_is_read_and_refused_and_blocks_no_other(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        self.proposed("--title", "The well", "--text", "Water")
        with mock.patch.object(goal_form.goal_yes, "fits", side_effect=goal_propose.SourceError("too long")):
            self.assertIn("The mill grinds", self.asks())
            self.assertRegex(self.said(), "Flour for a year.*cannot be stored. Press n to refuse it. The reason: too long")
            self.yes()
        self.assertEqual(self.stored(), [])
        self.assertNotIn("yes, store it", str(self.form.bar()))
        self.press("\x1b")
        self.assertIn("The well", self.asks())
        self.press("\x1b")
        self.assertIn("The mill grinds", self.asks())
        self.no()
        self.assertEqual([one.event.title for one in self.waits()], ["The well"])

    def test_a_question_that_does_not_open_lets_the_next_one_go_first(self):
        for title in ("The mill grinds", "The well"):
            self.proposed("--title", title, "--text", "x")
        with mock.patch.object(goal_form, "ledger_write", side_effect=goal_propose.SourceError("no task store")):
            self.asks()
        self.assertEqual((self.form, self.starter.told), (None, "no task store"))
        self.assertIn("The well", self.asks())

    def test_the_last_line_comes_after_every_word(self):
        wide = "\u6c34" * goals.LONGEST["title"]
        for text in (f"\u6c34 {' '.join(f'word{number:03}' for number in range(220))}", " ".join(f"{number:02}{'x' * 28}" for number in range(64))):
            for size in ((80, 24), (62, 20), (160, 48)):
                with self.subTest(text=text[:20], size=size), mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root.parent / f"{text[:3]}{size[0]}")}):
                    self.proposed("--title", wide, "--text", text)
                    self.asks()
                    shown = self.read(*size)
                    self.assertEqual([word for word in text.split() if word not in shown.replace(" ", "") and word not in shown], [])
                    self.assertGreaterEqual(shown.count("\u6c34"), len(wide))
                    self.assertNotIn("\u2026", "\n".join(line.text for line in self.form._shown(size[0] - 8)))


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


    def test_a_change_shows_the_whole_title_in_a_small_window(self):
        long = replace(START, title=" ".join(f"word{number:02}" for number in range(8)))
        self.looks(goals.History((goals.Goal(FARM, (long,), (long,)),)))
        self.proposed("--goal", FARM, "--text", "Feed two towns")
        self.asks()
        shown = self.read(62, 20)
        self.assertEqual([word for word in long.title.split() if word not in shown.split("before:")[0]], [])


class Kept(Proposing):
    def folder(self):
        return next(self.root.parent.rglob(goal_propose.FOLDER))

    def test_a_changed_or_damaged_file_is_not_offered(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        (place,) = self.folder().iterdir()
        good = place.read_text()
        for bad in (good.replace("Flour", "Stone"), good.replace('"root": "', '"root": "\\ud800'), good.replace('"at": "', '"at": "\\ud800'), good.replace("Flour", "\\\\ud800"), "no json", "[]", good.replace('"v": 1', '"v": 2')):
            with self.subTest(bad=bad[:20]):
                self.assertNotEqual(bad, good)
                place.write_text(bad)
                self.assertEqual(self.waits(), [])
        place.write_text(good)
        self.assertEqual(len(self.waits()), 1)

    def test_a_file_that_changes_more_than_the_question_shows_is_not_offered(self):
        history = self.found.history
        now = history.find(FARM)
        store, whole = goal_propose.goal_request.OF_THE_OWNER, str(self.root.resolve())
        for action, hidden in ((goals.STOPS, {"next": "Sell the farm"}), (goals.REACHES, {"since": "2020-01-01"}), (goals.CHANGES, {"text": "x", "project": "shop"}), (goals.CHANGES, {"text": "x", "parent": SHOP})):
            with self.subTest(action=action, hidden=hidden):
                for fields, waits in (({"text": "x"} if action == goals.CHANGES else {}, 1), (hidden, 0)):
                    event = replace(goals.changed(now, action, "r", ""), **fields)
                    one = goal_propose.Proposal(store, SESSION, "2026-12-10T10:00:00Z", event, goal_propose._digest(whole, event), goal_propose.WAITS, whole)
                    goal_propose._write(store, one)
                    self.assertEqual(len(self.waits()), waits)
                    goal_propose.drop(one)

    def test_a_new_goal_with_words_that_the_question_does_not_show_is_not_offered(self):
        store, whole = goal_propose.goal_request.OF_THE_OWNER, str(self.root.resolve())
        for hidden, waits in (({}, 1), ({"project": "shop"}, 1), ({"parent": FARM}, 1), ({"previous": "Sell the farm"}, 0), ({"by": "2"}, 0), ({"proposed_by": "2"}, 0), ({"settles": ("2",)}, 0), ({"project": "shop", "parent": FARM}, 0)):
            with self.subTest(hidden=hidden):
                event = replace(START, goal=goals.new_goal(), id=goals.new_yes(), title="The mill grinds", at="", **hidden)
                one = goal_propose.Proposal(store, SESSION, "2026-12-10T10:00:00Z", event, goal_propose._digest(whole, event), goal_propose.WAITS, whole)
                goal_propose._write(store, one)
                self.assertEqual(len(self.waits()), waits)
                goal_propose.drop(one)

    def test_a_refusal_counts_from_the_day_of_the_answer(self):
        self.proposed("--title", "The mill grinds", "--text", "x")
        (one,) = self.waits()
        goal_propose.refuse(replace(one, at=(datetime.now(UTC) - goal_propose.OLD - timedelta(days=1)).isoformat()))
        goal_propose.tidy(self.root, HISTORY)
        self.assertIn("a person refused this proposal", self.refused("--title", "The mill grinds", "--text", "x"))

    def test_a_refusal_holds_when_the_clock_goes_back(self):
        self.proposed("--title", "The mill grinds", "--text", "x")
        (one,) = self.waits()
        goal_propose.refuse(one)
        goal_propose._write(one.store, replace(one, state=goal_propose.REFUSED, at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat()))
        self.assertIn("a person refused this proposal", self.refused("--title", "The mill grinds", "--text", "x"))

    def test_a_file_whose_refusal_could_not_be_read_again_is_not_offered(self):
        self.proposed("--title", "The mill grinds", "--text", "x")
        (place,) = self.folder().iterdir()
        said = json.loads(place.read_text())
        for size, waits in ((100, 1), (7000, 0)):
            with self.subTest(size=size):
                place.write_text(json.dumps(said | {"session": "é" * size}, ensure_ascii=False), encoding="utf-8")
                self.assertLess(place.stat().st_size, goal_propose.goal_request.LARGEST)
                self.assertEqual(len(self.waits()), waits)

    def test_a_change_of_a_goal_with_two_versions_or_an_unsaved_one_is_not_offered(self):
        self.proposed("--goal", START.title, "--text", "Feed two towns")
        other = replace(START, id=goals.new_yes(), text="Another text")
        for versions, waits in (((START,), 1), ((START, other), 0), ((replace(START, waits="not yet"),), 0)):
            with self.subTest(versions=len(versions)):
                self.looks(goals.History((goals.Goal(FARM, versions, versions),)))
                self.assertEqual(len(self.waits()), waits)

    def test_a_proposal_of_another_workspace_is_not_offered(self):
        self.proposed("--title", "The mill grinds", "--text", "Flour for a year")
        self.assertEqual(goal_propose.waiting(self.root.parent, HISTORY), [])

    def test_only_old_answers_and_old_texts_that_do_not_fit_are_removed(self):
        old = (datetime.now(UTC) - goal_propose.OLD - timedelta(days=1)).isoformat()
        for title in ("Waits", "Refused", "New refusal"):
            self.proposed("--title", title, "--text", "x")
        waits, refused, new = sorted(self.waits(), key=lambda one: ("Waits", "Refused", "New refusal").index(one.event.title))
        goal_propose._write(waits.store, replace(waits, at=old))
        goal_propose._write(refused.store, replace(refused, state=goal_propose.REFUSED, at=old))
        goal_propose.refuse(new)
        goal_propose.tidy(self.root, HISTORY)
        left = {(one.event.title, one.state) for store in goal_propose.state.STORES for one in goal_propose._of(store)}
        self.assertEqual(left, {("Waits", goal_propose.WAITS), ("New refusal", goal_propose.REFUSED)})
