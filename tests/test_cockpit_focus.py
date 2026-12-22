import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, live, watch
from steer_it.session import Group, Kind, Session
from tests.test_cockpit import NOW, one


def helper(index, group=Group.IDLE):
    return Session(group, "codex", "", "", "", NOW, kind=Kind.STARTED, id=str(index))


def update(view, sessions, told=None, prompts=None):
    keys = cockpit.identities(sessions)
    view.update([replace(s, id="") for s in sessions], keys, lambda s: s.folder, lambda s: told or {}, lambda s: prompts or [])


class Focus(unittest.TestCase):
    def test_idle_helpers_fold_and_expand_under_safe_stable_labels(self):
        view = cockpit.View()
        sessions = [one("fig", Group.IDLE), helper(1), helper(2), helper(3)]
        update(view, sessions)
        self.assertEqual([row.session.name for row in view.rows], ["fig"])
        self.assertIn(("h", "show 3 idle helpers"), view.bar())
        view.press("h", NOW)
        update(view, sessions)
        labels = {row.key: row.name for row in view.rows}
        self.assertEqual(len(set(labels.values())), 4)
        self.assertTrue(all(row.name.startswith("helper ") and not row.session.name for row in view.rows if row.session.tool == "codex"))
        update(view, list(reversed(sessions)))
        self.assertEqual(labels, {row.key: row.name for row in view.rows})
        view.press("h", NOW)
        update(view, sessions)
        self.assertEqual(view.selected().session.name, "fig")
        self.assertEqual(len(view.rows), 1)

    def test_helpers_with_work_questions_or_prompts_stay_visible(self):
        for session, told, prompts in (
            (helper(1, Group.WORKING), {}, []),
            (helper(1, Group.WAITING), {}, []),
            (helper(1, Group.UNKNOWN), {}, []),
            (helper(1), {"question": "Can I start?"}, []),
            (helper(1), {}, [{"id": "test"}]),
            (replace(helper(1), asked="allow?"), {}, []),
            (replace(helper(1), kind=Kind.WINDOW), {}, []),
        ):
            view = cockpit.View()
            update(view, [session], told, prompts)
            self.assertEqual(len(view.rows), 1)

    def test_history_survives_folding_and_restart_without_a_phantom_row(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        sessions = [one("lead"), helper(1, Group.WORKING)]
        update(view, sessions)
        feed.update(view.rows, NOW)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history"
            feed.lanes.save(path, NOW)
            feed = live.Feed(NOW)
            feed.lanes.restore(path, NOW + 1)
        for offset, expanded in enumerate((False, True, False), 1):
            if offset > 1:
                view.press("h", NOW)
            update(view, [sessions[0], helper(1)])
            feed.update(view.rows, NOW + offset, view.hidden)
            lines = feed.lanes.lines(10, 140, NOW + offset)
            self.assertEqual(len(lines), 3 if expanded else 2)
            if expanded:
                line = next(line for line in lines if "helper " in line.text)
                self.assertIn("1 turn", line.text)

    def test_waiting_question_and_preview_survive_scrolling(self):
        for width, height in ((80, 24), (100, 30), (160, 48)):
            view = cockpit.View()
            view.tabs = True
            view.tab_of = lambda session: int(session.name)
            sessions = [one(str(i)) for i in range(1, 51)]
            update(view, sessions)
            view.choose(25)
            sessions[-1] = replace(sessions[-1], group=Group.WAITING, text="Keep the duck?")
            update(view, sessions)
            keys = cockpit.key_lines([*view.bar(), *watch.COMMON_KEYS], width, 3)
            screen = cockpit.draw(view, [], NOW, width, height, keys, live.Feed(NOW).lines, lambda s, w, h: ["flight"])
            self.assertTrue(screen.framed)
            self.assertEqual(len(screen.lines), height)
            self.assertTrue(any("Keep the duck?" in line.text for line in screen.lines))
            self.assertEqual(view.selected().number, 25)
            view.press("w", NOW)
            self.assertEqual(view.selected().session.name, "50")


    def test_idle_helper_does_not_redirect_the_selection(self):
        view = cockpit.View()
        update(view, [helper(1, Group.WORKING)])
        update(view, [helper(1), one("fig")])
        self.assertIsNone(view.selected())
        view.press("h", NOW)
        update(view, [helper(1), one("fig")])
        self.assertEqual(view.selected().session.kind, Kind.STARTED)

    def test_timeline_and_preview_switch_without_moving_the_selection(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        view.tabs = True
        view.tab_of = lambda session: 1
        update(view, [one("launch")])
        feed.update(view.rows, NOW)
        for history in (False, True, False):
            screen = cockpit.draw(view, [], NOW, 120, 45, [], feed.lines, lambda s, w, h: ["flight"])
            self.assertEqual(any("LIVE since" in line.text for line in screen.lines), history)
            self.assertEqual(screen.framed, not history)
            self.assertEqual(view.selected().session.name, "launch")
            view.press("l", NOW)

    def test_l_names_and_does_the_next_step_in_every_state(self):
        for hosted, ended, steps in (
            (True, 3, ["timeline", "ended in timeline", "preview", "timeline"]),
            (True, 0, ["timeline", "preview", "timeline"]),
            (False, 3, ["ended in timeline", "hide ended in timeline", "ended in timeline"]),
            (False, 0, [None]),
        ):
            for tabs in (True, False) if not hosted else (True,):
                with self.subTest(hosted=hosted, ended=ended, tabs=tabs):
                    view, feed = cockpit.View(), live.Feed(NOW)
                    view.tabs = tabs
                    view.tab_of = lambda session, hosted=hosted: 1 if hosted else None
                    update(view, [one("launch"), *(one(f"old-{number}") for number in range(ended))])
                    feed.update(view.rows, NOW)
                    update(view, [one("launch")])
                    feed.update(view.rows, NOW + 1)
                    looks = []
                    for step in steps:
                        view.ended_lanes, feed.lanes.with_ended = feed.lanes.ended(NOW + 1), view.past
                        screen = cockpit.draw(view, [], NOW + 1, 120, 45, [], feed.lines, lambda s, w, h: ["flight"] if hosted else None)
                        looks.append([line.text for line in screen.lines])
                        self.assertEqual(dict(view.bar()).get("l"), step)
                        view.press("l", NOW)
                    for before, after in zip(looks, looks[1:]):
                        self.assertNotEqual(before, after)
                    if len(steps) > 1:
                        self.assertEqual(looks[0], looks[len(steps) - 1])

    def test_the_screen_and_the_key_l_agree_and_hold_still_at_any_size(self):
        for hosted, history, past, live_ones in ((False, False, False, 1), (False, False, True, 2), (False, False, False, 8), (True, False, False, 1), (True, True, False, 1), (True, True, True, 1), (True, True, False, 3), (True, True, False, 8)):
            view, feed = cockpit.View(), live.Feed(NOW)
            view.tabs, view.history, view.past = hosted, history, past
            view.tab_of = lambda session, hosted=hosted: 1 if hosted else None
            update(view, [one(str(number)) for number in range(live_ones + 2)])
            feed.update(view.rows, NOW)
            update(view, [one(str(number)) for number in range(live_ones)])
            feed.update(view.rows, NOW + 1)
            view.ended_lanes, feed.lanes.with_ended = feed.lanes.ended(NOW + 1), past
            sizes = [(columns, rows) for columns in range(72, 113, 4) for rows in range(12, 34)]
            for columns, rows in [*sizes, *reversed(sizes)]:
                with self.subTest(hosted=hosted, history=history, past=past, live=live_ones, columns=columns, rows=rows):
                    frames = [self.frame(view, feed, columns, rows, hosted) for _ in range(2)]
                    self.assertEqual(*frames)
                    timeline = any("LIVE since" in text for text in frames[0])
                    offered = dict(view.bar()).get("l", "")
                    ended = timeline and (not hosted or (history and not past))
                    self.assertEqual("ended" in offered, ended)
                    if hosted and not ended:
                        self.assertEqual(offered, "preview" if history else "timeline")
                    named = re.findall(r"\[l\] ([a-z ]+?) *(?:\[|$)", frames[0][-1] + "\n".join(frames[0][-6:]), re.M)
                    self.assertLessEqual(set(named), {offered})

    def test_the_first_frame_names_what_l_does_when_the_page_key_comes_into_the_bar_too(self):
        keys = [watch.STOP_KEY, *watch.COMMON_KEYS[:-1], ("a", "activity off"), ("m", "mouse off"), watch.COMMON_KEYS[-1]]
        for live_ones in (5, 6, 7):
            with self.subTest(live=live_ones):
                view, feed = cockpit.View(), live.Feed(NOW)
                view.tabs, view.history, view.tab_of = True, True, lambda session: 1
                update(view, [one(str(number)) for number in range(live_ones + 2)])
                feed.update(view.rows, NOW)
                update(view, [one(str(number)) for number in range(live_ones)])
                feed.update(view.rows, NOW + 1)
                view.ended_lanes = feed.lanes.ended(NOW + 1)
                shown = "\n".join(self.frame(view, feed, 60, 26, True, keys))
                self.assertIn(f"[l] {dict(view.bar())['l']}", shown)

    def frame(self, view, feed, columns, rows, hosted, keys=watch.COMMON_KEYS):
        starter = mock.Mock(panel=None, stopping=None, told="")
        _, screen = watch._fitted(
            view,
            lambda bar: [*bar, *keys],
            lambda shown, tallest: watch._bottom(starter, shown, columns, rows, tallest=tallest),
            lambda below: cockpit.draw(view, [], NOW + 1, columns, rows, below, feed.lines, (lambda s, w, h: ["flight"]) if hosted else None),
            columns,
            rows,
        )
        return [line.text for line in screen.lines]

    def test_l_is_not_offered_when_the_timeline_has_no_room(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        update(view, [one(str(number)) for number in range(5)])
        feed.update(view.rows, NOW)
        update(view, [one(str(number)) for number in range(4)])
        feed.update(view.rows, NOW + 1)
        view.ended_lanes = feed.lanes.ended(NOW + 1)
        for rows, offered in ((24, False), (60, True), (24, False)):
            with self.subTest(rows=rows):
                screen = cockpit.draw(view, [], NOW + 1, 100, rows, [], feed.lines)
                self.assertEqual(any("LIVE since" in line.text for line in screen.lines), offered)
                self.assertEqual("l" in dict(view.bar()), offered)
                view.press("l", NOW)
                self.assertEqual(view.past, offered)
                view.past = False

    def test_a_folded_helper_that_exits_stays_out_of_the_timeline_after_restart(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        update(view, [one("launch"), helper(1)])
        feed.update(view.rows, NOW, view.hidden)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history"
            feed.lanes.save(path, NOW)
            restored = live.Feed(NOW)
            restored.lanes.restore(path, NOW + 1)
        update(view, [one("launch")])
        for source in (feed, restored):
            source.update(view.rows, NOW + 1, view.hidden)
            self.assertEqual(len(source.lanes.lines(10, 140, NOW + 1)), 2)
            update(view, [one("launch"), helper(1, Group.WORKING)])
            source.update(view.rows, NOW + 2, view.hidden)
            self.assertEqual(len(source.lanes.lines(10, 140, NOW + 2)), 3)
            update(view, [one("launch")])
