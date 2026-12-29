import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import uuid
from pathlib import Path
from unittest import mock

from steer_it import bring, consent, idle, move, processes
from steer_it.session import SourceError

IDENTITY = str(uuid.uuid4())
ATTACH, OPENED, COPIED = (f"{first}{uuid.uuid4().hex[:7]}" for first in "cab")
NAME = f"plum-{uuid.uuid4().hex[:8]}"
PROGRAM = '''#!%s
import json, os, signal, subprocess, sys, time
from pathlib import Path
root, called, opened, copied = Path(%r), %r, %r, %r
words = sys.argv[1:]
def saved():
    return [json.loads(path.read_text()) for path in sorted((root / "listed").glob("*.json"))]
def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False
if words[:2] == ["agents", "--json"]:
    if (root / "calls").exists() and (root / "silent").exists():
        (root / "silent").unlink()
        sys.exit("no list now")
    print(json.dumps([entry for entry in saved() if alive(entry["pid"])]))
elif words[:1] == ["stop"]:
    (root / "stopped").write_text(words[1])
    for entry in saved():
        if entry.get("id") == words[1] and alive(entry["pid"]):
            os.kill(entry["pid"], signal.SIGTERM)
elif words[:1] == ["--bg"]:
    with (root / "calls").open("a") as calls:
        calls.write(json.dumps([os.getcwd(), *words]) + "\\n")
    if (root / "refuses").exists():
        sys.exit("no room for a session")
    identity = words[words.index("--resume") + 1]
    told, job, about = words[3:], opened, {}
    for place in (root / "home" / "jobs").glob("*/state.json"):
        if json.loads(place.read_text()).get("sessionId") == identity:
            job, about = place.parent.name, json.loads(place.read_text())
    if any(entry["sessionId"] == identity and alive(entry["pid"]) for entry in saved()) or (about and told) or (root / "copies").exists():
        (root / "copy").touch()
        about = {"copiedFromSessionId": identity}
        job, identity = copied, "copy"
    flags = told or about.get("respawnFlags", [])
    (root / "home" / "jobs" / job).mkdir(parents=True, exist_ok=True)
    (root / "home" / "jobs" / job / "state.json").write_text(json.dumps(about | {"sessionId": identity, "respawnFlags": flags}))
    child = subprocess.Popen(["sleep", "0.6" if (root / "no conversation").exists() else "60"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    name = next((word.partition("=")[2] for word in flags if word.startswith("--name=")), called)
    entry = {"pid": child.pid, "id": job, "sessionId": identity, "name": name, "kind": "background", "status": "idle", "cwd": os.getcwd()}
    if (root / "no conversation").exists():
        del entry["status"]
    began = Path(f"/proc/{child.pid}/stat").read_text().rpartition(")")[2].split()[19]
    (root / "home" / "sessions" / f"{child.pid}.json").write_text(json.dumps({"pid": child.pid, "sessionId": identity, "procStart": began, "jobId": job}))
    (root / "listed" / f"{child.pid}.json").write_text(json.dumps(entry))
    if (root / "opens and fails").exists():
        sys.exit("no answer")
else:
    if (root / "deaf").exists():
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if (root / "leaves").exists():
        def leave(*_):
            subprocess.Popen(["sleep", "61"])
            time.sleep(0.5)
            sys.exit()
        signal.signal(signal.SIGTERM, leave)
    if (root / "stubborn").exists():
        subprocess.Popen(["sh", "-c", "trap '' TERM; echo > %%s; sleep 62; sleep 62" %% (root / "trapped")])
        while not (root / "trapped").exists():
            time.sleep(0.01)
    if words[:1] == ["attach"]:
        (root / "attached").write_text(words[1])
        first = [entry["pid"] for entry in saved() if entry.get("id") == words[1]][-1]
        while alive(first):
            time.sleep(0.02)
        sys.exit()
    if words[:1] == ["--resume"] and (root / "in tab").exists():
        with (root / "tab calls").open("a") as calls:
            calls.write(json.dumps([os.getcwd(), *words]) + "\\n")
        if (root / "asks").exists():
            time.sleep(60)
        began = Path("/proc/self/stat").read_text().rpartition(")")[2].split()[19]
        shown = "copy" if (root / "copies").exists() else words[1]
        agent = {"agent": words[words.index("--agent") + 1]} if "--agent" in words else {}
        (root / "home" / "sessions" / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": shown, "procStart": began, **agent}))
        entry = {"pid": os.getpid(), "sessionId": shown, **agent, "name": called, "kind": "interactive", "status": "idle", "cwd": os.getcwd()}
        if (root / "no conversation").exists():
            del entry["status"]
        (root / "listed" / f"{os.getpid()}.json").write_text(json.dumps(entry))
        if (root / "no conversation").exists():
            time.sleep(0.6)
            sys.exit(f"No conversation found with session ID: {words[1]}")
    (root / "ready").write_text(str(os.getpid()))
    for hook in root.glob("hook*"):
        subprocess.Popen(["sh", "-c", hook.read_text()], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if (root / "busy").exists():
        subprocess.run(["sh", "-c", "sleep 60; true"])
    time.sleep(60)
'''


class Window(unittest.TestCase):
    name = "plum"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("bin", "listed", "home/sessions", "work", "run"):
            (self.root / name).mkdir(parents=True)
        self.program = self.root / "bin" / "claude"
        self.program.write_text(PROGRAM % (sys.executable, str(self.root), self.name, OPENED, COPIED))
        self.program.chmod(0o755)
        changes = {"PATH": f"{self.root / 'bin'}:/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(self.root / "home"), "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_RUNTIME_DIR": str(self.root / "run")}
        patch = mock.patch.dict(os.environ, changes)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.end_all)
        self.saves(IDENTITY)

    def saves(self, identity):
        place = self.root / "home" / "projects" / "work" / f"{identity}.jsonl"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.touch()
        return place

    def end_all(self):
        for path in (self.root / "listed").glob("*.json"):
            with contextlib.suppress(OSError):
                os.killpg(int(path.stem), signal.SIGKILL)
        shutil.rmtree(self.root / "home" / "jobs", ignore_errors=True)

    def session(self, *options, before=(), **about):
        (self.root / "ready").unlink(missing_ok=True)
        window = subprocess.Popen([*before, str(self.program), *options], cwd=self.root / "work", start_new_session=True)
        self.addCleanup(self.end_with_its_children, window)
        until = time.monotonic() + 10
        while not (pid := self.started()) and time.monotonic() < until:
            time.sleep(0.01)
        entry = {"pid": pid, "sessionId": IDENTITY, "name": self.name, "kind": "interactive", "status": "idle", "cwd": str(self.root / "work")} | about
        (self.root / "listed" / f"{pid}.json").write_text(json.dumps(entry))
        self.status(pid, move._began(pid))
        return window

    def end_with_its_children(self, window):
        if window.poll() is None:
            os.killpg(window.pid, signal.SIGKILL)
        window.wait()

    def started(self):
        try:
            return int((self.root / "ready").read_text())
        except (OSError, ValueError):
            return 0

    def status(self, pid, began, **about):
        (self.root / "home" / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": IDENTITY, "procStart": began} | about))

    def job(self, attach_id, *flags, **about):
        place = self.root / "home" / "jobs" / attach_id / "state.json"
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps({"sessionId": IDENTITY, "respawnFlags": flags} | about))

    def calls(self):
        try:
            return [json.loads(line) for line in (self.root / "calls").read_text().splitlines()]
        except FileNotFoundError:
            return []


class Moves(Window):
    def test_the_old_process_ends_before_the_same_conversation_opens(self):
        window = self.session("--model", "small", "--effort=high", "--permission-mode", "plan", "--add-dir", "one", "two", "--resume", IDENTITY)
        offer = move.look(IDENTITY)
        self.assertEqual((offer.why_not, offer.lost, offer.mode, offer.mode_known), ("", (), "plan", True))
        moved = move.here(offer)
        self.assertEqual(window.wait(5), -signal.SIGTERM)
        self.assertFalse((self.root / "copy").exists())
        self.assertEqual((moved.id, moved.name, moved.attach_id, moved.tab_stays), (IDENTITY, "plum", OPENED, False))
        folder, *words = self.calls()[0]
        self.assertEqual(folder, str(self.root / "work"))
        settings = next(word for word in words if word.startswith("--settings="))
        words.remove(settings)
        self.assertEqual(json.loads(settings.partition("=")[2]), {"env": {"BASICLY_TRACKER_SESSION": "plum"}})
        self.assertEqual(words, ["--bg", "--resume", IDENTITY, "--name=plum", "--permission-mode=plan", "--model", "small", "--effort", "high", "--add-dir", "one", "two", "--autocompact=200k"])

    def test_a_mode_that_asks_less_is_never_taken_along(self):
        for options in ((), ("--permission-mode", "auto"), ("--permission-mode=bypassPermissions",), ("--dangerously-skip-permissions",), ("--permission-mode", "acceptEdits"), ("--permission-mode", "new")):
            with self.subTest(options):
                kept, mode = move._options(list(options))
                self.assertEqual(kept, [])
                self.assertNotIn(mode, move.ASKS_FIRST)
        self.session("--dangerously-skip-permissions", "--permission-mode", "auto")
        for value in (move.ASK, move.ALWAYS):
            move.save(value)
            offer = move.look(IDENTITY)
            self.assertEqual((offer.mode, offer.mode_known), ("manual", False))
            self.assertIn("so it opens in manual mode and asks you before each step", " ".join(move.says(offer)))
        move.here(offer)
        self.assertIn("--permission-mode=manual", self.calls()[0])
        self.assertFalse(any("skip" in word or "auto" in word for word in self.calls()[0] if word != "--autocompact=200k"))

    def test_an_option_that_cannot_come_along_stops_the_move(self):
        window = self.session("--worktree", "lane")
        offer = move.look(IDENTITY)
        self.assertIn("--worktree", offer.why_not)
        self.assertIn("/background", offer.why_not)
        with self.assertRaisesRegex(SourceError, "did not move"):
            move.here(offer)
        self.assertIsNone(window.poll())

    def test_a_session_without_a_message_does_not_move(self):
        window = self.session()
        self.saves(IDENTITY).unlink()
        offer = move.look(IDENTITY)
        self.assertIn("it has no message yet", offer.why_not)
        with self.assertRaisesRegex(SourceError, "did not move"):
            move.here(offer)
        self.assertEqual((window.poll(), self.calls()), (None, []))

    def test_limits_of_the_session_come_along(self):
        words = ["--disallowedTools", "Bash", "Edit", "--tools=Read", "--restricted", "--mcp-config", "one.json", "--strict-mcp-config", "-c", "-n", "plum", "--", "water the trees"]
        self.assertEqual(move._options(words), (["--disallowedTools", "Bash", "Edit", "--tools", "Read", "--restricted", "--mcp-config", "one.json", "--strict-mcp-config"], ""))
        for words in (["--model"], ["--permission-mode"], ["--unknown"], ["-x"]):
            with self.subTest(words), self.assertRaises(ValueError):
                move._options(words)

    def test_a_session_that_is_not_idle_stays(self):
        for about in ({"status": "busy"}, {"waitingFor": "permission prompt"}, {"kind": "background"}):
            with self.subTest(about):
                window = self.session(**about)
                offer = move.look(IDENTITY)
                self.assertTrue(offer.why_not)
                with self.assertRaises(SourceError):
                    move.here(offer)
                self.assertIsNone(window.poll())
                window.kill()
                window.wait()
        self.assertEqual(self.calls(), [])

    def test_a_session_with_an_open_question_stays(self):
        window = self.session()
        with mock.patch.object(move.asked, "open_ids", return_value={IDENTITY: ["one"]}):
            self.assertIn("waits for an answer", move.look(IDENTITY).why_not)
        self.assertIsNone(window.poll())

    def test_a_session_that_begins_to_work_after_the_offer_stays(self):
        window = self.session()
        offer = move.look(IDENTITY)
        path = self.root / "listed" / f"{window.pid}.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"status": "busy"}))
        with self.assertRaisesRegex(SourceError, "it works"):
            move.here(offer)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_another_process_with_the_same_number_is_never_ended(self):
        window = self.session()
        offer = move.look(IDENTITY)
        self.status(window.pid, "1")
        self.assertIn("cannot prove which process", move.look(IDENTITY).why_not)
        with self.assertRaisesRegex(SourceError, "cannot prove which process"):
            move.here(offer)
        self.status(window.pid, "")
        self.assertIn("cannot prove which process", move.look(IDENTITY).why_not)
        self.assertIsNone(window.poll())

    def test_nothing_opens_while_the_old_process_lives(self):
        (self.root / "deaf").touch()
        window = self.session()
        with mock.patch.object(move, "ENDS_WITHIN", 0.2), self.assertRaisesRegex(SourceError, "still runs"):
            move.here(move.look(IDENTITY))
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_a_failed_opening_names_the_command_that_goes_on(self):
        (self.root / "refuses").touch()
        self.session("--model", "small", "--permission-mode", "plan")
        with mock.patch.object(move, "OPENS_WITHIN", 0.1), self.assertRaises(SourceError) as failed:
            move.here(move.look(IDENTITY))
        self.assertLess(str(failed.exception).index("Run claude agents first"), str(failed.exception).index("Only when it does not, go on by hand"))
        for part in ("no room for a session", "The conversation is saved", f"cd {self.root / 'work'} && claude --resume {IDENTITY} --name=plum --permission-mode=plan", "--model small"):
            self.assertIn(part, str(failed.exception))

    def test_a_program_that_cannot_start_after_the_end_still_leaves_a_way_forward(self):
        window = self.session()
        offer = move.look(IDENTITY)
        told = move.signal.pidfd_send_signal

        def last(handle, number):
            told(handle, number)
            self.program.chmod(0o644)

        with mock.patch.object(move.signal, "pidfd_send_signal", side_effect=last), mock.patch.object(move, "OPENS_WITHIN", 0.1), self.assertRaisesRegex(SourceError, "Run claude agents first.*go on by hand"):
            move.here(offer)
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_an_opening_that_reports_a_fault_but_worked_is_a_move(self):
        for fault in ("silent", "opens and fails"):
            with self.subTest(fault):
                (self.root / "calls").unlink(missing_ok=True)
                self.end_all()
                (self.root / fault).touch()
                self.session()
                self.assertEqual(move.here(move.look(IDENTITY)).attach_id, OPENED)
                self.assertEqual(len(self.calls()), 1)
                (self.root / fault).unlink(missing_ok=True)

    def test_a_session_that_ends_just_before_the_signal_opens_nothing(self):
        window = self.session()
        offer = move.look(IDENTITY)
        for place, fault in ((move.signal, "pidfd_send_signal"), (move.os, "pidfd_open")):
            with self.subTest(fault), mock.patch.object(place, fault, side_effect=ProcessLookupError), self.assertRaisesRegex(SourceError, "ended in the meantime.*Run claude agents first"):
                move.here(offer)
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_an_offer_that_is_no_longer_true_moves_nothing(self):
        window = self.session()
        offer = move.look(IDENTITY)
        for old in (move.replace(offer, lost=("1",)), move.replace(offer, options=("--model", "other")), move.replace(offer, mode="plan")):
            with self.subTest(old.lost), self.assertRaisesRegex(SourceError, "it changed since you read the offer"):
                move.here(old)
        self.assertIsNone(window.poll())

    def test_a_session_that_is_listed_twice_stays(self):
        window = self.session()
        self.session()
        self.assertIn("runs twice", move.look(IDENTITY).why_not)
        self.assertIsNone(window.poll())

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_a_session_in_a_sandbox_stays_in_it(self):
        window = self.session(before=("bwrap", "--dev-bind", "/", "/", "--unshare-ipc"))
        self.assertIn("it runs in a sandbox", move.look(IDENTITY).why_not)
        self.assertIsNone(window.poll())

    def test_a_process_whose_place_cannot_be_read_stays(self):
        self.session()
        own = move._spaces(os.getpid())
        for mine in (own, []):
            with self.subTest(mine=bool(mine)), mock.patch.object(move, "_spaces", side_effect=lambda pid, mine=mine: mine if pid == os.getpid() else []):
                self.assertIn("it runs in a sandbox", move.look(IDENTITY).why_not)

    def test_the_person_can_choose_a_mode_but_none_that_never_asks(self):
        window = self.session("--permission-mode", "plan")
        offer = move.look(IDENTITY)
        for mode in ("bypassPermissions", "acceptEdits", "dontAsk", "other"):
            with self.subTest(mode), self.assertRaisesRegex(SourceError, "it can go on in the mode plan or manual or auto"):
                move.here(offer, mode)
        self.assertIsNone(window.poll())
        move.here(offer, "auto")
        self.assertIn("--permission-mode=auto", self.calls()[0])

    def test_the_settings_of_the_start_stay_and_get_the_name_of_the_session(self):
        for given, expected in (('{"model": "x"}', {"model": "x", "env": {"BASICLY_TRACKER_SESSION": "plum"}}), ('{"env": {"BASICLY_TRACKER_SESSION": "fig", "A": "1"}}', {"env": {"BASICLY_TRACKER_SESSION": "plum", "A": "1"}})):
            with self.subTest(given):
                option, value, *rest = move._with_name(["--settings", given, "--model", "small"], "plum")
                self.assertEqual((option, json.loads(value), rest), ("--settings", expected, ["--model", "small"]))
        _, value = move._with_name(["--settings", '{"env": {"BASICLY_TRACKER_SESSION": "fig", "ORCH_SESSION_ID": "fig"}}'], "")
        self.assertEqual(json.loads(value), {"env": {"BASICLY_TRACKER_SESSION": "", "ORCH_SESSION_ID": ""}})
        for given in (["--settings", "settings.json"], ["--settings", "[]"], ["--settings", '{"env": 1}'], ["--settings", "{}", "--settings", "{}"], ["--append-system-prompt", "--settings"]):
            with self.subTest(given), self.assertRaises(ValueError):
                move._with_name(given, "plum")

    def test_the_offer_says_which_tracker_session_name_the_session_gets(self):
        window = self.session()
        self.assertIn("does not know its tracker session name, so it gets plum", "\n".join(move.says(move.look(IDENTITY))))
        process = [window.pid, move._began(window.pid)]
        for held, words in (("fig", "It goes on with the tracker session name fig."), ("", "It has no tracker session name and gets none."), ("plum", "")):
            with self.subTest(held):
                move.start_values._keep(IDENTITY, {"id": IDENTITY, "process": process, "has": [*process, held]})
                text = "\n".join(move.says(move.look(IDENTITY)))
                self.assertIn(words, text)
                self.assertEqual(bool(words), "tracker session name" in text)

    def test_a_command_line_that_the_program_overwrote_is_not_trusted(self):
        for line in (b"claude\0\0\0\0", b"claude", b"", b"node\0other\0"):
            with self.subTest(line), mock.patch.object(move.Path, "read_bytes", return_value=line), self.assertRaises(ValueError):
                move._words(os.getpid())

    def test_the_old_tab_stays_only_when_a_program_from_before_is_still_in_it(self):
        for before, after, stays in ((), ("late",), False), (("shell",), ("shell",), True), (("child",), (), False):
            with self.subTest(before=before, after=after):
                self.end_all()
                window = self.session()
                offer = move.look(IDENTITY)
                there = {name: subprocess.Popen(["sleep", "60"], start_new_session=True) for name in {*before, *after}}
                for process in there.values():
                    self.addCleanup(process.wait)
                    self.addCleanup(process.kill)
                shown = {window.pid: "9", **{there[name].pid: "9" for name in before}}

                def opened(_, shown=shown, there=there, before=before, after=after):
                    for name in {*before} - {*after}:
                        there[name].kill()
                        there[name].wait()
                    shown.update({there[name].pid: "9" for name in after})
                    return OPENED

                with mock.patch.object(move, "_terminal", side_effect=lambda pid, shown=shown: shown.get(pid, "0")), mock.patch.object(move, "_go_on", side_effect=opened):
                    self.assertEqual(move.here(offer).tab_stays, stays)

    def test_only_one_move_runs_at_a_time(self):
        window = self.session()
        offer = move.look(IDENTITY)
        with move._one_move(), self.assertRaisesRegex(SourceError, "another session"):
            move.here(offer)
        self.assertIsNone(window.poll())

    def test_a_running_command_is_named_and_puts_background_first(self):
        (self.root / "busy").touch()
        self.session()
        until = time.monotonic() + 10
        while not (offer := move.look(IDENTITY)).lost and time.monotonic() < until:
            time.sleep(0.05)
        self.assertEqual(offer.lost, ("1 running command or tool server of the session",))
        text = "\n".join(move.says(offer))
        self.assertLess(text.index("/background"), text.index("Move it here"))
        move.save(move.ALWAYS)
        self.assertTrue(move.asks_first(offer))

    def test_the_shell_that_waits_for_messages_is_no_command_of_the_session(self):
        program = self.root / "bin" / "steer"
        program.parent.mkdir(exist_ok=True)
        wait = "import fcntl, sys, time; held = open(sys.argv[1], 'w'); fcntl.flock(held, fcntl.LOCK_EX); time.sleep(60)"
        for busy, lost in ((False, ()), (True, ("1 running command or tool server of the session",))):
            with self.subTest(busy=busy), mock.patch.object(move.role, "programs", return_value=[str(program)]):
                if busy:
                    (self.root / "busy").touch()
                (self.root / "hook").write_text(bring.hook(str(program)))
                program.write_text(f"#!/bin/sh\nwhile [ ! -e '{self.root}/place' ]; do sleep 0.02; done\nexec {sys.executable} -c \"{wait}\" \"$(cat '{self.root}/place')\"\n")
                program.chmod(0o755)
                window = self.session()
                place = idle._place(window.pid, move._began(window.pid), idle.BRING)
                place.parent.mkdir(parents=True, exist_ok=True)
                (self.root / "next").write_text(str(place))
                self.assertEqual(move._shells(window.pid) - busy, 1)
                (self.root / "next").rename(self.root / "place")
                until = time.monotonic() + 10
                while not any(idle._holds(each.pid, place) for each in processes.tree(window.pid, processes.every())[1:]) and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertEqual(move.look(IDENTITY).lost, lost)
                os.killpg(window.pid, signal.SIGKILL)
                window.wait()
                for name in ("place", "ready"):
                    (self.root / name).unlink(missing_ok=True)
                for entry in (self.root / "listed").glob("*.json"):
                    entry.unlink()

    def test_an_idle_session_names_what_nobody_can_see_and_puts_the_move_first(self):
        self.session()
        offer = move.look(IDENTITY)
        text = "\n".join(move.says(offer))
        for part in ("did not send", "timer", "monitors", "model or the effort"):
            self.assertIn(part, text)
        self.assertLess(text.index("Move it here"), text.index("Type /background"))


class Advice(Window):
    def told(self, agent, *options, **about):
        window = self.session(*options, **about)
        self.status(window.pid, move._began(window.pid), **agent)
        text = "\n".join(move.says(move.look(IDENTITY)))
        window.kill()
        window.wait()
        return text

    def test_a_session_with_an_agent_is_not_sent_to_the_background(self):
        for about in ({}, {"status": "busy"}):
            for agent, options in (({"agent": "overseer"}, ()), ({}, ("--agent", "overseer")), ({}, ("--agent=overseer",)), ({"agent": "claude"}, ("--agent", "overseer")), ({"agent": "overseer"}, ("--worktree", "lane"))):
                with self.subTest(about=about, agent=agent, options=options):
                    text = self.told(agent, *options, **about)
                    self.assertNotIn("Type /background", text)
                    self.assertIn("Do not type /background in its window: this session was started with an agent", text)

    def test_a_session_without_an_agent_gets_the_advice(self):
        for agent, options, about in (({}, (), {}), ({"agent": "claude"}, (), {}), ({}, (), {"status": "busy"}), ({}, ("--worktree", "lane"), {}), ({}, ("--agents", "{}"), {})):
            with self.subTest(agent=agent, options=options, about=about):
                text = self.told(agent, *options, **about)
                self.assertIn("Type /background in its window", text)
                self.assertNotIn("Do not type", text)

    def test_no_advice_is_given_when_the_agent_cannot_be_known(self):
        for about in ({}, {"status": "busy"}):
            for agent in ({"agent": None}, {"agent": 1}, {"procStart": "1"}, {"sessionId": "other"}):
                with self.subTest(about=about, agent=agent):
                    self.assertNotIn("/background", self.told(agent, **about))
            for option in ("--append-system-prompt", "--system-prompt"):
                with self.subTest(about=about, option=option):
                    self.assertNotIn("/background", self.told({}, option, "You lead the others.", **about))
            with self.subTest(about=about, words="unreadable"), mock.patch.object(move, "_words", side_effect=ValueError("a command line that STEER-IT cannot read")):
                text = self.told({}, **about)
                self.assertNotIn("/background", text)
                self.assertIn("Leave it in its window" if not about else "Try again when it is idle", text)

    def test_a_session_that_was_in_the_background_does_not_move(self):
        window = self.session()
        self.job(ATTACH, "--model", "small")
        with self.assertRaisesRegex(SourceError, "would open a copy of it under another id. Leave it in its window"):
            move.here(move.look(IDENTITY))
        self.assertIsNone(window.poll())
        self.assertEqual(self.calls(), [])

    def test_a_copy_under_another_id_is_no_move(self):
        self.session()
        (self.root / "copies").touch()
        with self.assertRaisesRegex(SourceError, f"the session is {IDENTITY}, the id of the copy is copy"):
            move.here(move.look(IDENTITY))

    def test_a_change_of_the_advice_does_not_stop_the_move(self):
        window = self.session()
        offer = move.look(IDENTITY)
        self.status(window.pid, move._began(window.pid), agent="overseer")
        self.assertEqual(move.here(offer).attach_id, OPENED)


class Link(Window):
    def test_the_session_that_it_was_before_background_is_read_from_its_job(self):
        job = self.root / "home" / "jobs" / OPENED
        job.mkdir(parents=True)
        for text, before in ((json.dumps({"movedFromSessionId": IDENTITY}), IDENTITY), (json.dumps({"movedFromSessionId": None}), ""), ("[]", ""), ("{", "")):
            with self.subTest(text):
                (job / "state.json").write_text(text)
                self.assertEqual(move.came_from(OPENED), before)
        self.assertEqual((move.came_from(f"../{OPENED}"), move.came_from(""), move.came_from("none")), ("", "", ""))


class Setting(Window):
    def test_the_setting_is_ask_until_a_person_chooses_and_can_go_back(self):
        self.assertEqual(move.setting(), "ask")
        consent.save(True)
        for value in ("always", "ask"):
            move.save(value)
            self.assertEqual(move.setting(), value)
        self.assertEqual(tomllib.loads(consent.config_path().read_text()), {"read_sessions": True, "move_sessions": "ask"})
        with self.assertRaises(ValueError):
            move.save("never")
        consent.config_path().write_text("move_sessions = [")
        self.assertEqual(move.setting(), "ask")


class Command(Window):
    def said(self, *given, answer="", terminal=True):
        out, wrong = io.StringIO(), io.StringIO()
        clean = {name: "" for name in move.tracker.AGENTS}
        with mock.patch.dict(os.environ, clean), contextlib.redirect_stdout(out), contextlib.redirect_stderr(wrong), mock.patch.object(move.sys, "stdin") as typed, mock.patch("builtins.input", return_value=answer) as asked:
            for name in clean:
                os.environ.pop(name)
            typed.isatty.return_value = terminal
            code = move.run(*given)
        return code, out.getvalue(), wrong.getvalue(), asked.called

    def test_a_person_reads_the_offer_and_a_no_changes_nothing(self):
        window = self.session()
        code, out, _, asked = self.said("plum", None, answer="n")
        self.assertEqual((code, asked), (0, True))
        self.assertIn("Nothing changed", out)
        self.assertIsNone(window.poll())
        code, out, _, _ = self.said("plum", None, answer="y")
        self.assertEqual(code, 0)
        self.assertIn("steer attach plum", out)
        self.assertEqual(window.wait(5), -signal.SIGTERM)

    def test_always_moves_without_a_question(self):
        self.session()
        code, out, _, asked = self.said("plum", "always")
        self.assertEqual((code, asked), (0, False))
        self.assertIn("runs in STEER-IT now", out)

    def test_an_agent_session_cannot_move_a_session_or_change_the_setting(self):
        window = self.session()
        for name in move.tracker.AGENTS:
            with self.subTest(name), mock.patch.dict(os.environ, {name: "1"}), mock.patch.object(move.sys, "stdin") as typed, contextlib.redirect_stderr(io.StringIO()) as wrong:
                typed.isatty.return_value = True
                self.assertEqual(move.run("plum", "always"), 1)
                self.assertIn("only a person in a terminal", wrong.getvalue())
        self.assertEqual(self.said("plum", "always", terminal=False)[0], 1)
        self.assertEqual(move.setting(), "ask")
        self.assertIsNone(window.poll())


if __name__ == "__main__":
    unittest.main()
