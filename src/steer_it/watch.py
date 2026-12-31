import contextlib
import os
import re
import select
import shutil
import signal
import subprocess
import tempfile
import sys
import termios
import threading
import time
import tty
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Protocol

from steer_it import above as above_page, asked, cells, claude, cockpit, cockpit_act, cockpit_load, cockpit_press, cockpit_state, cockpit_turn, codex, consent, copilot, engine, exchange_notice, front_task, goal, goal_form, goal_page, goal_propose, goal_yes, goals as goal_records, half_way, held, herdr, kept, lanes, last_workspace, live, mouse, needs, opening, openings, passkey_notice, person_box, person_page, privacy, progress, prompts, question_popup, question_reader, resolver, room_notice, scene, seat, signs, spotlight, start_panel, tab_screen, team, terminal, tracker, version, version_notice, visibility
from steer_it.cockpit_rules import Place
from steer_it.guess import HAS_TASK
from steer_it.needs import collect, visible
from steer_it.question import with_a_task, open_by, stamp
from steer_it.session import COULD_NOT_START, NAME, NOT_ON_PATH, Group, Session, SourceError, installed_program, not_started
from steer_it.start_steps import RECORD_PREFIX
from steer_it.state import as_saved, folder_stamps, stamps, still_open

CHECK_EVERY = 1
STATES_EVERY = 0.25
CLOSE_LOOK = 0.05
DOCK_REST = 0.3
SOON_RELEASED = 0.7
CLAUDE_AT_LEAST_EVERY = 30
ENDED_FOR = 5
OLD_LIST_FOR = 600
OLD_LIST = "Old Claude Code list from {}. "
LATEST_EVERY = 5
CONTEXT_EVERY = 30
CLAIMS_EVERY = 60
PROGRESS_EVERY = 120
NEWS_EVERY = 60
NOTICE_LINES, HELD_LINES, QUESTION_LINES = 2, 3, 8
NOTICE_AT_LEAST = 8
TAB_ROOM = 32
START_TIMEOUT = 200
WORKER_PROMPT = (
    "Your first step: claim tracker record {record} for this session. If the claim succeeds, run: "
    "{program} state set --state working --item {record}. If the claim is refused, take no other record: run "
    "{program} state set --state needs-you --item {record} --waiting 'claim of {record} refused: REASON' "
    "with the refusal as REASON, and wait for an order."
)
OVERSEER_PROMPT = "Your first step: run steer-it state set --state working --item {record}."
PART_OF_A_KEY = re.compile(rb"\x1b[\[O]?[0-9;?<]*\Z")
REST_OF_A_KEY = 0.05
REST_OF_A_CLICK = 1.0
BOARD_STEP = 3
LOOK = "l"
STOP_KEYS = ("x", cockpit.PRESSED["Del"])
STOP_QUESTION_FOR = 30.0
SEEN_FOR = 0.4
OPEN_FOR = 1.5
NEXT_DIGIT = 1.0
DIGITS = tuple("0123456789")
NEEDS_NUMBER = frozenset("\r\n\t lxyr")
LISTS_OTHERS = frozenset("deh")
SWALLOW_FOR = 2.0
ASK = "? y/n"
AGAIN = "press y again to stop"
STARTS_NOW = "a session starts now, so nothing changed; press the key again in a moment"
ANSWERS = ("y", "n")
JOBS = {"Overseer": "the session that guards the workers", "Orchestrator": "the session that directs the projects"}
PASTE_ON, PASTE_OFF = "\x1b[?2004h", "\x1b[?2004l"
FOCUS_ON, FOCUS_OFF = "\x1b[?1004h", "\x1b[?1004l"
LEFT, CAME = "\x1b[O", "\x1b[I"
PASTE_MOST = 65536
PASTE_START, PASTE_FINISH = b"\x1b[200~", b"\x1b[201~"
REST_OF_A_PASTE = 0.5
GOALS_NOT_READ = "reading the goals of today"
TRACKER_NOT_READ = "The tracker could not be read, so the tasks are not known."
TOLD_FOR = 8.0
BOARD_KEYS = [("↑↓", "goal"), ("Enter", "open")]
BOARD_KEYS_LAST = [("←→", "project"), ("PgDn", "read on"), ("s", "new session")]
OPENED_KEYS = [("↑↓", "one line"), ("PgDn", "page down")]
OPENED_KEYS_LAST = [("PgUp", "page up"), ("←→", "another project"), ("s", "new session")]
KEY_GAP = 5
STOP_BAR = [("y", "yes, stop it"), ("n", "no, let it run")]
TYPING_BAR = [("F12", "back to the lanes"), ("F6", "next waiting")]
ESCAPE = "\x1b"
INPUT_MODES_OFF = "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[<u"
ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l"
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"
DOCK_KEY = "\t"
CLOSE_KEYS = (ESCAPE, "\x1b[24~")
LEAVE = mouse.OFF + PASTE_OFF + FOCUS_OFF + "\x1b[?7h\x1b[?25h\x1b[?1049l"


def run(told: str = "", hosting: engine.Engine | None = None, seen: tuple[int, ...] | None = None, carried: cockpit_load.Carried | None = None, load: Callable[[cockpit_load.Carried], str] | None = None) -> int:
    version.running()
    seen = last_workspace.mark() if seen is None else seen
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("steer: steer watch needs a terminal. Run: steer needs", file=sys.stderr)
        return 2
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    before = termios.tcgetattr(sys.stdin)
    strips = lanes.history()
    feed = live.Feed(time.time())
    feed.lanes.restore(strips, time.time())
    saves = True
    try:
        tty.setcbreak(sys.stdin)
        sys.stdout.write(ENTER)
        while (carried := _show_until_quit(before, feed, strips, told, hosting, seen, carried, load is not None)) is not None and load is not None:
            own_view = privacy.own_view()
            privacy.show_in_own_view(False)
            opening.Opener(hosting).text_gone()
            feed.lanes.save(strips, time.time())
            _draw(["\x1b[2J" + cockpit_load.LOADS], [])
            saves = False
            if not (told := load(carried)):
                sys.exit(0)
            saves = True
            privacy.show_in_own_view(own_view)
            _forget_keys()
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError, termios.error):
            sys.stdout.write(LEAVE)
            sys.stdout.flush()
            termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
        privacy.show_in_own_view(False)
        if saves:
            opening.Opener(hosting).text_gone()
            feed.lanes.save(strips, time.time())
    return 0


def closes_panel(key: str, docking: bool) -> bool:
    return docking and key in CLOSE_KEYS


def _show_until_quit(before: list, feed: live.Feed, strips: Path, told: str = "", hosting: engine.Engine | None = None, seen: tuple[int, ...] = (), carried: cockpit_load.Carried | None = None, loads: bool = False) -> cockpit_load.Carried | None:
    opener = opening.Opener(hosting)
    starter = Starter(Path.cwd(), opener)
    listener = cockpit_state.Listener()
    gate, boxes = held.Held(), question_reader.Boxes()
    try:
        return _watch(before, told, opener, starter, feed, strips, listener, partial(last_workspace.follow, seen, None), gate, boxes, carried, loads)
    finally:
        boxes.close()
        gate.stop()
        listener.close()
        opener.say("")
        opener.undock()
        starter.forget()


def _watch(before: list, told: str, opener: opening.Opener, starter: Starter, feed: live.Feed, strips: Path, listener: cockpit_state.Listener, newly_saved: Callable[[], Path | None], gate: held.Held, boxes: question_reader.Boxes, carried: cockpit_load.Carried | None = None, loads: bool = False) -> cockpit_load.Carried | None:
    claude_sessions = ClaudeSessions()
    known = Known()
    starter.told = told
    opener.come_back()
    view = cockpit.View()
    view.known = kept.titles()
    view.remember(kept.numbers(), time.monotonic())
    numbered = view.places
    coloured = view.tints = kept.tints()
    view.usage, view.changes, view.details = live.usage_shown(), live.changes_shown(), live.details_shown()
    view.board = live.board_shown()
    view.way_of = opener.way
    colour = cells.coloured()
    view.tabs = opener.hosting is not None
    view.tab_of = opener.tab_of
    view.outside = opener.outside
    asking = consent.Asking(sys.stdin.isatty() and sys.stdout.isatty())
    gate.start()
    notice, exchange, proposals, sizing = passkey_notice.Notice(), exchange_notice.Notice(), goal_propose.Notice(), room_notice.Asking(SEEN_FOR)
    box = question_popup.Asking(boxes, SEEN_FOR)
    newer, ordered = version_notice.Notice(), threading.Event()
    news = visibility.News()
    mice = mouse.Mouse()
    pasting = Pasting()
    woken, waker = os.pipe()
    os.set_blocking(woken, False)
    os.set_blocking(waker, False)
    starter.wake = listener.wake = partial(_wake, waker)
    acting = cockpit_act.Acting(listener.actions)
    listener.shut = lambda: cockpit_press.shut(opener.hosting)
    opener.by_agent = cockpit_press.started_by_an_agent(opener.hosting)
    signal.signal(signal.SIGWINCH, lambda *_: _wake(waker))
    goals = openings.Goals()
    tasks = person_page.Tasks(lambda: opener.hosting is not None and opening.of_an_agent(opener.hosting), opener.on_screen, opener.has_tab)
    above = above_page.Above(opener, tasks, _key_waits)
    presses = Presses()
    tasks.pressed_at = starter.pressed_at = sizing.pressed_at = box.pressed_at = presses.at
    reading = cockpit_load.restore(carried, view, tasks, mice) if carried else False
    sought = str(carried["chosen"]) if carried else ""
    seen_before = dict(carried["looked"]) if carried else {}
    hidden_rounds = 0
    sight = Sight(opener)
    sys.stdout.write(mice.mode() + PASTE_ON + FOCUS_ON)
    aim, digits = Aim(), Digits()
    marked: set[str] = set()
    front, fronted = "", None
    size = None
    named = ""
    asked_for = told_then = ""
    drawn: list[str] = []
    collected_at = None
    failed: list[Session] = []
    docking = opener.docked()
    fitted = None
    rest = Rest()
    beside = in_front = None
    looked_at: set[cockpit.Key] = set()
    bottom: list[cockpit.Line] = []
    while True:
        saved_at = folder_stamps(), person_box.stamp()
        if collected_at is None or time.monotonic() - collected_at >= CHECK_EVERY:
            sessions, problems = claude_sessions.read()
            others, other_problems = collect((codex, copilot))
            if view.tabs:
                if starter.workspace is None and (root := newly_saved()):
                    starter.workspace, starter.told, known = root, last_workspace.told(root), Known()
                opener.refresh()
                if back := opener.came_back():
                    starter.told = "\n".join(line for line in (starter.told, back) if line)
                others = opener.link_codex(others)
                failed = opener.failed_starts(sessions + others)
                others = opener.with_waits(others)
            keys = cockpit.identities(sessions + others)
            shows = opener.shows_text()
            if privacy.own_view() and not shows:
                starter.hide()
                feed.lanes.hide_names()
            privacy.show_in_own_view(shows)
            listed, notes = privacy.hide(sessions + others)
            is_hidden = not opener.cockpit_shown()
            acting.away(docking or is_hidden)
            if is_hidden:
                tasks.covered()
            seen_last = opener.seen_last([row.session for row in view.rows] if is_hidden else [])
            in_front = next((row.key for row in view.rows if row.session is seen_last), None)
            collected_at = time.monotonic()
        new_size = os.get_terminal_size()
        if new_size != size:
            size = new_size
            drawn = []
            acting.resized()
        columns, rows = size.columns or 80, size.lines or 24
        view.roomy = spotlight.fits(columns, rows)
        notice.refresh(CHECK_EVERY)
        exchange.refresh(CHECK_EVERY)
        proposals.refresh(CHECK_EVERY, starter.workspace, known.standing.result.history)
        newer.refresh()
        starter.hear(news)
        noticed, confirmable, held_back, holding, proposed = _notices(notice, exchange, proposals, columns) if rows >= NOTICE_AT_LEAST else ("", [], "", [], None)
        if noticed and starter.told == passkey_notice.CONFIRMED:
            starter.told = ""
        confirms = [(passkey_notice.KEY, passkey_notice.LABEL)] if confirmable else [(exchange_notice.KEY, exchange_notice.LABEL)] if holding else [(goal_propose.KEY, goal_propose.LABEL)] if proposed else []
        installed = newer.shown(loads) if rows >= NOTICE_AT_LEAST else ""
        if installed and loads and not (goals.open or tasks.open):
            confirms = [*confirms, (version_notice.KEY, version_notice.LABEL)]
        calls = gate.calls()
        view.unheard = gate.silent()
        if asked_for and told_then in (starter.told, starter.noted) and not any(call["id"] == asked_for for held_calls in calls.values() for call in held_calls):
            starter.told = starter.noted = asked_for = ""
            starter.popup = ()
        shown = held.joined(listed, calls)
        starter.tidy(shown)
        opener.know(shown)
        opener.at_work(held.joined(sessions + others, calls))
        starter.poll()
        note_room = scene.note_room(view, columns, rows)
        acting.look()
        if not acting.text(note_room):
            starter.fade(note_room, time.monotonic(), tasks.open or above.on)
        starter.take_acted()
        if (existing := starter.take_showing()) is not None:
            starter.take(_open(opener, existing, before, mice.mode()))
            size, drawn = None, []
            continue
        found = known.read(shown, goals.asks_again())
        listing = [*shown, *failed]
        if view.tabs:
            opener.mark(cockpit.calls_from_its_tab(listing, lambda one: known.about(one, found)))
        view.failed = unchecked([*problems, *other_problems])
        everything = sorted([*problems, *other_problems, *notes, *found.missed], key=lambda told: told.endswith("does not exist."))
        loud = [told for told in everything if told not in notes and not told.endswith("does not exist.")]
        open_prompts = asked.open_ids() if any(one.asked for one in shown) else {}
        history = {prompt["id"]: prompt for prompt in prompts.read()} if open_prompts else {}
        opener.refresh()
        for one in opener.detached(shown, collected_at):
            if (one.name or one.id) not in starter.stopped:
                starter.told = f"{visible(one.name or one.id or 'a session')} still runs in the background; x stops it"
        if sought and (known_again := cockpit_load.find(sought, keys)):
            view.wanted, sought = known_again, ""
        if seen_before:
            view.looked |= cockpit_load.seen_again(seen_before, zip(keys, listing), lambda one: known.about(one, found))
        looks_at = _in_view(is_hidden, beside if docking else view.chosen if reading else None, in_front)
        if looks_at != looked_at:
            for viewed in looked_at | looks_at:
                view.look(viewed)
            looked_at = looks_at
        fill(
            view,
            known,
            found,
            listing,
            keys + cockpit.identities(listing[len(listed) :]),
            starter.workspace,
            lambda one: one.tab_name if view.tabs and one.tool == "codex" and not one.folder and engine.WINDOW_ID.fullmatch(one.tab) else needs.project_of(one, found),
            lambda one: calls.get(one.id or "", []) + [history[prompt_id] for prompt_id in open_prompts.get(one.id or "", []) if prompt_id in history],
        )
        boxes.look()
        box.on_the_page(view)
        box.look(view)
        if not view.unread and (titled := {row.key: title for row in view.rows if (title := team.task(view, row)[1]) and not team.MANY.fullmatch(title)}) != view.known:
            view.known = titled
            kept.keep_titles(titled)
        if view.places != numbered:
            numbered = view.places
            kept.keep_numbers(numbered)
        if view.tints != coloured:
            coloured = view.tints
            kept.keep_tints(coloured)
        _first_look(starter, opener, view.selected() if reading else None)
        tasks.refresh()
        view.for_you, view.questions, view.tasks = len(tasks.asked), sum(task.asks for task in tasks.asked), tasks.given(view)
        if not carried and above.look(view, columns):
            docking, fitted, drawn = opener.docked(), None, []
        if docking and not above.on:
            chosen_row = view.selected()
            if rest.settled(chosen_row.session.id or chosen_row.session.tab or chosen_row.session.name if chosen_row else "", time.monotonic()):
                opener.follow(chosen_row.session if chosen_row else None)
                docking = opener.docked()
                beside = chosen_row.key if chosen_row else None
        beside = beside if docking else None
        feed.update(view.rows, time.time(), view.hidden)
        view.ended_lanes = feed.lanes.ended(time.time())
        feed.lanes.keep(strips, time.time())
        feed.refresh(time.time())
        chosen_row = view.selected()
        reading = reading and chosen_row is not None and not docking
        share_of = partial(_share_of, view, feed, columns)
        if not docking:
            opener.share, opener.tall, fitted = share_of(rows), rows, None
        elif not above.on and size != fitted:
            opener.fit(share_of)
            fitted = size
        typing = docking and opener.typing()
        asks = "" if docking or starter.popup or tasks.open or box.on else question(asking, view.call(), starter)
        if sizing.text and (asks or docking or goals.open or tasks.open or starter.popup or starter.mode or view.call()):
            sizing.close()
            starter.closed(room_notice.NOTHING)
        gives = sizing.text
        if box.on and (docking or goals.open or tasks.open or starter.popup or starter.mode or gives):
            box.close()
        over = _popup(starter, sizing, view, columns, rows)
        if over is None and box.on:
            over, whole = _asked(box, columns, rows)
            if over is None:
                box.close()
                starter.told = question_popup.TOO_SMALL
        opened, bar = _opened(starter, view, chosen_row, tasks, goals, known, found, everything, columns, docking, typing, reading, opener, mice, over is not None)
        asks = asks or gives
        waits = any(row.waits for row in view.rows)
        digits.left(time.monotonic())
        bar = [one for one in bar if one[0] != consent.KEY] if asks and goals.open else bar
        view.typed, view.wrong = digits.typed, "" if acting.text(note_room) else digits.wrong
        hidden = later(asking, docking, view.call())
        if opened is not None and fronted != size:
            front = _picture(view, loud, columns, rows, [], feed, "", None).page
        fronted = size
        for_you = tasks.above_the_keys(view, time.time(), columns, rows) if opened is None else []
        written = "" if gives and over else asks
        for said in (written, later(asking, docking, view.call(), opened is None and over is None)):
            view.asks = "" if waits or gives else said or hidden
            bottom = [*_bottom([], columns, noticed)[:-1], *_bottom([], columns, held_back, said if waits or gives else "", HELD_LINES)[:-1], *_bottom([], columns, installed)[:-1], *(cockpit.key_lines(confirms, columns, 1) if confirms else []), *for_you, *_bottom(bar, columns)]
            picture = partial(_picture, view, loud, columns, rows, bottom, feed, acting.text(note_room) or visible(starter.told), opened, over)
            screen = picture()
            if not written or readable(written, screen.lines):
                break
            asks, hidden = "", later(asking, docking, view.call(), opened is None and over is None)
        if gives and not asks:
            sizing.close()
            starter.told, gives = "Make the window larger to give a session room for more messages.", ""
            continue
        opener.say(signs.words(view, TAB_ROOM))
        screen = above.screen(view, time.time(), columns, rows) if above.on else screen
        lines, seen, named = screen.lines, screen.shown, view.call()
        drawn = _paint(lines, columns, rows, colour, drawn)
        front = screen.page if opened is None else front
        if not privacy.own_view():
            opener.text_gone()
        shows = cockpit_state.picture(view, _page(tasks.open, goals.open, typing, docking, reading, front), _box(starter, asks, digits.typed, box.on), mice.on, columns, rows, cockpit_turn.part(view, goals), len(tasks.asked))
        public = _picture(cockpit_press.public(view), loud, columns, rows, cockpit_press.without_tasks(bottom, for_you, len(tasks.asked)), feed, acting.text(note_room) or visible(starter.told), opened) if opener.by_agent else screen
        listener.publish(shows, sessions, cockpit_press.told(public.lines, shows) if opener.by_agent and not above.on and not box.on else None)
        acting.drawn(view, shows)
        digits.paint(view.numbers_now(), time.monotonic())
        aim.paint(target.key if (target := view.asking() or view.selected()) else None, time.monotonic())
        needs_yes = starter.needs_yes or bool(sizing.text) or box.on
        changed = needs_yes and sight.changed()
        hides = above.on or sight.away or not sight.last
        if hides or changed:
            starter.covered()
            sizing.covered()
            box.covered()
        if gives and not hides:
            sizing.drawn()
        if box.on and not hides:
            box.drawn(whole, (columns, rows))
        if not hides:
            if starter.stopping is None or any(_begins(starter, over, columns) in line.text for line in lines):
                starter.seen()
            else:
                starter.covered()
        prompts.shown_now(seen, marked)
        watching = reading and not (starter.mode or starter.popup or tasks.open or goals.open)
        wait = min(collected_at + CHECK_EVERY - time.monotonic(), digits.left(time.monotonic()))
        if carried and opener.hosting:
            hidden_rounds += 1
            wait, collected_at = min(wait, cockpit_load.LOOK_EVERY), None
            if hidden_rounds >= cockpit_load.ROUNDS:
                cockpit_load.shows(carried, opener.hosting)
                carried, seen_before = None, {}
        until = time.monotonic() + (min(wait, DOCK_REST) if docking and rest.moving else wait)
        while True:
            left = max(until - time.monotonic(), 0)
            ready = presses.wait(woken, min(left, STATES_EVERY), above.on or tasks.open or needs_yes)
            if ready or left <= STATES_EVERY or (folder_stamps(), person_box.stamp()) != saved_at or above.moved() or boxes.moved() or (needs_yes and sight.differs()):
                break
            if watching:
                drawn = _paint(picture().lines, columns, rows, colour, drawn)
        if woken in ready:
            with contextlib.suppress(BlockingIOError):
                os.read(woken, 1024)
        if sys.stdin in ready:
            pressed = _pressed(mice, pasting)
            if pressed is None:
                return None
            sought = ""
            digits.left(time.monotonic())
            sight.looked = False
            for key in pressed:
                unread, reports = sight.pressed(key, needs_yes, box.on)
                if unread:
                    starter.covered()
                    sizing.covered()
                    box.covered()
                if reports:
                    continue
                if not acting.key(key):
                    continue
                aim.pressed(key)
                view.over = _over(starter, tasks.open, goals.open, docking, reading)
                level = next(iter(view.levels()), "")
                if digits.typed and (key == ESCAPE or (key in NEEDS_NUMBER and digits.unknown())):
                    _back(view, digits)
                    continue
                digits.pressed(key)
                if mouse.is_event(key) and above.clicks_again():
                    continue
                if above.on:
                    if mouse.is_event(key):
                        kind, value = mice.act(key, lines, time.monotonic()) or ("", "")
                        if kind == "wheel":
                            above.wheel(int(value))
                        elif kind == "key" and value in person_page.CHOICES:
                            above.answer(int(value), view)
                        continue
                    if key == cockpit.FOR_YOU and starter.mode:
                        above.stay()
                        break
                    if key == cockpit.FOR_YOU:
                        asked_now = above.to_the_page()
                        if starter.popup:
                            _box_closed(starter, opener, key)
                        goals.open = docking = False
                        tasks.turn(view, asked_now)
                        size, collected_at = None, None
                        break
                    if key == CLOSE_KEYS[1]:
                        above.leave()
                        docking = False
                        size, collected_at = None, None
                        break
                    if key != cockpit.NEXT_WAIT:
                        above.press(key, view)
                        continue
                    above.back()
                if box.on:
                    if mouse.is_event(key):
                        kind, value = mice.act(key, lines, time.monotonic()) or ("", "")
                        key = cockpit.PRESSED.get(str(value), str(value)) if kind == "key" else ""
                    asker = box.row
                    if key == question_popup.OPEN and box.opens and asker is not None:
                        box.close()
                        above.opens(asker.key, view.details and not view.changes)
                        starter.take(_open(opener, asker.session, before, mice.mode()))
                        _draw(drawn, [])
                        size = None
                    elif key in question_popup.TASKS and tasks.asked:
                        box.close()
                        tasks.turn(view, None)
                    else:
                        stood = box.state
                        starter.told = box.press(key) or starter.told
                        if box.on and box.state == stood:
                            continue
                    collected_at = None
                    break
                if key == cockpit.NEXT_WAIT:
                    in_tab, in_front = opener.in_front([row.session for row in view.rows])
                    if in_tab or not (starter.mode or starter.popup):
                        seen_now = next((row.key for row in view.rows if row.session is in_front), None) if in_tab else view.chosen
                        if waiting := view.wait_besides(seen_now):
                            view.choose(waiting.number)
                            tasks.leave()
                            starter.told, goals.open = opener.turn_to(waiting.session), False
                            docking = opener.docked()
                            size, collected_at = None, None
                            break
                        continue
                if starter.popup[:1] == (openings.HELP,) and not mouse.is_event(key):
                    starter.popup = ()
                    if tasks.open or key in (ESCAPE, team.ALL_KEYS, " ", *"\r\n"):
                        continue
                if starter.popup:
                    if (not mouse.is_event(key) or mice.act(key, lines, time.monotonic())) and _box_closed(starter, opener, key):
                        starter.told, collected_at = consent.off(), None
                        break
                    if key != cockpit.FOR_YOU and (not docking or key != CLOSE_KEYS[1]):
                        continue
                if clicked := mouse.is_event(key):
                    kind, value = mice.act(key, lines, time.monotonic()) or ("", "")
                    if not kind or starter.mode:
                        continue
                    if kind in ("row", "open"):
                        if not view.choose(int(value)):
                            continue
                        if kind == "row" or tasks.open:
                            starter.press("", shown)
                            continue
                    elif kind == "wheel" and tasks.open:
                        tasks.wheel(int(value))
                        continue
                    elif kind == "wheel" and goals.open:
                        goals.move(BOARD_STEP * int(value))
                        continue
                    elif kind == "wheel" and scene.fits(columns, rows):
                        view.scroll.wheel(int(value))
                        continue
                    key = mouse.arrow(int(value)) if kind == "wheel" else "\r" if kind == "open" else str(value)
                if tasks.open:
                    if tasks.press(key, clicked):
                        if told := _to_its_tab(tasks, view, opener, before, mice.mode()):
                            starter.take(told)
                            _draw(drawn, [])
                            size, collected_at = None, None
                        continue
                    if key == DOCK_KEY:
                        if not _to_the_asker(tasks, view):
                            continue
                        goals.open = False
                    elif key not in (mouse.KEY, team.ALL_KEYS, "q"):
                        continue
                if starter.swallows(key):
                    continue
                if sizing.text:
                    starter.told, collected_at = sizing.press(key), None
                    break
                if asks and not starter.mode and not view.call() and (answered := asking.press(key)) is not None:
                    starter.told, collected_at = answered, None
                    break
                if starter.press(key, shown, _near(view)):
                    if (existing := starter.take_showing()) is not None:
                        starter.take(_open(opener, existing, before, mice.mode()))
                        _draw(drawn, [])
                        size, collected_at = None, None
                    if starter.take_acted():
                        break
                    continue
                if not goals.open and key in STOP_KEYS:
                    if chosen := view.selected():
                        starter.ask_stop(chosen.session)
                    continue
                if not goals.open and key == room_notice.KEY:
                    if chosen := view.selected():
                        starter.told = sizing.open(chosen.session.name or "")
                        break
                    continue
                if key in (consent.KEY, consent.NO) and hidden and not asks and not goals.open:
                    starter.told = "" if readable(hidden, lines) else hidden
                    continue
                if key == mouse.KEY:
                    starter.told = mice.switch()
                    sys.stdout.write(mice.mode())
                    continue
                if key == "q":
                    return None
                if key == consent.KEY and (asks or not goals.open):
                    starter.told, collected_at = asking.yes() if asks else consent.toggle(), None
                    break
                if key == team.ALL_KEYS and not goals.open:
                    starter.popup = (openings.HELP,)
                    break
                if key == passkey_notice.KEY and confirmable:
                    starter.told = notice.confirm(confirmable)
                    break
                if key == exchange_notice.KEY and holding:
                    starter.told = exchange.confirm(holding)
                    break
                if key == goal_propose.KEY and proposed:
                    starter.answer(proposed, proposals, goals, known.standing.result.history, {one.id: one.name for one in listed if one.id and one.name})
                    break
                if key == version_notice.KEY and installed and loads and not goals.open:
                    if starter.starts:
                        starter.told = STARTS_NOW
                        break
                    return cockpit_load.carry(view, tasks, reading, mice)
                if key in (person_page.KEY, cockpit.FOR_YOU):
                    if docking:
                        opener.undock()
                        size, collected_at = None, None
                    answered, boxed = above.to_the_page(), front_task.meant(view)
                    asked_now = (answered or boxed) if key == cockpit.FOR_YOU else (boxed or answered)
                    asker = None if asked_now else front_task.boxed(view) or (view.asking() if not tasks.asked and question_popup.asks_there(view.asking()) else None)
                    goals.open = docking = False
                    if asker is not None:
                        starter.told = ""
                        box.open(asker, view.way_of(asker.session) is not None)
                        break
                    tasks.turn(view, asked_now)
                    break
                if key == ESCAPE and level == "goals" and goals.leave():
                    continue
                if key == "b" or (key == ESCAPE and level == "goals"):
                    current = view.selected()
                    goals.turn(current.project if current else "")
                    continue
                if goals.open and key in goal_form.KEYS:
                    starter.edit(key, goals)
                    continue
                if goals.open and goals.press(key):
                    continue
                if key == ESCAPE and level == "screen":
                    reading = False
                    continue
                if key == " " and view.big and not goals.open and not reading:
                    view.board = not view.board
                    live.keep(board=view.board)
                    continue
                if key in (" ", LOOK) and not goals.open:
                    current = view.asking() or view.selected()
                    aimed = aim.target(time.monotonic(), current.key if current else None)
                    target = next((row for row in view.rows if row.key == aimed), None)
                    if target is None:
                        continue
                    closes = reading and target.key == view.chosen
                    view.choose(target.number)
                    if closes and view.pictured():
                        reading = False
                        continue
                    if refused := opener.attend(target.session):
                        starter.told = refused
                        continue
                    if view.pictured():
                        reading = True
                        continue
                    key = "\r"
                if not goals.open and _opens(key, view):
                    if chosen := view.selected():
                        above.opens(chosen.key, view.details and not view.changes)
                        starter.take(_open(opener, chosen.session, before, mice.mode()))
                        _draw(drawn, [])
                        size, collected_at = None, None
                        break
                elif closes_panel(key, docking):
                    opener.undock()
                    docking = False
                    starter.told = ""
                    size, collected_at = None, None
                    break
                elif not goals.open and key == DOCK_KEY and view.tabs:
                    if chosen := view.selected():
                        starter.told = opener.attend(chosen.session) or opener.dock(chosen.session)
                        reading = False
                        _forget_keys()
                        docking = opener.docked()
                        size, collected_at = None, None
                        break
                elif not goals.open and key == "y":
                    if named and named == view.call():
                        starter.told = told_then = held.open_page(named)
                        asked_for = named
                        break
                elif not goals.open and key == cockpit.ORCHESTRATOR_KEY and view.leads("orchestrator") is None:
                    starter.open_role("orchestrator")
                    break
                elif not goals.open and key in DIGITS:
                    digits.back = digits.back if digits.typed else view.chosen
                    if aimed := digits.key(key, time.monotonic()):
                        view.choose(next((row.number for row in view.rows if row.key == aimed), 0))
                    elif digits.wrong:
                        _back(view, digits)
                elif not goals.open:
                    was_away = view.away
                    view.press(key, time.time())
                    if view.said:
                        starter.told = view.said
                    _keep(key, view, was_away)
        in_a_box = tasks.open or goals.open and not acting.own_goals or _box(starter, asks, digits.typed, box.on) is not None
        pressing = cockpit_press.Page(view, goals, opener, _page(tasks.open, goals.open, typing, docking, reading, front), "docked" if above.on else "room" if sizing.text else _box(starter, asks, digits.typed, box.on), reading)
        turns = partial(cockpit_turn.plan, view=view, goals=goals, columns=columns, rows=rows, newer=cockpit_turn.Newer(loads, bool(starter.starts), newer.sure, newer.new, ordered.set))
        acting.take(view, lambda: Place(in_a_box, docking, note_room < cockpit_act.LEAST_ROOM, opener.keyboard_here(), opener.tab_rests(), reading), partial(cockpit_press.plan, page=pressing, others=turns))
        reading = pressing.reading
        if ordered.is_set():
            return cockpit_load.carry(view, tasks, reading, mice, acting.leaves())


class Aim:
    def __init__(self) -> None:
        self.shown: cockpit.Key | None = None
        self.before: cockpit.Key | None = None
        self.since = 0.0
        self.own = True

    def pressed(self, key: str) -> None:
        if key not in (" ", LOOK):
            self.own, self.before = True, None

    def paint(self, target: cockpit.Key | None, now: float) -> None:
        if target != self.shown:
            self.before = None if self.own else self.shown
            self.shown, self.since = target, now
        self.own = False

    def target(self, now: float, current: cockpit.Key | None) -> cockpit.Key | None:
        if self.own:
            return current
        return self.before if self.before is not None and now - self.since < SEEN_FOR else self.shown


class Sight:
    def __init__(self, opener: opening.Opener) -> None:
        self.opener = opener
        self.away = self.looked = self.missed = False
        self.last = opener.sight()

    def differs(self) -> bool:
        self.missed = self.missed or self.opener.sight() != self.last
        return self.missed

    def changed(self) -> bool:
        before, self.last = self.last, self.opener.sight()
        missed, self.missed = self.missed, False
        return missed or self.last != before

    def pressed(self, key: str, needs_yes: bool, each: bool = False) -> tuple[bool, bool]:
        reports = key in (LEFT, CAME)
        looks = needs_yes and (each or key in ANSWERS) and not self.looked
        self.looked = self.looked or looks
        unread = reports or self.away or (looks and self.differs())
        self.away = key == LEFT
        return unread, reports


class Digits:
    def __init__(self) -> None:
        self.shown: dict[int, cockpit.Key] = {}
        self.before: dict[int, cockpit.Key] | None = None
        self.since = 0.0
        self.own = True
        self.typed = self.wrong = ""
        self.typed_at = 0.0
        self.back: cockpit.Key | None = None

    def left(self, now: float) -> float:
        if self.typed and now - self.typed_at > OPEN_FOR:
            self.typed = ""
        return max(self.typed_at + OPEN_FOR - now, 0) + 0.01 if self.typed else CHECK_EVERY

    def pressed(self, key: str) -> None:
        if key not in DIGITS:
            self.own, self.typed, self.wrong = self.own or key in LISTS_OTHERS, "", ""

    def paint(self, numbers: dict[int, cockpit.Key], now: float) -> None:
        if numbers != self.shown:
            if not self._held(now):
                self.before = None if self.own else self.shown
            self.shown, self.since = numbers, now
        self.own = False

    def _held(self, now: float) -> bool:
        return self.before is not None and now - self.since < SEEN_FOR

    def key(self, digit: str, now: float) -> cockpit.Key | None:
        self.left(now)
        self.typed_at = now
        numbers = {**self.shown, **self.before} if self.before is not None and self._held(now) else self.shown
        typed = self.typed + digit
        known = any(str(number).startswith(typed) for number in numbers)
        self.typed, self.wrong = (typed, "") if known else ("", typed)
        return numbers.get(int(typed)) if known else None

    def unknown(self) -> bool:
        if self.typed and int(self.typed) not in self.shown:
            self.typed, self.wrong = "", self.typed
            return True
        return False


class Rest:
    def __init__(self, after: float = DOCK_REST) -> None:
        self.after = after
        self.mark: str | None = None
        self.since = 0.0
        self.moving = False

    def settled(self, mark: str, now: float) -> bool:
        if mark != self.mark:
            self.mark, self.since = mark, now
        self.moving = now - self.since < self.after
        return not self.moving


def _back(view: cockpit.View, digits: Digits) -> None:
    view.choose(next((row.number for row in view.rows if row.key == digits.back), 0))
    digits.typed = ""


def _open(opener: opening.Opener, session: Session, before: list, mode: str) -> str | opening.NoWay:
    if (way := opener.way(session)) and not way.hosted:
        _until_released(session.name, engine.RELEASED_AFTER if session.group in (Group.WAITING, Group.UNKNOWN) else SOON_RELEASED)
    said = opener.open(session, lambda command: _aside(command, before, mode))
    _forget_keys()
    return said


def _until_released(name: str, quiet: float) -> None:
    columns, rows = shutil.get_terminal_size()
    sys.stdout.write(f"\x1b[{rows};1H\x1b[2K" + cells.crop(f" opens {engine.printable(name) or 'the session'} when you release the key", columns - 1, False))
    sys.stdout.flush()
    while select.select([sys.stdin], [], [], quiet)[0]:
        if not os.read(sys.stdin.fileno(), 1024):
            return


def _forget_keys() -> None:
    with contextlib.suppress(termios.error):
        termios.tcflush(sys.stdin, termios.TCIFLUSH)


def _aside(command: tuple[str, ...], before: list, mode: str = "") -> int:
    sys.stdout.write(LEAVE)
    sys.stdout.write("steer: press Ctrl+Z to come back to the cockpit\r\n")
    sys.stdout.flush()
    termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
    try:
        return opening.wait_for(command)
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
        tty.setcbreak(sys.stdin)
        sys.stdout.write(INPUT_MODES_OFF + ENTER + mode + PASTE_ON + FOCUS_ON)
        sys.stdout.flush()


def _wake(waker: int) -> None:
    with contextlib.suppress(OSError):
        os.write(waker, b"x")


def _key_waits() -> bool:
    return bool(select.select([sys.stdin], [], [], 0)[0])


class Presses:
    def __init__(self) -> None:
        self.nothing_at = time.monotonic()

    def at(self) -> float:
        return self.nothing_at

    def wait(self, woken: int, most: float, close: bool) -> list[object]:
        until = time.monotonic() + most
        while True:
            now = time.monotonic()
            if not _key_waits():
                self.nothing_at = now
            left = max(until - now, 0)
            ready = select.select([sys.stdin, woken], [], [], min(left, CLOSE_LOOK) if close else left)[0]
            if ready or left <= CLOSE_LOOK or not close:
                return ready


def _pressed(mice: mouse.Mouse, pasting: Pasting) -> list[str] | None:
    read = os.read(sys.stdin.fileno(), 1024)
    if not read:
        return None
    while _unfinished(read) and select.select([sys.stdin], [], [], _rest(read))[0]:
        more = os.read(sys.stdin.fileno(), 1024)
        if not more:
            break
        read += more
    return pasting.grouped(cockpit.tokens(mice.clean(read, True).decode(errors="replace")))


def _unfinished(read: bytes) -> bool:
    return bool(PART_OF_A_KEY.search(read)) or (read.rfind(PASTE_START) > read.rfind(PASTE_FINISH) and len(read) < PASTE_MOST)


def _rest(read: bytes) -> float:
    if read.rfind(PASTE_START) > read.rfind(PASTE_FINISH):
        return REST_OF_A_PASTE
    return REST_OF_A_CLICK if mouse.WAIT.search(read) else REST_OF_A_KEY


class Pasting:
    def __init__(self) -> None:
        self.open = False

    def grouped(self, tokens: list[str]) -> list[str]:
        keys: list[str] = []
        text: list[str] = []
        ended = False
        for token in tokens:
            if token == start_panel.PASTED:
                self.open, text = True, []
            elif token in (LEFT, CAME):
                keys.append(token)
            elif self.open and token == start_panel.PASTE_END:
                keys.append(start_panel.PASTED + start_panel.pasted_lines("".join(text)))
                self.open, ended = False, True
            elif self.open:
                text.append(token)
            elif token != start_panel.PASTE_END and not ended:
                keys.append(token)
        if self.open:
            keys.append(start_panel.PASTED + start_panel.pasted_lines("".join(text)))
        return keys


def _notices(
    notice: passkey_notice.Notice, exchange: exchange_notice.Notice, proposals: goal_propose.Notice, columns: int
) -> tuple[str, list[passkey_notice.Change], str, list[exchange_notice.Held | room_notice.Ended], goal_propose.Proposal | None]:
    noticed, confirmable = notice.shown(partial(_fits, columns))
    held_back, holding = (exchange.running(), []) if confirmable else exchange.shown(partial(_fits, columns, most=HELD_LINES))
    asks, proposed = ("", None) if confirmable or holding else proposals.shown(lambda text: _fits(columns, f"{held_back}. {text}" if held_back else text, HELD_LINES if held_back else NOTICE_LINES))
    return noticed, confirmable, ". ".join(filter(None, (held_back, asks))), holding, proposed


def _goal_bar(way_out: str, entered: bool, offered: cockpit.Bar, asked: tuple[str, str], columns: int) -> cockpit.Bar:
    first, last = (OPENED_KEYS, OPENED_KEYS_LAST) if entered else (BOARD_KEYS, BOARD_KEYS_LAST)
    needed = [("Esc", way_out), *offered]
    if (is_open := asked[1] != cockpit.QUESTIONS) and _wide([*needed, asked]) > columns:
        asked = (asked[0], asked[1].removeprefix("answer ").removesuffix(" for you"))
    named, moves = [key for key, _ in needed], [key for key, _ in reversed(first)]
    ranks = (*named, *([asked[0]] if is_open else []), *moves)
    return cockpit.kept_keys([needed[0], *first, *offered, asked, *last], columns, KEY_GAP, ranks)


def _wide(keys: cockpit.Bar) -> int:
    return sum(cells.width_of(key) + cells.width_of(word) + KEY_GAP for key, word in keys)


def _fits(columns: int, text: str, most: int = NOTICE_LINES) -> bool:
    return len(cockpit.told_lines(text, columns, most + 1)) <= most


class Question(Protocol):
    def open(self) -> bool: ...
    def line(self) -> str: ...
    def press(self, pressed: str) -> str | None: ...
    def yes(self) -> str: ...


def later(asking: Question, docking: bool, call: str = "", small: bool = False) -> str:
    way = "  [F12] list" if docking else " Answer the call that waits first." if call else " Make the window larger to read it." if small else "  [Esc] close this first"
    return f"STEER-IT has a question for you.{way}" if asking.line() else ""


def readable(text: str, lines: list[cockpit.Line]) -> bool:
    painted = iter(" ".join(line.text for line in lines).split())
    return all(word in painted for word in text.split())


def question(asking: Question, call: str, starter: Starter) -> str:
    return "" if call or starter.mode else asking.line()


def _in_view(hidden: bool, here: cockpit.Key | None, in_front: cockpit.Key | None) -> set[cockpit.Key]:
    return {one for one in (None if hidden else here, in_front) if one is not None}


def _first_look(starter: Starter, opener: opening.Opener, chosen: cockpit.Row | None) -> None:
    note = opener.tab_screen.note()
    if note and chosen and not starter.mode and not starter.popup and opener.outside(chosen.session):
        starter.popup = (tab_screen.TITLE, note, "")
    opener.tab_screen.paused = bool(note) or starter.popup[:1] == (tab_screen.TITLE,)


def _box_closed(starter: Starter, opener: opening.Opener, key: str) -> bool:
    first_look = starter.popup[0] == tab_screen.TITLE
    starter.popup, starter.noted = (), ""
    if first_look:
        opener.tab_screen.closed()
    return first_look and key == consent.KEY


def _page(tasks: bool, goals: bool, typing: bool, docking: bool, reading: bool, front: str) -> str:
    return "tasks" if tasks else "goals" if goals else "docked" if typing else "beside" if docking else "screen" if reading else front


def _over(starter: Starter, tasks: bool, goals: bool, docking: bool, reading: bool) -> tuple[str, ...]:
    return tuple(name for name, shows in (("keys", starter.popup[:1] == (openings.HELP,)), ("tasks", tasks), ("goals", goals), ("docked", docking), ("screen", reading)) if shows)


def _keep(key: str, view: cockpit.View, was_away: bool) -> None:
    if key == "u":
        live.keep(usage=view.usage)
    elif key == "t":
        live.keep(changes=view.changes)
    elif key == "d":
        live.keep(details=view.details)
    elif key == ESCAPE and was_away:
        live.keep(changes=view.changes, details=view.details, board=view.board if view.roomy and view.rows else None)


def _box(starter: Starter, asks: str, typed: str, asked_there: bool = False) -> str | None:
    if starter.mode or starter.popup:
        return starter.mode or ("keys" if starter.popup[:1] == (openings.HELP,) else "note")
    if asked_there:
        return question_popup.PAGE
    return "question" if asks else "number" if typed else None


def _bottom(keys: cockpit.Bar, columns: int, notice: str = "", question: str = "", least: int = NOTICE_LINES) -> list[cockpit.Line]:
    warned = [replace(line, style=style) for text, style, most in ((notice, f"1;{cockpit.ASKED}", least), (question, cockpit.BOLD, QUESTION_LINES)) if text for line in cockpit.told_lines(text, columns, most)]
    return [*warned, *cockpit.key_lines(keys, columns, 1)]


def _picture(view: cockpit.View, notes: list[str], columns: int, rows: int, bottom: list[cockpit.Line], feed: live.Feed, told: str, opened: scene.Opened | None, over: scene.Opened | None = None) -> cockpit.Screen:
    return scene.draw(view, notes, time.time(), columns, rows, bottom, feed, told, opened, over)


def _popup(starter: Starter, sizing: room_notice.Asking | None, view: cockpit.View, columns: int, rows: int) -> scene.Opened | None:
    if starter.panel is not None or starter.form is not None:
        return None
    if starter.stopping is not None:
        asked = _stop(starter, view, columns)
    elif starter.popup and starter.popup[:1] != (openings.HELP,):
        asked = openings.note(starter.popup[0], starter.popup[1:], columns)
    elif sizing is not None and sizing.text:
        asked = openings.room(sizing.name, sizing.asked, sizing.keys)
    else:
        return None
    return asked if scene.pops(asked, columns, rows, _begins(starter, asked, columns)) else None


def _asked(box: question_popup.Asking, columns: int, rows: int) -> tuple[scene.Opened | None, bool]:
    for shown, whole in ((box.shown(), True), (box.small(), False)):
        if scene.pops(asked := openings.asks(box.name, shown), columns, rows):
            return asked, whole
    return None, False


def _begins(starter: Starter, over: scene.Opened | None, columns: int) -> str:
    return (starter.asked(columns - 4) if over is None else starter.sentence())[:12]


def _stop(starter: Starter, view: cockpit.View, columns: int) -> scene.Opened:
    stopping = starter.stopping
    row = next((one for one in view.rows if stopping is not None and (one.session is stopping or starter._same(stopping, one.session))), None)
    return openings.stop(row, starter.asked(columns - 4), starter.sentence(), STOP_BAR, starter._name(stopping) if stopping else "")


def _opened(
    starter: Starter,
    view: cockpit.View,
    row: cockpit.Row | None,
    tasks: person_page.Tasks,
    goals: openings.Goals,
    known: Known,
    found: needs.Context,
    notes: list[str],
    columns: int,
    docking: bool,
    typing: bool,
    reading: bool,
    opener: opening.Opener,
    mice: mouse.Mouse,
    popped: bool = False,
) -> tuple[scene.Opened | None, cockpit.Bar]:
    view.over = _over(starter, tasks.open, goals.open, docking, reading)
    tasks.behind = popped and tasks.open
    if (panel := starter.panel) is not None:
        return scene.Opened("New session", "", "[Esc] close, nothing starts", starter.fill, panel.wants()), panel.keys(starter.taken())
    if (form := starter.form) is not None:
        form.sees(known.standing.result.history)
        return form.opened(), form.bar()
    if starter.stopping is not None and not popped:
        return _stop(starter, view, columns), STOP_BAR
    if starter.popup[:1] == (openings.HELP,):
        return openings.keys(view, "turn off" if consent.read_sessions() else "turn on", "let the mouse mark text" if mice.on else "use the mouse here", notes, columns), [("Esc", team.back(view)), *team.keys(view)]
    if starter.popup and not popped:
        return openings.note(starter.popup[0], starter.popup[1:], columns), []
    if tasks.open:
        return tasks.opened(view, time.time()), tasks.bar(view)
    if goals.open:
        if not (root := starter.workspace):
            return openings.without_goals(f"The goals need a workspace, a folder that holds {resolver.FILE}. Run steer there.", team.back(view)), [("Esc", team.back(view)), cockpit.for_you(view), ("s", "new session")]
        entered = goals.entered
        return open_goals(goals, view, known, found, root), _goal_bar("list of goals" if entered else team.back(view), bool(entered), goal_form.keys(goals.chosen), cockpit.for_you(view), columns)
    if docking:
        return openings.docked(row, typing, team.back(view)), TYPING_BAR if typing else team.keys(view, True)
    if reading and row is not None:
        way = view.way_of(row.session)
        return openings.screen_of(row, bool(way and way.hosted), partial(opener.screen_of, row.session), team.back(view)), team.keys(view, True)
    return None, team.front_keys(view)


def fill(view: cockpit.View, known: "Known", found: needs.Context, sessions: list[Session], keys: list[cockpit.Key], root: Path | None, project_of: Callable[[Session], str], prompts_of: Callable[[Session], list[dict]]) -> None:
    standing = known.standing.result
    view.titles = {str(entry["id"]): str(entry.get("title") or "").removeprefix(RECORD_PREFIX).strip() for entry in known.claims.records or []}
    view.update(sessions, keys, project_of, lambda one: known.about(one, found), prompts_of, goal_page.aims(found.aims, standing.history, root.name if root else ""))
    view.no_goal = standing.words
    view.unread = known.claims.unread() or known.claims.failed()
    view.progress, view.tracked = known.progress.result, known.tracked


def open_goals(goals: openings.Goals, view: cockpit.View, known: "Known", found: needs.Context, root: Path) -> scene.Opened:
    places = needs.blocks(root, found.aims, known.claims.records or [], known.claims.silent or ())
    unread = TRACKER_NOT_READ if known.claims.silent is None else openings.READING if known.claims.records is None else ""
    standing = known.standing.result
    page = goal_page.Page(standing, goal_page.rows(standing.history, root.name, [name for name, *_ in places]), known.progress.result, found.aims, known.goals.agreed)
    return goals.opened(page, places, view, time.time(), unread)


def _paint(lines: list[cockpit.Line], columns: int, rows: int, colour: bool, drawn: list[str]) -> list[str]:
    painted = [cockpit.painted(line, columns, colour) for line in lines[:rows]]
    painted += [cockpit.painted(cockpit.Line(""), columns, colour)] * (rows - len(painted))
    _draw(painted, drawn)
    return painted


def _to_its_tab(tasks: person_page.Tasks, view: cockpit.View, opener: opening.Opener, before: list, mode: str) -> str | opening.NoWay:
    if not tasks.goes_on:
        return ""
    opener.look()
    session = tasks.goes_to(view)
    return _open(opener, session, before, mode) if session else ""


def _to_the_asker(tasks: person_page.Tasks, view: cockpit.View) -> bool:
    row = tasks.asker(tasks.task, view).row if tasks.task else None
    if row is None or not view.tabs or not view.choose(row.number):
        tasks.told = person_page.NO_TABS if row and not view.tabs else person_page.NOT_IN_LIST
        return False
    tasks.leave()
    return True


def _opens(key: str, view: cockpit.View) -> bool:
    if key != DOCK_KEY:
        return key in "\r\n"
    chosen = view.selected()
    way = view.way_of(chosen.session) if view.tabs and chosen else None
    return way is not None and bool(way.tab)


def _share_of(view: cockpit.View, feed: live.Feed, columns: int, rows: int) -> int:
    share = max(rows - 1 - scene.tight(view, feed, time.time(), columns, rows), rows // 2)
    return min(share, max(rows - 5, 3))


def _near(view: cockpit.View) -> str:
    chosen = view.selected()
    return chosen.project if chosen else ""


def _draw(lines: list[str], drawn: list[str]) -> None:
    changed = "".join(f"\x1b[{number + 1};1H{line}" for number, line in enumerate(lines) if drawn[number : number + 1] != [line])
    if changed:
        sys.stdout.write(SYNC_ON + changed + SYNC_OFF)
    sys.stdout.flush()


def unchecked(problems: list[str]) -> bool:
    return any(not told.endswith("does not exist.") and (NOT_ON_PATH not in told or told.startswith(OLD_LIST.partition("{}")[0])) for told in problems)


class ClaudeSessions:
    def __init__(self) -> None:
        self.state = None
        self.no_start = False
        self.known_from = ""
        self.gone_at: float | None = None
        self.read_at = self.latest_at = 0.0
        self.ended: dict[int, float] = {}
        self.result: tuple[list[Session], list[str]] = ([], [])

    def read(self) -> tuple[list[Session], list[str]]:
        state = (claude.state(), consent.read_sessions(), consent.read_answers())
        if self.state is None or state[1:] != self.state[1:]:
            self.known_from = ""
        if self.no_start or state != self.state or self._one_ended() or time.monotonic() - self.read_at >= CLAUDE_AT_LEAST_EVERY:
            self._collect()
            self.state = state
            self.read_at = time.monotonic()
        if time.monotonic() - self.latest_at >= LATEST_EVERY:
            sessions, problems = self.result
            self.result = claude.with_latest(sessions), problems
            self.latest_at = time.monotonic()
        return self.result

    def _one_ended(self) -> bool:
        now = time.monotonic()
        self.ended = {one.pid: self.ended.get(one.pid, now) for one in self.result[0] if one.pid and seat.gone(one.pid)}
        return any(now - at < ENDED_FOR for at in self.ended.values())

    def _collect(self) -> None:
        sessions, problems = collect((claude,), every=True)
        gone, now = any(NOT_ON_PATH in told for told in problems), time.monotonic()
        self.no_start = gone or any(COULD_NOT_START in told for told in problems)
        self.gone_at = (now if self.gone_at is None else self.gone_at) if gone else None
        if not problems:
            self.known_from = time.strftime("%H:%M:%S")
        elif self.gone_at is not None and now - self.gone_at >= OLD_LIST_FOR:
            self.known_from = ""
        if not problems or not self.known_from:
            self.result, self.latest_at = (sessions, problems), 0.0
            return
        fresh = {one.id for one in sessions}
        kept = [one for one in self.result[0] if one.id not in fresh and not half_way.is_entry(one)]
        self.result = kept + sessions, [OLD_LIST.format(self.known_from) + told for told in problems]


class Starter:
    def __init__(
        self,
        start: Path,
        opener: opening.Opener | None = None,
        which: Callable[[str], str | None] = shutil.which,
        rule: start_panel.Rule = start_panel.role_rule,
    ) -> None:
        self.workspace = needs.workspace_of(start)
        self.opener = opener
        self.which = which
        self.rule = rule
        self.showing: Session | None = None
        self.acted = False
        self.wake: Callable[[], None] = lambda: None
        self.stopping_tab: opening.CodexTab | None = None
        self.stopping_id = ""
        self.asked_at = 0.0
        self.seen_at: float | None = None
        self.pressed_at: Callable[[], float] = time.monotonic
        self.again = False
        self.closed_at = float("-inf")
        self.closed_told = ""
        self.prompts: dict[tuple[str, str], tuple[str, float]] = {}
        self.panel: start_panel.Panel | None = None
        self.form: goal_form.Form | None = None
        self.goals: openings.Goals | None = None
        self.proposals: goal_propose.Notice | None = None
        self.stopping: Session | None = None
        self.stopping_as = ""
        self.stopped: set[str] = set()
        self.sessions: list[Session] = []
        self.told_at: float | None = None
        self.hidden = 0
        self.told = ""
        self.popup: tuple[str, ...] = ()
        self.noted = ""
        self.program = ""
        self.running: threading.Thread | None = None

    @property
    def mode(self) -> str:
        if self.form is not None:
            return "goal-question" if self.form.asks else "goal"
        return "panel" if self.panel is not None else "stop" if self.stopping is not None else ""

    @property
    def needs_yes(self) -> bool:
        return self.mode in ("stop", "goal-question")

    @property
    def starts(self) -> bool:
        return bool(self.prompts) or (self.running is not None and self.running.is_alive())

    def press(self, key: str, sessions: list[Session], near: str = "") -> bool:
        self.sessions = sessions
        if self.stopping is not None:
            if key == "y" and self._too_soon():
                self.again = True
                return True
            if key == "y":
                self._answer(self.stopping)
                self._close("")
            else:
                self._close("the stop question was cancelled; nothing changed")
            return True
        if self.form is not None:
            self._fill(self.form, key)
            return True
        panel = self.panel
        if key.startswith(start_panel.PASTED):
            if panel is not None:
                panel.paste(key.removeprefix(start_panel.PASTED))
            return True
        if panel is None:
            if self.running is None or not self.running.is_alive():
                self.told = ""
            if key != "s":
                return False
            self._open(near)
            return True
        done = panel.press(key)
        if done == start_panel.CANCEL:
            self.panel = None
        elif done == start_panel.START:
            plan = panel.plan(self.taken())
            if plan.pending:
                panel.starting, self.acted = True, True
            else:
                self._decide(plan)
        return True

    def edit(self, key: str, shown: openings.Goals) -> None:
        self.told, self.seen_at = "", None
        try:
            self.form, self.goals = goal_form.opened(key, shown.found, shown.rows, shown.chosen, self.workspace), shown
        except (SourceError, OSError) as error:
            self.told = str(error)

    def answer(self, proposal: goal_propose.Proposal, waiting: goal_propose.Notice, shown: openings.Goals, history: goal_records.History | None, names: dict[str, str]) -> None:
        self.told, self.seen_at = "", None
        try:
            self.form, self.goals, self.proposals = goal_form.proposed(proposal, history, self.workspace, names), shown, waiting
        except (SourceError, OSError) as error:
            waiting.put_off(proposal)
            self.told = str(error)

    def _fill(self, form: goal_form.Form, key: str) -> None:
        if key.startswith(start_panel.PASTED):
            form.paste(key.removeprefix(start_panel.PASTED))
            return
        asked = form.asks
        done = form.press(key)
        self.seen_at = self.seen_at if asked and form.asks else None
        if done in goal_form.AGAIN and (not form.is_shown or self.seen_at is None or self.pressed_at() - self.seen_at < SEEN_FOR):
            form.said = goal_form.AGAIN[done]
        elif done == goal_form.CLOSE:
            if form.proposal and self.proposals is not None:
                self.proposals.put_off(form.proposal)
            self.form = None
        elif (done == goal_form.YES and form.store()) or (done == goal_form.NO and form.refuse()):
            self.form, self.told = None, goal_form.TOLD[form.kind] if done == goal_form.YES else goal_form.REFUSED
            self.closed_at, self.closed_told = time.monotonic(), self.told
            if self.goals is not None:
                self.goals.again = True
            if self.proposals is not None:
                self.proposals.checked_at = None

    @property
    def told(self) -> str:
        return self._told

    @told.setter
    def told(self, text: str) -> None:
        self._told, self.told_at = text, None
        if text and self.popup[:1] == ("Note",) and "://" not in self.noted:
            self.popup, self.noted = (), ""

    def take(self, result: str | opening.NoWay) -> None:
        if isinstance(result, str):
            self.told = result
            return
        session = result.session
        missing = privacy.NOT_HERE if session.tool in privacy.CODEX_OR_COPILOT_TOOLS else "?"
        facts = (f"Session  {session.name or session.id or missing}", f"Tool     {session.tool}", f"Folder   {session.place or session.folder or missing}")
        self.told, self.popup = "", ("Cannot go there", *facts, "", result.why, "")

    def hear(self, news: visibility.News) -> None:
        if not (self.told or self.mode or self.popup or (self.running is not None and self.running.is_alive())) and (text := news.take(tracker.vaults(), NEWS_EVERY)):
            self.popup = ("Your shared tasks", text, "")

    def fade(self, room: int, now: float, answers: bool = False) -> None:
        since = self.told_at
        if since is None:
            self.told_at = since = now
        if not self.told or self.mode or self.popup or (self.running is not None and self.running.is_alive()):
            return
        if len(self.told.splitlines()) > 1 or cockpit.width_of(visible(self.told)) > room:
            if answers:
                return
            self.popup, self.noted, self.told = ("Note", *self.told.splitlines(), ""), self.told, ""
        elif now - since >= TOLD_FOR and self.told_at == since:
            self.told = ""

    def hide(self) -> None:
        self.hidden += 1
        self.panel = None
        if self.form is not None:
            self.form.back()
            self.seen_at = None
        if self.stopping is not None:
            self._close("the stop question was cancelled; nothing changed")
        self.told = self.noted = ""
        self.popup = ()

    def poll(self) -> None:
        panel = self.panel
        if panel is not None and panel.starting and not (plan := panel.plan(self.taken())).pending:
            panel.starting = False
            self._decide(plan)
        if self.stopping is not None and time.monotonic() - self.asked_at >= STOP_QUESTION_FOR:
            self._close("the question expired; nothing changed")
            self.told = "the stop question expired; nothing was stopped"

    def _close(self, told: str) -> None:
        self.stopping = None
        self.stopping_tab = None
        self.again = False
        self.closed(told)

    def closed(self, told: str) -> None:
        self.closed_at = time.monotonic()
        self.closed_told = told

    def swallows(self, key: str) -> bool:
        if self.mode or key not in ANSWERS or time.monotonic() - self.closed_at >= SWALLOW_FOR:
            return False
        if self.closed_told:
            self.told = self.closed_told
        return True

    def _too_soon(self) -> bool:
        if self.opener is not None and not self.opener.cockpit_shown():
            self.covered()
            return False
        return self.seen_at is None or self.pressed_at() - self.seen_at < SEEN_FOR

    def _decide(self, plan: start_panel.Plan) -> None:
        if plan.held:
            self.panel = None
            self.showing = self._listed(plan.held[0])
            self.acted = True
        elif not plan.error:
            self.panel = None
            self._launch(plan)
            self.acted = True

    def take_acted(self) -> bool:
        acted, self.acted = self.acted, False
        return acted

    def covered(self) -> None:
        self.seen_at = None

    def seen(self) -> None:
        asks = self.stopping is not None or (self.form is not None and self.form.asks and self.form.is_shown)
        if not asks:
            self.seen_at = None
        elif self.seen_at is None:
            self.seen_at = time.monotonic()

    def _listed(self, held: Session) -> Session:
        return next((session for session in self.sessions if session.tool == held.tool and session.id and session.id == held.id), held)

    def take_showing(self) -> Session | None:
        showing, self.showing = self.showing, None
        return showing

    def ask_stop(self, session: Session) -> None:
        name = visible(session.name or session.id or "this session")
        if self.opener is not None and self.opener.failed(session):
            self.told = visible(self.opener.forget(session))
            return
        if self.running is not None and self.running.is_alive():
            self.told = "a start or stop still runs; wait for its result"
        elif session.group is Group.STOPPED:
            self.told = f"{name} has ended already"
        elif session.tool == "codex" and self.opener is not None and self.opener.hosting is not None:
            tab = self.opener.codex_tabs.get(session.tab)
            if tab is None:
                self.told = "cannot match this Codex session to one hosted tab. Exit Codex in its own window."
                return
            self.stopping_tab = tab
            self._ask(session, session.tab)
        elif not (program := installed_program()):
            self.told = "steer is not on PATH, so the cockpit cannot stop a session. Install steer-it."
        elif not (target := self._target(session)):
            self.told = self._unnamed(session, name)
        else:
            self.program = program
            self._ask(session, target)

    def _ask(self, session: Session, target: str) -> None:
        self.stopping = session
        self.stopping_as = target
        self.stopping_id = session.id
        self.asked_at = time.monotonic()
        self.seen_at = None
        self.again = False

    def _target(self, session: Session) -> str:
        if session.tool == "codex":
            return session.id if session.id and NAME.fullmatch(session.id) else ""
        if session.name_of_tab_only and not session.id:
            return ""
        twins = [one for one in self.sessions if one.tool == session.tool and one.name == session.name and one.group is not Group.STOPPED]
        if NAME.fullmatch(session.name) and len(twins) <= 1:
            return session.name
        return session.id if session.tool == "copilot" and session.id and NAME.fullmatch(session.id) else ""

    def _unnamed(self, session: Session, name: str) -> str:
        how = f"run: claude stop {session.attach_id}" if session.tool == "claude" and session.attach_id else "stop it in its window"
        if NAME.fullmatch(session.name) and not session.name_of_tab_only:
            return f"two live sessions have the name {name}; {how}"
        return f"{name} cannot be stopped by name; {how}"

    def asked(self, columns: int = 0) -> str:
        session = self.stopping
        if session is None:
            return ""
        name = self._name(session)
        lead = f"{AGAIN} the" if session.name in JOBS and self.again else "stop the" if session.name in JOBS else AGAIN if self.again else "stop"
        job = f", {JOBS[session.name]}" if session.name in JOBS and not self.again else ""
        if self.stopping_tab is not None:
            lead = "press y again to close Codex tab" if self.again else "close Codex tab"
            job = ""
        texts = [f"{lead} {name}{job}{ASK}", f"{lead} {name}{ASK}"]
        texts += [f"{lead} {cockpit.middle(name, room)}{ASK}" for room in range(cockpit.width_of(name) - 1, 0, -1)]
        return next((text for text in texts if not columns or cockpit.one_line(text, columns)), texts[-1])

    def sentence(self) -> str:
        words = self.asked().removesuffix(ASK)
        return f"{words[:1].upper()}{words[1:]}{'.' if self.again else '?'}" if words else ""

    def _answer(self, session: Session) -> None:
        name = self._name(session)
        now = next((one for one in self.sessions if self._same(session, one)), None)
        if self.seen_at is None or (self.opener is not None and not self.opener.cockpit_shown()):
            self.told = f"the stop question for {name} was not on screen yet; nothing was stopped"
        elif time.monotonic() - self.asked_at >= STOP_QUESTION_FOR:
            self.told = "the stop question expired; nothing was stopped"
        elif self.stopping_tab is not None:
            if now and self.opener and self.opener.close_codex(self.stopping_tab):
                self.stopped.add(session.name or session.id or "")
                self.told = f"closed Codex tab {name}"
                self.acted = True
            else:
                self.told = "could not verify or close the Codex tab. Check the session list."
        elif now is None or self._target(now) != self.stopping_as:
            self.told = f"{name} changed since the question; nothing was stopped"
        else:
            self._stop(now)
            self.acted = True

    def _name(self, session: Session) -> str:
        return visible(self.stopping_tab.window.name if self.stopping_tab is not None else session.name or session.id or "this session")

    def _same(self, asked: Session, one: Session) -> bool:
        if one.tool != asked.tool or one.group is Group.STOPPED:
            return False
        if self.stopping_tab is not None:
            return one.tab == asked.tab
        return one.id == self.stopping_id if self.stopping_id else not one.id and one.name == asked.name

    def _stop(self, session: Session) -> None:
        target = self.stopping_as
        self.stopped.add(session.name or session.id or "")
        argv = [self.program, "stop", target, "--tool", session.tool]
        self.told = f"stopping {visible(target)}"
        self.running = threading.Thread(target=self._start, args=(argv, None, self.workspace or Path.cwd()), daemon=True)
        self.running.start()

    def fill(self, columns: int, rows: int) -> list[cockpit.Line]:
        return self.panel.fill(columns, rows, self.taken()) if self.panel is not None else []

    def taken(self) -> set[str]:
        live = {session.name for session in self.sessions if session.name and session.group is not Group.STOPPED}
        windows = self.opener.windows.values() if self.opener is not None and self.opener.hosting is not None else []
        codex_roles = {window.name for window in windows if opening.names_codex(window) and window.name in start_panel.FIXED_NAMES.values() and not window.ended}
        return live | codex_roles | {window.key.partition(":name:")[2] for window in windows if ":name:" in window.key and not window.ended}

    def _open(self, near: str) -> None:
        if self.running is not None and self.running.is_alive():
            self.told = "a start still runs; wait for its result"
        elif self.workspace is None:
            self.told = "a session starts only in a workspace, and this folder is in none. Make one with: steer setup FOLDER"
        elif not (program := installed_program()):
            self.told = "steer is not on PATH, so the cockpit cannot start a session. Install steer-it."
        else:
            self.program = program
            windowed = (self.opener is not None and self.opener.hosting is not None) or herdr.inside()
            self.panel = start_panel.Panel(self.workspace, needs.projects_of(self.workspace), near, self.which, windowed, self.rule, self.opener is not None and self.opener.hosting is not None)
            self.panel.checks.done = self.wake
            self.panel.plan(self.taken())

    def open_role(self, kind: str) -> None:
        self._open("")
        if self.panel is not None:
            self.panel.open_role(kind)
            self.panel.plan(self.taken())

    def _launch(self, plan: start_panel.Plan) -> None:
        if plan.tool == terminal.TERMINAL:
            self._run(plan.tool, plan.name, terminal.shell(), None, plan.folder)
            return
        prompt = self._prompt_file(plan)
        given = ["--prompt", prompt] if prompt else []
        named = [plan.name] if plan.name else []
        if plan.model:
            given.extend(["--model", plan.model])
        if plan.effort:
            given.extend(["--effort", plan.effort])
        if plan.autocompact:
            given.extend(["--autocompact", plan.autocompact])
        if plan.full:
            given.append("--full-access")
        if plan.role in start_panel.FIXED_NAMES:
            given.append("--save" if plan.saves else "--unsaved")
        argv = [self.program, "start", *named, "--tool", plan.tool, "--role", plan.role, *given]
        self._run(plan.tool, plan.name or plan.folder.name, argv, prompt, plan.folder, bool(plan.name) and plan.tool != start_panel.NAMES_ITSELF)

    def _prompt_file(self, plan: start_panel.Plan) -> str | None:
        claim = (WORKER_PROMPT if plan.role == start_panel.WORKER else OVERSEER_PROMPT).format(record=plan.record, program=self.program) if plan.record else ""
        text = "\n\n".join(part for part in (claim, plan.message) if part)
        if not text:
            return None
        try:
            hidden = asked.folder()
        except KeyError, OSError:
            hidden = None
        handle, path = tempfile.mkstemp(prefix="steer-it-start-", suffix=".txt", dir=hidden)
        with os.fdopen(handle, "w", encoding="utf-8") as written:
            written.write(text + "\n")
        return path

    def tidy(self, sessions: list[Session]) -> None:
        self.sessions = sessions
        live = {(session.tool, session.name) for session in sessions if session.group is not Group.STOPPED}
        self.stopped &= {name for _, name in live} | {session.id for session in sessions if session.id and session.group is not Group.STOPPED}
        for key, (prompt, opened_at) in list(self.prompts.items()):
            if key in live or time.monotonic() - opened_at >= START_TIMEOUT:
                Path(prompt).unlink(missing_ok=True)
                del self.prompts[key]

    def forget(self) -> None:
        for prompt, _ in self.prompts.values():
            Path(prompt).unlink(missing_ok=True)
        self.prompts = {}

    def _run(self, tool: str, name: str, argv: list[str], prompt: str | None, folder: Path, keyed: bool = True) -> None:
        if self.opener is not None and self.opener.hosting is not None:
            self._host(self.opener, tool, name, argv, prompt, folder, keyed)
            return
        self.told = f"running: {' '.join(argv)}"
        self.running = threading.Thread(target=self._start, args=(argv, prompt, folder), daemon=True)
        self.running.start()

    def _host(self, opener: opening.Opener, tool: str, name: str, argv: list[str], prompt: str | None, folder: Path, keyed: bool) -> None:
        if not folder.is_dir():
            if prompt:
                Path(prompt).unlink(missing_ok=True)
            self.told = f"the folder {folder.name} does not exist"
            return
        if prompt:
            key = (tool, name if keyed else "")
            if key in self.prompts:
                Path(self.prompts[key][0]).unlink(missing_ok=True)
            self.prompts[key] = (prompt, time.monotonic())
        self.told = opener.start(tool, name, argv, folder, keyed)

    def _start(self, argv: list[str], prompt: str | None, folder: Path) -> None:
        hidden = self.hidden
        try:
            code, said = self._call(argv, folder)
        finally:
            if prompt:
                Path(prompt).unlink(missing_ok=True)
        told = said.strip().splitlines()[-1] if said.strip() else f"{argv[0]} exited {code}"
        self.told = told if hidden == self.hidden else f"the command ended with exit code {code}; its text is hidden now"

    def _call(self, argv: list[str], folder: Path) -> tuple[int, str]:
        if not folder.is_dir():
            return 1, f"the folder {folder.name} does not exist"
        with tempfile.TemporaryFile("w+") as said:
            try:
                done = subprocess.run(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=said, stderr=said, timeout=START_TIMEOUT, start_new_session=True, env=os.environ | {engine.FROM_COCKPIT: "1"})
            except OSError as error:
                return 127, not_started(argv[0], error, f"{argv[0]}{NOT_ON_PATH}")
            except subprocess.TimeoutExpired:
                return 124, f"{argv[0]} gave no result within {START_TIMEOUT} s; check steer needs before you start it again"
            said.seek(0)
            return done.returncode, said.read()


class Known:
    def __init__(self, only_reads: bool = False) -> None:
        self.only_reads = only_reads
        self.read_at = 0.0
        self.result: needs.Context | None = None
        self.claims = Claims()
        self.goals = Goals()
        self.standing = Standing(only_reads)
        self.progress = Progresses()
        self.goals_unread = False
        self.tracked = True
        self.stamps: tuple[tuple[str, int], ...] | None = None
        self.saved: dict[tuple[str, str], dict] = {}
        self.told: dict[tuple[str, str], dict] = {}
        self.asked_stamp: tuple[tuple[str, int], ...] | None = None
        self.asked: dict[str, tuple[str, float | None]] = {}
        self.with_a_task: frozenset[str] = frozenset()

    def read(self, sessions: list[Session], again: bool = False) -> needs.Context:
        self.goals.refresh()
        self.standing.look(again)
        led = self.goals.result
        record, aims, unled = led or (None, {}, [])
        if self.result is None or time.monotonic() - self.read_at >= CONTEXT_EVERY:
            self.result = needs.context(Path.cwd(), led=(None, {}, []))
            self.tracked = needs.tracked(needs.workspace_of(Path.cwd())) is not None
            self.read_at = time.monotonic()
        if (now := stamps()) != self.stamps:
            self.stamps, self.saved = now, as_saved()
        self.told = still_open(self.saved)
        if (changed := stamp()) != self.asked_stamp:
            self.asked_stamp, self.asked, self.with_a_task = changed, open_by(moves=not self.only_reads), with_a_task()
        self.claims.live = {name for one in sessions if one.group is not Group.STOPPED for name in (one.name, one.id) if name}
        self.claims.refresh()
        if self.claims.records is not None and led is not None:
            self.progress.records, self.progress.words = self.claims.records, self.goals.words
            self.progress.goals, self.progress.unread = aims, self.claims.silent
            self.progress.refresh()
        held, missed = self.claims.result
        self.goals_unread = led is None and self.result.projects is not None
        reading = [GOALS_NOT_READ] if self.goals_unread else []
        return replace(self.result, told=self.told, record=record, aims=aims, held=held, worked=self.claims.worked, missed=[*self.result.missed, *reading, *unled, *missed])

    def whole(self, sessions: list[Session], within: float) -> needs.Context:
        until = time.monotonic() + within
        for _ in range(2):
            self.read(sessions)
            for each in (self.goals, self.standing, self.claims, self.progress):
                if each.reading is not None:
                    each.reading.join(max(until - time.monotonic(), 0))
        return self.read(sessions)

    def about(self, session: Session, found: needs.Context) -> dict:
        told = needs.about(session, found)
        waits_for_goals = self.goals_unread and told["role"] == needs.ORCHESTRATOR
        question, at = self.asked.get(session.id, ("", None))
        saved = {"question": question, "asked_at": at, "open": True} if question else {"question": needs.question_of(session, found), "asked_at": needs.asked_at(session, found.told, time.time())}
        return {**told, **saved, HAS_TASK: session.id in self.with_a_task, "now": needs.now_of(session, found), "now_at": needs.told_at(session, found), "task": self._task(session, found, told["task"], waits_for_goals)}

    def _task(self, session: Session, found: needs.Context, task: str | None, waits_for_goals: bool) -> str | None:
        if self.claims.undated():
            return team.NOT_READ
        return needs.undated(session, found) or task or (team.NOT_READ if waits_for_goals else None)


class Beside:
    every = CLAIMS_EVERY

    def __init__(self) -> None:
        self.started_at: float | None = None
        self.reading: threading.Thread | None = None

    def refresh(self) -> None:
        if self.reading is not None and self.reading.is_alive():
            return
        if self.started_at is not None and time.monotonic() - self.started_at < self.every:
            return
        self.started_at = time.monotonic()
        self.reading = threading.Thread(target=self._try, daemon=True)
        self.reading.start()

    def _try(self) -> None:
        try:
            self._read()
        except Exception as error:
            self._failed(f"STEER-IT could not read the tracker: {type(error).__name__}")

    def _read(self) -> None:
        raise NotImplementedError

    def _failed(self, why: str) -> None:
        raise NotImplementedError


class Goals(Beside):
    every = CONTEXT_EVERY

    def __init__(self) -> None:
        super().__init__()
        self.result: needs.Led | None = None
        self.words: dict[str, str] = {}
        self.agreed: dict[str, str] = {}

    def _read(self) -> None:
        self.result, self.words, self.agreed = needs.directed(needs.tracked(needs.workspace_of(Path.cwd()), below=False))

    def _failed(self, why: str) -> None:
        self.result = (None, {}, [why])


class Standing(Beside):
    every = CONTEXT_EVERY

    def __init__(self, only_reads: bool = False) -> None:
        super().__init__()
        self.only_reads = only_reads
        self.result = goal_page.Found()
        self.notes: list[dict] | None = None
        self.again = False

    def look(self, again: bool) -> None:
        self.again = self.again or again
        if self.again and not (self.reading is not None and self.reading.is_alive()):
            self.again, self.started_at = False, None
        self.refresh()

    def _read(self) -> None:
        workspace = needs.workspace_of(Path.cwd())
        root = needs.tracked(workspace, below=False)
        kept = goal_yes.finish(root) if root and not self.only_reads else goal_yes.waiting(root or workspace) if workspace else []
        if root is None and not kept and not self.notes:
            self.result = goal_page.Found(goal_records.History())
            return
        events = [event for one in kept for event in one.shown()]
        waits = tuple(one.why for one in kept if not one.events)
        try:
            if root is None:
                raise SourceError("the task store of the workspace was not found")
            self.notes = goal_records.notes(goal.Ledger(root))
            self.result = goal_page.Found(goal_records.joined(self.notes, events), "", waits)
        except (SourceError, OSError, ValueError) as error:
            known = goal_records.joined(self.notes or [], events) if self.notes is not None or events else None
            self.result = goal_page.Found(known, visible(str(error)).rstrip("."), waits)

    def _failed(self, why: str) -> None:
        self.result = replace(self.result, why=why)


class Progresses(Beside):
    every = PROGRESS_EVERY

    def __init__(self) -> None:
        super().__init__()
        self.result = progress.Progress()
        self.records: list[dict] = []
        self.words: dict[str, str] = {}
        self.goals: dict[str, str] = {}
        self.unread: set[str] | None = set()

    def _read(self) -> None:
        root = needs.tracked(needs.workspace_of(Path.cwd()))
        self.result = progress.read(root, self.records, self.words, self.goals, self.unread) if root else progress.Progress(is_read=True)

    def _failed(self, why: str) -> None:
        self.result = replace(self.result, is_read=True, failed=("the tracker",))


class Claims(Beside):
    def __init__(self) -> None:
        super().__init__()
        self.result: tuple[dict[str, dict[str, str]], list[str]] = ({}, [])
        self.records: list[dict] | None = None
        self.silent: set[str] | None = set()
        self.live: set[str] = set()
        self.changed: dict[str, str] = {}
        self.worked: dict[str, float] = {}
        self.dated = False

    def undated(self) -> bool:
        return not self.dated and self.started_at is not None

    def unread(self) -> bool:
        return self.records is None and self.started_at is not None

    def failed(self) -> bool:
        return not self.records and bool(self.result[1])

    def _read(self) -> None:
        root = needs.tracked(needs.workspace_of(Path.cwd()))
        records, missed, self.silent = needs.records_of(root)
        self._take(records, missed)
        if root is not None:
            changed, self.worked, undated = needs.changes_of(root, records, self.live)
            self.changed = changed or self.changed
            self._take(records, [*missed, *undated])
        self.dated = True

    def _take(self, records: list[dict], missed: list[str]) -> None:
        self.result = (needs.held_of([entry | {"changed": self.changed.get(str(entry["id"]), "")} for entry in records]), missed)
        self.records = records

    def _failed(self, why: str) -> None:
        self.result = ({}, [why])
        self.records, self.silent = [], None
        self.dated = True


