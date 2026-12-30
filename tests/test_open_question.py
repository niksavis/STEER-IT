import itertools
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from steer_it import claude, cockpit, codex, copilot, keepalive, order, transcript, wake
from steer_it.open_question import OpenQuestions
from steer_it.session import Group, Session
from tests.test_team import drawn, texts, view_of

ASKS = "I pruned the hedge.\n\nShall I also water the ferns?"
PEER, HUMAN = {"kind": "peer", "name": "orchard"}, {"kind": "human"}
ORDER = order.text("tree", "garden-ab12", "prune the hedge\nand rake the path", "no engine", "a picture of the hedge")
PASTED = '\n\n<pasted_content id="b2d0">\n{}\n</pasted_content id="b2d0">\n'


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
        found = self.open.of(self.path, idle)
        self.assertEqual(found, OpenQuestions().of(self.path, idle))
        return found[0]

    def test_a_question_stays_open_in_a_turn_that_the_person_did_not_start(self):
        for source, record in NOT_THE_PERSON.items():
            with self.subTest(source=source):
                self.path.write_text("")
                self.open = OpenQuestions()
                self.add(prompt(origin=HUMAN), says(ASKS, 40))
                self.assertEqual(self.asked(idle=True), "Shall I also water the ferns?")
                self.add(record)
                self.assertEqual(self.open.of(self.path, False), ("Shall I also water the ferns?", 40.0))
                self.add(CALL, RESULT, says("The gate is green."))
                self.assertEqual(self.asked(), "Shall I also water the ferns?")
                self.assertEqual(self.asked(idle=True), "Shall I also water the ferns?")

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
                self.assertNotIn("ferns", session.text + repr(session))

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

    def test_a_later_question_replaces_the_first_one(self):
        self.add(says(ASKS, 1), NOT_THE_PERSON["another session"], says("Is the shed locked?", 9), NOT_THE_PERSON["a hook"])
        self.assertEqual(self.open.of(self.path, False), ("Is the shed locked?", 9.0))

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

    def test_a_secret_in_a_question_is_masked_and_a_missing_file_asks_nothing(self):
        self.add(says("Shall I use password=hunter2secret now?"))
        self.assertNotIn("hunter2secret", self.asked(idle=True))
        self.assertTrue(self.asked(idle=True))
        self.assertEqual(self.open.of(self.path.with_name("none.jsonl"), True), ("", None))


def idle_with(text: str) -> cockpit.Row:
    return cockpit.Row(("claude", "fig", "", 1), 1, Session(Group.IDLE, "claude", "fig", "/orchard", text, None), "orchard", {}, [])


REQUESTS = {
    "a choice with or": "The beds are dug. North or south?",
    "a sentence behind it": "May I cut the long hedge? It is dry enough now.",
    "a paragraph behind it": "Do you want the red gate?\n\nI keep both tins of paint.\n\nThe brush is clean.",
    "a list of done work below a request": "Should I plant the pears next?\n- the soil is dug\n- the water runs",
    "a list of choices": "Which one is first?\n- the hedge\n- the pond",
    "a noun after may": "May the new gardener open the greenhouse? Say no and it stays shut.",
    "a request behind a colon": "**One thing is open:** should the pond get six fish? Nothing dies while you think.",
    "advice behind it": "Which seed? I recommend the oats.",
    "yes or no behind it": "Dig it now? Yes or no.",
    "which with a paragraph behind it": "Which bed is first?\n\nThe spade stands in the shed since this morning.",
    "an abbreviation of versus": "Should I plant pears vs. oats? The bed is dug.",
    "a request eleven paragraphs up": "Shall I dig?\n\n" + "\n\n".join(f"The bed {number} is dug." for number in range(11)),
    "a request in a list below a line": "Still open\n- Ready? The spade is here.",
    "which below a line that opens it": "One thing is open:\nWhich bed is first?\n\nThe spade stands in the shed since this morning.",
    "which below a bold line": "**Open**\nWhich bed is first?\n\nThe spade stands in the shed since this morning.",
    "a question below a whole sentence": "Yes, the sign says that.\nShall I dig? The spade is ready.",
    "not both": "Why not both?\n- the hedge in the morning\n- the pond in the evening",
    "work that is to be done": "What is to be done?\n- the hedge in the morning\n- the pond in the evening",
    "a request behind the word that nothing is to do": "You don't need to do anything today. Would you like a bench by the pond?",
    "a quote inside a request": 'Do you approve the sign "Who left the gate open?" for the shed?',
    "a short form of ask": "Is it OK to cut the hedge? It is dry enough now.",
    "a question about the reader": "Does that work for you? The pond can wait.",
    "objections": "Any objections? The spade is ready.",
    "a short sound": "Sound good? The spade is ready.",
    "an offer": "Want to see the pond first? It is full.",
    "a polite form": "Mind if I move the bench? It stands in the sun.",
    "shall": "Shall the hedge go? It is old.",
    "can we": "Can we move the pond? It leaks.",
    "could I": "Could I borrow the ladder? The roof leaks.",
    "did you": "Did you order the seed? The bed is ready.",
    "are you": "Are you happy with the bench? The paint is still wet.",
    "have you": "Have you a key for the shed? It is shut.",
    "do we": "Do we keep the old gate? The new one is here.",
    "your call": "North or south, your call? Both beds are dug.",
    "an abbreviation": "Should I plant a herb, e.g. mint? The bed is dug.",
    "an abbreviation at the end": "Should I plant a herb, e.g. Mint?",
    "a line break inside": "The gate is painted.\nDo you want me to cut the old hedge and\nkeep the roses? Both are dry.",
    "choices that ask": "Should I:\n- cut the hedge now?\n- wait for the rain?",
    "a choice that does nothing": "Should I add the bench?\n- yes, add it\n- no action",
    "a fact at the end": "I need one fact before I go on. What is the name of the gardener?",
    "a fact with short choices": "The beds are dug. How many pears?\n- two\n- four",
    "a fact with yes or no below": "The gate is painted. Is the shed locked?\n\nYes or no.",
    "nothing to do for the writer": "I have nothing to do until the key is here. Where is the key?",
    "nothing to do on the side of the writer": "There is nothing else to do on my side. Where is the next bed?",
    "no action of a thing": "The pump takes no action at night. Is that intended?",
    "no action of the writer behind a request": "Shall I cut the hedge? I take no action before that.",
    "a fact with a short line below": "The bed is dug. Where is the key of the shed?\n\nWaiting for you.",
    "a fact with yes or no in brackets below": "The bed is dug. Is the pump on?\n\n(yes/no)",
    "a fact with yes or no behind it and more below": "Is the pump still on? Yes or no.\n\nThe rest of the work is done and the gate is painted.",
    "long numbered choices": "The bed is dug. How to go on?\n1. Fill the pond before the rain\n2. Wait for the new pump",
    "long choices": "What is the right order?\n- Fill the pond before the hedge\n- Cut the hedge before the pond",
    "reasons below a request without a request word": "Open the garden today?\n- The gate is painted\n- The pond is full",
    "a next step in the form of done work": "What is next?\n- Raised beds for the pears\n- Raised beds for the oats",
    "a block of code on one line": "This opens the gate:\n```lift the latch```\nShall I oil it?",
    "a list of files above": "Changed files:\n- beds/north/pear_tree.txt\n- beds/north/oat_field.txt\n- beds/south/mint_corner.txt\n- signs/gate_words.txt\nShould I keep them? All 40 pears are ripe.",
    "a text with a file that has no folder": "Read pears.txt oats.txt mint.txt hedge.txt pond.txt gate.txt. Shall I burn it? Rain comes soon.",
    "another language that shares a word with English": "Skal jeg grave dammen?\n- for nu kun den lille\n- for alle fiskene",
    "a joke at the end has the form of a question": "The scarecrow is up. Who hired this guy?",
}
SILENT = {
    "the joke of the record": "You do not need to do anything now.\n\nThe Orchestrator runs the entire building and he does not have a MAILBOX, chat. Sir, where do we put your letters?",
    "a riddle of the writer": "Why do I dig here? The goat knows it.",
    "a riddle of the garden": "How do we stand this? The goat sings.",
    "a joke": "Who hired this guy? The scarecrow is up.",
    "a joke with a request word in the sentence before": "You can walk on the grass now. What is its name again? The goat ate the sign.",
    "a question that its next sentence answers": "Should the gate stay open? Yes, the sign says that, so it does now.",
    "a request form that its next sentence answers": "The pump works. Do I understand it? Absolutely not.",
    "a list of done work": "What changed?\n- the hedge is cut\n- the pond is full",
    "a numbered list of done work": "What changed?\n1. The hedge is cut to the ground\n2. The pond is full of water",
    "a list of done work below how": "How does the garden look now?\n- Painted the gate in red\n- Cut the long hedge",
    "a list of reasons": "The pump stopped. Why did it stop?\n- the pipe was full of leaves",
    "a list of news": "What is new?\n- the pond has six fish",
    "nothing to do and a joke": "The gate is red, no action needed. Who hired this guy?",
    "nothing to do for the reader": "You have nothing to do now. Who hired this guy?",
    "an answer of its own": "**Is it safe?** Yes. I read the label of the tin.",
    "nothing to do behind it": "Should the pond get fish? I decided no.\n\nYou have to do nothing.",
    "a quote": 'The sign says "May I enter?" and the gate is shut.',
    "a quote at the end": 'He wrote "Shall I go on?"',
    "a quoted line": "I read this on the sign:\n> Shall I water the hedge?",
    "a block of code": "This is the script:\n```\nshall I go on?\n```",
    "a request far above": "Shall I dig?\n\n" + "\n\n".join(f"The bed {number} is dug." for number in range(12)),
}
SHORT_REQUESTS = """
North or south? Which of them? Which one? Your call? Your choice? Your pick? What will you plant? What would you plant? What can you lift? What could you lift? Can I dig? Could we dig?
Do I dig? You would like pears? You'd like pears? Is this for you? Want me there? Want to dig? Is it ok? Is that okay? Is this fine? Sounds good? Looks right? Is it all right? Look good?
Ok? Okay? Go? Agree? Agreed? Approve? Approved? Proceed? Continue? Ready? Merge? Push? Publish? Release? Delete? Any objection? Any preference? Any preferences? Any concern? Any concerns? Any thoughts?
"""
ANSWERS = "Yes. Yep. No. Nope. Never. Absolutely. Definitely. Certainly. Of course. Probably not. Certainly not. Definitely not. Of course not."
NOTHING = (
    "Nothing for you today. Nothing else for you. Nothing you need. Nothing you have to dig. Nothing you must dig. Nothing needed. Nothing is needed. Nothing waits. Nothing to do. No action. Nothing to do here. Nothing to do today. No action needed from you. There is nothing to do right now. There's nothing to do for you. Nothing to do on your side. No action is needed. No action required. "
    "You do not need to do anything. You have nothing to do. You don't have to act. You don't have to answer. You have to do nothing. You must do nothing. You need to do nothing. You do nothing."
)
TOLD = (
    "What changed? What happened? What was done? What was fixed? What was found? Which bed was fixed? How was it done? Who was found? "
    "What did I do? What did we do? What did it do? What did this do? Why? What is new? What's new?"
)
DONE = "Painted built made wrote put set cut ran"
OLD_RULE = {
    "Die Hecke ist fertig. Soll ich jetzt den Teich graben?": True,
    "Der Teich ist voll.\n\nWer hat den Zaun gestrichen?": True,
    "Der Teich ist voll. Was soll ich als n\u00e4chstes tun?": True,
    "De vijver is klaar. Zal ik nu de heg knippen?": True,
    "Soll ich den Teich graben? Der Spaten steht schon bereit.": False,
    "Ich habe die und this im Schild ersetzt. Passt das so f\u00fcr dich?": True,
    "Or qui a pris la pelle? Je ne sais pas.": False,
    "生け垣は終わりました。池を掘りますか？": True,
}


class Closing(unittest.TestCase):
    def test_only_a_request_to_the_reader_is_a_question(self):
        for cases, asks in ((REQUESTS, True), (SILENT, False)):
            for name, answer in cases.items():
                with self.subTest(name=name):
                    self.assertEqual(bool(transcript.shown_question(answer)), asks)

    def test_each_form_of_a_request_an_answer_and_nothing_to_do_is_known(self):
        for request in transcript.SENTENCE.split(SHORT_REQUESTS.strip()):
            with self.subTest(request=request):
                self.assertTrue(transcript.shown_question(f"{request} The bed is what you see and the gate is shut."))
        for advice in ("If yes, I dig.", "If no, I rest.", "I recommend it.", "I suggest it.", "My recommendation is oats.", "My advice is oats.", "My suggestion is oats."):
            with self.subTest(advice=advice):
                self.assertTrue(transcript.shown_question(f"What is the best seed? {advice}"))
        for silent in (f"Should the pond get fish? {said} The gate is shut." for said in transcript.SENTENCE.split(ANSWERS + " " + NOTHING)):
            with self.subTest(silent=silent):
                self.assertEqual(transcript.shown_question(silent), "")

    def test_a_question_that_its_list_of_done_work_answers_is_silent(self):
        for asked in transcript.SENTENCE.split(TOLD):
            with self.subTest(asked=asked):
                self.assertEqual(transcript.shown_question(f"The gate is shut. {asked}\n- the hedge is lower than before"), "")
                self.assertTrue(transcript.shown_question(f"The gate is shut. {asked}\n\nWaiting for you."))
        for asked, done in itertools.product(("What is this?", "How is it?"), DONE.split()):
            with self.subTest(asked=asked, done=done):
                self.assertEqual(transcript.shown_question(f"The gate is shut. {asked}\n- {done} the long hedge"), "")

    def test_codex_and_copilot_answers_are_read_whole(self):
        for name, answer in (REQUESTS | SILENT).items():
            codex_says = [{"type": "event_msg", "timestamp": at(9), "payload": {"type": "task_complete", "last_agent_message": answer}}]
            copilot_says = [{"type": "assistant.message", "timestamp": at(8), "data": {"content": answer}}, {"type": "assistant.turn_end", "timestamp": at(9), "data": {}}]
            for read, records in ((codex._state, codex_says), (copilot._state, copilot_says)):
                with self.subTest(name=name, tool=read.__module__), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "tree.jsonl"
                    path.write_text("".join(json.dumps(record) + "\n" for record in records))
                    self.assertEqual(bool(read(path)[-1]), name in REQUESTS)

    def test_the_old_rule_decides_in_another_language(self):
        for answer, asks in OLD_RULE.items():
            with self.subTest(answer=answer):
                self.assertEqual(bool(transcript.shown_question(answer)), asks)

    def test_the_last_words_that_ask_the_person_are_the_question(self):
        for message, question in (
            ("Shall I go on?", "Shall I go on?"),
            ("**Shall I go on?**", "Shall I go on?"),
            ("Shall I go on? (yes or no)", "Shall I go on? (yes or no)"),
            ("Shall I go on?\n\nYes or no.", "Shall I go on?"),
            ("Shall I go on?\nThe pond is full of water now", "Shall I go on?"),
            ("Which hedge is first?\n- the long one behind the old shed\n- the short one beside the new gate", "Which hedge is first?"),
            ("Shall I go on? I did not start the engine yet.", "Shall I go on? I did not start the engine yet."),
            ("Shall I go on?\n\nI did not start the engine yet.", "Shall I go on?"),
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
            "What did the long check of the whole garden find? Nothing.",
            "What did the long check of the whole garden find? Nothing. One or two weeds.",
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
