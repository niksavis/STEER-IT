import itertools
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, lanes, privacy
from steer_it.session import Group, Session

T0 = 1_797_549_000.0


def states(text):
    return text.replace("┊", "").replace("┈", "")


SIGNS = {"waits": "!", Group.WORKING: "▆", Group.UNKNOWN: "?", Group.IDLE: "▁", "away": "·", None: "┈"}


def strip_of(strips, name, width, now, with_ended=False):
    scale = strips.scale(width, now, with_ended)
    found = strips.states(("claude", f"id-{name}", "", 1), scale)
    return "".join("┊" if at in scale.grid and state in (Group.IDLE, "away", None) else SIGNS[state] for at, state in enumerate(found))


def one(name, group):
    return Session(group, "claude", name, "orchard", "x", T0, id=f"id-{name}")


class LanesTest(unittest.TestCase):
    def setUp(self):
        self.view = cockpit.View()
        self.lanes = lanes.Lanes(T0)

    def run_plan(self, plan, until, step=1, skip=()):
        for second in range(0, until, step):
            if any(start <= second < end for start, end in skip):
                continue
            sessions = []
            for name, steps in plan.items():
                found = [group for at, group in steps if at <= second]
                if found:
                    sessions.append(one(name, found[-1]))
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)

    def test_each_session_has_a_strip_of_its_states_on_one_time_axis(self):
        self.run_plan({"fig": [(0, Group.IDLE), (60, Group.WORKING), (180, Group.IDLE)], "kiwi": [(0, Group.IDLE), (240, Group.WORKING)], "plum": [(0, Group.UNKNOWN)]}, 300)
        for name, wanted in (("fig", r"^▁+▆+▁+$"), ("kiwi", r"^▁+▆+$"), ("plum", r"^\?+$")):
            line = strip_of(self.lanes, name, 80, T0 + 300)
            self.assertRegex(states(line), wanted)
            self.assertEqual(len(line), 80)
        labels = list(self.lanes.scale(80, T0 + 300).grid.values())
        self.assertGreaterEqual(len(labels), 2)
        self.assertTrue(all(re.fullmatch(r"\d\d:\d\d", label) for label in labels), labels)

    def test_a_hidden_text_takes_the_kept_names_of_codex_and_copilot_and_leaves_those_of_claude(self):
        sessions = [Session(Group.IDLE, tool, f"{tool} pays the pear bill", "orchard", "x", T0, id=tool) for tool in ("claude", "codex", "copilot")]
        rows = lambda some: self.view.update(some, cockpit.identities(some), lambda session: session.folder, lambda session: {}, lambda session: [])
        rows(sessions)
        for second in range(200):
            self.lanes.update(self.view.rows, T0 + second)
        rows([])
        self.lanes.update([], T0 + 200)
        named = lambda: ({name for _, name, _ in self.lanes.gone(T0 + 202)}, {event.name for event in self.lanes.events(T0 + 202)})
        self.assertEqual(named(), ({f"{tool} pays the pear bill" for tool in ("claude", "codex", "copilot")},) * 2)
        self.lanes.hide_names()
        self.assertEqual(named(), ({"claude pays the pear bill", "-"},) * 2)

    def test_a_tab_that_only_asked_leaves_no_end_when_its_question_goes(self):
        for tool in ("codex", "copilot"):
            with self.subTest(tool):
                strips = lanes.Lanes(T0)
                asking = Session(Group.WAITING, tool, "kiwi", "", "a question", None, tab="@3", tab_name="kiwi", wait_began_unseen=True, name_of_tab_only=True)
                known = Session(Group.WAITING, tool, "plum", "", "a question", None, id="plum", tab="@4", tab_name="plum", name_of_tab_only=True)
                rows = [cockpit.Row(key, 1, session, "orchard", {}, []) for key, session in zip(cockpit.identities([asking, known]), (asking, known), strict=True)]
                for second in range(200):
                    strips.update(rows, T0 + second)
                self.assertEqual({event.name for event in strips.events(T0 + 200)}, set())
                self.assertEqual(strips.states(rows[0].key, strips.scale(40, T0 + 200))[-1], "waits")
                strips.update([], T0 + 200)
                self.assertEqual([name for _, name, _ in strips.gone(T0 + 202)], ["plum"])
                self.assertEqual([(event.name, event.state) for event in strips.events(T0 + 202)], [("plum", None)])

    def test_a_short_turn_and_a_short_wait_are_still_seen(self):
        self.run_plan({"fig": [(0, Group.IDLE), (500, Group.WORKING), (505, Group.WAITING), (520, Group.IDLE)]}, 3600)
        line = strip_of(self.lanes, "fig", 160, T0 + 3600)
        self.assertIn("!", line)

    def test_the_time_of_a_state_is_the_start_of_its_last_unbroken_bar(self):
        states = ("waits", Group.WORKING, Group.UNKNOWN, Group.IDLE, "away")
        for plan in itertools.product(states, repeat=4):
            for lengths in itertools.product((60, 600), repeat=3):
                lane, at = lanes.Lane("fig"), T0
                for state, length in zip(plan, (*lengths, 30)):
                    lane.change(at, state)
                    at += length
                drawn = lane.settled(at, lanes.IDLES)[-1]
                self.assertEqual((lane.bar(), lane.state()), drawn, (plan, lengths))

    def test_time_away_is_not_read_and_no_work(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 600, skip=((100, 500),))
        self.assertRegex(states(strip_of(self.lanes, "fig", 80, T0 + 600)), r"^▆+·+▆+$")

    def test_a_session_that_leaves_ends_its_strip_and_shows_when_only_on_request(self):
        self.run_plan({"fig": [(0, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 60)
        for second in range(60, 3600, 30):
            self.view.update([one("kiwi", Group.IDLE)], cockpit.identities([one("kiwi", Group.IDLE)]), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
        self.assertEqual(self.lanes.gone(T0 + 3600), [(("claude", "id-fig", "", 1), "fig", T0 + 59)])
        self.assertEqual((self.lanes.ended(T0 + 59 + lanes.LONGEST), self.lanes.ended(T0 + 61 + lanes.LONGEST)), (1, 0))

    def test_a_clock_jump_keeps_the_order_of_the_changes(self):
        self.run_plan({"fig": [(0, Group.WAITING), (10, Group.WORKING), (60, Group.IDLE)]}, 70)
        self.lanes.update(self.view.rows, T0 - 3600)
        lane = next(iter(self.lanes.lanes.values()))
        self.assertEqual(lane.times, sorted(lane.times))

    def test_every_strip_has_the_width_that_was_asked_for(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 30)
        for width in range(10, 180):
            self.assertEqual(len(strip_of(self.lanes, "fig", width, T0 + 11400)), width)
            self.assertTrue(all(2 <= at < width - 2 for at in self.lanes.scale(width, T0 + 11400).grid))

    def test_a_short_wait_stays_in_the_strip_every_second(self):
        self.lanes = lanes.Lanes(T0 + 3)
        for second in range(3, 400):
            sessions = [one("fig", Group.WAITING if second < 5 else Group.IDLE)]
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
            for width in (31, 80):
                self.assertIn("!", strip_of(self.lanes, "fig", width, T0 + second), (second, width))

    def test_a_working_strip_changes_at_most_once_a_step(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 32)
        self.assertEqual(strip_of(self.lanes, "fig", 80, T0 + 31), strip_of(self.lanes, "fig", 80, T0 + 32))

    def test_each_time_stands_under_its_grid_line_at_a_round_time(self):
        for zone in ("UTC", "Europe/Vienna", "Asia/Kathmandu"):
            with mock.patch.dict(os.environ, {"TZ": zone}):
                time.tzset()
                for width, until in ((70, 5000), (130, 5000), (70, 700), (130, 10800), (90, 420)):
                    with self.subTest(zone=zone, width=width, until=until):
                        self.lanes = lanes.Lanes(T0)
                        self.run_plan({"fig": [(0, Group.IDLE)], "kiwi": [(0, Group.IDLE), (60, Group.WORKING)]}, until, step=4)
                        scale = self.lanes.scale(width, T0 + until)
                        middles, axis = list(scale.grid), list(scale.grid.values())
                        self.assertGreaterEqual(len(middles), 2)
                        self.assertTrue(all(any(time.strftime("%H:%M:%S", time.localtime(scale.start + at * scale.step + second)) == f"{label}:00" for second in range(int(scale.step))) for at, label in scale.grid.items()), axis)
                        self.assertEqual(len({later - earlier for earlier, later in zip(middles, middles[1:])}), 1)
                        minutes = [int(label[:2]) * 60 + int(label[3:]) for label in axis]
                        self.assertEqual({(later - earlier) % 1440 for earlier, later in zip(minutes, minutes[1:])}, {(minutes[1] - minutes[0]) % 1440})
                        self.assertTrue(all(minute % ((minutes[1] - minutes[0]) % 1440) == 0 for minute in minutes), axis)
        time.tzset()

    def test_the_axis_always_names_a_time_and_never_runs_two_together(self):
        for width in (31, 40, 57, 80, 100):
            for since in range(0, 900, 60):
                for until in (10, 60, 120, 300, 700, 2400, 10800):
                    strips = lanes.Lanes(T0 + since)
                    strips.lanes[("claude", "id-fig", "", 1)] = lanes.Lane("fig", [(T0 + since, Group.WORKING)], [T0 + since], T0 + since + until)
                    places = list(strips.scale(width, T0 + since + until).grid)
                    self.assertTrue(places, (width, since, until))
                    self.assertTrue(all(later - earlier > lanes.LABEL for earlier, later in zip(places, places[1:])), (width, since, until))

    def test_ended_sessions_stretch_the_axis_only_when_they_show(self):
        strips = lanes.Lanes(T0)
        strips.lanes[("claude", "id-old", "", 1)] = lanes.Lane("old", [(T0, Group.WORKING), (T0 + 60, None)], [T0, T0 + 60], T0 + 60)
        strips.lanes[("claude", "id-new", "", 1)] = lanes.Lane("new", [(T0 + 7000, Group.WORKING)], [T0 + 7000], T0 + 7600)
        self.assertGreater(strip_of(strips, "new", 80, T0 + 7600).count("▆"), 60)
        self.assertLess(strip_of(strips, "new", 80, T0 + 7600, True).count("▆"), 10)

    def test_the_axis_starts_near_the_first_data(self):
        for until in range(900, 10800, 300):
            for width in (70, 130):
                with self.subTest(until=until, width=width):
                    strips = lanes.Lanes(T0 - 7200)
                    strips.lanes[("claude", "id-fig", "", 1)] = lanes.Lane("fig", [(T0, Group.WORKING)], [T0], T0 + until)
                    text = strip_of(strips, "fig", width, T0 + until)
                    self.assertLess(len(text) - len(text.lstrip("┈┊")), len(text) * 0.4, text)

    def test_a_session_without_a_change_has_no_states(self):
        self.assertEqual(strip_of(self.lanes, "fig", 80, T0), "")

    def test_a_state_that_began_before_the_cockpit_starts_at_its_own_time(self):
        for ago, wanted in ((1800, 1800), (7 * 3600, lanes.KEPT)):
            watched = lanes.Lanes(T0)
            sessions = [Session(Group.WORKING, "claude", "fig", "orchard", "x", T0 - ago, id="id-fig")]
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            watched.update(self.view.rows, T0)
            self.assertEqual(watched.lanes[("claude", "id-fig", "", 1)].changes, [(T0 - wanted, Group.WORKING)])


class LanesHistoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "steer-it" / lanes.HISTORY

    def watch(self, view, strips, plan, start, until, step=1):
        for second in range(start, until, step):
            sessions = [one(name, next(group for at, group in reversed(steps) if at <= second)) for name, steps in plan.items() if steps[0][0] <= second]
            view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            strips.update(view.rows, T0 + second)
            strips.keep(self.path, T0 + second)

    def restarted(self, at):
        strips = lanes.Lanes(T0 + at)
        strips.restore(self.path, T0 + at)
        return strips

    def test_a_restarted_cockpit_shows_the_saved_strip_and_marks_the_closed_time_as_away(self):
        plan = {"fig": [(0, Group.IDLE), (300, Group.WORKING), (900, Group.IDLE)], "kiwi": [(0, Group.WORKING), (600, Group.WAITING)]}
        kept = lanes.Lanes(T0)
        self.watch(cockpit.View(), kept, plan, 0, 1200)
        kept.save(self.path, T0 + 1199)
        strips = self.restarted(1800)
        self.watch(cockpit.View(), strips, plan, 1800, 2400)
        through = lanes.Lanes(T0)
        view = cockpit.View()
        self.watch(view, through, plan, 0, 1200)
        self.watch(view, through, plan, 1800, 2400)
        for columns in (80, 120, 200):
            for name in plan:
                self.assertEqual(strip_of(strips, name, columns, T0 + 2400), strip_of(through, name, columns, T0 + 2400), columns)
        self.assertRegex(states(strip_of(strips, "fig", 80, T0 + 2400)), r"^▁+▆+▁+·+▁+$")
        self.assertIn(("away", T0 + 1199), [(state, at) for at, state in next(lane for lane in strips.lanes.values() if lane.name == "fig").changes])

    def test_a_strip_is_not_empty_right_after_the_start(self):
        kept = lanes.Lanes(T0)
        self.watch(cockpit.View(), kept, {"fig": [(0, Group.IDLE), (60, Group.WORKING)]}, 0, 600)
        kept.save(self.path, T0 + 599)
        self.assertRegex(states(strip_of(self.restarted(900), "fig", 80, T0 + 900)), r"^▁+▆+")

    def test_history_older_than_six_hours_is_dropped_from_the_saved_file(self):
        strips = lanes.Lanes(T0)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING), (600, Group.IDLE)], "kiwi": [(0, Group.IDLE)]}, 0, 120, step=4)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.IDLE)]}, 120, 7 * 3600, step=4)
        now = T0 + 7 * 3600
        strips.save(self.path, now)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([lane["name"] for lane in saved["lanes"]], ["fig"])
        self.assertTrue(all(at >= now - lanes.KEPT for lane in saved["lanes"] for at, _ in lane["changes"]))
        self.assertEqual(saved["lanes"][0]["changes"][0], [now - lanes.KEPT, "IDLE"])
        self.assertRegex(states(strip_of(self.restarted(7 * 3600), "fig", 80, now)), r"^▁+$")

    def test_a_missing_or_damaged_file_starts_an_empty_strip(self):
        good = {"at": T0, "lanes": [{"key": ["claude", "id-fig", "", 1], "name": "fig", "seen": T0, "changes": [[T0, "WORKING"]]}]}
        damaged = [
            b"",
            b"{",
            b"\xff\xfe",
            b"[]",
            b"[" * 100000,
            json.dumps({**good, "at": "now"}).encode(),
            json.dumps({**good, "lanes": [{**good["lanes"][0], "key": ["claude", "id-fig", ""]}]}).encode(),
            json.dumps({**good, "lanes": [{**good["lanes"][0], "changes": [[T0, "STOPPED"]]}]}).encode(),
            json.dumps({**good, "lanes": [{**good["lanes"][0], "changes": [[T0, "WORKING"], [T0 - 5, "IDLE"]]}]}).encode(),
            json.dumps({**good, "at": float("nan")}).encode(),
            json.dumps({**good, "at": 10**400}).encode(),
        ]
        self.assertFalse(self.path.exists())
        self.assertEqual(self.restarted(10).lanes, {})
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(good), encoding="utf-8")
        self.assertTrue(self.restarted(10).lanes)
        for data in damaged:
            with self.subTest(data=data[:60]):
                self.path.write_bytes(data)
                strips = self.restarted(10)
                self.assertEqual(strips.lanes, {})

    def test_a_restart_right_after_a_save_keeps_the_strip(self):
        strips = lanes.Lanes(T0)
        sessions = [one("fig", Group.WORKING)]
        view = cockpit.View()
        view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
        strips.update(view.rows, T0 + 0.96)
        strips.save(self.path, T0 + 0.96)
        restarted = lanes.Lanes(T0 + 0.97)
        restarted.restore(self.path, T0 + 0.97)
        self.assertEqual([lane.name for lane in restarted.lanes.values()], ["fig"])
        self.assertEqual(restarted.lanes[("claude", "id-fig", "", 1)].changes, [(T0, Group.WORKING)])

    def test_a_link_or_a_loose_file_at_a_part_name_never_takes_the_write(self):
        self.path.parent.mkdir(parents=True)
        victim = self.path.parent.parent / "victim"
        victim.write_text("keep me", encoding="utf-8")
        loose = self.path.parent / "strips.part"
        loose.symlink_to(victim)
        strips = lanes.Lanes(T0)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING)]}, 0, 2)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")
        loose.unlink()
        loose.write_text("old", encoding="utf-8")
        loose.chmod(0o644)
        strips.save(self.path, T0 + 2)
        self.assertFalse(self.path.is_symlink())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["lanes"][0]["name"], "fig")
        self.assertEqual(sorted(path.name for path in self.path.parent.iterdir()), [lanes.HISTORY, "strips.part"])

    def test_a_restored_name_is_cleaned_like_a_live_name(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"at": T0, "lanes": [{"key": ["claude", "id-fig", "", 1], "name": "fig\x1b]0;owned\x07\x1b[2J", "seen": T0, "changes": [[T0, "WORKING"]]}]}), encoding="utf-8")
        strips = self.restarted(10)
        self.assertEqual([lane.name for lane in strips.lanes.values()], ["fig ]0;owned  [2J"])

    def test_a_pipe_a_link_or_a_huge_file_at_the_history_starts_an_empty_strip(self):
        self.path.parent.mkdir(parents=True)
        good = self.path.parent / "good.json"
        good.write_text(json.dumps({"at": T0, "lanes": [{"key": ["claude", "id-fig", "", 1], "name": "fig", "seen": T0, "changes": [[T0, "WORKING"]]}]}), encoding="utf-8")
        os.mkfifo(self.path)
        found = []
        reader = threading.Thread(target=lambda: found.append(self.restarted(10).lanes), daemon=True)
        reader.start()
        reader.join(5)
        self.assertEqual(found, [{}])
        self.path.unlink()
        self.path.symlink_to(good)
        self.assertEqual(self.restarted(10).lanes, {})
        self.path.unlink()
        self.path.write_text(good.read_text(encoding="utf-8")[:-1] + " " * lanes.MOST_BYTES + "}", encoding="utf-8")
        self.assertEqual(self.restarted(10).lanes, {})

    def test_a_lane_whose_key_holds_a_path_is_never_saved_or_restored(self):
        strips = lanes.Lanes(T0)
        view = cockpit.View()
        for second in range(3):
            sessions = [one("fig", Group.WORKING), Session(Group.IDLE, "codex", "kiwi", "/home/someone/orchard", "x", T0, place="/home/someone/orchard")]
            view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            strips.update(view.rows, T0 + second)
        self.assertEqual(len(strips.lanes), 2)
        strips.save(self.path, T0 + 2)
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("/", text)
        self.assertEqual([lane["key"] for lane in json.loads(text)["lanes"]], [["claude", "id-fig", "", 1]])
        self.path.write_text(json.dumps({"at": T0, "lanes": [{"key": ["codex", "kiwi", "/home/someone/orchard", 1], "name": "kiwi", "seen": T0, "changes": [[T0, "IDLE"]]}, {"key": ["claude", "id-fig", "", 1], "name": "fig", "seen": T0, "changes": [[T0, "WORKING"]]}]}), encoding="utf-8")
        self.assertEqual(list(self.restarted(10).lanes), [("claude", "id-fig", "", 1)])

    def test_a_codex_or_copilot_name_stays_hidden_after_a_restart_in_a_multiplexer(self):
        def seen(strips, now, raw, environment):
            with mock.patch.dict(os.environ, environment, clear=True), mock.patch("sys.stdout.isatty", return_value=True):
                shown, _ = privacy.hide(raw)
            view = cockpit.View()
            view.update(shown, cockpit.identities(raw), lambda session: session.folder, lambda session: {}, lambda session: [])
            strips.update(view.rows, now)

        raw = [Session(Group.WORKING, tool, f"secret-{tool}", "/home/someone/orchard", "x", T0, id=f"{tool}-1", tab_name=f"tab-{tool}") for tool in privacy.CODEX_OR_COPILOT_TOOLS]
        strips = lanes.Lanes(T0)
        for second in range(3):
            seen(strips, T0 + second, raw, {"TERM": "xterm-256color"})
        self.assertEqual(sorted(lane.name for lane in strips.lanes.values()), ["secret-codex", "secret-copilot"])
        strips.save(self.path, T0 + 2)
        self.assertNotIn("secret", self.path.read_text(encoding="utf-8"))
        gone = self.restarted(10)
        self.assertEqual(sorted(lane.name for lane in gone.lanes.values()), ["codex", "copilot"])
        live = self.restarted(10)
        seen(live, T0 + 10, raw, {"TERM": "xterm-256color", "TMUX": "/tmp/tmux-1/default,1,0"})
        self.assertEqual(sorted(lane.name for lane in live.lanes.values()), ["tab-codex", "tab-copilot"])

    def test_a_large_history_is_cut_from_the_oldest_end_to_fit_what_the_load_accepts(self):
        strips = lanes.Lanes(T0)
        now = T0 + 6000
        for number in range(9):
            lane = lanes.Lane(f"lane-{number}", seen=now)
            for second in range(5000):
                lane.change(T0 + 1000 + second, Group.WORKING if second % 2 else Group.IDLE)
            strips.lanes[("claude", f"id-{number}", "", 1)] = lane
        strips.updated_at = now
        strips.save(self.path, now)
        self.assertLessEqual(self.path.stat().st_size, lanes.MOST_BYTES)
        restored = lanes.Lanes(now)
        restored.restore(self.path, now)
        self.assertEqual(len(restored.lanes), 9)
        for key, lane in restored.lanes.items():
            self.assertEqual(lane.changes[-1], strips.lanes[key].changes[-1])
            self.assertGreater(len(lane.changes), 1000)

    def test_a_save_removes_part_files_older_than_a_minute(self):
        self.path.parent.mkdir(parents=True)
        old, new = self.path.parent / ".strips-old.part", self.path.parent / ".strips-new.part"
        for part in (old, new):
            part.write_text("{", encoding="utf-8")
        os.utime(old, (time.time() - 120, time.time() - 120))
        lanes.Lanes(T0).save(self.path, T0)
        self.assertEqual(sorted(path.name for path in self.path.parent.iterdir()), [new.name, lanes.HISTORY])

    def test_the_saved_file_is_private_and_whole(self):
        strips = lanes.Lanes(T0)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING)]}, 0, 5)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(path.name for path in self.path.parent.iterdir()), [lanes.HISTORY])

    def test_the_strip_is_saved_at_most_once_a_minute(self):
        strips = lanes.Lanes(T0)
        saved = []
        for second in range(181):
            self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING)]}, second, second + 1)
            at = json.loads(self.path.read_text(encoding="utf-8"))["at"]
            if not saved or saved[-1] != at:
                saved.append(at)
        self.assertEqual(saved, [T0, T0 + 60, T0 + 120, T0 + 180])

    def test_a_save_that_cannot_write_does_not_stop_the_cockpit(self):
        self.path.parent.parent.joinpath("steer-it").write_text("a file, not a folder", encoding="utf-8")
        strips = lanes.Lanes(T0)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING)]}, 0, 3)
        strips.save(self.path, T0 + 3)
        self.assertIn("▆", strip_of(strips, "fig", 80, T0 + 3))


if __name__ == "__main__":
    unittest.main()
