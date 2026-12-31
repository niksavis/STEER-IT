import contextlib
import io
import json
import re
import tempfile
import unittest
import uuid
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest import mock

from steer_it import cockpit, frames, needs, overseer, scene, session, signs
from steer_it.cockpit import View
from steer_it.session import Group, Kind, Session
from tests import test_team as crowds
from tests.test_claude_trial import script

MARKED = "57ee1747-7e57-86d8-8635-4bacb2a7d427"
REAL = "3f2b8c1e-9d47-4a6b-8c21-5e0f7a9b1d34"
NEARLY = {
    "random": REAL,
    "the first group only": "57ee1747-9d47-4a6b-8c21-5e0f7a9b1d34",
    "the start with version 4": "57ee1747-7e57-46d8-8635-4bacb2a7d427",
    "upper case": MARKED.upper(),
    "one word more": f"{MARKED}-1",
    "a line after it": f"{MARKED}\n",
    "cut": MARKED[:-1],
    "only the start": "57ee1747-7e57-8",
    "in the middle": f"x{MARKED}",
    "empty": "",
}
SIZES = ((170, 55), (120, 40), (80, 24))


def one(identity: str, name: str = "worker-12", **changes: object) -> Session:
    return replace(Session(Group.WAITING, "claude", name, "", "", crowds.NOW - 60, id=identity, pid=12, kind=Kind.WINDOW), **changes)


def seen(*sessions: Session) -> View:
    view = View()
    with mock.patch.object(cockpit, "lives_elsewhere", return_value=False):
        view.update(list(sessions), cockpit.identities(list(sessions)), lambda _: "orchard", lambda _: {}, lambda _: [])
    return view


def page(view: View, columns: int, rows: int) -> str:
    return " ".join(" ".join(line.text.strip("│┃ ") for line in scene.draw(view, [], crowds.NOW, columns, rows, [cockpit.Line("")], crowds.feed_of(View())).lines).split())


class Mark(unittest.TestCase):
    def test_only_the_whole_mark_of_claude_code_makes_a_trial(self):
        self.assertTrue(session.is_trial(one(MARKED)))
        for case, identity in NEARLY.items():
            with self.subTest(case=case):
                self.assertFalse(session.is_trial(one(identity)))
        for tool in ("codex", "copilot"):
            with self.subTest(tool=tool):
                self.assertFalse(session.is_trial(one(MARKED, tool=tool)))

    def test_the_mark_in_any_other_field_hides_nothing(self):
        for field in ("name", "folder", "text", "asked", "place", "tab", "tab_name", "resume_with", "attach_id", "parent", "action"):
            with self.subTest(field=field):
                self.assertFalse(session.is_trial(one(REAL, **{field: MARKED})))


class FrontPage(unittest.TestCase):
    def test_a_waiting_trial_takes_no_row_and_no_number_and_the_quiet_line_names_it(self):
        view = seen(one(REAL, "worker-11", group=Group.WORKING, pid=11), one(MARKED))
        self.assertEqual([row.session.name for row in view.rows], ["worker-11"])
        self.assertEqual((signs.words(view), signs.tone(view), signs.known(view)), (signs.NOTHING, frames.SOFT, 0))
        for (columns, rows), board in product(SIZES, (False, True)):
            view.board = board
            with self.subTest(size=(columns, rows), board=board):
                said = page(view, columns, rows)
                self.assertIn("1 trial session waits: worker-12.", said)
                self.assertNotIn("1 waiting", said)

    def test_the_same_session_without_the_mark_asks(self):
        for case, identity in NEARLY.items():
            view = seen(one(REAL[:-1] + "5", "worker-11", group=Group.WORKING, pid=11), one(identity))
            with self.subTest(case=case):
                self.assertIn("worker-12", [row.session.name for row in view.rows])
                self.assertEqual(signs.known(view), 1)

    def test_a_trial_in_a_tab_of_this_cockpit_is_a_trial_too(self):
        view = View()
        view.tab_of = lambda _: 12
        sessions = [one(MARKED)]
        view.update(sessions, cockpit.identities(sessions), lambda _: "orchard", lambda _: {}, lambda _: [])
        self.assertEqual((view.rows, view.waits_elsewhere), ([], 0))

    def test_the_tabs_count_and_mark_the_session_of_the_person_and_not_the_trial(self):
        real, marked = one(REAL, "worker-11"), one(MARKED)
        view = seen(marked)
        self.assertEqual((cockpit.calls_from_its_tab([marked], lambda _: {}), view.next_wait()), ([], None))
        self.assertEqual(cockpit.calls_from_its_tab([real, marked], lambda _: {}), [real])
        self.assertEqual(cockpit.calls_from_its_tab([one(REAL, group=Group.WORKING)], lambda _: {}), [])

    def test_a_trial_that_does_not_wait_says_nothing(self):
        view = seen(one(MARKED, group=Group.WORKING))
        self.assertNotIn("trial session", page(view, 170, 55))


class Commands(unittest.TestCase):
    def listed(self, *sessions: Session) -> tuple[str, dict]:
        said = io.StringIO()
        with mock.patch.object(needs, "collect", return_value=(list(sessions), [])), contextlib.redirect_stdout(said):
            needs.run()
            shown = said.getvalue()
            told, _ = needs.as_json()
        return shown, told

    def test_needs_names_a_waiting_trial_but_not_under_waits_for_you(self):
        shown, told = self.listed(one(MARKED))
        self.assertIn("No session is known to wait for you.", shown)
        self.assertIn("1 trial session waits: worker-12.", shown)
        row = told["sessions"][0]
        self.assertEqual((row["name"], row["trial"], row["asks"], row["waits"], row["state"]), ("worker-12", True, None, False, "waiting"))

    def test_needs_says_that_the_same_session_without_the_mark_waits(self):
        for case, identity in NEARLY.items():
            with self.subTest(case=case):
                shown, told = self.listed(one(identity))
                self.assertNotIn("No session is known to wait for you.", shown)
                self.assertNotIn("trial session", shown)
                row = told["sessions"][0]
                self.assertEqual((row["trial"], row["asks"], row["waits"]), (False, needs.ASKS_YOU, True))

    def test_the_overseer_does_not_count_the_wait_of_a_trial(self):
        for identity, count in ((MARKED, 0), (REAL, 1)):
            session_ = one(identity, since=0.0)
            with self.subTest(identity=identity):
                self.assertIn(f"or longer: {count}", overseer.report(0, [(session_, session_)], 30, crowds.NOW)[0])


class Terminal(unittest.TestCase):
    def named(self, environ: bytes | None, device: str | None) -> str:
        with tempfile.TemporaryDirectory() as held:
            home = Path(held) / "12"
            (home / "fd").mkdir(parents=True)
            if environ is not None:
                (home / "environ").write_bytes(environ)
            if device is not None:
                (home / "fd" / "0").symlink_to(device)
            with mock.patch.object(session, "PROCESSES", Path(held)):
                return session.terminal_of(12)

    def test_the_terminal_is_named_from_what_the_process_shows(self):
        for case, environ, device, said in (
            ("own tmux", b"TMUX=/run/mill/t.sock,77,0\0TMUX_PANE=%2\0", "/dev/pts/9", "tmux t.sock, pane %2"),
            ("tmux without a pane", b"TMUX=/run/mill/t.sock,77,0\0", "/dev/pts/9", "tmux t.sock"),
            ("no tmux", b"LANG=C\0", "/dev/pts/7", "pts/7"),
            ("no environment", None, "/dev/pts/7", "pts/7"),
            ("a file", b"LANG=C\0", "/dev/null", ""),
            ("nothing", None, None, ""),
            ("a control sign in the name", b"TMUX=/run/mill/t\x1b[2J.sock,77,0\0", None, None),
        ):
            with self.subTest(case=case):
                found = self.named(environ, device)
                self.assertNotIn("\x1b", found)
                if said is not None:
                    self.assertEqual(found, said)

    def test_a_wait_that_cannot_be_opened_says_so_and_names_its_terminal(self):
        for terminal, whole, short in (
            ("pts/7", "STEER-IT cannot open it. It runs in the terminal pts/7.", "cannot open it: terminal pts/7"),
            ("tmux t.sock, pane %2", "STEER-IT cannot open it. It runs in tmux t.sock, pane %2.", "cannot open it: tmux t.sock, pane %2"),
            ("", "STEER-IT cannot open it and cannot name its terminal.", "cannot open it, terminal not known"),
        ):
            for (columns, rows), asked, board in product((*SIZES, (72, 18)), ("", "Which fruit?", "Which of the many fruits in the orchard do you want to have in the basket on the table today, and why?"), (False, True)):
                view = seen(one(REAL, asked=asked))
                view.board = board
                with self.subTest(terminal=terminal, size=(columns, rows), asked=asked, board=board), mock.patch.object(session, "terminal_of", return_value=terminal):
                    shown = page(view, columns, rows)
                    self.assertTrue(whole in shown or short in shown, shown[:900])
                    self.assertNotIn("its own window", shown)

    def test_the_chosen_one_of_several_waits_names_its_terminal(self):
        for terminal, said in (("pts/7", "cannot open it: terminal pts/7|It runs in the terminal pts/7\\."), ("tmux a-long-name-of-a-server.s, pane %2", "cannot open it: tmux a-long-name-of-a-server.s, pane %2|It runs in tmux a-long-name-of-a-server.s, pane %2\\.")):
            for columns, rows in SIZES:
                view = seen(one(REAL), one(REAL[:-1] + "5", "worker-11", pid=11))
                view.choose(view.rows[0].number)
                with self.subTest(terminal=terminal, size=(columns, rows)), mock.patch.object(session, "terminal_of", return_value=terminal):
                    self.assertRegex(page(view, columns, rows), said)


class Script(unittest.TestCase):
    def started(self, *command: str) -> tuple[int, str, list, dict]:
        module, begun = script(), []

        @contextlib.contextmanager
        def kept():
            yield lambda words, env: begun.append((list(words), env)) or 0

        said = io.StringIO()
        with mock.patch.object(module, "signals_kept", kept), mock.patch.object(module, "targets", return_value={}), contextlib.redirect_stderr(said):
            code = module.main(["claude_trial.py", "--", *command], {}, Path("/nowhere"))
        return (code, said.getvalue(), *(begun[0] if begun else ([], {})))

    def test_each_trial_gets_a_new_id_that_the_cockpit_knows(self):
        found = set()
        for _ in range(20):
            code, _, words, env = self.started("claude", "hello")
            at = words.index("--session-id")
            self.assertEqual((code, words[0], words[-1], words[at + 1]), (0, "claude", "hello", env["STEER_TRIAL_ID"]))
            self.assertTrue(session.is_trial(one(words[at + 1])))
            self.assertEqual(str(uuid.UUID(words[at + 1])), words[at + 1])
            found.add(words[at + 1])
        self.assertEqual(len(found), 20)

    def test_the_id_stands_before_every_word_of_the_command(self):
        for words in (("claude", "--", "say --session-id"), ("claude", "-p", "x", "--disallowedTools", "Bash"), ("/opt/tools/claude",)):
            with self.subTest(words=words):
                _, _, started, env = self.started(*words)
                self.assertEqual(started, [words[0], "--session-id", env["STEER_TRIAL_ID"], *words[1:]])

    def test_a_session_that_exists_already_never_gets_the_mark(self):
        for words in (("--resume", REAL), ("-r", REAL), (f"--resume={REAL}",), ("--continue",), ("-c",), ("--session-id", REAL), (f"--session-id={REAL}",), ("--from-pr", "7"), ("--teleport",), ("--version",), ("stop", "1a2b3c4d"), ("rm", "1a2b3c4d"), ("mcp", "list")):
            with self.subTest(words=words):
                self.assertEqual(self.started("claude", *words)[2], ["claude", *words])

    def test_a_command_that_the_help_of_claude_does_not_name_never_gets_the_mark(self):
        for words in (("daemon", "stop"), ("remote",), ("sync",), ("bridge",), ("self-hosted-runner", "run")):
            with self.subTest(words=words):
                self.assertEqual(self.started("claude", *words)[2], ["claude", *words])

    def test_a_short_option_with_its_value_or_with_another_one_never_gets_the_mark(self):
        for words in ((f"-r{REAL}",), ("-cp", "x"), ("-pc", "x")):
            with self.subTest(words=words):
                self.assertEqual(self.started("claude", *words)[2], ["claude", *words])

    def test_a_background_trial_is_refused_with_the_two_steps(self):
        for words in (("--bg", "x"), ("--background", "x"), ("x", "--bg")):
            with self.subTest(words=words):
                code, said, started, _ = self.started("claude", *words)
                self.assertEqual((code, started), (125, []))
                self.assertRegex(said, r"claude -p --session-id \S*STEER_TRIAL_ID")
                self.assertRegex(said, r"claude --bg --resume \S*STEER_TRIAL_ID")

    def test_a_background_session_that_was_made_as_a_trial_starts(self):
        words = ("claude", "--bg", "--resume", MARKED, "x")
        self.assertEqual(self.started(*words)[2], list(words))

    def test_another_command_stays_as_it_is_and_finds_the_id_in_a_variable(self):
        _, _, words, env = self.started("python3", "./trial.py", "claude")
        self.assertEqual(words, ["python3", "./trial.py", "claude"])
        self.assertRegex(env["STEER_TRIAL_ID"], re.compile(r"57ee1747-7e57-8[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"))


if __name__ == "__main__":
    unittest.main()
