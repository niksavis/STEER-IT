import json
import os
import subprocess
import time
import unittest
from unittest import mock

from steer_it import cockpit_words, entries
from tests import person, test_cockpit_state
from tests.test_caller import STEER

CHOOSE = (*STEER, "cockpit", "choose")
STATE = test_cockpit_state.STATE


class Choose(test_cockpit_state.InAWorkspace):
    def told(self, text, code):
        found = json.loads(text)
        self.assertEqual(set(found), {"chosen", "code", "wait", "reason"})
        self.assertEqual((code, found["reason"]), (1, cockpit_words.WORDS[found["code"]]) if found["code"] else (0, None))
        return found

    def by_the_leader(self, *words):
        return self.told(*self.lead.run(*CHOOSE, *words))

    def when_quiet(self, ask):
        until = time.monotonic() + 40
        while (found := ask())["code"] in ("key", "limit"):
            self.assertLess(time.monotonic(), until, found)
            time.sleep(found["wait"])
        return found

    def test_the_leader_and_a_person_choose_and_a_person_who_types_keeps_the_view(self):
        self.lead = test_cockpit_state.Agent(self, "Orchestrator")
        self.assertEqual(self.lead.begins("orchestrator", "Orchestrator"), ("", 0))
        test_cockpit_state.Agent(self, "plum").run("true")
        cockpit = test_cockpit_state.Cockpit(self)
        self.until(lambda: b"plum" in cockpit.shown, "the cockpit does not list the session")
        self.assertEqual(self.by_the_leader("plum")["code"], "box")
        cockpit.press("n")
        self.until(lambda: json.loads(self.lead.run(*STATE)[0])["screen"]["box"] is None, "the question stays open")
        cockpit.press("8")
        self.until(lambda: b"No session has the number 8" in cockpit.shown, "the cockpit does not name the wrong number")
        self.assertEqual(self.by_the_leader("plum")["code"], "key")
        found = self.when_quiet(lambda: self.by_the_leader("plum"))
        cockpit.press("\x1b[H")
        self.assertEqual((found["code"], found["chosen"]["id"]), (None, "id-plum"))
        self.until(lambda: b"Your key did nothing" in cockpit.shown, "the line does not name the key")
        self.assertIn(b'Orchestrator chose "plum"', cockpit.shown)
        screen = json.loads(self.lead.run(*STATE)[0])["screen"]
        self.assertEqual(screen["chosen"]["id"], "id-plum")
        self.assertEqual([(each["action"], each["name"]) for each in screen["actions"]], [("choose", "plum")])
        for _ in range(4):
            cockpit.press("\x1b[H")
            self.assertEqual(self.by_the_leader("Orchestrator")["code"], "key")
        done = self.when_quiet(lambda: self.told(*self.of_a_person("--role", "orchestrator")))
        self.assertEqual(done["chosen"] and done["chosen"]["id"], "id-Orchestrator", done)
        self.assertIn(b'A person chose "Orchestrator"', cockpit.shown)
        self.assertEqual(cockpit.quit(), 0)

    def of_a_person(self, *words):
        done = person.in_a_terminal(*CHOOSE, *words, cwd=self.root, env=self.env)
        return done.stdout, done.returncode

    def test_every_other_session_and_a_program_without_a_person_are_refused(self):
        overseer, worker, codex = test_cockpit_state.Agent(self, "watcher"), test_cockpit_state.Agent(self, "worker"), test_cockpit_state.Agent(self, "helper", "codex")
        self.assertEqual(overseer.begins("overseer", "watcher"), ("", 0))
        for agent in (overseer, worker, codex):
            agent.run("true")
        cockpit = test_cockpit_state.Cockpit(self)
        before = self.seen_by_a_person(lambda screen: screen["chosen"])["screen"]["chosen"]
        for name, agent, code in (("overseer", overseer, cockpit_words.ONLY_LEAD), ("worker", worker, cockpit_words.ONLY_LEAD), ("codex", codex, cockpit_words.CODEX)):
            with self.subTest(name=name):
                self.assertEqual(self.told(*agent.run(*CHOOSE, "worker"))["code"], code)
        done = subprocess.run([*CHOOSE, "worker"], stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=self.root, env=self.env, timeout=30, check=False)
        self.assertIsNotNone(self.told(done.stdout, done.returncode)["code"])
        screen = self.seen_by_a_person()["screen"]
        self.assertEqual(screen["actions"], [])
        self.assertNotIn(b" chose ", cockpit.shown)
        self.assertEqual(screen["chosen"], before)

    def listed(self, name, role):
        agent = test_cockpit_state.Agent(self, name)
        agent.run("true")
        pid = next(json.loads(each.read_text())["pid"] for each in (self.root / "listed").glob("*.json") if json.loads(each.read_text())["name"] == name)
        with mock.patch.dict(os.environ, self.env):
            os.environ.pop("STEER_IT_BESIDE", None)
            ticket = entries.add(name, tool="claude", folder=str(self.root), role=role)
            with mock.patch.object(entries.os, "getpid", return_value=pid):
                entries.enter(*ticket)
        return agent

    def test_the_roles_in_the_list_of_steer_it_decide_who_sees_and_who_chooses(self):
        self.lead, overseer, worker = (self.listed(*each) for each in (("Orchestrator", "orchestrator"), ("watcher", "overseer"), ("plum", "worker")))
        cockpit = test_cockpit_state.Cockpit(self)
        self.until(lambda: b"plum" in cockpit.shown and b"watcher" in cockpit.shown, "the cockpit does not list the sessions")
        self.until(lambda: json.loads(self.lead.run(*STATE)[0])["screen"], "the Orchestrator does not see the screen")
        self.assertEqual(self.when_quiet(lambda: self.by_the_leader("plum"))["code"], "box")
        for agent in (overseer, worker):
            self.assertEqual(json.loads(agent.run(*STATE)[0])["screen_missing"], cockpit_words.WORDS[cockpit_words.ONLY])
        self.assertIn("held by id-watch", overseer.run(*STEER, "seat", "claim")[0])
        self.until(lambda: json.loads(overseer.run(*STATE)[0])["screen"], "the Overseer does not see the screen")
        for agent in (overseer, worker):
            self.assertEqual(self.told(*agent.run(*CHOOSE, "plum"))["code"], cockpit_words.ONLY_LEAD)

    def test_without_a_cockpit_the_command_says_so(self):
        text, code = self.of_a_person("plum")
        self.assertEqual(self.told(text, code)["code"], cockpit_words.NO_COCKPIT)


if __name__ == "__main__":
    unittest.main()
