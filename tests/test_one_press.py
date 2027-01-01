import json
import os
import time
from dataclasses import replace
from datetime import timedelta
from unittest import mock

from steer_it import claude, goal_yes, live, own_delivery, own_proof, person_answer, person_box, person_page, processes, seen, watch
from steer_it.session import Group, Kind, Session
from tests import test_cockpit_tab
from tests.test_engine import wait_until
from tests.test_move import ATTACH, NAME
from tests.test_person_page import RELEASE, view_of

RESTED = 60


class OnePress(test_cockpit_tab.TabOfASession):
    vars().update({name: None for name in dir(test_cockpit_tab.TabOfASession) if name.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, dict.fromkeys(goal_yes.MARKERS, "")))
        self.opens()
        self.rests(claude.RESTS[0])
        self.pane = next(pane.id for pane in self.hosting.panes() if pane.window == self.handle)
        self.hosting.tmux("resize-window", "-t", self.handle, "-x", "600", "-y", "50")
        self.session = Session(Group.IDLE, "claude", NAME, str(self.root), "", time.time() - RESTED, id=self.identity, pid=self.running()[0]["pid"], kind=Kind.BACKGROUND, attach_id=ATTACH)
        self.key = f"claude-{self.identity}"
        self.task = person_box.add(self.key, replace(RELEASE, opened_at=person_box.stamp_now()))
        person_box.write(person_box.root() / self.key / person_box.ABOUT, {"conversations": [self.identity]})
        self.page = person_page.Tasks()
        self.brings = self.page.brings = own_delivery.Bringer(self.hosting, lambda: None)
        self.addCleanup(self.brings.end)
        self.view = view_of(self.session)
        self.page.refresh()
        self.page.turn(self.view)
        self.says()

    def rests(self, status):
        [entry] = self.running()
        pid, began = entry["pid"], processes.every()[entry["pid"]].began
        about = {"pid": pid, "procStart": str(began), "sessionId": self.identity, "name": NAME, "jobId": ATTACH, "kind": "bg", "status": status, "statusUpdatedAt": int((time.time() - RESTED) * 1000)}
        (self.root / "home" / "sessions" / f"{pid}.json").write_text(json.dumps(about))

    def presses(self, key):
        time.sleep(person_page.SEEN_FOR)
        self.page.press(key)

    def says(self):
        self.page.refresh()
        self.page.given(self.view)
        if not self.page.open:
            self.page.turn(self.view)
        opened = self.page.opened(self.view, time.time())
        return " ".join(" ".join(line.text for line in watch._picture(self.view, [], 188, 58, [], live.Feed(time.time()), "", opened).lines).replace("│", " ").split())

    def sends(self):
        self.presses("1")
        self.assertIn("Goes out in", self.says())
        self.assertEqual(self.taken(), "")
        self.enterContext(mock.patch.object(own_delivery.seen, "now", return_value=seen.now() + timedelta(seconds=person_answer.CAN_TAKE_BACK)))
        wait_until(lambda: self.taken().endswith("\n"), "one enter")
        return self.taken()

    def test_one_press_on_the_page_starts_the_turn_and_the_report_makes_it_given(self):
        sent = self.sends()
        for part in (RELEASE.text, RELEASE.options[0]):
            self.assertIn(part, sent)
        self.assertNotIn("Given to the session", self.says())
        own_proof.heard(self.key, sent.removesuffix("\n"))
        self.assertEqual(person_answer.step(self.task)[0], person_answer.OWN_GIVEN)
        self.assertIn("Given to the session", self.says())
        wait_until(lambda: not self.brings.waiting(), "the end of the way")
        self.assertEqual(self.taken(), sent)

    def test_without_the_report_the_same_press_never_says_given(self):
        sent = self.sends()
        wait_until(lambda: not self.brings.brought, "the end of the way")
        said = self.says()
        self.assertNotIn("Given to the session", said)
        self.assertIn("no proof yet", said)
        self.assertNotIn("FOR YOU 1", said)
        [task] = person_box.tasks(self.key)
        self.assertEqual((person_answer.step(task)[0], task.is_open), (person_answer.OWN_LEFT, False))
        self.assertEqual(self.taken(), sent)

    def test_a_program_that_an_agent_started_presses_in_vain(self):
        for marker in goal_yes.MARKERS:
            with self.subTest(marker), mock.patch.dict(os.environ, {marker: "1"}):
                self.presses("1")
                self.assertIn("Only a person answers a task", self.page.told)
                self.assertEqual((person_answer.of(self.task), self.brings.waiting(), self.taken()), (None, False, ""))
