import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

from steer_it import seat
from steer_it.session import SourceError

NOW = datetime(2026, 12, 10, 21, 0, tzinfo=UTC)
ORCH = {"pid": 10, "name": "Orchestrator", "sessionId": "0rch0000-made-up"}
START = "start one from the workspace root with: steer start Overseer --role overseer"


class Seat(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            os.environ.pop(variable, None)
        self.entries = [ORCH]
        for patch in (
            mock.patch.object(seat, "here", return_value="machine-1"),
            mock.patch.object(seat, "_now", side_effect=lambda: self.now),
            mock.patch.object(seat.claude, "_entries", side_effect=lambda: self.entries),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.now = NOW

    def call(self, run, session="0ver5eer-made-up"):
        said = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(said):
            code = run(session)
        return code, printed.getvalue().strip(), said.getvalue()

    def test_a_seat_never_held_tells_to_start_an_overseer_with_steer_it(self):
        self.assertEqual(seat.line(NOW), f"Overseer seat: never held; no live Overseer; {START}")

    def test_claim_renew_release_print_the_orch_seat_lines(self):
        code, printed, _ = self.call(seat.claim)
        self.assertEqual((code, printed), (0, "Overseer seat: held by 0ver5eer, lease until 2026-12-10T21:15:00+00:00"))
        self.assertEqual(seat.read()["parent_session"], ORCH["sessionId"])
        self.now = NOW + timedelta(minutes=10)
        self.assertEqual(self.call(seat.renew)[1], "Overseer seat: held by 0ver5eer, lease until 2026-12-10T21:25:00+00:00")
        code, printed, _ = self.call(lambda session: seat.release(session, "demo-ngndv#ev-0a1b2c3d4e"))
        self.assertEqual((code, printed), (0, "Overseer seat released; handover demo-ngndv#ev-0a1b2c3d4e. End the session now."))
        self.assertEqual(seat.read()["handover"], "demo-ngndv#ev-0a1b2c3d4e")
        self.assertEqual(seat.line(self.now), f"Overseer seat: EMPTY, since 2026-12-10T21:10:00+00:00; no live Overseer; {START}")
        code, _, said = self.call(seat.claim)
        self.assertEqual(code, 1)
        self.assertIn("was stopped or released at 2026-12-10T21:10:00+00:00; a stopped Overseer does not restart", said)

    def test_a_renewal_stores_only_the_listed_process_of_the_holder(self):
        running = {100: 7}
        listed = lambda pid, session: {"pid": pid, "name": "Overseer", "sessionId": session}
        with mock.patch.multiple(seat, started=running.get, gone=lambda pid: pid not in running), mock.patch.object(seat, "claude_process", return_value={"pid": 300, "pid_start": 11}):
            self.entries = [ORCH, listed(100, "0ver5eer-made-up")]
            self.call(seat.claim)
            for entries in ([ORCH], [ORCH, listed(300, "an0ther0-made-up")], [ORCH, listed(100, "0ver5eer-made-up")]):
                self.entries, held = entries, seat.read()
                running.pop(100, None)
                self.assertEqual(self.call(seat.renew)[0], 0)
                self.assertEqual(seat.read(), held)
            running[300] = 11
            code, _, said = self.call(seat.renew, "an0ther0-made-up")
            self.assertEqual((code, seat.read()), (1, held))
            self.assertIn("holds no Overseer seat", said)
            running[200], self.entries = 9, [ORCH, listed(200, "0ver5eer-made-up")]
            self.assertIn("held by 0ver5eer", self.call(seat.renew)[1])
            self.assertEqual((seat.read()["pid"], seat.read()["pid_start"]), (200, 9))
        for error in (SourceError("claude is not on PATH"), PermissionError(), UnicodeDecodeError("utf-8", b"", 0, 1, "")):
            with self.subTest(type(error).__name__), mock.patch.object(seat.claude, "_entries", side_effect=error):
                self.assertEqual(self.call(seat.renew)[0], 0)
                self.assertEqual(seat.read()["pid"], 200)

    def test_a_process_is_stored_with_its_computer_and_only_when_it_runs(self):
        self.entries = [ORCH, {"pid": 200, "sessionId": "0ver5eer-made-up"}]
        with mock.patch.object(seat, "started", side_effect={}.get):
            self.call(seat.claim)
        self.assertNotIn("pid", seat.read())
        with mock.patch.object(seat, "started", side_effect={200: 9}.get), mock.patch.object(seat, "here", return_value="machine-2"):
            self.call(seat.renew)
        self.assertEqual((seat.read()["pid"], seat.read()["pid_start"], seat.read()["host"]), (200, 9, "machine-2"))

    def test_a_holder_that_runs_under_another_process_keeps_a_second_overseer_out(self):
        running = {100: 7, 200: 9}
        with mock.patch.multiple(seat, started=running.get, gone=lambda pid: pid not in running):
            self.entries = [ORCH, {"pid": 200, "sessionId": "0ver5eer-made-up"}]
            self.call(seat.claim)
            running.pop(200)
            self.entries = [ORCH, {"pid": 100, "sessionId": "0ver5eer-made-up"}]
            code, _, said = self.call(seat.claim, "an0ther0-made-up")
            self.assertEqual((code, seat.read()["session"]), (1, "0ver5eer-made-up"))
            self.assertIn("Overseer 0ver5eer runs under another process and holds the seat until 2026-12-10T21:15:00+00:00; one Overseer at a time", said)
            running.pop(100)
            self.assertEqual(self.call(seat.claim, "an0ther0-made-up")[0], 0)
            self.assertEqual(seat.read()["session"], "an0ther0-made-up")

    def test_an_expired_lease_and_a_stop_show_empty(self):
        self.call(seat.claim)
        self.assertEqual(seat.line(NOW + timedelta(minutes=16)), f"Overseer seat: EMPTY, since 2026-12-10T21:15:00+00:00; no live Overseer; {START}")
        self.call(seat.stop)
        self.assertEqual(seat.read()["lease_until"], "")
        self.assertIn("Overseer seat: EMPTY, since 2026-12-10T21:00:00+00:00", seat.line(NOW))

    def test_one_overseer_under_exactly_one_orchestrator(self):
        self.call(seat.claim)
        code, _, said = self.call(seat.claim, "an0ther0-made-up")
        self.assertEqual(code, 1)
        self.assertIn("Overseer 0ver5eer on host machine-1 holds the seat until 2026-12-10T21:15:00+00:00; one Overseer at a time", said)
        for count in (0, 2):
            self.setUp()
            self.entries = [ORCH] * count
            code, _, said = self.call(seat.claim)
            self.assertEqual(code, 1)
            self.assertIn(f"{count} live Orchestrator session(s); an Overseer starts only under exactly one", said)

    def test_a_codex_or_copilot_session_is_refused(self):
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            with mock.patch.dict(os.environ, {variable: "t1"}):
                code, _, said = self.call(seat.claim)
            self.assertEqual(code, 1)
            self.assertIn(seat.NOT_IN_CODEX_OR_COPILOT, said)
        self.assertEqual(seat.read(), {})

    def test_the_seat_file_is_private(self):
        self.call(seat.claim)
        self.assertEqual(os.stat(seat.state_folder() / seat.FILE).st_mode & 0o777, 0o600)
        json.loads((seat.state_folder() / seat.FILE).read_text())



    def test_release_needs_a_well_formed_handover_id(self):
        self.call(seat.claim)
        for given in ("", "demo-ngndv", "demo-ngndv#ev-XYZ", "STEER-IT-ngndv#ev-0a1b", "demo-ngndv#ev-0a1b and more"):
            code, _, said = self.call(lambda session: seat.release(session, given))
            self.assertEqual(code, 1, given)
            self.assertIn("steer-it seat release needs --handover RECORD#ev-ID", said)
        self.assertEqual(seat.read()["lease_until"], "2026-12-10T21:15:00+00:00")
        self.assertNotIn("handover", seat.read())
        self.assertEqual(self.call(lambda session: seat.release(session, "dev-j6oqo.2#ev-0a1b"))[0], 0)

    def test_only_the_holder_releases(self):
        self.call(seat.claim)
        code, _, said = self.call(lambda session: seat.release(session, "demo-ngndv#ev-0a1b2c3d4e"), "an0ther0-made-up")
        self.assertEqual(code, 1)
        self.assertIn("session an0ther0 holds no Overseer seat", said)
        self.assertNotIn("handover", seat.read())

    def test_the_command_line_takes_the_handover(self):
        self.call(seat.claim)
        with mock.patch("sys.argv", ["steer-it", "seat", "release", "--session", "0ver5eer-made-up", "--handover", "demo-ngndv#ev-0a1b2c3d4e"]), contextlib.redirect_stdout(io.StringIO()) as printed:
            from steer_it import cli
            self.assertEqual(cli.main(), 0)
        self.assertIn("handover demo-ngndv#ev-0a1b2c3d4e", printed.getvalue())


class Enforce(unittest.TestCase):
    call = Seat.call

    def setUp(self):
        Seat.setUp(self)
        self.call(seat.claim)

    def stops(self):
        path = seat.state_folder() / seat.STOPS
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []

    def test_a_live_parent_keeps_the_seat(self):
        self.assertEqual(seat.enforce(NOW + timedelta(minutes=5), alive=lambda pid: True), "")
        self.assertTrue(seat.live(seat.read(), NOW + timedelta(minutes=5)))
        self.assertEqual(self.stops(), [])

    def test_a_parent_that_is_no_longer_listed_stops_the_seat(self):
        self.entries = []
        said = seat.enforce(NOW + timedelta(minutes=5), alive=lambda pid: True)
        self.assertEqual(said, f"Overseer 0ver5eer stopped: its parent Orchestrator 0rch0000 is not live; stop_the_line written to seat-stops.jsonl; {START.replace('start one from the workspace root', 'start a new one')}")
        self.assertEqual((seat.read()["lease_until"], seat.read()["stopped_at"]), ("", "2026-12-10T21:05:00+00:00"))
        self.assertEqual(self.stops(), [{"at": "2026-12-10T21:05:00+00:00", "kind": "stop_the_line", "parent_session": ORCH["sessionId"], "reason": "parent Orchestrator not live", "session": "0ver5eer-made-up"}])

    def test_a_listed_parent_with_a_dead_pid_stops_the_seat(self):
        asked = []
        said = seat.enforce(NOW + timedelta(minutes=5), alive=lambda pid: asked.append(pid) or False)
        self.assertEqual(asked, [ORCH["pid"]])
        self.assertTrue(said.startswith("Overseer 0ver5eer stopped: its parent Orchestrator 0rch0000 is not live; "))
        self.assertEqual(self.stops()[0]["reason"], "parent Orchestrator not live")

    def note(self, **about):
        place = seat.state_folder() / seat.RESTARTS / "note.json"
        place.parent.mkdir(exist_ok=True)
        place.write_text(json.dumps({"id": ORCH["sessionId"], "name": "Orchestrator", "at": NOW.timestamp()} | about))

    def test_the_seat_stays_while_its_parent_restarts(self):
        self.entries = []
        self.note()
        for seconds in (0, 119):
            self.assertEqual(seat.enforce(NOW + timedelta(seconds=seconds), alive=lambda pid: True), "")
        self.assertTrue(seat.live(seat.read(), NOW + timedelta(seconds=119)))
        self.assertEqual(self.stops(), [])

    def test_the_seat_stays_when_the_restart_starts_during_the_look(self):
        self.assertEqual(seat.enforce(NOW, alive=lambda pid: self.note()), "")
        self.assertEqual(self.stops(), [])

    def test_a_restart_that_took_too_long_or_of_another_session_does_not_keep_the_seat(self):
        self.entries = []
        for about in ({"at": NOW.timestamp() - 121}, {"id": "an0ther0-made-up"}, {"name": "plum"}, {"at": "now"}):
            with self.subTest(about):
                Enforce.setUp(self)
                self.entries = []
                self.note(**about)
                self.assertIn("is not live", seat.enforce(NOW, alive=lambda pid: True))

    def test_a_stop_request_unread_for_10_minutes_stops_the_seat(self):
        code, printed, _ = self.call(lambda session: seat.stop(None, request=True))
        self.assertEqual((code, printed), (0, "stop_request written for Overseer 0ver5eer; tell it to release its seat; steer overseer check stops the seat after 0:10:00"))
        self.assertEqual(seat.enforce(NOW + timedelta(minutes=9, seconds=59), alive=lambda pid: True), "")
        said = seat.enforce(NOW + timedelta(minutes=10), alive=lambda pid: True)
        self.assertTrue(said.startswith("Overseer 0ver5eer stopped: its stop_request of 2026-12-10T21:00:00+00:00 stayed unread for 0:10:00; stop_the_line written to seat-stops.jsonl; "), said)
        self.assertEqual(self.stops()[0]["stop_request"], "2026-12-10T21:00:00+00:00")
        self.assertEqual(seat.enforce(NOW + timedelta(minutes=11), alive=lambda pid: True), "")

    def test_a_stop_request_without_a_live_seat_changes_nothing(self):
        self.call(lambda session: seat.release(session, "demo-ngndv#ev-0a1b2c3d4e"))
        before = seat.read()
        self.assertEqual(self.call(lambda session: seat.stop(None, request=True))[1], "no Overseer is live; nothing to stop")
        self.assertEqual(seat.read(), before)

    def test_the_stop_line_file_is_private(self):
        self.entries = []
        seat.enforce(NOW, alive=lambda pid: True)
        self.assertEqual(os.stat(seat.state_folder() / seat.STOPS).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
