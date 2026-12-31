import contextlib
import io
import json
import os
import pty
import re
import socket
import subprocess
import tempfile
import termios
import threading
import unittest
from pathlib import Path
from unittest import mock

from steer_it import asked, claude, cockpit_page, cockpit_print, cockpit_turn, cockpit_words as words, codex, controls, copilot, goal_yes, half_way, held, needs, person_box, session, state, watch
from tests import test_cockpit_change, test_cockpit_state, test_cockpit_tab, test_held, test_person_box
from tests.test_caller import STEER
from tests.test_engine import wait_until
from tests.test_move import NAME


class APrintedPage(test_cockpit_state.InAWorkspace):
    leads, crowd, says, opens, screen = (getattr(test_cockpit_change.Change, name) for name in ("leads", "crowd", "says", "opens", "screen"))

    def prints(self, agent, page, size):
        text, code = agent.run(*STEER, "cockpit", "read", "--page", page, "--size", size)
        self.assertEqual(text.count("\n"), 1, text)
        told = json.loads(text)
        self.assertEqual((told["version"], told["action"], told["page"], code), (1, "read", page, 1 if told["code"] else 0))
        return told

    def test_each_page_has_the_asked_size_and_the_open_cockpit_keeps_its_box_its_session_and_the_typed_text(self):
        self.leads()
        self.crowd(3)
        cockpit = self.opens(40, 140)
        cockpit.press("\x1b[B")
        self.until(lambda: (self.screen()["chosen"] or {}).get("number") == 2, "no other session is selected")
        cockpit.press("s")
        self.until(lambda: self.screen()["box"] == "panel", "the panel stays closed")
        cockpit.press("\t\ttypedbefore")
        self.until(lambda: b"typedbefore" in cockpit.shown, "the text does not show")
        before = self.screen()
        for page, columns, rows in (("cards", 150, 46), ("board", 200, 50), ("goals", 100, 30)):
            with self.subTest(page):
                told = self.prints(self.lead, page, f"{columns}x{rows}")
                self.assertEqual((told["code"], told["size"], len(told["lines"])), (None, {"columns": columns, "rows": rows}, rows))
                self.assertLessEqual(max(map(len, told["lines"])), columns)
                self.assertIn("GOALS AND TASKS" if page == "goals" else "tree-2", "\n".join(told["lines"]))
        self.assertEqual({**self.screen(), "at": 0}, {**before, "at": 0})
        count = len(cockpit.shown)
        termios.tcsetwinsize(cockpit.reader, (41, 140))
        self.until(lambda: b"typedbefore" in cockpit.shown[count:], "the typed text is gone")

    def test_a_page_prints_without_a_cockpit_writes_no_file_and_shows_no_secret(self):
        self.leads()
        self.crowd(2)
        self.says("tree-1", status="waiting", waitingFor="permission prompt password=hunter2")
        self.says("tree-0", status="waiting", waitingFor="password=hunter2")
        before = self.files()
        for page, size in (("cards", "150x46"), ("board", "150x34"), ("goals", "72x18")):
            with self.subTest(page):
                told = self.prints(self.lead, page, size)
                self.assertIsNone(told["code"], told)
                self.assertNotIn("hunter2", json.dumps(told))
                self.assertNotIn("\x1b", "".join(told["lines"]))
        self.assertEqual(self.files(), before)
        self.assertFalse(self.folder.exists())

    def test_a_session_whose_call_the_gate_holds_waits_and_the_command_does_not_show(self):
        self.leads()
        self.crowd(2)
        self.assertNotIn("asks you", "\n".join(self.prints(self.lead, "board", "200x50")["lines"]))
        self.gate({"pending": [test_held.entry("1", "water password=hunter2", "id-tree-1")]})
        for page, size in (("cards", "150x46"), ("board", "200x50")):
            with self.subTest(page):
                told = self.prints(self.lead, page, size)
                self.assertIn("tree-1 asks you", "\n".join(told["lines"]))
                self.assertNotRegex(json.dumps(told), "water|hunter2")

    def gate(self, answer):
        folder = self.root / "run/steer-it-verifier"
        folder.mkdir(mode=0o700, exist_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(folder / "socket"))
        listener.listen()

        def answers():
            with contextlib.suppress(OSError):
                while True:
                    caller, _ = listener.accept()
                    with caller, caller.makefile("rb") as asked_for:
                        asked_for.readline()
                        caller.sendall(json.dumps(answer).encode() + b"\n")

        threading.Thread(target=answers, daemon=True).start()

    def files(self):
        return {str(path): path.read_bytes() for name in ("state", "config", "run") for path in (self.root / name).rglob("*") if path.is_file()}

    def test_a_worker_and_a_program_without_a_person_get_no_page_and_a_person_gets_it(self):
        self.leads()
        worker = test_cockpit_state.Agent(self, "worker")
        told = self.prints(worker, "goals", "100x30")
        self.assertEqual((told["code"], told["lines"], told["refused"], told["next"]), (words.ONLY, None, "only-a-person", controls.PERSON))
        done = self.by_a_person(*STEER, "cockpit", "read", "--page", "goals", "--size", "100x30")
        self.assertEqual((done.returncode, len(json.loads(done.stdout)["lines"])), (0, 30))

    def test_a_codex_and_a_copilot_session_get_no_page(self):
        self.leads()
        for tool, variables in (("codex", {"CODEX_THREAD_ID": "x"}), ("copilot", {"COPILOT_AGENT_SESSION_ID": "x"})):
            with self.subTest(tool):
                told = self.prints(test_cockpit_state.Agent(self, tool, tool=tool, **variables), "goals", "100x30")
                self.assertEqual((told["code"], told["lines"], told["refused"], told["next"]), (words.CODEX, None, "only-a-person", controls.PERSON))

    def test_the_goals_outside_a_workspace_name_the_command_that_makes_one(self):
        (self.root / ".steer-it/workspace.toml").unlink()
        done = self.by_a_person(*STEER, "cockpit", "read", "--page", "goals", "--size", "100x30")
        told = json.loads(done.stdout)
        self.assertEqual((done.returncode, told["code"], told["lines"], told["next"]), (1, words.NO_WORKSPACE, None, "steer setup FOLDER"))

    def test_an_empty_board_says_so(self):
        done = self.by_a_person(*STEER, "cockpit", "read", "--page", "board", "--size", "200x50")
        told = json.loads(done.stdout)
        self.assertEqual((done.returncode, told["code"], told["lines"]), (1, words.EMPTY, None))


class InFrontOfATab(test_cockpit_tab.TabOfASession):
    vars().update(dict.fromkeys(name for name in dir(test_cockpit_tab.TabOfASession) if name.startswith("test_")))

    def test_a_person_in_a_tab_of_a_session_keeps_it_and_the_typed_text_while_a_page_prints(self):
        self.opens()
        self.draws("half a thought")
        ours, its = pty.openpty()
        self.addCleanup(os.close, ours)
        termios.tcsetwinsize(its, (40, 140))
        client = subprocess.Popen(["tmux", "-S", str(self.hosting.socket), "attach-session"], stdin=its, stdout=its, stderr=its, env=os.environ | {"TERM": "xterm-256color"})
        self.addCleanup(client.wait, 10)
        self.addCleanup(client.kill)
        os.close(its)
        wait_until(self.hosting.attached, "the terminal of the person")
        self.hosting.tmux("select-window", "-t", self.handle)
        wait_until(lambda: self.hosting.shown() == self.handle and "half a thought" in self.text(self.handle), "the tab in front")
        before = self.stands()
        for page, size in (("cards", "150x46"), ("board", "200x50")):
            with self.subTest(page):
                with contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(cockpit_page.read(None, page, size), 0)
                told = json.loads(said.getvalue())
                self.assertEqual((told["code"], len(told["lines"])), (None, told["size"]["rows"]))
                self.assertIn(NAME, "\n".join(told["lines"]))
        self.assertEqual(self.stands(), before)

    def stands(self):
        return self.hosting.shown(), self.hosting.viewers(), self.keys(), self.taken(), self.text(self.handle), self.asks_tmux("#{window_width}x#{window_height}")


class ALookAtTheSessions(test_person_box.Store):
    def setUp(self):
        super().setUp()
        memory = self.enterContext(tempfile.TemporaryDirectory(dir="/dev/shm"))
        self.enterContext(mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": memory}))
        self.request = asked.folder() / "1.json"
        self.request.write_text(json.dumps({"session": "c-1", "tool": "Bash", "text": "water trees"}))
        self.note = state.state_folder() / half_way.FOLDER / "plum.json"
        self.note.parent.mkdir(parents=True)
        self.note.write_text(json.dumps(half_way.note("c-1", "plum", "/work", [1, "1"]) | {"by": None}))
        self.box = person_box.begin("codex", "") / person_box.ABOUT
        self.thread = session.Session(session.Group.IDLE, "codex", "fig", "/work", "", None, id=test_person_box.THREAD, kind=session.Kind.WINDOW)

    def stands(self):
        return {str(path): path.read_bytes() for top in (state.state_folder(), asked.folder()) for path in top.rglob("*") if path.is_file()}

    def looks(self, **how):
        with (
            mock.patch.object(claude, "_entries", return_value=[]), mock.patch.object(claude, "running", return_value=None), mock.patch.object(half_way, "worked_after", return_value=True),
            mock.patch.object(codex, "_running", return_value={self.thread: 999_999}), mock.patch.object(codex.lifecycle, "ancestors", return_value=[os.getpid()]),
            mock.patch.object(copilot, "read", return_value=[]),
        ):
            return needs.collect(needs.TOOLS, every=True, **how)

    def test_a_look_that_only_reads_lists_the_same_sessions_and_leaves_each_file(self):
        before = self.stands()
        listed = self.looks(only_reads=True)
        self.assertEqual([each.name for each in listed[0]], ["fig"])
        self.assertEqual(self.stands(), before)
        self.assertEqual(self.looks(), listed)
        self.assertFalse(self.request.exists() or self.note.exists())
        self.assertEqual(person_box.conversations(self.box.parent.name), [test_person_box.THREAD])

    def test_a_printed_page_only_reads_the_sessions(self):
        with mock.patch.object(needs, "collect", side_effect=session.SourceError("no list")) as collect, mock.patch.object(cockpit_print.cockpit_tab, "allowed"):
            self.assertEqual(cockpit_print.drawn("board", 200, 50), {"code": words.NO_LIST})
        collect.assert_called_once_with(needs.TOOLS, every=True, only_reads=True)

    def test_a_gate_that_gives_no_answer_is_not_a_gate_without_a_call(self):
        for entries, found in ((None, None), ([], {}), (["damaged", {"id": "2"}], {})):
            with self.subTest(entries), mock.patch.object(held.verifier, "open_calls", return_value=entries):
                self.assertEqual(held.looked(), found)

    def test_a_note_shows_no_secret_and_the_kept_choices_count(self):
        views = []
        draw = cockpit_print.scene.draw
        with (
            mock.patch.object(needs, "collect", return_value=([self.thread], ["Codex: password=hunter2 \x1b[31mred"])), mock.patch.object(cockpit_print.cockpit_tab, "allowed"),
            mock.patch.object(cockpit_print.live, "details_shown", return_value=True), mock.patch.object(cockpit_print.live, "changes_shown", return_value=True),
            mock.patch.object(cockpit_print.scene, "draw", side_effect=lambda view, *given: views.append(view) or draw(view, *given)),
        ):
            told = cockpit_print.drawn("board", 200, 50)
        self.assertNotRegex(json.dumps(told), r"hunter2|\\u001b")
        self.assertIn("Codex: password=", told["notes"][0])
        self.assertEqual((views[0].details, views[0].changes), (True, False))


class WhatACallTakes(unittest.TestCase):
    def test_another_page_or_size_names_the_pages_and_the_sizes_and_reads_nothing(self):
        for name, page, size in (
            (None, "tasks", "200x50"), (None, "board", None), (None, None, "200x50"), (None, "board", "200"), (None, "board", "149x34"), (None, "board", "150x33"), (None, "cards", "150x45"),
            (None, "goals", "71x18"), (None, "goals", "501x50"), (None, "goals", "100x301"), (None, "goals", "0100x30"), (None, "goals", "१००x30"), (None, "goals", "100x30\n"), ("fig", "goals", "100x30"),
        ):
            with self.subTest(name=name, page=page, size=size), mock.patch.object(cockpit_print, "drawn", side_effect=AssertionError), mock.patch.object(cockpit_page.cockpit_reach, "ask", side_effect=AssertionError):
                said = io.StringIO()
                with contextlib.redirect_stdout(said):
                    self.assertEqual(cockpit_page.read(name, page, size), 1)
                told = json.loads(said.getvalue())
                self.assertEqual((told["code"], told["refused"], told["next"], told["lines"]), (words.NO_PAGE, "wrong-use", cockpit_print.EXAMPLE, None))
                for each, (columns, rows) in cockpit_print.LEAST.items():
                    self.assertIn(f"{each} {columns}x{rows}", told["reason"])

    def test_the_pages_are_those_of_show_and_the_example_and_the_least_sizes_are_right(self):
        self.assertEqual(set(cockpit_print.LEAST), set(cockpit_turn.PAGES))
        page, size = re.fullmatch(r"steer cockpit read --page (\w+) --size (\w+)", cockpit_print.EXAMPLE).groups()
        self.assertIsNotNone(cockpit_print.size_of(page, size))
        for page, (columns, rows) in cockpit_print.LEAST.items():
            self.assertEqual(cockpit_print.size_of(page, f"{columns}x{rows}"), (columns, rows))
        self.assertEqual(cockpit_print.size_of("goals", "500x300"), cockpit_print.MOST)

    def test_a_look_finishes_no_kept_goal_and_moves_no_question(self):
        root = Path("/orchard")
        with (
            mock.patch.object(needs, "workspace_of", return_value=root), mock.patch.object(needs, "tracked", return_value=root), mock.patch.object(watch.goal_records, "notes", return_value=[]),
            mock.patch.object(goal_yes, "waiting", return_value=[]) as waiting, mock.patch.object(goal_yes, "finish", side_effect=AssertionError),
        ):
            standing = watch.Standing(only_reads=True)
            standing._read()
        waiting.assert_called_once_with(root)
        self.assertEqual(standing.result.why, "")
        with mock.patch.object(watch, "open_by", return_value={}) as asked, mock.patch.object(watch.Beside, "refresh"):
            watch.Known(only_reads=True).read([])
            watch.Known().read([])
        self.assertEqual([call.kwargs["moves"] for call in asked.mock_calls], [False, True])
