import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import consent, goal_yes, own_find, own_prompt, own_proof, person_answer, person_box, person_give
from steer_it.person_answer import OWN_CHANGED, OWN_GIVEN, OWN_LEFT, OWN_SENDS

MARK, OTHER = "\u2801\u2802\u2803\u2804", "\u2805\u2802\u2803\u2804"
PLUM = "claude-plum"
HUMAN = {"kind": "human"}


def at(second: float) -> str:
    return datetime.fromtimestamp(second, UTC).isoformat()


class Finds(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.home / "state"), "CLAUDE_CONFIG_DIR": str(self.home / "claude"), **dict.fromkeys(goal_yes.MARKERS, "")}),
            mock.patch.object(consent, "read_answers", side_effect=lambda: self.allowed),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.allowed, self.woken = True, 0
        self.talk = self.home / "claude" / "projects" / "garden" / "plum.jsonl"
        self.talk.parent.mkdir(parents=True)
        self.begins()

    def begins(self):
        self.talk.write_text("")
        person_box.make(PLUM)
        self.task = person_box.add(PLUM, person_box.Task(person_box.DECIDE, "Which tree?", options=("the fig", "the plum")))
        self.answer = person_give.give(self.task, person_answer.CHOSEN, 2, own=(os.getpid(), 1))
        self.prompt = own_prompt.of(self.task, self.answer, MARK)
        person_give.begin_own(self.task, self.answer, MARK, self.prompt)
        self.finder = own_find.Finder(self.wakes)

    def wakes(self):
        self.woken += 1

    def writes(self, *records: dict, escaped: bool = False):
        with self.talk.open("a", encoding="utf-8") as talk:
            talk.writelines(json.dumps(record, ensure_ascii=escaped) + "\n" for record in records)

    def says(self, text: str, **about: object) -> dict:
        return {"type": "user", "timestamp": at(self.answer.at + 1), "promptSource": "typed", "origin": HUMAN, "message": {"content": text}, **about}

    def finds(self) -> tuple[str, bool]:
        self.finder.find([(self.task, self.answer)])
        [task] = [one for one in person_box.tasks(PLUM) if one.number == self.task.number]
        return person_answer.step(task)[0], bool(task.closed)

    def test_the_whole_text_in_a_message_of_the_person_proves_that_the_answer_arrived(self):
        for name, escaped, change in (
            ("as the signs", False, {}),
            ("as escaped signs", True, {}),
            ("in blocks", False, {"message": {"content": [{"type": "text", "text": "{}"}]}}),
            ("queued", False, {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt", "origin": HUMAN, "prompt": "{}"}}),
        ):
            with self.subTest(name):
                self.begins()
                woken = self.woken
                record = json.loads(json.dumps(self.says(self.prompt.strip()) | change).replace('"{}"', json.dumps(self.prompt.strip())))
                self.writes({"type": "mode"}, record, {"type": "assistant", "message": {"content": []}}, escaped=escaped)
                self.assertEqual(self.finds(), (OWN_GIVEN, True))
                self.assertEqual((self.woken - woken, person_answer.unconfirmed(PLUM), person_answer.unread(PLUM)), (1, [], []))

    def test_a_text_that_is_no_message_of_the_person_after_the_answer_proves_nothing(self):
        whole = self.prompt.strip()
        for name, record in {
            "the mark of another answer": self.says(whole.replace(MARK, OTHER)),
            "a tool result": self.says(whole, message={"content": [{"type": "tool_result", "tool_use_id": "a", "content": whole}]}),
            "a tool result with a text beside it": self.says(whole, message={"content": [{"type": "tool_result", "content": "x"}, {"type": "text", "text": whole}]}),
            "a text of the session": self.says(whole, type="assistant", message={"content": [{"type": "text", "text": whole}]}),
            "a message of another session": self.says(whole, isMeta=True, promptSource="system", origin={"kind": "peer", "name": "orchard"}),
            "a notification": self.says(whole, isMeta=True, promptSource="system", origin={"kind": "task-notification"}),
            "a summary": self.says(whole, isCompactSummary=True, promptSource=None, origin=None),
            "a subagent": self.says(whole, isSidechain=True),
            "a message from before the answer": self.says(whole),
            "a message without a time": self.says(whole, timestamp=None),
        }.items():
            with self.subTest(name):
                self.begins()
                self.writes(record | ({"timestamp": at(self.answer.at - 5)} if "before" in name else {}))
                self.assertEqual((self.finds(), self.woken), ((OWN_SENDS, False), 0))
        self.writes(self.says(self.prompt.strip()))
        self.assertEqual(self.finds(), (OWN_GIVEN, True))

    def test_nothing_is_read_without_the_yes_to_the_second_level(self):
        self.allowed = False
        self.writes(self.says(self.prompt.strip()))
        with mock.patch.object(own_find.transcript, "newest_lines") as reads:
            self.assertEqual(self.finds(), (OWN_SENDS, False))
        reads.assert_not_called()
        self.allowed = True
        self.assertEqual(self.finds(), (OWN_GIVEN, True))

    def test_a_changed_text_is_told_as_changed_and_a_part_goes_by_the_list(self):
        for text, step in ((f"no {self.prompt.strip()}", OWN_CHANGED), (self.prompt[:60], OWN_LEFT)):
            with self.subTest(step):
                self.begins()
                self.writes(self.says(text))
                self.assertEqual(self.finds(), (step, False))

    def test_a_message_that_comes_after_the_first_look_is_found_and_a_missing_file_stops_nothing(self):
        self.talk.unlink()
        self.assertEqual(self.finds(), (OWN_SENDS, False))
        self.writes(self.says("north"))
        self.assertEqual(self.finds(), (OWN_SENDS, False))
        self.writes(self.says(self.prompt.strip()))
        self.assertEqual(self.finds(), (OWN_GIVEN, True))

    def test_a_file_that_is_damaged_or_shorter_than_before_is_read_again(self):
        self.writes(*[self.says("north")] * 50)
        self.assertEqual(self.finds(), (OWN_SENDS, False))
        self.talk.write_text('{"message": ' + MARK + "[" * 100_000 + "\n")
        self.writes(self.says(self.prompt.strip()))
        self.assertEqual(self.finds(), (OWN_GIVEN, True))

    def test_an_answer_that_the_session_read_by_the_list_is_still_proved_by_its_message(self):
        person_give.leaves(self.task, self.answer)
        self.assertEqual(own_proof.said(self.task, self.answer)[0], "")
        self.writes(self.says(self.prompt.strip()))
        self.assertEqual(self.finds(), (OWN_GIVEN, True))


if __name__ == "__main__":
    unittest.main()
