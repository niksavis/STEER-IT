import contextlib
import io
import json
import subprocess
import time
import unittest
from unittest import mock

from steer_it import cockpit_change, cockpit_reach, cockpit_rules, cockpit_words
from tests import test_cockpit_choose, test_cockpit_state
from tests.test_caller import STEER

FIELDS = {"version", "action", "changed", "page", "toggles", "part", "code", "wait", "reason"}
EACH = (("show", "goals"), ("set", "usage", "off"), ("scroll", "1"), ("back",), ("load",))


class Change(test_cockpit_state.InAWorkspace):
    when_quiet = test_cockpit_choose.Choose.when_quiet

    def told(self, text, code):
        self.assertEqual(text.count("\n"), 1, text)
        found = json.loads(text)
        self.assertEqual((set(found), found["version"]), (FIELDS | {"runs"} if found["action"] == "load" else FIELDS, 1))
        self.assertEqual((code, found["reason"]), (1, cockpit_words.WORDS[found["code"]]) if found["code"] else (0, None))
        return found

    def does(self, *words):
        found = self.when_quiet(lambda: self.told(*self.lead.run(*STEER, "cockpit", *words)))
        self.assertEqual(found["action"], words[0])
        return found

    def changes(self, *words):
        found = self.does(*words)
        self.assertEqual((found["code"], found["changed"]), (None, True), found)
        return found

    def leads(self):
        self.lead = test_cockpit_state.Agent(self, "Orchestrator")
        self.assertEqual(self.lead.begins("orchestrator", "Orchestrator"), ("", 0))

    def crowd(self, count):
        for number in range(count):
            process = subprocess.Popen(["sleep", "600"], env={})
            self.addCleanup(process.wait, 10)
            self.addCleanup(process.kill)
            entry = {"pid": process.pid, "sessionId": f"id-tree-{number}", "name": f"tree-{number}", "kind": "interactive", "status": "busy", "cwd": str(self.root)}
            (self.root / "listed" / f"{process.pid}.json").write_text(json.dumps(entry))

    def says(self, name, **fields):
        entries = {path: json.loads(path.read_text()) for path in (self.root / "listed").glob("*.json")}
        (place,) = [path for path, entry in entries.items() if entry["name"] == name]
        place.write_text(json.dumps(entries[place] | fields))
        saved = self.root / "home" / "sessions" / place.name
        saved.parent.mkdir(exist_ok=True)
        saved.write_text(json.dumps(entries[place] | fields))

    def opens(self, *size):
        cockpit = test_cockpit_state.Cockpit(self, *size)
        self.until(lambda: self.screen()["chosen"] or self.screen()["box"], "the cockpit lists no session")
        while box := self.screen()["box"]:
            cockpit.press("n")
            self.until(lambda box=box: self.screen()["box"] != box, f"the {box} stays open")
        return cockpit

    def screen(self):
        return self.until(lambda: json.loads(self.lead.run(*test_cockpit_state.STATE)[0])["screen"], "the leader sees no screen")

    def test_the_leader_turns_the_pages_of_a_small_window_and_a_key_of_the_person_ends_it(self):
        self.leads()
        self.crowd(90)
        cockpit = self.opens(24, 80)
        self.until(lambda: self.screen()["part"], "the list does not scroll")
        whole = self.changes("scroll", "-1000")["part"] if self.screen()["part"]["first"] > 1 else self.screen()["part"]
        self.assertEqual(self.does("scroll", "-1")["changed"], False)
        down = self.changes("scroll", "2")
        self.assertEqual((down["page"], whole["first"], down["part"]["first"]), ("list", 1, 2), "the title of the project is a row too")
        self.assertEqual(self.screen()["part"], down["part"])
        end = self.changes("scroll", "1000")["part"]
        self.assertEqual(end["last"], end["of"])
        self.until(lambda: b"Orchestrator scrolled the list" in cockpit.shown, "the line does not name the scroll")
        self.assertEqual(self.changes("show", "goals")["page"], "goals")
        self.until(lambda: b"Orchestrator opened the goals" in cockpit.shown, "the page of goals does not name the action")
        self.assertEqual(self.changes("back")["page"], "list")
        self.assertEqual(self.changes("show", "goals")["page"], "goals")
        cockpit.press("b")
        self.until(lambda: b"Your key did nothing" in cockpit.shown or b"Key held back" in cockpit.shown, "the line does not name the key")
        self.assertEqual(self.screen()["page"], "goals")
        for words in EACH:
            with self.subTest(words):
                refused = self.does(*words)
                self.assertEqual((refused["code"], refused["changed"]), ("box", False))
        self.assertEqual(self.screen()["page"], "goals")
        time.sleep(cockpit_rules.HOLD_BACK_FOR)
        cockpit.press("b")
        self.until(lambda: self.screen()["page"] == "list", "the person cannot close the goals")
        self.assertEqual(self.changes("show", "goals")["page"], "goals")
        self.assertEqual([each["action"] for each in self.screen()["actions"]][-3:], ["back", "show", "show"])
        self.assertEqual(cockpit.quit(), 0)

    def test_a_new_start_shows_what_the_person_chose_last(self):
        self.leads()
        cockpit = self.opens(60, 200)
        first = self.screen()["toggles"]
        self.assertEqual((first["usage"], first["changes"], first["details"]), (True, False, False))
        self.assertEqual(self.changes("set", "usage", "off")["toggles"], first | {"usage": False})
        self.assertEqual(self.changes("set", "changes", "on")["toggles"], first | {"usage": False, "changes": True})
        self.assertEqual(self.does("show", "board")["code"], "away")
        self.assertEqual(self.changes("back")["toggles"], first | {"usage": False})
        self.assertEqual(self.changes("show", "board")["page"], "board")
        time.sleep(cockpit_rules.HOLD_BACK_FOR)
        cockpit.press("d")
        self.until(lambda: self.screen()["toggles"]["details"], "the key of the person does nothing")
        self.assertEqual(cockpit.quit(), 0)
        self.opens(60, 200)
        self.assertEqual(self.screen()["toggles"], first | {"details": True})

    def test_a_session_that_waits_for_the_person_leaves_only_the_way_back(self):
        self.leads()
        self.crowd(3)
        for size in ((24, 80), (50, 160)):
            with self.subTest(size):
                cockpit = self.opens(*size)
                self.assertEqual(self.changes("show", "goals")["page"], "goals")
                self.says("tree-1", status="waiting", waitingFor="permission prompt")
                self.until(lambda cockpit=cockpit: b"permission prompt" in cockpit.shown, "the cockpit does not say that a session waits")
                for words in EACH[:3]:
                    refused = self.does(*words)
                    self.assertEqual((refused["code"], refused["changed"]), (cockpit_words.HELD, False), words)
                self.assertEqual(self.screen()["page"], "goals")
                self.assertNotEqual(self.changes("back")["page"], "goals")
                self.assertEqual(cockpit.quit(), 0)
                self.says("tree-1", status="busy", waitingFor=None)

    def test_only_the_leader_and_a_person_change_the_view(self):
        self.leads()
        worker, codex = test_cockpit_state.Agent(self, "worker"), test_cockpit_state.Agent(self, "helper", "codex")
        for agent in (worker, codex):
            agent.run("true")
        self.opens(60, 200)
        before = self.screen()
        for agent, code in ((worker, cockpit_words.ONLY_LEAD), (codex, cockpit_words.CODEX)):
            for words in EACH:
                with self.subTest(words, code=code):
                    found = self.when_quiet(lambda agent=agent, words=words: self.told(*agent.run(*STEER, "cockpit", *words)))
                    self.assertEqual((found["code"], found["changed"]), (code, False))
        after = self.screen()
        self.assertEqual([after[name] for name in ("page", "toggles", "part", "actions")], [before[name] for name in ("page", "toggles", "part", "actions")])

    def test_a_lost_answer_says_that_the_change_is_not_known(self):
        for reply in ({"code": cockpit_words.UNSURE}, {"changed": True, "screen": {"page": "cards"}}, {}):
            with self.subTest(reply), mock.patch.object(cockpit_reach, "ask_one", return_value=(reply, None)), contextlib.redirect_stdout(io.StringIO()) as out:
                code = cockpit_change.run("back")
                found = self.told(out.getvalue(), code)
                self.assertEqual((found["code"], found["changed"], found["page"]), (cockpit_words.UNSURE, None, None))

    def test_the_lines_to_scroll_have_a_limit(self):
        self.assertEqual([cockpit_change.lines(each) for each in ("1", "-1000", "1000")], [1, -1000, 1000])
        for wrong in ("0", "1001", "-1001", "x", "1.5"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                cockpit_change.lines(wrong)


if __name__ == "__main__":
    unittest.main()
