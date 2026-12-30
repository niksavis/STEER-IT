import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, codex_usage, copilot_usage, frames, live, scene, spotlight, team
from steer_it.session import Group, Session
from tests.test_cockpit import NOW, one

BOXES = 110


def limits(primary=None, secondary=None, at="1970-01-01T02:46:40Z"):
    return {"timestamp": at, "type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": {"limit_id": "codex", "primary": primary, "secondary": secondary}}}


class CodexUsageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        (self.home / "steer-it").mkdir()
        (self.home / "steer-it" / "config.toml").write_text("read_sessions = true\n")
        patcher = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home), "XDG_STATE_HOME": str(self.home / "state")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, *events, day="2026/12/17", name="rollout-2026-12-17T10-00-00-a.jsonl", stamp=None):
        folder = self.home / "sessions" / day
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text("".join(json.dumps(event) + "\n" for event in events))
        if stamp is not None:
            os.utime(path, (stamp, stamp))
        return path

    def test_no_session_file_is_no_source(self):
        self.assertIsNone(codex_usage.windows())

    def test_the_last_reading_of_the_newest_session_counts(self):
        week = {"used_percent": 1.0, "window_minutes": 10080, "resets_at": NOW + 3600}
        self.session(limits({**week, "used_percent": 40.0}), stamp=1)
        self.session(limits(week), limits({**week, "used_percent": 12.5}, {"used_percent": 3, "window_minutes": 300, "resets_at": NOW + 60}), name="rollout-b.jsonl", stamp=2)
        self.assertEqual(codex_usage.windows(), {"seven_day": {"used_percentage": 12.5, "resets_at": NOW + 3600, "read_at": NOW}, "five_hour": {"used_percentage": 3.0, "resets_at": NOW + 60, "read_at": NOW}})

    def test_a_session_without_a_reading_falls_back_to_an_older_one_and_bad_lines_are_skipped(self):
        self.session(limits({"used_percent": 7, "window_minutes": 10080, "resets_at": NOW + 1}), stamp=1)
        path = self.session({"type": "session_meta"}, name="rollout-b.jsonl", stamp=2)
        path.write_text(path.read_text() + '{"rate_limits": broken\n' + json.dumps(limits({"used_percent": True, "window_minutes": 10080, "resets_at": 1})) + "\n")
        self.assertEqual(codex_usage.windows(), {})
        path.write_text('{"type": "session_meta"}\n')
        self.assertEqual(codex_usage.windows()["seven_day"]["used_percentage"], 7.0)

    def test_a_resumed_session_in_an_old_folder_counts_when_it_was_written_last(self):
        self.session(limits({"used_percent": 12, "window_minutes": 10080, "resets_at": NOW + 1}), stamp=1)
        for day in ("2026/12/14", "2026/12/15", "2026/12/16"):
            self.session({"type": "session_meta"}, day=day, stamp=0)
        self.session(limits({"used_percent": 80, "window_minutes": 10080, "resets_at": NOW + 1}), day="2026/11/02", stamp=5)
        self.assertEqual(codex_usage.windows()["seven_day"]["used_percentage"], 80.0)

    def test_strange_values_are_left_out_and_never_raise(self):
        self.session(limits({"used_percent": 10**400, "window_minutes": 10080, "resets_at": 1}, {"used_percent": 1, "window_minutes": [300], "resets_at": 1}))
        self.assertEqual(codex_usage.windows(), {})

    def test_a_damaged_line_or_percent_leaves_the_good_reading(self):
        week = {"used_percent": 40.0, "window_minutes": 10080, "resets_at": NOW + 3600}
        for name, line in {
            "deep nesting": '{"rate_limits": ' + "[" * 200_000,
            "a time before the first year": json.dumps(limits(week, at="0001-01-01T00:00:00")),
        }.items():
            with self.subTest(name):
                path = self.session(limits(week))
                path.write_text(path.read_text() + line + "\n")
                self.assertEqual(codex_usage.windows()["seven_day"]["used_percentage"], 40.0)
        for percent in (-1, float("nan"), float("-inf")):
            with self.subTest(percent=percent):
                self.session(limits({**week, "used_percent": percent}))
                self.assertEqual(codex_usage.windows(), {})

    def test_an_unknown_window_length_is_left_out(self):
        self.session(limits({"used_percent": 9, "window_minutes": 60, "resets_at": NOW + 1}))
        self.assertEqual(codex_usage.windows(), {})


class PanelTest(unittest.TestCase):
    def feed(self, codex, copilot=None, limit=1900.0):
        feed = live.Feed(NOW)
        feed.windows = {"five_hour": {"used_percentage": 50, "resets_at": NOW + 600, "read_at": NOW}}
        feed.codex, feed.copilot, feed.limit = codex, copilot, limit
        return feed

    def screen(self, feed, columns, rows=45, sessions=(), details=True):
        view = cockpit.View()
        found = [one("fig"), *sessions]
        view.update(found, cockpit.identities(found), lambda one: one.folder, lambda one: {}, lambda one: [])
        view.details = details
        return scene.draw(view, [], NOW, columns, rows, [], feed).lines

    def usage(self, feed, columns=170):
        lines = self.screen(feed, columns)
        top = next(place for place, line in enumerate(lines) if "━ USAGE ━" in line.text)
        left = lines[top].text.rindex("┏") + 1
        inside = [(line, line.text[left:].rstrip(" ┃")) for line in lines[top + 1 : next(place for place in range(top, len(lines)) if lines[place].text.startswith("┗"))]]
        return [(line, text) for line, text in inside if text]

    def low(self, *asked, **more):
        return next(line.text.rstrip() for line in self.screen(*asked, **more) if "copilot" in line.text)

    def lines(self, codex, copilot=None, columns=170, limit=1900.0):
        return [text for _, text in self.usage(self.feed(codex, copilot, limit), columns)]

    def colour(self, line, text):
        place = line.text.rindex(text)
        return next((style for start, end, style in line.marks if start <= place < end), "")

    def month(self, spent):
        return copilot_usage.Month(spent, 3, NOW - 86400, NOW + 3 * 86400, NOW - 120)

    def test_each_limit_has_one_row_and_a_high_use_is_brighter(self):
        rows = self.usage(self.feed({"seven_day": {"used_percentage": 70, "resets_at": NOW + 7200, "read_at": NOW - 60}}, self.month(26)))
        claude, codex, copilot = (text for _, text in rows)
        self.assertRegex(claude, r"^ claude +5 hours +▆+▁+ +50% +used, resets in 10m$")
        self.assertRegex(codex, r"^ codex +week +▆+▁+ +70% +used, resets in 2h 00m$")
        self.assertRegex(copilot, r"^ copilot +month +▆▁+ +≥1% +used, ≥26/1900 this machine, resets \w+ \d+$")
        for sign in "▆%":
            self.assertEqual(len({text.index(sign) for text in (claude, codex)}), 1)
        self.assertEqual([self.colour(line, used) for (line, _), used in zip(rows, ("50%", "70%", "≥1%"), strict=True)], [f"1;{frames.TEXT}"] * 3)
        high = self.usage(self.feed({"seven_day": {"used_percentage": 90, "resets_at": NOW + 7200, "read_at": NOW}}))[1][0]
        self.assertEqual(self.colour(high, "90%"), f"1;{frames.WHITE}")


    def test_a_word_beside_the_number_says_that_little_is_left_in_each_view(self):
        waiting = Session(Group.WAITING, "claude", "kiwi", "", "", NOW - 60, "Go on?", id="kiwi")
        for columns, rows, board, sessions in ((168, 59, False, []), (168, 59, False, [waiting]), (168, 59, True, []), (168, 36, True, []), (120, 40, False, []), (80, 24, False, [])):
            for percent, word in ((84, "used"), (85, "high"), (94, "high"), (95, "almost used up"), (100, "used up")):
                feed = self.feed({}, None)
                feed.windows["five_hour"]["used_percentage"] = percent
                view = cockpit.View()
                found = [one("fig"), *sessions]
                view.update(found, cockpit.identities(found), lambda one: one.folder, lambda one: {}, lambda one: [])
                view.board = board
                text = "\n".join(line.text for line in scene.draw(view, [], NOW, columns, rows, [], feed).lines)
                with self.subTest(columns=columns, rows=rows, board=board, waits=bool(sessions), percent=percent):
                    self.assertRegex(text, rf"\b{percent}% +(used, )?{word}\b")
                    self.assertEqual("high" in text, word == "high")

    def test_the_words_never_push_a_tool_out_of_a_narrow_window(self):
        spent = {"seven_day": {"used_percentage": 97, "resets_at": NOW + 7200, "read_at": NOW - 700}}
        for columns in range(team.SIDE_BY_SIDE, BOXES):
            feed = self.feed(spent, self.month(1900 * 0.97))
            feed.windows["five_hour"]["used_percentage"] = 97
            line = self.low(feed, columns)
            with self.subTest(columns=columns):
                self.assertLessEqual(len(line), columns)
                self.assertRegex(line, r"claude 5h 97%.* │ codex .*≥97%.* │ copilot month ≥97%")

    def test_no_source_shows_no_number(self):
        codex, copilot = self.lines(None)[-2:]
        self.assertRegex(codex, r"^ codex +no source: no Codex session file was found$")
        self.assertRegex(copilot, r"^ copilot +no source: no Copilot session folder was found$")
        self.assertFalse(any(character.isdigit() or character == "%" for character in codex + copilot))


    def test_an_old_codex_reading_and_the_copilot_count_are_at_least(self):
        codex = self.lines({"seven_day": {"used_percentage": 20, "resets_at": NOW + 7200, "read_at": NOW - 700}})[-2]
        self.assertRegex(codex, r"≥20% used, .*read 11m ago$")
        self.assertIn("≥", self.lines({}, self.month(1900 * 0.9))[-1])

    def test_a_reading_from_before_its_reset_is_unknown(self):
        self.assertRegex(self.lines({"seven_day": {"used_percentage": 99, "resets_at": NOW - 1, "read_at": NOW - 9000}})[-2], r"^ codex +unknown: reset at \d\d:\d\d$")

    def test_the_limit_is_the_persons_and_spent_credits_fill_the_bar(self):
        self.assertRegex(self.lines({}, self.month(4000), limit=3800.0, columns=200)[-1], r"month +▆+ ≥100% used up, ≥4000/3800 this machine, resets \w+ \d+$")
        self.assertRegex(self.lines({}, self.month(4000), limit=3800.0, columns=160)[-1], r"month +▆+ ≥100% used up, ≥4000/3800 this machine, resets \w+ \d+$")
        self.assertRegex(self.lines({}, self.month(4000), limit=3800.0, columns=141)[-1], r"month +≥100% used up, ≥4000/3800 this machine, resets \w+ \d+$")
        self.assertRegex(self.lines({}, self.month(4000), limit=3800.0, columns=120)[-1], r"month +≥100% used up, ≥4000/3800 this machine$")
        self.assertEqual(copilot_usage.limit({"copilot_monthly_ai_credits": 3800}), 3800.0)
        for wrong in (0, 0.4, -1, True, "many", 10**12):
            self.assertEqual(copilot_usage.limit({"copilot_monthly_ai_credits": wrong}), 1900.0)

    def test_each_width_shows_the_three_tools_and_the_box_names_this_machine(self):
        self.assertEqual(len(self.lines({}, self.month(26))), 3)
        codex = {"seven_day": {"used_percentage": 40, "resets_at": NOW + 7200, "read_at": NOW}, "five_hour": {"used_percentage": 70, "resets_at": NOW + 60, "read_at": NOW}}
        for columns in range(BOXES, 201):
            with self.subTest(columns=columns):
                self.assertTrue(all(len(line.text) <= columns for line in self.screen(self.feed(codex, self.month(26)), columns)))
                claude, day, week, copilot = self.lines(codex, self.month(26), columns=columns)
                self.assertRegex(claude, r"^ claude .*50% +used, resets in 10m$")
                self.assertRegex(day, r"^ codex .*70% +used, resets in 1m$")
                self.assertRegex(week, r"^ +week .*40% +used, resets in 2h 00m$")
                self.assertRegex(copilot, r"^ copilot .*≥1% .*this machine")
        old = {"seven_day": {"used_percentage": 40, "resets_at": NOW + 7200, "read_at": NOW - 700}}
        for columns in range(team.SIDE_BY_SIDE, BOXES):
            for found, said in ((codex, "codex 5h 70%"), (old, "codex 11m old week ≥40%")):
                line = self.low(self.feed(found, self.month(26)), columns)
                with self.subTest(columns=columns, said=said):
                    self.assertLessEqual(len(line), columns)
                    self.assertRegex(line, rf"^ claude 5h 50%.* │ {said}.* │ copilot month ≥1%")

    def test_the_line_under_the_cards_names_each_tool(self):
        codex = {"seven_day": {"used_percentage": 90, "resets_at": NOW + 7200, "read_at": NOW}, "five_hour": {"used_percentage": 70, "resets_at": NOW + 60, "read_at": NOW}}
        waiting = Session(Group.WAITING, "claude", "kiwi", "", "", NOW - 60, "Go on?", id="kiwi")
        for columns in range(spotlight.LEAST_COLUMNS, 221, 7):
            line = self.low(self.feed(codex, self.month(26)), columns, 55, [waiting], details=False)
            with self.subTest(columns=columns):
                self.assertLessEqual(len(line), columns)
                self.assertRegex(line, r"^  claude 5 hours .*50% used\b.*   codex 5 hours .*70% used\b.*   week .*90% used\b.*   copilot month .*≥1% used\b")

    def test_a_row_without_source_never_pushes_the_others_out(self):
        feed = live.Feed(NOW)
        feed.windows = {"five_hour": {"used_percentage": 42, "resets_at": NOW + 600, "read_at": NOW}, "seven_day": {"used_percentage": 3, "resets_at": NOW + 7200, "read_at": NOW}}
        for columns in range(BOXES, 201):
            with self.subTest(columns=columns):
                claude, week, codex, copilot = [text for _, text in self.usage(feed, columns)]
                self.assertRegex(claude, r"5 hours +▆+▁+ +42%")
                self.assertRegex(week, r"week .* 3%")
                self.assertIn("no source", codex)
                self.assertIn("no source", copilot)
                self.assertTrue(all(len(line.text) <= columns for line in self.screen(feed, columns)))
        for columns in range(team.SIDE_BY_SIDE, BOXES):
            self.assertRegex(self.low(feed, columns), r"^ claude 5h 42%.* │ codex unknown │ copilot unknown", columns)


    def test_a_refresh_reads_codex_and_copilot_and_drops_strange_values(self):
        feed = live.Feed(NOW)
        with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", return_value={"seven_day": {"used_percentage": float("nan"), "resets_at": NOW + 1, "read_at": NOW}}), mock.patch.object(copilot_usage.Reader, "month", return_value=self.month(5)):
            feed.refresh(NOW)
        self.assertEqual((feed.codex, feed.copilot.spent), ({}, 5))
        for error in (OSError, TypeError, OverflowError):
            with mock.patch.object(live.pace, "windows", return_value={}), mock.patch.object(codex_usage, "windows", side_effect=error), mock.patch.object(copilot_usage.Reader, "month", side_effect=error):
                feed.read_at = None
                feed.refresh(NOW)
            self.assertIsNone(feed.codex)
            self.assertIsNone(feed.copilot)


if __name__ == "__main__":
    unittest.main()
