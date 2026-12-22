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

    def test_each_session_is_one_lane_with_its_turns_its_state_and_a_time_axis(self):
        self.run_plan({"fig": [(0, Group.IDLE), (60, Group.WORKING), (180, Group.IDLE)], "kiwi": [(0, Group.IDLE), (240, Group.WORKING)]}, 300)
        lines = [states(line.text) for line in self.lanes.lines(5, 120, T0 + 300)]
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], r"^  kiwi +▁+▆+   ● works 1m +1 turn · 1m work$")
        self.assertRegex(lines[1], r"^  fig +▁+▆+▁+   ○ idle 2m +1 turn · 2m work$")
        self.assertRegex(lines[2], r"^( +\d\d:\d\d){2,}$")
        self.assertTrue(all(len(line) <= 120 for line in lines))

    def test_a_short_turn_is_still_seen_and_a_wait_is_red(self):
        self.run_plan({"fig": [(0, Group.IDLE), (500, Group.WORKING), (505, Group.WAITING), (520, Group.IDLE)]}, 3600)
        line = self.lanes.lines(5, 100, T0 + 3600)[0]
        self.assertIn("▆", line.text)
        self.assertIn((cockpit.NEEDS_LINE), [mark[2] for mark in line.marks])

    def test_time_away_is_unknown_and_no_work(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 600, skip=((100, 500),))
        line = self.lanes.lines(5, 100, T0 + 600).pop(0).text
        self.assertIn("·", line)
        self.assertRegex(line, r"1 turn · 3m work$")

    def test_working_and_waiting_lanes_come_first_and_rows_are_limited(self):
        self.run_plan({"apple": [(0, Group.IDLE), (10, Group.WORKING), (20, Group.IDLE)], "pear": [(0, Group.IDLE), (30, Group.WAITING)], "plum": [(0, Group.IDLE)]}, 60)
        names = [line.text.split()[0] for line in self.lanes.lines(3, 100, T0 + 60)]
        self.assertEqual(names[:2], ["pear", "apple"])
        self.assertEqual(len(names), 3)

    def test_a_session_that_leaves_ends_its_lane_and_its_work(self):
        self.run_plan({"fig": [(0, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 60)
        for second in range(60, 3600, 30):
            self.view.update([one("kiwi", Group.IDLE)], cockpit.identities([one("kiwi", Group.IDLE)]), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
        self.lanes.with_ended = True
        fig = next(line.text for line in self.lanes.lines(5, 120, T0 + 3600) if "fig" in line.text)
        clock = time.strftime("%H:%M", time.localtime(T0 + 59))
        self.assertRegex(states(fig), rf"▆ +× ended {clock} +1 turn · 1m work$")

    def test_work_after_an_answered_question_is_a_turn_and_a_clock_jump_keeps_order(self):
        self.run_plan({"fig": [(0, Group.WAITING), (10, Group.WORKING), (60, Group.IDLE)]}, 70)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 70)[0].text, r"1 turn · 0m work$")
        self.lanes.update(self.view.rows, T0 - 3600)
        lane = next(iter(self.lanes.lanes.values()))
        self.assertEqual(lane.times, sorted(lane.times))

    def test_a_long_state_never_runs_into_the_score(self):
        self.run_plan({"fig": [(0, Group.UNKNOWN)]}, 11400, step=4)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 11400)[0].text, r"\? works or waits 3h 10m {2,}no turn yet$")

    def test_a_wait_inside_a_turn_is_the_same_turn(self):
        self.run_plan({"fig": [(0, Group.IDLE), (10, Group.WORKING), (20, Group.WAITING), (30, Group.WORKING), (40, Group.IDLE)]}, 60)
        self.assertRegex(self.lanes.lines(5, 120, T0 + 60)[0].text, r"1 turn · 0m work$")

    def test_every_line_fits_at_every_width_and_wide_names_keep_the_column(self):
        self.run_plan({"名前のとても長いセッション": [(0, Group.IDLE), (5, Group.UNKNOWN)], "fig": [(0, Group.WORKING)]}, 30)
        for columns in range(20, 201):
            lines = self.lanes.lines(5, columns, T0 + 11400)
            self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in lines), columns)
            if columns >= 40:
                self.assertTrue(lines, columns)
        lanes_only = [line.text for line in self.lanes.lines(5, 120, T0 + 30)[:2]]
        starts = {cockpit.width_of(text[: next(index for index, character in enumerate(text) if character in "▆▁▄·┈┊")]) for text in lanes_only}
        self.assertEqual(len(starts), 1)

    def test_working_and_waiting_lanes_have_one_height_and_never_touch_the_lane_above(self):
        below_the_top = {" ", "·", "┈", "▁", "▂", "▃", "▄", "▅", "▆"}
        working, waiting = lanes.CELLS[lanes.Group.WORKING][0], lanes.CELLS["waits"][0]
        self.assertEqual(working, waiting)
        self.assertLessEqual({glyph for glyph, _ in lanes.CELLS.values()}, below_the_top)

    def test_two_draws_a_second_apart_without_a_change_are_the_same(self):
        self.run_plan({"fig": [(0, Group.IDLE), (30, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 125)
        bottom = cockpit.key_lines([("q", "quit")], 100, 2)

        def frame(now):
            return [line.text for line in cockpit.draw(self.view, [], now, 100, 40, bottom, self.lanes.lines).lines]

        self.assertEqual(frame(T0 + 127), frame(T0 + 128))

    def test_the_columns_never_narrow_while_the_cockpit_runs(self):
        def heads(names):
            sessions = [one(name, Group.IDLE) for name in names]
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            bottom = cockpit.key_lines([("q", "quit")], 100, 2)
            return next(line.text for line in cockpit.draw(self.view, [], T0, 100, 40, bottom).lines if "SESSION" in line.text)

        heads(["fig", "pear-long-worker-name"])
        for columns_of in (lambda text: text.index("TOOL"), lambda text: text.index("RECORD")):
            self.assertEqual(columns_of(heads(["fig", "pear-long-worker-name"])), columns_of(heads(["fig"])))

    def test_a_short_wait_and_a_lane_that_left_stay_in_the_strip_every_second(self):
        self.lanes = lanes.Lanes(T0 + 3)
        self.lanes.with_ended = True
        for second in range(3, 400):
            sessions = [one("fig", Group.WAITING if second < 5 else Group.IDLE)] + ([one("pear", Group.WORKING)] if second < 6 else [])
            self.view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
            for columns in (80, 120):
                drawn = self.lanes.lines(5, columns, T0 + second)
                texts = [line.text for line in drawn]
                self.assertTrue(any(mark[2] == cockpit.NEEDS_LINE and "▆" in line.text[mark[0] : mark[1]] for line in drawn if "fig" in line.text for mark in line.marks), (second, columns, texts))
                self.assertTrue(any("pear" in text for text in texts), (second, columns, texts))

    def test_a_working_lane_changes_once_a_minute(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 32)
        self.assertEqual([line.text for line in self.lanes.lines(5, 120, T0 + 31)], [line.text for line in self.lanes.lines(5, 120, T0 + 32)])

    def test_two_sessions_that_differ_at_the_end_of_a_long_name_look_different(self):
        for stem in ("orchard-worker-", "orchard-long-worker-", "orchard-very-long-pruning-worker-number-"):
            sessions = [one(stem + "1", Group.IDLE), one(stem + "2", Group.IDLE)]
            view = cockpit.View()
            view.update(sessions, cockpit.identities(sessions), lambda session: session.folder, lambda session: {}, lambda session: [])
            for columns in (50, 80, 100, 140, 200):
                rows = [line.text for line in cockpit.draw(view, [], T0, columns, 40, []).lines if line.row and not line.text[1:].startswith("     │ ")]
                self.assertEqual(len(rows), 2, (stem, columns))
                self.assertNotEqual(rows[0][6:].replace("▶", " "), rows[1][6:].replace("▶", " "), (stem, columns, rows))
                self.assertTrue(all(cockpit.width_of(row) <= columns for row in rows), (stem, columns))

    def test_the_time_axis_keeps_a_gap_between_its_times_at_80_columns(self):
        self.run_plan({"fig": [(0, Group.WORKING)]}, 600)
        axis = self.lanes.lines(5, 80, T0 + 600)[-1].text
        self.assertNotRegex(axis, r"\d\d:\d\d\d")

    def test_each_time_stands_under_its_grid_line_at_a_round_time(self):
        for zone in ("UTC", "Europe/Vienna", "Asia/Kathmandu"):
            with mock.patch.dict(os.environ, {"TZ": zone}):
                time.tzset()
                for columns, until in ((100, 5000), (160, 5000), (100, 700), (160, 10800), (120, 420)):
                    with self.subTest(zone=zone, columns=columns, until=until):
                        self.lanes = lanes.Lanes(T0)
                        self.run_plan({"fig": [(0, Group.IDLE)], "kiwi": [(0, Group.IDLE), (60, Group.WORKING)]}, until, step=4)
                        lines = self.lanes.lines(5, columns, T0 + until)
                        axis, fig = lines[-1].text, next(line.text for line in lines if "fig" in line.text)
                        middles = [found.start() + 2 for found in re.finditer(r"\d\d:\d\d", axis)]
                        self.assertGreaterEqual(len(middles), 2)
                        self.assertEqual(middles, [index for index, character in enumerate(fig) if character == "┊"])
                        self.assertEqual(len({later - earlier for earlier, later in zip(middles, middles[1:])}), 1)
                        minutes = [int(label[:2]) * 60 + int(label[3:]) for label in axis.split()]
                        self.assertEqual({(later - earlier) % 1440 for earlier, later in zip(minutes, minutes[1:])}, {(minutes[1] - minutes[0]) % 1440})
                        self.assertTrue(all(minute % ((minutes[1] - minutes[0]) % 1440) == 0 for minute in minutes), axis)
        time.tzset()

    def test_the_axis_always_names_a_time(self):
        for columns in (56, 60, 80, 84, 100):
            for since in range(0, 900, 60):
                for until in (10, 60, 120, 300, 700, 2400, 10800):
                    strip = lanes.Lanes(T0 + since)
                    strip.lanes[("claude", "fig", "", 1)] = lanes.Lane("fig", [(T0 + since, Group.WORKING)], [T0 + since], T0 + since + until)
                    axis = strip.lines(5, columns, T0 + since + until)[-1].text
                    self.assertRegex(axis, r"^ +\d\d:\d\d(   +\d\d:\d\d)*$", (columns, since, until))

    def test_ended_sessions_get_room_beside_many_live_ones_and_the_rest_is_counted(self):
        for count in (4, 8, 30):
            strip = lanes.Lanes(T0)
            for number in range(17):
                strip.lanes[("claude", f"old-{number}", "", 1)] = lanes.Lane(f"old-{number:02}", [(T0, Group.WORKING), (T0 + number, None)], [T0, T0 + number], T0 + number)
            for number in range(count):
                strip.lanes[("claude", f"new-{number}", "", 1)] = lanes.Lane(f"new-{number:02}", [(T0, Group.WORKING)], [T0], T0 + 60)
            folded = strip.lines(9, 100, T0 + 60)
            self.assertEqual((folded[-1].text, len(folded)), ("  × 17 ended, [l] shows them", min(count + 2, 9)))
            strip.with_ended = True
            for room in (3, 4, 9, 12):
                with self.subTest(count=count, room=room):
                    text = [line.text for line in strip.lines(room, 100, T0 + 60)]
                    live, ended = [line for line in text if "new-" in line], [line.split()[0] for line in text if "old-" in line]
                    self.assertEqual(len(text), room)
                    self.assertGreaterEqual(len(ended), max(len(live), 1) if count >= room else 1)
                    self.assertEqual(ended, [f"old-{number:02}" for number in range(16, 16 - len(ended), -1)])
                    self.assertEqual(text[-1], f"  … {count + 17 - len(live) - len(ended)} more do not fit in this window")

    def test_folded_sessions_do_not_stretch_the_axis(self):
        strip = lanes.Lanes(T0)
        strip.lanes[("claude", "old", "", 1)] = lanes.Lane("old", [(T0, Group.WORKING), (T0 + 60, None)], [T0, T0 + 60], T0 + 60)
        strip.lanes[("claude", "new", "", 1)] = lanes.Lane("new", [(T0 + 7000, Group.WORKING)], [T0 + 7000], T0 + 7600)
        self.assertGreater(strip.lines(5, 100, T0 + 7600)[0].text.count("▆"), 10)
        strip.with_ended = True
        self.assertLess(strip.lines(5, 100, T0 + 7600)[0].text.count("▆"), 5)

    def test_only_ended_sessions_take_one_line_and_go_after_three_hours(self):
        strip = lanes.Lanes(T0)
        strip.lanes[("claude", "old", "", 1)] = lanes.Lane("old", [(T0, Group.WORKING), (T0 + 60, None)], [T0, T0 + 60], T0 + 60)
        self.assertEqual([line.text for line in strip.lines(5, 100, T0 + 600)], ["  × 1 ended, [l] shows them"])
        self.assertEqual((strip.ended(T0 + 60 + lanes.LONGEST), strip.ended(T0 + 61 + lanes.LONGEST)), (1, 0))

    def test_the_axis_starts_near_the_first_data(self):
        self.lanes = lanes.Lanes(T0 - 7200)
        for until in range(420, 10800, 300):
            for columns in (100, 160):
                with self.subTest(until=until, columns=columns):
                    strip = lanes.Lanes(T0 - 7200)
                    view = cockpit.View()
                    for second in (0, until):
                        view.update([one("fig", Group.WORKING)], cockpit.identities([one("fig", Group.WORKING)]), lambda session: session.folder, lambda session: {}, lambda session: [])
                        strip.update(view.rows, T0 + second)
                    text = strip.lines(5, columns, T0 + until)[0].text[17:].split("   ")[0]
                    self.assertLess(len(text) - len(text.lstrip("┈┊")), len(text) * 0.4, text)

    def test_seventeen_ended_sessions_take_one_line_and_l_shows_them_dimmed_with_their_end(self):
        plan = {f"worker-{number:02}": [(number, Group.WORKING)] for number in range(17)}
        self.run_plan(plan, 60)
        for second in range(60, 1200, 5):
            self.view.update([one("fig", Group.IDLE)], cockpit.identities([one("fig", Group.IDLE)]), lambda session: session.folder, lambda session: {}, lambda session: [])
            self.lanes.update(self.view.rows, T0 + second)
        lines = self.lanes.lines(24, 100, T0 + 1200)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].text.startswith("  fig "))
        self.assertEqual(lines[2].text, "  × 17 ended, [l] shows them")
        self.view.ended_lanes = self.lanes.ended(T0 + 1200)
        self.assertIn(("l", "ended in timeline"), self.view.bar())
        self.view.press("l", T0)
        self.lanes.with_ended = self.view.past
        lines = self.lanes.lines(24, 100, T0 + 1200)
        self.assertEqual(len(lines), 19)
        self.assertTrue(lines[0].text.startswith("  fig "))
        clock = time.strftime("%H:%M", time.localtime(T0 + 59))
        for line in lines[1:18]:
            self.assertIn(f"× ended {clock}", line.text)
            self.assertLessEqual({style for _, _, style in line.marks}, {cockpit.GREY, lanes.FAINT, lanes.GRID[1]})
        self.view.press("l", T0)
        self.assertFalse(self.view.past)

    def test_a_session_that_ended_while_the_cockpit_was_closed_shows_when_it_was_last_seen(self):
        self.run_plan({"fig": [(0, Group.WORKING)], "kiwi": [(0, Group.IDLE)]}, 60)
        self.view.update([one("kiwi", Group.IDLE)], cockpit.identities([one("kiwi", Group.IDLE)]), lambda session: session.folder, lambda session: {}, lambda session: [])
        self.lanes.update(self.view.rows, T0 + 3000)
        self.lanes.with_ended = True
        fig = next(line.text for line in self.lanes.lines(5, 120, T0 + 3000) if "fig" in line.text)
        self.assertIn(f"× ended {time.strftime('%H:%M', time.localtime(T0 + 59))}", fig)

    def test_no_change_and_no_room_say_so(self):
        self.assertEqual([line.text.strip() for line in self.lanes.lines(5, 100, T0)], ["nothing has changed yet"])
        self.run_plan({"fig": [(0, Group.WORKING)]}, 10)
        self.assertEqual(self.lanes.lines(2, 100, T0 + 10), [])
        self.assertEqual(self.lanes.lines(5, 26, T0 + 10), [])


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
            self.assertEqual(strips.lines(5, columns, T0 + 2400), through.lines(5, columns, T0 + 2400), columns)
        fig = next(line.text for line in strips.lines(5, 120, T0 + 2400) if "fig" in line.text)
        self.assertRegex(states(fig), r"▁+▆+▁+·+▁+ ")
        self.assertIn(("away", T0 + 1199), [(state, at) for at, state in next(lane for lane in strips.lanes.values() if lane.name == "fig").changes])

    def test_a_strip_is_not_empty_right_after_the_start(self):
        kept = lanes.Lanes(T0)
        self.watch(cockpit.View(), kept, {"fig": [(0, Group.IDLE), (60, Group.WORKING)]}, 0, 600)
        kept.save(self.path, T0 + 599)
        texts = [line.text for line in self.restarted(900).lines(5, 120, T0 + 900)]
        self.assertRegex(states(texts[0]), r"^  fig +▁+▆+")
        self.assertNotIn("nothing has changed yet", " ".join(texts))

    def test_history_older_than_three_hours_is_dropped_from_the_saved_file(self):
        strips = lanes.Lanes(T0)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.WORKING), (600, Group.IDLE)], "kiwi": [(0, Group.IDLE)]}, 0, 120, step=4)
        self.watch(cockpit.View(), strips, {"fig": [(0, Group.IDLE)]}, 120, 4 * 3600, step=4)
        now = T0 + 4 * 3600
        strips.save(self.path, now)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([lane["name"] for lane in saved["lanes"]], ["fig"])
        self.assertTrue(all(at >= now - lanes.LONGEST for lane in saved["lanes"] for at, _ in lane["changes"]))
        self.assertEqual(saved["lanes"][0]["changes"][0], [now - lanes.LONGEST, "IDLE"])
        self.assertRegex(states(self.restarted(4 * 3600).lines(5, 120, now)[0].text), r"^  fig +▁+   ○ idle")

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
        self.assertEqual([line.text.strip() for line in self.restarted(10).lines(5, 100, T0 + 10)], ["nothing has changed yet"])
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(good), encoding="utf-8")
        self.assertTrue(self.restarted(10).lanes)
        for data in damaged:
            with self.subTest(data=data[:60]):
                self.path.write_bytes(data)
                strips = self.restarted(10)
                self.assertEqual(strips.lanes, {})
                self.assertEqual([line.text.strip() for line in strips.lines(5, 100, T0 + 10)], ["nothing has changed yet"])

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
        self.assertEqual(restarted.lanes[("claude", "id-fig", "", 1)].changes, [(T0 + 0.97, Group.WORKING)])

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
        self.assertFalse(any("\x1b" in line.text or "\x07" in line.text for line in strips.lines(5, 120, T0 + 10)))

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
        self.assertFalse(any("secret" in line.text for line in gone.lines(5, 120, T0 + 10)))
        live = self.restarted(10)
        seen(live, T0 + 10, raw, {"TERM": "xterm-256color", "TMUX": "/tmp/tmux-1/default,1,0"})
        self.assertEqual(sorted(lane.name for lane in live.lanes.values()), ["tab-codex", "tab-copilot"])
        self.assertFalse(any("secret" in line.text for line in live.lines(5, 120, T0 + 10)))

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
        self.assertTrue(strips.lines(5, 100, T0 + 3))


if __name__ == "__main__":
    unittest.main()
