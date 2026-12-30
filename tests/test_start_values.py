import contextlib
import io
import json
import os
import signal
import threading
import time
from unittest import mock

from steer_it import claude, control, hook, move, seen, start_values, status
from steer_it.session import TRACKER_SESSION, Group, Session
from tests.test_move import ATTACH, IDENTITY, Window

WRITTEN = "the text of the first message"
UNKNOWN = "First start not known, so not all that these sessions lost since then shows: plum. steer hook --state keeps the values of a start."
GUARD = json.dumps({"PreToolUse": [{"matcher": "Bash", "hooks": []}]})


class Kept(Window):
    def setUp(self):
        super().setUp()
        quiet = mock.patch.object(status.deferred, "lines", return_value=[])
        quiet.start()
        self.addCleanup(quiet.stop)
        for name in TRACKER_SESSION:
            os.environ.pop(name, None)

    def opened(self, *options, **about):
        window = self.session(*options)
        self.status(window.pid, move._began(window.pid), cwd=str(self.root / "work"), name="plum", **about)
        return window

    def ends(self, window):
        window.send_signal(signal.SIGTERM)
        window.wait(5)
        (self.root / "home" / "sessions" / f"{window.pid}.json").unlink()

    def starts(self, window, source="startup"):
        self.prompt(window, hook_event_name="SessionStart", source=source)

    def prompt(self, window, **more):
        event = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": IDENTITY, "prompt": WRITTEN, "cwd": str(self.root / "work"), **more}).encode()
        told = mock.Mock(buffer=io.BytesIO(event))
        with mock.patch("sys.stdin", told), mock.patch.object(seen, "vendor_process", return_value=(window.pid, 1, "claude")), mock.patch.object(signal, "signal"):
            self.assertEqual(hook.run(state=True), 0)

    def said(self, window):
        one = Session(Group.IDLE, "claude", "plum", "work", "", None, id=IDENTITY, pid=window.pid)
        with mock.patch.object(status.needs, "collect", return_value=([one], [])):
            return status.lines()[0]

    def again(self, *first, then=(), about=None, after=None):
        window = self.opened(*first, **(about or {}))
        self.starts(window)
        self.ends(window)
        back = self.opened("--resume", IDENTITY, *then, **(about if after is None else after) or {})
        return back

    def text(self):
        return start_values._place(IDENTITY).read_text()


class ComesBack(Kept):
    def test_a_session_that_comes_back_without_its_size_is_named_until_it_has_it_again(self):
        window = self.opened("--autocompact=150k", "--model", "small")
        self.starts(window)
        self.assertNotIn("started again", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY)
        self.assertIn("claude plum: vendor idle; reported nothing", self.said(window))
        self.assertIn("; started again without its autocompact size 150k", self.said(window))
        self.prompt(window)
        self.assertIn("; started again without its autocompact size 150k", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY, "--autocompact=150k")
        self.assertNotIn("started again", self.said(window))

    def test_another_size_that_the_person_gives_is_the_new_one(self):
        for size in ("300k", "auto"):
            with self.subTest(size):
                window = self.again("--autocompact=150k", then=(f"--autocompact={size}",))
                self.assertNotIn("started again", self.said(window))
                self.prompt(window)
                self.assertEqual(start_values.read(IDENTITY)["autocompact"], {"300k": 300_000, "auto": "auto"}[size])
                self.ends(window)

    def test_the_same_size_in_the_settings_of_the_person_is_no_loss(self):
        for size, lost in ((150_000, False), (400_000, True)):
            with self.subTest(size):
                (self.root / "home" / "settings.json").write_text(json.dumps({"autoCompactWindow": size}))
                window = self.again("--autocompact=150k")
                self.assertEqual("started again without its autocompact size 150k" in self.said(window), lost)
                self.ends(window)

    def test_the_lost_hooks_and_the_lost_text_of_a_start_are_named(self):
        window = self.again("--append-system-prompt", "be a plum", f"--settings={json.dumps({'hooks': json.loads(GUARD)})}")
        self.assertIn("; started again without the hooks of its first start, the text of its first start", self.said(window))

    def test_a_session_that_lost_its_tracker_session_name_is_named_until_it_has_it_again(self):
        window = self.opened()
        with mock.patch.dict(os.environ, {TRACKER_SESSION[0]: "fig"}):
            self.starts(window)
        self.assertNotIn("tracker", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY)
        self.assertIn("; not known if it still has its tracker session name fig", self.said(window))
        for _ in range(2):
            self.prompt(window)
            self.assertIn("; started again without its tracker session name fig", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY)
        with mock.patch.dict(os.environ, {TRACKER_SESSION[0]: "fig"}):
            self.prompt(window)
        self.assertNotIn("tracker", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY, "--settings", json.dumps({"env": {TRACKER_SESSION[0]: "fig"}}))
        self.assertNotIn("tracker", self.said(window))

    def test_a_name_from_the_background_service_does_not_replace_the_kept_one(self):
        for job, kept in (({"jobId": ATTACH}, "fig"), ({}, "other")):
            with self.subTest(job):
                start_values._place(IDENTITY).unlink(missing_ok=True)
                window = self.opened()
                with mock.patch.dict(os.environ, {TRACKER_SESSION[0]: "fig"}):
                    self.starts(window)
                self.ends(window)
                place = self.root / "home" / "jobs" / ATTACH / "state.json"
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text(json.dumps({"respawnFlags": ["--name=plum"]}))
                window = self.opened("--resume", IDENTITY, **job)
                for _ in range(2):
                    with mock.patch.dict(os.environ, {TRACKER_SESSION[0]: "other"}):
                        self.prompt(window)
                    self.assertEqual("; started again without its tracker session name fig" in self.said(window), bool(job))
                about = start_values.claude.saved(window.pid, IDENTITY)
                self.assertEqual(start_values.tracker(IDENTITY, [], about), kept)
                self.ends(window)

    def test_a_session_that_never_had_a_tracker_session_name_lost_none(self):
        self.assertNotIn("tracker", self.said(self.again()))

    def test_other_hooks_do_not_hide_the_lost_ones(self):
        first = f"--settings={json.dumps({'hooks': json.loads(GUARD)})}"
        window = self.again(first, then=("--settings", json.dumps({"hooks": {"Stop": []}})))
        for _ in range(2):
            self.assertIn("; started again without the hooks of its first start", self.said(window))
            self.prompt(window)

    def test_the_notice_that_steer_it_adds_itself_is_no_text_of_the_start(self):
        told = claude._options("plum", None)[-1]
        self.assertTrue(told.startswith("--append-system-prompt="))
        self.assertNotIn("started again", self.said(self.again(told)))

    def test_the_default_agent_is_no_agent_to_lose(self):
        for after in ({"agent": "claude"}, {}):
            with self.subTest(after):
                window = self.again(about={"agent": "claude"}, after=after)
                self.assertIn("claude plum: vendor idle; reported nothing\nOverseer seat", self.said(window))
                self.ends(window)

    def test_a_lost_agent_is_named_and_an_agent_without_a_file_is_not_called_fine(self):
        window = self.again("--agent=reviewer", about={"agent": "reviewer"}, after={})
        self.assertIn("; started again without its agent reviewer", self.said(window))
        self.ends(window)
        window = self.opened("--resume", IDENTITY, agent="reviewer")
        self.assertIn("; not known if it still has its agent reviewer (STEER-IT finds no file of it)", self.said(window))
        place = self.root / "work" / ".claude" / "agents"
        place.mkdir(parents=True)
        (place / "one.md").write_text("---\nname: reviewer\ndescription: reads\n---\nRead.\n")
        self.assertNotIn("not known", self.said(window))

    def test_a_background_session_is_read_from_the_options_that_its_job_keeps(self):
        job = self.root / "home" / "jobs" / "ab12"
        job.mkdir(parents=True)
        window = self.again("--autocompact=150k", after={"jobId": "ab12"})
        self.assertIn("; not known if it still has its options", self.said(window))
        for flags, lost in ((["--name=plum"], True), (["--settings", json.dumps({"autoCompactWindow": 150_000})], False)):
            with self.subTest(flags):
                (job / "state.json").write_text(json.dumps({"respawnFlags": flags}))
                self.assertEqual("started again without its autocompact size 150k" in self.said(window), lost)
                self.assertNotIn("not known", self.said(window))


class Unknown(Kept):
    def test_a_session_without_kept_values_is_called_unknown(self):
        window = self.opened()
        self.assertIn(UNKNOWN, self.said(window))
        self.starts(window)
        self.assertNotIn("First start not known", self.said(window))

    def test_a_session_that_was_first_seen_after_its_start_stays_unknown(self):
        for given, seen_at in ((("--resume", IDENTITY, "--autocompact=150k"), "resume"), ((), "resume"), ((), None)):
            with self.subTest(given=given, seen_at=seen_at):
                start_values._place(IDENTITY).unlink(missing_ok=True)
                window = self.opened(*given)
                self.starts(window, seen_at) if seen_at else self.prompt(window)
                self.prompt(window)
                self.assertIn(UNKNOWN, self.said(window))
                self.ends(window)

    def test_what_a_late_seen_session_had_and_lost_is_still_named(self):
        window = self.opened("--resume", IDENTITY, "--autocompact=150k")
        self.starts(window, "resume")
        self.ends(window)
        window = self.opened("--resume", IDENTITY)
        self.assertIn("; started again without its autocompact size 150k", self.said(window))
        self.assertIn(UNKNOWN, self.said(window))

    def test_a_command_line_that_cannot_be_read_is_unknown_and_changes_nothing(self):
        window = self.again("--autocompact=150k", then=("--settings", "a file.json"))
        before = self.text()
        self.assertIn("; not known if it still has its options", self.said(window))
        self.prompt(window)
        self.assertEqual(self.text(), before)


    def test_a_session_whose_file_cannot_be_read_is_unknown(self):
        window = self.opened("--autocompact=150k")
        self.starts(window)
        (self.root / "home" / "sessions" / f"{window.pid}.json").write_text("{")
        self.assertIn("; not known if it still has its options", self.said(window))

    def test_a_start_that_comes_before_the_session_file_is_a_first_start(self):
        window = self.opened("--autocompact=150k")
        place = self.root / "home" / "sessions" / f"{window.pid}.json"
        about = place.read_text()
        place.unlink()
        self.starts(window)
        self.assertIn(UNKNOWN, self.said(window))
        place.write_text(about)
        self.prompt(window)
        self.assertNotIn("not known", self.said(window))
        self.assertEqual(start_values.read(IDENTITY)["autocompact"], 150_000)

    def test_a_start_without_a_session_file_that_ends_before_its_prompt_stays_unknown(self):
        window = self.opened("--autocompact=150k")
        (self.root / "home" / "sessions" / f"{window.pid}.json").write_text("{")
        self.starts(window)
        self.ends(window)
        window = self.opened("--resume", IDENTITY)
        self.starts(window, "resume")
        self.assertIn(UNKNOWN, self.said(window))


class Start(Kept):
    def test_a_start_keeps_its_values_and_no_text(self):
        window = self.opened()

        def begin(name, sandbox, started, **task):
            started(IDENTITY)

        prompt = self.root / "first.md"
        prompt.write_text(WRITTEN)
        given = {"role": "reviewer", "model": "small", "effort": "high", "autocompact": "150k", "prompt": str(prompt)}
        with mock.patch.object(claude, "start", side_effect=begin), mock.patch.object(control.role, "task", return_value={**{key: value for key, value in given.items() if key != "role"}, "system": WRITTEN, "hooks": GUARD}), mock.patch.object(control, "_clear"), mock.patch.object(control, "_book"), contextlib.redirect_stdout(io.StringIO()):
            control._start_one("plum", "claude", None, given, None, began=lambda: None)
        kept = start_values.read(IDENTITY)
        self.assertEqual({key: kept[key] for key in ("role", "model", "effort", "autocompact", "hooks", "text", "process")}, {"role": "reviewer", "model": "small", "effort": "high", "autocompact": 150_000, "hooks": ["PermissionRequest", "PostToolUse", "PreToolUse", "SessionStart", "Stop", "UserPromptSubmit"], "text": True, "process": [window.pid, move._began(window.pid)]})
        self.assertNotIn(WRITTEN, self.text())
        self.assertNotIn(str(prompt), self.text())
        self.assertEqual(start_values._place(IDENTITY).stat().st_mode & 0o777, 0o600)
        self.ends(window)
        self.assertIn("; started again without its autocompact size 150k, the hooks of its role reviewer, the text of its role reviewer", self.said(self.opened("--resume", IDENTITY)))

    def test_a_start_whose_session_file_cannot_be_read_is_not_called_fine(self):
        window = self.opened()
        (self.root / "home" / "sessions" / f"{window.pid}.json").write_text("{")
        start_values.started("plum", IDENTITY, None, {"autocompact": "150k"})
        self.assertEqual(start_values.read(IDENTITY)["process"], [None, None])
        self.assertIn("; not known if it still has its options", self.said(window))

    def test_a_loss_stays_named_when_no_event_saw_the_first_process(self):
        start_values.started("plum", IDENTITY, None, {"autocompact": "150k"})
        window = self.opened("--resume", IDENTITY)
        self.starts(window, "resume")
        for _ in range(2):
            self.assertIn("; started again without its autocompact size 150k", self.said(window))
            self.prompt(window)

    def test_a_held_lock_does_not_hold_a_prompt(self):
        window = self.opened()
        with start_values._one_at_a_time(0):
            began = time.monotonic()
            self.starts(window)
            self.assertLess(time.monotonic() - began, 2)
        self.assertEqual(start_values.read(IDENTITY), {})

    def test_the_hook_and_the_start_do_not_overwrite_each_other(self):
        window = self.opened()
        self.starts(window)
        noted, wrote = threading.Event(), threading.Event()
        keep = start_values._keep

        def slow(session_id, record):
            if threading.current_thread() is hooked:
                noted.set()
                wrote.wait(0.1)
            keep(session_id, record)

        start_values._place(IDENTITY).unlink()
        with mock.patch.object(start_values, "_keep", side_effect=slow):
            about = claude.running(IDENTITY)
            hooked = threading.Thread(target=start_values.at_event, args=({"hook_event_name": "SessionStart", "session_id": IDENTITY, "source": "startup"},))
            with mock.patch.object(seen, "vendor_process", return_value=(about["pid"], 1, "claude")):
                hooked.start()
                self.assertTrue(noted.wait(5))
                start_values.started("plum", IDENTITY, "reviewer", {"system": WRITTEN})
                wrote.set()
                hooked.join(5)
        self.assertEqual({key: start_values.read(IDENTITY).get(key) for key in ("role", "text")}, {"role": "reviewer", "text": True})

    def test_the_hook_keeps_no_text(self):
        self.starts(self.opened("--append-system-prompt", "be a plum", "--autocompact=150k", "--", WRITTEN))
        self.assertNotIn(WRITTEN, self.text())
        self.assertNotIn("be a plum", self.text())

    def test_a_start_goes_on_when_the_values_cannot_be_kept(self):
        errors = io.StringIO()
        with mock.patch.object(seen, "_replace", side_effect=OSError("no room")), contextlib.redirect_stderr(errors):
            start_values.started("plum", IDENTITY, None, {})
        self.assertEqual(errors.getvalue(), "steer: plum started, but STEER-IT did not keep its start values: no room\n")


class Move(Kept):
    def moved(self):
        offer = move.look(IDENTITY)
        self.assertEqual(offer.why_not, "")
        move.here(offer)
        return " ".join(move.says(offer)), self.calls()[-1]

    def test_a_moved_session_gets_back_the_size_of_its_start(self):
        self.again("--autocompact=150k")
        said, call = self.moved()
        self.assertIn("It gets back the autocompact size of its start, 150k.", said)
        self.assertIn("--autocompact=150k", call)

    def test_a_moved_session_without_a_known_size_gets_200k_and_says_so(self):
        self.opened()
        said, call = self.moved()
        self.assertIn("STEER-IT does not know its autocompact size, so it gets 200k.", said)
        self.assertIn("--autocompact=200k", call)

    def test_a_size_that_the_session_or_the_person_set_stays(self):
        self.opened("--autocompact", "300k")
        said, call = self.moved()
        self.assertIn("It keeps the autocompact size that it has now.", said)
        self.assertEqual([word for word in call if "autocompact" in word], ["--autocompact"])

    def test_an_empty_size_in_the_settings_of_the_start_is_no_size(self):
        self.opened("--settings", '{"autoCompactWindow": null}')
        said, call = self.moved()
        self.assertIn("so it gets 200k.", said)
        self.assertIn("--autocompact=200k", call)

    def test_the_settings_of_the_person_win_over_200k(self):
        (self.root / "home" / "settings.json").write_text(json.dumps({"autoCompactWindow": 400_000}))
        self.opened()
        said, call = self.moved()
        self.assertIn("Its autocompact size is 400k, from the settings of Claude Code.", said)
        self.assertFalse([word for word in call if "autocompact" in word])
