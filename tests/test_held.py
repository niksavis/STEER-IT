import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, held, masking, openings, prompts, scene, team, verifier
from steer_it.session import Group, Session


def entry(name, command, session="plum"):
    request = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work/orchard"}
    return {"id": name, "request": request, "asked_at": time.time()}


def drawn(session, calls, columns, rows, opened=False, keys=False):
    view = cockpit.View()
    view.update([session], cockpit.identities([session]), lambda one: one.folder, lambda one: {}, lambda one: calls)
    below = openings.screen_of(view.rows[0], True, lambda width, room: ["the screen"]) if opened else None
    bottom = cockpit.key_lines(team.keys(view, opened), columns, 1) if keys else [cockpit.Line("keys")]
    return scene.draw(view, [], time.time(), columns, rows, bottom, opened=below)


class HeldLog(unittest.TestCase):
    def setUp(self):
        memory = tempfile.TemporaryDirectory(dir="/dev/shm")
        self.addCleanup(memory.cleanup)
        place = Path(memory.name) / "steer-it-verifier"
        place.mkdir(mode=0o700)
        (place / "page").write_text("http://localhost:8799\n")
        self.place = place
        changed = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": memory.name})
        changed.start()
        self.addCleanup(changed.stop)
        os.environ.pop("STEER_IT_VERIFIER_DIR", None)

    def read(self, view, entries):
        with mock.patch.object(verifier, "open_calls", return_value=entries):
            view.read()

    def closed(self):
        return {prompt["id"]: prompt["closed_at"] is not None for prompt in prompts.read()}

    def test_a_failed_read_keeps_the_held_calls(self):
        view = held.Held()
        both = [entry("1", "water trees"), entry("2", "water lawn")]
        self.read(view, both)
        self.read(view, None)
        self.assertEqual([call["command"] for call in view.calls()["plum"]], ["water trees", "water lawn"])
        self.assertEqual(self.closed(), {"gate-1": False, "gate-2": False})
        self.read(view, both[1:])
        self.assertEqual(self.closed(), {"gate-1": True, "gate-2": False})

    def test_a_gate_is_silent_until_its_first_answer_and_after_a_long_time_without_one(self):
        view = held.Held()
        self.read(view, None)
        self.assertTrue(view.silent())
        self.read(view, [])
        self.assertFalse(view.silent())
        view.read_at -= held.SILENT_AFTER + 1
        self.read(view, None)
        self.assertTrue(view.silent())
        self.read(view, [])
        self.assertFalse(view.silent())

    def test_a_call_names_only_an_address_of_the_gate_server(self):
        for address, says in (("http://localhost:8799\n", "answer on http://localhost:8799/"), ("http://orchard.example:80\n", f"answer on {verifier.NO_ADDRESS}")):
            (self.place / "page").write_text(address)
            self.assertEqual(held._call(entry("1", "water trees"), "gate-1")["answer"], says)

    def test_a_clock_change_or_a_locked_log_does_not_hide_a_call(self):
        view = held.Held()
        with mock.patch.object(prompts, "asked_now", side_effect=BlockingIOError):
            self.read(view, [{**entry("1", "water trees"), "asked_at": time.time() - 700}])
        self.assertEqual([call["id"] for call in view.calls()["plum"]], ["gate-1"])
        self.assertEqual(self.closed(), {})
        self.read(view, [entry("1", "water trees")])
        self.assertEqual(self.closed(), {"gate-1": False})
        with mock.patch.object(held, "OVER_AFTER", -1):
            self.assertEqual(view.calls(), {})

    def test_a_new_cockpit_closes_a_call_that_ended_while_none_ran(self):
        both = [entry("1", "water trees"), entry("2", "water lawn")]
        self.read(held.Held(), both)
        self.read(held.Held(), both[1:])
        self.assertEqual(self.closed(), {"gate-1": True, "gate-2": False})

    def test_no_page_opens_for_a_closed_call_or_without_a_server_or_address(self):
        both = [entry("1a", "water trees"), entry("2b", "water lawn")]
        for entries, address, told in (
            (both[1:], "http://localhost:8799\n", "this call is closed"),
            ([], "http://localhost:8799\n", "this call is closed"),
            (None, "http://localhost:8799\n", "gave no answer"),
            (both, "http://orchard.example\n", "names no page"),
        ):
            (self.place / "page").write_text(address)
            with self.subTest(told=told), mock.patch.object(verifier, "open_calls", return_value=entries), mock.patch.object(held, "subprocess", wraps=subprocess) as own:
                self.assertIn(told, held.open_page("gate-1a"))
                own.Popen.assert_not_called()

    def opened(self, release, installed=True, **variables):
        with (
            mock.patch.object(verifier, "open_calls", return_value=[entry("1a", "water trees")]),
            mock.patch.object(held.platform, "release", return_value=release),
            mock.patch.object(held, "WSL_FOLDER", self.place / "none"),
            mock.patch.dict(held.os.environ, {name: "" for name in held.WSL_VARIABLES} | variables),
            mock.patch.object(held.shutil, "which", side_effect=lambda name: f"/bin/{name}" if installed else None),
            mock.patch.object(held, "subprocess", wraps=subprocess) as own,
        ):
            own.Popen = mock.MagicMock()
            return held.open_page("gate-1a"), [call.args[0] for call in own.Popen.call_args_list]

    def test_on_wsl_no_program_starts_and_the_address_stands_alone_on_its_line(self):
        for release, variables in (("6.18-microsoft-standard-WSL2", {}), ("6.18-orchard", {"WSL_DISTRO_NAME": "orchard"}), ("6.18-orchard", {"WSL_INTEROP": "/run/plum"})):
            with self.subTest(release=release, variables=variables):
                told, started = self.opened(release, **variables)
                self.assertEqual(started, [])
                self.assertEqual(told.splitlines()[1:], ["http://localhost:8799/#call-1a"])

    def test_on_linux_the_browser_opens_and_without_one_the_address_shows(self):
        told, started = self.opened("6.18-generic")
        self.assertEqual(started, [["xdg-open", "http://localhost:8799/#call-1a"]])
        self.assertIn("the approval page opens at this call", told)
        told, started = self.opened("6.18-generic", installed=False)
        self.assertEqual((started, told.splitlines()[1:]), ([], ["http://localhost:8799/#call-1a"]))

    def test_only_a_missing_server_means_that_no_call_is_held(self):
        self.assertEqual(verifier.open_calls(1), [])
        with socket.socket(socket.AF_UNIX) as silent:
            silent.bind(str(self.place / "socket"))
            silent.listen(5)
            self.assertIsNone(verifier.open_calls(0.2))
        self.assertEqual(verifier.open_calls(1), [])

    def test_a_server_that_hangs_gets_one_connection_and_does_not_block_the_cockpit(self):
        with socket.socket(socket.AF_UNIX) as silent:
            silent.bind(str(self.place / "socket"))
            silent.listen(5)
            silent.settimeout(5)
            view = held.Held()
            with mock.patch.object(held, "READ_EVERY", 0.01):
                before = set(threading.enumerate())
                view.start()
                first, _ = silent.accept()
                silent.settimeout(0.5)
                with self.assertRaises(TimeoutError):
                    silent.accept()
                self.assertEqual(len(set(threading.enumerate()) - before), 1)
                self.assertEqual(view.calls(), {})
                with mock.patch.object(held.time, "sleep", side_effect=SystemExit):
                    first.close()
                    deadline = time.monotonic() + 5
                    while set(threading.enumerate()) - before and time.monotonic() < deadline:
                        threading.Event().wait(0.01)
                self.assertEqual(set(threading.enumerate()) - before, set())


class HeldText(unittest.TestCase):
    def test_the_text_shows_every_field_and_marks_each_cut_and_new_line(self):
        self.assertEqual(held.whole("mcp__x", {"command": "create", "description": "rm x"}), "command: create ⏎ description: rm x")
        for given, expected in (
            ({"command": "echo ok", "description": "Say ok"}, "echo ok"),
            ({"command": "ls # new token\nrm -rf x"}, "ls # new token ⏎ *** -rf x"),
            ({"command": 'ls # token "\nrm -rf x\n#"'}, "ls # token *** ⏎  ⏎ "),
            ({"query": "my token", "script": "rm x"}, "query: my token ⏎ *** rm x"),
            ({"command": "ls # list\nrm -rf x"}, "ls # list ⏎ rm -rf x"),
            ({"command": "echo ok", "run_in_background": True}, "command: echo ok ⏎ run_in_background: true"),
            ({"query": "harmless", "script": "rm -rf x"}, "query: harmless ⏎ script: rm -rf x"),
            ({"file_path": "/a", "content": "b"}, "file_path: /a ⏎ content: b"),
            (["rm", "x"], 'input: ["rm", "x"]'),
        ):
            with self.subTest(given):
                self.assertEqual(held.whole("Bash", given), expected)
        for long in ("echo ok ;rm${IFS}x;#" + "A" * 17000, "a " * 9000, "token=b " * 1499 + "c " * 9000):
            text = held.whole("Bash", {"command": long})
            self.assertTrue(text.startswith(held.CUT))
            self.assertLessEqual(len(text), prompts.COMMAND_AT_MOST)

    def test_a_cut_text_ends_where_it_ends_without_the_rule_for_sentences(self):
        command = "echo The password is correct horse battery staple and then\n" + "y\n" * 4080 + "login barn8hay now"
        with mock.patch.object(masking, "NAMED", ()):
            before = held.whole("Bash", {"command": command})
        after = held.whole("Bash", {"command": command})
        self.assertIn("login barn8hay now", masking.masked_lines(command))
        self.assertNotIn("barn8hay", before)
        self.assertNotIn("barn8hay", after)
        for text in (before, after):
            self.assertTrue(text.startswith(held.CUT))
            self.assertEqual(text.count("⏎ y"), before.count("⏎ y"))
        self.assertIn("horse battery staple", before)
        self.assertNotIn("horse battery staple", after)

    def test_a_text_that_the_rule_for_sentences_makes_longer_stays_inside_the_limit(self):
        command = ("The password is x, ok\n" * 540).strip()
        with mock.patch.object(masking, "NAMED", ()):
            before = held.whole("Bash", {"command": command})
        most = len(before)
        with mock.patch.object(prompts, "COMMAND_AT_MOST", most):
            after = held.whole("Bash", {"command": command})
        self.assertFalse(before.startswith(held.CUT))
        self.assertTrue(after.startswith(held.CUT))
        self.assertLessEqual(len(after), most)

    def test_a_secret_over_several_lines_stays_masked(self):
        key = "-----BEGIN PRIVATE" + " KEY-----\nMIIabc\nxyz\n-----END PRIVATE" + " KEY-----"
        for given, expected in (
            (f"cat <<E\n{key}\nE", "cat <<E ⏎ *** ⏎  ⏎  ⏎  ⏎ E"),
            ("mysql -h db \\\n-u app \\\n-phunter2 shop", "mysql -h db \\ ⏎ -u app \\ ⏎ -p*** shop"),
            ("sshpass \\\n-v \\\n-p hunter2 ssh x", "sshpass \\ ⏎ -v \\ ⏎ -p *** ssh x"),
            ("curl -u \\\napp:hunter2 x", "curl -u \\ ⏎ *** x"),
            ("echo bearer\nhunter2 x", "echo bearer *** ⏎  x"),
        ):
            with self.subTest(given):
                self.assertEqual(held.whole("Bash", {"command": given}), expected)

    def test_five_held_calls_show_their_short_commands(self):
        session = Session(Group.WAITING, "claude", "fig", "orchard", "held", time.time(), id="plum", place="/work")
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number}", "answer": "answer on the page"} for number in range(5)]
        drawing = drawn(session, calls, 80, 24)
        screen = "".join(line.text for line in drawing.lines)
        self.assertEqual(drawing.shown, [call["id"] for call in calls])
        for number in range(5):
            self.assertIn(f"water tree{number}", screen)

    def test_calls_that_do_not_fit_are_counted_and_not_marked_as_shown(self):
        session = Session(Group.WAITING, "claude", "fig", "orchard", "held", time.time(), id="plum", place="/work")
        calls = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water tree{number}", "answer": "answer on the page"} for number in range(12)]
        drawing = drawn(session, calls, 80, 24)
        screen = "\n".join(line.text for line in drawing.lines)
        hidden = [call for call in calls if not re.search(rf"{call['command']}\b", screen)]
        self.assertTrue(hidden)
        self.assertIn(f"{len(hidden)} more", screen)
        self.assertEqual(drawing.shown, [call["id"] for call in calls if call not in hidden])

    def test_wide_characters_do_not_push_a_command_off_the_line(self):
        session = Session(Group.WAITING, "claude", "fig", "orchard", "held", time.time(), id="plum", place="/work")
        prompt = {"id": "gate-1", "tool": "Bash", "command": "水" * 60 + "; rm x", "answer": "answer on the page"}
        for columns in (170, 137, 80, 72):
            for opened in (False, True):
                with self.subTest(columns=columns, opened=opened):
                    lines = [line.text for line in drawn(session, [prompt], columns, 40, opened).lines]
                    told = "".join(re.split("[│┃]", line)[1] if line.lstrip()[:1] in ("│", "┃") else line for line in lines).replace(" ", "").replace("█", "")
                    if opened and "水" * 60 + ";rmx" not in told:
                        self.assertRegex(told, "Bash:水{12,};?…")
                        self.assertIn("[y]itsapprovalpagecuthere:steerprompts", told)
                    else:
                        self.assertIn("水" * 60 + ";rmx", told)
                    self.assertLessEqual(max(line.count("水") * 2 + len(line.replace("水", "")) for line in lines), columns)

    def test_the_end_of_a_long_command_shows_or_a_mark_of_the_cut_and_the_way_to_the_page(self):
        session = Session(Group.WAITING, "claude", "fig", "orchard", "held", time.time(), id="plum", place="/work")
        for length in (300, 3000, 13000):
            with mock.patch.object(verifier, "page_address", return_value="http://localhost:8799/"):
                call = held._call(entry("1a", "echo tree " * (length // 10) + ";rm x"), "gate-1a")
            for columns, rows in ((170, 55), (120, 40), (100, 24), (80, 24), (60, 20)):
                for opened in (False, True):
                    with self.subTest(length=length, columns=columns, rows=rows, opened=opened):
                        lines = [line.text for line in drawn(session, [call], columns, rows, opened, keys=True).lines]
                        self.assertEqual(len(lines), rows)
                        told = "".join(re.sub("[│█▄▆ ]", "", line) for line in lines)
                        if ";rmx" not in told:
                            self.assertRegex(told, r"(ech[a-z]*|cuthere[a-z,]*)…")
                            self.assertTrue("answeronhttp://localhost:8799/" in told or "[y]approvalpage" in told, told)


if __name__ == "__main__":
    unittest.main()
