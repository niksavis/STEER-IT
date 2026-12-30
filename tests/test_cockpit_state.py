import contextlib
import json
import os
import pty
import select
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import caller, cockpit_reach, cockpit_rules, cockpit_state, cockpit_words, openings, seat, watch
from steer_it.cockpit import NEXT_WAIT
from steer_it.cockpit_peer import Peer
from steer_it.cockpit_words import WORDS
from steer_it.session import Group, Session
from tests import person
from tests.test_caller import CLAUDE, SOURCE, STEER

STATE = (*STEER, "cockpit", "state")
NEEDS = (*STEER, "needs", "--json")
RAW = """import os, socket, sys
with socket.socket(socket.AF_UNIX) as own:
    own.connect(os.environ["XDG_RUNTIME_DIR"] + "/steer-it/cockpit/socket")
    own.sendall(b'{"op": "state"}\\n')
    sys.stdout.write(own.makefile("rb").read().decode())
"""
ORPHAN = f"""import os, subprocess, time
parent = os.getpid()
if not os.fork():
    while os.getppid() == parent:
        time.sleep(0.01)
    done = subprocess.run([*{STATE!r}], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    open("part", "w").write(done.stdout)
    os.replace("part", "left")"""
BARE = ("/usr/bin/env", "-u", "CLAUDECODE", "-u", "CLAUDE_CODE_SESSION_ID")
SCREEN = {"page", "box", "chosen", "toggles", "part", "for_you", "size", "at", "actions", "tabs"}
LIVE = """import os, subprocess, sys
place, *words = sys.argv[1:]
own = subprocess.Popen(words)
for name, told in (("pid", lambda: own.pid), ("code", own.wait)):
    text = str(told())
    with open(place + ".part", "w") as out:
        out.write(text)
    os.replace(place + ".part", place + "." + name)
"""
FAKE = """import os, socket, sys
place = os.environ["XDG_RUNTIME_DIR"] + "/steer-it/cockpit"
os.makedirs(place, 0o700, exist_ok=True)
with socket.socket(socket.AF_UNIX) as own:
    own.bind(place + "/socket")
    own.listen()
    print("listens", flush=True)
    connection, _ = own.accept()
    print(connection.recv(4096), flush=True)
"""


class Agent:
    def __init__(self, case, name, tool="claude", **variables):
        env = case.env | {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": f"id-{name}"} | variables
        words = [sys.executable, "-c", person.DETACH, case.tool(tool), "session", f"id-{name}", name, "/bin/sh"]
        self.process = subprocess.Popen(words, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=case.root, env=env)
        case.addCleanup(self.process.communicate)

    def run(self, *words):
        self.process.stdin.write(f"{shlex.join(words)}; echo \"exit $?\"\n".encode())
        self.process.stdin.flush()
        said, until = b"", time.monotonic() + 30
        while b"exit " not in said or not said.endswith(b"\n"):
            if not select.select([self.process.stdout], [], [], max(until - time.monotonic(), 0))[0]:
                raise TimeoutError(f"no answer to {words}: {said!r}")
            said += os.read(self.process.stdout.fileno(), 1 << 16)
        text, _, code = said.decode().rpartition("exit ")
        return text, int(code)

    def begins(self, kind, name):
        return self.run(sys.executable, "-c", f"from steer_it import role_holder; role_holder.begins({kind!r}, 'id-{name}')")


class Program:
    def __init__(self, case, place, *words, terminal):
        self.place = place
        subprocess.run([sys.executable, "-c", person.DETACH, sys.executable, "-c", LIVE, str(place), *words], stdin=terminal, stdout=terminal, stderr=subprocess.DEVNULL, cwd=case.root, env=case.env, check=True)
        self.pid = int(case.until(lambda: self._told("pid"), "the program did not start"))

    def _told(self, name):
        with contextlib.suppress(FileNotFoundError):
            return self.place.with_suffix(f".{name}").read_text()

    def poll(self):
        return None if (code := self._told("code")) is None else int(code)

    def kill(self):
        if self.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGKILL)

    def wait(self, limit):
        until = time.monotonic() + limit
        while (code := self.poll()) is None:
            if time.monotonic() > until:
                raise TimeoutError("the program did not end")
            time.sleep(0.02)
        return code


class Cockpit:
    def __init__(self, case, rows=40, columns=140):
        self.reader, terminal = pty.openpty()
        termios.tcsetwinsize(terminal, (rows, columns))
        self.process = Program(case, case.root / f"cockpit-{self.reader}", *STEER, "watch", terminal=terminal)
        os.close(terminal)
        self.shown = bytearray()
        self.thread = threading.Thread(target=self._read)
        self.thread.start()
        case.addCleanup(self.end)
        case.until(lambda: b"\x1b[?1049h" in self.shown and len(self.shown) > 2000, "the cockpit drew nothing")

    def _read(self):
        with contextlib.suppress(OSError):
            while part := os.read(self.reader, 1 << 16):
                self.shown += part

    def press(self, keys):
        os.write(self.reader, keys.encode())

    def quit(self):
        self.press("q")
        return self.process.wait(10)

    def end(self):
        self.process.kill()
        self.process.wait(10)
        self.thread.join(10)
        os.close(self.reader)


class InAWorkspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("bin", "listed", "home", "run"):
            (self.root / name).mkdir(mode=0o700)
        self.tool("claude")
        (self.root / "bin/steer").symlink_to("/bin/true")
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it/workspace.toml").write_text('[[project]]\nname = "orchard"\npath = "orchard"\n')
        self.env = {
            "PATH": str(self.root / "bin"), "PYTHONPATH": str(SOURCE), "HOME": str(self.root), "CLAUDE_CONFIG_DIR": str(self.root / "home"), "TERM": "xterm-256color",
            "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_RUNTIME_DIR": str(self.root / "run"),
        }
        self.folder = self.root / "run/steer-it/cockpit"

    def tool(self, name):
        program = self.root / "bin" / name
        if not program.exists():
            program.write_text(CLAUDE.format(python=sys.executable, root=str(self.root)))
            program.chmod(0o755)
        return str(program)

    def until(self, found, why, limit=15):
        end = time.monotonic() + limit
        while not (got := found()):
            self.assertLess(time.monotonic(), end, why)
            time.sleep(0.05)
        return got

    def by_a_person(self, *words, **variables):
        return person.in_a_terminal(*words, cwd=self.root, env=self.env | variables)

    def seen_by_a_person(self, fits=lambda screen: True):
        told = []

        def asked():
            done = self.by_a_person(*STATE)
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            told[:] = [json.loads(done.stdout)]
            screen = told[0]["screen"]
            return told[0] if screen and fits(screen) else None

        return self.until(asked, told)

    def send(self, *parts, wait=0.0):
        with socket.socket(socket.AF_UNIX) as own:
            own.settimeout(10)
            own.connect(str(self.folder / "socket"))
            for part in parts:
                with contextlib.suppress(BrokenPipeError):
                    own.sendall(part)
                time.sleep(wait)
            with contextlib.suppress(ConnectionResetError):
                return own.makefile("rb").read()
            return b""


class StateOfTheCockpit(InAWorkspace):
    def test_the_leader_sees_the_page_the_box_and_the_toggles_that_a_key_changed(self):
        lead = Agent(self, "lead")
        self.assertEqual(lead.begins("orchestrator", "lead"), ("", 0))
        cockpit = Cockpit(self, 60, 200)

        def asked(fits):
            def once():
                text, code = lead.run(*STATE)
                self.assertEqual(code, 0, text)
                screen = json.loads(text)["screen"]
                return screen if screen and fits(screen) else None

            return self.until(once, "the leader does not see the change")

        first = asked(lambda screen: True)
        self.assertEqual(set(first), SCREEN)
        self.assertEqual(first["size"], {"columns": 200, "rows": 60})
        self.assertIn(first["page"], ("cards", "board"))
        self.assertLess(abs(time.time() - first["at"]), 10)
        cockpit.press("b")
        self.assertEqual(asked(lambda screen: screen["page"] == "goals")["toggles"], first["toggles"])
        cockpit.press("b")
        asked(lambda screen: screen["page"] == first["page"])
        cockpit.press("?")
        self.assertEqual(asked(lambda screen: screen["box"] == "keys")["page"], first["page"])
        termios.tcsetwinsize(cockpit.reader, (24, 80))
        self.assertEqual(asked(lambda screen: screen["size"] == {"columns": 80, "rows": 24})["page"], "list")
        termios.tcsetwinsize(cockpit.reader, (60, 200))
        again = asked(lambda screen: screen["size"] == first["size"])
        self.assertEqual((again["box"], again["page"]), ("keys", first["page"]))
        cockpit.press(" ")
        asked(lambda screen: screen["box"] != "keys")
        cockpit.press("s")
        self.assertEqual(asked(lambda screen: screen["box"] == "panel")["page"], first["page"])
        cockpit.press(NEXT_WAIT)
        time.sleep(1.5)
        self.assertEqual(asked(lambda screen: screen["box"] == "panel")["page"], first["page"])
        cockpit.press("\x1b")
        asked(lambda screen: screen["box"] != "panel")
        cockpit.press("m")
        asked(lambda screen: screen["toggles"]["mouse"] is not first["toggles"]["mouse"])
        cockpit.press("d")
        details = asked(lambda screen: screen["toggles"]["details"] is not first["toggles"]["details"])
        self.assertEqual({name for name, on in details["toggles"].items() if on is not first["toggles"][name]}, {"mouse", "details"})
        cockpit.press("\x1b[H")
        self.assertEqual(asked(lambda screen: screen["chosen"])["chosen"], {"tool": "claude", "number": 1, "id": "id-lead"})

    def test_each_page_and_each_box_has_its_name(self):
        for given, name in (((True, True, True, True, True), "tasks"), ((False, True, True, True, True), "goals"), ((False, False, True, True, True), "docked"), ((False, False, False, True, True), "beside"), ((False, False, False, False, True), "screen"), ((False, False, False, False, False), "cards")):
            with self.subTest(name):
                self.assertEqual(watch._page(*given, "cards"), name)
        starter = watch.Starter(self.root)
        self.assertEqual([watch._box(starter, *given) for given in (("", ""), ("", "12"), ("Do you?", "12"))], [None, "number", "question"])
        starter.popup = ("Note", "one line")
        self.assertEqual(watch._box(starter, "Do you?", "12"), "note")
        starter.popup = (openings.HELP,)
        self.assertEqual(watch._box(starter, "", ""), "keys")
        starter.stopping = Session(Group.WORKING, "claude", "fig", "orchard", "", 0.0)
        self.assertEqual(watch._box(starter, "", ""), "stop")

    def test_the_overseer_that_steer_it_started_sees_the_screen_while_it_has_the_seat(self):
        Agent(self, "Orchestrator").run("true")
        lime = Agent(self, "lime")
        self.assertEqual(lime.begins("overseer", "lime"), ("", 0))
        Cockpit(self)
        self.seen_by_a_person()
        self.assertIsNone(json.loads(lime.run(*STATE)[0])["screen"])
        self.assertIn("held by id-lime", lime.run(*STEER, "seat", "claim")[0])
        self.until(lambda: json.loads(lime.run(*STATE)[0])["screen"], "the Overseer does not see the screen")

    def test_a_worker_gets_the_fields_of_steer_needs_and_no_other_field_of_the_cockpit(self):
        workers = {name: Agent(self, name) for name in ("Orchestrator", "pear", "fig")}
        for worker in workers.values():
            self.assertEqual(worker.run("true"), ("", 0))
        self.assertIn("held by id-fig", workers["fig"].run(*STEER, "seat", "claim")[0])
        Cockpit(self)
        self.seen_by_a_person()
        for name, worker in workers.items():
            with self.subTest(name):
                for before in ((), BARE):
                    told = json.loads(worker.run(*before, *STATE)[0])
                    self.assertEqual((told.pop("screen"), told.pop("screen_missing")), (None, WORDS[cockpit_words.ONLY]))
                    self.assertEqual(told, json.loads(worker.run(*before, *NEEDS)[0]))
                    self.assertIn(name, [each["name"] for each in told["sessions"]])
                    self.assertEqual(json.loads(worker.run(*before, sys.executable, "-c", RAW)[0]), {"code": cockpit_words.ONLY})

    def test_a_program_without_a_person_gets_no_screen(self):
        Cockpit(self)
        self.seen_by_a_person()
        alone = person.detached(*STATE, cwd=self.root, env=self.env)
        self.assertEqual(json.loads(alone.stdout)["screen_missing"], WORDS[cockpit_words.ONLY])
        named = self.by_a_person(*STATE, CLAUDECODE="1")
        self.assertEqual(json.loads(named.stdout)["screen_missing"], WORDS[cockpit_words.ONLY])
        left = shlex.join([*BARE, sys.executable, "-c", ORPHAN])
        words = [self.tool("claude"), "session", "id-pear", "pear", "/bin/sh", "-c", f"{left}; while [ ! -e left ]; do /bin/sleep 0.05; done"]
        self.by_a_person(*words, CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="id-pear")
        self.assertEqual(json.loads((self.root / "left").read_text())["screen_missing"], WORDS[cockpit_words.ONLY])

    def test_codex_and_copilot_are_refused(self):
        Cockpit(self)
        self.seen_by_a_person()
        for tool in ("codex", "copilot"):
            with self.subTest(tool):
                worker = Agent(self, "pear", tool=tool)
                self.assertEqual(worker.run(*BARE, *STATE), (f"steer: {WORDS[cockpit_words.CODEX]}\n", 1))
                self.assertEqual(json.loads(worker.run(*BARE, sys.executable, "-c", RAW)[0]), {"code": cockpit_words.CODEX})
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with self.subTest(variable):
                hidden = self.by_a_person("/bin/sh", "-c", f"unset {variable}; {shlex.join([sys.executable, '-c', RAW])}; exit $?", **{variable: "one"})
                self.assertEqual(json.loads(hidden.stdout), {"code": cockpit_words.CODEX})

    def test_without_a_cockpit_the_sessions_still_print(self):
        Agent(self, "pear")
        self.until(lambda: list((self.root / "listed").glob("*.json")), "no session is listed")
        told = json.loads(self.by_a_person(*STATE).stdout)
        self.assertEqual((told["screen"], told["screen_missing"]), (None, WORDS[cockpit_words.NO_COCKPIT]))
        self.assertEqual([each["name"] for each in told["sessions"]], ["pear"])
        cockpit = Cockpit(self)
        self.seen_by_a_person()
        self.assertEqual(cockpit.quit(), 0)
        self.assertFalse((self.folder / "socket").exists())
        self.assertEqual(json.loads(self.by_a_person(*STATE).stdout)["screen_missing"], WORDS[cockpit_words.NO_COCKPIT])

    def test_a_cockpit_goes_on_beside_a_conversation_with_deeply_nested_lines(self):
        (self.root / "config/steer-it").mkdir(parents=True)
        (self.root / "config/steer-it/config.toml").write_text("read_sessions = true\nread_answers = true\n")
        saved = self.root / "home/projects/orchard/id-pear.jsonl"
        saved.parent.mkdir(parents=True)
        (self.root / "home/sessions").mkdir()
        nested = '{"message": ' + "[" * 200_000 + "\n"

        def says(question):
            record = {"type": "assistant", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "message": {"content": [{"type": "text", "text": question}]}}
            with saved.open("a") as conversation:
                conversation.write(nested + json.dumps(record) + "\n" + nested)
            (self.root / "home/sessions/0.json").write_text("{}")

        says("Shall I water the ferns?")
        Agent(self, "pear")
        cockpit = Cockpit(self)
        for question in ("Shall I water the ferns?", "Shall I prune the hedge?"):
            with self.subTest(question):
                says(question)
                self.until(lambda question=question: question.encode() in cockpit.shown or cockpit.process.poll() is not None, "the cockpit does not show the question")
                self.assertIsNone(cockpit.process.poll())
        self.assertEqual(cockpit.quit(), 0)

    def test_a_killed_cockpit_leaves_a_socket_that_the_next_one_replaces(self):
        cockpit = Cockpit(self)
        cockpit.process.kill()
        cockpit.process.wait(10)
        self.assertTrue((self.folder / "socket").exists())
        self.assertEqual(json.loads(self.by_a_person(*STATE).stdout)["screen_missing"], WORDS[cockpit_words.NO_COCKPIT])
        Cockpit(self)
        self.seen_by_a_person()

    def test_a_second_cockpit_leaves_the_socket_to_the_first(self):
        first = Cockpit(self)
        before = (self.folder / "socket").stat().st_ino
        second = Cockpit(self)
        second.press("b")
        first.press("?")
        self.assertNotEqual(self.seen_by_a_person(lambda screen: screen["box"] == "keys")["screen"]["page"], "goals")
        self.assertEqual(second.quit(), 0)
        self.assertEqual((self.folder / "socket").stat().st_ino, before)
        self.seen_by_a_person(lambda screen: screen["box"] == "keys")

    def test_an_unknown_a_long_and_a_slow_message_are_refused_and_change_nothing(self):
        cockpit = Cockpit(self)
        before = self.seen_by_a_person()["screen"]
        refused = {"code": cockpit_words.NOT_KNOWN}
        for message in (b"\n", b"state\n", b'{"op": "quit"}\n', b'{"op": "state", "more": 1}\n', b'{"op": "state"}\n{"op": "state"}\n', b"\xff\xfe\n", b"[" * 4000 + b"\n"):
            with self.subTest(message[:40]):
                self.assertEqual(json.loads(self.send(message)), refused)
        self.assertNotIn(b"screen", self.send(b" " * 5000 + cockpit_state.LINE))
        began = time.monotonic()
        self.assertEqual(json.loads(self.send(cockpit_state.LINE[:-1])), refused)
        self.assertEqual(json.loads(self.send(*(cockpit_state.LINE[each : each + 5] for each in range(0, len(cockpit_state.LINE), 5)), wait=0.4)), refused)
        self.assertLess(time.monotonic() - began, 9)
        after = self.seen_by_a_person()["screen"]
        self.assertEqual({**after, "at": 0}, {**before, "at": 0})
        self.assertIsNone(cockpit.process.poll())

    def test_no_text_of_a_session_or_of_a_person_crosses_the_socket(self):
        planted = "hunter2-planted"
        Agent(self, planted)
        (entry,) = self.until(lambda: list((self.root / "listed").glob("*.json")), "no session is listed")
        entry.write_text(json.dumps(json.loads(entry.read_text()) | {"sessionId": "id-pear", "status": "waiting", "waitingFor": planted}))
        cockpit = Cockpit(self)
        self.until(lambda: planted.encode() in cockpit.shown, "the cockpit does not show the planted text")
        cockpit.press("\x1b[H")
        self.seen_by_a_person(lambda screen: (screen["chosen"] or {}).get("id") == "id-pear")
        cockpit.press("s")
        self.seen_by_a_person(lambda screen: screen["box"] == "panel")
        cockpit.press(f"\t\t{planted}")
        time.sleep(1.5)
        raw = self.by_a_person(sys.executable, "-c", RAW).stdout
        self.assertEqual(json.loads(raw)["screen"]["chosen"], {"tool": "claude", "number": 1, "id": "id-pear"})
        self.assertNotIn("hunter2", raw)
        self.assertNotIn(str(self.root), raw)

    def test_only_this_user_reaches_the_socket_and_no_port_is_open(self):
        cockpit = Cockpit(self)
        modes = [stat.S_IMODE((self.folder / name).lstat().st_mode) for name in ("", "socket", "lock")]
        self.assertEqual(modes, [0o700, 0o600, 0o600])
        own = {os.readlink(each) for each in Path(f"/proc/{cockpit.process.pid}/fd").iterdir() if each.is_symlink()}
        listed = {f"socket:[{line.split()[9]}]" for name in ("tcp", "tcp6", "udp", "udp6") for line in Path(f"/proc/{cockpit.process.pid}/net/{name}").read_text().splitlines()[1:]}
        unix = {f"socket:[{line.split()[6]}]" for line in Path(f"/proc/{cockpit.process.pid}/net/unix").read_text().splitlines()[1:]}
        self.assertEqual(own & listed, set())
        self.assertNotEqual(own & unix, set())

    def test_a_program_that_is_no_cockpit_of_a_person_gets_no_message(self):
        with subprocess.Popen([sys.executable, "-c", FAKE], stdout=subprocess.PIPE, text=True, env=self.env) as fake:
            self.assertEqual(fake.stdout.readline(), "listens\n")
            told = json.loads(self.by_a_person(*STATE).stdout)
            self.assertEqual((told["screen"], told["screen_missing"]), (None, WORDS[cockpit_words.RECEIVER]))
            self.assertEqual(fake.stdout.readline(), "b''\n")

    def test_the_cockpit_goes_on_when_its_folder_is_open_to_others(self):
        self.folder.mkdir(parents=True)
        self.folder.chmod(0o755)
        cockpit = Cockpit(self)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(json.loads(self.by_a_person(*STATE).stdout)["screen_missing"], WORDS[cockpit_words.NO_COCKPIT])
        self.assertEqual(cockpit.quit(), 0)


class Answers(unittest.TestCase):
    def setUp(self):
        run = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run, "XDG_STATE_HOME": f"{run}/state"}))
        os.environ.pop("STEER_IT_BESIDE", None)
        self.listener = cockpit_state.Listener()
        self.addCleanup(self.listener.close)
        self.listener.publish({"page": "list"}, [])
        self.enterContext(mock.patch.object(caller, "of", return_value=caller.Caller(person=True)))

    def asked(self):
        with socket.socket(socket.AF_UNIX) as own:
            own.settimeout(10)
            own.connect(str(cockpit_reach.place() / "socket"))
            own.sendall(cockpit_state.LINE)
            return [json.loads(line) for line in own.makefile("rb")]

    def asked_by_a_session(self):
        own = caller.Caller(process=(os.getpid(), seat.started(os.getpid())))
        with mock.patch.object(caller, "of", return_value=own):
            return self.asked()

    def answer(self, accepted, line=cockpit_state.LINE, user=None):
        own, other = socket.socketpair()
        with own, other, Peer(own) as peer:
            peer.user = peer.user if user is None else user
            other.sendall(line)
            return self.listener._reply(own, peer, accepted)

    def test_a_message_above_4096_bytes_is_refused_although_its_words_are_known(self):
        words = b'{"op": "choose", "name": "plum"%s}\n'
        with mock.patch.object(self.listener.actions, "ask", return_value={"chosen": "plum"}) as asked:
            for size, told in ((4096, {"chosen": "plum"}), (4098, {"code": cockpit_words.NOT_KNOWN})):
                with self.subTest(size=size):
                    line = words % (b" " * (size - len(words) + 2))
                    self.assertEqual(len(line), size)
                    self.assertEqual(self.answer(cockpit_state._ticks(), line), told)
        self.assertEqual(asked.call_count, 1)

    def test_a_caller_whose_answer_was_sent_counts_as_gone_and_stops_no_cockpit(self):
        taken = []
        self.listener.wake = lambda: taken.append(self.listener.actions.take())
        with mock.patch.object(cockpit_rules, "ANSWER_WITHIN", 0.01):
            self.assertEqual(self.answer(cockpit_state._ticks(), b'{"op": "choose", "name": "plum"}\n')["code"], cockpit_words.UNSURE)
        self.assertIs(taken[0].still_waits(), False)

    def test_another_user_is_refused(self):
        self.assertEqual(self.answer(cockpit_state._ticks(), user=os.getuid() + 1), {"code": cockpit_words.OTHER_USER})
        self.assertEqual(self.asked(), [{"screen": {"page": "list"}}])

    def test_a_picture_older_than_five_seconds_is_not_given(self):
        self.listener.latest = self.listener.latest._replace(at=time.monotonic() - cockpit_state.FRESH_FOR)
        self.assertEqual(self.asked(), [{"code": cockpit_words.STILL}])
        self.listener.latest = None
        self.assertEqual(self.asked(), [{"code": cockpit_words.STILL}])

    def test_a_session_that_the_cockpit_does_not_list_yet_is_told_to_ask_again(self):
        listed = self.listener.latest._replace(sessions=[{"sessionId": "id-pear", "pid": os.getpid()}])
        for latest, why in ((None, cockpit_words.NOT_LISTED), (listed._replace(sessions=[]), cockpit_words.NOT_LISTED), (listed, cockpit_words.ONLY)):
            with self.subTest(why, latest=latest):
                self.listener.latest = latest
                self.assertEqual(self.asked_by_a_session(), [{"code": why}])

    def test_a_damaged_state_file_gives_no_screen_and_the_cockpit_answers_the_next_one(self):
        self.listener.latest = self.listener.latest._replace(sessions=[{"sessionId": "id-pear", "pid": os.getpid()}])
        place = seat.state_folder() / seat.FILE
        place.parent.mkdir(parents=True)
        without_a_zone = json.dumps({"session": "id-pear", "host": seat.here(), "lease_until": "2099-01-01T00:00:00"})
        for damaged in (without_a_zone, "[" * 200_000):
            with self.subTest(damaged[:20]):
                place.write_text(damaged)
                self.assertEqual(self.asked_by_a_session(), [{"code": cockpit_words.NOT_CHECKED}])
                self.assertEqual(self.asked(), [{"screen": {"page": "list"}}])

    def test_a_process_that_began_after_the_connection_or_left_is_refused(self):
        self.assertEqual(self.answer(cockpit_state._ticks()), {"screen": {"page": "list"}})
        self.assertEqual(self.answer(0), {"code": cockpit_words.LEFT})
        own, other = socket.socketpair()
        other.sendall(cockpit_state.LINE)
        with own, Peer(own) as peer, mock.patch.object(caller, "of", side_effect=lambda pid: other.close() or caller.Caller(person=True)):
            self.assertEqual(self.listener._reply(own, peer, cockpit_state._ticks()), {"code": cockpit_words.LEFT})

    def test_a_process_with_another_start_time_after_the_check_is_refused(self):
        with mock.patch.object(seat, "started", side_effect=[5, 6]):
            self.assertEqual(self.answer(10), {"code": cockpit_words.LEFT})

    def test_a_silent_client_does_not_hold_up_the_next_one(self):
        with mock.patch.object(cockpit_state, "READ_WITHIN", 60):
            for _ in range(cockpit_state.WAITING - 1):
                self.enterContext(socket.socket(socket.AF_UNIX)).connect(str(cockpit_reach.place() / "socket"))
            self.assertEqual(self.asked(), [{"screen": {"page": "list"}}])

    def test_close_ends_the_server_and_frees_the_folder(self):
        self.listener.close()
        until = time.monotonic() + 10
        while any(each.name.endswith("(_serve)") for each in threading.enumerate()):
            self.assertLess(time.monotonic(), until, "the server still runs")
            time.sleep(0.01)
        self.assertFalse((cockpit_reach.place() / "socket").exists())
        again = cockpit_state.Listener()
        self.addCleanup(again.close)
        again.publish({"page": "board"}, [])
        self.assertEqual(self.asked(), [{"screen": {"page": "board"}}])


if __name__ == "__main__":
    unittest.main()
