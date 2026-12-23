import re
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, live, openings, scene, team, watch
from steer_it.opening import Way
from steer_it.session import Group, Kind, Session

NOW = 1_790_000_000.0
NAMES = (
    "fix-login cart-totals billing email-footer job-runner search-index api-limits web-header mail-queue photo-grid docs-site color-theme "
    "empty-state blue-green map-tiles menu-order chart-axis file-upload key-rotate log-viewer nav-tabs old-imports pdf-merge demo-data dns-check "
    "error-page feature-list grid-lines help-texts image-crop"
).split()
QUESTIONS = (
    "Run the database migration now?",
    "Round each line, or only the total? The two differ by up to 3 cents.",
    "Delete the 14 test invoices from the shared database?",
    "Which address goes in the footer: the office or the support desk?",
    "",
)
WAITING = {3: 1, 12: 3, 50: 5, 120: 9}
TOOLS = ("claude", "codex", "copilot")

def crowd(count: int, waiting: int | None = None) -> list[tuple[Session, dict]]:
    waiting = WAITING.get(count, 0) if waiting is None else waiting
    made = []
    for place in range(count):
        name = NAMES[place % len(NAMES)] + (f"-{place // len(NAMES) + 1}" if place >= len(NAMES) else "")
        tool = TOOLS[place % 3 if place % 4 == 0 else 0]
        if place < waiting:
            made.append((Session(Group.WAITING, tool, name, "", "", NOW - 60 * (waiting - place), QUESTIONS[place % len(QUESTIONS)], id=name), {}))
        elif place < waiting + 2 and count > 3:
            role = ("orchestrator", "overseer")[place - waiting]
            made.append((Session((Group.WORKING, Group.IDLE)[place - waiting], "claude", role.capitalize(), "", "", NOW - 60 * (1 + 19 * (place - waiting)), id=role), {"role": role}))
        else:
            group = (Group.UNKNOWN, Group.WORKING, Group.IDLE)[(place - waiting) * 3 // max(count - waiting, 1)]
            made.append((Session(group, tool, name, "", "Edit session.py" if group is Group.WORKING else "", NOW - 60 * (place * 7 % 90 + 1), id=name), {}))
    return made


def view_of(made: list[tuple[Session, dict]]) -> cockpit.View:
    view = cockpit.View()
    view.tabs = True
    view.way_of = lambda session: Way("a tab", "press F12", hosted=True)
    told = {id(session): about for session, about in made}
    view.update([session for session, _ in made], cockpit.identities([session for session, _ in made]), lambda session: "shop", lambda session: told[id(session)], lambda session: [])
    return view


def feed_of(view: cockpit.View) -> live.Feed:
    feed = live.Feed(NOW - 9000)
    feed.update(view.rows, NOW - 9000)
    feed.lanes.updated_at = NOW
    feed.update(view.rows, NOW)
    return feed


def drawn(view: cockpit.View, columns: int, rows: int, feed: live.Feed | None = None, note: str = "", opened: scene.Opened | None = None) -> cockpit.Screen:
    return scene.draw(view, [], NOW, columns, rows, cockpit.key_lines(team.keys(view, opened is not None), columns, 1), feed, note, opened)


def listed(screen: cockpit.Screen) -> set[int]:
    return {row for line in screen.lines for _, _, row in line.places} | {line.row for line in screen.lines if line.row}


def texts(screen: cockpit.Screen) -> list[str]:
    return [line.text for line in screen.lines]


def lane_of(screen: cockpit.Screen, number: int) -> cockpit.Line:
    return next(line for line in screen.lines if line.row == number or any(row == number for _, _, row in line.places))


def lane_text(screen: cockpit.Screen, number: int) -> str:
    return "\n".join(line.text for line in screen.lines if line.row == number or any(row == number for _, _, row in line.places))


def style_at(line: cockpit.Line, index: int) -> str:
    return next((style for start, end, style in line.marks if start <= index < end), line.style)


def counted(screen: cockpit.Screen) -> int:
    return sum(int(found) for line in texts(screen) for found in re.findall(r"(?:[↑↓] |\+)(\d+) more", line))


def reads(session_text: str = "wall of text") -> scene.Opened:
    return scene.Opened("fix-login", "", "[Esc] close", lambda width, room: [cockpit.Line(session_text)] * room, 999)


class Everybody(unittest.TestCase):
    def test_no_session_drops_silently_at_any_size(self):
        for count, waiting in ((3, None), (12, None), (50, None), (120, None), (50, 0), (50, 50), (17, 16), (120, 40)):
            view = view_of(crowd(count, waiting))
            feed = feed_of(view)
            for columns in (60, 71, 72, 80, 100, 109, 110, 119, 120, 137, 160, 170, 200):
                for rows in (10, 13, 16, 20, 24, 30, 40, 55, 58):
                    for opened in (None, reads()):
                        screen = drawn(view, columns, rows, feed, opened=opened)
                        at = f"{count} sessions, {waiting} wait, {columns}x{rows}, opened {bool(opened)}"
                        self.assertEqual(len(screen.lines), rows, at)
                        with self.subTest(at):
                            self.assertEqual(len(listed(screen)) + counted(screen), count)
                        self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen.lines), columns, at)

    def test_the_selected_session_is_in_view_whatever_the_size(self):
        view = view_of(crowd(120))
        feed = feed_of(view)
        for number in (1, 9, 10, 60, 120):
            view.choose(number)
            for columns, rows in ((60, 24), (80, 24), (120, 40), (137, 30), (170, 55), (200, 50)):
                for opened in (None, reads()):
                    with self.subTest(number=number, columns=columns, rows=rows, opened=bool(opened)):
                        self.assertIn(number, listed(drawn(view, columns, rows, feed, opened=opened)))

    def test_with_fifty_sessions_each_name_is_whole_and_each_has_a_lane(self):
        view = view_of(crowd(50))
        for columns, rows in ((170, 55), (170, 58), (120, 40)):
            screen = drawn(view, columns, rows, feed_of(view))
            shown = "\n".join(texts(screen))
            for row in view.rows:
                self.assertIn(row.name, shown)
                self.assertRegex(lane_text(screen, row.number), "[█▆─┈▄]")


class Lanes(unittest.TestCase):
    def test_text_stays_left_of_the_time_and_the_hours_stand_above_the_lanes(self):
        view = view_of(crowd(8, 1))
        for columns, rows in ((170, 55), (170, 58), (120, 40)):
            screen = drawn(view, columns, rows, feed_of(view))
            hours = screen.lines[1].text
            first = re.search(r"\d\d:\d\d", hours).start()
            self.assertIn("now", hours)
            for row in view.rows:
                line = lane_of(screen, row.number)
                self.assertIn(row.name, line.text[:first])
                self.assertRegex(line.text[first : hours.index("now") + 3], r"^[ │█▄▆─┼┈]*$")

    def test_a_waiting_session_has_a_bar_and_its_colour_and_no_background_at_each_size(self):
        for columns, rows in ((170, 56), (120, 40), (80, 24), (80, 12), (60, 24), (40, 12)):
            for sessions, waiting in ((8, 1), (8, 3), (50, 3)):
                view = view_of(crowd(sessions, waiting))
                view.choose(next(row.number for row in view.rows if row.waits))
                block = [line for line in drawn(view, columns, rows, feed_of(view)).lines[1:] if line.row in {row.number for row in view.rows if row.waits}]
                with self.subTest(columns=columns, rows=rows, sessions=sessions, waiting=waiting):
                    self.assertTrue(block)
                    self.assertTrue(all("█" in line.text[:3] for line in block))
                    for number in {line.row for line in block}:
                        self.assertTrue(any(style == scene.CALL for line in block if line.row == number for _, _, style in line.marks), number)
                    self.assertFalse([style for line in block for style in (line.style, *(mark[2] for mark in line.marks)) if "48;" in style or style.endswith("7") and len(style) < 4])

    def test_only_a_session_that_waits_is_loud(self):
        loud = (scene.CALL, scene.CALL_TEXT, scene.CALL_EDGE)
        for waiting in (0, 1, 3):
            view = view_of(crowd(12, waiting))
            screen = drawn(view, 170, 55, feed_of(view))
            styles = {style for line in screen.lines[2:] for _, _, style in line.marks}
            self.assertEqual(any(style in loud for style in styles), waiting > 0)
            for row in view.rows:
                line = lane_of(screen, row.number)
                self.assertEqual(style_at(line, line.text.index(row.name)) == scene.CALL, row.waits, row.name)

    def test_a_waiting_session_shows_who_how_long_what_and_the_way_in(self):
        for columns, rows in ((170, 55), (120, 40)):
            view = view_of(crowd(12, 3))
            shown = texts(drawn(view, columns, rows, feed_of(view)))
            self.assertTrue(shown[0].startswith(" ! 3 NEED YOU "))
            self.assertRegex(shown[2], r"^►██ ! fix-login .*3m.*\[Space\] open")
            told = " ".join(" ".join(re.sub("[│█▄]", " ", text) for text in shown[2:12]).split())
            for question in QUESTIONS[:3]:
                self.assertIn(question, told)

    def test_a_long_question_is_whole_for_the_chosen_session(self):
        question = "Shall I move the price list of each supplier into one table and keep the old numbers readable for the growers who still use the paper list?"
        view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, question, id="fig"), {})])
        shown = " ".join(" ".join(text[: scene.WIDEST_TEXT].replace("█", " ").split()) for text in texts(drawn(view, 170, 55, feed_of(view)))[3:7])
        self.assertIn(question, shown)

    def test_the_time_of_a_state_is_one_time_for_the_number_the_lane_and_the_changes(self):
        view = view_of([(Session(Group.IDLE, "claude", "fig", "", "", NOW - 3000, id="fig"), {})])
        feed = live.Feed(NOW - 3000)
        for ago in range(3000, 1190, -4):
            feed.update(view.rows, NOW - ago)
        late = Session(Group.WORKING, "claude", "fig", "", "", NOW - 1200, id="fig")
        view.update([late], cockpit.identities([late]), lambda session: "shop", lambda session: {}, lambda session: [])
        for ago in range(1190, 0, -4):
            feed.update(view.rows, NOW - ago)
        newer = replace(late, since=NOW - 30)
        view.update([newer], cockpit.identities([newer]), lambda session: "shop", lambda session: {}, lambda session: [])
        feed.update(view.rows, NOW)
        shown = texts(drawn(view, 170, 55, feed))
        clock = time.strftime("%H:%M", time.localtime(NOW - 1200))
        self.assertRegex(shown[3], r"● works +20m +fig")
        view.changes = True
        self.assertRegex("\n".join(texts(drawn(view, 170, 55, feed))), rf"{clock}  works +fig +after 30m idle")
        view.choose(1)
        self.assertRegex("\n".join(texts(drawn(view, 170, 55, feed))), rf"Before +{clock}  works +after 30m idle")
        self.assertIn("20m in all", "\n".join(shown))

    def test_a_session_without_a_signal_says_so_and_gets_no_work(self):
        view = view_of([(Session(Group.UNKNOWN, "codex", "fig", "", "", NOW - 60, id="fig"), {})])
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view))))
        self.assertIn("· no signal", shown)
        self.assertIn("times not known", shown)
        self.assertNotIn("worked 1", shown)

    def test_words_that_end_with_a_question_are_no_idle_and_other_words_stay_out_of_the_row(self):
        asked = Session(Group.IDLE, "claude", "fig", "", "The page is ready. Shall I write the text?", NOW - 60, id="fig")
        done = Session(Group.IDLE, "claude", "plum", "", "All is done.", NOW - 60, id="plum")
        view = view_of([(asked, {}), (done, {})])
        view.choose(view.rows[0].number)
        screen = drawn(view, 170, 55, feed_of(view))
        shown = texts(screen)
        self.assertTrue(shown[0].startswith(" ? 1 question for you   - 1 idle"), shown[0])
        self.assertRegex(shown[3], r"\? asked +1m +fig")
        self.assertIn("Shall I write the text?", shown[4])
        self.assertNotIn("All is done.", "\n".join(shown[:12]))

    def test_with_many_sessions_the_question_of_a_stopped_one_stands_on_top(self):
        asked = Session(Group.IDLE, "claude", "fig", "", "Shall I write the text?", NOW - 60, id="fig")
        view = view_of([*crowd(49, 1), (asked, {})])
        for columns, rows in ((170, 55), (120, 40)):
            self.assertIn("Shall I write the text?", "\n".join(texts(drawn(view, columns, rows, feed_of(view)))[2:6]))

    def test_the_tool_shows_when_there_is_more_than_one(self):
        made = [(Session(Group.WORKING, tool, name, "", "", NOW - 60, id=name), {}) for tool, name in (("claude", "fig"), ("claude", "kiwi"), ("codex", "plum"))]
        mixed = drawn(view_of(made), 170, 55, feed_of(view_of(made)))
        for tool, name in (("claude", "fig"), ("claude", "kiwi"), ("codex", "plum")):
            self.assertTrue(any(re.search(rf"{name} +{tool}", text) for text in texts(mixed)))
        alone = view_of(made[:2])
        shown = texts(drawn(alone, 170, 55, feed_of(alone)))
        self.assertFalse(any(re.search(r"(fig|kiwi) +claude", text) for text in shown))
        self.assertRegex("\n".join(shown), r"State +works, 1m, claude")

    def test_with_many_sessions_only_the_rare_tool_is_marked(self):
        made = [(Session(Group.WORKING, "claude" if place else "codex", f"tree-{place:02}", "", "", NOW - 60, id=str(place)), {}) for place in range(50)]
        view = view_of(made)
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view)))[:30])
        self.assertIn("tree-00 codex", shown)
        self.assertNotIn("tree-01 claude", shown)

    def test_ended_sessions_are_counted_and_get_a_lane_only_on_request(self):
        made = crowd(5, 0)
        view = view_of(made)
        feed = live.Feed(NOW - 900)
        feed.update(view.rows, NOW - 900)
        told = {id(session): about for session, about in made}
        for ended in (False, True):
            view.ended = ended
            view.update([session for session, _ in made[:4]], cockpit.identities([session for session, _ in made[:4]]), lambda session: "shop", lambda session: told[id(session)], lambda session: [])
            feed.update(view.rows, NOW)
            shown = texts(drawn(view, 170, 55, feed))
            self.assertEqual("× 1 ended" in shown[0], not ended)
            self.assertEqual(any(re.search(rf"× ended .*{made[4][0].name}", text) for text in shown), ended)


    def test_without_colour_a_wait_differs_from_work_and_each_state_has_its_own_sign(self):
        self.assertEqual(len({sign for sign, _, _ in scene.STATES.values()} | {"?"}), len(scene.STATES) + 1)
        waits = Session(Group.WAITING, "claude", "fig", "", "", NOW - 600, "Go on?", id="fig")
        view = view_of([(waits, {})])
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
            line = lane_text(drawn(view, 170, 55, feed_of(view)), 1)
        self.assertRegex(line, "!!!+")
        self.assertNotIn("███", line[scene.WIDEST_TEXT :])


class Facts(unittest.TestCase):
    def _shop(self) -> cockpit.View:
        view = cockpit.View()
        view.tabs = True
        view.titles = {"shop-01": "Show the bill of each month"}
        view.way_of = lambda session: Way("a tab", "press F12", hosted=True)
        fig = Session(Group.WORKING, "claude", "fig", "", "", NOW - 60, id="fig", kind=Kind.WINDOW, action="Bash: run the tests")
        plum = Session(Group.IDLE, "codex", "plum", "", "All is done.", NOW - 60, id="plum", kind=Kind.STARTED, parent="fig")
        view.update([fig, plum], cockpit.identities([fig, plum]), lambda one: "shop", lambda one: {"task": "shop-01", "role": "worker"} if one.name == "fig" else {"question": ""}, lambda one: [], {"shop": "Open the shop"})
        return view

    def test_each_fact_that_the_person_asked_for_is_on_the_main_view(self):
        view = self._shop()
        view.choose(next(row.number for row in view.rows if row.name == "fig"))
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view))))
        for fact in ("── shop Open the shop ─", "shop-01", "Show the bill of each month", "Bash: run the tests", "worked 1 time", "── usage ", "State      works, 1m, claude, window session, worker", "Now        Bash: run the tests", "Goal       Open the shop", "[s] new session", "[t] changes"):
            self.assertIn(fact, shown)
        self.assertNotIn("── changes ", shown)
        view.press("t", NOW)
        opened = "\n".join(texts(drawn(view, 170, 55, feed_of(view))))
        for fact in ("── changes ", "Project    shop", "State      works, 1m, claude, window session, worker"):
            self.assertIn(fact, opened)
        view.press("t", NOW)
        self.assertEqual("\n".join(texts(drawn(view, 170, 55, feed_of(view)))), shown)
        self.assertRegex(shown, r"\d\d:\d\d +now")

    def test_the_facts_of_the_chosen_session_are_short_and_the_question_shows_only_when_it_is_cut(self):
        for question, cut in (("Go on?", False), ("Shall I move the price list of each supplier into one table? " * 8, True)):
            view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, question, id="fig"), {"task": "shop-01"})])
            view.choose(1)
            lines = texts(drawn(view, 170, 55, feed_of(view)))
            panel = lines[next(place for place, line in enumerate(lines) if line.startswith("── fig")) : next(place for place, line in enumerate(lines) if line.startswith("── usage"))]
            self.assertLessEqual(len(panel), 1 + scene.FACTS)
            self.assertEqual(any(line.startswith("   Asks") for line in panel), cut)

    def test_a_session_that_asked_and_stopped_has_one_state_on_every_screen(self):
        asks = (Session(Group.IDLE, "claude", "fig", "", "The page is ready. Shall I write the text?", NOW - 2280, id="fig"), {"task": "shop-01"})
        for others, columns, rows, changes in ((0, 170, 55, False), (0, 170, 55, True), (3, 120, 40, True), (49, 170, 55, False), (0, 60, 24, False)):
            view = view_of([asks, *[one for one in crowd(others) if one[0].group is Group.WORKING]] if others else [asks])
            view.changes = changes
            view.choose(next(row.number for row in view.rows if row.name == "fig"))
            row = view.selected()
            shown = "\n".join(texts(drawn(view, columns, rows, feed_of(view))))
            self.assertIn("1 question for you", shown)
            self.assertNotRegex(shown.partition("\n")[2].replace("─ idle", ""), r"\bidle\b(?! *$)", (others, columns, changes))
            self.assertEqual(cockpit.state_of(row)[:2], ("?", "asked"))
            self.assertIn("asked", team.facts_line(row))
            if columns > 72:
                self.assertIn("State      asked, 38m", shown)

    def test_a_name_never_stands_right_below_the_text_of_the_session_before(self):
        view = view_of(crowd(8, 1))
        for columns, rows in ((170, 55), (170, 58), (120, 40)):
            screen = drawn(view, columns, rows, feed_of(view))
            for number in (row.number for row in view.rows if not row.waits):
                place = next(place for place, line in enumerate(screen.lines) if line.row == number)
                above = screen.lines[place - 1].text[: columns // 3]
                self.assertTrue(not above.strip(" │►") or above.startswith("──"), (columns, number, above))

    def test_a_window_without_room_for_the_changes_says_so_and_keeps_the_facts(self):
        view = view_of(crowd(8, 1))
        view.changes = True
        for rows in (30, 40):
            shown = texts(drawn(view, 120, rows, feed_of(view)))
            self.assertEqual("no room for the changes" in shown[0], not any("── changes" in line for line in shown), rows)

    def test_a_helper_names_who_started_it(self):
        view = self._shop()
        view.helpers = True
        view.press("h", NOW)
        plum = Session(Group.WORKING, "codex", "plum", "", "", NOW, id="plum", kind=Kind.STARTED, parent="Orchestrator")
        view.update([plum], cockpit.identities([plum]), lambda one: "shop", lambda one: {}, lambda one: [])
        self.assertRegex("\n".join(texts(drawn(view, 170, 55, feed_of(view)))), r"plum +.*of Orchestrator")

    def test_the_error_of_an_idle_session_stands_in_its_row(self):
        failed = Session(Group.IDLE, "copilot", "plum", "", "You have no quota left.", NOW, id="plum", fault="You have no quota left.")
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig"), {}), (failed, {})])
        self.assertIn("You have no quota left.", "\n".join(texts(drawn(view, 170, 55, feed_of(view)))))

    def test_a_held_call_shows_its_command_and_address_beside_many_sessions(self):
        for count, columns, rows in ((50, 100, 30), (50, 120, 40), (20, 80, 24), (100, 170, 58), (50, 170, 58), (2, 60, 24)):
            view = view_of(crowd(count, min(count - 1, 5)))
            view.rows[0] = replace(view.rows[0], prompts=[{"id": "gate-1", "tool": "Bash", "command": "echo tree", "answer": "http://localhost:1/x"}])
            screen = drawn(view, columns, rows, feed_of(view))
            shown = "\n".join(texts(screen))
            self.assertIn("http://localhost:1/x", shown, (count, columns, rows))
            self.assertIn("echo tree", shown, (count, columns, rows))
            self.assertIn("gate-1", screen.shown)

    def test_the_address_to_answer_a_held_call_shows_however_long_the_command_is(self):
        address = "answer on the page: http://localhost:4711/#gate-1"
        for columns, rows, length, waiting in ((80, 24, 1120, 1), (100, 30, 2800, 1), (170, 40, 2800, 1), (80, 24, 20, 16)):
            view = view_of(crowd(waiting + 1, waiting))
            view.rows[0] = replace(view.rows[0], prompts=[{"id": "gate-1", "tool": "Bash", "command": "echo tree " * (length // 10), "answer": address}])
            shown = "".join(re.sub("[│█▄▆ ]", "", text[: scene.WIDEST_TEXT]) for text in texts(drawn(view, columns, rows, feed_of(view))))
            self.assertIn(address.replace(" ", ""), shown, (columns, rows, length))

    def test_the_usage_is_grey_then_yellow_then_red_and_u_hides_it(self):
        view = view_of(crowd(5, 0))
        feed = feed_of(view)
        for used, wanted in ((59, scene.QUIET), (60, scene.ASKED), (84, scene.ASKED), (85, None)):
            feed.windows = {"five_hour": {"used_percentage": used, "resets_at": NOW + 3600, "read_at": NOW - 60}}
            line = next(line for line in drawn(view, 170, 55, feed).lines if line.text.startswith("   claude") and "5h" in line.text)
            style = style_at(line, line.text.index("━"))
            self.assertIn(f"{used}%", line.text)
            if wanted:
                self.assertEqual(style == scene._tone(live.Meter(float(used), False, NOW, NOW, "", "")), True)
        self.assertEqual(len({scene._tone(live.Meter(float(used), False, NOW, NOW, "", "")) for used in (59, 60, 84, 85)}), 3)
        view.press("u", NOW)
        self.assertNotIn("── usage", "\n".join(texts(drawn(view, 170, 55, feed))))


class Openings(unittest.TestCase):
    def test_the_lanes_and_their_hours_stay_when_something_opens(self):
        for count in (8, 50):
            view = view_of(crowd(count, 1))
            feed = feed_of(view)
            help_ = openings.keys(view, "turn off", "let the mouse mark text", ["a note"], 170)
            for opened in (reads(), help_, openings.stop(view.rows[1], "stop it? y/n")):
                screen = drawn(view, 170, 55, feed, opened=opened)
                shown = texts(screen)
                self.assertIn(f"── {opened.title} ", "\n".join(shown))
                self.assertRegex("\n".join(shown), r"\d\d:\d\d.* now")
                for row in view.rows:
                    self.assertRegex(lane_text(screen, row.number), "[█▆─┈▄]", (count, opened.title, row.name))

    def test_the_way_into_the_open_session_is_not_offered_twice(self):
        view = view_of(crowd(8, 1))
        feed = feed_of(view)
        self.assertIn("[Space] open", texts(drawn(view, 170, 55, feed))[2])
        self.assertNotIn("[Space] open", texts(drawn(view, 170, 55, feed, opened=reads()))[2])

    def test_a_screen_that_is_only_read_says_so_and_names_the_key_that_answers(self):
        view = view_of(crowd(3, 1))
        opened = openings.screen_of(view.rows[0], True, lambda width, room: ["Enter to choose"])
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view), opened=opened)))
        self.assertIn("you only read here, your keys do not go to it", shown)
        self.assertIn("[Tab] answer", shown)

    def test_a_screen_that_cannot_be_read_says_where_to_go(self):
        view = view_of(crowd(3, 1))
        opened = openings.screen_of(view.rows[0], False, lambda width, room: None)
        self.assertIn("STEER-IT cannot read this screen from here.", "\n".join(line.text for line in opened.fill(170, 20)))

    def test_the_help_names_each_key_once_at_every_width(self):
        view = view_of(crowd(3, 1))
        for width in (72, 100, 120, 170):
            shown = "\n".join(line.text for line in openings.keys(view, "turn off", "let the mouse mark text", [], width).fill(width, 40))
            for key in ("Space", "Tab", "F12", "Del", "PgUp PgDn"):
                self.assertEqual(len(re.findall(rf"(?m)(?:^|  ){re.escape(key)}  ", shown)), 1, (width, key))


class Head(unittest.TestCase):
    def test_the_first_line_says_how_many_need_you_at_every_width(self):
        view = view_of(crowd(12))
        for columns in range(60, 201):
            self.assertTrue(texts(drawn(view, columns, 24))[0].startswith(" ! 3 NEED YOU "), columns)

    def test_a_message_does_not_hide_how_many_need_you(self):
        view = view_of(crowd(12))
        shown = texts(drawn(view, 120, 30, note="activity is off now"))[0]
        self.assertTrue(shown.startswith(" ! 3 NEED YOU "))
        self.assertIn("activity is off now", shown)
        long = texts(drawn(view, 60, 24, note="the question expired " * 9))[0]
        self.assertTrue(long.startswith(" ! 3 NEED YOU    the question expired"), long)
        self.assertLessEqual(len(long), 60)

    def test_a_failed_read_never_says_that_nobody_needs_you(self):
        view = view_of(crowd(3, 0))
        view.failed = True
        self.assertIn("nobody is known to need you", texts(drawn(view, 100, 30))[0])

    def test_a_failed_read_is_named_at_every_size_and_never_looks_like_nothing_runs(self):
        view = view_of([])
        view.failed = True
        for rows in range(6, 30):
            shown = "\n".join(line.text for line in scene.draw(view, ["claude agents --json failed", "second", "third"], NOW, 80, rows, []).lines)
            self.assertIn("claude agents --json failed", shown)
            self.assertIn("(+2 more: [?])", shown)
            self.assertNotIn("no session runs", shown.lower())

    def test_the_question_of_now_wins_over_a_saved_one(self):
        for text, asked, wanted in (("", "Drop the orders table now?", "Drop the orders table now?"), ("permission prompt", "", "permission prompt; asks: Which colour?"), ("input needed", "", "Which colour?")):
            view = view_of([(Session(Group.WAITING, "claude", "fig", "", text, NOW - 60, asked, id="fig"), {"question": "Which colour?"})])
            self.assertIn(wanted, texts(drawn(view, 160, 30))[3])


class NextWait(unittest.TestCase):
    def test_f6_goes_through_all_waiting_sessions_in_order_and_starts_again_at_the_longest_wait(self):
        view = view_of(crowd(12))
        seen = [view.selected().name]
        for _ in range(4):
            view.press(cockpit.NEXT_WAIT, NOW)
            seen.append(view.selected().name)
        self.assertEqual(seen, ["fix-login", "cart-totals", "billing", "fix-login", "cart-totals"])

    def test_f6_goes_to_the_longest_wait_from_a_session_that_does_not_wait(self):
        view = view_of(crowd(12))
        view.choose(8)
        view.press(cockpit.NEXT_WAIT, NOW)
        self.assertEqual(view.selected().name, "fix-login")

    def test_f6_stays_out_of_the_bar_when_only_the_selected_session_waits(self):
        self.assertNotIn("F6", texts(drawn(view_of(crowd(3)), 120, 30))[-1])


class Pages(unittest.TestCase):
    def test_the_page_keys_reach_the_first_and_the_last_session(self):
        for count in (12, 120):
            view = view_of(crowd(count))
            for key, end in ((cockpit.PAGE_DOWN, count), (cockpit.PAGE_UP, 1)):
                for _ in range(20):
                    drawn(view, 100, 24)
                    view.press(key, NOW)
                self.assertEqual(view.selected().number, end)


class Columns(unittest.TestCase):
    def test_left_and_right_change_the_column_of_the_team(self):
        view = view_of(crowd(50))
        view.choose(8)
        first = next(line for line in drawn(view, 160, 40).lines if len(line.places) == 2 and line.places[0][2] == 8)
        other = first.places[1][2]
        self.assertIn("[↑↓←→]", texts(drawn(view, 160, 40))[-1])
        view.press("\x1b[C", NOW)
        self.assertEqual(view.selected().number, other)
        drawn(view, 160, 40)
        view.press("\x1b[D", NOW)
        self.assertEqual(view.selected().number, 8)


class Bar(unittest.TestCase):
    def test_the_key_bar_keeps_the_key_for_all_keys_at_every_width(self):
        for columns in range(60, 201):
            self.assertIn("[?] all keys", texts(drawn(view_of(crowd(12)), columns, 24))[-1], columns)

    def test_the_bar_offers_the_screen_of_the_waiting_session_first(self):
        view = view_of(crowd(12))
        for columns in (80, 120, 200):
            self.assertTrue(texts(drawn(view, columns, 24))[-1].startswith(" [Space] open fix-login"))


class Targets(unittest.TestCase):
    def test_each_key_names_its_session_when_space_opens_another_one(self):
        view = view_of(crowd(12, 1))
        view.choose(next(row.number for row in view.rows if not row.waits))
        name, waiting = view.selected().name, view.rows[0].name
        keys = dict(team.keys(view))
        self.assertEqual((keys["Space"], keys["Tab"], keys["Enter"]), (f"open {waiting}", f"write to {name}", f"{name} in full"))
        view.choose(view.rows[0].number)
        self.assertEqual((dict(team.keys(view))["Tab"], dict(team.keys(view))["Enter"]), ("write to it", "full screen"))

    def test_space_keeps_the_target_that_was_shown_when_another_session_starts_to_wait(self):
        aim, plum, fig = watch.Aim(), ("claude", "plum", "", 1), ("claude", "fig", "", 1)
        aim.paint(fig, 100.0)
        aim.paint(plum, 110.0)
        self.assertEqual(aim.target(110.1, plum), fig)
        self.assertEqual(aim.target(110.0 + watch.SEEN_FOR, plum), plum)
        aim.pressed("\x1b[B")
        aim.paint(fig, 120.0)
        self.assertEqual(aim.target(120.01, fig), fig)
        aim.pressed("\x1b[B")
        aim.pressed(" ")
        self.assertEqual(aim.target(121.0, plum), plum)

    def test_a_held_call_counts_as_shown_only_when_a_part_of_its_command_is_on_the_screen(self):
        for count in (1, 2, 3):
            view = view_of(crowd(4, 1))
            prompts = [{"id": f"gate-{number}", "tool": "Bash", "command": f"water{number} the trees of the north field", "answer": "http://localhost:1/x"} for number in range(count)]
            view.rows[0] = replace(view.rows[0], prompts=prompts)
            view.choose(view.rows[0].number)
            below = openings.screen_of(view.rows[0], True, lambda width, room: ["the screen"])
            for columns in range(40, 181, 7):
                for rows in (10, 14, 24, 40):
                    for opened in (None, below):
                        screen = scene.draw(view, [], NOW, columns, rows, [cockpit.Line("keys")], feed_of(view), opened=opened)
                        shown = "\n".join(texts(screen))
                        for number in range(count):
                            if f"gate-{number}" in screen.shown:
                                self.assertIn(f"water{number}", shown, (count, columns, rows, opened is None))

    def test_a_selected_session_shows_the_command_of_its_first_call_at_each_size_with_one_or_more_calls(self):
        below = openings.screen_of(view_of(crowd(3, 1)).rows[0], True, lambda width, room: ["the screen"])
        for count in (1, 2, 5):
            for sessions in (9, 50):
                view = view_of(crowd(sessions, 1))
                view.rows[0] = replace(view.rows[0], prompts=[{"id": f"gate-{place}", "tool": "Bash", "command": f"water{place} the trees", "answer": "http://localhost:1/x"} for place in range(count)])
                view.choose(view.rows[0].number)
                feed = feed_of(view)
                for columns, rows in ((170, 55), (170, 30), (120, 40), (100, 24), (80, 24), (80, 16)):
                    for opened in (None, below):
                        shown = "\n".join(texts(scene.draw(view, [], NOW, columns, rows, [cockpit.Line("keys")], feed, opened=opened)))
                        with self.subTest(count=count, sessions=sessions, columns=columns, rows=rows, opened=bool(opened)):
                            self.assertIn("water0", shown)
                            self.assertTrue(count == 1 or "water1" in shown or f"{count - 1} more" in shown, shown)

    def test_a_waiting_session_names_its_project_its_last_command_and_who_started_it(self):
        view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, "Go on?", id="fig", kind=Kind.STARTED, parent="plum", action="Edit session.py"), {"task": "orchard-7"}), *crowd(3, 0)])
        view.titles, view.goals = {"orchard-7": "Water the trees"}, {"shop": "Open in spring"}
        view.choose(view.rows[0].number)
        for changes in (False, True):
            view.changes = changes
            facts = dict(team.facts(view, view.rows[0], "1m"))
            self.assertEqual(facts["Last"], "Edit session.py")
            self.assertIn("shop", facts["Project" if changes else "State"])
            self.assertIn("helper of plum", facts["State"])
        view.changes = False
        for columns, rows in ((170, 55), (120, 40), (100, 40)):
            shown = "\n".join(texts(drawn(view, columns, rows, feed_of(view))))
            self.assertIn("started by plum · Water the trees", shown)
            self.assertRegex(shown, r"State +needs you, \w+, in shop, claude, helper of plum")
            self.assertRegex(shown, r"Goal +Open in spring")
            self.assertRegex(shown, r"Last +Edit session.py")

    def test_a_waiting_session_stays_in_view_in_a_small_window_while_the_person_types_to_another_one(self):
        for waiting in (1, 3):
            for tall in (24, 20, 16, 14, 12, 10, 8):
                for columns in (80, 170):
                    view = view_of(crowd(8, waiting))
                    typed = [row for row in view.rows if not row.waits][-1]
                    view.choose(typed.number)
                    feed = feed_of(view)
                    top = tall - 1 - watch._share_of(view, feed, columns, tall)
                    shown = texts(scene.draw(view, [], NOW, columns, top, cockpit.key_lines(watch.TYPING_BAR, columns, 1), feed, opened=openings.docked(typed, True)))
                    with self.subTest(waiting=waiting, tall=tall, columns=columns):
                        in_view = [row.name for row in view.rows if row.waits and any(row.name in line for line in shown[1:])]
                        self.assertTrue(in_view)
                        self.assertTrue(len(in_view) == waiting or f"{waiting} NEED YOU" in shown[0])
                        self.assertTrue(any(typed.name in line for line in shown[1:]))

    def test_a_held_call_with_a_long_tool_name_counts_as_shown_only_with_its_command(self):
        view = view_of(crowd(4, 2))
        for place in (0, 1):
            view.rows[place] = replace(view.rows[place], prompts=[{"id": f"gate-{place}", "tool": "mcp__orchard__browser_click", "command": f"water{place} the trees"}])
        view.choose(view.rows[0].number)
        for columns in range(57, team.SIDE_BY_SIDE):
            screen = scene.draw(view, [], NOW, columns, 30, [], feed_of(view))
            if "gate-1" in screen.shown:
                self.assertIn("water1", "\n".join(texts(screen)), columns)

    def test_a_long_name_hides_no_time_when_the_lanes_stand_in_two_columns(self):
        made = [(Session(Group.IDLE, "claude", f"{place}" + "x" * (50 if place == 3 else 8), "", "", NOW - 300, "", id=str(place)), {}) for place in range(60)]
        view = view_of(made)
        lines = [line for line in drawn(view, 120, 45, feed_of(view)).lines if re.search(r"\d+x{6}", line.text) and not line.text.startswith("── ")]
        self.assertTrue(any(len(re.findall(r"\b5m\b", line.text)) == 2 for line in lines))
        for line in lines:
            self.assertEqual(len(re.findall(r"\b5m\b", line.text)), len(re.findall(r"\d+x{6}", line.text)), line.text)

    def test_the_changes_keep_the_facts_of_the_selected_session_in_a_narrow_window(self):
        view = view_of(crowd(3, 0))
        view.changes = True
        view.choose(view.rows[0].number)
        shown = "\n".join(texts(drawn(view, 100, 50, feed_of(view))))
        self.assertIn("── changes ", shown)
        self.assertRegex(shown, r"\n +State +\w+")

    def test_the_state_names_who_started_a_helper(self):
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig", kind=Kind.STARTED, parent="plum"), {})])
        row = (view.rows + view.hidden)[0]
        self.assertIn("helper of plum", dict(team.facts(view, row, "1m"))["State"])

    def test_an_open_screen_names_the_waiting_session_that_space_opens(self):
        view = view_of(crowd(12, 1))
        view.choose(next(row.number for row in view.rows if not row.waits))
        self.assertEqual(dict(team.keys(view, True))["Space"], f"open {view.rows[0].name}")
        view.choose(view.rows[0].number)
        self.assertNotIn("Space", dict(team.keys(view, True)))

    def test_a_new_message_closes_a_note_and_keeps_one_with_an_address(self):
        starter = watch.Starter(Path("."))
        for text, stays in (("a long note " * 9, False), ("open http://localhost:1/x " + "and read it " * 9, True)):
            starter.told = text
            starter.fade(40, 1.0)
            self.assertEqual(starter.popup[0], "Note")
            starter.told = "fig still runs"
            self.assertEqual(bool(starter.popup), stays)
            starter.popup = ()

    def test_a_message_in_the_first_line_is_whole_or_opens_below(self):
        for waiting in (0, 1):
            view = view_of(crowd(8, waiting))
            for columns in (60, 80, 100, 120, 170):
                room = scene.note_room(view, columns)
                told = ("the page is open now " * 20)[: room - 1] + "."
                self.assertIn(told, texts(scene.draw(view, [], NOW, columns, 40, [], feed_of(view), told))[0], (waiting, columns))

    def test_long_names_and_several_tools_move_no_lane_and_hide_no_time(self):
        for length in (8, 14, 24, 45):
            made = []
            for place in range(9):
                group = (Group.WAITING, Group.WORKING, Group.IDLE)[place % 3]
                made.append((Session(group, TOOLS[place % 3], f"{place}" + "x" * length, "", "", NOW - 300, "Go on?" if group is Group.WAITING else "", id=str(place)), {"task": "orchard-abcdef.12345"}))
            view = view_of(made)
            view.rows[0] = replace(view.rows[0], prompts=[{"id": "gate-1", "tool": "Bash", "command": "water"}])
            view.choose(view.rows[0].number)
            for columns in range(72, 200, 4):
                for rows in (24, 40, 60):
                    screen = drawn(view, columns, rows, feed_of(view))
                    self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in screen.lines), (length, columns, rows))
                    head = next(line.text for line in screen.lines if "! 0x" in line.text)
                    self.assertRegex(head, r"\b5m\b", (length, columns, rows))
                    self.assertIn("[Space] open", head)
                    text = scene._sheet(view, feed_of(view).lanes, NOW, columns).text
                    for line in screen.lines:
                        if line.row and not line.places and "[Space]" not in line.text:
                            self.assertEqual(line.text[text - 2 : text].strip(), "", (length, columns, rows, line.text))

    def test_the_goals_name_a_hidden_helper_and_do_not_guess_after_a_failed_read(self):
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig-id"), {})])
        helper = Session(Group.IDLE, "codex", "", "", "", NOW, id="helper-id", kind=Kind.STARTED)
        view.hidden = view_of([(helper, {})]).hidden
        held = [{"id": f"shop-{number}", "title": "Open the shop", "status": "in_progress", "holder": {"session": holder}} for number, holder in enumerate(("fig", "helper-id", "gone"))]

        def shown():
            return [line.text for line in openings.Goals().opened([("shop", "Open", held, [])], view, NOW, "", "", 170).fill(170, 40)]

        lines = "\n".join(shown())
        self.assertRegex(lines, r"fig +works")
        self.assertRegex(lines, r"- helper 1 +idle")
        self.assertRegex(lines, r"gone +not running")
        view.failed = True
        self.assertRegex("\n".join(shown()), r"gone +not known")

    def test_the_stop_question_shows_in_the_smallest_window(self):
        view = view_of(crowd(3))
        for rows in (5, 6, 8, 24):
            screen = scene.draw(view, [], NOW, 80, rows, [cockpit.Line("keys")], feed_of(view), opened=openings.stop(view.rows[0], "stop fix-login? y/n"))
            self.assertIn("stop fix-login? y/n", "\n".join(texts(screen)), rows)


HIDDEN = "\x1b[31m\N{RIGHT-TO-LEFT OVERRIDE}\N{ZERO WIDTH SPACE}\x07\x9b\n"
SHARED = "orchard-gate-orchard-gate-orchard-gate-orchard-gate-"


def waiting_told(view: cockpit.View, screen: cockpit.Screen) -> int:
    seen = listed(screen)
    shown = "\n".join(texts(screen))
    counts = re.findall(r"\+(\d+) more need you", shown) + re.findall(r"[↑↓] \d+ more  !(\d+)", shown)
    return sum(row.waits and row.number in seen for row in view.rows) + sum(map(int, counts))


def after_an_end(living: list[tuple[Session, dict]], gone: int, shows: bool) -> tuple[cockpit.View, live.Feed]:
    old = [(Session(Group.IDLE, "claude", f"old-{place}", "", "", NOW - 1000, id=f"old-{place}"), {}) for place in range(gone)]
    view = view_of([*living, *old])
    feed = live.Feed(NOW - 900)
    feed.update(view.rows, NOW - 900)
    sessions = [session for session, _ in living]
    told = {id(session): about for session, about in living}
    view.ended = shows
    view.update(sessions, cockpit.identities(sessions), lambda session: "shop", lambda session: told[id(session)], lambda session: [])
    feed.update(view.rows, NOW)
    return view, feed


class NothingDropped(unittest.TestCase):
    def test_a_waiting_session_is_in_view_or_counted_as_waiting_whatever_is_chosen(self):
        for count, waiting in ((12, 8), (17, 16), (50, 5), (50, 50)):
            view = view_of(crowd(count, waiting))
            feed = feed_of(view)
            for place in sorted({0, waiting // 2, waiting - 1, count - 1}):
                view.choose(view.rows[place].number)
                for columns in (60, 71, 72, 80, 120, 170):
                    for rows in (10, 13, 14, 16, 20, 24, 40, 55):
                        for opened in (None, reads()):
                            screen = drawn(view, columns, rows, feed, opened=opened)
                            with self.subTest(count=count, waiting=waiting, chosen=place, columns=columns, rows=rows, opened=bool(opened)):
                                self.assertEqual(waiting_told(view, screen), waiting)
                                self.assertEqual(len(listed(screen)) + counted(screen), count)

    def test_all_waiting_sessions_stand_above_the_others_with_the_longest_wait_on_top(self):
        for count, waiting in ((12, 3), (20, 8), (50, 5)):
            view = view_of(crowd(count, waiting))
            for columns, rows in ((60, 24), (80, 24), (100, 30), (120, 40), (170, 55)):
                with self.subTest(count=count, waiting=waiting, columns=columns, rows=rows):
                    first: dict[int, int] = {}
                    for place, line in enumerate(drawn(view, columns, rows, feed_of(view)).lines):
                        for number in {line.row, *(row for _, _, row in line.places)} - {0}:
                            first.setdefault(number, place)
                    places = [first.get(row.number) for row in view.rows if row.waits]
                    self.assertNotIn(None, places)
                    self.assertEqual(places, sorted(set(places)))
                    self.assertLess(places[-1], min(place for number, place in first.items() if not view.rows[number - 1].waits))

    def test_two_sessions_that_differ_at_the_end_of_a_long_name_look_different(self):
        for group in (Group.IDLE, Group.WORKING, Group.WAITING):
            for others in (0, 58):
                pair = [(Session(group, "claude", SHARED + end, "", "", NOW - 60, "Go on?" if group is Group.WAITING else "", id=end), {}) for end in ("north", "south")]
                view = view_of([*pair, *crowd(others, 0)])
                feed = feed_of(view)
                for columns, rows in ((120, 40), (170, 55)) if others else ((60, 24), (80, 24), (120, 40), (170, 55)):
                    screen = drawn(view, columns, rows, feed)
                    for row in view.rows:
                        if row.name.startswith(SHARED):
                            with self.subTest(group=group, others=others, columns=columns, name=row.name[-5:]):
                                self.assertIn(row.name[-5:], lane_text(screen, row.number))

    def test_the_stop_question_keeps_the_end_of_a_long_name(self):
        starter = watch.Starter(Path("."))
        for end in ("north", "south"):
            starter.stopping = Session(Group.IDLE, "claude", SHARED + end, "", "", NOW, id=end)
            for columns in (40, 60, 80, 120):
                self.assertIn(f"{end}? y/n", starter.asked(columns - 4), columns)

    def test_ended_sessions_are_in_view_or_counted_and_never_push_out_the_last_line(self):
        for living, gone in ((4, 8), (4, 30), (50, 8), (8, 60)):
            for shows in (False, True):
                view, feed = after_an_end(crowd(living, 0), gone, shows)
                for columns, rows in ((72, 24), (80, 24), (100, 30), (120, 40), (170, 55)):
                    bar = cockpit.key_lines(team.keys(view), columns, 1)[0].text
                    screen = drawn(view, columns, rows, feed)
                    shown = texts(screen)
                    with self.subTest(living=living, gone=gone, shows=shows, columns=columns, rows=rows):
                        self.assertEqual((len(shown), shown[-1]), (rows, bar))
                        if shows:
                            self.assertEqual(len(listed(screen)) + counted(screen) + "\n".join(shown[1:]).count("×"), living + gone)
                        elif columns >= 100:
                            self.assertIn(f"× {gone} ended", shown[0])
        view, feed = after_an_end(crowd(8, 0), 20, True)
        for columns, rows in ((170, 58), (80, 24), (80, 13)):
            bar = cockpit.key_lines(team.keys(view), columns, 1)[0].text
            shown = texts(drawn(view, columns, rows, feed))
            with self.subTest(living=8, gone=20, columns=columns, rows=rows):
                self.assertEqual((len(shown), shown[-1]), (rows, bar))
                self.assertIn("[?] all keys", shown[-1])

    def test_ended_sessions_are_in_view_or_counted_in_a_small_window_too(self):
        living = [(Session(Group.WORKING, "claude", name, "", "", NOW - 60, id=name), {}) for name in ("fig", "plum")]
        for shows in (False, True):
            view, feed = after_an_end(living, 8, shows)
            for columns, rows in ((60, 24), (71, 30), (80, 13)):
                shown = "\n".join(texts(drawn(view, columns, rows, feed)))
                with self.subTest(shows=shows, columns=columns, rows=rows):
                    self.assertTrue("× 8 ended" in shown or shown.count("×") + sum(map(int, re.findall(r"(\d+) more", shown))) == 8, shown)

    def test_a_message_is_whole_in_the_first_line_or_in_the_note_at_each_length(self):
        for waiting in (0, 1):
            view = view_of(crowd(8, waiting))
            feed = feed_of(view)
            for columns in (60, 80, 100, 120, 170):
                room = scene.note_room(view, columns)
                for length in (room - 1, room, room + 1, room + 2, 2 * room):
                    told = ("the page is open now " * 20)[: length - 1] + "."
                    starter = watch.Starter(Path("."))
                    starter.told = told
                    starter.fade(room, 100.0)
                    opened = openings.note(starter.popup[0], starter.popup[1:], columns) if starter.popup else None
                    shown = texts(drawn(view, columns, 40, feed, starter.told, opened))
                    with self.subTest(waiting=waiting, columns=columns, length=length, room=room):
                        self.assertIn("".join(told.split()), "".join("".join(shown[1:] if opened else shown[:1]).split()))

    def test_a_held_call_of_one_of_many_counts_as_shown_only_with_its_command(self):
        view = view_of(crowd(20, 12))
        for place in range(12):
            view.rows[place] = replace(view.rows[place], prompts=[{"id": f"gate-{place}", "tool": "Bash", "command": f"water{place}x the trees of the field", "answer": "http://localhost:1/x"}])
        feed = feed_of(view)
        found = set()
        for place in (0, 5, 11, 15):
            view.choose(view.rows[place].number)
            for columns in (57, 60, 71, 72, 80, 120, 170):
                note = openings.note("Note", ("the page is open now " * 9,), columns)
                help_ = openings.keys(view, "turn off", "let the mouse mark text", [], columns)
                for rows in (10, 14, 16, 24, 40):
                    for opened in (None, reads(), note, help_):
                        screen = drawn(view, columns, rows, feed, opened=opened)
                        shown = "\n".join(texts(screen))
                        found |= set(screen.shown)
                        for one in screen.shown:
                            with self.subTest(chosen=place, columns=columns, rows=rows, opened=opened.title if opened else "", call=one):
                                self.assertIn(f"water{one.removeprefix('gate-')}x", shown)
        self.assertEqual(found, {f"gate-{place}" for place in range(12)})

    def test_a_waiting_helper_names_its_starter_and_its_reason_beside_its_question(self):
        fig = Session(Group.WAITING, "claude", "fig", "", "permission prompt", NOW - 60, "Keep the tree?", id="fig", kind=Kind.STARTED, parent="Orchestrator")
        view = view_of([(fig, {})])
        for columns, rows in ((80, 24), (100, 30), (170, 55)):
            shown = "\n".join(texts(drawn(view, columns, rows, feed_of(view))))
            with self.subTest(columns=columns, rows=rows):
                self.assertIn("Keep the tree?", shown)
                self.assertRegex(shown, r"State +needs you, .*helper of Orchestrator")
                self.assertRegex(shown, r"Reason +permission prompt")


class HiddenCharacters(unittest.TestCase):
    def _view(self, others: int) -> tuple[cockpit.View, live.Feed]:
        made = [
            Session(Group.WAITING, "claude", f"fig{HIDDEN}", "", f"permission{HIDDEN}", NOW - 60, f"Keep{HIDDEN}the tree?", id="fig", kind=Kind.STARTED, parent=f"plum{HIDDEN}"),
            Session(Group.WAITING, "codex", f"kiwi{HIDDEN}", "", "", NOW - 50, f"Dig{HIDDEN}here?", id="kiwi"),
            Session(Group.IDLE, "claude", f"plum{HIDDEN}", "", f"Shall I{HIDDEN}water it?", NOW - 60, id="plum"),
            Session(Group.IDLE, "copilot", f"pear{HIDDEN}", "", "", NOW - 60, id="pear", fault=f"no quota{HIDDEN}left"),
            Session(Group.UNKNOWN, "codex", f"lime{HIDDEN}", "", f"words{HIDDEN}", NOW - 60, id="lime"),
            *(Session(Group.WORKING, "claude", f"tree{place}{HIDDEN}", "", "", NOW - 60, id=f"tree{place}", action=f"Bash: water{HIDDEN}it") for place in range(others)),
        ]
        old = Session(Group.IDLE, "claude", f"old{HIDDEN}", "", "", NOW - 1000, id="old")
        prompts = [{"id": f"gate{HIDDEN}", "tool": f"Bash{HIDDEN}", "command": f"echo{HIDDEN}tree", "answer": f"http://localhost:1/x{HIDDEN}"}]
        view = cockpit.View()
        view.tabs = True
        view.way_of = lambda session: Way("a tab", "press F12", hosted=True)
        view.titles = {"shop-01": f"Show{HIDDEN}the bill"}
        feed = live.Feed(NOW - 900)
        for at, sessions in ((NOW - 900, [*made, old]), (NOW, made)):
            view.update(
                sessions,
                cockpit.identities(sessions),
                lambda session: f"shop{HIDDEN}",
                lambda session: {"task": f"shop-01 {HIDDEN}", "role": f"worker{HIDDEN}", "now": f"digs{HIDDEN}"} | ({"question": f"Which{HIDDEN}tree?"} if session.id == "kiwi" else {}),
                lambda session: prompts if session.id == "fig" else [],
                {f"shop{HIDDEN}": f"Open{HIDDEN}the shop"},
            )
            feed.update(view.rows, at)
        return view, feed

    def _openings(self, view: cockpit.View, columns: int) -> list[scene.Opened | None]:
        starter = watch.Starter(Path("."))
        starter.stopping = view.rows[0].session
        held = [{"id": f"shop-{number}{HIDDEN}", "title": f"Dig{HIDDEN}it", "status": "in_progress", "holder": {"session": holder}} for number, holder in enumerate(("fig", f"gone{HIDDEN}"))]
        return [
            None,
            openings.keys(view, "turn off", "let the mouse mark text", [f"a note{HIDDEN}"], columns),
            openings.note("Note", (f"said{HIDDEN}so",), columns),
            openings.stop(view.rows[0], starter.asked(columns - 4)),
            openings.screen_of(view.rows[0], True, lambda width, room: [f"its screen{HIDDEN.strip()}"]),
            openings.docked(view.rows[0], False),
            openings.docked(view.rows[0], True),
            openings.Goals().opened([(f"shop{HIDDEN}", f"Open{HIDDEN}", held, [{"id": f"shop-9{HIDDEN}", "title": f"Rake{HIDDEN}it"}])], view, NOW, "", "", columns),
        ]

    def test_no_hidden_character_of_a_session_a_call_or_a_record_reaches_the_window(self):
        for others in (1, 45):
            view, feed = self._view(others)
            for more in (False, True):
                view.changes = view.ended = more
                for number in (view.rows[0].number, view.rows[-1].number):
                    view.choose(number)
                    for columns, rows in ((60, 24), (80, 24), (120, 40), (170, 55)):
                        for opened in self._openings(view, columns):
                            bottom = watch._bottom(team.keys(view, opened is not None), columns, f"a notice{HIDDEN}", "")
                            screen = scene.draw(view, [f"a read failed{HIDDEN}"], NOW, columns, rows, bottom, feed, "", opened)
                            with self.subTest(others=others, more=more, chosen=number, columns=columns, opened=opened.title if opened else ""):
                                self.assertIn("fig", "\n".join(texts(screen)))
                                self.assertEqual([line.text for line in screen.lines if not line.text.isprintable()], [])


if __name__ == "__main__":
    unittest.main()
