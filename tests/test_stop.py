import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import pace_report, pace_rule, stop
from steer_it.session import SourceError
from tests.test_goal import FakeLedger

NOW = 1_800_000_000
DAY = "2027-01-15"


def window(used, resets, read_at, readings=None):
    return {"used_percentage": used, "resets_at": resets, "read_at": read_at, "readings": readings or [[read_at, used]]}


class Stop(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.state = self.folder / "state"
        environment = mock.patch.dict(os.environ, {"BASICLY_USAGE_SNAPSHOT_DIR": folder.name, "XDG_STATE_HOME": str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.folder / "workspace"
        (self.root / "orchard" / ".git").mkdir(parents=True)
        self.notes, self.written = [], []

    def snapshot(self, five=20.0, seven=None):
        windows = {"five_hour": window(five, NOW + 3600, NOW - 60)}
        if seven is not None:
            windows["seven_day"] = window(seven, NOW + 4 * 86400, NOW - 60, [[NOW - 7200, seven - 1.0], [NOW - 60, seven]])
        document = {"format": "basicly.usage-snapshot", "version": 1, "writer": "statusline", "windows": windows}
        (self.folder / "statusline.json").write_text(json.dumps(document))

    def owner_stop(self, percent):
        (self.state / "steer-it").mkdir(parents=True, exist_ok=True)
        (self.state / "steer-it" / "pace.json").write_text(json.dumps({"stops": {DAY: {"percent": percent, "source": "owner 18:00 UTC"}}}))

    def ledger(self, root):
        records = {"dev-1": ("orchestration-record: made-up", "in_progress")} if root == self.root else {"plum-4": ("red CI", "open")}
        return FakeLedger(records, self.notes, self.written)

    def gate(self, purpose=None, record=""):
        return stop.gate(self.root, "orchard", purpose, record, NOW, ledger=self.ledger, scan=lambda text: None)

    def test_the_line_names_today_and_its_stop(self):
        self.snapshot(seven=3.0)
        self.owner_stop(100.0)
        found, over = stop.line(NOW)
        self.assertFalse(over)
        self.assertTrue(found.startswith("seven_day today: used 1.0 since "))
        self.assertTrue(found.endswith(", now at 3.0%, stop at 98.0%; new orders are not refused (run steer pace)"))
        self.assertEqual(stop.limits("one PR", found), f"one PR; {found}")
        self.assertEqual(stop.limits("one PR", found, "relayed"), f"one PR; {found}; relayed")

    def test_the_line_says_what_happens_to_an_order_and_contradicts_nothing(self):
        for used, percent, over, said in (
            (97.9, None, False, "now at 97.9%, stop at 98.0%; new orders are not refused"),
            (98.0, None, True, "now at 98.0%, stop at 98.0%; new orders are refused"),
            (96.0, 100.0, False, "now at 96.0%, stop at 98.0%; new orders are not refused"),
            (98.0, 100.0, True, "now at 98.0%, stop at 98.0%; new orders are refused"),
            (69.9, 70.0, False, "now at 69.9%, stop at 70.0% (owner 18:00 UTC); new orders are not refused"),
            (70.0, 70.0, True, "now at 70.0%, stop at 70.0% (owner 18:00 UTC); new orders are refused"),
        ):
            with self.subTest(used=used, stop=percent):
                self.snapshot(seven=used)
                self.owner_stop(percent) if percent else None
                found, refused = stop.line(NOW)
                self.assertEqual(refused, over)
                self.assertTrue(found.endswith(f", {said} (run steer pace)"), found)

    def test_a_week_over_an_even_daily_share_still_takes_new_orders(self):
        self.snapshot(seven=64.5)
        self.assertFalse(stop.line(NOW)[1])
        self.notes.append({"id": "dev-1#ev-1", "text": f"[goal {DAY} orchard]\nGoal: made-up"})
        self.assertEqual(self.gate()[1], "")
        self.assertEqual(self.written, [])

    def test_new_orders_are_refused_exactly_when_the_week_makes_steer_pace_say_finish(self):
        for percent in (None, 60.0, 97.0, 100.0):
            if percent:
                self.owner_stop(percent)
            for used in (10.0, 49.0, 50.0, 59.9, 60.0, 94.9, 95.0, 96.9, 97.0, 97.9, 98.0, 100.0):
                with self.subTest(stop=percent, used=used):
                    self.snapshot(five=20.0, seven=used)
                    found = next(each.answer for each in pace_report.judged(NOW) if each.usage.tool == "claude")
                    self.assertEqual(stop.line(NOW)[1], found.advice == pace_rule.FINISH)

    def test_an_old_or_missing_5_hour_reading_does_not_open_a_week_that_is_used(self):
        for age in (700, 7200, None):
            for used, percent, over in ((97.9, None, False), (98.0, None, True), (69.9, 70.0, False), (70.0, 70.0, True)):
                with self.subTest(age=age, used=used, stop=percent):
                    self.snapshot(seven=used)
                    self.owner_stop(percent or 100.0)
                    document = json.loads((self.folder / "statusline.json").read_text())
                    five = document["windows"].pop("five_hour")
                    if age:
                        document["windows"]["five_hour"] = {**five, "read_at": NOW - age}
                    (self.folder / "statusline.json").write_text(json.dumps(document))
                    found = next(each.answer for each in pace_report.judged(NOW) if each.usage.tool == "claude")
                    self.assertEqual((stop.line(NOW)[1], found.advice == pace_rule.FINISH), (over, over))

    def test_a_week_that_has_reset_refuses_no_order(self):
        self.snapshot(seven=99.0)
        ended = json.loads((self.folder / "statusline.json").read_text())
        ended["windows"]["seven_day"]["resets_at"] = NOW - 30
        (self.folder / "statusline.json").write_text(json.dumps(ended))
        self.assertEqual(stop.line(NOW), ("seven_day today: unknown (the window reset and has no reading yet); new orders are not refused (run steer pace)", False))

    def test_an_unknown_stop_is_named(self):
        self.assertEqual(stop.line(NOW), ("today's stop unknown (no fresh usage snapshot); run steer pace", False))
        self.snapshot()
        self.assertEqual(stop.line(NOW), ("today's stop unknown (no seven_day reading); run steer pace", False))

    def test_over_the_stop_needs_an_exempt_use_even_with_a_goal(self):
        self.snapshot(seven=60.0)
        self.owner_stop(50.0)
        self.notes.append({"id": "dev-1#ev-1", "text": f"[goal {DAY} orchard]\nGoal: made-up"})
        with self.assertRaisesRegex(SourceError, r"^steer send --order refuses a new order: seven_day is at or over today's stop \(seven_day today: .*\)\. Run steer pace; only the repair"):
            self.gate()
        found, exempt = self.gate("repair", "plum-4")
        self.assertTrue(found.endswith("; new orders are refused (run steer pace)"))
        self.assertEqual(exempt.splitlines()[0], f"[exempt {DAY} orchard repair plum-4]")

    def test_under_the_stop_a_goal_of_today_passes_without_a_note(self):
        self.snapshot(seven=3.0)
        self.notes.append({"id": "dev-1#ev-1", "text": f"[goal {DAY} orchard]\nGoal: made-up"})
        self.assertEqual(self.gate()[1], "")
        self.assertEqual(self.written, [])

    def test_stop_words_need_the_stop_purpose(self):
        for text in ("stop the lane", "hand over the work", "close the idle sessions", "wind down"):
            with self.assertRaisesRegex(SourceError, "refuses a goal that stops, ends or hands over work without --purpose stop"):
                stop.stop_words(text, None)
        stop.stop_words("stop the lane", "stop")
        stop.stop_words("ship the fix", None)

    def test_a_stop_order_needs_a_full_window_or_a_quoted_principal(self):
        self.snapshot(five=40.0, seven=3.0)
        with self.assertRaisesRegex(SourceError, r"^steer send --order --purpose stop refuses a stop: five_hour used is 40\.0%, under 90%"):
            stop.stop_order("one PR", NOW)
        self.assertEqual(stop.stop_order('principal 12:47Z: "stop now"', NOW), [])
        self.assertFalse(stop.quotes_principal('principal 25:61Z: "stop now"'))
        self.snapshot(five=95.0, seven=3.0)
        self.assertEqual(stop.stop_order("one PR", NOW), [])

    def test_a_stop_order_without_a_reading_warns(self):
        self.assertEqual(stop.stop_order("one PR", NOW), ["stop gate not applied: no fresh five_hour reading"])


if __name__ == "__main__":
    unittest.main()
