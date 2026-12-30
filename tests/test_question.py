import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from steer_it import caller, cli, person_box, question, status

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
OPTIONS = "keep the lane|remove the lane|ship 0.70.1"


class Ask(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        kept = {name: value for name, value in os.environ.items() if name not in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "CLAUDE_CODE_SESSION_ID")}
        for patch in (
            mock.patch.dict(os.environ, {**kept, "XDG_STATE_HOME": folder.name}, clear=True),
            mock.patch.object(caller, "find", return_value=caller.Caller(person=True)),
            mock.patch.object(status.needs, "collect", return_value=([], [])),
            mock.patch.object(status.deferred, "lines", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_ask(self, *flags, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["steer-it", "ask", *flags]), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), code, errors.getvalue())
        return errors.getvalue() if code else output.getvalue()

    def open(self, *extra, record="ws-1", options=OPTIONS):
        return self.run_ask("--record", record, "--question", "Which lane?", "--options", options, *extra)

    def files(self):
        return sorted(self.root.rglob("asks/*/tasks/*.json"), key=lambda place: int(place.stem))

    def saved(self):
        return json.loads(self.files()[-1].read_text())

    def session(self, name="fig-1"):
        return mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": name})

    def agent(self, name="fig-1"):
        return mock.patch.multiple(caller, find=mock.Mock(return_value=caller.Caller())), self.session(name)

    def json(self, *flags):
        found = json.loads(self.run_ask(*flags, "--json"))
        self.assertEqual(list(found), ["version", "tasks"])
        self.assertEqual(found["version"], 1)
        return found["tasks"]

    def status(self):
        return status.lines()[0]


class Open(Ask):
    def test_status_counts_each_open_question_and_names_its_record(self):
        self.assertNotIn("for you", self.status())
        self.assertEqual(self.open(), "question for ws-1 opened\n")
        self.assertEqual(self.status().splitlines()[0], "1 decision waits for you: ws-1")
        self.open(record="ws-2.14")
        self.assertEqual(self.status().splitlines()[0], "2 decisions wait for you: ws-1, ws-2.14")

    def test_a_new_question_for_a_record_replaces_the_one_before(self):
        self.open()
        self.run_ask("--resolve", "ws-1", "--words", "2")
        self.open(options="a|b")
        self.assertEqual(self.saved()["options"], ["a", "b"])
        self.assertIn("1 decision waits for you: ws-1", self.status())

    def test_an_open_question_belongs_to_the_session_that_asked_until_it_is_closed(self):
        with self.session():
            for record, hour in (("ws-1", 2), ("ws-2", 1)):
                with mock.patch.object(question.seen, "now", return_value=NOW - timedelta(hours=hour)):
                    self.open(record=record)
        asked = (NOW - timedelta(hours=2)).timestamp()
        self.assertEqual(question.open_by(), {"fig-1": ("Which lane? (+1 more)", asked)})
        self.run_ask("--withdraw", "ws-2")
        self.assertEqual(question.open_by(), {"fig-1": ("Which lane?", asked)})
        with self.session():
            self.run_ask("--resolve", "ws-1", "--words", "2")
        self.assertEqual(question.open_by(), {})

    def test_a_question_without_a_session_or_with_damaged_parts_marks_no_row(self):
        self.open()
        self.assertEqual(question.open_by(), {})
        with self.session():
            self.open()
        place = next(place for place in self.files() if place.parts[-3] == "claude-fig-1")
        saved = json.loads(place.read_text())
        for damaged, marked in (({"text": 7}, {}), ({"kind": "go"}, {}), ({"options": ["a"]}, {}), ({"opened_at": "noon"}, {"fig-1": ("Which lane?", None)})):
            place.write_text(json.dumps({**saved, **damaged}))
            self.assertEqual(question.open_by(), marked)

    def test_a_question_without_options_counts_too(self):
        self.run_ask("--record", "ws-1", "--question", "Ship it?")
        self.assertIn("1 decision waits for you: ws-1", self.status())

    def test_a_question_of_a_day_or_more_has_its_own_line(self):
        for age, expected in ((timedelta(hours=23, minutes=59), "1 decision waits for you: ws-1"), (timedelta(hours=24), "1 decision waits for you for 24 hours or more: ws-1")):
            with mock.patch.object(question.seen, "now", return_value=NOW - age):
                self.open()
            self.assertEqual(question.lines(NOW), [expected])

    def test_a_damaged_file_does_not_stop_the_status_and_a_damaged_time_still_counts(self):
        self.open()
        place, saved = self.files()[0], self.saved()
        for value in ("soon", 5, None, "2026-12-16T09:00:00"):
            place.write_text(json.dumps({**saved, "opened_at": value}))
            self.assertEqual(question.lines(NOW), ["1 decision waits for you: ws-1"])
        for text in ("{", "[]", "{}", '{"record": 5}', json.dumps({**saved, "record": chr(27) + "[2J"})):
            place.write_text(text)
            self.assertEqual(question.lines(NOW), [])

    def test_only_this_user_can_read_the_file(self):
        self.open()
        self.assertEqual(stat.S_IMODE(self.files()[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.files()[0].parent.stat().st_mode), 0o700)

    def test_wrong_input_is_refused_and_stores_nothing(self):
        for flags, said in (
            (("--record", "ws-1", "--question", "  "), "--question"),
            (("--record", "../x", "--question", "Ship it?"), "PREFIX-ID"),
            (("--record", "ws-" + "1" * 198, "--question", "Ship it?"), "PREFIX-ID"),
            (("--record", "ws-1", "--question", "Ship it?", "--words", "2"), "--question does not take --words"),
            (("--withdraw", "ws-1", "--words", "2"), "--withdraw does not take --words"),
            (("--resolve", "ws-1", "--words", "2", "--options", "x|y", "--why", "so"), "--resolve does not take --options, --why"),
            (("--record", "ws-1", "--question", "x" * 201), "200 characters"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", "a|" + "x" * 201), "200 characters"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", " | "), "2 to 4 options"),
            (("--question", "Ship it?", "--options", "a"), "2 to 4 options"),
            (("--question", "Ship it?", "--options", "a|b|c|d|e"), "2 to 4 options"),
            (("--do", "Restart it", "--record", "ws-1"), "--do does not take --record"),
            (("--do", "Restart it", "--options", "a|b"), "--do does not take --options"),
            (("--do", " "), "--do needs the text"),
            (("--do", "Restart it", *("--command", "ls") * 9), "at most 8 times"),
            (("--do", "Restart it", "--command", "ls\nrm x"), "one line"),
            (("--do", "Restart it", "--command", "x" * 401), "400 characters"),
            *((("--do", "Restart it", "--command", f"ls{char}x"), "do not show") for char in "\u034f\ufe0f\U000e0100\u3164\u1160\u2800\u00a0\u2028\u200b"),
            (("--do", "Restart it", "--command", "export TOKEN=abcd1234efgh"), "looks like a secret"),
            (("--list", "--why", "so"), "--list does not take --why"),
            (("--close", "1"), "--close needs --note"),
            (("--close", "1", "--note", "so"), "no task 1"),
            (("--record", "ws-1", "--question", "Ship it?", "--recommend", "1"), "--recommend needs --options"),
            (("--record", "ws-1", "--question", "Ship it?", "--options", "a|b", "--recommend", "3"), "the ids are 1, 2"),
        ):
            with self.subTest(flags=flags):
                self.assertIn(said, self.run_ask(*flags, code=1))
        self.assertEqual(self.files(), [])

    def test_a_command_line_names_one_action(self):
        for flags in ((), ("--record", "ws-1"), ("--question", "Ship it?", "--do", "Restart it"), ("--close", "one", "--note", "so")):
            with self.subTest(flags=flags), self.assertRaises(SystemExit) as ended:
                self.run_ask(*flags)
            self.assertEqual(ended.exception.code, 2)
        self.assertEqual(self.files(), [])

    def test_a_person_closes_the_question_of_a_session_and_is_told_when_two_ask(self):
        find, one = self.agent("fig-1")
        with find, one:
            self.open("--recommend", "1")
        self.run_ask("--resolve", "ws-1", "--words", "go")
        for name in ("fig-1", "plum-1"):
            find, one = self.agent(name)
            with find, one:
                self.open("--recommend", "1", record="ws-2")
        self.assertIn("2 sessions have an open question for ws-2", self.run_ask("--resolve", "ws-2", "--words", "go", code=1))
        self.run_ask("--withdraw", "ws-2")
        self.assertEqual(question.open_by(), {})

    def test_a_store_that_cannot_be_written_stops_no_status(self):
        self.open()
        with mock.patch.object(person_box, "move_old", side_effect=OSError("read-only")):
            self.assertIn("ws-1", self.status())
            self.assertEqual(question.open_by(), {})

    def test_a_codex_or_copilot_session_that_steer_did_not_start_is_told_how_to_start(self):
        self.open()
        with mock.patch.object(caller, "find", return_value=caller.Caller(codex_or_copilot=True)):
            for flags in (("--resolve", "ws-1", "--words", "1"), ("--question", "Ship it?"), ("--list",)):
                self.assertIn("steer start", self.run_ask(*flags, code=1))
            self.assertNotIn("for you", self.status())
        self.assertEqual(len(self.files()), 1)


class Tasks(Ask):
    def setUp(self):
        super().setUp()
        for patch in self.agent():
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_three_kinds_come_back_in_one_form(self):
        commit = "gh pr merge 12 --match-head-commit " + "7bd7828e" * 5
        made = [
            *self.json("--do", "Restart it", "--command", commit, "--command", "steer", "--why", "the new version waits"),
            *self.json("--question", "Which name?"),
            *self.json("--question", "Which lane?", "--options", "a|b", "--recommend", "2", "--record", "ws-1"),
        ]
        self.assertEqual(self.json("--list"), made)
        self.assertEqual([(task["number"], task["kind"], task["record"], task["closed"]) for task in made], [(1, "do", "", {}), (2, "answer", "", {}), (3, "decide", "ws-1", {})])
        self.assertEqual((made[0]["commands"], made[0]["why"]), ([commit, "steer"], "the new version waits"))
        self.assertEqual((made[2]["options"], made[2]["recommended"]), (["a", "b"], 2))
        self.assertEqual(len({frozenset(task) for task in made}), 1)
        for text in ("1  do: Restart it", f"$ {commit}", "2  answer: Which name?", "3  decide: Which lane? (ws-1)", "2. b (recommended)"):
            self.assertIn(text, self.run_ask("--list"))

    def test_a_decision_names_the_exact_command_that_the_person_approves(self):
        (made,) = self.json("--question", "May I merge it?", "--options", "Yes|No", "--recommend", "1", "--command", "gh pr merge 12 --merge")
        self.assertEqual((made["kind"], made["commands"]), ("decide", ["gh pr merge 12 --merge"]))
        self.assertIn("$ gh pr merge 12 --merge", self.run_ask("--list"))
        self.assertIn("--options", self.run_ask("--question", "Which name?", "--command", "steer", code=1))

    def test_a_task_is_kept_open_opened_again_and_closed_with_a_reason(self):
        self.run_ask("--do", "Restart it")
        self.assertEqual(self.run_ask("--keep", "1", "--note", "it failed"), "task 1 stays open\n")
        self.assertEqual(self.json("--list")[0]["kept"], "it failed")
        self.assertEqual(self.json("--close", "1", "--note", "I did it")[0]["closed"].items() & {"how": "closed", "note": "I did it"}.items(), {("how", "closed"), ("note", "I did it")})
        self.assertEqual(self.run_ask("--list"), "No open task for the person.\n")
        self.assertIn("closed already", self.run_ask("--close", "1", "--note", "again", code=1))
        self.run_ask("--keep", "1", "--note", "not yet")
        self.assertEqual([(task["kept"], task["closed"]) for task in self.json("--list")], [("not yet", {})])

    def test_a_record_that_is_opened_again_closes_the_newer_question_of_it(self):
        self.open()
        self.open(options="a|b")
        self.run_ask("--keep", "1", "--note", "the first one after all")
        self.assertEqual([task["number"] for task in self.json("--list")], [1])

    def test_a_question_that_is_open_again_is_the_one_that_gets_the_reply(self):
        for first in ((), ("--resolve", "ws-1", "--words", "2")):
            with self.subTest(first), self.session(f"plum-{len(first)}"):
                self.open(options="a|b")
                if first:
                    self.run_ask(*first)
                self.open(options="c|d")
                if first:
                    self.run_ask(*first)
                self.run_ask("--keep", "1", "--note", "again")
                self.assertIn("option 2 (b)", self.run_ask("--resolve", "ws-1", "--words", "2"))
                self.run_ask("--keep", "1", "--note", "again")
                self.assertEqual(self.json("--withdraw", "ws-1")[0]["options"], ["a", "b"])

    def test_a_session_sees_and_changes_only_its_own_tasks(self):
        self.run_ask("--do", "Restart it")
        self.open()
        with self.session("plum-2"):
            self.assertEqual(self.json("--list"), [])
            for flags in (("--close", "1", "--note", "x"), ("--keep", "1", "--note", "x"), ("--withdraw", "ws-1"), ("--resolve", "ws-1", "--words", "1")):
                self.run_ask(*flags, code=1)
            self.assertEqual(self.status().splitlines()[0], "2 tasks of other sessions wait for the person")
            self.open(options="c|d")
        self.assertEqual([task["options"] for task in self.json("--list")], [[], OPTIONS.split("|")])

    def test_a_person_sees_all_and_withdraws_in_each_session(self):
        self.run_ask("--do", "Restart it")
        self.open()
        with mock.patch.object(caller, "find", return_value=caller.Caller(person=True)), mock.patch.dict(os.environ):
            del os.environ["CLAUDE_CODE_SESSION_ID"]
            self.assertEqual(question.lines(), ["1 decision waits for you: ws-1", "1 thing waits for you to do: task 1"])
            self.run_ask("--withdraw", "ws-1")
        self.assertEqual([task["number"] for task in self.json("--list")], [1])

    def boxes(self):
        for name in ("codex-plum", "codex-oak", "codex-ash"):
            person_box.make(name)
            person_box.add(name, person_box.Task(person_box.DECIDE, "Which lane?", options=("a", "b"), record="ws-1", opened_at=person_box.stamp_now()))
        os.mkdir(person_box.root() / "codex-oak" / person_box.READ / person_box.LOCK)

    def is_open(self):
        return {name: person_box.tasks(name)[0].is_open for name in ("codex-plum", "codex-oak", "codex-ash")}

    def as_person(self):
        return mock.patch.object(question, "find", return_value=question.Asker(person_box.NO_SESSION, person=True))

    def test_a_box_that_another_program_holds_stops_no_command_of_a_person(self):
        self.boxes()
        with self.as_person(), person_box.hold("codex-plum"):
            said = self.run_ask("--withdraw", "ws-1", code=1)
        self.assertIn("2 of 3 questions for ws-1 stay open", said)
        self.assertNotIn(str(self.root), said)
        self.assertEqual(self.is_open(), {"codex-plum": True, "codex-oak": True, "codex-ash": False})

    def test_a_new_question_of_a_person_passes_a_box_that_another_program_holds(self):
        self.boxes()
        with self.as_person(), person_box.hold("codex-plum"):
            self.assertEqual(self.open(), "question for ws-1 opened\n")
        self.assertEqual(self.is_open(), {"codex-plum": True, "codex-oak": True, "codex-ash": False})

    def test_a_task_to_do_does_not_mark_the_session_as_one_that_asks(self):
        self.run_ask("--do", "Restart it")
        self.assertEqual(question.open_by(), {})
        self.run_ask("--question", "Which name?")
        self.assertEqual(question.open_by()["fig-1"][0], "Which name?")

    def test_a_resolved_question_is_closed_as_a_word_of_the_session(self):
        self.open()
        self.assertEqual(self.json("--resolve", "ws-1", "--words", "2")[0]["closed"]["how"], person_box.SAID)
        self.assertEqual([each.name for each in self.root.rglob("given/*")], [])

    def test_a_secret_is_masked_in_each_text(self):
        token = "ghp_" + "a1B2" * 9
        self.run_ask("--do", f"Use {token}", "--why", f"because {token}")
        self.run_ask("--question", f"Is {token} right?", "--options", "yes|no")
        self.run_ask("--keep", "1", "--note", token)
        self.assertNotIn(token, "".join(place.read_text() for place in self.files()))

    def test_an_option_of_plain_words_keeps_each_word(self):
        for options, reply in (("Keep the token file|Delete the token file", "Keep the token file"), ("Use password login|Use password prompt 2", "use password prompt 2")):
            with self.subTest(options=options):
                self.open(options=options)
                self.assertIn(f"({next(one for one in options.split('|') if one.lower() == reply.lower())})", self.run_ask("--resolve", "ws-1", "--words", reply))
        long = "x " * 99 + "x"
        self.open(options=f"{long}|b", record="ws-2")
        self.assertEqual(self.saved()["options"], [long, "b"])

    def test_an_option_or_a_command_that_holds_a_secret_is_refused(self):
        token = "ghp_" + "a1B2" * 9
        for secret in (token, "token=plum", f"https://fig:{'plum'}@host", "password: plum"):
            with self.subTest(secret=secret):
                self.assertIn("looks like a secret", self.run_ask("--question", "Which?", "--options", f"Use {secret}|b", code=1))
        for secret in ("sk-or-v1-" + "0a" * 32, "sk-" + "0a" * 20):
            with self.subTest(secret=secret):
                self.assertIn("looks like a secret", self.run_ask("--do", "Log in", "--command", f"tool login {secret}", code=1))
        self.assertEqual(self.files(), [])
        self.run_ask("--do", "Tag it", "--command", f"git tag v1 {'0a' * 20}")

    def test_a_question_opened_beside_another_one_leaves_the_newer_one_open(self):
        first, second = (person_box.add("claude-fig-1", person_box.Task(person_box.ANSWER, text, record="ws-1")) for text in ("one", "two"))
        asks = question.Asker("claude-fig-1")
        for made in (second, first):
            question._replace(asks, made, lambda task, made=made: task.key != made.key or task.number < made.number)
        self.assertEqual([task.text for task in person_box.tasks("claude-fig-1") if not task.closed], ["two"])

    def test_a_session_has_at_most_fifty_open_tasks(self):
        for number in range(person_box.MOST_OPEN):
            person_box.add("claude-fig-1", person_box.Task("do", f"step {number}"))
        self.assertIn("steer ask --close NUMBER", self.run_ask("--do", "one more", code=1))
        self.run_ask("--close", "7", "--note", "done")
        self.run_ask("--do", "one more")


class Resolve(Ask):
    def test_a_clear_reply_prints_and_stores_one_option(self):
        for words, extra, chosen, text in (
            ("2", (), "2", "remove the lane"),
            ("option 2, please.", (), "2", "remove the lane"),
            ("Remove the lane", (), "2", "remove the lane"),
            ("go", ("--recommend", "3"), "3", "ship 0.70.1"),
            ("yes, at 100%", ("--recommend", "1"), "1", "keep the lane"),
            ("OK, let" + chr(0x2019) + "s go ahead with it. Thanks!", ("--recommend", "1"), "1", "keep the lane"),
            ("Yes, I choose option 3", ("--recommend", "1"), "3", "ship 0.70.1"),
            ("please ship 0.70.1.", (), "3", "ship 0.70.1"),
        ):
            with self.subTest(words=words):
                self.open(*extra)
                self.assertEqual(self.run_ask("--resolve", "ws-1", "--words", words), f"ws-1: option {chosen} ({text})\n")
                self.assertEqual((self.saved()["closed"]["option"], self.saved()["closed"]["words"]), (chosen, words))
                self.assertNotIn("for you", self.status())

    def test_a_reply_that_names_no_option_or_more_than_one_is_refused_and_still_waits(self):
        for words, said in (("1 or 2", "it names options 1, 2"), ("not sure", "it names no option"), ("go", "it names no option"), ("ship at 100% from v0.70.1", "it names no option")):
            with self.subTest(words=words):
                self.open()
                refused = self.run_ask("--resolve", "ws-1", "--words", words, code=1)
                self.assertIn(said, refused)
                self.assertIn("1: keep the lane; 2: remove the lane; 3: ship 0.70.1", refused)
                self.assertEqual(self.saved()["closed"], {})
                self.assertIn("1 decision waits", self.status())

    def test_the_refusal_marks_the_recommended_option(self):
        self.open("--recommend", "2")
        self.assertIn("2: remove the lane (recommended)", self.run_ask("--resolve", "ws-1", "--words", "1 or 3", code=1))

    def test_only_a_reply_that_starts_with_go_or_yes_means_the_recommended_option(self):
        for words in ("no go", "don't go yet", "go, but don" + chr(0x2019) + "t hurry", "let me go and think", "yes, but not now", "go? no.", "go? no...", "yes, but no" + chr(0x2026), "yes? nope", "yes, but it isn't ready", "yes, shouldn" + chr(0x2019) + "t we wait", "..."):
            with self.subTest(words=words):
                self.open("--recommend", "2")
                self.assertIn("it names no option", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        for words in ("Yes.", "go!", "yes...", "go" + chr(0x2026)):
            self.open("--recommend", "2")
            self.assertIn("option 2", self.run_ask("--resolve", "ws-1", "--words", words))

    def test_an_option_text_matches_as_whole_words_with_any_white_space(self):
        for words, options, said in (
            ("1 or remove  the\nlane", OPTIONS, "it names options 1, 2"),
            ("remove\nthe lane", OPTIONS, "option 2"),
            ("2.", OPTIONS, "option 2"),
            ("unship", "ship|wait", "it names no option"),
            ("shipping", "ship|wait", "it names no option"),
            ("v1x0", "v1.0|wait", "it names no option"),
        ):
            with self.subTest(words=words):
                self.open(options=options)
                self.assertIn(said, self.run_ask("--resolve", "ws-1", "--words", words, code=0 if said.startswith("option") else 1))

    def test_a_resolved_question_can_be_resolved_again_and_withdrawn(self):
        self.open()
        self.run_ask("--resolve", "ws-1", "--words", "1")
        self.assertIn("option 2", self.run_ask("--resolve", "ws-1", "--words", "2"))
        self.assertEqual(self.saved()["closed"]["option"], "2")
        self.run_ask("--withdraw", "ws-1")

    def test_control_characters_are_not_stored_or_printed(self):
        self.run_ask("--record", "ws-1", "--question", chr(27) + "[31mWhich?", "--options", "a" + chr(7) + " b|c")
        self.assertIn("option 1 (a b)", self.run_ask("--resolve", "ws-1", "--words", "1" + chr(7) + " a b"))
        saved = self.saved()
        for text in (saved["text"], saved["options"][0], saved["closed"]["words"]):
            self.assertTrue(text.isprintable(), repr(text))

    def test_a_damaged_question_gives_no_traceback_and_no_escape_code(self):
        self.open()
        saved = self.saved()
        for damaged in ({"recommended": []}, {"recommended": "2"}, {"recommended": 9}, {"options": 5}, {"options": [chr(0xD800), "b"]}, {"text": chr(0xD800)}, {"closed": 5, "kind": []}):
            self.files()[0].write_text(json.dumps({**saved, **damaged}))
            for flags in (("--resolve", "ws-1", "--words", "yes"), ("--withdraw", "ws-1")):
                self.assertIn("there is no open question for ws-1", self.run_ask(*flags, code=1))
        self.files()[0].write_text(json.dumps({**saved, "options": [chr(27) + "[2Ja" + chr(0xD800), "b"]}))
        refused = self.run_ask("--resolve", "ws-1", "--words", "yes", code=1)
        self.assertTrue(refused.strip().isprintable(), repr(refused))
        self.assertIn("option 2 (b)", self.run_ask("--resolve", "ws-1", "--words", "b"))

    def test_a_question_without_options_cannot_be_resolved(self):
        self.run_ask("--record", "ws-1", "--question", "Ship it?")
        self.assertIn("steer ask --record ws-1 --question TEXT --options 'A|B'", self.run_ask("--resolve", "ws-1", "--words", "go", code=1))

    def test_a_resolve_needs_the_words_and_an_open_question(self):
        self.assertIn("no open question for ws-1", self.run_ask("--resolve", "ws-1", "--words", "1", code=1))
        self.open()
        self.assertIn("--words", self.run_ask("--resolve", "ws-1", code=1))


class Beyond(Ask):
    def test_a_reply_with_any_word_beyond_a_plain_choice_is_refused_names_it_and_still_waits(self):
        for words, named in (
            ("not 2", "not"),
            ("yes ...no", "no"),
            ("go " + chr(0x2026) + "not yet", "not yet"),
            ("yes " + chr(0x201C) + "no" + chr(0x201D), "no"),
            ("yes if CI is green", "if ci is green"),
            ("2 when CI is green", "when ci is green"),
            ("yes, but later", "but later"),
            ("don" + chr(0x2019) + "t remove the lane", "don't"),
            ("yes, option 4", "4"),
            ("yes, one", "one"),
            ("yes?", "yes?"),
            ("2?", "2?"),
            ("1/2", "1/2"),
            ("no go", "no"),
        ):
            with self.subTest(words=words):
                self.open("--recommend", "2")
                refused = self.run_ask("--resolve", "ws-1", "--words", words, code=1)
                self.assertIn("words beyond a plain choice", refused)
                self.assertIn(named, refused.split("plain choice (")[1].split("). Ask again")[0])
                self.assertEqual(self.saved()["closed"], {})
                self.assertIn("1 decision waits", self.status())

    def test_a_longer_word_does_not_name_a_shorter_option(self):
        for options, words in (("5|10", "5.2"), ("5|10", "5.5"), ("ship 0.70|ship 0.71", "ship 0.70.1"), ("v1|v2", "v1.2"), (OPTIONS, "keep the lane;2"), ("a|b", ".2"), ("a|b", "!2"), ("a|b", "!b"), ("a|b", "! 2"), ("5|10", "5,5"), ("5|10", "5,1"), ("a|b", "1,2")):
            with self.subTest(words=words):
                self.open(options=options)
                self.assertIn("words beyond a plain choice", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        for options, words, chosen in (("5|10", "5.", "option 1 (5)"), (OPTIONS, "(keep the lane).", "option 1"), ("a|b", "2!", "option 2"), ("a|b", "ok, please ,2, thanks", "option 2")):
            self.open(options=options)
            self.assertIn(chosen, self.run_ask("--resolve", "ws-1", "--words", words))

    def test_a_question_or_a_time_without_a_question_mark_is_no_choice(self):
        for words in ("do i go", "do i go with the recommendation", "ok do i go ahead with that", "do i take 2", "do you go", "go at 2", "do ship 0.70.1 it"):
            with self.subTest(words=words):
                self.open("--recommend", "1")
                self.assertIn("words beyond a plain choice", self.run_ask("--resolve", "ws-1", "--words", words, code=1))

    def test_plain_words_without_go_or_yes_name_no_option(self):
        for words in ("thanks", "ok", "take the recommended option"):
            self.open("--recommend", "1")
            self.assertIn("it names no option", self.run_ask("--resolve", "ws-1", "--words", words, code=1))

    def test_an_option_text_that_is_go_or_yes_does_not_hide_the_recommended_option(self):
        for options, words in (("Go|Wait", "go with the recommendation"), ("Yes|No", "yes, take the recommended option")):
            self.open("--recommend", "2", options=options)
            self.assertIn("it names options 1, 2", self.run_ask("--resolve", "ws-1", "--words", words, code=1))
        self.assertIn("option 1 (Yes)", self.run_ask("--resolve", "ws-1", "--words", "yes"))

    def test_the_words_in_the_refusal_are_short_and_printable(self):
        self.open()
        refused = self.run_ask("--resolve", "ws-1", "--words", chr(27) + "[2J " + "x" * 5000, code=1).strip()
        self.assertLess(len(refused), 600)
        self.assertTrue(refused.isprintable())


class Withdraw(Ask):
    def test_a_withdrawn_question_no_longer_counts(self):
        self.open()
        self.open(record="ws-2")
        self.assertEqual(self.run_ask("--withdraw", "ws-1"), "question for ws-1 withdrawn\n")
        self.assertEqual(self.status().splitlines()[0], "1 decision waits for you: ws-2")

    def test_a_question_that_is_not_open_is_refused(self):
        self.open()
        self.run_ask("--withdraw", "ws-1")
        for flags in (("--withdraw", "ws-1"), ("--withdraw", "ws-9"), ("--resolve", "ws-1", "--words", "1")):
            self.assertIn("no open question", self.run_ask(*flags, code=1))


if __name__ == "__main__":
    unittest.main()
