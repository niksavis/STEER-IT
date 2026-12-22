import re
import time
import unittest
from dataclasses import replace
from pathlib import Path

from steer_it import cockpit, live, team, watch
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
SCREEN = [
    "> The login page loops after a password reset. Find out why and fix it.",
    "",
    "● The migration is ready. It adds one empty column to the orders table and does not lock it. After it runs, the last login test can pass.",
    "",
    "  Run the database migration now?",
    "",
    "  ❯ 1. Yes, run it now",
    "    2. No, stop here",
    "",
    "  Enter to choose",
]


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


def glimpse(session: Session, columns: int, rows: int) -> list[str]:
    return [line[:columns] for line in SCREEN][-rows:]


def feed_of(view: cockpit.View) -> live.Feed:
    feed = live.Feed(NOW - 9000)
    for step in range(0, 9001, 4):
        feed.update(view.rows, NOW - 9000 + step)
    return feed


def drawn(view: cockpit.View, columns: int, rows: int, look=glimpse, feed: live.Feed | None = None, note: str = "", typing: str = "") -> cockpit.Screen:
    bar = cockpit.key_lines(team.keys(view, typing), columns, 1)
    return team.draw(view, [], NOW, columns, rows, bar, feed, look, note, typing)


def listed(screen: cockpit.Screen) -> set[int]:
    return {row for line in screen.lines for _, _, row in line.places} | {line.row for line in screen.lines if line.row}


def texts(screen: cockpit.Screen) -> list[str]:
    return [line.text for line in screen.lines]


def cell(screen: cockpit.Screen, number: int) -> tuple[cockpit.Line, int, int]:
    return next((line, first, last) for line in screen.lines for first, last, row in line.places or ((0, len(line.text), line.row),) if row == number)


def style_at(line: cockpit.Line, index: int) -> str:
    return next((style for start, end, style in line.marks if start <= index < end), line.style)


def counted(screen: cockpit.Screen) -> int:
    more = sum(int(found) for line in texts(screen) for found in re.findall(r"[↑↓] (\d+) more", line))
    return more + sum(int(found) - 1 for line in texts(screen) for found in re.findall(r"NEEDS YOU · 1 of (\d+)", line))


class Everybody(unittest.TestCase):
    def _grows(self, count: int, waiting: int | None, widths, heights, opened: bool = False, typing: str = "") -> None:
        view = view_of(crowd(count, waiting))
        view.opened = opened
        feed = feed_of(view)
        above: dict[int, int] = {}
        for columns in widths:
            before = 0
            for rows in heights:
                screen = drawn(view, columns, rows, feed=feed, typing=typing)
                shown = len(listed(screen))
                at = f"{count} sessions, {waiting} wait, screen open {opened}, {columns}x{rows}"
                self.assertEqual(shown + counted(screen), count, at)
                self.assertGreaterEqual(shown, max(before, above.get(rows, 0)), at)
                before = above[rows] = shown

    def test_one_more_row_or_column_never_shows_fewer_sessions_and_nobody_drops_silently(self):
        for count in (3, 12, 50, 120):
            self._grows(count, None, range(60, 201), range(24, 61))

    def test_a_bigger_window_never_shows_fewer_sessions_from_the_smallest_size_on(self):
        every = (10, 20, 25, 26, 27, 39, 40, 41, 60, 71, 72, 80, 100, 136, 137, 160)
        for count, waiting, opened, typing in ((3, 1, False, ""), (12, 8, False, ""), (9, 3, True, ""), (50, 5, False, ""), (50, 5, True, ""), (17, 16, False, ""), (12, 3, False, "fix-login")):
            view = view_of(crowd(count, waiting))
            view.opened = opened
            feed = feed_of(view)
            above: dict[int, tuple[int, int]] = {}
            for columns in every[every.index(team.SIDE_BY_SIDE) if opened else 0 :]:
                before = (0, 0)
                for rows in range(4, 41):
                    seen = listed(drawn(view, columns, rows, feed=feed, typing=typing))
                    shown = (len(seen), sum(row.waits and row.number in seen for row in view.rows))
                    for least in (before, above.get(rows, (0, 0))):
                        self.assertGreaterEqual(shown[0], least[0], (count, waiting, opened, columns, rows))
                        self.assertGreaterEqual(shown[1], least[1], (count, waiting, opened, columns, rows))
                    before = above[rows] = shown

    def test_the_same_holds_when_nobody_or_everybody_waits_and_with_the_timeline(self):
        for count, waiting in ((50, 0), (50, 50), (120, 40)):
            self._grows(count, waiting, range(60, 201, 5), range(24, 61, 2))
        for count in (3, 12, 50, 120):
            self._grows(count, None, range(60, 201, 10), range(24, 61, 3), True)

    def test_the_selected_session_is_in_view_whatever_the_size(self):
        view = view_of(crowd(120))
        for opened in (False, True):
            view.opened = opened
            feed = feed_of(view)
            for number in (1, 9, 10, 60, 120):
                view.choose(number)
                for columns, rows in ((60, 24), (80, 24), (120, 40), (136, 30), (137, 30), (200, 50)):
                    with self.subTest(number=number, columns=columns, rows=rows, opened=opened):
                        screen = drawn(view, columns, rows, feed=feed)
                        self.assertIn(number, listed(screen))
                        self.assertTrue(any(f"{number} of 120" in text for text in texts(screen)))


class Rows(unittest.TestCase):
    def test_two_sessions_that_differ_at_the_end_of_a_long_name_look_different(self):
        for group in (Group.IDLE, Group.WAITING):
            view = view_of([(Session(group, "claude", f"orchard-long-worker-{number}", "", "", NOW - 60, "Go on?", id=str(number)), {}) for number in (1, 2)])
            for columns in (60, 80, 120, 160):
                screen = drawn(view, columns, 30)
                cells = [line.text[first:last].replace("▶", " ") for line, first, last in (cell(screen, row.number) for row in view.rows)]
                self.assertTrue(all("orchard" in text for text in cells), (group, columns, cells))
                self.assertNotEqual(cells[0].strip("│ "), cells[1].strip("│ "), (group, columns))

    def test_each_state_has_the_colour_of_its_meaning(self):
        colours = {Group.WORKING: "38;5;114", Group.UNKNOWN: "38;5;30", Group.IDLE: cockpit.IDLE_GREY}
        view = view_of(crowd(12))
        screen = drawn(view, 160, 30)
        for row in view.rows[1:]:
            line, first, last = cell(screen, row.number)
            symbol, word = ("!", "") if row.waits else cockpit.STATES[row.session.group][:2]
            wanted = cockpit.NEEDS_YOU if row.waits else colours[row.session.group]
            self.assertEqual(style_at(line, line.text.index(symbol, first, last)), wanted, row.name)
            if word:
                self.assertEqual(style_at(line, line.text.index(word, first, last)), wanted, row.name)


class Board(unittest.TestCase):
    def test_a_long_title_keeps_its_clock_in_a_narrow_window(self):
        clock = time.strftime("%H:%M:%S", time.localtime(NOW))
        for columns in range(50, 80):
            title = watch.board([], [f"note {number}" for number in range(140)], NOW, columns, 30, False, True)[0][0].text
            self.assertIn(clock, title, columns)
            self.assertLessEqual(len(title), columns)


class Head(unittest.TestCase):
    def test_the_first_line_says_how_many_need_you_at_every_width(self):
        for columns in range(60, 201):
            self.assertTrue(texts(drawn(view_of(crowd(12)), columns, 24))[0].startswith(" ! 3 need you "), columns)

    def test_a_message_does_not_hide_how_many_need_you(self):
        self.assertEqual(texts(drawn(view_of(crowd(12)), 120, 30, note="activity is off now"))[0].split("   "), [" ! 3 need you", "activity is off now"])
        long = texts(drawn(view_of(crowd(12)), 60, 24, note="the question expired " * 9))[0]
        self.assertTrue(long.startswith(" ! 3 need you   the question expired"))
        self.assertEqual((len(long), long[-1]), (60, "…"))

    def test_the_waiting_sessions_stand_first_with_their_question_and_the_longest_wait_is_selected(self):
        shown = texts(drawn(view_of(crowd(12)), 120, 30))
        self.assertIn("NEEDS YOU · longest first", shown[1])
        for line, (name, wait, question) in zip(shown[2:5], (("fix-login", "3m", QUESTIONS[0]), ("cart-totals", "2m", QUESTIONS[1]), ("billing", "1m", QUESTIONS[2]))):
            self.assertRegex(line, rf"! {name} +{wait}  {re.escape(question)}")
        self.assertTrue(shown[2].startswith("│▶"))


class Typing(unittest.TestCase):
    def test_the_list_has_the_whole_width_while_the_session_is_open_below_and_nobody_drops_silently(self):
        for count in (3, 12, 50, 120):
            Everybody._grows(self, count, None, range(60, 201, 5), range(10, 37), typing="fix-login")

    def test_nothing_says_that_the_screen_does_not_show_while_it_is_open_below(self):
        for columns in (60, 80, 120, 160):
            shown = "\n".join(texts(drawn(view_of(crowd(12)), columns, 16, look=None, typing="fix-login")))
            self.assertNotIn("does not show here", shown)
            self.assertIn(" to come back: press F12 ", shown)


class Told(unittest.TestCase):
    def test_the_question_of_now_wins_over_a_saved_one(self):
        for text, asked, wanted in (("", "Drop the orders table now?", "Drop the orders table now?"), ("permission prompt", "", "permission prompt; asks: Which colour?"), ("input needed", "", "Which colour?")):
            view = view_of([(Session(Group.WAITING, "claude", "fig", "", text, NOW - 60, asked, id="fig"), {"question": "Which colour?"})])
            shown = texts(drawn(view, 160, 30, look=None))
            self.assertRegex(shown[2], rf"! fig +1m  {re.escape(wanted)} ")
            self.assertIn(f"│ {wanted} ", "\n".join(shown[3:]))

    def test_the_page_keys_reach_the_first_and_the_last_row_after_the_order_changed(self):
        view = cockpit.View()

        def seen(*waiting: str) -> None:
            sessions = [Session(Group.WAITING if name in waiting else Group.WORKING, "claude", name, "", "", NOW, id=name) for name in ("one", "two", "three", "four")]
            view.update(sessions, cockpit.identities(sessions), lambda session: "shop", lambda session: {}, lambda session: [])
            drawn(view, 80, 30)

        seen()
        seen("three")
        names = [row.session.name for row in view.rows]
        for key, start, end in ((cockpit.PAGE_UP, 0, 0), (cockpit.PAGE_UP, 3, 0), (cockpit.PAGE_DOWN, 0, 3), (cockpit.PAGE_DOWN, 3, 3)):
            view.choose(view.rows[start].number)
            view.press(key, NOW)
            self.assertEqual(view.selected().session.name, names[end], (key, start))

    def test_the_address_to_answer_a_held_call_shows_however_long_the_command_is(self):
        address = "answer on the page: http://localhost:4711/#gate-1"
        for columns, rows, length, waiting in ((80, 24, 1120, 1), (100, 30, 2800, 1), (160, 40, 2800, 1), (80, 24, 20, 16)):
            made = crowd(waiting + 1, waiting)
            view = cockpit.View()
            sessions = [session for session, _ in made]
            prompt = {"id": "gate-1", "tool": "Bash", "command": "echo tree " * (length // 10), "answer": address}
            view.update(sessions, cockpit.identities(sessions), lambda session: "shop", lambda session: {}, lambda session: [prompt] if session is sessions[0] else [])
            for view.opened in (False, True):
                shown = texts(drawn(view, columns, rows, look=None))
                told = "".join(line.split("│")[-2].strip() for line in shown if line.startswith("│"))
                self.assertIn(address.replace(" ", ""), told.replace(" ", ""), (columns, rows, view.opened))
                self.assertIn("echo tree", told)
                self.assertNotIn("more prompt", told)
                self.assertIn("STEER-IT cannot tell in which terminal it runs.", told)
                self.assertIn("· needs you ", "\n".join(shown))

    def test_the_frame_without_a_live_screen_names_the_state_and_the_reason_when_everybody_waits(self):
        for columns, rows in ((76, 56), (100, 30), (150, 45)):
            for count, waiting in ((10, 3), (50, 5), (50, 50)):
                view = view_of(crowd(count, waiting))
                view.opened = True
                for row in list(view.rows):
                    view.choose(row.number)
                    shown = texts(drawn(view, columns, rows, look=None))
                    state = "needs you" if row.waits else cockpit.STATES[row.session.group][1]
                    self.assertTrue(any(re.search(rf"─ {re.escape(row.name)} · [A-Z][A-Za-z ]+ · {re.escape(state)} ", line) for line in shown), (columns, rows, row.name))
                    self.assertIn("Its screen does not show here", "\n".join(shown))

    def test_eight_waiting_sessions_all_show_from_nine_rows_of_list_on(self):
        view = view_of(crowd(12, 8))
        for rows in range(12, 41):
            seen = listed(drawn(view, 80, rows))
            self.assertEqual(sum(row.waits and row.number in seen for row in view.rows), 8, rows)

    def test_a_failed_read_never_says_that_nobody_needs_you(self):
        view = view_of(crowd(3, 0))
        view.failed = True
        self.assertIn("nobody is known to need you", texts(drawn(view, 100, 30))[0])

    def test_a_message_that_does_not_fit_beside_the_count_opens_in_a_box(self):
        view = view_of(crowd(12))
        for length in range(50, 80):
            starter = watch.Starter(Path("/"))
            starter.told = "x" * length
            starter.fade(team.note_room(view, 80) + 3, 100.0)
            self.assertEqual("x" * length in texts(drawn(view, 80, 24, note=starter.told))[0], not starter.popup, length)
            self.assertEqual("x" * length in (*starter.popup, starter.told), True)

    def test_a_failed_read_is_named_at_every_size_and_never_looks_like_nothing_runs(self):
        view = view_of([])
        view.failed = True
        for rows in range(6, 30):
            shown = "\n".join(line.text for line in team.draw(view, ["claude agents --json failed", "second", "third"], NOW, 80, rows, []).lines)
            self.assertIn("claude agents --json failed", shown)
            self.assertIn("(+2 more: [b])", shown)
            self.assertNotIn("no session runs", shown.lower())

    def test_each_ended_session_keeps_its_own_strip_and_the_rest_is_counted(self):
        view = view_of(crowd(3))
        view.ended = True
        gone = [(f"gone-{place}", "ended 15:00", ("claude", f"gone-{place}", "", 1)) for place in range(20)]

        class Past:
            def strips(self, width, now, with_ended):
                return team.Strips(lambda key: cockpit.Line(f"strip of {key[1]}"), gone, "", [], lambda key: "")

            def usage(self, columns, now):
                return []

            def short(self, now):
                return ("", "")

        shown = texts(team.draw(view, [], NOW, 120, 24, [], Past()))
        found = [line for line in shown if "ended 15:00" in line]
        self.assertTrue(found)
        for line in found:
            self.assertIn(f"strip of {re.search(r'gone-[0-9]+', line).group()} ", line)
        self.assertIn(f"↓ {20 - len(found)} more ended", "\n".join(shown))

    def test_with_room_for_two_waits_those_above_count_too(self):
        view = view_of(crowd(5, 5))
        view.choose(4)
        self.assertIn("4 more", "\n".join(line.text for line in team._slide(view, view.rows, 2, lambda row: cockpit.Line(""), 60).lines))


class Facts(unittest.TestCase):
    def _shop(self, count: int = 8, waiting: int = 0) -> cockpit.View:
        view = cockpit.View()
        view.tabs = True
        made = crowd(count, waiting)
        records = {session.name: f"shop-{place:02}" for place, (session, _) in enumerate(made)}
        view.titles = {record: f"Title of {record}" for record in records.values()}
        told = {session.name: {**about, "task": records[session.name], "goal": "Open the shop", "now": "What it told an hour ago"} for session, about in made}
        sessions = [
            replace(session, text="My last words" if session.group in (Group.IDLE, Group.WORKING) else session.text, action=f"Bash: run {records[session.name]}" if session.group is Group.WORKING else "", kind=Kind.WINDOW)
            for session, _ in made
        ]
        view.update(sessions, cockpit.identities(sessions), lambda one: "north" if records[one.name] < "shop-04" else "south", lambda one: told[one.name], lambda one: [], {"north": "Open the shop", "south": "Close the books"})
        view.way_of = lambda session: Way("a tab", "press F12", hosted=True)
        return view

    def test_each_fact_of_the_view_before_is_on_the_main_view(self):
        view = self._shop()
        shown = texts(drawn(view, 170, 58, feed=feed_of(view)))
        whole = "\n".join(shown)
        for project in ("north", "south"):
            self.assertIn(f"── {project} ─", whole)
        for row in view.rows:
            at = next(place for place, line in enumerate(shown) if row.told["task"] in line)
            state = cockpit.STATES[row.session.group][1]
            self.assertRegex(shown[at], rf"{re.escape(state)} .*{re.escape(row.name)} .*{row.session.tool} +window +{row.told['task']} +\d+[smhd] .*(turns? · \d|no turn yet)")
            self.assertIn(f"Title of {row.told['task']}", shown[at + 1])
            self.assertEqual(f"Bash: run {row.told['task']}" in shown[at + 1], row.session.group is Group.WORKING)
        for fact in ("▆ works", "TURNS, TIME AT WORK", "─ USAGE ─", " claude ", " codex ", " copilot ", "Goal        Open the shop", "[l] shows its screen here"):
            self.assertIn(fact, whole)
        last = max(place for place, line in enumerate(shown) if "Title of" in line and "Task" not in line)
        self.assertRegex("\n".join(shown[last + 1 : last + 3]), r"├.*\d\d:\d\d")

    def test_a_waiting_session_keeps_its_question_and_its_facts(self):
        view = self._shop(8, 3)
        shown = texts(drawn(view, 170, 58, feed=feed_of(view)))
        for row, asks, facts in zip(view.rows[:3], shown[2:8:2], shown[3:8:2], strict=True):
            self.assertIn(f"! {row.name} ", asks)
            self.assertIn(team.question(row), asks)
            self.assertRegex(facts, rf"^│ +{row.session.tool} +window +{row.told['task']} .*!.*(turns? · \d|no turn yet)")

    def test_the_row_of_a_helper_names_who_started_it(self):
        view = view_of([(Session(Group.WORKING, "codex", "fig", "", "", NOW, id="fig", kind=Kind.STARTED, parent="Orchestrator"), {})])
        shown = "\n".join(texts(drawn(view, 170, 58, feed=feed_of(view))))
        self.assertRegex(shown, r" fig +codex +helper ")
        self.assertIn("  started by Orchestrator", shown)

    def test_a_waiting_helper_names_its_starter_and_a_waiting_session_its_reason(self):
        fig = Session(Group.WAITING, "claude", "fig", "", "permission prompt", NOW, "Keep the tree?", id="fig", kind=Kind.STARTED, parent="Orchestrator")
        view = view_of([(fig, {})])
        shown = "\n".join(texts(drawn(view, 170, 58, feed=feed_of(view))))
        self.assertRegex(shown, r" by Orchestrator +claude +helper ")
        self.assertRegex(shown, r" Reason +permission prompt")

    def test_the_error_of_an_idle_session_stands_in_its_row(self):
        failed = Session(Group.IDLE, "copilot", "plum", "", "You have no quota left.", NOW, id="plum", fault="You have no quota left.")
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig"), {}), (failed, {})])
        self.assertIn("You have no quota left.", "\n".join(texts(drawn(view, 170, 58, feed=feed_of(view)))))

    def test_a_held_call_shows_its_command_and_address_beside_many_sessions(self):
        for count, columns, rows in ((50, 100, 30), (50, 120, 40), (20, 80, 24), (100, 170, 58), (50, 170, 58)):
            view = view_of(crowd(count, 5))
            prompt = {"id": "gate-1", "tool": "Bash", "command": "echo tree", "answer": "http://localhost:1/x"}
            view.rows[0] = replace(view.rows[0], prompts=[prompt])
            shown = "\n".join(texts(drawn(view, columns, rows, feed=feed_of(view))))
            self.assertIn("http://localhost:1/x", shown, (count, columns, rows))
            self.assertGreaterEqual(shown.count("echo tree"), 2, (count, columns, rows))

    def _with_ended(self, shows: bool, live_count: int, waiting: int, lanes: int, stopped: int) -> tuple[cockpit.View, live.Feed]:
        made = crowd(live_count + lanes, waiting)
        gone = made[live_count:]
        made = made[:live_count] + [(Session(Group.STOPPED, "claude", f"old-{place}", "", f"claude attach old-{place}", NOW - place, id=f"old-{place}"), {}) for place in range(stopped)]
        view = view_of(made + gone)
        feed = live.Feed(NOW - 900)
        feed.update(view.rows, NOW - 900)
        sessions = [session for session, _ in made]
        told = {id(session): about for session, about in made}
        view.ended = shows
        view.update(sessions, cockpit.identities(sessions), lambda one: "south" if one.name[-1] in "13579" else "north", lambda one: told[id(one)], lambda one: [])
        feed.update(view.rows, NOW)
        return view, feed

    def test_ended_sessions_keep_a_count_and_never_push_out_the_last_line(self):
        for columns, rows, *crew in ((170, 58, 4, 0, 0, 8), (80, 24, 8, 0, 3, 0), (170, 58, 5, 5, 3, 0), (170, 58, 100, 5, 3, 0), (100, 30, 50, 5, 3, 0), (80, 13, 8, 8, 0, 0), (80, 17, 12, 12, 0, 0), (170, 58, 8, 1, 1, 1)):
            ended = crew[2] + crew[3]
            for shows in (False, True):
                view, feed = self._with_ended(shows, *crew)
                bar = cockpit.key_lines(team.keys(view), columns, 1)
                shown = texts(team.draw(view, [], NOW, columns, rows, bar, feed))
                with self.subTest((columns, rows, *crew), shows=shows):
                    self.assertEqual((len(shown), shown[-1]), (rows, bar[0].text))
                    self.assertTrue(shown[-2].startswith("└") or not any(line.startswith("┌") for line in shown), shown[-2])
                    if ended:
                        self.assertIn(f"× {ended} ", "\n".join(line for line in shown if "TEAM" in line))
                    if shows and ended:
                        self.assertTrue([line for line in shown if "ended  " in line or "more ended" in line])

    def test_the_open_screen_of_a_session_keeps_the_count_of_ended_sessions(self):
        for columns, rows in ((170, 58), (80, 24)):
            for shows in (False, True):
                view, feed = self._with_ended(shows, 2, 0, 3, 1)
                view.opened = True
                self.assertIn("× 4 ", "\n".join(texts(drawn(view, columns, rows, feed=feed))), (columns, rows, shows))

    def test_a_row_never_says_the_last_words_of_an_agent(self):
        for count, columns, rows in ((8, 170, 58), (50, 120, 30), (100, 170, 58), (8, 80, 24), (8, 60, 12)):
            view = self._shop(count)
            shown = texts(drawn(view, columns, rows, feed=feed_of(view)))
            self.assertFalse([line for line in shown if "My last words" in line and "Last words" not in line], (count, columns, rows))

    def test_the_screen_of_a_session_shows_only_between_two_presses_of_l(self):
        view = self._shop()
        for opened in (False, True, False):
            for columns, rows in ((170, 58), (80, 24), (60, 24)):
                screen = drawn(view, columns, rows, look=lambda session, width, room: ["wall of text"], feed=feed_of(view))
                self.assertEqual((screen.framed, "wall of text" in "\n".join(texts(screen))), (opened, opened), (columns, rows))
            view.press("l", NOW)

    def test_an_open_screen_that_takes_no_typing_says_what_to_do(self):
        view = self._shop()
        view.opened = True
        for hosted in (True, False):
            view.way_of = lambda session, hosted=hosted: Way("its own window", "press F12", hosted=hosted)
            shown = "\n".join(texts(drawn(view, 170, 58, look=lambda session, width, room: ["wall of text"])))
            self.assertEqual("You cannot type to it here" in shown, not hosted)
            self.assertEqual("[Enter] opens it in" in shown, not hosted)

    def test_u_keeps_the_usage_in_a_window_that_has_no_room_for_it(self):
        view = self._shop(50, 5)
        for wanted in (False, True, False):
            shown = texts(drawn(view, 120, 30, feed=feed_of(view)))
            self.assertEqual("─ USAGE ─" in "\n".join(shown), wanted)
            view.press("u", NOW)

    def test_fifty_sessions_are_all_in_view_with_five_that_wait_on_top(self):
        view = self._shop(50, 5)
        view.choose(view.rows[7].number)
        screen = drawn(view, 170, 58, feed=feed_of(view))
        self.assertEqual(len(listed(screen)), 50)
        self.assertTrue(all(row.name in text for row, text in zip(view.rows[:5], texts(screen)[2:7], strict=True)))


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
        first = next(line for line in drawn(view, 160, 30).lines if len(line.places) == 2 and line.places[0][2] == 8)
        other = first.places[1][2]
        self.assertIn("[↑↓←→]", texts(drawn(view, 160, 30))[-1])
        view.press("\x1b[C", NOW)
        self.assertEqual(view.selected().number, other)
        drawn(view, 160, 30)
        view.press("\x1b[D", NOW)
        self.assertEqual(view.selected().number, 8)

    def test_a_narrow_team_has_one_column_and_no_left_and_right(self):
        view = view_of(crowd(50))
        view.choose(8)
        screen = drawn(view, 136, 30)
        self.assertFalse(any(len(line.places) > 1 for line in screen.lines))
        self.assertIn("[↑↓]", texts(drawn(view, 136, 30))[-1])


class Bar(unittest.TestCase):
    def test_the_key_bar_keeps_the_key_for_all_keys_at_every_width(self):
        for columns in range(60, 201):
            self.assertIn("[?] all keys", texts(drawn(view_of(crowd(12)), columns, 24))[-1], columns)

    def test_f12_stands_in_the_bar_only_while_the_keys_go_to_a_session(self):
        for columns in (60, 80, 200):
            self.assertNotIn("F12", texts(drawn(view_of(crowd(12)), columns, 24))[-1])
            self.assertIn("[F12] back to the list", texts(drawn(view_of(crowd(12)), columns, 24, typing="fix-login"))[-1])
