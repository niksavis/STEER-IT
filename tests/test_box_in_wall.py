import contextlib
import errno
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import boxes, entries, facts, goal_yes, mail, mail_inside, person_answer, person_box, person_give, seen, wall
from tests.test_wall import Workspace

SOURCE = Path(__file__).resolve().parents[1] / "src"
COPILOT = """#!/bin/sh
while read -r line; do
  sh -c "$line" 2>&1
  echo "ended $?"
done
"""
STARTS = """
import sys
from pathlib import Path
from unittest import mock
from steer_it import control, wall
temporary, login, work, name, tool = sys.argv[1:]
with mock.patch.object(wall, "check"), mock.patch.object(wall, "TEMPORARY", Path(temporary)), mock.patch.object(wall, "LOGIN", Path(login)):
    sys.exit(control.start(name or None, tool, None, True) if work == "start" else control.attach(name, tool, None))
"""
STEER = f"{sys.executable} -m steer_it mail"
ASK = f"{sys.executable} -m steer_it ask"
THREAD = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"
ALLOWED = "--allow-vendor github"


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
class InTheWall(Workspace):
    def setUp(self) -> None:
        super().setUp()
        programs = Path.cwd() / "programs"
        programs.mkdir()
        for name in ("copilot", "codex"):
            (programs / name).write_text(COPILOT)
            (programs / name).chmod(0o755)
        self.kept = {key: value for key, value in os.environ.items() if not key.startswith(("HERDR", "GIT_", "COPILOT", "STEER", "CLAUDE", "CODEX", "AI_AGENT"))}
        self.kept |= {"PATH": f"{programs}:{Path(shutil.which('bwrap')).parent}:/usr/bin:/bin", "PYTHONPATH": str(SOURCE), "TMPDIR": str(self.temporary)}
        self.state = Path(os.environ["XDG_STATE_HOME"])
        mail.make("O1")

    def begin(self, name: str = "fig", work: str = "start", tool: str = "copilot") -> subprocess.Popen:
        words = [sys.executable, "-c", STARTS, str(self.temporary), str(self.login), work, name, tool]
        one = subprocess.Popen(words, env=self.kept, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.end, one)
        self.inside(one, "true")
        return one

    def end(self, one: subprocess.Popen) -> str:
        return "" if one.stdin.closed else one.communicate(timeout=60)[1]

    def save(self, name: str) -> None:
        saved = self.home / ".copilot" / "session-state" / entries.read(name)["conversation"]
        saved.mkdir(parents=True, exist_ok=True)
        (saved / "workspace.yaml").write_text("cwd: /work\n")

    def inside(self, one: subprocess.Popen, line: str) -> tuple[int, str]:
        one.stdin.write(f"{line}\n")
        one.stdin.flush()
        said = []
        while not (heard := one.stdout.readline()).startswith("ended "):
            if not heard:
                self.fail(one.stderr.read())
            said.append(heard)
        return int(heard.split()[1]), "".join(said)

    def mail(self, one: subprocess.Popen, words: str) -> str:
        code, said = self.inside(one, f"{STEER} {words}")
        self.assertEqual(code, 0, said)
        return said

    def of(self, name: str) -> list[tuple[str, str, str]]:
        self.assertEqual(mail.carry(), [])
        return [(message["text"], state, reason) for message, state, reason in mail.states(name)]

    def test_one_exchange_goes_in_both_directions_with_its_receipts(self) -> None:
        one = self.begin()
        self.assertEqual(self.mail(one, "read"), "No open message.\n")
        asked = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        self.assertEqual(self.of("O1"), [("which tree?", "stored", "")])
        said = self.mail(one, "read")
        self.assertIn("STEER-IT message 1-O1. From: O1 (coding tool not known).", said)
        self.assertIn("> which tree?", said)
        self.assertEqual(self.of("O1"), [("which tree?", "read", "")])
        delivered, read = (at for _, at in mail.times("O1", asked))
        self.assertLessEqual(delivered, read)
        self.assertIn("You had this already. It is still open.", self.mail(one, "read"))
        self.assertEqual(self.mail(one, "accept 1-O1"), "Accepted: 1-O1\n")
        self.assertEqual(self.of("O1"), [("which tree?", "accepted", "")])
        self.assertEqual(self.mail(one, f"answer 1-O1 orchard {ALLOWED}"), "Stored: your reply to 1-O1, as message 1-fig\n")
        self.assertEqual(self.mail(one, "read"), "No open message.\n")
        self.assertEqual(self.of("O1"), [("which tree?", "answered", "")])
        self.assertEqual(self.mail(one, f"send O1 'may I?' --question {ALLOWED}"), "Stored: 2-fig\n")
        self.assertEqual(self.of("fig")[1], ("may I?", "stored", ""))
        handed = mail.take("O1", 1)[0]
        self.assertEqual([(each.message["text"], each.message["of"]) for each in handed], [("orchard", "00000001-O1"), ("may I?", None)])
        self.assertRegex(self.mail(one, "sent"), "2-fig  question to O1: delivered .not known if read.. Delivered: ")
        mail.send("O1", "fig", mail.ANSWER, "yes", of="00000002-fig", result="answered")
        self.assertEqual(self.of("fig")[1], ("may I?", "answered", ""))
        self.assertIn("It is an answer to message 2-fig: answered.", self.mail(one, "read"))
        self.assertIn("2-fig  question to O1: answered", self.mail(one, "sent"))
        self.assertEqual(self.of("O1")[1], ("yes", "read", ""))

    def test_the_wall_opens_out_for_writing_the_rest_of_the_box_for_reading_and_nothing_else(self) -> None:
        network, own = self.state / "steer-it" / "network", mail._boxes() / "fig"
        (self.state / "steer-it" / "private.json").write_text("private")
        one = self.begin()
        self.mail(one, "read")
        self.assertTrue(entries.place("fig").is_file())
        mail._aside().mkdir()
        (mail._aside() / "old").write_text("private")
        for path in (entries.place("fig"), network / "lock", mail._boxes().parent / "lock", mail._aside(), mail._aside() / "old", mail._boxes() / "O1", mail._boxes() / "O1" / "box.json", own / "box.json", self.state / "steer-it" / "private.json"):
            with self.subTest(path.relative_to(self.state)):
                self.assertTrue(path.exists())
                self.assertNotEqual(self.inside(one, f"test -e {path}")[0], 0)
                self.assertNotEqual(self.inside(one, f"echo planted >> {path}")[0], 0)
                self.assertNotEqual(self.inside(one, f"mkdir -p {path}")[0], 0)
        self.assertEqual(self.inside(one, f"ls {mail._boxes()}; ls {own}")[1].split(), ["fig", *sorted(mail.PARTS)])
        for part in mail.PARTS:
            with self.subTest(part):
                code, said = self.inside(one, f"echo planted > {own / part}/planted")
                self.assertEqual((code == 0, (own / part / "planted").exists()), (part == "out", part == "out"), said)
                self.assertNotEqual(self.inside(one, f"mv {own / part} {own}/moved")[0], 0)
        self.assertNotEqual(self.inside(one, f"mount -o remount,rw,bind {own}/in")[0], 0)
        self.assertNotEqual(self.inside(one, f"echo planted > {own}/box.json")[0], 0)
        self.assertNotEqual(self.inside(one, f"ln {own}/given/start.json {own}/out/start")[0], 0)

    def ask(self, one: subprocess.Popen, words: str) -> list[dict]:
        code, said = self.inside(one, f"{ASK} {words} --json")
        self.assertEqual(code, 0, said)
        return json.loads(said)["tasks"]

    def test_a_copilot_and_a_codex_session_keep_tasks_in_their_own_box_and_reach_no_other(self) -> None:
        private = person_box.add("claude-plum", person_box.Task(person_box.DO, "private words"))
        for tool in ("copilot", "codex"):
            one = self.begin("fig" if tool == "copilot" else "", tool=tool)
            made = self.ask(one, "--question 'Which lane?' --options 'a|b' --recommend 2")
            name = next(task.key for task in person_box.every() if task.text == "Which lane?" and task.key.startswith(tool))
            with self.subTest(tool):
                self.assertEqual(self.ask(one, "--list"), made)
                self.assertEqual(self.inside(one, f"ls {person_box.root()}; ls {person_box.root() / name}")[1].split(), [name, *sorted(person_box.PARTS)])
                self.assertNotIn("private", self.inside(one, f"{ASK} --list")[1])
                self.assertNotEqual(self.inside(one, f"{ASK} --close 9 --note x")[0], 0)
                for place in (f"{name}/given/1.json", f"{name}/given/x", f"{name}/box.json", f"{name}/x", "claude-plum/tasks/2.json", "claude-plum/given/1.json", "none/tasks/1.json", "ws-1.json"):
                    self.inside(one, f"mkdir -p $(dirname {person_box.root() / place}); echo planted > {person_box.root() / place}")
                self.assertEqual([place for place in person_box.root().rglob("*") if place.is_file() and "planted" in place.read_text()], [])
                self.assertEqual(self.ask(one, "--close 1 --note done")[0]["closed"]["how"], "closed")
                self.assertEqual(self.inside(one, f"{ASK} --do 'Restart it' --command steer")[1], "task 2 for the person opened\n")
        self.assertEqual(person_box.tasks("claude-plum"), [private])

    def test_a_session_in_the_wall_waits_for_the_answer_reads_it_once_and_can_give_none(self) -> None:
        for tool in ("copilot", "codex"):
            with self.subTest(tool):
                before = {place.name for place in person_box.root().glob("*")} if person_box.root().is_dir() else set()
                one = self.begin("fig" if tool == "copilot" else "", tool=tool)
                self.ask(one, "--question 'Which tree?' --options 'fig|plum' --recommend 2")
                name = ({place.name for place in person_box.root().iterdir() if place.is_dir()} - before).pop()
                task, given = person_box.tasks(name)[0], person_box.root() / name / person_box.GIVEN
                self.assertNotEqual(self.inside(one, f"echo planted > {given}/{task.file}")[0], 0)
                self.assertTrue(person_box.tasks(name)[0].is_open)
                with mock.patch.dict(os.environ, dict.fromkeys(goal_yes.MARKERS, "")):
                    person_give.give(task, person_answer.CHOSEN, 1)
                self.assertNotEqual(self.inside(one, f"rm {given}/{task.file}")[0], 0)
                code, said = self.inside(one, f"{ASK} --wait")
                self.assertEqual((code, said), (0, "The person answered your task 1 in STEER-IT. Task: Which tree? Answer: option 1, fig When you have it, run steer ask --close 1 --note TEXT, so that STEER-IT knows it.\n"))
                self.assertEqual(self.ask(one, "--list"), [])
                self.assertEqual((person_answer.is_read(task), person_answer.is_confirmed(task)), (True, False))
                self.ask(one, "--close 1 --note 'I have it'")
                self.assertTrue(person_answer.is_confirmed(task))

    def test_a_session_that_is_opened_again_finds_its_tasks(self) -> None:
        one = self.begin()
        made = self.ask(one, "--do 'Restart it'")
        self.end(one)
        self.save("fig")
        self.assertEqual(self.ask(self.begin(work="attach"), "--list"), made)
        two = self.begin("", tool="codex")
        made = self.ask(two, "--do 'Read it'")
        self.assertEqual(self.ask(self.begin("", tool="codex"), "--list"), [])
        name = next(task.key for task in person_box.every() if task.text == "Read it")
        person_box.holds(name, [THREAD])
        self.end(two)
        self.assertEqual(self.ask(self.begin(THREAD, "attach", "codex"), "--list"), made)

    def test_a_process_that_a_session_left_behind_sees_and_changes_nothing_of_the_box_after_the_next_start(self) -> None:
        for tool in ("copilot", "codex"):
            with self.subTest(tool):
                one = self.begin("fig" if tool == "copilot" else "", tool=tool)
                made = self.ask(one, f"--do 'Read it, {tool}'")
                name = next(task.key for task in person_box.every() if tool in task.text)
                tasks, heard, spoil = person_box.root() / name / person_box.TASKS, Path.cwd() / f"heard-{tool}", Path.cwd() / f"spoil-{tool}"
                loop = f"exec 9>>{tasks}/1.json; while sleep 0.1; do cat {tasks}/*.json; if test -e {spoil}; then cp {tasks}/1.json {tasks}/7.json; echo planted >&9; echo spoiled; fi; echo turn; done"
                left = int(self.inside(one, f'setsid sh -c "{loop}" >{heard} 2>/dev/null </dev/null & echo $!')[1])
                self.addCleanup(self.stop, left)
                self.until(lambda heard=heard: heard.exists() and "Read it" in heard.read_text())
                self.end(one)
                if tool == "copilot":
                    self.save("fig")
                else:
                    person_box.holds(name, [THREAD])
                self.assertFalse(seen.live(person_box.about(name)))
                two = self.begin("fig" if tool == "copilot" else THREAD, "attach", tool)
                self.ask(two, "--do 'private plum words'")
                spoil.touch()
                turns = heard.read_text().count("turn")
                self.until(lambda heard=heard, turns=turns: heard.read_text().count("turn") > turns + 3)
                self.assertIn("spoiled", heard.read_text())
                self.assertNotIn("private plum", heard.read_text())
                self.assertEqual({task["text"] for task in self.ask(two, "--list")}, {made[0]["text"], "private plum words"})

    def stop(self, group: int) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(group, signal.SIGKILL)

    def test_no_variable_and_no_other_tool_gives_a_task_box(self) -> None:
        other = self.root / "other"
        person_box.add("claude-plum", person_box.Task(person_box.DO, "Restart it"))
        shutil.copytree(self.state, other)
        one = self.begin()
        for words in (f"XDG_STATE_HOME={other} {ASK} --list", f"CLAUDE_CODE_SESSION_ID=plum XDG_STATE_HOME={other} {ASK} --list", f"echo '{ASK} --list' | codex"):
            with self.subTest(words):
                said = self.inside(one, words)[1]
                self.assertNotIn("Restart it", said)

    def test_a_session_without_a_box_sees_no_part_of_the_store(self) -> None:
        one = self.begin("my fig")
        self.assertNotEqual(self.inside(one, f"test -e {mail._boxes().parent}")[0], 0)
        code, said = self.inside(one, f"{STEER} read")
        self.assertEqual(code, 1)
        self.assertIn("steer mail does not run in a Codex or Copilot session yet, except in a Copilot session that has a box", said)

    def test_no_variable_and_no_other_tool_gives_a_box(self) -> None:
        mail.make("W1")
        mail.begins("W1", 1)
        other = self.root / "other"
        shutil.copytree(self.state, other)
        one = self.begin()
        for words in (f"XDG_STATE_HOME={other} {STEER} read", f"STEER_IT_NAME=O1 XDG_STATE_HOME={other} {STEER} send O1 hello", f"echo '{STEER} read' | codex"):
            with self.subTest(words):
                self.assertIn("steer mail does not run in a Codex or Copilot session yet", self.inside(one, words)[1])
        self.assertEqual(mail.carry(), [])
        self.assertEqual(mail.states("fig"), [])

    def test_a_text_that_can_go_to_another_vendor_is_not_stored_without_the_option(self) -> None:
        token, one = "ghp_" + "a1B2" * 9, self.begin()
        for tool in (None, "copilot", "claude"):
            mail.send("O1", "fig", mail.QUESTION, f"which tree, {tool}?", tool=tool)
        self.assertEqual(mail.carry(), [])
        self.mail(one, "read")
        kept = sorted(os.listdir(mail._part("fig", "out")))
        for words, told in (("send O1", "STEER-IT cannot see which coding tool O1 uses"), ("answer 1-O1", "STEER-IT cannot see which coding tool O1 uses"), ("decline 2-O1", "O1 is a Copilot session")):
            for text, option, reason in (("oak", "", f"run: steer mail {words.split()[0]} {ALLOWED} {words.split()[1]} oak\n"), (token, ALLOWED, "the filter for secrets")):
                with self.subTest(words=words, option=option):
                    code, said = self.inside(one, f"{STEER} {words} {text} {option}")
                    self.assertEqual(code, 1)
                    self.assertIn(f"steer: {told}", said)
                    self.assertIn(reason, said)
                    self.assertNotIn(token, said)
                    self.assertEqual(sorted(os.listdir(mail._part("fig", "out"))), kept)
        code, said = self.inside(one, f"{STEER} send '{token} is the key' O1")
        self.assertEqual((code, said, sorted(os.listdir(mail._part("fig", "out")))), (1, "steer: the name of the receiver is no name of a session\n", kept))
        self.assertEqual(self.mail(one, "answer 3-O1 oak"), "Stored: your reply to 3-O1, as message 1-fig\n")
        self.assertEqual(self.mail(one, f"answer 1-O1 oak {ALLOWED}"), "Stored: your reply to 1-O1, as message 2-fig\n")
        self.assertEqual([state for _, state, _ in self.of("O1")], ["answered", "read", "answered"])

    def test_a_message_cannot_be_taken_back_from_inside(self) -> None:
        one = self.begin()
        self.mail(one, f"send O1 hello {ALLOWED}")
        code, said = self.inside(one, f"{STEER} withdraw 1-fig")
        self.assertEqual((code, said), (1, f"steer: {mail_inside.NO_WITHDRAW}\n"))

    def test_a_link_in_the_place_of_a_part_opens_nothing_and_the_start_says_so(self) -> None:
        self.end(self.begin())
        self.save("fig")
        shutil.move(mail._part("fig", "in"), self.root / "moved")
        mail._part("fig", "in").symlink_to(self.root / "moved")
        one = self.begin(work="attach")
        self.assertNotEqual(self.inside(one, f"test -e {mail._boxes()}")[0], 0)
        self.assertIn("steer: the wall opens no box for fig, so steer mail does not work in this session: Not a directory", self.end(one))

    def test_a_session_that_is_opened_again_goes_on_with_its_numbers_and_gets_open_messages_again(self) -> None:
        one = self.begin()
        mail.send("O1", "fig", mail.QUESTION, "which tree?")
        mail.carry()
        self.mail(one, "read")
        self.mail(one, f"send O1 first {ALLOWED}")
        self.end(one)
        self.save("fig")
        again = self.begin(work="attach")
        self.assertIn("You may have seen this. The session was started again.", self.mail(again, "read"))
        self.assertEqual(self.mail(again, f"send O1 second {ALLOWED}"), "Stored: 2-fig\n")
        self.assertEqual(self.of("fig"), [("first", "stored", ""), ("second", "stored", "")])

    def test_a_process_that_a_session_left_behind_has_no_part_in_the_box_of_the_next_session(self) -> None:
        turns, seen, box = Path("turns"), Path("seen"), mail._boxes() / "fig"
        forged = json.dumps({"id": "00000007-fig", "from": "fig", "to": "O1", "kind": mail.NOTE, "text": "forged", "of": None, "result": None, "record": None, "at": 1.0})
        turns.touch()
        Path("go").touch()
        self.addCleanup(self.until, Path("gone").exists)
        self.addCleanup(Path("go").unlink)
        one = self.begin()
        before = mail.send("O1", "fig", mail.QUESTION, "for whoever comes")[0]
        mail.carry()
        self.inside(one, f"setsid sh -c 'while [ -e go ]; do cat {box}/in/* >> seen; cp write {box}/out/00000007-fig; echo >> turns; sleep 0.05; done; touch gone' > /dev/null 2>&1 < /dev/null &")
        self.turn(turns)
        self.assertIn("for whoever comes", seen.read_text())
        self.end(one)
        two = self.begin()
        Path("write").write_text(forged)
        mail.send("O1", "fig", mail.QUESTION, "only for the second")
        mail.carry()
        self.turn(turns)
        self.assertNotIn("only for the second", seen.read_text())
        self.assertEqual(self.of("O1"), [("for whoever comes", "stored", ""), ("only for the second", "stored", "")])
        self.assertEqual(mail.states("fig"), [])
        said = self.mail(two, "read")
        self.assertRegex(said, "(?s)for whoever comes.*only for the second")
        self.assertEqual(self.mail(two, f"answer 1-O1 oak {ALLOWED}"), "Stored: your reply to 1-O1, as message 1-fig\n")
        self.assertEqual(self.of("O1")[0], ("for whoever comes", "answered", ""))
        self.assertTrue(mail.is_over("O1", before))
        self.assertEqual(sorted(each.name for each in box.iterdir() if each.name.partition(".")[0] != "out"), sorted(["box.json", *(part for part in mail.PARTS if part != "out")]))

    def turn(self, turns: Path) -> None:
        had = len(turns.read_text())
        self.until(lambda: len(turns.read_text()) > had + 2)

    def until(self, done) -> None:
        deadline = time.monotonic() + 30
        while not done():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def test_messages_come_in_the_same_order_as_in_a_session_without_a_wall(self) -> None:
        mail.make("O2")
        for name, twin, carried in (("fig", "W1", ()), ("plum", "W2", range(6)), ("pear", "W3", (5,))):
            mail.make(twin)
            one, inside, outside = self.begin(name), [], []
            for number in range(15):
                for to in (name, twin):
                    mail.send("O2" if number % 5 == 4 else "O1", to, mail.QUESTION, f"q{number:02d} {'x' * 1700}")
            mail.carry()
            for turn in range(6):
                if turn in carried:
                    self.assertEqual(mail.carry(), [])
                code, said = self.inside(one, f"{STEER} read{' > /dev/full' if turn == 0 else ''}")
                self.assertEqual(code != 0, turn == 0, said)
                inside.append(re.findall(r"q\d\d", said))
            self.end(one)
            for turn in range(6):
                handed = mail.take(twin, 1)[0]
                outside.append([each.message["text"][:3] for each in handed if turn])
                for each in handed if turn else ():
                    mail.tell(twin, each.message["id"], mail.READ)
            with self.subTest(name):
                self.assertEqual(inside, outside)

    def test_a_message_that_could_not_be_printed_comes_before_its_correction_and_is_told_as_read(self) -> None:
        one = self.begin()
        mail.send("O1", "fig", mail.QUESTION, "which tree?")
        mail.carry()
        self.assertNotEqual(self.inside(one, f"{STEER} read > /dev/full")[0], 0)
        self.assertEqual(self.of("O1"), [("which tree?", "delivered", "not known if read")])
        mail.send("O1", "fig", mail.QUESTION, "I meant which bush?")
        mail.carry()
        said = self.mail(one, "read")
        self.assertLess(said.index("which tree?"), said.index("I meant which bush?"))
        self.assertEqual(self.of("O1"), [("which tree?", "read", ""), ("I meant which bush?", "read", "")])

    def test_a_wall_without_an_entry_and_the_wall_of_codex_open_nothing(self) -> None:
        with mock.patch.object(wall, "check"):
            for own in (facts.FROM_CODEX, facts.FROM_COPILOT):
                self.assertNotIn(str(mail._boxes()), " ".join(wall.around("sh", "dash", own)))


class HostileBox(unittest.TestCase):
    def setUp(self) -> None:
        place = tempfile.TemporaryDirectory(prefix="steer-it-box-")
        self.addCleanup(place.cleanup)
        there = mock.patch.dict(os.environ, {"XDG_STATE_HOME": place.name})
        there.start()
        self.addCleanup(there.stop)
        for name in ("O1", "W1", "fig"):
            mail.make(name)
        mail.begins("fig", 2)
        self.out = mail._part("fig", "out")

    def note(self, number: int, text: str = "hello", sender: str = "fig") -> str:
        key = f"{number:08d}-{sender}"
        (self.out / key).write_text(json.dumps({"id": key, "from": sender, "to": "O1", "kind": mail.NOTE, "text": text}))
        return key

    def arrived(self, name: str = "O1") -> list[str]:
        return [mail._load(mail._part(name, "in") / key)["text"] for key in mail._names(mail._part(name, "in")) if mail.MESSAGE.fullmatch(key)]

    def event(self, key: str, number: int | str, name: str = "fig", at: float | None = None) -> Path:
        place = self.out / f"{key}~{mail.DELIVERED}~{number}-{name}"
        place.write_text(json.dumps({"at": time.time() if at is None else at}))
        return place

    def test_a_link_a_pipe_a_socket_a_device_and_a_folder_are_not_followed_and_stop_nothing(self) -> None:
        private = Path(os.environ["XDG_STATE_HOME"]) / "private"
        private.write_text(json.dumps({"id": "00000001-fig", "from": "fig", "to": "O1", "kind": mail.NOTE, "text": "private"}))
        (self.out / "00000001-fig").symlink_to(private)
        os.mkfifo(self.out / "00000002-fig")
        os.mknod(self.out / "00000003-fig", stat.S_IFSOCK | 0o600)
        (self.out / "00000004-fig").symlink_to("/dev/zero")
        os.mknod(self.out / "00000005-fig", stat.S_IFCHR | 0o600, os.makedev(0, 0))
        (self.out / "00000006-fig").mkdir()
        self.note(7)
        began = time.monotonic()
        self.assertEqual(mail.carry(), [])
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(self.arrived(), ["hello"])
        self.assertEqual([(state, reason) for _, state, reason in mail.states("fig")][:5], [(mail.REFUSED, "The message cannot be read.")] * 5)
        self.assertEqual(os.listdir(self.out), ["00000006-fig"])
        self.assertTrue(private.exists())
        for number, name in enumerate(("link", "pipe", "device", "folder")):
            key = mail.send("O1", "fig", mail.QUESTION, name)[0]
            mail.carry()
            place = self.event(key, 2)
            place.unlink()
            [lambda: place.symlink_to(private), lambda: os.mkfifo(place), lambda: os.mknod(place, stat.S_IFCHR | 0o600, os.makedev(0, 0)), place.mkdir][number]()
            with self.subTest(name):
                self.assertEqual(mail.carry(), [])
                self.assertEqual(mail.states("O1")[number][1], "stored" if name == "folder" else "delivered")

    def test_a_forged_sender_and_a_forged_receipt_change_nothing(self) -> None:
        self.note(1, "from W1", "W1")
        (self.out / "00000002-fig").write_text(json.dumps({"id": "00000002-fig", "from": "W1", "to": "O1", "kind": mail.NOTE, "text": "from W1"}))
        asked = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        other = mail.send("O1", "W1", mail.QUESTION, "for W1")[0]
        mail.carry()
        for key, number, name in ((asked, 2, "W1"), (asked, 0, "fig"), (asked, 3, "fig"), (asked, "02", "fig"), (other, 2, "fig"), (other, 2, "W1")):
            place = self.event(key, number, name)
            with self.subTest(place.name):
                self.assertEqual(mail.carry(), [])
                self.assertFalse(place.exists())
        self.assertEqual(self.arrived(), [])
        self.assertEqual([state for _, state, _ in mail.states("O1")], ["stored", "stored"])
        self.assertEqual([mail._given(name, key) for name, key in (("fig", asked), ("W1", other))], [[], []])

    def test_a_kill_while_a_new_conversation_gets_its_folders_loses_no_message(self) -> None:
        rename, stop = os.rename, 0
        key = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        mail.carry()
        while True:
            stop += 1
            with mock.patch.object(os, "rename", side_effect=[*([mock.DEFAULT] * (stop - 1)), KeyboardInterrupt], wraps=rename):
                try:
                    mail.begins("fig", 2 + stop, True)
                    break
                except KeyboardInterrupt:
                    pass
            with self.subTest(stop):
                mail.carry()
                self.assertEqual(mail.states("O1")[-1][1], "stored")
                mail.begins("fig", 2 + stop, True)
                self.assertEqual(mail.start("fig").number, 2 + stop)
                self.assertEqual(mail._names(mail._part("fig", "in")), [key])
                self.assertEqual(sorted(each.name for each in self.out.parent.iterdir()), sorted(["box.json", *mail.PARTS]))
        self.assertGreater(stop, len(mail.PARTS))

    def cut_off(self, name: str, step: int, stop: BaseException) -> str | None:
        mail.make(name)
        mail.begins(name, 2)
        key = mail.send("O1", name, mail.QUESTION, "which tree?")[0]
        mail.carry()
        rename, mkdir, count = os.rename, Path.mkdir, 0

        def counted(work, *given, **named):
            nonlocal count
            count += 1
            if count == step:
                raise stop
            return work(*given, **named)

        with mock.patch.object(os, "rename", lambda *given: counted(rename, *given)), mock.patch.object(Path, "mkdir", lambda *given, **named: counted(mkdir, *given, **named)):
            try:
                mail.begins(name, 3, True)
            except (KeyboardInterrupt, OSError):
                return key
        return None

    def test_each_command_finishes_a_change_of_folders_that_was_cut_off(self) -> None:
        def refused(name: str, key: str) -> None:
            with self.assertRaisesRegex(mail.SourceError, "holds 1 open message"):
                boxes.refusal(name)

        def freed(name: str, key: str) -> None:
            self.assertEqual(boxes.free(name).ended, 1)
            self.assertEqual([state for one, state, _ in mail.states("O1") if one["id"] == key], [mail.REPLACED.format(name)])

        def attached(name: str, key: str) -> None:
            mail.begins(name, 4)
            self.assertEqual(mail._names(mail._part(name, "in")), [key])

        def carried(name: str, key: str) -> None:
            self.assertEqual(mail.carry(), [])
            self.assertEqual(mail._names(mail._part(name, "in")), [key])

        first = os.environ["XDG_STATE_HOME"]
        for way in (refused, freed, attached, carried):
            for stop in (KeyboardInterrupt(), OSError(errno.ENOSPC, "No space left on device")):
                step = 0
                while True:
                    step += 1
                    os.environ["XDG_STATE_HOME"] = f"{first}/{way.__name__}-{type(stop).__name__}-{step}"
                    mail.make("O1")
                    if not (key := self.cut_off("elm", step, stop)):
                        break
                    with self.subTest(way.__name__, stop=stop, step=step):
                        way("elm", key)
                        self.assertEqual(list((mail._boxes() / "elm").glob("*.before")), [])
                self.assertGreater(step, 2 * len(mail.PARTS))

    def test_a_folder_of_a_cut_off_change_that_cannot_be_read_does_not_keep_the_name(self) -> None:
        self.cut_off("elm", 6, KeyboardInterrupt())
        before, = (mail._boxes() / "elm").glob("*.before")
        before.chmod(0)
        with self.assertRaisesRegex(mail.SourceError, "cannot be read or moved"):
            boxes.refusal("elm")
        with mock.patch.object(mail, "_renew", side_effect=OSError(errno.ENOSPC, "No space left on device")), self.assertRaisesRegex(mail.SourceError, "No space left"):
            boxes.free("elm")
        self.assertEqual(boxes.free("elm").ended, 1)

    def test_a_folder_that_cannot_be_deleted_stays_and_the_new_one_is_empty(self) -> None:
        (self.out / "folder").mkdir()
        (self.out / "folder" / "file").write_text("x")
        self.note(1)
        self.out.chmod(0)
        mail.begins("fig", 3, True)
        self.assertEqual(os.listdir(self.out), [])
        kept, = self.out.parent.glob("out.*")
        self.addCleanup(kept.chmod, 0o700)
        self.assertEqual(mail.carry(), [])
        self.assertEqual(self.arrived(), [])

    def test_the_work_to_set_a_box_aside_grows_only_with_the_number_of_its_messages(self) -> None:
        reads = []
        for count, name in ((120, "elm"), (240, "oak")):
            mail.make(name)
            mail.begins(name, 2)
            for number in range(1, count + 1):
                key = f"{number:08d}-{name}"
                (mail._part(name, "out") / key).write_text(json.dumps({"id": key, "from": name, "to": "O1", "kind": mail.QUESTION, "text": "x"}))
            with mock.patch.object(mail, "_raw", wraps=mail._raw) as read:
                self.assertIsNotNone(boxes.free(name))
            reads.append(read.call_count)
            self.assertEqual(mail._last_before(name), count)
        self.assertLess(reads[1], 3 * reads[0])

    def test_many_messages_of_walled_boxes_do_not_erase_what_another_session_is_owed(self) -> None:
        for number in range(1, 61):
            key = f"{number:08d}-fig"
            (self.out / key).write_text(json.dumps({"id": key, "from": "fig", "to": "W1", "kind": mail.QUESTION, "text": "x"}))
        key = mail.send("O1", "W1", mail.QUESTION, "which tree?")[0]
        with mock.patch.object(mail, "LARGEST", 700):
            with mock.patch.object(mail, "LARGEST_BOX", 700), self.assertRaisesRegex(mail.SourceError, "cannot be read or moved"):
                boxes.free("W1")
            self.assertEqual([state for _, state, _ in mail.states("O1")], ["stored"])
            self.assertEqual(boxes.free("W1").ended, mail.FULL + 1)
        self.assertEqual([(one["id"], state) for one, state, _ in mail.states("O1")], [(key, mail.REPLACED.format("W1"))])

    def test_notices_that_nobody_will_read_do_not_keep_an_ended_box(self) -> None:
        mail.send("fig", "W1", mail.QUESTION, "which tree?")
        mail.carry()
        boxes.free("W1")
        self.note(2)
        with mock.patch.object(mail, "MOST_NOTICES", 0):
            self.assertEqual(mail.carry(), ["fig: 1 not carried (more than 0 notices wait there to be read)"])
            self.assertIsNotNone(boxes.free("fig"))
        self.assertEqual(self.arrived(), ["hello"])

    def test_a_process_that_is_left_behind_cannot_use_up_the_numbers_of_the_next_session(self) -> None:
        self.note(1)
        mail.carry()
        self.out = boxes.free("fig").place / "out"
        self.note(mail.LAST_NUMBER)
        mail.reopen("fig")
        self.assertEqual(mail.send("fig", "O1", mail.NOTE, "from the next one"), ("00000002-fig", True))
        self.assertEqual(mail.begins("fig", 3).name, "fig")
        self.assertEqual(mail.start("fig").last, 1)

    def test_a_time_before_the_arrival_or_after_now_is_not_taken(self) -> None:
        for at in (1.0, time.time() + 1000, mail.LAST_TIME * 10, "now"):
            with self.subTest(at):
                began = time.time() - 1
                key = mail.send("O1", "fig", mail.QUESTION, f"asked {at}")[0]
                mail.carry()
                self.event(key, 2, at=at)
                self.assertEqual(mail.carry(), [])
                (what, found), = mail.times("O1", key)
                self.assertTrue(began <= found <= time.time(), found)

    def test_a_read_time_before_the_arrival_is_not_taken_when_no_delivery_is_told(self) -> None:
        began = time.time() - 1
        key = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        mail.carry()
        (self.out / f"{key}~{mail.READ}").write_text('{"at": 5}')
        self.assertEqual(mail.carry(), [])
        (what, found), = mail.times("O1", key)
        self.assertEqual(what, mail.READ)
        self.assertTrue(began <= found <= time.time(), found)

    def test_a_message_that_was_withdrawn_meanwhile_brings_the_word_to_stop(self) -> None:
        key = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        mail.carry()
        mail.withdraw("O1", mail.code(key))
        self.assertEqual(mail._names(mail._part("fig", "in")), [])
        self.event(key, 2)
        self.assertEqual(mail.carry(), [])
        self.assertEqual(mail._names(mail._part("fig", "in")), [f"{key}~{mail.WITHDRAWN}"])

    def test_one_box_carries_a_hundred_messages_in_a_run_and_every_receipt(self) -> None:
        asked = [mail.send("O1", "fig", mail.QUESTION, f"question {number}")[0] for number in range(3)]
        mail.carry()
        for number in range(1, 121):
            self.note(number, f"text {number}")
        for key in asked:
            self.event(key, 2)
        mail.carry()
        self.assertEqual({state for _, state, _ in mail.states("O1")}, {"delivered"})
        self.assertEqual(len(mail._own_out("fig")), 20)
        mail.carry()
        self.assertEqual(mail._own_out("fig"), [])

    def test_a_box_with_too_many_files_or_notices_waits_and_the_other_boxes_go_on(self) -> None:
        for number in range(1, 102):
            key = f"{number:08d}-fig~{mail.END}"
            mail._put(mail._part("fig", "in"), key, {"id": key, "kind": mail.NOTICE, "about": mail.NOTE, "sender": "fig", "receiver": "O1", "state": "", "reason": "", "text": "x"})
        self.note(500, "waits")
        mail.send("W1", "O1", mail.NOTE, "goes on")
        self.assertEqual(mail.carry(), ["fig: 1 not carried (more than 100 notices wait there to be read)"])
        self.assertEqual(self.arrived(), ["goes on"])
        mail.close("fig", boxes.SESSION_ENDED)
        self.assertEqual(mail.carry(), [])
        self.assertEqual(self.arrived(), ["goes on", "waits"])
        for number in range(mail.MOST_FILES + 1):
            (self.out / f".{number}").touch()
        self.note(501, "too many")
        mail.send("W1", "O1", mail.NOTE, "goes on too")
        self.assertEqual(mail.carry(), ["fig: 1 not carried (more than 1000 files in its folder out)"])
        self.assertEqual(self.arrived(), ["goes on", "goes on too", "waits"])

    def test_a_name_is_not_given_again_while_a_receipt_waits(self) -> None:
        key = mail.send("O1", "fig", mail.QUESTION, "which tree?")[0]
        mail.carry()
        self.event(key, 2)
        with mock.patch.object(mail, "_handed", side_effect=OSError(5, "Input/output error")), self.assertRaisesRegex(mail.SourceError, "1 message of fig could not be carried to O1 yet"):
            boxes.free("fig")

    def test_a_receipt_that_nobody_can_take_does_not_keep_a_damaged_box(self) -> None:
        for name, damage in (("plum", lambda given: (shutil.rmtree(given), given.write_text("x"))), ("pear", shutil.rmtree), ("nut", lambda given: (given / mail.START).unlink())):
            with self.subTest(name):
                mail.make(name)
                mail.begins(name, 1)
                key = mail.send("O1", name, mail.QUESTION, "which tree?")[0]
                mail.carry()
                mail.tell(name, key, f"{mail.DELIVERED}~1-{name}")
                damage(mail._part(name, "given"))
                self.assertEqual(boxes.free(name).ended, 1)
                self.assertEqual(mail.states("O1")[-1][1], mail.REPLACED.format(name))


if __name__ == "__main__":
    unittest.main()
