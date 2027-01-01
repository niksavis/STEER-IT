import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, cockpit, cockpit_state, codex, copilot, guess, keepalive, needs, order, own_prompt, own_text, privacy, transcript, wake
from steer_it.open_question import OpenQuestions
from steer_it.person_answer import CHOSEN, DONE, REMOVED, WORDS, Answer
from steer_it.person_box import Task
from steer_it.question import _withdraw_chat
from steer_it.session import Group, Session
from tests.test_team import drawn, texts, view_of

ASKS = "I pruned the hedge.\n\nShall I also water the ferns?"
PEER, HUMAN = {"kind": "peer", "name": "orchard"}, {"kind": "human"}
ORDER = order.text("tree", "garden-ab12", "prune the hedge\nand rake the path", "no engine", "a picture of the hedge")
PASTED = '\n\n<pasted_content id="b2d0">\n{}\n</pasted_content id="b2d0">\n'

SHED_ASKED = "Is the shed locked for the whole night?"
NESTED = '{"message": ' + "[" * 200_000 + "\n"


def at(second: int) -> str:
    return datetime.fromtimestamp(second, UTC).isoformat()


def says(text: str, second: int = 0) -> dict:
    return {"type": "assistant", "timestamp": at(second), "message": {"content": [{"type": "text", "text": text}]}}


def prompt(text: str = "north", **about: object) -> dict:
    return {"type": "user", "message": {"content": text}, **about}


CALL = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {}}]}}
RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "a"}]}}


def queued(**about: object) -> dict:
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "north"} | about}


NOT_THE_PERSON = {
    "another session": prompt(isMeta=True, promptSource="system", origin=PEER),
    "a scheduled prompt": prompt(isMeta=True, promptSource="system"),
    "a hook": prompt(isMeta=True),
    "a notification": prompt(promptSource="system", origin={"kind": "task-notification"}),
    "a summary": prompt(isCompactSummary=True),
    "a queued message of another session": queued(commandMode="prompt", isMeta=True, origin=PEER),
    "a queued notification": queued(commandMode="task-notification"),
    "a ping that STEER-IT typed": prompt(keepalive.TEXT, promptSource="typed", origin=HUMAN),
    "a wake that STEER-IT typed": prompt(wake.TICK, promptSource="typed", origin=HUMAN),
    "a ping without a source": prompt(keepalive.TEXT),
    "an order that STEER-IT typed": prompt(ORDER, promptSource="typed", origin=HUMAN),
    "an order with a goal of the project below": prompt(f"{ORDER}\nNorth star: a calm garden", promptSource="typed", origin=HUMAN),
    "a long order that Claude Code marks as pasted": prompt(PASTED.format(ORDER), promptSource="typed", origin=HUMAN),
    "an order in blocks": {"type": "user", "origin": HUMAN, "message": {"content": [{"type": "text", "text": ORDER}]}},
    "a queued order": queued(commandMode="prompt", origin=HUMAN, prompt=ORDER),
}
THE_PERSON = {
    "typed": prompt(promptSource="typed", origin=HUMAN),
    "queued": queued(commandMode="prompt", origin=HUMAN),
    "no source": prompt(),
    "queued without a source": queued(commandMode="prompt"),
    "a press on the board that a plugin sends": prompt("The person pressed: water the ferns", isMeta=True, promptSource="system", origin={"kind": "plugin"}),
    "a press on the board that fills the prompt": prompt("I approve: water the ferns", promptSource="typed", origin=HUMAN),
    "a source that STEER-IT does not know": prompt(isMeta=True, promptSource="system", origin={"kind": "satellite"}),
    "queued from a source that STEER-IT does not know": queued(commandMode="prompt", isMeta=True, origin={"kind": "satellite"}),
    "words beside a pasted order": prompt("Yes, and pass this on:" + PASTED.format(ORDER), promptSource="typed", origin=HUMAN),
    "words about a ping": prompt(f"Why do I see {keepalive.TEXT}", promptSource="typed", origin=HUMAN),
}


def own_answer(how: str = CHOSEN, text: str = "", number: int = 3, asked: str = SHED_ASKED, **more: object) -> str:
    return own_prompt.of(Task("decide", asked, options=("Yes", "No"), number=number, **more), Answer(how, 1.0, 1 if how == CHOSEN else None, text), "⠋⠙⠹⠸")


def claude_text(path: Path) -> tuple[Group, str]:
    yes = {"read_answers": mock.Mock(return_value=False), "read_sessions": mock.Mock(return_value=True)}
    with mock.patch.object(claude, "_config", return_value=path.parents[2]), mock.patch.multiple(claude.consent, **yes):
        read = claude._session({"sessionId": "tree", "pid": 1, "status": "idle", "name": "plum"}, {}, set())
    return read.group, read.text


def waits(path: Path, answers: bool = True, **told: str) -> Session:
    yes = {"read_answers": mock.Mock(return_value=answers), "read_sessions": mock.Mock(return_value=True)}
    entry = {"sessionId": "tree", "pid": 1, "status": "waiting", "state": "blocked", "name": "plum", "cwd": "/work/orchard"}
    with mock.patch.object(claude, "_config", return_value=path.parents[2]), mock.patch.object(claude, "OPEN", OpenQuestions()), mock.patch.multiple(claude.consent, **yes):
        return replace(claude._session(entry | told, {}, set()), pid=None)


class Open(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tree.jsonl"
        self.path.touch()
        self.open = OpenQuestions()

    def add(self, *records: dict) -> None:
        with self.path.open("a") as saved:
            saved.writelines(json.dumps(record) + "\n" for record in records)

    def asked(self, idle: bool = False) -> str:
        return self.asked_at(idle)[0]

    def asked_at(self, idle: bool = False) -> tuple[str, float | None]:
        found = self.open.of(self.path, idle)
        self.assertEqual(found, OpenQuestions().of(self.path, idle))
        return found[0].line if found[0] else "", found[1]

    def whole(self, idle: bool = False) -> transcript.Answer | None:
        return self.open.of(self.path, idle)[0]

    def test_a_question_stays_open_in_a_turn_that_the_person_did_not_start(self):
        for source, record in NOT_THE_PERSON.items():
            with self.subTest(source=source):
                self.path.write_text("")
                self.open = OpenQuestions()
                self.add(prompt(origin=HUMAN), says(ASKS, 40))
                self.assertEqual(self.asked(idle=True), "Shall I also water the ferns?")
                self.add(record)
                self.assertEqual(self.asked_at(), ("Shall I also water the ferns?", 40.0))
                self.add(CALL, RESULT, says("The gate is green."))
                self.assertEqual(self.asked(), "Shall I also water the ferns?")
                self.assertEqual(self.asked(idle=True), "Shall I also water the ferns?")

    def test_a_question_that_stays_open_keeps_its_whole_text_until_the_person_replies(self):
        long = "I read the notes.\n\nShall I keep one file for each bed of the garden and of the field,\nor the shared one?\n\n1. One\n2. Shared"
        for source, record in NOT_THE_PERSON.items():
            with self.subTest(source=source):
                self.path.write_text("")
                self.open = OpenQuestions()
                self.add(prompt(origin=HUMAN), says(long, 40))
                self.asked(idle=True)
                whole = self.whole(idle=True)
                self.assertEqual(whole.before[0], "I read the notes.")
                self.add(record, CALL, RESULT, says("The gate is green."))
                self.assertEqual(self.asked(idle=True), "or the shared one?")
                self.assertEqual([self.whole(idle=True), self.whole()], [whole, whole])
                self.add(prompt(origin=HUMAN), says("I keep one."))
                self.assertEqual((self.asked(idle=True), self.whole(idle=True)), ("", None))

    def test_the_banner_shows_the_question_that_stands_when_a_wait_has_no_reason(self):
        self.path = Path(self.path.parent) / "projects" / "orchard" / "tree.jsonl"
        self.path.parent.mkdir(parents=True)
        ferns, unsaid = "Shall I also water the ferns?", "open the session to see why, no reason given"
        for case, records, told, wanted in (
            ("a question", [says(ASKS)], {}, ferns),
            ("a question while the turn still ends", [says(ASKS)], {"status": "busy"}, ferns),
            ("a choice below the question", [says(f"{ASKS}\n\n- yes\n- no")], {}, ferns),
            ("a message of another session after the question", [says(ASKS), NOT_THE_PERSON["another session"]], {}, ferns),
            ("a command of the person after the question", [says(ASKS), prompt("<command-name>/cost</command-name>")], {}, ferns),
            ("a secret", [says("Shall I save password=hunter2 there?")], {}, "Shall I save password=*** there?"),
            ("a reason", [says(ASKS)], {"waitingFor": "permission prompt"}, "permission prompt"),
            ("no question", [says("I pruned the hedge.")], {}, unsaid),
            ("no conversation", [], {}, unsaid),
            ("a call after the question", [says(ASKS), CALL], {}, unsaid),
            ("a later message without a question", [says(ASKS), NOT_THE_PERSON["another session"], says("The gate is green.")], {}, unsaid),
            ("an answer after the question", [says(ASKS), prompt(origin=HUMAN)], {}, unsaid),
            ("only the first level of the activity", [says(ASKS)], {"answers": False}, unsaid),
        ):
            with self.subTest(case=case):
                self.path.write_text("")
                self.add(*records)
                session = waits(self.path, **told)
                view = view_of([(session, {})])
                self.assertEqual(cockpit.question(view.rows[0]), wanted)
                self.assertIn(wanted, "\n".join(texts(drawn(view, 160, 30))))
                self.assertNotIn("ferns", session.text + repr(replace(session, question="")))

    def test_a_saved_question_stands_before_a_long_one_of_the_conversation(self):
        self.path = Path(self.path.parent) / "projects" / "orchard" / "tree.jsonl"
        self.path.parent.mkdir(parents=True)
        self.add(says(f"Shall I {'water the ferns and ' * 15}rake the path?"))
        for columns, rows in ((100, 30), (160, 30), (160, 50)):
            with self.subTest(columns=columns, rows=rows):
                view = view_of([(waits(self.path), {"question": "Which colour has the shed?"})])
                self.assertIn("Which colour has the shed?; Shall I water", " ".join(" ".join(texts(drawn(view, columns, rows))).split()))

    def test_the_next_prompt_of_the_person_closes_the_question(self):
        for source, record in THE_PERSON.items():
            with self.subTest(source=source):
                self.path.write_text("")
                self.open = OpenQuestions()
                self.add(says(ASKS), NOT_THE_PERSON["another session"], says("Noted."))
                self.assertEqual(self.asked(), "Shall I also water the ferns?")
                self.add(record)
                self.assertEqual([self.asked(), self.asked(idle=True)], ["", ""])

    def test_a_later_question_stands_with_the_one_before_it(self):
        self.add(says(ASKS, 1), NOT_THE_PERSON["another session"], says("Is the shed locked?", 9), NOT_THE_PERSON["a hook"])
        self.assertEqual(self.asked_at(), ("Is the shed locked? (+1 more)", 9.0))
        found = self.whole()
        self.assertEqual((found.question, found.each), ("Asked before: Shall I also water the ferns?\nIs the shed locked?", ("Shall I also water the ferns?", "Is the shed locked?")))
        self.add(prompt(origin=HUMAN))
        self.assertIsNone(self.whole())

    def test_the_same_question_in_a_later_answer_stands_once(self):
        self.add(says(ASKS, 1), NOT_THE_PERSON["another session"], says(ASKS, 9), NOT_THE_PERSON["a hook"])
        self.assertEqual(self.asked_at(), ("Shall I also water the ferns?", 9.0))

    def test_two_questions_that_differ_only_behind_the_question_mark_both_stand(self):
        for case, older, newer, apart in (
            ("a list", "1. Shall I merge it now? (#41)\n2. Shall I delete the old branch?", "1. Shall I merge it now? (#42)\n2. Shall I delete the old branch?", ("#41", "#42")),
            ("one line", "Shall I merge it now? (#41)", "Shall I merge it now? (#42)", ("#41", "#42")),
            ("the next line", "Shall I merge it now?\n\nIt is number 41.", "Shall I merge it now?\n\nIt is number 42.", ("41", "42")),
            ("a line above in the same sentence", "Number 41 is ready and checked, so that one question is left,\nshall I merge it now?", "Number 42 is ready and checked, so that one question is left,\nshall I merge it now?", ("41", "42")),
            ("a list with code", "1. Shall I run it now?\n   ```\n   rake 41\n   ```\n2. Shall I rest?", "1. Shall I run it now?\n   ```\n   rake 42\n   ```\n2. Shall I rest?", ()),
        ):
            for ended in (False, True):
                with self.subTest(case=case, ended=ended):
                    self.path.write_text("")
                    self.open = OpenQuestions()
                    self.add(prompt(origin=HUMAN), says(older, 1), NOT_THE_PERSON["another session"], says(newer, 9), *[NOT_THE_PERSON["a hook"]] * ended)
                    found = self.whole() if ended else self.open.of(self.path, True)[0]
                    self.assertEqual([at for _, at in found.parts], [1.0, 9.0])
                    said = "\n".join((*found.before, found.question, *found.after))
                    self.assertEqual([one for one in apart if one not in said], [])

    def test_a_repeated_list_with_text_behind_its_question_marks_stands_once(self):
        asked = "1. Shall I merge it now? (#41)\n2. Shall I delete the old branch? I would say yes."
        self.add(says(asked, 1), NOT_THE_PERSON["another session"], says("All is done.\n\n" + asked, 9), NOT_THE_PERSON["a hook"])
        self.assertEqual(self.whole().parts, ())

    def test_each_of_several_numbered_questions_stands_with_its_number(self):
        lead = "I need four answers:"
        four = ("1. Which bed is first?", "2. Shall I prune the hedge?", "3. Who has the key of the shed?", "4. May I sell the old rake?")
        for case, message, wanted in (
            ("a list", lead + "\n\n" + "\n".join(four).replace("hedge?", "hedge? I would say yes."), four),
            ("a list with empty lines", lead + "\n\n" + "\n\n".join(four), four),
            ("a lead that asks too", "Please answer these?\n\n" + "\n".join(four), None),
        ):
            with self.subTest(case=case):
                self.path.write_text("")
                self.open = OpenQuestions()
                self.add(prompt(origin=HUMAN), says(message, 40), NOT_THE_PERSON["a scheduled prompt"])
                found = self.whole()
                said = "\n".join((*found.before, found.question, *found.after))
                self.assertEqual([one for one in four if one not in said], [])
                if wanted:
                    self.assertEqual(found.each, wanted)

    def test_a_new_start_finds_a_question_far_behind_the_end_of_a_long_conversation(self):
        row = {**RESULT, "message": {"content": [{"type": "tool_result", "tool_use_id": "a", "content": "x" * 200_000}]}}
        self.add(prompt(origin=HUMAN), says(ASKS, 40), NOT_THE_PERSON["a scheduled prompt"], *[CALL, row] * 12)
        self.assertGreater(self.path.stat().st_size, 2 << 20)
        self.assertEqual(self.asked_at(), ("Shall I also water the ferns?", 40.0))

    def test_a_question_before_the_next_call_of_the_same_turn_is_not_open(self):
        self.add(prompt(origin=HUMAN), says("Is the shed locked?"), CALL, RESULT, NOT_THE_PERSON["another session"])
        self.assertEqual([self.asked(), self.asked(idle=True)], ["", ""])

    def test_a_line_that_is_only_half_written_is_read_when_it_is_whole(self):
        self.add(says(ASKS))
        line = json.dumps(prompt(origin=HUMAN))
        with self.path.open("a") as saved:
            saved.write(line[:20])
        self.assertEqual(self.asked(idle=True), "Shall I also water the ferns?")
        with self.path.open("a") as saved:
            saved.write(line[20:] + "\n")
        self.assertEqual(self.asked(idle=True), "")

    def test_a_deeply_nested_line_hides_no_line_before_or_after_it(self):
        self.add(says(ASKS, 5))
        self.nested()
        self.assertEqual([self.asked(idle=True), self.open.standing(self.path)[0].line], ["Shall I also water the ferns?"] * 2)
        self.nested()
        self.add(NOT_THE_PERSON["another session"])
        self.assertEqual(self.asked(), "Shall I also water the ferns?")
        with mock.patch("steer_it.open_question.conversation", return_value=self.path):
            self.assertFalse(OpenQuestions().typed_after("tree", 6))
            self.nested()
            self.add(prompt(origin=HUMAN, timestamp=at(7)))
            self.nested()
            self.assertTrue(OpenQuestions().typed_after("tree", 6))
        self.assertEqual(self.asked(), "")

    def nested(self) -> None:
        with self.path.open("a") as saved:
            saved.write(NESTED)

    def test_a_secret_in_a_question_is_masked_and_a_missing_file_asks_nothing(self):
        self.add(says("Shall I use password=hunter2secret now?"))
        self.assertNotIn("hunter2secret", self.asked(idle=True))
        self.assertTrue(self.asked(idle=True))
        self.assertEqual(self.open.of(self.path.with_name("none.jsonl"), True), (None, None))


FERNS, SHED = "Shall I also water the ferns?", SHED_ASKED
PUBLISH = "Shall I publish the page now?"
OTHER_QUESTIONS = (
    ("Shall I delete the old backups?", "How shall I delete the old backups of the spring, by hand or by a job?"),
    ("Which one do you want?", "Which one do you want for the label: red or blue?"),
    ("Shall I use C++ for the new parser?", "Shall I use C for the new parser?"),
    ("Shall I start it with -f today?", "Shall I start it with f today?"),
    ("Shall I rotate the token *** now?", "Shall I rotate the token now?"),
    ("The page is built. Shall I publish the page now?", "Shall I publish the page now?"),
)
LIST = "I need two answers:\n\n1. Shall the old gate stay?\n2. Is Monday right for the harvest?"


class EachAlone(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": f"{folder.name}/state", "CLAUDE_CODE_SESSION_ID": "tree"}))
        self.path = Path(folder.name) / "tree.jsonl"
        self.view = cockpit.View()

    def row(self, *records: dict, group: Group = Group.IDLE, **told: object) -> cockpit.Row:
        self.path.write_text("".join(json.dumps(record) + "\n" for record in records))
        answer, asked_at = OpenQuestions().of(self.path, group is Group.IDLE)
        one = Session(group, "claude", "plum", "orchard", "It is done.", 1.0, id="tree", answer=answer, question=answer.line if answer else "", question_at=asked_at, question_read=True)
        return cockpit.Row(("claude", "tree", "", 1), 1, one, "orchard", told, [])

    def asks(self, row: cockpit.Row) -> tuple[str, ...]:
        return guess.questions(row.session, row.told)

    def press(self, row: cockpit.Row) -> str:
        self.view.taken_at -= 5
        return self.view.not_a_question(row)

    def two(self, **about: object) -> cockpit.Row:
        return self.row(says(ASKS, 10), NOT_THE_PERSON["a notification"], says(SHED, 30), **about)

    def test_an_answered_task_stays_away_when_a_later_question_follows(self):
        self.assertEqual(self.asks(self.two(task_texts=[(FERNS, 20.0)])), (SHED,))
        row = self.two(task_texts=[(FERNS, 20.0)])
        self.assertEqual((cockpit.in_chat(row), guess.whole(row.session, row.told).question, guess.asked_at(row.session, row.told)), (SHED, SHED, 30.0))

    def test_an_answer_that_arrives_as_the_own_message_of_the_person_takes_only_its_own_question(self):
        ways = {how: own_answer(how, "behind the hut" if how == WORDS else "") for how in (CHOSEN, WORDS, DONE, REMOVED)}
        for how, said in ways.items() | {("pasted", PASTED.format(ways[CHOSEN]).strip())}:
            for sent in (prompt(said, promptSource="typed", origin=HUMAN), queued(commandMode="prompt", origin=HUMAN, prompt=said)):
                with self.subTest(how=how, kind=sent["type"]):
                    self.assertTrue(said)
                    row = self.row(says(ASKS, 10), NOT_THE_PERSON["a hook"], says(SHED, 20), sent, CALL, group=Group.WORKING, task_texts=[(SHED, 30.0)])
                    self.assertEqual(self.asks(row), (FERNS,))
        for name, said in (("words of the person behind it", f"{ways[CHOSEN]}and water the ferns"), ("words before it", f"Wait. {ways[CHOSEN]}"), ("only the first half", ways[CHOSEN][:90])):
            with self.subTest(name):
                self.assertEqual(self.asks(self.row(says(ASKS, 10), prompt(said, promptSource="typed", origin=HUMAN), CALL, group=Group.WORKING)), ())

    def test_an_own_answer_takes_its_question_also_when_the_text_asked_it_after_the_press(self):
        arrives = prompt(own_answer(), promptSource="typed", origin=HUMAN, timestamp=at(40))
        given = {"group": Group.WORKING, "task_texts": [(SHED_ASKED, 20.0)]}
        asked = (says(ASKS, 10), NOT_THE_PERSON["a hook"], says(SHED, 30))
        self.assertEqual(self.asks(self.row(*asked, NOT_THE_PERSON["a hook"], CALL, **given)), (FERNS, SHED_ASKED))
        self.assertEqual(self.asks(self.row(*asked, arrives, CALL, **given)), (FERNS,))
        self.assertEqual(self.asks(self.row(*asked, arrives, says("I locked it.", 50), **given | {"group": Group.IDLE})), (FERNS,))
        self.assertEqual(self.asks(self.row(*asked, arrives, says(SHED, 50), **given | {"group": Group.IDLE})), (FERNS, SHED_ASKED))
        several = f"Two things are open.\n\n1. {SHED_ASKED}\n2. {FERNS}"
        self.assertEqual(self.asks(self.row(says(several, 30), arrives, CALL, **given)), (f"2. {FERNS}",))

    def test_an_own_answer_names_the_text_of_its_task(self):
        many = {"commands": ("rake --all", "sweep"), "record": "garden-ab12"}
        for asked in (SHED_ASKED, "Do we ask plum@orchard | or the shed?", "Is C:\\new the folder for the seeds?", "Shall I water | prune today?"):
            for more in ({}, many):
                for how, text in ((CHOSEN, ""), (WORDS, "All that follows\nis mine: The task: rake | Option 1: no"), (WORDS, "ask @plum"), (REMOVED, "")):
                    with self.subTest(asked=asked, more=bool(more), how=how):
                        said = own_answer(how, text, asked=asked, **more)
                        tasks = own_text.answered_task(said)
                        self.assertTrue(any(guess.is_same(asked, task) for task in tasks))
                        self.assertFalse(any(guess.is_same("Shall I rake the whole path?", task) for task in tasks))
        for said in ("Shall I water the ferns?", f"{own_answer()} and more", ""):
            with self.subTest(said=said):
                self.assertEqual(own_text.answered_task(said), ())

    def after_the_answer(self, written: str, asked: str = PUBLISH, how: str = CHOSEN, text: str = "") -> tuple[str, ...]:
        arrives = prompt(own_answer(how, text, asked=asked), promptSource="typed", origin=HUMAN, timestamp=at(40))
        return self.asks(self.row(says(written, 10), NOT_THE_PERSON["a hook"], arrives, says("It is done.", 50)))

    def test_an_own_answer_with_a_mention_takes_a_question_that_holds_a_path(self):
        asked = "Shall I move it to C:\\new today?"
        self.assertEqual(self.after_the_answer(asked, asked, WORDS, "ask @plum"), ())
        self.assertEqual(self.after_the_answer(SHED, asked, WORDS, "ask @plum"), (SHED,))

    def test_a_task_hides_no_other_question_that_has_some_of_its_words(self):
        for line, task in OTHER_QUESTIONS:
            with self.subTest(line=line):
                self.assertEqual(self.asks(self.row(says(line, 10), task_texts=[(task, None)], has_task=True)), (line,))
                self.assertEqual(self.asks(self.row(says(line, 10), task_texts=[(task, 20.0)])), (line,))
                self.assertEqual(self.after_the_answer(line, task), (line,))
        both = self.row(says("1. Shall I use C++ for the new parser?\n2. Shall I use C for the new parser?", 10), task_texts=[("Shall I use C for the new parser?", None)], has_task=True)
        self.assertEqual(self.asks(both), ("1. Shall I use C++ for the new parser?",))

    def test_a_task_hides_the_question_that_stands_in_it_as_a_whole_sentence(self):
        for task in (PUBLISH, f"The page is built. {PUBLISH}", f"{PUBLISH} A or B.", f"Which name? {PUBLISH} I am for it.", "SHALL I publish the page - now"):
            with self.subTest(task=task):
                self.assertEqual(self.asks(self.row(says(f"**{PUBLISH}**", 10), task_texts=[(task, None)], has_task=True)), ())

    def test_an_answered_task_hides_no_question_that_came_after_its_answer(self):
        self.assertEqual(self.asks(self.two(task_texts=[(SHED, 20.0)])), (FERNS, SHED))

    def test_an_open_task_takes_only_its_own_question_away(self):
        for task, left, moment in ((FERNS, SHED, 30.0), (SHED, FERNS, 10.0)):
            for group in (Group.IDLE, Group.WORKING):
                with self.subTest(task=task, group=group):
                    row = self.two(group=group, task_texts=[(task, None)], has_task=True) if group is Group.IDLE else self.row(says(ASKS, 10), NOT_THE_PERSON["a hook"], says(SHED, 30), NOT_THE_PERSON["a hook"], group=group, task_texts=[(task, None)], has_task=True)
                    self.assertEqual(self.asks(row), (left,))
                    self.assertEqual((cockpit.in_chat(row), guess.asked_at(row.session, row.told)), (left, moment))
        self.assertEqual(self.asks(self.two(task_texts=[(FERNS, None), (SHED, None)], has_task=True)), ())

    def test_an_open_task_takes_only_its_own_item_out_of_a_list(self):
        for task, left in (("Shall the old gate stay?", "2. Is Monday right for the harvest?"), ("Is Monday right for the harvest?", "1. Shall the old gate stay?")):
            with self.subTest(task=task):
                row = self.row(says(LIST, 10), task_texts=[(task, None)], has_task=True)
                self.assertEqual((self.asks(row), guess.whole(row.session, row.told).question), ((left,), left))
                both = self.row(says(ASKS, 5), NOT_THE_PERSON["a hook"], says(LIST, 10), task_texts=[(task, None)], has_task=True)
                self.assertEqual(self.asks(both), (FERNS, left))

    def test_a_request_with_a_recommendation_behind_it_may_ask(self):
        asked = "Shall I water the ferns this evening or tomorrow?"
        for said, shown in ((f"{asked} I recommend this evening.", (asked,)), ("Why did the fern cross the bed? It was feeling green.", ())):
            with self.subTest(said=said):
                self.assertEqual(self.asks(self.row(says(said, 10))), shown)
                self.assertEqual(self.asks(self.row(says(said, 10), prompt("Yes.", promptSource="typed", origin=HUMAN))), ())

    def test_a_task_hides_a_request_with_text_behind_it_only_when_the_texts_agree(self):
        asked = "Shall I water the ferns this evening?"
        for behind, task, goes in (
            ("I recommend it.", asked, True),
            ("I recommend it.", f"{asked} I recommend it.", True),
            ("I recommend it.", f"{asked} I recommend tomorrow.", False),
            ("I recommend it.", f"{asked} I suggest bed 4.", False),
            ("I suggest bed 4.", asked, False),
            ("I suggest bed 4.", f"{asked} I suggest bed 4.", True),
            ("I suggest bed 4.", f"{asked} I suggest bed 5.", False),
        ):
            with self.subTest(behind=behind, task=task):
                given = {"task_texts": [(task, None)], "has_task": True}
                self.assertEqual(self.asks(self.row(says(f"{asked} {behind}", 10), **given)), () if goes else (asked,))

    def test_a_task_hides_a_question_only_with_the_same_text_behind_the_question_mark(self):
        asked, other = "Shall I merge it now?", "2. Shall the old gate stay?"
        for behind, task, goes in (
            (" (#41)", f"{asked} (#42)", False),
            (" (#41)", asked, False),
            (" (#41)", f"{asked} (#41)", True),
            (" (#41)", f"{asked} (#41, #42)", False),
            (" (#41)", f"{asked} (#41 is closed, I mean #42)", False),
            (" (all)", f"{asked} (all but the last one)", False),
            (" (all)", f"{asked} (all). But not the last one.", False),
            (" (main)", f"{asked} (main). I mean the release branch.", False),
            (" (`src/gate.py`:12)", f"{asked} (`src/gate.py`:12)", True),
            ("", f"{asked} (#42)", False),
            ("", f"{asked} [#42]", False),
            ("", f"{asked} #42", False),
            ("", f"{asked} **(#42)**", False),
            ("", f"{asked} I mean the pull request 42.", False),
            ("", f"{asked} (yes or no)", True),
            ("", asked, True),
        ):
            with self.subTest(behind=behind, task=task):
                given = {"task_texts": [(task, None)], "has_task": True}
                self.assertEqual(self.asks(self.row(says(f"{asked}{behind}", 10), **given)), () if goes else (f"{asked}{behind}".replace("`", ""),))
                self.assertEqual(self.asks(self.row(says(f"1. {asked}{behind}\n{other}", 10), **given)), (other,) if goes else (f"1. {asked}", other))

    def test_a_task_hides_a_question_with_the_same_text_on_the_next_line(self):
        asked = "Shall I merge it now?"
        for below, task, goes in (("(#41)", "(#41)", True), ("(#41)", "(#42)", False), ("(#41)", "", True), ("(#41, #42)", "(#41)", False), ("PR #41.\nIt is green.", "PR #41.", True), ("PR #41.", "PR #42.", False)):
            with self.subTest(below=below, task=task):
                row = self.row(says(f"{asked}\n\n{below}", 10), task_texts=[(f"{asked} {task}".strip(), None)], has_task=True)
                self.assertEqual(self.asks(row), () if goes else (asked,))

    def test_a_task_takes_an_item_of_a_list_with_its_choices_or_a_recommendation_below_it(self):
        ferns, plum = "Shall I water the ferns this evening?", "Shall I prune the plum tree this week?"
        for name, first, second in (
            ("choices", "\n- A: this evening (recommended)\n- B: at 7 in the morning", "\n   A) this week\n   B) in spring (recommended)"),
            ("a recommendation", "\n   I recommend this evening.", "\n   I recommend in spring."),
            ("text behind it and choices", " (both beds)\n- A: yes\n- B: no", "\n- A: yes\n- B: no"),
        ):
            said = f"1. {ferns}{first}\n2. {plum}{second}"
            one = f"{ferns} (both beds)" if "(both" in first else ferns
            for tasks, left in (((one,), (f"2. {plum}",)), ((one, plum), ()), ((f"{ferns} I mean bed 4.",), (f"1. {ferns}", f"2. {plum}"))):
                with self.subTest(name=name, tasks=tasks):
                    self.assertEqual(self.asks(self.row(says(said, 10), task_texts=[(task, None) for task in tasks], has_task=True)), left)

    def test_a_task_leaves_an_item_of_a_list_when_the_lines_below_it_may_name_another_thing(self):
        asked, other = "Shall I merge it now?", "2. Shall the old gate stay?"
        for name, said, task, left in (
            ("a number below", f"1. {asked}\n- pull request 41\n{other}", asked, (f"1. {asked}", other)),
            ("a number on the line", f"1. {asked} (#41)\n- A: yes\n- B: no\n{other}", asked, (f"1. {asked}", other)),
            ("the same question twice", f"1. {asked}\n- the old gate\n2. {asked}\n- the new gate", asked, (f"1. {asked}", f"2. {asked}")),
            ("the same question twice, one named", f"1. {asked}\n- the old gate\n2. {asked}\n- the new gate", f"{asked} The new gate", (f"1. {asked}",)),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.asks(self.row(says(said, 10), task_texts=[(task, None)], has_task=True)), left)

    def test_a_task_takes_a_question_that_stands_over_two_lines(self):
        first, last = "Shall I water the long row of ferns behind the old shed beside the gate", "this evening or tomorrow?"
        for task, left in ((f"{first} {last}", ()), (f"{first}\n{last}", ()), (last, ()), (f"{first} {last} I mean bed 4.", (last,)), (f"Shall I water the long row of roses {last}", (last,))):
            with self.subTest(task=task):
                self.assertEqual(self.asks(self.row(says(f"{first}\n{last}", 10), task_texts=[(task, None)], has_task=True)), left)

    def test_an_older_list_that_loses_an_item_still_shows_the_text_behind_the_others(self):
        older = "1. Shall I merge it now? (#41)\n2. Shall I merge it now? (#42)\n3. Shall the old gate stay?"
        row = self.row(says(older, 10), NOT_THE_PERSON["a hook"], says(SHED, 30), task_texts=[("Shall I merge it now? (#42)", None)], has_task=True)
        self.assertEqual(guess.whole(row.session, row.told).question.splitlines(), ["Asked before: 1. Shall I merge it now? (#41) 3. Shall the old gate stay?", SHED])

    def test_a_task_takes_an_item_of_a_list_with_all_its_text_behind_the_question_mark(self):
        asked = "1. Shall I merge it now? (#41) I would say yes.\n2. Shall I merge it now? (#42)\n3. Merge it? (#43)"
        for task, left in (
            ("All is green. Shall I merge it now? (#41) I would say yes.", ("2. Shall I merge it now? (#42)", "3. Merge it? (#43)")),
            ("Shall I merge it now? (#41)", ("1. Shall I merge it now? (#41) I would say yes.", "2. Shall I merge it now? (#42)", "3. Merge it? (#43)")),
            ("Shall I merge it now? (#42)", ("1. Shall I merge it now? (#41) I would say yes.", "3. Merge it? (#43)")),
            ("Shall I merge it now? (#421)", ("1. Shall I merge it now? (#41) I would say yes.", "2. Shall I merge it now? (#42)", "3. Merge it? (#43)")),
            ("Merge it? (#43)", ("1. Shall I merge it now? (#41) I would say yes.", "2. Shall I merge it now? (#42)")),
        ):
            with self.subTest(task=task):
                row = self.row(says(asked, 10), task_texts=[(task, None)], has_task=True)
                self.assertEqual(tuple(guess.whole(row.session, row.told).question.splitlines()), left)

    def test_an_item_keeps_its_text_after_an_own_answer_took_another_item(self):
        asked = "Shall I merge it now?"
        arrives = prompt(own_answer(asked=f"{asked} (#42)"), promptSource="typed", origin=HUMAN, timestamp=at(20))
        row = self.row(says(f"1. {asked} (#41)\n2. {asked} (#42)", 10), arrives, task_texts=[(asked, None)], has_task=True)
        self.assertEqual((self.asks(row), guess.whole(row.session, row.told).question), ((f"1. {asked}",), f"1. {asked} (#41)"))

    def test_a_long_list_that_loses_an_item_keeps_its_questions_and_not_its_long_text(self):
        row = self.row(says(f"1. Shall I merge it now?\n2. Shall the old gate stay? {'rake ' * 1000}\n3. Who has the key?", 10), task_texts=[("Shall I merge it now?", None)], has_task=True)
        self.assertEqual(guess.whole(row.session, row.told).question, "2. Shall the old gate stay?\n3. Who has the key?")

    def test_a_question_that_the_session_saved_still_asks_when_the_one_in_its_text_goes(self):
        works = lambda: self.row(says(ASKS, 10), NOT_THE_PERSON["a hook"], CALL, group=Group.WORKING, question="Which lane is first?")
        for name, goes in (("not a question", lambda: self.press(works())), ("withdrawn", _withdraw_chat)):
            with self.subTest(name):
                self.assertEqual(self.asks(works()), (FERNS,))
                self.assertTrue(goes())
                self.assertEqual((self.asks(works()), guess.word(works().session, works().told)), ((), guess.ASKS_YOU))
                self.press(works())

    def test_the_key_takes_one_question_after_the_other_and_then_brings_each_back(self):
        self.assertIn("earlier question of it shows now", self.press(self.two()))
        self.assertEqual(self.asks(self.two()), (FERNS,))
        self.assertIn("taken away as not a question. n ", self.press(self.two()))
        self.assertEqual(self.asks(self.two()), ())
        self.view = cockpit.View()
        self.assertIn("the 2 questions are back", self.press(self.two()))
        self.assertEqual(self.asks(self.two()), (FERNS, SHED))

    def test_the_key_brings_back_nothing_that_the_person_answered_or_the_session_withdrew(self):
        self.press(self.two())
        self.assertIn("no question stands", self.press(self.row(says(ASKS, 10), THE_PERSON["typed"], says("It is done.", 40))))
        _withdraw_chat()
        self.press(self.two())
        self.assertEqual(self.asks(self.two()), ())


def idle_with(text: str) -> cockpit.Row:
    return cockpit.Row(("claude", "fig", "", 1), 1, Session(Group.IDLE, "claude", "fig", "/orchard", text, None), "orchard", {}, [])


class Closing(unittest.TestCase):
    def test_the_last_words_that_ask_the_person_are_the_question(self):
        for message, question in (
            ("Shall I go on?", "Shall I go on?"),
            ("**Shall I go on?**", "Shall I go on?"),
            ('He wrote "Shall I go on?"', 'He wrote "Shall I go on?"'),
            ("Shall I go on? (yes or no)", "Shall I go on? (yes or no)"),
            ("Shall I go on?\n\nYes or no.", "Shall I go on?"),
            ("Which hedge is first?\n- the long one behind the old shed\n- the short one beside the new gate", "Which hedge is first?"),
            ("Shall I go on? I did not start the engine yet.", ""),
            ("Shall I go on?\n\nI did not start the engine yet.", ""),
            ("It is done.", ""),
            ("", ""),
        ):
            with self.subTest(message=message):
                self.assertEqual(transcript.shown_question(message), question)

    def test_a_short_choice_behind_the_question_on_its_line_keeps_it_a_question(self):
        for line in (
            "Do you want me to have pyright and its Claude Code plugin downloaded for this one test? Yes or no.",
            "**Shall I water the long hedge behind the old shed first?** Yes or no.",
            "- Shall I water the long hedge behind the old shed first? Just say yes or no",
            "Shall I water the long hedge behind the old shed first? yes/no",
            "Which hedge of the garden behind the old shed is first? A, B or C.",
            "Shall I water the long hedge behind the old shed first? Yes / no",
            "Shall I water the long hedge behind the old shed first? (y/n)",
            "Shall I water the long hedge behind the old shed first? Please answer yes or no!",
        ):
            with self.subTest(line=line):
                said = transcript.last_line(line)
                self.assertEqual(transcript.shown_question(f"The hedge is dry.\n\n{line}"), said)
                self.assertEqual(cockpit.asked(idle_with(said)), said)
                self.assertFalse(cockpit.answer_not_read(idle_with(said)))

    def test_a_line_that_quotes_a_question_and_goes_on_asks_nothing(self):
        for line in (
            'I read "Do you want pyright downloaded? Yes or no." in the log of the test.',
            'The line "Shall I go on? Yes or no." was gone.',
            'He wrote "ready?" and left the long garden behind the shed.',
            'The old prompt of the garden was "Shall I go on? Yes or no"',
            "The old prompt of the garden was “Shall I go on? Yes or no”",
            "The old prompt of the garden said Shall I go on? It is gone.",
            "What did the long check of the whole garden find? Nothing.",
            "What did the long check of the whole garden find? Nothing. One or two weeds.",
            "Shall I go on with the long hedge? Yes or no was the only text that it showed.",
            "The page of the garden is at http://localhost:8080/?yes or no.",
            "The old prompt `Continue? Yes or no` appeared.",
            "The old prompt 'Shall I go on? Yes or no' appeared.",
            "The old prompt of the garden was 'Shall I go on? Yes or no'",
            "The field `email?` of the garden is string or null.",
            "The method of the garden calls `valid?` once or twice.",
            "Did all the long tests of the garden pass? 12/12.",
            "How long does the watering of the garden take? One or two minutes.",
            "Where does the fault of the garden come from? src/steer_it",
        ):
            with self.subTest(line=line):
                self.assertEqual(transcript.shown_question(f"The hedge is dry.\n\n{line}"), "")
                self.assertEqual(cockpit.asked(idle_with(transcript.last_line(line))), "")

    def test_a_list_below_the_question_never_takes_its_place(self):
        for question, last in (
            ("Which way should I take for the release?", "- Fast? One or two days.\n- Slow? Three or four days."),
            ("Shall I start the long build of the garden now?", "- Types clean? 2/2\n- Lint clean? 3/3"),
        ):
            with self.subTest(question=question):
                self.assertEqual(transcript.shown_question(f"{question}\n\n{last}"), question)

    def test_the_question_is_found_in_the_answer_and_shown_with_its_secret_masked(self):
        for message, shown in (
            ("**Shall I go on?**", "Shall I go on?"),
            ("Shall I use password=hunter2secret?", "Shall I use password=***"),
            ("-----BEGIN PRIVATE" + " KEY-----\nhunter2secret, right?\n-----END PRIVATE" + " KEY-----", "***"),
            ("I kept password=hunter2secret.", ""),
        ):
            with self.subTest(message=message):
                self.assertEqual(transcript.shown_question(message), shown)

    def test_the_last_line_of_a_codex_and_a_copilot_answer_is_masked_with_the_line_before_it(self):
        answer = "I set the password:\nhunter2secret, shall I use it?"
        codex_says = [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": answer}}]
        copilot_says = [{"type": "assistant.message", "timestamp": at(8), "data": {"content": answer}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}]
        with tempfile.TemporaryDirectory() as folder:
            for read, records in ((codex._state, codex_says), (copilot._state, copilot_says)):
                with self.subTest(tool=read.__module__):
                    path = Path(folder) / "tree.jsonl"
                    path.write_text("".join(json.dumps(record) + "\n" for record in records))
                    said = read(path)[1]
                    self.assertTrue(said.endswith("shall I use it?"), said)
                    self.assertNotIn("hunter2secret", said)

    def test_a_request_with_a_recommendation_behind_it_may_ask_in_each_tool(self):
        asked = "Shall I water the ferns this evening or tomorrow?"
        for said, shown in ((f"{asked} I recommend this evening.", asked), ("Why did the fern cross the bed? It was feeling green.", "")):
            codex_says = [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": said}}]
            copilot_says = [{"type": "assistant.message", "timestamp": at(8), "data": {"content": said}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}]
            for tool, state, answer, records in (("codex", codex._state, codex._asked, codex_says), ("copilot", copilot._state, copilot._asked, copilot_says)):
                with self.subTest(tool=tool, said=said), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "tree.jsonl"
                    path.write_text("".join(json.dumps(record) + "\n" for record in records))
                    text = state(path)[1]
                    found = answer(path, text)
                    self.assertEqual(found.line if found else "", shown)
                    row = cockpit.Row((tool, "tree"), 1, Session(Group.IDLE, tool, "plum", "garden", text, None, answer=found), "garden", {}, [])
                    self.assertEqual(guess.in_text(row.session, {}), shown)

    def test_a_question_stays_a_question_when_its_last_word_is_masked(self):
        for answer, hidden in (("Shall I rotate the token now?", "now"), ("I am done.\n\nMay I change the password today?", "today"), ("**Shall I use the password hunter2secret?**", "hunter2secret")):
            self.assertIn(hidden, answer)
            codex_says = [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": answer}}]
            copilot_says = [{"type": "assistant.message", "timestamp": at(8), "data": {"content": answer}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}]
            claude_says = [says(answer)]
            for tool, read, records in (("codex", codex._state, codex_says), ("copilot", copilot._state, copilot_says), ("claude", claude_text, claude_says)):
                with self.subTest(tool=tool, answer=answer), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "projects" / "garden" / "tree.jsonl"
                    path.parent.mkdir(parents=True)
                    path.write_text("".join(json.dumps(record) + "\n" for record in records))
                    said = read(path)[1]
                    session = Session(Group.IDLE, tool, "plum", "garden", said, None)
                    self.assertTrue(cockpit.asked(cockpit.Row((tool, "tree"), 1, session, "garden", {}, [])), said)
                    self.assertNotIn(hidden, said)

    def test_a_deeply_nested_line_leaves_the_state_and_the_words_of_each_tool(self):
        codex_says = [{"type": "event_msg", "timestamp": at(8), "payload": {"type": "task_started"}}, {"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": ASKS}}]
        copilot_says = [{"type": "assistant.message", "timestamp": at(8), "data": {"content": ASKS}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}]
        for tool, read, records in (("codex", codex._state, codex_says), ("copilot", copilot._state, copilot_says), ("claude", claude_text, [prompt(), says(ASKS)])):
            with self.subTest(tool=tool), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "projects" / "garden" / "tree.jsonl"
                path.parent.mkdir(parents=True)
                path.write_text(NESTED + "".join(json.dumps(record) + "\n" + NESTED for record in records))
                self.assertEqual(list(transcript.newest_records(path)), records[::-1])
                self.assertEqual(read(path)[:2], (Group.IDLE, "Shall I also water the ferns?"))

    def test_a_password_that_a_sentence_names_shows_in_no_session_of_any_tool(self):
        for answer in ("The password is:\nplum7shed", "The password is:\n\n```\nplum7shed\n```", "The password is: plum7shed", "The password is plum7shed"):
            self.assertIn("plum7shed", answer)
            codex_works = [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "agent_message", "message": answer}}]
            copilot_works = [{"type": "assistant.message", "timestamp": at(9), "data": {"content": answer}}]
            records = {
                (codex._state, Group.IDLE): [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": answer}}],
                (copilot._state, Group.IDLE): [*copilot_works, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}],
                (codex._state, Group.UNKNOWN): [{"type": "event_msg", "timestamp": at(8), "payload": {"type": "task_started"}}, *codex_works],
                (copilot._state, Group.UNKNOWN): [{"type": "assistant.turn_start", "timestamp": at(8), "data": {}}, *copilot_works],
            }
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "tree.jsonl"
                for (read, group), written in records.items():
                    with self.subTest(answer=answer, tool=read.__module__, group=group):
                        path.write_text("".join(json.dumps(record) + "\n" for record in written))
                        found = read(path)
                        self.assertEqual(found[0], group)
                        if group is Group.IDLE:
                            self.assertNotIn("plum7shed", found[1])
                            self.assertIn("***", found[1])
                        else:
                            self.assertEqual(found[1], "")

    def test_an_answer_that_asks_nothing_gets_no_question_mark(self):
        for answer in ("I rotated the token now.", "Shall I rotate the token now?\n\nI did not start the engine yet."):
            with self.subTest(answer=answer):
                self.assertFalse(transcript.shown_line(answer).endswith("?"))


if __name__ == "__main__":
    unittest.main()


class WholeText(unittest.TestCase):
    def session(self, tool: str, answer: str, level_one: bool = True, level_two: bool = True, more: tuple[dict, ...] = ()) -> Session:
        records = {
            "claude": [prompt(), says(answer)],
            "codex": [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": answer}}],
            "copilot": [{"type": "assistant.message", "timestamp": at(8), "data": {"content": answer}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}],
        }[tool]
        yes = {"read_answers": mock.Mock(return_value=level_two), "read_sessions": mock.Mock(return_value=level_one)}
        with tempfile.TemporaryDirectory() as name, mock.patch.multiple(claude.consent, **yes):
            folder = Path(name)
            path = {"claude": folder / "projects" / "garden" / "tree.jsonl", "codex": folder / "sessions" / "2026" / "01" / "01" / "rollout-x-tree.jsonl", "copilot": folder / "tree" / "events.jsonl"}[tool]
            path.parent.mkdir(parents=True)
            path.write_text("".join(json.dumps(record) + "\n" for record in (*records, *more)))
            if tool == "codex":
                return codex._session(folder, "tree", os.getpid())
            if tool == "copilot":
                return copilot._session(path.parent, os.getpid())
            with mock.patch.object(claude, "_config", return_value=folder), mock.patch.object(claude, "OPEN", OpenQuestions()):
                return claude._session({"sessionId": "tree", "pid": 1, "status": "idle", "name": "plum"}, {}, set())

    def test_each_tool_gives_the_whole_text_with_its_secrets_masked(self):
        for tool in ("claude", "codex", "copilot"):
            with self.subTest(tool=tool):
                choices = "\n\n1. Yes\n2. No" if tool == "claude" else ""
                answer = self.session(tool, f"The key is password=hunter2secret.\n\nShall I also water\nthe ferns?{choices}").answer
                self.assertEqual((answer.question, answer.after), ("Shall I also water the ferns?", ("1. Yes", "2. No") if choices else ()))
                self.assertNotIn("hunter2secret", str((answer.before, answer.question, answer.after)))
                self.assertTrue(answer.before[0].startswith("The key is"))

    def test_without_the_yes_for_the_last_answer_no_tool_gives_the_text(self):
        for tool, level_one, level_two in (("claude", True, False), ("claude", False, False), ("codex", False, False), ("copilot", False, False)):
            with self.subTest(tool=tool, level_one=level_one):
                one = self.session(tool, ASKS, level_one, level_two)
                self.assertIsNone(one.answer)
                self.assertIsNone(guess.whole(one, {}))

    def test_a_next_answer_without_a_question_leaves_no_text(self):
        more = {
            "claude": (prompt("yes"), says("I watered them.")),
            "codex": ({"type": "event_msg", "timestamp": at(12), "payload": {"type": "task_started"}}, {"type": "event_msg", "timestamp": at(13), "payload": {"type": "task_complete", "last_agent_message": "I watered them."}}),
            "copilot": ({"type": "assistant.message", "timestamp": at(12), "data": {"content": "I watered them."}}, {"type": "assistant.turn_end", "timestamp": at(13), "data": {}}),
        }
        for tool, records in more.items():
            with self.subTest(tool=tool):
                self.assertIsNotNone(self.session(tool, ASKS).answer)
                self.assertIsNone(self.session(tool, ASKS, more=records).answer)

    def test_a_hidden_session_has_no_text(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool), mock.patch.dict(os.environ, {"TMUX": "x"}), mock.patch("sys.stdout.isatty", return_value=True):
                (hidden,), _ = privacy.hide([self.session(tool, ASKS)])
                self.assertIsNone(hidden.answer)
                self.assertNotIn("ferns", str((hidden.question, hidden.text)))

    def test_the_state_of_the_cockpit_and_steer_needs_hold_no_words_before_the_question(self):
        one = self.session("claude", ASKS)
        self.assertIn("hedge", one.answer.before[0])
        view = view_of([(one, {})])
        view.chosen, view.details = view.rows[0].key, True
        self.assertNotIn("hedge", json.dumps(cockpit_state.picture(view, "list", None, False, 80, 22)))
        for run in (needs.run, needs.run_json):
            output = io.StringIO()
            with self.subTest(run=run.__name__), mock.patch.object(needs, "collect", return_value=([one], [])), mock.patch.object(needs, "context", return_value=needs.Context({}, {}, None, [])), redirect_stdout(output):
                run()
            self.assertIn("plum", output.getvalue())
            self.assertNotIn("hedge", output.getvalue())
