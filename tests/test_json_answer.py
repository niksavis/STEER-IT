import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import caller, claude, cli, control, controls, copilot, delivery, half_way, herdr, json_answer, mail_command, move, ready, resolver, restart, seen, send, start_steps
from steer_it.session import OnlyPerson, SourceError, state_folder
from tests import test_mail, test_pace
from tests.test_move import IDENTITY
from tests.test_restart import Restarting

FIELDS = {"version", "command", "done", "exit", "refused", "next", "said", "errors"}
FIXED = ("only-a-person", "asks-a-question", "opens-in-this-window", "not-ready", "wrong-use", "unsure", "not-possible")
WORDS = {"STATE": "on", "N": "3", "TOOL": "claude", "SIZE": "200k", "EFFORT": "high"}


def ran(*words: str, person: bool = False) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(sys, "argv", ["steer", *words]), mock.patch("sys.stdin.isatty", return_value=person),
        mock.patch("builtins.input", side_effect=AssertionError("a question")), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
    ):
        try:
            code = cli.main()
        except SystemExit as end:
            code = end.code
    return code, out.getvalue(), err.getvalue()


def answered(*words: str, person: bool = False) -> dict:
    code, out, err = ran(*words, "--json", person=person)
    assert out.count("\n") == 1 and not err, (words, out, err)
    answer = json.loads(out)
    assert code == answer["exit"], (words, code, answer)
    return answer


def given(work) -> dict:
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = json_answer.give("pace", work)
    answer = json.loads(out.getvalue())
    assert code == answer["exit"], (code, answer)
    return answer


@contextlib.contextmanager
def closed_output():
    reads, writes = os.pipe()
    os.close(reads)
    out = os.fdopen(writes, "w")
    try:
        yield out, BrokenPipeError
    finally:
        with contextlib.suppress(BrokenPipeError):
            out.close()


class Ends(io.StringIO):
    def write(self, text: str) -> int:
        raise KeyboardInterrupt


@contextlib.contextmanager
def ended_program():
    yield Ends(), KeyboardInterrupt


def refused_by(work) -> dict:
    def told():
        try:
            return work()
        except SourceError as error:
            return json_answer.tell(error)

    return given(told)


class Alone(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("bin", "home", "state", "run", "settings", "work/.steer-it"):
            (self.root / name).mkdir(parents=True)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root / "work")
        given = {"PATH": str(self.root / "bin"), "HOME": self.root / "home", "XDG_STATE_HOME": self.root / "state", "XDG_RUNTIME_DIR": self.root / "run", "XDG_CONFIG_HOME": self.root / "settings"}
        self.patched(mock.patch.dict(os.environ, {name: str(value) for name, value in given.items()}, clear=True))
        self.patched(mock.patch.object(caller, "_above", return_value=[caller.FIRST]))

    def patched(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def workspace(self):
        (self.root / "work" / ".steer-it" / "workspace.toml").write_text("")

    def state(self):
        return {str(place): place.read_bytes() for place in (self.root / "state").rglob("*") if place.is_file()}


class EachCommand(Alone):
    def test_each_command_of_the_list_answers_with_json_and_a_version(self):
        lines = {line for row in controls.ACTIONS for line in (row.command, *row.part) if line.startswith("steer ")}
        self.assertGreater(len(lines), 30)
        for line in sorted(lines):
            words = [WORDS.get(word, word) for word in shlex.split(line)[1:]]
            verbs = [word for word in words if word.islower() and not word.startswith("-")]
            verbs = next(verbs[:count] for count in range(len(verbs), 0, -1) if ran(*verbs[:count], "--help")[0] == 0)
            with self.subTest(line):
                asks = "--json" in ran(*verbs, "--help")[1] and "--json" not in words
                code, out, _ = ran(*words, *(["--json"] if asks else []))
                self.assertEqual(json.loads(out)["version"], 1, line)
                self.assertNotIn(code, (None, json_answer.WRONG_USE))
                if "said" in (answer := json.loads(out)):
                    extra = {"name", "id"} if answer["command"] in ("start", "restart") else set()
                    self.assertEqual((out.count("\n"), set(answer)), (1, FIELDS | extra))
                    self.assertEqual((answer["exit"], answer["done"]), (code, code == 0))
                    self.assertEqual((answer["refused"] in FIXED, bool(answer["next"])), (code != 0, code != 0))

    def test_the_reasons_are_a_fixed_list(self):
        self.assertEqual(sorted(json_answer.REASONS), sorted(FIXED))

    def test_a_wrong_option_is_an_answer_too(self):
        answer = answered("restart")
        self.assertEqual((answer["exit"], answer["refused"], answer["next"], answer["command"]), (2, "wrong-use", "steer restart --help", "restart"))
        self.assertIn("the following arguments are required: name", answer["errors"][-1])
        self.assertEqual(answered("pace", "stop", "--percent", "many")["command"], "pace stop")
        self.assertEqual(ran("pace", "--json", "stop", "--percent", "many")[1], ran("pace", "stop", "--percent", "many", "--json")[1])
        code, out, err = ran("restart")
        self.assertEqual((code, out, err.splitlines()), (2, "", answer["errors"]))
        code, out, _ = ran("restart", "--help", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("usage: steer restart"))
        self.assertIn("unrecognized arguments: --json", ran("activity", "off", "--", "--json")[2])

    def test_a_command_is_named_whole_wherever_the_option_stands(self):
        answer = json.loads(ran("pace", "--json", "stop", "--percent", "60", "--source", "owner")[1])
        self.assertEqual((answer["done"], answer["command"]), (True, "pace stop"))

    def test_the_next_step_of_a_refusal_helps(self):
        old = self.root / "old"
        (old / ".steer-it").mkdir(parents=True)
        (old / resolver.OLD_FILE).parent.mkdir(exist_ok=True)
        (old / resolver.OLD_FILE).write_text("")
        for words, why, helps in (
            (("start", "plum"), "not-possible", "steer workspace init FOLDER"),
            (("pace",), "not-possible", "only a person"),
            (("up", "missing.toml"), "not-possible", "steer up FILE"),
            (("mail", "read"), "not-possible", "steer start NAME"),
            (("stop", "plum"), "not-possible", "steer needs --json"),
        ):
            with self.subTest(words):
                answer = answered(*words, person=True)
                self.assertEqual((answer["refused"], answer["next"]), (why, helps), answer)
        os.chdir(old)
        self.assertEqual(answered("start", "plum")["next"], f"steer workspace init {old}")
        os.chdir(self.root / "work")
        self.workspace()
        for words, helps in (
            (("start", "plum", "--autocompact", "5"), "steer start --help"), (("restart", "plum", "--autocompact", "5"), "steer restart --help"),
            (("start", "plum", "--role", "a b"), "steer start --help"), (("start", "plum", "--role", "x", "--agent", "y"), "steer start NAME --role ROLE"),
            (("start", "plum", "--effort", "bad"), "steer start --help"), (("start", "plum", "--sandbox", "read-only"), "steer start --help"),
            (("pace", "stop", "--percent", "0", "--source", "owner"), "steer pace stop --help"),
        ):
            with self.subTest(words), mock.patch.object(claude, "_named", return_value=[]):
                answer = answered(*words, person=True)
                self.assertEqual((answer["refused"], answer["next"]), ("wrong-use", helps), answer)

    def test_the_text_without_the_option_is_the_text_in_the_answer(self):
        for words in (("activity", "on"), ("activity", "off"), ("move", "plum"), ("set-aside", "plum"), ("pace",), ("status",), ("stop", "plum"), ("ready", "x"), ("mail", "read"), ("restart", "plum", "--hard"), ("start", "plum")):
            with self.subTest(words):
                code, out, err = ran(*words)
                answer = answered(*words)
                self.assertEqual((answer["exit"], answer["said"], answer["errors"]), (code, out.splitlines(), err.splitlines()))

    def test_only_a_person_is_the_reason_with_and_without_a_terminal_of_an_agent(self):
        self.workspace()
        os.environ["CLAUDECODE"] = "1"
        self.patched(mock.patch.object(caller, "_above", return_value=[os.getpid(), caller.FIRST]))
        self.patched(mock.patch.object(herdr, "inside", return_value=False))
        for words in (("activity", "all"), ("move", "plum"), ("set-aside", "plum"), ("goal", "start", "--file", "x"), ("start", "plum", "--tool", "codex", "--full-access"), ("attach", "plum", "--tool", "codex", "--full-access")):
            for person in (False, True):
                with self.subTest(words, person=person):
                    code, _, err = ran(*words, person=person)
                    answer = answered(*words, person=person)
                    self.assertEqual((answer["refused"], answer["next"]), ("only-a-person", "only a person"))
                    self.assertEqual((answer["exit"], answer["errors"]), (code, err.splitlines()))

    def test_a_command_that_opens_in_the_window_refuses_and_changes_nothing(self):
        self.workspace()
        before = self.state()
        self.patched(mock.patch.object(herdr, "inside", return_value=False))
        begins, replaced = self.patched(mock.patch.object(control, "_start_one")), self.patched(mock.patch.object(os, "execvpe"))
        for words, helps in (
            (("attach", "plum"), "steer cockpit open plum"), (("attach", "fig", "--tool", "copilot"), "only a person"), (("move", "plum", "--setting", "always"), "only a person"),
            (("start", "--tool", "codex"), "only a person"), (("start", "fig", "--tool", "copilot"), "only a person"),
        ):
            with self.subTest(words):
                answer = answered(*words, person=True)
                self.assertEqual((answer["refused"], answer["next"]), ("opens-in-this-window", helps))
        with mock.patch.object(control.engine, "leave_hosted", return_value=True):
            self.assertEqual(answered("start", "plum")["refused"], "opens-in-this-window")
        begins.assert_not_called()
        replaced.assert_not_called()
        self.assertEqual({name: text for name, text in self.state().items() if "move" in name}, {name: text for name, text in before.items() if "move" in name})
        self.assertEqual(move.setting(), move.ASK)

    def test_a_goal_question_refuses_before_the_file_is_read(self):
        self.workspace()
        answer = answered("goal", "start", "--file", "missing.toml", person=True)
        self.assertEqual((answer["refused"], answer["next"], answer["said"]), ("asks-a-question", "only a person", []))

    def test_the_brief_that_comes_first_is_the_next_command(self):
        for named, helps in (("tree-1", "steer brief tree-1"), (f"RECORD{start_steps.WHICH}", "steer brief RECORD")):
            with self.subTest(named), mock.patch.object(start_steps, "refusal", return_value=f"steer start refuses: why{start_steps.FIRST}steer brief {named}"):
                self.assertEqual(answered("start", "plum")["next"], helps)


class Started(Alone):
    def setUp(self):
        super().setUp()
        self.workspace()
        self.inside = self.patched(mock.patch.object(herdr, "inside", return_value=False))

    def test_a_start_names_the_session_and_its_id(self):
        for inside in (False, True):
            self.inside.return_value = inside
            with (
                self.subTest(inside=inside), mock.patch.object(claude, "_named", side_effect=[[], [{"sessionId": IDENTITY}]]), mock.patch.object(claude, "run_tool"),
                mock.patch.object(claude, "pid", return_value=None), mock.patch.object(herdr, "open_tab") as tab,
            ):
                answer = answered("start", "plum")
                self.assertEqual((answer["done"], answer["name"], answer["id"], answer["refused"], answer["next"]), (True, "plum", IDENTITY, None, None))
                self.assertEqual(tab.called, inside)

    def test_a_tool_that_opens_in_its_own_tab_has_no_id_yet(self):
        self.inside.return_value = True
        with mock.patch.object(herdr, "open_tab") as tab, mock.patch.object(copilot, "check"):
            answer = answered("start", "fig", "--tool", "copilot")
        tab.assert_called_once()
        self.assertEqual((answer["done"], answer["name"], answer["id"]), (True, "fig", None))

    def test_a_name_that_is_taken_starts_nothing(self):
        with mock.patch.object(claude, "_named", return_value=[{"sessionId": IDENTITY}]), mock.patch.object(claude, "pid", return_value=None), mock.patch.object(claude, "run_tool") as tool:
            answer = answered("start", "plum")
        tool.assert_not_called()
        self.assertEqual((answer["refused"], answer["next"], answer["name"], answer["id"]), ("not-possible", "steer needs --json", None, None))

    def test_a_start_that_nobody_sees_afterwards_is_unsure(self):
        with mock.patch.object(claude, "_named", return_value=[]), mock.patch.object(claude, "run_tool"), mock.patch.object(claude, "pid", return_value=None), mock.patch.object(claude, "LISTED_WITHIN", 0):
            answer = answered("start", "plum")
        self.assertEqual((answer["refused"], answer["next"]), ("unsure", "steer needs --json"))

    def test_a_session_that_ended_and_did_not_come_back_is_unsure(self):
        offer, copy = move.Offer(IDENTITY, "plum"), {"sessionId": "copy", "name": "plum", "pid": 7, "id": "short"}
        with mock.patch.object(move, "run_tool"), mock.patch.object(move, "OPENS_WITHIN", 0), mock.patch.object(restart, "SEEN_WITHIN", 0):
            for name, listed, is_copy, work in (
                ("not back", [], False, lambda: move._go_on(offer, set())), ("a copy", [copy], True, lambda: move._go_on(offer, set())),
                ("not back in its tab", [], False, lambda: restart._seen_there("plum", lambda: False, "")),
            ):
                with self.subTest(name=name), mock.patch.object(claude, "_entries", return_value=listed), mock.patch.object(move, "_is_copy", return_value=is_copy):
                    answer = refused_by(work)
                    self.assertEqual((answer["refused"], answer["next"]), ("unsure", "steer needs --json"), answer)
        with mock.patch.object(restart.own_tab, "hand_over", return_value=""), mock.patch.object(restart, "_seen_there", side_effect=SourceError("late")), mock.patch.object(restart, "_copy_in", return_value="copy"):
            answer = refused_by(lambda: restart._start_in_tab(None, "plum", IDENTITY, "", [], None, ""))
        self.assertEqual((answer["refused"], answer["next"]), ("unsure", "steer needs --json"), answer)


class Restarted(Restarting):
    def test_a_person_gets_no_question_and_nothing_ends(self):
        window = self.session()
        self.turn(window)
        answer = answered("restart", self.name, person=True)
        self.assertEqual((answer["refused"], answer["next"], answer["id"]), ("asks-a-question", "only a person", None))
        self.assertIsNone(window.poll())
        self.assertEqual((self.calls(), self.notes()), ([], []))

    def test_an_old_note_stays_when_the_question_is_refused(self):
        window = self.session()
        self.turn(window)
        note = state_folder() / restart.FOLDER / f"{IDENTITY}.json"
        note.parent.mkdir(parents=True, exist_ok=True)
        seen._replace(note, half_way.note(IDENTITY, self.name, str(self.root), [window.pid, "1"]))
        answer = answered("restart", self.name, person=True)
        self.assertEqual((answer["refused"], self.notes()), ("asks-a-question", [note]))
        self.assertEqual((self.run_it("n")[0], self.notes()), (0, []))
        self.assertIsNone(window.poll())

    def test_a_restart_by_an_agent_names_the_session_and_its_id(self):
        self.by_agent()
        self.patched(herdr, "notify")
        self.in_an_empty_herdr_tab()
        window = self.session("--permission-mode=default")
        self.turn(window)
        answer = answered("restart", self.name)
        self.assertEqual((answer["done"], answer["name"], answer["id"], answer["errors"]), (True, self.name, IDENTITY, []))
        self.assertEqual(self.calls()[0][1:4], ["--bg", "--resume", IDENTITY])

    def test_a_session_that_is_not_ready_names_the_command_that_it_runs(self):
        self.by_agent()
        self.in_an_empty_herdr_tab()
        self.ready.return_value = False
        window = self.session("--permission-mode=default")
        self.turn(window)
        answer = answered("restart", self.name)
        self.assertEqual(answer["refused"], "not-ready")
        self.assertRegex(answer["next"], r"^steer ready \S+$")
        self.assertIn(answer["next"], answer["errors"][0])
        self.assertIsNone(window.poll())


class Done(Alone):
    def test_a_success_of_the_commands_that_read_or_end(self):
        self.workspace()
        os.environ["BASICLY_USAGE_SNAPSHOT_DIR"] = str(self.root / "state")
        now = int(time.time())
        windows = {"five_hour": test_pace.window(41.0, now + 3600, now - 60)}
        (self.root / "state" / "line.json").write_text(json.dumps({"format": "basicly.usage-snapshot", "version": 1, "writer": "line", "windows": windows}))
        (self.root / "work" / "up.toml").write_text('[[session]]\nname = "plum"\n')
        code = ready.ask("plum", IDENTITY, (7, 7))
        with (
            mock.patch.object(control, "_stop"), mock.patch.object(control, "start", return_value=0), mock.patch.object(control, "reap"),
            mock.patch.object(claude, "names", side_effect=[{"plum"}, set()]), mock.patch.object(ready.caller, "find", return_value=caller.Caller(process=(7, 7))),
        ):
            for words, said in ((("up", "up.toml"), "plum runs already."), (("up", "up.toml"), ""), (("ready", code), "End your turn now"), (("pace",), "41"), (("pace", "stop", "--percent", "60", "--source", "owner"), "60"), (("activity", "off"), "activity off"), (("stop", "plum"), "")):
                with self.subTest(words):
                    answer = answered(*words, person=True)
                    self.assertEqual((answer["done"], answer["refused"], answer["next"], answer["errors"]), (True, None, None, []), answer)
                    self.assertIn(said, " ".join(answer["said"]))

    def test_an_entry_that_opens_in_the_window_refuses_before_another_one_starts(self):
        self.workspace()
        (self.root / "work" / "up.toml").write_text('[[session]]\nname = "plum"\n[[session]]\nname = "fig"\nhere = true\n')
        with mock.patch.object(control, "start") as begins, mock.patch.object(control, "reap") as reaps, mock.patch.object(claude, "names", return_value=set()):
            answer = answered("up", "up.toml", person=True)
        begins.assert_not_called()
        reaps.assert_not_called()
        self.assertEqual((answer["refused"], answer["said"]), ("opens-in-this-window", []))


class Mail(test_mail.Boxes):
    def answer(self, name: str, *words: str) -> dict:
        with mock.patch.object(mail_command, "me", return_value=(name, 1)), mock.patch.object(mail_command, "RULES", self.rules):
            return answered("mail", *words)

    def test_a_question_goes_there_and_each_step_answers(self):
        for name in ("O1", "W1"):
            test_mail.entries.give_up(test_mail.entries.add(name, tool="claude", folder="/work"))
        steps = (
            ("O1", ("send", "W1", "--question", "which tree")), ("W1", ("read",)), ("W1", ("answer", "1-O1", "plum")), ("O1", ("read",)), ("O1", ("sent",)),
            ("O1", ("send", "W1", "--order", "tree-1", "plant it")), ("W1", ("read",)), ("W1", ("accept", "2-O1")), ("W1", ("done", "2-O1", "planted")),
            ("O1", ("send", "W1", "--order", "tree-2", "cut it")), ("W1", ("read",)), ("W1", ("decline", "3-O1", "no saw")), ("O1", ("send", "W1", "late")), ("O1", ("withdraw", "4-O1")),
        )
        for name, words in steps:
            with self.subTest(words):
                answer = self.answer(name, *words)
                self.assertEqual((answer["done"], answer["command"], answer["refused"]), (True, f"mail {words[0]}", None), answer)
                self.assertTrue(answer["said"])
        answer = self.answer("W1", "answer", "9-O1", "plum")
        self.assertEqual((answer["exit"], answer["refused"]), (1, "not-possible"))

    def test_a_message_whose_answer_is_not_printed_comes_again(self):
        self.enterContext(mock.patch.object(mail_command, "me", return_value=("W1", 1)))
        self.enterContext(mock.patch.object(mail_command, "RULES", self.rules))
        for kind in (test_mail.mail.NOTE, test_mail.mail.QUESTION):
            for ends in (closed_output, ended_program):
                with self.subTest(kind=kind, ends=ends.__name__):
                    text = f"{kind} {ends.__name__}"
                    key = self.send("O1", "W1", kind, text)
                    with ends() as (out, error), self.assertRaises(error), mock.patch.object(sys, "argv", ["steer", "mail", "read", "--json"]), contextlib.redirect_stdout(out):
                        cli.main()
                    self.assertEqual(self.state(key), ("delivered", "not known if read"))
                    self.assertIn(text, "\n".join(answered("mail", "read")["said"]))
                    self.assertEqual(self.state(key), ("read", ""))
        self.assertNotIn(f"{test_mail.mail.NOTE} ", "\n".join(answered("mail", "read")["said"]))

    def test_a_mark_that_fails_after_the_answer_leaves_the_message_open(self):
        self.enterContext(mock.patch.object(mail_command, "me", return_value=("W1", 1)))
        self.enterContext(mock.patch.object(mail_command, "RULES", self.rules))
        self.send("O1", "W1", test_mail.mail.NOTE, "plum")
        with mock.patch.object(test_mail.mail, "tell", side_effect=OSError(28, "No space left on device")):
            code, out, err = ran("mail", "read", "--json")
        self.assertEqual((code, json.loads(out)["exit"], out.count("\n")), (0, 0, 1))
        self.assertIn("No space left on device", err)
        self.assertNotIn("Traceback", err)
        self.assertIn("plum", "\n".join(answered("mail", "read")["said"]))


class Given(unittest.TestCase):
    def test_the_exit_code_and_both_texts_are_kept(self):
        for code in (0, 1, 3, 4):
            with self.subTest(code):

                def work():
                    print("one\ntwo")
                    print("three", file=sys.stderr)
                    return code

                answer = given(work)
                self.assertEqual((answer["exit"], answer["done"], answer["said"], answer["errors"]), (code, code == 0, ["one", "two"], ["three"]))
                self.assertEqual((answer["refused"], answer["next"]), (None, None) if code == 0 else ("not-possible", "steer pace --help"))

    def test_the_first_refusal_is_the_reason(self):
        answer = given(lambda: json_answer.tell(OnlyPerson("one")) and json_answer.tell(SourceError("two"), more=" more", before="and "))
        self.assertEqual((answer["refused"], answer["errors"]), ("only-a-person", ["steer: one", "steer: and two more"]))

    def test_an_error_that_is_not_a_refusal_gives_an_answer_too(self):
        def crash():
            print("began")
            raise RuntimeError("broken")

        answer = given(crash)
        self.assertEqual((answer["exit"], answer["refused"], answer["said"], answer["errors"][-1]), (1, "unsure", ["began"], "RuntimeError: broken"))
        for end, code, errors in ((None, 0, []), (7, 7, []), ("words", 1, ["words"])):
            with self.subTest(end):
                answer = given(lambda: sys.exit(end))
                self.assertEqual((answer["exit"], answer["errors"]), (code, errors))

    def test_an_order_that_may_have_arrived_is_unsure_and_one_that_did_not_is_not_possible(self):
        for state, code, why in ((delivery.NOT_SENT, 3, "not-possible"), ("typed", 4, "unsure")):
            result = mock.Mock(state=state, reason="the pane changed")
            with self.subTest(state), mock.patch.object(send, "register"):
                answer = given(lambda: send._deliver("plum", "tree-1", "text", lambda to, text: result))
                self.assertEqual((answer["exit"], answer["refused"]), (code, why))
                self.assertIn("the pane changed", answer["errors"][0])

    def test_nothing_of_one_answer_stays_for_the_next_command(self):
        given(lambda: 0)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            json_answer.no_question()
            json_answer.opens_here()
            json_answer.found("plum", "x")
            self.assertEqual(json_answer.tell(SourceError("words")), 1)
        self.assertEqual(err.getvalue(), "steer: words\n")

    def test_threads_programs_and_a_program_that_stays_do_not_disturb_the_answer(self):
        code = textwrap.dedent("""
            import os, subprocess, sys, threading
            from steer_it import json_answer
            held = threading.Event()
            threading.Thread(target=held.wait, daemon=True).start()
            before = os.getpid()
            def work():
                subprocess.run(["/bin/sh", "-c", "echo out; echo err >&2"])
                stays = subprocess.Popen(["/bin/sleep", "20"])
                print(stays.pid, os.getpid() == before)
                return 5
            code = json_answer.give("pace", work)
            print("after", flush=True)
            sys.exit(code)
        """)
        began = time.monotonic()
        done = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=15, env={**os.environ, "PYTHONPATH": str(Path(json_answer.__file__).parents[1])})
        answer, after = done.stdout.splitlines()
        answer = json.loads(answer)
        stays, same = answer["said"][1].split()
        os.kill(int(stays), 15)
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual((done.returncode, done.stderr, after, same), (5, "", "after", "True"))
        self.assertEqual((answer["exit"], answer["said"][0], answer["errors"]), (5, "out", ["err"]))


if __name__ == "__main__":
    unittest.main()
