import json
import unittest
from datetime import UTC, datetime
from pathlib import Path

from steer_it import pace_rule
from steer_it.pace_rule import FEWER, FINISH, MORE, STEADY, UNKNOWN, Rule, Window, decide, target

NOW = 1_800_000_000
HOUR = 3600
ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / ".basicly" / "core" / "kit" / "pace" / "advice_cases.json"
LOST = Path(__file__).resolve().parent / "fixtures" / "pace_window.json"
IN_THE_KIT = {"start": MORE, "steady": STEADY, "fewer": FEWER, "finish": FINISH, "unknown": UNKNOWN}
DIFFERENT = {
    "90 percent is the setting hold": FINISH,
    "86 percent and the limit 14 minutes away": FEWER,
    "a week above its guard whose projection passes hold": MORE,
    "a week that must stop decides also when the 5-hour window fills too fast": FEWER,
    "the same with 5 sessions: the number that fits stays": FEWER,
    "both windows are at hold: the longer one decides": FINISH,
}


def short(used, per_hour, left_h, age_s=0, minutes=300):
    read_at = NOW - age_s
    return Window(minutes, used, NOW + left_h * HOUR, read_at, ((read_at - 1800, used - per_hour / 2), (read_at, used)))


def week(used, left_h, begun=None, age_s=0):
    first = used if begun is None else begun
    return Window(10080, used, NOW + left_h * HOUR, NOW - age_s, ((NOW + left_h * HOUR - 7 * 86400, 0.0), (NOW - 5 * HOUR, first), (NOW - age_s, used)))


class Examples(unittest.TestCase):
    def test_1_only_a_short_window(self):
        for per_hour, projected, advice in ((27, 94.0, MORE), (27.5, 95.0, STEADY), (32.5, 105.0, STEADY), (34, 108.0, FEWER)):
            with self.subTest(per_hour):
                found = decide([short(40, per_hour, 2)], Rule(), NOW)
                self.assertEqual((found.advice, found.target.percent), (advice, 100.0))
                self.assertAlmostEqual(found.projected, projected)

    def test_2_only_a_long_window(self):
        found = decide([Window(10080, 35, NOW + 84 * HOUR, NOW)], Rule(), NOW)
        self.assertEqual((found.advice, found.target.percent), (MORE, 100.0))
        self.assertAlmostEqual(found.projected, 70.0)

    def test_3_both_and_the_long_one_under_its_limit(self):
        found = decide([short(70, 20, 2), week(45, 80, begun=40)], Rule(), NOW)
        self.assertEqual((found.advice, found.target.percent, found.target.begun), (FEWER, 100.0, 40.0))
        self.assertAlmostEqual(found.projected, 110.0)

    def test_4_both_and_the_long_one_over_its_limit(self):
        now = NOW
        five = Window(300, 49, now + 1.3 * HOUR, now, ((now - 3.7 * HOUR, 0.0), (now - 1800, 41.9), (now, 49.0)))
        seven = Window(10080, 64, now + 115.8 * HOUR, now, ((now - 10 * HOUR, 57.0), (now, 64.0)))
        for share, goal, advice in (("slide", 87.8, MORE), ("even", 12.6, FEWER), ("full", 100.0, MORE)):
            with self.subTest(share):
                found = decide([five, seven], Rule(share=share), now)
                self.assertEqual(found.advice, advice)
                self.assertAlmostEqual(found.projected, 67.5, delta=0.05)
                self.assertAlmostEqual(found.target.percent, goal, delta=0.05)
                self.assertAlmostEqual(found.target.price, 14.3, delta=0.05)
                self.assertAlmostEqual(found.target.even, 12.6, delta=0.05)
                self.assertTrue(found.target.measured)

    def test_5_a_window_that_just_reset(self):
        five = Window(300, 1, NOW + 5 * HOUR - 240, NOW, ((NOW - 200, 0.0), (NOW, 1.0)))
        seven = Window(10080, 66, NOW + 114.5 * HOUR - 240, NOW, ((NOW - HOUR, 66.0), (NOW, 66.0)))
        found = decide([five, seven], Rule(), NOW, known=13.7)
        self.assertEqual((found.advice, found.why, found.projected, found.target.measured), (STEADY, pace_rule.YOUNG, None, False))
        for value, expected in ((found.target.percent, 71.5), (found.target.even, 10.8), (found.target.fit, 22.9), (found.target.weight, 0.32)):
            self.assertAlmostEqual(value, expected, delta=0.05)

    def test_6_a_reading_that_is_too_old(self):
        for age, advice in ((600, STEADY), (601, UNKNOWN)):
            with self.subTest(age):
                self.assertEqual(decide([short(60, 20, 2, age), week(20, 80)], Rule(), NOW).advice, advice)
        self.assertEqual(decide([week(20, 80, age_s=6 * HOUR)], Rule(), NOW).advice, MORE)
        self.assertEqual(decide([week(20, 80, age_s=6 * HOUR + 1)], Rule(), NOW).advice, UNKNOWN)


class SharedReadings(unittest.TestCase):
    def test_each_case_of_the_kit_gives_its_advice_or_a_named_difference(self):
        kit = json.loads(KIT.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(kit["cases"]), 19)
        self.assertLessEqual(set(DIFFERENT), {case["name"] for case in kit["cases"]})
        for case in kit["cases"]:
            with self.subTest(case["name"]):
                windows = [Window(each["minutes"], each["used_percent"], each["resets_at"], each["read_at"], tuple(map(tuple, each["readings"]))) for each in case["windows"]]
                expected = DIFFERENT.get(case["name"]) or IN_THE_KIT[case["advice"]]
                self.assertEqual(decide(windows, Rule(), kit["now"]).advice, expected)
                if case["name"] in DIFFERENT:
                    self.assertNotEqual(IN_THE_KIT.get(case["advice"]), expected)


class TheLostWindow(unittest.TestCase):
    def advices(self, share):
        lost = json.loads(LOST.read_text(encoding="utf-8"))
        given = {}
        for now in range(lost["now"] - 201 * 60, lost["now"] + 1, 60):
            windows = []
            for name in ("five_hour", "seven_day"):
                readings = tuple((at, used) for at, used in lost[name]["readings"] if at <= now)
                windows.append(Window(lost[name]["minutes"], readings[-1][1], lost[name]["resets_at"], readings[-1][0], readings))
            given[f"{datetime.fromtimestamp(now, UTC):%H:%M}"] = decide(windows, Rule(share=share), now, known=13.7).advice
        return given

    def test_the_default_says_one_more_when_the_old_advice_was_hold(self):
        given = self.advices("slide")
        self.assertEqual(given["13:12"], MORE)
        early = [advice for clock, advice in given.items() if clock < "11:26"]
        late = [advice for clock, advice in given.items() if clock > "12:25"]
        between = {advice for clock, advice in given.items() if "11:26" <= clock <= "12:25"}
        self.assertEqual((set(early), set(late)), ({MORE}, {MORE}))
        self.assertEqual(between, {MORE, STEADY, FEWER})
        self.assertEqual([clock for clock, advice in given.items() if advice == FEWER], ["11:27", "11:28", "11:30", "11:32"])

    def test_the_other_ways_to_share_the_week(self):
        self.assertEqual(set(self.advices("full").values()), {MORE})
        self.assertEqual(self.advices("even")["13:12"], FEWER)


class Targets(unittest.TestCase):
    def test_a_cost_that_is_not_measured_and_not_known_does_not_count(self):
        goal = target(short(20, 10, 2), week(61, 80, begun=60), Rule())
        self.assertEqual((goal.percent, goal.begun, goal.price), (100.0, 60.0, None))

    def test_the_settings_change_the_target(self):
        five, seven = short(20, 10, 2), week(61, 80, begun=60)
        for rule, expected in (
            (Rule(leads="short"), 100.0), (Rule(long_from=60.1), 100.0), (Rule(target=80, share="full"), 80.0), (Rule(target=80, leads="short"), 80.0),
            (Rule(share="even"), 40 / (83 / 5) / 10 * 100), (Rule(share="even", hours_per_day=12), 40 / (83 / 10) / 10 * 100),
        ):
            with self.subTest(rule):
                self.assertAlmostEqual(target(five, seven, rule, known=10.0).percent, expected)

    def test_a_long_window_that_leads_is_judged_alone(self):
        found = decide([short(80, 40, 2), Window(10080, 35, NOW + 84 * HOUR, NOW)], Rule(leads="long"), NOW)
        self.assertEqual((found.advice, found.by.minutes), (MORE, 10080))
        self.assertEqual(decide([short(90, 40, 2), week(35, 84)], Rule(leads="long"), NOW).advice, FINISH)

    def test_the_last_window_of_the_week_gets_all_that_is_left(self):
        for share in ("slide", "even", "full"):
            with self.subTest(share):
                self.assertAlmostEqual(target(short(10, 5, 4), week(96, 4, begun=95), Rule(share=share), known=10.0).percent, 50.0)


class Ends(unittest.TestCase):
    def test_near_the_end_it_says_finish(self):
        for windows, advice in (([short(89.9, 0, 2)], MORE), ([short(90, 0, 2)], FINISH), ([short(20, 5, 2), week(97.9, 80)], MORE), ([short(20, 5, 2), week(98, 80)], FINISH), ([week(98, 80, age_s=40 * HOUR)], FINISH)):
            with self.subTest(windows):
                self.assertEqual(decide(windows, Rule(), NOW).advice, advice)

    def test_a_stop_of_the_day_finishes_and_holds_back_near_it(self):
        five = short(20, 5, 2)
        for used, advice in ((38.9, MORE), (39.0, STEADY), (40.9, STEADY), (41.0, FINISH)):
            with self.subTest(used):
                self.assertEqual(decide([five, week(used, 80)], Rule(), NOW, stop=41.0).advice, advice)

    def test_after_the_reset_without_a_reading(self):
        for ago, advice in ((0, STEADY), (600, STEADY), (601, UNKNOWN)):
            with self.subTest(ago):
                self.assertEqual(decide([Window(300, 95, NOW - ago, NOW - ago - 60)], Rule(), NOW).advice, advice)

    def test_no_window_is_unknown(self):
        self.assertEqual(decide([], Rule(), NOW).advice, UNKNOWN)

    def test_a_day_is_short_and_two_days_are_long(self):
        self.assertEqual([Window(minutes, 1, NOW, NOW).short for minutes in (60, 1440, 1441, 44640)], [True, True, False, False])


if __name__ == "__main__":
    unittest.main()
