import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from steer_it import cockpit, live, team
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
        self.assertIn("○ 3 idle helpers: [h]", "\n".join(line.text for line in team.draw(view, [], NOW, 100, 30, []).lines))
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

    def test_a_question_is_in_view_wherever_the_selection_is(self):
        for width, height in ((60, 24), (80, 24), (100, 30), (160, 48)):
            view = cockpit.View()
            view.tabs = True
            sessions = [one(str(i)) for i in range(1, 51)]
            update(view, sessions)
            view.choose(25)
            view.opened = True
            sessions[-1] = replace(sessions[-1], group=Group.WAITING, text="Keep the duck?")
            update(view, sessions)
            screen = team.draw(view, [], NOW, width, height, cockpit.key_lines(team.keys(view), width, 1), None, lambda s, w, h: ["flight"])
            self.assertTrue(screen.framed)
            self.assertEqual(len(screen.lines), height)
            self.assertIn("Keep the duck?", screen.lines[2].text)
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

    def test_l_shows_and_hides_the_live_screen_and_never_moves_the_selection(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        view.tabs = True
        update(view, [one("launch")])
        feed.update(view.rows, NOW)
        for opened in (False, True, False):
            screen = team.draw(view, [], NOW, 120, 45, [], feed, lambda s, w, h: ["flight"])
            text = "\n".join(line.text for line in screen.lines)
            self.assertEqual(("▆ works" in text, "flight" in text, screen.framed), (not opened, opened, opened))
            self.assertEqual(view.selected().session.name, "launch")
            self.assertEqual(dict(team.keys(view))["l"], "hide its screen" if opened else "its screen")
            view.press("l", NOW)

    def test_ended_sessions_get_a_strip_with_their_end_only_after_e(self):
        view, feed = cockpit.View(), live.Feed(NOW)
        update(view, [one("launch"), one("old")])
        feed.update(view.rows, NOW)
        update(view, [one("launch")])
        feed.update(view.rows, NOW + 1)
        view.ended_lanes = feed.lanes.ended(NOW + 1)
        for shown in (False, True, False):
            text = "\n".join(line.text for line in team.draw(view, [], NOW + 1, 120, 30, [], feed).lines)
            self.assertEqual(bool(re.search(r"× ended +old .*\d\d:\d\d", text)), shown)
            self.assertIn("[e] hide ended" if shown else "× 1 ended: [e]", text)
            view.press("e", NOW)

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
            self.assertEqual(source.lanes.ended(NOW + 1), 0)
            update(view, [one("launch"), helper(1, Group.WORKING)])
            source.update(view.rows, NOW + 2, view.hidden)
            update(view, [one("launch")])
