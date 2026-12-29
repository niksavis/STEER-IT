import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

from steer_it import clean, clean_auto, clean_judge, clean_log, clean_saved, cli, consent, scene
from steer_it.cockpit import Line, View
from tests.test_clean import Workspace, changed, everything

START = 1000.0


def child(text):
    return ("-c", text)


class Automatic(Workspace):
    def setUp(self):
        super().setUp()
        self.settings = self.top / "settings"
        self.set(mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.settings)}))
        here = contextlib.chdir(self.main)
        here.__enter__()
        self.addCleanup(here.__exit__, None, None, None)
        self.cleaner = clean_auto.Cleaner(START)

    def program(self, text):
        self.set(mock.patch.object(clean_auto, "PROGRAM", child(text)))

    def runs(self, now):
        self.cleaner.refresh(now)
        began = self.cleaner.running
        if began is not None:
            began.wait(30)
            self.cleaner.refresh(now)
        return began is not None

    def test_it_runs_soon_after_the_start_and_then_at_least_every_15_minutes(self):
        self.program("")
        began = [moment for moment in range(0, 3600, 30) if self.runs(START + moment)]
        self.assertLessEqual(began[0], 120)
        self.assertGreaterEqual(began[0], 30)
        self.assertLessEqual(max(after - before for before, after in zip(began, began[1:], strict=False)), 900)

    def test_a_run_that_still_works_is_not_started_twice(self):
        self.program("import sys; sys.stdin.read(); import time; time.sleep(30)")
        self.cleaner.refresh(START + 100)
        first = self.cleaner.running
        self.addCleanup(first.wait)
        self.addCleanup(first.kill)
        self.cleaner.refresh(START + 5000)
        self.assertIs(self.cleaner.running, first)

    def test_the_setting_turns_it_off_and_a_broken_file_does_too(self):
        self.program("")
        consent.config_path().parent.mkdir(parents=True)
        for text, runs in (("[clean]\nauto = false\n", False), ("[clean\n", False), ("clean = false\n", False), ("[clean]\nauto = 0\n", False), ("[clean]\nauto = true\n", True), ("[health]\ncontext = 1\n", True)):
            with self.subTest(text):
                consent.config_path().write_text(text)
                self.cleaner = clean_auto.Cleaner(START)
                self.assertEqual(self.runs(START + 100), runs)

    def test_the_real_command_removes_nothing_for_a_cockpit_that_an_agent_started(self):
        self.lane()
        self.land()
        self.set(mock.patch.dict(os.environ, {"CLAUDECODE": "1", "PYTHONPATH": str(Path(clean.__file__).parents[1])}))
        before = everything(self.top)
        self.assertTrue(self.runs(START + 100))
        self.assertEqual(changed(before, everything(self.top)), [])
        self.assertEqual(self.cleaner.line(time.time()), "")

    def test_a_run_that_fails_says_why_until_one_works(self):
        self.program("import sys; sys.exit('steer: no space left')")
        self.runs(START + 100)
        self.assertEqual(self.cleaner.line(time.time()), "The clean-up did not run: no space left")
        self.set(mock.patch.object(clean_auto, "PROGRAM", child("")))
        self.runs(START + 1000)
        self.assertEqual(self.cleaner.line(time.time()), "")

    def test_a_run_that_waits_for_another_one_says_nothing(self):
        self.program(f"import sys; sys.exit('steer: ' + {clean_saved.BUSY!r})")
        self.runs(START + 100)
        self.assertEqual(self.cleaner.line(time.time()), "")

    def test_outside_a_repository_it_starts_nothing_and_says_nothing(self):
        self.program("")
        with contextlib.chdir(self.top):
            self.assertFalse(self.runs(START + 100))
        self.assertEqual(self.cleaner.line(time.time()), "")

    def test_the_line_has_what_was_freed_today_and_what_is_used_now(self):
        self.lane()
        self.land()
        (self.lane("open", files=(("o", "x\n"),)) / "big").write_bytes(b"x" * 3_000_000)
        self.program("")
        self.runs(START + 100)
        found, _ = clean.cleaned(self.main)
        sizes = {item.name: item.size for item in found if item.kind == clean.WORKTREE}
        line = self.cleaner.line(time.time())
        self.assertIn(f"Cleaned up today: {clean_judge.shown_size(sizes['lane'])}. Side products use {clean_judge.shown_size(sizes['open'])} now", line)
        self.assertIn("Cleaned up today: 0 bytes.", self.cleaner.line(time.time() + 86400))


class Logged(Automatic):
    def told(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "argv", ["steer", "clean", "--log", *words]), contextlib.suppress(SystemExit):
            cli.main()
        return out.getvalue()

    def test_the_log_names_each_removed_item_and_its_saved_copy(self):
        place = self.lane()
        self.land()
        (place / "run.log").write_text("result")
        found, problems = clean.cleaned(self.main)
        self.assertEqual(problems, [])
        (tree,) = [item for item in found if item.kind == clean.WORKTREE]
        text = self.told()
        self.assertIn("worktree lane", text)
        self.assertIn(tree.tip, text)
        self.assertIn(f"saved until {tree.until} in {tree.saved}", text)
        clean.cleaned(self.main)
        self.assertEqual(self.told(), text)
        self.assertEqual(json.loads(self.told("--json"))["removed"][0]["name"], "lane")

    def test_the_log_is_there_when_the_run_is_stopped_after_a_removal(self):
        for name in ("lane", "second"):
            self.lane(name, files=((name, "x\n"),))
            self.land(name)
        removed = clean._removed
        calls = []

        def once(each):
            calls.append(each)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return removed(each)

        with mock.patch.object(clean, "_removed", once), self.assertRaises(KeyboardInterrupt):
            clean.cleaned(self.main)
        self.assertEqual(len(clean_log.read(self.main).removed), 1)

    def test_a_removal_is_in_the_log_for_30_days(self):
        self.lane()
        self.land()
        clean.cleaned(self.main)
        now = time.time()
        with mock.patch.object(clean_log.time, "time", return_value=now + 29 * 86400):
            clean_log.ran(self.main, [], [])
        self.assertEqual(len(clean_log.read(self.main).removed), 1)
        with mock.patch.object(clean_log.time, "time", return_value=now + 31 * 86400):
            clean_log.ran(self.main, [], [])
        self.assertEqual(clean_log.read(self.main).removed, ())

    def test_a_log_that_cannot_be_written_is_said_and_the_run_goes_on(self):
        for name in ("lane", "second"):
            self.lane(name, files=((name, "x\n"),))
            self.land(name)
        with mock.patch.object(clean_log, "_keep", side_effect=OSError("no space left")):
            found, problems = clean.cleaned(self.main)
        self.assertEqual([item.action for item in found], [clean.REMOVED] * 2)
        self.assertIn("no space left", problems[0])

    def test_a_broken_log_is_read_as_empty(self):
        target = clean_log.path(self.main)
        target.parent.mkdir(parents=True)
        for text in ("", "[]", '{"removed": 1}', '{"removed": [1]}'):
            target.write_text(text)
            self.assertEqual(clean_log.read(self.main), clean_log.Log())

    def test_two_workspaces_have_two_logs(self):
        self.lane()
        self.land()
        clean.cleaned(self.main)
        self.assertEqual(clean_log.read(self.top), clean_log.Log())


class Screen(Workspace):
    def test_the_cockpit_shows_the_line_when_it_has_room(self):
        view = View()
        view.cleaned = "Cleaned up today: 2 GB."
        for columns, rows, shown in ((160, 50, True), (80, 24, True), (60, 30, True), (80, 16, False)):
            with self.subTest(columns=columns, rows=rows):
                lines = scene.draw(view, [], START, columns, rows, [Line("")]).lines
                self.assertLessEqual(len(lines), rows)
                self.assertEqual(any("Cleaned up today: 2 GB." in line.text for line in lines), shown)
