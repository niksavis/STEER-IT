import errno
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, codex, half_way, herdr, lifecycle, session, update, watch, workspace
from steer_it.session import SourceError

AGE = "Old Claude Code list from "
PLACES = {
    "claude": lambda folder: claude._entries(),
    "codex": lambda folder: codex._run(["codex"], []),
    "herdr": lambda folder: herdr._call("agent", "list"),
    "plum": lambda folder: session.run_tool("plum", "tree"),
    "uv": lambda folder: update._uv("list"),
    "basicly": lambda folder: workspace._run(["basicly", "tree"], folder),
    "git": lambda folder: lifecycle.linked_worktree(str(folder)),
}


class Programs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bin, self.closed = self.root / "bin", self.root / "closed"
        self.bin.mkdir()
        self.closed.mkdir(mode=0)
        self.addCleanup(self.closed.chmod, 0o700)
        names = ("home", "claude", "state", "config", "runtime")
        for name in names:
            (self.root / name).mkdir(mode=0o700)
        settings = self.root / "config" / "steer-it"
        settings.mkdir()
        self.config = settings / "config.toml"
        self.config.write_text("read_sessions = true\nread_answers = true\n")
        places = dict(zip(("HOME", "CLAUDE_CONFIG_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"), (str(self.root / name) for name in names)))
        variables = mock.patch.dict(os.environ, places | {"PATH": self.path()}, clear=True)
        variables.start()
        self.addCleanup(variables.stop)

    def path(self, *more: Path) -> str:
        return os.pathsep.join(map(str, (self.bin, *more)))

    def put(self, name: str, content: str, mode: int = 0o755) -> Path:
        program = self.bin / name
        program.write_text(content)
        program.chmod(mode)
        return program

    def told(self, place, folder: Path) -> str:
        with self.assertRaises(SourceError) as refused:
            place(folder)
        return str(refused.exception)


class StartErrors(Programs):
    def test_a_missing_program_gives_one_message_also_behind_a_folder_that_may_not_be_read(self):
        for name, place in PLACES.items():
            with self.subTest(name):
                missing = self.told(place, self.root)
                self.assertIn(f"{name} is not on PATH", missing)
                with mock.patch.dict(os.environ, {"PATH": self.path(self.closed)}):
                    with self.assertRaises(PermissionError):
                        subprocess.run([name], check=False)
                    self.assertEqual(self.told(place, self.root), missing)

    def test_a_program_that_is_there_and_does_not_start_is_named_in_plain_words(self):
        for name, place in PLACES.items():
            for mode, reason in ((0o755, errno.ENOEXEC), (0o644, errno.EACCES)):
                with self.subTest(name, mode=oct(mode)):
                    program = self.put(name, "\0no program", mode)
                    said = self.told(place, self.root)
                    self.assertIn(" could not start: ", said)
                    self.assertIn(os.strerror(reason), said)
                    program.unlink()

    def test_the_line_of_the_cockpit_names_the_same_two_faults(self):
        starter = watch.Starter(self.root)
        self.assertEqual(starter._call(["plum"], self.root), (127, "plum is not on PATH"))
        with mock.patch.dict(os.environ, {"PATH": self.path(self.closed)}):
            self.assertEqual(starter._call(["plum"], self.root), (127, "plum is not on PATH"))
        self.put("plum", "\0no program")
        self.assertEqual(starter._call(["plum"], self.root), (127, f"plum could not start: {os.strerror(errno.ENOEXEC)}."))

    def test_only_a_program_that_the_system_does_not_find_counts_as_not_installed(self):
        with self.assertRaises(claude.NotInstalled):
            claude._entries()
        with mock.patch.dict(os.environ, {"PATH": self.path(self.closed)}), self.assertRaises(SourceError) as refused:
            claude._entries()
        self.assertNotIsInstance(refused.exception, claude.NotInstalled)


class KeptList(Programs):
    def setUp(self):
        super().setUp()
        (self.root / "claude" / "sessions").mkdir()
        os.environ["PATH"] = self.path(self.closed)
        self.sessions = watch.ClaudeSessions()
        self.changes = 0

    def lists(self, *names: str) -> None:
        listed = [{"pid": os.getpid(), "sessionId": f"id-{name}", "name": name, "cwd": "/work/orchard", "status": "idle"} for name in names]
        self.put("claude", f"#!/bin/sh\necho '{json.dumps(listed)}'\n")

    def changed(self) -> None:
        self.changes += 1
        (self.root / "claude" / "sessions" / f"{self.changes}.json").write_text("{}")

    def read(self) -> tuple[list[str], list[str]]:
        found, problems = self.sessions.read()
        return [one.name for one in found], problems

    def test_each_failed_start_keeps_the_last_list_with_its_time_and_the_next_refresh_reads_again(self):
        self.lists("lime")
        self.assertEqual(self.read(), (["lime"], []))
        faults = {
            "claude is not on PATH. Install Claude Code or add it to PATH.": lambda: (self.bin / "claude").unlink(),
            f"claude could not start: {os.strerror(errno.ENOEXEC)}.": lambda: self.put("claude", "\0no program"),
            f"claude could not start: {os.strerror(errno.EACCES)}.": lambda: (self.bin / "claude").chmod(0o644),
        }
        for number, (said, fault) in enumerate(faults.items()):
            with self.subTest(said):
                fault()
                self.changed()
                for _ in range(2):
                    names, (told,) = self.read()
                    self.assertIn("lime", names)
                    self.assertRegex(told, f"^{AGE}[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}\\. {said}$")
                    self.assertTrue(watch.unchecked([told]))
                self.lists("lime", f"fig-{number}")
                self.assertEqual(self.read(), (["lime", f"fig-{number}"], []))

    def test_a_failed_answer_keeps_the_list_and_waits_for_the_next_change(self):
        self.lists("lime")
        self.read()
        self.put("claude", "#!/bin/sh\nexit 1\n")
        self.changed()
        names, (told,) = self.read()
        self.assertEqual(names, ["lime"])
        self.assertRegex(told, f"^{AGE}.*claude agents --json failed")
        self.lists("fig")
        self.assertEqual(self.read(), (["lime"], [told]))
        self.changed()
        self.assertEqual(self.read(), (["fig"], []))

    def test_the_old_list_of_a_removed_program_ends_and_the_message_stays(self):
        self.lists("lime")
        self.read()
        (self.bin / "claude").unlink()
        self.changed()
        self.assertEqual(self.read()[0], ["lime"])
        with mock.patch.object(watch, "OLD_LIST_FOR", 0):
            self.assertEqual(self.read(), ([], ["claude is not on PATH. Install Claude Code or add it to PATH."]))
        self.assertEqual(self.read()[0], [])

    def test_the_time_is_the_time_of_the_last_good_list_and_the_end_counts_from_the_loss_of_the_program(self):
        self.lists("lime")
        clock = mock.Mock(monotonic=mock.Mock(return_value=1000.0), strftime=mock.Mock(return_value="01:02:03"))
        with mock.patch.object(watch, "time", clock):
            self.read()
            clock.strftime.return_value = "04:05:06"
            self.put("claude", "\0no program")
            self.changed()
            clock.monotonic.return_value += watch.OLD_LIST_FOR + 100
            names, (told,) = self.read()
            self.assertEqual(names, ["lime"])
            self.assertTrue(told.startswith(f"{AGE}01:02:03. "), told)
            (self.bin / "claude").unlink()
            self.assertEqual(self.read()[0], ["lime"])
            clock.monotonic.return_value += watch.OLD_LIST_FOR - 1
            self.assertEqual(self.read()[0], ["lime"])
            clock.monotonic.return_value += 1
            self.assertEqual(self.read()[0], [])

    def test_a_restart_that_stopped_half_way_leaves_the_old_list_when_it_is_done(self):
        self.lists("lime")
        self.read()
        (self.bin / "claude").unlink()
        self.changed()
        entry = half_way._entry({"id": "id-fig", "name": "fig"})
        for found, names in (([entry], ["lime", "fig"]), ([entry], ["lime", "fig"]), ([], ["lime"])):
            with mock.patch.object(half_way, "waiting", return_value=found):
                self.assertEqual(self.read()[0], names)

    def test_a_listed_process_that_ended_makes_a_new_reading_also_when_its_file_stays(self):
        plum = subprocess.Popen(["/bin/sleep", "600"])
        self.addCleanup(plum.wait)
        self.addCleanup(plum.kill)
        self.lists("lime")
        listed = [{"pid": plum.pid, "sessionId": "id-plum", "name": "plum", "cwd": "/work/orchard", "status": "idle"}]
        self.put("claude", f"#!/bin/sh\necho '{json.dumps(listed)}'\n")
        self.assertEqual(self.read(), (["plum"], []))
        self.lists("fig")
        self.assertEqual(self.read(), (["plum"], []))
        plum.kill()
        plum.wait()
        self.assertEqual(self.read(), (["fig"], []))

    def test_a_list_that_goes_on_naming_an_ended_process_is_not_read_again_all_the_time(self):
        with subprocess.Popen(["/bin/true"]) as plum:
            plum.wait()
        listed = json.dumps([{"pid": plum.pid, "sessionId": "id-plum", "name": "plum", "cwd": "/work/orchard", "status": "idle"}])
        count = self.root / "count"
        self.put("claude", f"#!/bin/sh\necho one >> {count}\necho '{listed}'\n")
        clock = mock.Mock(monotonic=mock.Mock(return_value=1000.0), strftime=mock.Mock(return_value="01:02:03"))
        with mock.patch.object(watch, "time", clock):
            for _ in range(20):
                self.assertEqual(self.read()[0], ["plum"])
                clock.monotonic.return_value += watch.CHECK_EVERY
        self.assertLessEqual(len(count.read_text().splitlines()), watch.ENDED_FOR + 2)
        self.assertGreater(len(count.read_text().splitlines()), 2)

    def test_the_line_fits_a_window_of_80_columns(self):
        self.lists("lime")
        self.read()
        self.put("claude", "\0no program")
        self.changed()
        self.assertLessEqual(len(self.read()[1][0]), 78)

    def test_a_changed_answer_to_a_question_about_reading_drops_the_old_list(self):
        self.lists("lime")
        self.read()
        (self.bin / "claude").unlink()
        self.config.write_text("read_sessions = true\nread_answers = false\n")
        self.assertEqual(self.read(), ([], ["claude is not on PATH. Install Claude Code or add it to PATH."]))

    def test_a_first_read_that_fails_names_no_old_list(self):
        self.assertEqual(self.read(), ([], ["claude is not on PATH. Install Claude Code or add it to PATH."]))
        self.assertFalse(watch.unchecked(self.read()[1]))


if __name__ == "__main__":
    unittest.main()
