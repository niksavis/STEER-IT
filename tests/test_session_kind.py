import fcntl
import json
import os
import pty
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, copilot, herdr, needs, privacy
from steer_it.session import Call, Group, Kind, Latest, Session, on_terminal

HOLDER = "import fcntl, sys, time\nfiles = [open(path, 'w') for path in sys.argv[2:]]\nfor file in files:\n    fcntl.flock(file, fcntl.LOCK_EX)\nprint('held', flush=True)\ntime.sleep(120)\n"


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("state", "run", "config"):
            (self.root / name).mkdir()
        variables = {"XDG_CONFIG_HOME": str(self.root / "config"), "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"), "CLAUDE_CONFIG_DIR": str(self.root / "claude"), "CODEX_HOME": str(self.root / "codex"), "COPILOT_HOME": str(self.root / "copilot")}
        patched = mock.patch.dict(os.environ, variables)
        patched.start()
        self.addCleanup(patched.stop)
        for name in ("HERDR_ENV", "NO_COLOR"):
            os.environ.pop(name, None)

    def reads_sessions(self, answer):
        (self.root / "config" / "steer-it").mkdir(exist_ok=True)
        (self.root / "config" / "steer-it" / "config.toml").write_text(f"read_sessions = {'true' if answer else 'false'}\nread_answers = {'true' if answer else 'false'}\n")

    def process(self, *locks, terminal, marker="copilot", tab=""):
        if terminal:
            control, stdin = pty.openpty()
            self.addCleanup(os.close, control)
        else:
            stdin = subprocess.DEVNULL
        environment = {**os.environ, **({"HERDR_TAB_ID": tab} if tab else {})}
        process = subprocess.Popen([sys.executable, "-c", HOLDER, marker, *map(str, locks)], stdin=stdin, stdout=subprocess.PIPE, text=True, env=environment)
        if terminal:
            os.close(stdin)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)
        self.assertEqual(process.stdout.readline().strip(), "held")
        return process.pid


class Terminal(Folder):
    def test_a_process_whose_input_is_a_terminal_runs_on_a_terminal(self):
        self.assertTrue(on_terminal(self.process(terminal=True)))

    def test_a_process_without_a_terminal_or_without_a_process_is_not_on_a_terminal(self):
        self.assertFalse(on_terminal(self.process(terminal=False)))
        self.assertFalse(on_terminal(None))
        self.assertFalse(on_terminal(4194305))


class ClaudeKinds(Folder):
    def kinds(self, entries, saved):
        (self.root / "claude" / "sessions").mkdir(parents=True)
        for pid, about in saved.items():
            (self.root / "claude" / "sessions" / f"{pid}.json").write_text(json.dumps(about))
        with mock.patch.object(claude, "_entries", return_value=entries):
            return {session.name: (session.kind, session.parent) for session in claude.read()}

    def entry(self, name, pid, kind):
        return {"name": name, "pid": pid, "sessionId": f"id-{name}", "kind": kind, "status": "idle", "cwd": "/work/orchard"}

    def test_each_kind_comes_from_the_agents_list_and_the_saved_session(self):
        entries = [self.entry("fig", 101, "interactive"), self.entry("lime", 102, "background"), self.entry("kiwi", 103, "interactive"), self.entry("plum", 104, "interactive"), self.entry("pear", 105, "interactive"), self.entry("quince", 106, "interactive")]
        saved = {
            101: {"sessionId": "id-fig", "kind": "interactive", "entrypoint": "cli"},
            103: {"sessionId": "id-kiwi", "kind": "interactive", "entrypoint": "sdk-cli"},
            105: {"sessionId": "id-other", "kind": "interactive", "entrypoint": "cli"},
            106: {"sessionId": "id-quince", "kind": "bg", "entrypoint": "cli"},
        }
        self.assertEqual(
            self.kinds(entries, saved),
            {
                "fig": (Kind.WINDOW, ""),
                "lime": (Kind.BACKGROUND, ""),
                "kiwi": (Kind.RUN, ""),
                "plum": (Kind.UNKNOWN, ""),
                "pear": (Kind.UNKNOWN, ""),
                "quince": (Kind.BACKGROUND, ""),
            },
        )


class Reasons(Folder):
    def reason(self, waiting: str, *calls: tuple[str, str, dict], answered: tuple[str, ...] = (), allowed: bool = True) -> str:
        config = self.root / "reasons"
        (config / "projects" / "orchard").mkdir(parents=True, exist_ok=True)
        records = [{"type": "user", "message": {"content": "write the prices"}}]
        records += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": name, "name": tool, "input": given}]}} for name, tool, given in calls]
        records += [{"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": name}]}} for name in answered]
        (config / "projects" / "orchard" / "id-fig.jsonl").write_text("\n".join(json.dumps(record) for record in records))
        entry = {"name": "fig", "pid": 101, "sessionId": "id-fig", "kind": "interactive", "status": "waiting", "waitingFor": waiting, "cwd": "/work/orchard"}
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}), mock.patch.object(claude.consent, "read_sessions", return_value=allowed), mock.patch.object(claude.consent, "read_answers", return_value=allowed):
            return claude._session(entry, {}, set()).open_call

    def test_a_permission_prompt_names_the_call_that_waits(self):
        run, edit = ("a", "Bash", {"command": "python3 prices.py --apply", "description": "Write"}), ("b", "Edit", {"file_path": "/work/orchard/prices.py"})
        self.assertEqual(self.reason("permission prompt", run), "permission to run: python3 prices.py --apply")
        self.assertEqual(self.reason("permission prompt", run, edit, answered=("a",)), "permission for Edit: /work/orchard/prices.py")

    def test_two_open_calls_are_both_named_because_either_can_be_the_one(self):
        said = self.reason("permission prompt", ("a", "Bash", {"command": "make check"}), ("b", "Bash", {"command": "make install"}))
        self.assertEqual(said, "permission for one of 2 calls: run: make check; run: make install")

    def test_a_call_that_carries_others_is_not_named_as_the_one_that_waits(self):
        self.assertEqual(self.reason("permission prompt", ("a", "Agent", {"description": "review the change"})), "permission prompt inside Agent: review the change")

    def test_a_question_is_shown_in_its_own_words(self):
        self.assertEqual(self.reason("input needed", ("a", "AskUserQuestion", {"questions": [{"question": "North or south?"}]})), "North or south?")

    def test_without_consent_or_an_open_call_the_reason_stays(self):
        run = ("a", "Bash", {"command": "make check"})
        self.assertEqual(self.reason("permission prompt", run, allowed=False), "")
        self.assertEqual(self.reason("permission prompt", run, answered=("a",)), "")

    def test_a_token_in_the_command_is_masked(self):
        token = "ab12" * 8
        said = self.reason("permission prompt", ("a", "Bash", {"command": f"curl -H 'Authorization: Bearer {token}' localhost"}))
        self.assertIn("permission to run: curl", said)
        self.assertNotIn(token, said)

    def test_only_the_cockpit_shows_the_open_call(self):
        session = Session(Group.WAITING, "claude", "fig", "orchard", "permission prompt", None, open_call="permission to run: make install")
        self.assertNotIn("make install", needs.report([session], 0.0, 200))
        self.assertNotIn("make install", repr(session))
        readers = {path.name for path in Path(claude.__file__).parent.glob("*.py") if re.search(r"session\.open_call\b", path.read_text(encoding="utf-8"))}
        self.assertEqual(readers, {"cockpit.py", "team.py"})


class LastAnswerAndCalls(Folder):
    def records(self, name, *records):
        folder = self.root / "claude" / "projects" / "orchard"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.jsonl").write_text("\n".join(json.dumps({"timestamp": f"2030-01-01T10:00:{second:02}Z", "type": kind, "message": {"content": blocks}, **more}) for second, kind, blocks, more in records))

    def call(self, second, name, tool, given, **more):
        return second, "assistant", [{"type": "tool_use", "id": name, "name": tool, "input": given}], more

    def end(self, second, name):
        return second, "user", [{"type": "tool_result", "tool_use_id": name, "content": "the text of the file"}], {}

    def answer(self, second, text):
        return second, "assistant", [{"type": "text", "text": text}], {}

    def session(self, name, **more):
        return Session(Group.WORKING, "claude", name, "orchard", "works", None, id=name, **more)

    def test_the_last_lines_of_the_last_answer_and_the_calls_with_their_times(self):
        self.reads_sessions(True)
        self.records(
            "fig",
            self.answer(1, "An older answer"),
            self.call(2, "a", "Read", {"file_path": "/work/orchard/prices.py"}),
            self.end(5, "a"),
            self.answer(6, "## The bill\n\nIt has **two** pages."),
            self.call(7, "b", "Bash", {"command": "make check", "description": "Run the tests"}),
        )
        (session,) = claude.with_latest([self.session("fig")])
        self.assertEqual(session.latest.said, ("The bill", "It has two pages."))
        self.assertEqual([(call.text, call.took) for call in session.latest.calls], [("Bash: Run the tests", None), ("Read: prices.py", 3.0)])
        self.assertEqual(session.latest.calls[0].at - session.latest.said_at, 1.0)

    def test_without_consent_or_with_a_fourth_session_nothing_is_read(self):
        self.records("fig", self.answer(1, "The bill has two pages."))
        self.assertIsNone(claude.with_latest([self.session("fig")])[0].latest)
        self.reads_sessions(True)
        ended = replace(self.session("old"), group=Group.STOPPED)
        three = [self.session(name) for name in ("fig", "plum", "pear")]
        self.assertIsNotNone(claude.with_latest([*three, ended])[0].latest)
        read = claude.with_latest([*three, self.session("lime")])
        self.assertEqual([session.latest for session in read], [None] * 4)

    def test_the_answer_to_the_old_question_does_not_allow_the_last_answer_and_calls(self):
        self.reads_sessions(True)
        (self.root / "config" / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        self.records("fig", self.answer(1, "The bill has two pages."))
        self.assertIsNone(claude.with_latest([self.session("fig")])[0].latest)

    def test_a_token_in_an_answer_or_a_call_is_masked(self):
        token = "ab12" * 8
        self.reads_sessions(True)
        self.records("fig", self.answer(1, f"I used Authorization: Bearer {token}"), self.call(2, "a", "Bash", {"command": f"curl -H 'Authorization: Bearer {token}' localhost"}))
        self.assertNotIn(token, str(claude.with_latest([self.session("fig")])[0].latest))

    def test_only_the_cockpit_shows_the_last_answer_and_calls(self):
        session = self.session("fig", latest=Latest(("The bill has two pages.",), 1.0, (Call("Bash: Run the tests", 2.0),)))
        self.assertNotIn("two pages", needs.report([session], 0.0, 200) + repr(session))
        readers = {path.name for path in Path(claude.__file__).parent.glob("*.py") if re.search(r"session\.latest\b", path.read_text(encoding="utf-8"))}
        self.assertEqual(readers, {"spotlight.py"})


class CodexKinds(Folder):
    def thread(self, thread, **start):
        home = self.root / "codex"
        (home / "thread-writer-locks").mkdir(parents=True, exist_ok=True)
        (home / "sessions").mkdir(exist_ok=True)
        (home / "sessions" / f"rollout-2030-{thread}.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/work/orchard", **start}}))
        lock = home / "thread-writer-locks" / f"{thread}.lock"
        lock.touch()
        return lock

    def test_a_thread_is_started_by_its_parent_runs_in_the_background_or_on_a_terminal_or_is_unknown(self):
        self.reads_sessions(True)
        with_terminal = [self.thread("lead", source="cli"), self.thread("helper", thread_source="subagent", parent_thread_id="lead", agent_nickname="Darwin"), self.thread("batch", source="exec")]
        self.process(*with_terminal, terminal=True)
        self.process(self.thread("quiet", source="cli"), terminal=False)
        (self.root / "codex" / "session_index.jsonl").write_text(json.dumps({"id": "lead", "thread_name": "orchard-lead"}))
        found = {session.name: (session.kind, session.parent) for session in codex.read()}
        self.assertEqual(
            found,
            {"orchard-lead": (Kind.WINDOW, ""), "Darwin": (Kind.STARTED, "orchard-lead"), "batch": (Kind.BACKGROUND, ""), "quiet": (Kind.UNKNOWN, "")},
        )


    def test_without_reading_session_files_only_a_lone_thread_on_a_terminal_is_a_window(self):
        self.reads_sessions(False)
        self.process(self.thread("lead", source="cli"), self.thread("helper", thread_source="subagent", parent_thread_id="lead"), self.thread("batch", source="exec"), terminal=True)
        self.process(self.thread("solo", source="cli"), terminal=True)
        self.process(self.thread("quiet", source="cli"), terminal=False)
        found = {session.name: (session.kind, session.parent) for session in codex.read()}
        self.assertEqual(found, {"lead": (Kind.UNKNOWN, ""), "helper": (Kind.UNKNOWN, ""), "batch": (Kind.UNKNOWN, ""), "solo": (Kind.WINDOW, ""), "quiet": (Kind.UNKNOWN, "")})

    def test_without_reading_session_files_a_herdr_tab_goes_only_to_a_lone_thread(self):
        self.reads_sessions(False)
        self.process(self.thread("lead"), self.thread("helper"), terminal=True, marker="--no-daemon", tab="w1:t9")
        self.process(self.thread("solo"), terminal=True, marker="--no-daemon", tab="w1:t5")
        self.assertEqual(codex.tabs(), {"w1:t5": "solo"})

    def test_a_thread_that_codex_did_not_save_is_hidden_beside_a_saved_one_of_the_same_process(self):
        for answer in (True, False):
            with self.subTest(reads_sessions=answer):
                self.reads_sessions(answer)
                self.assertEqual(self.found_beside(f"lead{answer}", f"naming{answer}"), {f"lead{answer}": Kind.WINDOW})

    def test_threads_that_codex_did_not_save_stay_visible_without_a_saved_one_in_their_process(self):
        self.reads_sessions(True)
        self.process(self.thread("lead", source="cli"), terminal=True)
        self.process(self.unsaved("new"), terminal=True)
        self.process(self.unsaved("first"), self.unsaved("second"), terminal=True)
        self.assertEqual({session.name for session in codex.read()}, {"lead", "new", "first", "second"})

    def test_the_conversation_that_codex_opened_last_is_the_one_with_the_newest_lock(self):
        self.reads_sessions(True)
        self.locked_at(first=10, second=30, third=20)
        self.assertEqual(codex.opened_last(["first", "second", "third"]), ("second", ("third", "first")))

    def test_no_conversation_counts_as_the_last_one_when_a_time_or_a_kind_is_not_known(self):
        self.reads_sessions(True)
        self.locked_at(first=30, second=30, third=20)
        self.assertEqual(codex.opened_last(["first", "second", "third"]), ("", ("first", "second", "third")))
        self.locked_at(first=10, second=20)
        (self.root / "codex" / "thread-writer-locks" / "second.lock").unlink()
        self.assertEqual(codex.opened_last(["first", "second"]), ("", ("first", "second")))
        self.locked_at(first=20, second=10)
        (self.root / "codex" / "sessions" / "rollout-2030-second.jsonl").write_text("{")
        self.assertEqual(codex.opened_last(["first", "second"]), ("", ("first", "second")))
        self.locked_at(first=20, second=10)
        self.reads_sessions(False)
        self.assertEqual(codex.opened_last(["first", "second"]), ("", ("first", "second")))

    def test_helpers_never_count_as_the_last_conversation(self):
        self.reads_sessions(True)
        self.locked_at(lead=10)
        for name, about in (("helper", {"thread_source": "subagent"}), ("command", {"source": "exec"})):
            os.utime(self.thread(name, **about), (90, 90))
            self.assertEqual(codex.opened_last(["lead", name]), ("lead", ()))
            self.assertEqual(codex.opened_last([name]), ("", ()))

    def locked_at(self, **times):
        for thread, at in times.items():
            os.utime(self.thread(thread, source="cli"), (at, at))

    def unsaved(self, thread):
        lock = self.thread(thread)
        (self.root / "codex" / "sessions" / f"rollout-2030-{thread}.jsonl").unlink()
        return lock

    def found_beside(self, saved, unsaved):
        self.process(self.thread(saved, source="cli"), self.unsaved(unsaved), terminal=True, marker="--no-daemon", tab=f"w1:{saved}")
        self.assertEqual(codex.tabs()[f"w1:{saved}"], saved)
        return {session.name: session.kind for session in codex.read() if session.name in (saved, unsaved)}

    def test_the_herdr_tab_of_a_codex_process_names_the_parent_and_not_a_thread_that_it_started(self):
        self.reads_sessions(True)
        helpers = [self.thread(f"{letter}-helper", thread_source="subagent", parent_thread_id="lead") for letter in "abyz"]
        self.process(self.thread("lead", source="cli"), *helpers, terminal=True, marker="--no-daemon", tab="w1:t9")
        self.assertEqual(codex.tabs(), {"w1:t9": "lead"})


class CopilotKinds(Folder):
    def session(self, name, pid):
        folder = self.root / "copilot" / "session-state" / name
        folder.mkdir(parents=True)
        (folder / f"inuse.{pid}.lock").write_text(str(pid))
        (folder / "workspace.yaml").write_text(f"id: 1\nname: {name}\ncwd: /work/orchard\n")
        (folder / "events.jsonl").write_text("")

    def test_a_session_on_a_terminal_is_a_window_and_one_without_is_unknown_also_without_reading_session_files(self):
        self.session("fig", self.process(terminal=True))
        self.session("lime", self.process(terminal=False))
        for answer in (True, False):
            with self.subTest(reads_sessions=answer):
                self.reads_sessions(answer)
                self.assertEqual({session.id: session.kind for session in copilot.read()}, {"fig": Kind.WINDOW, "lime": Kind.UNKNOWN})


class HerdrKinds(Folder):
    def test_a_session_in_a_herdr_tab_is_a_window_and_keeps_a_known_parent(self):
        agents = [{"agent": "codex", "tab_id": "t1", "agent_session": {"value": "fig"}}, {"agent": "codex", "tab_id": "t2", "agent_session": {"value": "lime"}}]
        answers = {("agent", "list"): {"agents": agents}, ("tab", "list"): {"tabs": [{"tab_id": "t1", "label": "fig"}, {"tab_id": "t2", "label": "lime"}]}}
        sessions = [Session(Group.IDLE, "codex", name, "orchard", "", None, id=name, kind=kind, parent=parent) for name, kind, parent in (("fig", Kind.UNKNOWN, ""), ("lime", Kind.STARTED, "lead"), ("kiwi", Kind.UNKNOWN, ""))]
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}), mock.patch.object(herdr, "_ask", side_effect=lambda *asked, **_: answers[asked]):
            found = {session.name: (session.kind, session.parent) for session in herdr.with_waiting(sessions, "codex")}
        self.assertEqual(found, {"fig": (Kind.WINDOW, ""), "lime": (Kind.STARTED, "lead"), "kiwi": (Kind.UNKNOWN, "")})


    def test_a_session_gets_only_the_pane_that_is_surely_its_own(self):
        def agent(tab, pane, name):
            return {"agent": "codex", "tab_id": tab, "pane_id": pane, **({"agent_session": {"value": name}} if name else {})}

        saved = [herdr.Tab("t1", "pear", "codex")]
        cases = {
            "its own id": ([agent("t1", "p1", "thread-1")], "pear", "p1"),
            "the saved tab": ([agent("t1", "p1", "")], "pear", "p1"),
            "a tab that has another label now": ([agent("t1", "p1", "")], "garden", ""),
            "a tab with the session of another": ([agent("t1", "p1", "thread-9")], "pear", ""),
            "two agents in the saved tab": ([agent("t1", "p1", ""), agent("t1", "p2", "")], "pear", ""),
            "its own id beside another agent": ([agent("t1", "p1", "thread-1"), agent("t1", "p2", "")], "pear", "p1"),
        }
        session = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="thread-1")
        for name, (agents, label, pane) in cases.items():
            answers = {("agent", "list"): {"agents": agents}, ("tab", "list"): {"tabs": [{"tab_id": "t1", "label": label}]}}
            with self.subTest(name=name), mock.patch.dict(os.environ, {"HERDR_ENV": "1"}), mock.patch.object(herdr, "_tabs", return_value=saved), mock.patch.object(herdr, "_ask", side_effect=lambda *asked, **_: answers[asked]):
                (found,) = herdr.with_waiting([session], "codex", {"t1": "thread-1"} if name.startswith("its own id") else None)
                self.assertEqual(found.pane, pane)


class HiddenParent(Folder):
    def test_a_hidden_codex_session_hides_the_name_of_its_parent(self):
        session = Session(Group.IDLE, "codex", "helper", "orchard", "", None, id="helper", kind=Kind.STARTED, parent="orchard-lead")
        with mock.patch.dict(os.environ, {"TMUX": "/tmp/tmux"}):
            shown, _ = privacy.hide([session])
        self.assertEqual((shown[0].kind, shown[0].parent), (Kind.STARTED, ""))


if __name__ == "__main__":
    unittest.main()
