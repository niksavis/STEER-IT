import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from steer_it import consent, move
from steer_it.session import SourceError

IDENTITY = "11111111-2222-4333-8444-555555555555"
PROGRAM = '''#!%s
import json, os, signal, subprocess, sys, time
from pathlib import Path
root = Path(%r)
words = sys.argv[1:]
def saved():
    return [json.loads(path.read_text()) for path in sorted((root / "listed").glob("*.json"))]
def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False
if words[:2] == ["agents", "--json"]:
    print(json.dumps([entry for entry in saved() if alive(entry["pid"])]))
elif words[:1] == ["--bg"]:
    with (root / "calls").open("a") as calls:
        calls.write(json.dumps([os.getcwd(), *words]) + "\\n")
    if (root / "refuses").exists():
        sys.exit("no room for a session")
    identity = words[words.index("--resume") + 1]
    if any(entry["sessionId"] == identity and alive(entry["pid"]) for entry in saved()):
        (root / "copy").touch()
        identity = "copy"
    child = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    entry = {"pid": child.pid, "id": "abcd1234", "sessionId": identity, "kind": "background", "status": "idle", "cwd": os.getcwd()}
    (root / "listed" / f"{child.pid}.json").write_text(json.dumps(entry))
else:
    if (root / "deaf").exists():
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (root / "ready").touch()
    if (root / "busy").exists():
        subprocess.run(["sh", "-c", "sleep 60; true"])
    time.sleep(60)
'''


class Window(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("bin", "listed", "home/sessions", "work", "run"):
            (self.root / name).mkdir(parents=True)
        self.program = self.root / "bin" / "claude"
        self.program.write_text(PROGRAM % (sys.executable, str(self.root)))
        self.program.chmod(0o755)
        changes = {"PATH": f"{self.root / 'bin'}:/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(self.root / "home"), "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_RUNTIME_DIR": str(self.root / "run")}
        patch = mock.patch.dict(os.environ, changes)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.end_all)

    def end_all(self):
        for path in (self.root / "listed").glob("*.json"):
            with contextlib.suppress(OSError):
                os.killpg(int(path.stem), signal.SIGKILL)

    def session(self, *options, **about):
        window = subprocess.Popen([str(self.program), *options], cwd=self.root / "work", start_new_session=True)
        self.addCleanup(window.wait)
        self.addCleanup(window.kill)
        until = time.monotonic() + 10
        while not (self.root / "ready").exists() and time.monotonic() < until:
            time.sleep(0.01)
        entry = {"pid": window.pid, "sessionId": IDENTITY, "name": "plum", "kind": "interactive", "status": "idle", "cwd": str(self.root / "work")} | about
        (self.root / "listed" / f"{window.pid}.json").write_text(json.dumps(entry))
        self.status(window.pid, move._began(window.pid))
        return window

    def status(self, pid, began):
        (self.root / "home" / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": IDENTITY, "procStart": began}))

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
        self.assertEqual((moved.id, moved.name, moved.attach_id, moved.tab_stays), (IDENTITY, "plum", "abcd1234", False))
        folder, *words = self.calls()[0]
        self.assertEqual(folder, str(self.root / "work"))
        settings = next(word for word in words if word.startswith("--settings="))
        words.remove(settings)
        self.assertEqual(json.loads(settings.partition("=")[2]), {"env": {"BASICLY_TRACKER_SESSION": "plum"}})
        self.assertEqual(words, ["--bg", "--resume", IDENTITY, "--name=plum", "--permission-mode=plan", "--model", "small", "--effort", "high", "--add-dir", "one", "two"])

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
        self.assertFalse(any("skip" in word or "auto" in word for word in self.calls()[0]))

    def test_an_option_that_cannot_come_along_stops_the_move(self):
        window = self.session("--worktree", "lane")
        offer = move.look(IDENTITY)
        self.assertIn("--worktree", offer.why_not)
        self.assertIn("/background", offer.why_not)
        with self.assertRaisesRegex(SourceError, "did not move"):
            move.here(offer)
        self.assertIsNone(window.poll())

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
        with self.assertRaises(SourceError) as failed:
            move.here(move.look(IDENTITY))
        for part in ("no room for a session", "The conversation is saved", f"cd {self.root / 'work'} && claude --resume {IDENTITY} --name=plum --permission-mode=plan", "--model small"):
            self.assertIn(part, str(failed.exception))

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
        self.assertEqual(offer.lost, ("1 running command of the session",))
        text = "\n".join(move.says(offer))
        self.assertLess(text.index("/background"), text.index("Move it here"))
        move.save(move.ALWAYS)
        self.assertTrue(move.asks_first(offer))

    def test_an_idle_session_names_what_nobody_can_see_and_puts_the_move_first(self):
        self.session()
        offer = move.look(IDENTITY)
        text = "\n".join(move.says(offer))
        for part in ("did not send", "timer", "monitors", "model or the effort"):
            self.assertIn(part, text)
        self.assertLess(text.index("Move it here"), text.index("Type /background"))


class Link(Window):
    def test_the_session_that_it_was_before_background_is_read_from_its_job(self):
        job = self.root / "home" / "jobs" / "abcd1234"
        job.mkdir(parents=True)
        for text, before in ((json.dumps({"movedFromSessionId": IDENTITY}), IDENTITY), (json.dumps({"movedFromSessionId": None}), ""), ("[]", ""), ("{", "")):
            with self.subTest(text):
                (job / "state.json").write_text(text)
                self.assertEqual(move.came_from("abcd1234"), before)
        self.assertEqual((move.came_from("../abcd1234"), move.came_from(""), move.came_from("none")), ("", "", ""))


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
