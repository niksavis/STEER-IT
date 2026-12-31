import re
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, consent, goal_page, live, lower, openings, person_page, scene, spotlight, team, watch
from steer_it.goals import History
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
DRAWN = re.compile("[─-▟]")
LOUD = ("38;5;209", "38;5;203")
NO_GRID = str.maketrans("", "", "┨┃▌")
LANE = r"^[│┃├┼┨┬┴─█▆▄▌▐▎·╴╷╵ ]*$"
DONE = "The change is made."
WIDTHS = (60, 71, 72, 80, 99, 100, 109, 110, 119, 120, 159, 160, 200)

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
            made.append((Session((Group.WORKING, Group.IDLE)[place - waiting], "claude", role.capitalize(), "", ("", DONE)[place - waiting], NOW - 60 * (1 + 19 * (place - waiting)), id=role), {"role": role}))
        else:
            group = (Group.UNKNOWN, Group.WORKING, Group.IDLE)[(place - waiting) * 3 // max(count - waiting, 1)]
            made.append((Session(group, tool, name, "", {Group.WORKING: "Edit session.py", Group.IDLE: DONE}.get(group, ""), NOW - 60 * (place * 7 % 90 + 1), id=name), {}))
    return made


def all_read(view: cockpit.View) -> None:
    view.rows = [replace(row, session=replace(row.session, group=Group.WORKING)) if row.session.group is Group.UNKNOWN else row for row in view.rows]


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


LANE_SIGNS = "[█▆─┈▄]|(?:· ){3}"


def lane_text(screen: cockpit.Screen, number: int) -> str:
    return "\n".join(line.text for line in screen.lines if line.row == number or any(row == number for _, _, row in line.places))


def style_at(line: cockpit.Line, index: int) -> str:
    return next((style for start, end, style in line.marks if start <= index < end), line.style)


def numbers_in(lines: list[cockpit.Line]) -> set[int]:
    return {number for line in lines for _, _, number in line.places}


def counted(screen: cockpit.Screen) -> int:
    packed = any("─ SESSIONS ─" in line.text for line in screen.lines)
    lines = screen.lines[1 if packed else max(hours_at(screen), 1) :]
    whole = "\n".join(line.text for line in lines)
    if hidden := re.search(r"(\d+) hidden\b", whole):
        return len(numbers_in(lines) | {line.row for line in lines if line.row}) + int(hidden[1]) - len(listed(screen))
    left = re.findall(r"\[i\] (?:show )?(\d+) idle|[━─ ](\d+) (?:above|below)\b|(?:[↑↓] |\+)(\d+) more\b(?! +\[w\])", whole)
    return len(numbers_in(lines) | {line.row for line in lines if line.row}) + sum(int(found) for groups in left for found in groups if found) - len(listed(screen))


def told(lines: list[str]) -> str:
    return " ".join(" ".join(DRAWN.sub(" ", line) for line in lines).split())


def hours_at(screen: cockpit.Screen) -> int:
    return next((place for place, line in enumerate(screen.lines) if re.search(r"\d\d:\d\d.* now\b", line.text)), 0)


def cells_of(screen: cockpit.Screen, number: int, listing: bool = False) -> list[tuple[cockpit.Line, int, int]]:
    lines = screen.lines[hours_at(screen) if listing else 0 :]
    whole = [(line, 0, len(line.text)) for line in lines if line.row == number]
    return whole + [(line, left, right) for line in lines for left, right, row in line.places if row == number]


def row_text(screen: cockpit.Screen, number: int, listing: bool = False) -> str:
    return told([line.text[left:right] for line, left, right in cells_of(screen, number, listing)])


def panel(screen: cockpit.Screen, title: str) -> str:
    lines = texts(screen)
    top = next(place for place, line in enumerate(lines) if title in line)
    at = lines[top].index(title)
    left = max(lines[top].rfind(corner, 0, at) for corner in "┌┬├┏┳┍┝")
    right = min(place for corner in "┐┬┤┓┳┑┥" if (place := lines[top].find(corner, at)) >= 0)
    inside = []
    for line in lines[top + 1 :]:
        if line[left : left + 1] not in ("│", "┃"):
            break
        inside.append(line[left + 1 : right])
    return told(inside)


def hold(view: cockpit.View, place: int, prompts: list[dict]) -> int:
    row = view.urgent()[place]
    view.rows[view.rows.index(row)] = replace(row, prompts=prompts)
    return row.number


def waiting_named(screen: cockpit.Screen) -> set[int]:
    whole = "\n".join(texts(screen))
    return {int(number) for found in re.findall(r"(?:waiting (?:above|below): |\balso )(\d+(?:,? \d+\b)*)", whole) for number in re.findall(r"\d+", found)}


def waiting_untold(view: cockpit.View, screen: cockpit.Screen) -> int:
    whole = "\n".join(texts(screen))
    missing = {row.number for row in view.rows if row.waits} - listed(screen) - waiting_named(screen)
    lists = [int(found) for found in re.findall(r"(?:waiting (?:above|below): |\balso )[\d, ]+ and (\d+) more", whole)]
    kinds = [int(found) for found in re.findall(r"\d+ hidden: (?:\d+ asks?, )?(\d+) waiting", whole)]
    rows = sum(int(few or many) for few, many in re.findall(r"[↑↓] (?:\d+ more  !(\d+)|(\d+) more waiting)", whole))
    panels = [int(found) for found in re.findall(r"\+(\d+) more\b(?! idle)", whole)] if re.search("MORE WAITING", whole) else []
    return max(len(missing) - max([rows, *lists, *kinds, *panels]), 0)


def bright(style: str) -> float:
    tone = int(re.search(r"38;5;(\d+)", style)[1])
    if tone >= 232:
        return 8 + 10 * (tone - 232)
    red, green, blue = ((0, 95, 135, 175, 215, 255)[(tone - 16) // step % 6] for step in (36, 6, 1))
    return 0.299 * red + 0.587 * green + 0.114 * blue


def needs(screen: cockpit.Screen) -> int:
    found = re.search(r"(\d+) waiting", screen.lines[0].text)
    return int(found.group(1)) if found else int(bool(re.search(" (?:asks|waits) ", screen.lines[0].text)))


def reads(session_text: str = "wall of text") -> scene.Opened:
    return scene.Opened("fix-login", "", "[Esc] close", lambda width, room: [cockpit.Line(session_text)] * room, 999)


class Everybody(unittest.TestCase):
    def test_no_session_drops_silently_at_any_size(self):
        for count, waiting in ((3, None), (12, None), (50, None), (120, None), (50, 0), (50, 50), (17, 16), (120, 40)):
            view = view_of(crowd(count, waiting))
            feed = feed_of(view)
            grid = [(columns, rows) for columns in (60, 71, 72, 80, 100, 109, 110, 119, 120, 137, 160, 170, 200) for rows in (10, 13, 16, 20, 24, 30, 40, 55, 58)]
            for columns, rows in (*grid, (72, 17), (72, 18), (149, 34), (150, 33), (150, 34), (150, 45), (150, 46)):
                for opened in (None, reads()):
                    screen = drawn(view, columns, rows, feed, opened=opened)
                    at = f"{count} sessions, {waiting} wait, {columns}x{rows}, opened {bool(opened)}"
                    self.assertEqual(len(screen.lines), rows, at)
                    with self.subTest(at):
                        self.assertEqual(len(listed(screen)) + counted(screen), count)
                    self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen.lines), columns, at)

    def test_each_session_in_a_small_window_has_its_number_before_its_name(self):
        view = view_of(crowd(12))
        for columns in (24, 40, 60, 71):
            screen = drawn(view, columns, 24)
            for row in view.rows:
                with self.subTest(columns=columns, name=row.name):
                    self.assertRegex(lane_of(screen, row.number).text, rf"^[▶ ][█ ] ?{row.number} \S (?:◆ )?{row.name[:4]}")

    def test_the_selected_session_is_in_view_whatever_the_size(self):
        view = view_of(crowd(120))
        feed = feed_of(view)
        for number in (1, 9, 10, 60, 120):
            view.choose(number)
            for columns, rows in ((60, 24), (80, 24), (120, 40), (137, 30), (170, 55), (200, 50)):
                for opened in (None, reads()):
                    with self.subTest(number=number, columns=columns, rows=rows, opened=bool(opened)):
                        self.assertIn(number, listed(drawn(view, columns, rows, feed, opened=opened)))

    def test_with_fifty_sessions_each_name_is_whole_and_each_that_is_not_folded_has_a_lane(self):
        view = view_of(crowd(50))
        feed = feed_of(view)
        screen = drawn(view, 120, 40, feed)
        shown = "\n".join(texts(screen))
        for row in view.rows:
            self.assertIn(row.name, shown)
            self.assertRegex(lane_text(screen, row.number), LANE_SIGNS)
        for columns, rows in ((170, 55), (170, 70)):
            screen = drawn(view, columns, rows, feed)
            self.assertEqual(len(listed(screen)) + counted(screen), 50, (columns, rows))
            for row in view.rows:
                view.choose(row.number)
                screen = drawn(view, columns, rows, feed)
                with self.subTest(columns=columns, rows=rows, name=row.name):
                    self.assertRegex(row_text(screen, row.number, True), rf"\b{row.name}\b")
                    if row.session.group is not Group.IDLE or not any(" IDLE ─" in line for line in texts(screen)):
                        self.assertRegex("\n".join(lanes_of(screen, row.number)), "[█▆▄·]|├─")

class Lanes(unittest.TestCase):
    def test_text_stays_left_of_the_time_and_the_hours_stand_above_the_lanes(self):
        for columns, rows, waiting in ((170, 55, 0), (170, 58, 0), (120, 40, 0), (120, 40, 1)):
            view = view_of(crowd(8, waiting))
            screen = drawn(view, columns, rows, feed_of(view))
            hours, right = screen.lines[hours_at(screen)].text, edge(screen)
            self.assertGreater(re.search(r"\d\d:\d\d", hours).start(), right)
            self.assertIn("now", hours)
            for row in view.rows:
                line = listing_line(screen, row.number).text
                self.assertIn(row.name, line[:right])
                self.assertRegex(line[right:], LANE)

    def test_a_waiting_session_has_its_sign_and_its_colour_and_no_background_at_each_size(self):
        for columns, rows in ((170, 56), (150, 34), (120, 40), (80, 24), (80, 12), (60, 24), (40, 12)):
            for sessions, waiting in ((8, 1), (8, 3), (50, 3)):
                view = view_of(crowd(sessions, waiting))
                view.choose(next(row.number for row in view.rows if row.waits))
                screen = drawn(view, columns, rows, feed_of(view))
                block = [line for line in screen.lines if {line.row, *(number for _, _, number in line.places)} & {row.number for row in view.rows if row.waits}]
                with self.subTest(columns=columns, rows=rows, sessions=sessions, waiting=waiting):
                    self.assertTrue(block)
                    self.assertEqual(needs(screen), waiting)
                    seen = {row.number for row in view.rows if row.waits} & listed(screen)
                    self.assertTrue(seen)
                    self.assertTrue(waiting > 1 or view.selected().number in seen)
                    for number in seen:
                        self.assertIn("!", row_text(screen, number), number)
                        mine = [(line, left, right) for line, left, right in cells_of(screen, number)]
                        self.assertTrue(any(tone in style for line, left, right in mine for start, _, style in line.marks if left <= start < right for tone in LOUD), number)
                    self.assertFalse([style for line in block for style in (line.style, *(mark[2] for mark in line.marks)) if "48;" in style or style.endswith("7") and len(style) < 4])

    def test_only_a_session_that_waits_is_loud(self):
        for waiting in (0, 1, 3):
            view = view_of(crowd(12, waiting))
            view.choose(view.rows[0].number)
            screen = drawn(view, 170, 55, feed_of(view))
            self.assertEqual(any(tone in style for line in screen.lines for style in (line.style, *(mark[2] for mark in line.marks)) for tone in LOUD), waiting > 0)
            for row in view.rows:
                loud = [style for line, left, right in cells_of(screen, row.number) for start, _, style in line.marks if left <= start < right and any(tone in style for tone in LOUD)]
                self.assertEqual(bool(loud), row.waits, row.name)
                line = listing_line(screen, row.number)
                self.assertEqual(any(tone in style_at(line, line.text.index(row.name)) for tone in LOUD), row.waits, row.name)

    def test_a_waiting_session_shows_who_how_long_what_and_the_way_in(self):
        for columns, rows in ((170, 55), (120, 40), (80, 24)):
            view = view_of(crowd(12, 3))
            screen = drawn(view, columns, rows, feed_of(view))
            self.assertEqual(needs(screen), 3)
            self.assertRegex(told(texts(screen)), r"\[Enter\] (?:open \d+ )?(?:to )?answer")
            for place, row in enumerate(view.urgent()[:3]):
                shown = row_text(screen, row.number)
                with self.subTest(columns=columns, name=row.name):
                    self.assertIn(row.name, shown)
                    self.assertRegex(shown, rf"\b{3 - place}(?:m| min)\b")
                    if rows > 24 or QUESTIONS[place] in shown:
                        self.assertIn(QUESTIONS[place], shown)
                    elif "…" not in shown:
                        self.assertIn(row.number, waiting_named(screen))

    def test_a_long_question_is_whole_for_the_chosen_session(self):
        question = "Shall I move the price list of each supplier into one table and keep the old numbers readable for the growers who still use the paper list?"
        view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, question, id="fig"), {})])
        for columns, rows in ((170, 55), (200, 58)):
            self.assertIn(question, row_text(drawn(view, columns, rows, feed_of(view)), 1), columns)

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
        view.choose(1)
        screen = drawn(view, 170, 55, feed)
        clock = time.strftime("%H:%M", time.localtime(NOW - 1200))
        self.assertRegex(row_text(screen, 1), r"● WORKS .*\b20 min\b")
        view.press("d", NOW)
        listing = drawn(view, 170, 55, feed)
        self.assertRegex(row_text(listing, 1), r"● works 20m ")
        self.assertRegex(told(texts(listing)), "Worked 20m in 1 turn")
        view.press("d", NOW)
        view.press("t", NOW)
        self.assertRegex("\n".join(texts(drawn(view, 170, 55, feed))), rf"{clock} +1  fig  started work +after 30m idle")

    def test_a_session_without_a_signal_says_so_and_gets_no_work(self):
        view = view_of([(Session(Group.UNKNOWN, "codex", "fig", "", "", NOW - 60, id="fig"), {})])
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view))))
        self.assertIn("· no signal", shown)
        self.assertIn("times not known", shown)
        self.assertNotIn("× no signal", shown)
        self.assertNotRegex(shown, r"[Ww]orked +\d")

    def test_words_that_end_with_a_question_are_no_idle_and_other_words_stay_out_of_the_row(self):
        asked = Session(Group.IDLE, "claude", "fig", "", "The page is ready. Shall I write the text?", NOW - 60, id="fig")
        done = Session(Group.IDLE, "claude", "plum", "", "All is done.", NOW - 60, id="plum")
        view = view_of([(asked, {}), (done, {})])
        fig, plum = (next(row.number for row in view.rows if row.name == name) for name in ("fig", "plum"))
        view.choose(fig)
        screen = drawn(view, 170, 55, feed_of(view))
        self.assertRegex(row_text(screen, fig, True), r"\? MAY ASK.* 1 min\b")
        self.assertIn("Shall I write the text?", told(texts(screen)))
        top = told(texts(screen)[:12])
        self.assertRegex(top, r"\? 1 may ask")
        self.assertRegex(top, r"\b1 idle\b")
        self.assertNotIn("2 idle", told(texts(screen)))
        self.assertNotIn("All is done.", top)
        view.press("d", NOW)
        self.assertNotIn("All is done.", row_text(drawn(view, 170, 55, feed_of(view)), plum))

    def test_with_many_sessions_the_sentence_of_one_that_may_ask_stands_beside_its_name(self):
        asked = Session(Group.IDLE, "claude", "fig", "", "Shall I write the text?", NOW - 60, id="fig")
        view = view_of([*crowd(49, 1), (asked, {})])
        for columns, rows in ((170, 55), (120, 40)):
            self.assertRegex("\n".join(texts(drawn(view, columns, rows, feed_of(view)))), r"\bfig\b.*may ask.*Shall I write the text\?")

    def test_each_row_names_its_tool(self):
        few = [("claude", "fig"), ("claude", "kiwi"), ("codex", "plum")]
        for named in (few[:2], few, [*few, *(("claude", f"tree-{place:02}") for place in range(30))]):
            view = view_of([(Session(Group.WORKING, tool, name, "", "", NOW - 60, id=name), {}) for tool, name in named])
            for columns, rows in ((170, 55), (120, 40)):
                screen = drawn(view, columns, rows, feed_of(view))
                for row in view.rows:
                    if row.number in listed(screen):
                        self.assertRegex(row_text(screen, row.number, True), rf"\b{'codex' if row.name == 'plum' else 'claude'}\b", (len(named), columns))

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
            self.assertEqual(bool(re.search(r"(?<!hide the )\b1 ended", "\n".join(shown))), not ended)
            self.assertEqual("× 1 ended" in shown[0], not ended)
            self.assertEqual(any(made[4][0].name in text for text in shown), ended)
            self.assertEqual(any(re.search(rf"{made[4][0].name} +ended \d\d:\d\d", text) for text in shown), ended)



    def test_without_colour_a_wait_differs_from_work_and_each_state_has_its_own_sign(self):
        self.assertEqual(len({sign for sign, _, _ in scene.STATES.values()} | {"?"}), len(scene.STATES) + 1)
        made = [(Session(group, "claude", name, "", "", NOW - 600, "Go on?" if group is Group.WAITING else "", id=name), {}) for name, group in (("fig", Group.WAITING), ("plum", Group.WORKING), ("lime", Group.IDLE), ("kiwi", Group.UNKNOWN))]
        view = view_of(made)
        for columns, rows in ((170, 55), (120, 40), (80, 24)):
            with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
                screen = drawn(view, columns, rows, feed_of(view))
            seen = [row.number for row in view.rows if row.number in listed(screen)]
            signs = [re.search(r"(?i)([!●○×?·]) +(?:asks you|works|not read|no signal)", row_text(screen, number)).group(1) for number in seen]
            self.assertEqual(len(set(signs)), len(seen), (columns, rows))
            if columns == 170:
                self.assertEqual(hours_at(screen), 0)
                continue
            lanes = [next(lane.translate(NO_GRID).rstrip() for lane in lanes_of(screen, number) if re.search("[─█▆▄!]{4}|· ·", lane)) for number in seen]
            ends = ["·" if "·" in lane[-4:] else lane[-1] for lane in lanes]
            self.assertEqual(len(set(ends)), len(seen), (columns, rows, ends))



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
        screen = drawn(view, 170, 55, feed_of(view))
        shown = told(texts(screen))
        for fact in ("1 idle helper", "Open the shop", "Show the bill of each month", "run the tests", "● WORKS", "1 min", "USAGE", "[s] new session", "[t] changes"):
            self.assertIn(fact, shown)
        self.assertRegex("\n".join(texts(screen)), r"\d\d:\d\d +now")
        self.assertNotIn("CHANGES", shown)
        chosen = chosen_box(view, 170, 55)
        view.press("d", NOW)
        for fact in ("Task Show the bill of each month", "Goal Open the shop", "Now Bash: run the tests", "Worked 2h 30m"):
            self.assertIn(fact, chosen)
        details = told(texts(drawn(view, 170, 55, feed_of(view))))
        for fact in ("shop-01", "window session, worker, in shop", "● works 1m claude"):
            self.assertIn(fact, details)
        view.press("d", NOW)
        view.press("t", NOW)
        opened = told(texts(drawn(view, 170, 55, feed_of(view))))
        for fact in ("CHANGES", "shop goal: Open the shop", "● works 1m claude", "Show the bill of each month"):
            self.assertIn(fact, opened)
        view.press("t", NOW)
        self.assertEqual(told(texts(drawn(view, 170, 55, feed_of(view)))), shown)

    def test_a_question_that_is_cut_says_so_and_the_facts_stay_beside_it(self):
        for question, cut in (("Go on?", False), ("Shall I move the price list of each supplier into one table? " * 40, True)):
            view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, question, id="fig"), {"task": "shop-01"})])
            view.choose(1)
            shown = row_text(drawn(view, 170, 55, feed_of(view)), 1)
            self.assertEqual("…" in shown, cut)
            self.assertIn("shop-01", shown)
            for columns, rows in ((170, 55), (120, 40), (80, 24)):
                box = chosen_box(view, columns, rows)
                self.assertEqual("…" in box, cut, columns)
                self.assertRegex(box, r"Asks .*Task shop-01", columns)

    def test_a_session_that_asked_and_stopped_has_one_state_on_every_screen(self):
        asks = (Session(Group.IDLE, "claude", "fig", "", "The page is ready. Shall I write the text?", NOW - 2280, id="fig"), {"task": "shop-01"})
        for others, columns, rows, changes in ((0, 170, 55, False), (0, 170, 55, True), (3, 120, 40, True), (49, 170, 55, False), (0, 60, 24, False)):
            view = view_of([asks, *[one for one in crowd(others) if one[0].group is Group.WORKING]] if others else [asks])
            view.changes = changes
            view.choose(next(row.number for row in view.rows if row.name == "fig"))
            row = view.selected()
            screen = drawn(view, columns, rows, feed_of(view))
            at = (others, columns, changes)
            self.assertRegex(row_text(screen, row.number).lower(), r"\bmay ask\b" if others < 49 else r"\? 38 min", at)
            self.assertRegex(told(texts(screen)[:12]).lower(), r"\bmay ask\b", at)
            self.assertNotIn("idle", row_text(screen, row.number).lower(), at)
            self.assertNotRegex("\n".join(texts(screen)), r"\d idle", at)
            self.assertRegex(told(texts(screen)[:3]), "fig may ask|1 may ask", at)
            self.assertEqual(cockpit.state_of(row)[:2], ("?", "may ask"))
            self.assertIn("may ask", team.facts_line(row))
            self.assertRegex(row_text(screen, row.number), r"\b38(?:m| min)\b", at)

    def test_a_name_never_stands_right_below_the_text_of_the_session_before(self):
        for columns, rows, waiting in ((170, 55, 0), (170, 58, 0), (120, 40, 0), (120, 40, 1)):
            view = view_of(crowd(8, waiting))
            screen = drawn(view, columns, rows, feed_of(view))
            for number in (row.number for row in view.rows if not row.waits):
                line = listing_line(screen, number)
                name = next(row.name for row in view.rows if row.number == number)
                at = line.text.index(name)
                above = screen.lines[screen.lines.index(line) - 1]
                other = next((row for row in view.rows for left, right, found in above.places if found == row.number and left <= at < right), None)
                words = DRAWN.sub(" ", above.text[at : at + len(name)]).strip()
                self.assertTrue(not words or other and words in other.name or above.text.startswith(("┍", "┝")), (columns, number, above.text))

    def test_a_window_without_room_for_the_changes_says_so_and_keeps_the_facts(self):
        view = view_of(crowd(8, 1))
        view.changes = True
        for rows in (24, 30, 40):
            lines = texts(drawn(view, 120, rows, feed_of(view)))
            shown = "\n".join(lines)
            self.assertNotEqual("No room for the changes" in lines[-1], "CHANGES" in shown, rows)
            chosen = view.selected()
            self.assertRegex(shown, rf"\b{chosen.number}  {chosen.name} .*(?:ASKS YOU|works|idle|no signal)", rows)

    def test_a_helper_names_who_started_it(self):
        view = self._shop()
        view.helpers = True
        view.press("h", NOW)
        plum = Session(Group.WORKING, "codex", "plum", "", "", NOW, id="plum", kind=Kind.STARTED, parent="Orchestrator")
        view.update([plum], cockpit.identities([plum]), lambda one: "shop", lambda one: {}, lambda one: [])
        view.choose(view.rows[0].number)
        self.assertRegex(row_text(drawn(view, 170, 55, feed_of(view)), view.rows[0].number), "plum .*helper of Orchestrator")
        for columns, rows in ((170, 55), (120, 40), (80, 24)):
            self.assertIn("helper of Orchestrator", chosen_box(view, columns, rows), columns)

    def test_the_error_of_an_idle_session_stands_in_its_row(self):
        failed = Session(Group.IDLE, "copilot", "plum", "", "You have no quota left.", NOW, id="plum", fault="You have no quota left.")
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig"), {}), (failed, {})])
        self.assertIn("You have no quota left.", "\n".join(texts(drawn(view, 170, 55, feed_of(view)))))

    def test_a_held_call_shows_its_command_and_the_key_of_its_page_beside_many_sessions(self):
        for count, columns, rows in ((50, 100, 30), (50, 120, 40), (20, 80, 24), (100, 170, 58), (50, 170, 58), (2, 60, 24)):
            view = view_of(crowd(count, min(count - 1, 5)))
            held = hold(view, 0, [{"id": "gate-1", "tool": "Bash", "command": "echo tree", "answer": "http://localhost:1/x"}])
            name = next(row.name for row in view.rows if row.number == held)
            self.assertIn(name, "\n".join(texts(drawn(view, columns, rows, feed_of(view)))), (count, columns, rows))
            view.choose(held)
            screen = drawn(view, columns, rows, feed_of(view))
            shown = "\n".join(texts(screen))
            self.assertIn("[y] approval page", shown, (count, columns, rows))
            self.assertIn("echo tree", shown, (count, columns, rows))
            self.assertIn("gate-1", screen.shown)

    def test_the_key_of_the_page_of_a_held_call_shows_however_long_the_command_is(self):
        address = "answer on the page: http://localhost:4711/#gate-1"
        for columns, rows, length, waiting in ((80, 24, 1120, 1), (100, 30, 2800, 1), (170, 40, 2800, 1), (80, 24, 20, 16)):
            view = view_of(crowd(waiting + 1, waiting))
            view.choose(hold(view, 0, [{"id": "gate-1", "tool": "Bash", "command": "echo tree " * (length // 10), "answer": address}]))
            shown = told(texts(drawn(view, columns, rows, feed_of(view))))
            self.assertIn("[y] approval page", shown, (columns, rows, length))

    def test_high_usage_is_brighter_and_never_has_a_colour_of_a_wait_and_u_hides_it(self):
        view = view_of(crowd(5, 0))
        feed = feed_of(view)
        tones = []
        for used in (59, 60, 84, 85):
            feed.windows = {"five_hour": {"used_percentage": used, "resets_at": NOW + 3600, "read_at": NOW - 60}}
            line = next(line for line in drawn(view, 170, 55, feed).lines if re.search(rf"claude .*{used}%", line.text) and "closest" not in line.text)
            tones.append(style_at(line, line.text.index(f"{used}%")))
        self.assertEqual((len(set(tones)), len(set(tones[:3]))), (2, 1))
        self.assertGreater(bright(tones[3]), bright(tones[2]))
        self.assertFalse([tone for tone in tones if any(loud in tone for loud in LOUD)])
        self.assertIn("85%", "\n".join(texts(drawn(view, 170, 55, feed))))
        view.press("z", NOW)
        self.assertNotIn("85%", "\n".join(texts(drawn(view, 170, 55, feed))))



class Below(unittest.TestCase):
    def test_the_facts_of_the_chosen_session_and_the_usage_stay_in_a_small_window(self):
        question = consent.QUESTION
        for count, waiting in ((1, 0), (4, 3), (6, 2), (8, 1), (12, 3), (20, 1), (20, 3)):
            for columns, rows, asks in ((80, 24, ""), (80, 23, question), (80, 24, question), (80, 28, question), (100, 24, question), (120, 40, "")):
                view = view_of(crowd(count, waiting))
                chosen = view.rows[-1]
                view.choose(chosen.number)
                view.asks, asks = ("", asks) if waiting else (asks, "")
                screen = scene.draw(view, [], NOW, columns, rows, watch._bottom(team.keys(view), columns, question=asks), feed_of(view))
                shown = "\n".join(line.text for line in screen.lines)
                with self.subTest(count=count, waiting=waiting, columns=columns, rows=rows, asked=bool(asks)):
                    if count >= 8 and rows < 40 and f" {chosen.number}  {team.called(chosen)} ─" not in shown:
                        self.assertTrue(all(re.search(LANE_SIGNS, lane_text(screen, row.number)) for row in view.rows) or all(team.called(row) in shown for row in view.rows))
                        view.press("d", NOW)
                        screen = scene.draw(view, [], NOW, columns, rows, watch._bottom(team.keys(view), columns, question=asks), feed_of(view))
                        shown = "\n".join(line.text for line in screen.lines)
                    self.assertRegex(shown, rf"[─━] {chosen.number}  {re.escape(team.called(chosen))} [─━]")
                    self.assertRegex(shown, r"Task|Asks|Worked")
                    self.assertRegex(shown, r"(?m)^ claude |USAGE|─ \d more facts? ─")
                    self.assertEqual(waiting_untold(view, screen), 0)

    def test_the_details_take_no_session_away_without_showing_their_facts(self):
        for count, waiting in ((1, 0), (1, 1), (3, 1), (8, 1), (20, 1), (50, 5), (100, 8)):
            for columns, rows in ((80, 18), (80, 20), (80, 24), (100, 30), (120, 26)):
                for asks in ("", consent.QUESTION):
                    view = view_of(crowd(count, waiting))
                    row = view.rows[-1]
                    view.choose(row.number)
                    view.asks, asks = ("", asks) if waiting else (asks, "")
                    seen = []
                    for _ in range(2):
                        screen = scene.draw(view, [], NOW, columns, rows, watch._bottom(team.keys(view), columns, question=asks), feed_of(view))
                        shown = "\n".join(line.text for line in screen.lines)
                        seen.append((len(listed(screen)), bool(re.search(rf"[─━] {row.number}  {re.escape(team.called(row))} [─━]", shown)), shown))
                        view.press("d", NOW)
                    (plain, facts, before), (detailed, opened, after) = seen
                    with self.subTest(count=count, waiting=waiting, columns=columns, rows=rows, asked=bool(asks or view.asks)):
                        self.assertTrue(opened or (detailed >= plain and "No room for the details" in after))
                        self.assertTrue(facts or "No Orchestrator runs" not in before)

    def test_the_key_for_the_details_never_shows_less_and_never_stays_silent(self):
        for count, waiting in ((1, 0), (1, 1), (3, 1), (8, 1), (12, 3), (50, 5)):
            for columns, rows in ((80, 18), (80, 24), (100, 30), (120, 40), (168, 59)):
                view = view_of(crowd(count, waiting))
                view.choose(view.rows[-1].number)
                seen = []
                for _ in range(2):
                    screen = scene.draw(view, [], NOW, columns, rows, watch._bottom(team.keys(view), columns), feed_of(view))
                    facts = {name for line in texts(screen) for name in re.findall(r"^[┃│] (Asks|Task|Goal|Last|Error|Next|State) ", line)}
                    seen.append((listed(screen), facts, texts(screen)))
                    view.press("d", NOW)
                (plain, few, before), (detailed, many, after) = seen
                with self.subTest(count=count, waiting=waiting, columns=columns, rows=rows):
                    self.assertGreaterEqual(detailed, plain)
                    self.assertGreaterEqual(many, few)
                    self.assertNotEqual(before, after)
                    if len(detailed) == len(plain) and "No room for" in "\n".join(after):
                        self.assertRegex("\n".join(after), "No room for (the|more) details[.]")

    def test_the_way_back_to_the_front_page_is_named_in_each_window_only_while_another_view_shows(self):
        for columns, rows in ((60, 24), (72, 18), (76, 24), (80, 18), (80, 24), (100, 30), (120, 40), (160, 48), (200, 60)):
            for opened in ("", "d", "t", "dt"):
                view = view_of(crowd(12, 3))
                for key in opened:
                    view.press(key, NOW)
                for note in ("", "No session waits for you.", "a long note " * 12):
                    bar = watch._opened(watch.Starter(Path("/none")), view, view.selected(), person_page.Tasks(), openings.Goals(), mock.Mock(), mock.Mock(), [], columns, False, False, False, mock.Mock(), mock.Mock())[1]
                    lines = texts(scene.draw(view, [], NOW, columns, rows, watch._bottom(bar, columns), feed_of(view), note))
                    with self.subTest(columns=columns, rows=rows, keys=opened, note=note[:12]):
                        self.assertEqual(re.findall(r"\[Esc\] (front page|back)\b", "\n".join(lines)) != [], bool(opened))
                        self.assertIn("[?]", lines[-1])

    def test_each_open_page_names_the_goals_and_the_way_back_in_the_line_of_keys(self):
        for columns, rows in ((80, 24), (100, 30), (120, 40), (160, 48), (200, 60)):
            for page in ("", "d", "t", "e", "board"):
                view = view_of([*crowd(4, 0), (Session(Group.STOPPED, "claude", "quince", "", "", NOW - 60, id="quince"), {})])
                view.roomy = spotlight.fits(columns, rows)
                view.board = page == "board"
                if page == "board" and not view.roomy:
                    continue
                if len(page) == 1:
                    view.press(page, NOW)
                goals, helped, looks = openings.Goals(), watch.Starter(Path("/none")), mock.Mock()
                looks.screen_of.return_value = None
                goals.open, helped.popup = True, (openings.HELP,)
                for name, starter, page_of_goals, reading in (("page", watch.Starter(Path("/none")), openings.Goals(), False), ("goals", watch.Starter(Path("/none")), goals, False), ("help", helped, openings.Goals(), False), ("screen", watch.Starter(Path("/none")), openings.Goals(), True)):
                    opened, bar = watch._opened(starter, view, view.selected(), person_page.Tasks(), page_of_goals, mock.Mock(), mock.Mock(), [], columns, False, False, reading, looks, mock.Mock())
                    last = texts(scene.draw(view, [], NOW, columns, rows, watch._bottom(bar, columns), feed_of(view), "", opened))[-1]
                    with self.subTest(columns=columns, rows=rows, page=page, open=name):
                        way = "" if name == "page" and not page else "front page" if name == "page" or not page else "2 times to front page"
                        self.assertEqual(re.findall(r"\[Esc\] (front page|\d times to front page)", last), [way] if way else [])
                        if opened is not None:
                            self.assertTrue(opened.way_out.endswith(f"[Esc] {way}"), opened.way_out)
                        if name == "page":
                            self.assertRegex(last, r"\[b\] goals( and tasks)?  ")
                view.press("\x1b", NOW)
                self.assertFalse(view.away)

    def test_each_page_but_the_front_page_names_itself_first_in_the_words_of_the_line_of_keys(self):
        named = {"": "front page", "d": "details", "t": "changes", "e": "ended sessions", "board": "board"}
        for columns, rows in ((60, 16), (72, 18), (80, 24), (100, 30), (120, 40), (150, 46), (200, 60)):
            for waiting in (0, 1, 3):
                for page, name in named.items():
                    view = view_of([*crowd(6, waiting), (Session(Group.STOPPED, "claude", "quince", "", "", NOW - 60, id="quince"), {})])
                    view.roomy, view.board = spotlight.fits(columns, rows), page == "board"
                    if page == "board" and not view.roomy:
                        continue
                    if len(page) == 1:
                        view.press(page, NOW)
                    feed = feed_of(view)
                    first = texts(scene.draw(view, [], NOW, columns, rows, [cockpit.Line("")], feed))[0]
                    with self.subTest(columns=columns, rows=rows, waiting=waiting, page=page):
                        self.assertEqual([one for one in named.values() if re.search(rf"(?<!\S){one}(?!\S)", first)], [name] if page else [], first)
                        if waiting:
                            self.assertRegex(first, r" (?:asks|waits|waiting) ")
                    goals = openings.Goals()
                    goals.open = True
                    opened, _ = watch._opened(watch.Starter(Path("/none")), view, view.selected(), person_page.Tasks(), goals, mock.Mock(), mock.Mock(), [], columns, False, False, False, mock.Mock(), mock.Mock())
                    lines = texts(scene.draw(view, [], NOW, columns, rows, [cockpit.Line("")], feed, "", opened))
                    with self.subTest(columns=columns, rows=rows, waiting=waiting, page=page, open="goals"):
                        self.assertNotRegex(lines[0], rf"(?<!\S){name}(?!\S)")
                        self.assertIn("GOALS AND TASKS", "\n".join(lines))

    def _bar(self, view: cockpit.View, columns: int, rows: int, goals: bool = False, helped: bool = False, docking: bool = False, reading: bool = False, line: int = -1) -> str:
        page, starter, looks = openings.Goals(), watch.Starter(Path("/none")), mock.Mock()
        page.open, starter.popup, looks.screen_of.return_value = goals, (openings.HELP,) if helped else (), None
        opened, bar = watch._opened(starter, view, view.selected(), person_page.Tasks(), page, mock.Mock(), mock.Mock(), [], columns, docking, False, reading, looks, mock.Mock())
        return texts(scene.draw(view, [], NOW, columns, rows, watch._bottom(bar, columns), feed_of(view), "", opened))[line]

    def test_the_way_back_counts_each_page_that_is_open_below_the_top_one(self):
        ways = ("front page", "2 times to front page", "3 times to front page")
        for columns, rows in ((100, 30), (120, 40), (160, 48)):
            for below in ({}, {"reading": True}, {"docking": True}):
                for top in ({"goals": True}, {"helped": True}):
                    for lists in (False, True):
                        view = view_of(crowd(4, 0))
                        view.details = lists
                        last = self._bar(view, columns, rows, **top, **below)
                        with self.subTest(columns=columns, below=below, top=top, lists=lists):
                            self.assertEqual(len(view.levels()), 1 + bool(below) + lists)
                            self.assertIn(f"[Esc] {ways[bool(below) + lists]}  [", last)

    def test_the_line_of_keys_names_the_goals_in_each_window(self):
        for columns, rows in ((40, 16), (52, 16), (60, 24), (71, 24), (72, 18), (76, 24), (80, 24), (84, 24), (90, 30), (100, 30), (120, 40), (160, 48)):
            for waiting in (0, 1, 2):
                for page in ("", "d", "t", "e", "dt", "screen", "docked"):
                    view = view_of(crowd(12, waiting))
                    for key in page if len(page) < 3 else "":
                        view.press(key, NOW)
                    last = self._bar(view, columns, rows, reading=page == "screen", docking=page == "docked")
                    if last.startswith("╶"):
                        last = self._bar(view, columns, rows, docking=True, line=-2)
                    with self.subTest(columns=columns, rows=rows, waiting=waiting, page=page):
                        self.assertIn("[?]", last)
                        self.assertLessEqual(len(last), columns)
                        if columns >= 80 or not waiting:
                            self.assertRegex(last, r"\[b\] goals( and tasks)?(  |$)")
                        if waiting and page not in ("screen", "docked") and columns in (52, 60, 71):
                            self.assertIn("[l] look at ", last)

    def test_the_name_of_the_page_is_the_one_that_is_drawn_without_a_session(self):
        view = view_of([])
        view.roomy = view.board = True
        last = self._bar(view, 150, 46)
        screen = drawn(view, 150, 46, feed_of(view))
        self.assertEqual(screen.page, "cards")
        self.assertNotRegex(texts(screen)[0], r"(?<!\S)(?:front page|board)(?!\S)")
        self.assertNotIn("[Esc]", last)

    def test_a_view_without_room_says_so_and_still_names_the_way_back(self):
        for columns in (72, 76, 80, 100):
            view = view_of(crowd(50, 5))
            view.press("d", NOW)
            last = texts(drawn(view, columns, 18, feed_of(view)))[-1]
            with self.subTest(columns=columns):
                self.assertRegex(last, r"No room for (the|more) details\.  \[Esc\] (front page|back)\b.*\[\?\]")

    def test_the_key_for_the_details_keeps_the_tasks_that_the_list_shows(self):
        for count, waiting, columns, rows in ((20, 1, 140, 34), (50, 0, 168, 59)):
            view = view_of(crowd(count, waiting))
            view.choose(view.rows[-1].number)
            view.press("d", NOW)
            screen = scene.draw(view, [], NOW, columns, rows, watch._bottom(team.keys(view), columns), feed_of(view))
            with self.subTest(count=count, columns=columns, rows=rows):
                self.assertRegex("\n".join(texts(screen)), r"TOOL +TASK ")
                self.assertEqual(len(listed(screen)), count)
                self.assertIn("No room for more details.", "\n".join(texts(screen)))


class Openings(unittest.TestCase):
    def test_the_lanes_and_their_hours_stay_when_something_opens(self):
        for count in (8, 50):
            view = view_of(crowd(count, 1))
            feed = feed_of(view)
            help_ = openings.keys(view, "turn off", "let the mouse mark text", ["a note"], 170)
            for opened in (reads(), help_, openings.stop(view.rows[1], "stop it? y/n")):
                screen = drawn(view, 170, 55, feed, opened=opened)
                shown = "\n".join(texts(screen))
                at = (count, opened.title)
                self.assertRegex(shown.upper(), rf"[─━╸] {re.escape(opened.title.upper())} ", at)
                for number in numbers_in(screen.lines[hours_at(screen) :]):
                    for line, left, right in cells_of(screen, number, listing=True)[-1:]:
                        self.assertRegex(line.text[left:right].rstrip(), rf"{LANE[1:-2]}{{20,}}$", at)
                self.assertRegex(shown, r"\d\d:\d\d.* now", at)
                self.assertRegex(shown, "[█▆▁·]{9}", at)
                self.assertEqual(len(listed(screen)), count, at)
                for row in view.rows:
                    self.assertRegex(lane_text(screen, row.number), LANE_SIGNS, (*at, row.name))

    def test_the_way_into_the_open_session_is_not_offered_twice(self):
        view = view_of(crowd(8, 1))
        feed = feed_of(view)
        view.choose(view.urgent()[0].number)
        self.assertIn("[Space]", told(texts(drawn(view, 170, 55, feed))))
        opened = openings.screen_of(view.urgent()[0], True, lambda width, room: ["Enter to choose"])
        self.assertNotIn("[Space]", told(texts(drawn(view, 170, 55, feed, opened=opened))))

    def test_a_screen_that_is_only_read_says_so_and_names_the_key_that_answers(self):
        view = view_of(crowd(3, 1))
        opened = openings.screen_of(view.urgent()[0], True, lambda width, room: ["Enter to choose"])
        shown = "\n".join(texts(drawn(view, 170, 55, feed_of(view), opened=opened)))
        self.assertIn("you only read here, your keys do not go to it", shown)
        self.assertIn("[Tab] answer", shown)

    def test_a_screen_that_cannot_be_read_says_where_to_go(self):
        view = view_of(crowd(3, 1))
        opened = openings.screen_of(view.rows[0], False, lambda width, room: None)
        self.assertIn("STEER-IT cannot read this screen from here.", "\n".join(line.text for line in opened.fill(170, 20)))

    def test_the_help_says_what_space_and_esc_do_in_the_view_below_it(self):
        view = view_of(crowd(3, 1))
        for width, opened, space in ((170, "", "the board, or the same as l"), (170, "d", "the same as l"), (170, "t", "the same as l"), (80, "", "the same as l"), (60, "d", "the same as l")):
            view.press("\x1b", NOW)
            for key in opened:
                view.press(key, NOW)
            shown = "\n".join(line.text for line in openings.keys(view, "turn off", "let the mouse mark text", [], width).fill(width, 60))
            with self.subTest(width=width, keys=opened):
                self.assertRegex(shown, rf"Space +{space}(  |$|\n)")
                self.assertRegex(shown, r"Esc +close, then the front page")

    def test_the_line_of_keys_names_x_for_stop_and_takes_no_key_for_questions_away(self):
        for count, waiting in ((5, None), (5, 1), (12, 3)):
            for columns, rows in ((60, 24), (80, 24), (100, 30), (120, 40), (140, 40), (160, 45), (200, 58)):
                view = view_of(crowd(count, waiting))
                with self.subTest(count=count, waiting=waiting, columns=columns):
                    named = re.findall(r"\[([^]]+)\]", texts(drawn(view, columns, rows))[-1])
                    with mock.patch.object(lower, "_with_stop", side_effect=lambda keys, room: cockpit.kept_keys(keys, room, 5)):
                        before = re.findall(r"\[([^]]+)\]", texts(drawn(view, columns, rows))[-1])
                    self.assertLessEqual(set(before) - set(named), {"t", "o", "d"})
                    self.assertEqual([key for key in named if key != "x"], [key for key in before if key in named])
                    self.assertTrue("x" in named or columns < 140, named)

    def test_a_low_window_names_x_for_stop_and_loses_no_other_key(self):
        def low(view, columns, keys):
            screen = scene.draw(view, [], NOW, columns, 17, watch._bottom(keys, columns), feed_of(view))
            return re.findall(r"\[([^]]+)\]", [line for line in texts(screen) if line.strip()][-1])

        for count, waiting in ((5, None), (5, 1), (12, 3)):
            for columns in (60, 80, 120, 160, 200, 240):
                view = view_of(crowd(count, waiting))
                with self.subTest(count=count, waiting=waiting, columns=columns):
                    named, before = low(view, columns, team.front_keys(view)), low(view, columns, team.keys(view))
                    self.assertEqual([key for key in named if key != "x"], before)
                    self.assertTrue("x" in named or columns < 200, named)
        view.rows = [replace(row, session=replace(row.session, group=Group.STOPPED)) for row in view.rows]
        self.assertNotIn("x", low(view, 200, team.front_keys(view)))

    def test_the_line_of_keys_names_no_stop_for_a_session_that_has_ended(self):
        view = view_of(crowd(4, 0))
        self.assertIn("[x] stop", texts(drawn(view, 160, 45))[-1])
        view.rows = [replace(row, session=replace(row.session, group=Group.STOPPED)) for row in view.rows]
        self.assertIs(view.selected().session.group, Group.STOPPED)
        self.assertNotIn("[x]", texts(drawn(view, 160, 45))[-1])

    def test_the_help_names_each_key_once_at_every_width(self):
        view = view_of(crowd(3, 1))
        for width in (72, 100, 120, 170):
            shown = "\n".join(line.text for line in openings.keys(view, "turn off", "let the mouse mark text", [], width).fill(width, 40))
            for key in ("Space", "Tab", "Alt+I", "Alt+H", "Alt+K", "Alt+J", "x Del", "PgUp PgDn"):
                self.assertEqual(len(re.findall(rf"(?m)(?:^|  ){re.escape(key)}  ", shown)), 1, (width, key))


class Head(unittest.TestCase):
    def test_the_first_line_says_how_many_wait_at_every_width(self):
        view = view_of(crowd(12))
        for columns in range(60, 201):
            self.assertEqual(needs(drawn(view, columns, 24)), 3, columns)

    def test_a_message_does_not_hide_how_many_wait(self):
        view = view_of(crowd(12))
        for columns, rows, note, said in ((120, 30, "activity is off now", "activity is off now"), (60, 24, "the question expired " * 9, "the question expired")):
            screen = drawn(view, columns, rows, note=note)
            self.assertEqual(needs(screen), 3)
            self.assertRegex(texts(screen)[0], r"^(?:┏━| !|) ?3 waiting")
            self.assertIn(said, texts(screen)[-1 if columns >= 100 else 0])
            self.assertLessEqual(max(len(text) for text in texts(screen)), columns)

    def test_a_failed_read_never_says_that_nothing_waits(self):
        view = view_of(crowd(3, 0))
        view.failed = True
        for columns, rows in ((60, 24), (100, 30), (170, 55)):
            shown = told(texts(drawn(view, columns, rows)))
            self.assertNotIn("nothing waiting", shown.lower(), columns)
            self.assertIn("sessions not checked", shown, columns)

    def test_a_failed_read_is_named_at_every_size_and_never_looks_like_nothing_runs(self):
        view = view_of([])
        view.failed = True
        for rows in range(6, 30):
            shown = "\n".join(line.text for line in scene.draw(view, ["claude agents --json failed", "second", "third"], NOW, 80, rows, [cockpit.Line("keys")]).lines)
            self.assertIn("claude agents --json failed", shown)
            self.assertIn("(+2 more: [?])", shown)
            self.assertNotIn("no session runs", shown.lower())

    def test_the_question_of_now_wins_over_a_saved_one(self):
        for text, asked, wanted in (("", "Drop the orders table now?", "Drop the orders table now?"), ("permission prompt", "", "permission prompt; asks: Which colour?"), ("input needed", "", "Which colour?"), ("open the session to see why, no reason given", "", "Which colour?")):
            view = view_of([(Session(Group.WAITING, "claude", "fig", "", text, NOW - 60, asked, id="fig"), {"question": "Which colour?"})])
            self.assertIn(wanted, texts(drawn(view, 160, 30))[2])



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
        view = view_of(crowd(12, 1))
        view.choose(view.rows[0].number)
        self.assertRegex(texts(drawn(view, 120, 30))[-1], r"\[(?:w|F6|Alt\+I)\]")
        view.choose(view.urgent()[0].number)
        self.assertNotRegex(texts(drawn(view, 120, 30))[-1], r"\[(?:w|F6|Alt\+I)\]")




class Pages(unittest.TestCase):
    def test_the_page_keys_reach_the_first_and_the_last_session(self):
        for count in (12, 120):
            view = view_of(crowd(count))
            for key, end in ((cockpit.PAGE_DOWN, count), (cockpit.PAGE_UP, 1)):
                for _ in range(count // 2):
                    drawn(view, 100, 24)
                    view.press(key, NOW)
                self.assertEqual(view.selected().number, end)

    def test_a_page_key_skips_no_session_of_a_small_window(self):
        view, seen = view_of(crowd(120)), set()
        view.choose(1)
        for _ in range(60):
            drawn(view, 100, 24)
            part = view.scroll.part()
            seen.update(range(part["first"], part["last"] + 1))
            view.press(cockpit.PAGE_DOWN, NOW)
        self.assertEqual(seen, set(range(1, part["of"] + 1)))


class Reach(unittest.TestCase):
    def numbers(self, screen):
        return {line.row for line in screen.lines} | {place[2] for line in screen.lines for place in line.places}

    def test_the_keys_reach_session_sixty_of_a_hundred_and_it_is_on_the_screen(self):
        for columns, rows in ((170, 55), (120, 40), (80, 24)):
            with self.subTest(columns=columns, rows=rows):
                view = view_of(crowd(100))
                view.choose(1)
                pressed = 0
                while 60 not in self.numbers(drawn(view, columns, rows)) and pressed < 100:
                    view.press("\x1b[6~", NOW)
                    pressed += 1
                while view.selected().number != 60 and pressed < 100:
                    view.press("\x1b[B", NOW)
                    pressed += 1
                self.assertEqual(view.selected().number, 60)
                self.assertLess(pressed, 60)
                self.assertIn(60, self.numbers(drawn(view, columns, rows)))

    def test_a_page_key_at_the_last_or_first_session_stays_there(self):
        for columns, rows in ((170, 55), (120, 40), (80, 24)):
            for key in ("\x1b[6~", "\x1b[5~"):
                with self.subTest(columns=columns, rows=rows, key=key):
                    view = view_of(crowd(100))
                    view.choose(1)
                    chosen = []
                    for _ in range(30):
                        drawn(view, columns, rows)
                        view.press(key, NOW)
                        chosen.append(view.selected().number)
                    self.assertEqual(set(chosen[-10:]), {view.listed()[-1 if key == "\x1b[6~" else 0].number})


class Bar(unittest.TestCase):
    def test_the_key_bar_keeps_the_key_for_all_keys_at_every_width(self):
        for columns in range(60, 201):
            self.assertIn("[?] all keys", texts(drawn(view_of(crowd(12)), columns, 24))[-1], columns)

    def test_the_bar_offers_the_screen_of_the_waiting_session_first(self):
        view = view_of(crowd(12))
        view.choose(view.rows[0].number)
        for columns in (80, 120, 200):
            bar = texts(drawn(view, columns, 24))[-1]
            self.assertRegex(bar, rf"\[w\] next[^:]*: {view.urgent()[0].number}\b", columns)
            self.assertLess(bar.index("[w] next"), min(bar.index(key) for key in ("[Enter]", "[Tab]", "[?]") if key in bar), columns)




class Targets(unittest.TestCase):
    def test_each_key_names_its_session_when_look_opens_another_one(self):
        view = view_of(crowd(12, 1))
        view.choose(next(row.number for row in view.rows if not row.waits))
        name, waiting = view.selected().name, view.urgent()[0].name
        keys = dict(team.keys(view))
        self.assertEqual((keys["l"], keys["Tab"], keys["Enter"]), (f"look at {waiting}", f"write to {name}", f"{name} in full"))
        view.choose(view.urgent()[0].number)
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
            view.choose(hold(view, 0, prompts))
            below = openings.screen_of(view.selected(), True, lambda width, room: ["the screen"])
            for columns in (*range(40, 181, 7), 71, 72, 149, 150):
                for rows in (10, 14, 24, 40):
                    for opened in (None, below):
                        screen = scene.draw(view, [], NOW, columns, rows, [cockpit.Line("keys")], feed_of(view), opened=opened)
                        shown = "\n".join(texts(screen))
                        for number in range(count):
                            if f"gate-{number}" in screen.shown:
                                self.assertIn(f"water{number}", shown, (count, columns, rows, opened is None))

    def test_a_selected_session_shows_the_command_of_its_first_call_at_each_size_with_one_or_more_calls(self):
        below = openings.screen_of(view_of(crowd(3, 1)).urgent()[0], True, lambda width, room: ["the screen"])
        for count in (1, 2, 5):
            for sessions in (9, 50):
                view = view_of(crowd(sessions, 1))
                view.choose(hold(view, 0, [{"id": f"gate-{place}", "tool": "Bash", "command": f"water{place} the trees", "answer": "http://localhost:1/x"} for place in range(count)]))
                feed = feed_of(view)
                for columns, rows in ((170, 55), (170, 30), (120, 40), (100, 24), (80, 24), (80, 16)):
                    for opened in (None, below):
                        shown = "\n".join(texts(scene.draw(view, [], NOW, columns, rows, [cockpit.Line("keys")], feed, opened=opened)))
                        with self.subTest(count=count, sessions=sessions, columns=columns, rows=rows, opened=bool(opened)):
                            self.assertIn("water0", shown)
                            self.assertTrue(count == 1 or "water1" in shown or re.search(rf"\b1 of {count}\b", shown), shown)

    def test_a_waiting_session_names_its_project_its_last_command_and_who_started_it(self):
        view = view_of([(Session(Group.WAITING, "claude", "fig", "", "", NOW - 60, "Go on?", id="fig", kind=Kind.STARTED, parent="plum", action="Edit session.py"), {"task": "orchard-7"}), *crowd(3, 0)])
        view.titles, view.goals = {"orchard-7": "Water the trees"}, {"shop": "Open in spring"}
        view.choose(view.urgent()[0].number)
        for changes in (False, True):
            view.changes = changes
            facts = dict(team.facts(view, view.urgent()[0], "1m"))
            self.assertEqual(facts["Last"], "Edit session.py")
            self.assertIn("shop", facts["Project" if changes else "State"])
            self.assertIn("helper of plum", facts["State"])
        view.changes = False
        for columns, rows in ((170, 55), (120, 40), (100, 40)):
            shown = chosen_box(view, columns, rows)
            with self.subTest(columns=columns, rows=rows):
                self.assertIn("Water the trees", shown)
                self.assertRegex(shown, r"helper of plum, in shop")
                self.assertRegex(shown, r"(?i)waiting.*\b1(?:m| min)\b")
                self.assertRegex(shown, r"\bclaude\b")
                self.assertIn("Open in spring", shown)
                self.assertRegex(shown, r"Last Edit session.py")

    def test_a_waiting_session_stays_in_view_in_a_small_window_while_the_person_types_to_another_one(self):
        for waiting in (1, 3):
            for tall in (24, 20, 16, 14, 12, 10, 8):
                for columns in (80, 170):
                    view = view_of(crowd(8, waiting))
                    typed = [row for row in view.rows if not row.waits][-1]
                    view.choose(typed.number)
                    feed = feed_of(view)
                    top = tall - 1 - watch._share_of(view, feed, columns, tall)
                    shown = texts(scene.draw(view, [], NOW, columns, top, cockpit.key_lines(watch.typing_bar(), columns, 1), feed, opened=openings.docked(typed, True)))
                    with self.subTest(waiting=waiting, tall=tall, columns=columns):
                        in_view = [row.name for row in view.rows if row.waits and any(row.name in line for line in shown[1:])]
                        self.assertTrue(in_view)
                        self.assertTrue(len(in_view) == waiting or re.search(rf"\b{waiting} waiting", shown[0]))
                        self.assertTrue(any(typed.name in line for line in shown[1:]), shown)

    def test_a_held_call_with_a_long_tool_name_counts_as_shown_only_with_its_command(self):
        view = view_of(crowd(4, 2))
        for place in (0, 1):
            hold(view, place, [{"id": f"gate-{place}", "tool": "mcp__orchard__browser_click", "command": f"water{place} the trees"}])
        view.choose(view.urgent()[0].number)
        for columns in range(57, team.SIDE_BY_SIDE):
            screen = scene.draw(view, [], NOW, columns, 30, [], feed_of(view))
            if "gate-1" in screen.shown:
                self.assertIn("water1", "\n".join(texts(screen)), columns)

    def test_a_long_name_hides_no_time_of_a_session(self):
        made = [(Session(Group.IDLE, "claude", f"{place}" + "x" * (50 if place == 3 else 8), "", "", NOW - 300, "", id=str(place)), {}) for place in range(60)]
        view = view_of(made)
        for idles in (False, True):
            view.idles = idles
            for columns, rows in ((120, 45), (170, 55)):
                screen = drawn(view, columns, rows, feed_of(view))
                seen = numbers_in(screen.lines[hours_at(screen) :])
                self.assertTrue(seen)
                for number in seen:
                    self.assertRegex(row_text(screen, number, True), r"\b5(?:m| min)\b", (columns, idles, number))

    def test_the_changes_keep_the_facts_of_the_selected_session_in_a_narrow_window(self):
        view = view_of(crowd(3, 0))
        view.changes = True
        view.choose(view.rows[0].number)
        shown = "\n".join(texts(drawn(view, 100, 50, feed_of(view))))
        self.assertIn("CHANGES", shown)
        self.assertRegex(shown, r"\n│ State +\w+")
        self.assertRegex(shown, rf"▌ +1  {view.rows[0].name} +· no signal")

    def test_the_state_names_who_started_a_helper(self):
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig", kind=Kind.STARTED, parent="plum"), {})])
        row = (view.rows + view.hidden)[0]
        self.assertIn("helper of plum", dict(team.facts(view, row, "1m"))["State"])

    def test_an_open_screen_names_the_waiting_session_that_look_opens(self):
        view = view_of(crowd(12, 1))
        view.choose(next(row.number for row in view.rows if not row.waits))
        self.assertEqual(dict(team.keys(view, True))["l"], f"look at {view.urgent()[0].name}")
        view.choose(view.urgent()[0].number)
        self.assertNotIn("l", dict(team.keys(view, True)))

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
                room = scene.note_room(view, columns, 40)
                message = ("the page is open now " * 20)[: room - 1] + "."
                shown = texts(drawn(view, columns, 40, feed_of(view), message))
                self.assertIn(told([message]), told([shown[-1 if scene.fits(columns, 40) else 0]]), (waiting, columns))

    def test_long_names_and_several_tools_move_no_lane_and_hide_no_time(self):
        for length in (8, 14, 24, 45):
            made = []
            for place in range(9):
                group = (Group.WAITING, Group.WORKING, Group.IDLE)[place % 3]
                made.append((Session(group, TOOLS[place % 3], f"{place}" + "x" * length, "", "", NOW - 300, "Go on?" if group is Group.WAITING else "", id=str(place)), {"task": "orchard-abcdef.12345"}))
            view = view_of(made)
            view.choose(hold(view, 0, [{"id": "gate-1", "tool": "Bash", "command": "water"}]))
            feed = feed_of(view)
            for columns in range(72, 200, 4):
                for rows in (24, 40, 60):
                    screen = drawn(view, columns, rows, feed)
                    with self.subTest(length=length, columns=columns, rows=rows):
                        self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen.lines), columns)
                        self.assertEqual(hours_at(screen) == 0, columns >= 156 and rows >= 46)
                        right = edge(screen) if hours_at(screen) else 0
                        waiting = view.selected().number
                        self.assertIn(waiting, listed(screen))
                        self.assertRegex(row_text(screen, waiting), r"\b5(?:m| min)\b")
                        self.assertIn("[Enter] open", told(texts(screen)))
                        for number in {row for line in screen.lines[hours_at(screen) :] for _, _, row in line.places if row}:
                            self.assertRegex(row_text(screen, number, True), r"\b5(?:m| min)\b")
                            if right and not any(" IDLE ─" in line for line in texts(screen)):
                                self.assertRegex(listing_line(screen, number).text[right:], LANE)

    def test_long_names_move_no_lane_above_the_cards(self):
        for length in (8, 24, 45):
            view = view_of([(Session((Group.WORKING, Group.IDLE)[place % 2], TOOLS[place % 3], f"{place}" + "x" * length, "", "", NOW - 300, id=str(place)), {}) for place in range(9)])
            for columns in (152, 168, 196):
                screen = drawn(view, columns, 60, feed_of(view))
                with self.subTest(length=length, columns=columns):
                    self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen.lines), columns)
                    for row in view.rows:
                        self.assertRegex(listing_line(screen, row.number).text[edge(screen) :], LANE)

    def test_the_goals_name_a_hidden_helper_and_do_not_guess_after_a_failed_read(self):
        view = view_of([(Session(Group.WORKING, "claude", "fig", "", "", NOW, id="fig-id"), {})])
        helper = Session(Group.IDLE, "codex", "", "", "", NOW, id="helper-id", kind=Kind.STARTED)
        view.hidden = view_of([(helper, {})]).hidden
        held = [{"id": f"shop-{number}", "title": "Open the shop", "status": "in_progress", "holder": {"session": holder}} for number, holder in enumerate(("fig", "helper-id", "gone"))]

        def shown():
            return [line.text for line in openings.Goals().opened(page_of("shop", "Open"), [("shop", "Open", held, [])], view, NOW, "").fill(170, 40)]

        lines = "\n".join(shown())
        self.assertRegex(lines, r"fig +works")
        self.assertRegex(lines, r"○ helper +idle")
        self.assertRegex(lines, r"(?s)Left behind, the session that took it has ended  1\b.*shop-2 +Open the shop +left by gone")
        view.failed = True
        self.assertRegex("\n".join(shown()), r"gone +not known")

    def test_the_stop_question_shows_in_the_smallest_window(self):
        view = view_of(crowd(3))
        for rows in (5, 6, 8, 24):
            screen = scene.draw(view, [], NOW, 80, rows, [cockpit.Line("keys")], feed_of(view), opened=openings.stop(view.rows[0], "stop fix-login? y/n"))
            self.assertIn("stop fix-login? y/n", "\n".join(texts(screen)), rows)


HIDDEN = "\x1b[31m\N{RIGHT-TO-LEFT OVERRIDE}\N{ZERO WIDTH SPACE}\x07\x9b\n"
SHARED = "orchard-gate-orchard-gate-orchard-gate-orchard-gate-"


def page_of(name: str, aim: str) -> goal_page.Page:
    found = goal_page.Found(History())
    return goal_page.Page(found, goal_page.rows(found.history, name, [name]), today={name: aim})


def edge(screen: cockpit.Screen) -> int:
    lines = screen.lines[hours_at(screen) :]
    if frame := next((line.text for line in lines if line.text.startswith("┍") and "╸" in line.text), ""):
        return frame.index("╸")
    return next(re.search("[├─┼]", line.text).start() for line in lines if line.places and re.search("[├─┼]", line.text))


def listing_line(screen: cockpit.Screen, number: int) -> cockpit.Line:
    return next(line for line in screen.lines[hours_at(screen) :] if any(row == number for _, _, row in line.places))


def lanes_of(screen: cockpit.Screen, number: int) -> list[str]:
    return [line.text[edge(screen) :] for line in screen.lines[hours_at(screen) :] if any(row == number for _, _, row in line.places)]


def chosen_box(view: cockpit.View, columns: int, rows: int) -> str:
    row, was = view.selected(), view.details
    view.details = True
    screen = drawn(view, columns, rows, feed_of(view))
    view.details = was
    lines = texts(screen)
    top = next(place for place, line in enumerate(lines) if re.match(rf"[┌┏][─━] {row.number}  {re.escape(row.name)} ", line))
    end = next(line for line in lines[top:] if line[0] in "└┗")
    return f"{told([lines[top]])} {panel(screen, f'{lines[top][1]} {row.number}  {row.name} ')} {told([end])}"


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
            grid = [(columns, rows) for columns in (60, 71, 72, 80, 120, 170) for rows in (10, 13, 14, 16, 20, 24, 40, 55)]
            for place in sorted({0, waiting // 2, waiting - 1, count - 1}):
                view.choose(view.rows[place].number)
                for columns, rows in (*grid, (72, 17), (72, 18), (109, 24), (110, 24), (149, 34), (150, 33), (150, 34), (149, 46), (150, 45), (150, 46)):
                    for opened in (None, reads()):
                        screen = drawn(view, columns, rows, feed, opened=opened)
                        with self.subTest(count=count, waiting=waiting, chosen=place, columns=columns, rows=rows, opened=bool(opened)):
                            self.assertEqual(needs(screen), waiting)
                            self.assertLessEqual(waiting_named(screen), {row.number for row in view.rows if row.waits})
                            self.assertEqual(waiting_untold(view, screen), 0)
                            self.assertEqual(len(listed(screen)) + counted(screen), count)

    def test_all_waiting_sessions_stand_above_the_others_with_the_longest_wait_on_top(self):
        for count, waiting in ((12, 3), (20, 8), (50, 5)):
            view = view_of(crowd(count, waiting))
            for columns, rows in ((60, 24), (80, 24), (100, 30), (120, 40), (170, 55)):
                screen = drawn(view, columns, rows, feed_of(view))
                lines = screen.lines
                first = {row.number: next(((place, min(left for left, _, number in [(0, 0, line.row), *line.places] if number == row.number)) for place, line in enumerate(lines) if row.number in {line.row, *(number for _, _, number in line.places)}), None) for row in view.rows}
                waits = [first[row.number] for row in view.urgent()[:waiting]]
                others = [place for row in view.rows if not row.waits and (place := first[row.number])]
                with self.subTest(count=count, waiting=waiting, columns=columns, rows=rows):
                    self.assertNotIn(None, waits)
                    places = [place for place, _ in waits]
                    self.assertEqual(places, sorted(set(places)))
                    self.assertLess(places[-1], min(place for place, _ in others))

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
                    screen = drawn(view, columns, rows, feed)
                    shown = texts(screen)
                    with self.subTest(living=living, gone=gone, shows=shows, columns=columns, rows=rows):
                        self.assertEqual((len(shown), "[?] all keys" in shown[-1]), (rows, True))
                        self.assertTrue(shown[-1].startswith(" ["), shown[-1])
                        self.assertEqual(len(listed(screen)) + counted(screen), living)
                        seen = len(set(re.findall(r"\bold-\d+", "\n".join(shown))))
                        self.assertTrue(seen == gone or re.search(rf"\b{gone} ended", "\n".join(shown)), seen)
                        if columns >= 100 and not shows:
                            self.assertIn(f"× {gone} ended", shown[0])
                        if shows and living < 50:
                            self.assertGreater(seen, 0)
                        if shows and (living, gone, rows) == (4, 8, 55):
                            self.assertEqual(seen, gone)
        view, feed = after_an_end(crowd(8, 0), 20, True)
        for columns, rows in ((170, 58), (80, 24), (80, 13)):
            shown = texts(drawn(view, columns, rows, feed))
            with self.subTest(living=8, gone=20, columns=columns, rows=rows):
                self.assertEqual((len(shown), "[?] all keys" in shown[-1]), (rows, True))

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
                room = scene.note_room(view, columns, 40)
                for length in (room - 1, room, room + 1, room + 2, 2 * room):
                    message = ("the page is open now " * 20)[: length - 1] + "."
                    starter = watch.Starter(Path("."))
                    starter.told = message
                    starter.fade(room, 100.0)
                    opened = openings.note(starter.popup[0], starter.popup[1:], columns) if starter.popup else None
                    shown = texts(drawn(view, columns, 40, feed, starter.told, opened))
                    with self.subTest(waiting=waiting, columns=columns, length=length, room=room):
                        place = shown[1:] if opened else [shown[-1 if scene.fits(columns, 40) else 0]]
                        self.assertIn("".join(message.split()), told(place).replace(" ", ""))

    def test_a_held_call_of_one_of_many_counts_as_shown_only_with_its_command(self):
        view = view_of(crowd(20, 12))
        for place in range(12):
            hold(view, place, [{"id": f"gate-{place}", "tool": "Bash", "command": f"water{place}x the trees of the field", "answer": "http://localhost:1/x"}])
        feed = feed_of(view)
        found = set()
        for place in range(12):
            view.choose(view.urgent()[place].number)
            for size in ((170, 55), (150, 34), (80, 24)):
                screen = drawn(view, *size, feed)
                found |= set(screen.shown)
                for one in screen.shown:
                    self.assertIn(f"water{one.removeprefix('gate-')}x", "\n".join(texts(screen)), (place, size))
        for place in (0, 5, 11, 15):
            view.choose(view.urgent()[place].number)
            for columns in (57, 60, 71, 72, 80, 120, 150, 170):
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
            shown = told(texts(drawn(view, columns, rows, feed_of(view))))
            with self.subTest(columns=columns, rows=rows):
                self.assertIn("Keep the tree?", shown)
                self.assertRegex(shown, r"fig asks you.*helper of Orchestrator")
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
            openings.Goals().opened(page_of(f"shop{HIDDEN}", f"Open{HIDDEN}"), [(f"shop{HIDDEN}", f"Open{HIDDEN}", held, [{"id": f"shop-9{HIDDEN}", "title": f"Rake{HIDDEN}it"}])], view, NOW, ""),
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
