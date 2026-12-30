import contextlib
import hashlib
import json
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from steer_it import cockpit, cockpit_log, engine, guess, mouse, person_page, version, version_notice
from steer_it.session import Session

VARIABLE = "STEER_IT_LOADS"
NAME = "load.json"
FORMAT = 1
STARTS_WITHIN = 20
LOOK_EVERY = 0.1
ROUNDS = 3
LONGEST_REASON = 200
TOGGLES = ("usage", "changes", "details", "board", "ended", "helpers", "idles")
LOADS = "STEER-IT loads the installed version. Your sessions keep running. This takes a few seconds."
LOADED = "STEER-IT {here} runs now, before it was {runs}"
BY = "{told}. {who} loaded it"
STAYS = "The installed STEER-IT did not start, so this cockpit still runs {runs}: {why}"
NOT_NEWER = "no newer version is installed now"
NO_SIGN = "it did not show its first screen within {seconds} seconds"
ENDED = "it ended before its first screen"
NOT_SWAPPED = "it ended before it could take this place"
ENDED_SOON = "it ended right after it took this place"
NOT_READ = "what the cockpit before it held could not be read, so it did not start"

type Carried = dict[str, object]


def digest(key: cockpit.Key) -> str:
    return hashlib.sha256(json.dumps(key).encode("ascii")).hexdigest()


def find(sought: str, among: list[cockpit.Key]) -> cockpit.Key | None:
    return next((one for one in among if digest(one) == sought), None)


def carry(view: cockpit.View, tasks: person_page.Tasks, reading: bool, mice: mouse.Mouse, who: str = "") -> Carried:
    chosen = digest(view.chosen) if view.chosen else ""
    return {"format": FORMAT, "runs": version.running() or "", "who": who, "chosen": chosen, "view": {name: bool(getattr(view, name)) for name in TOGGLES}, "reading": reading, "mouse": mice.on, "tasks": tasks.typed(), "looked": {digest(key): [_mark(text), at] for key, (text, at) in view.looked.items()}}


def _mark(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def seen_again(before: dict[str, list], among: Iterable[tuple[cockpit.Key, Session]], about: Callable[[Session], dict]) -> dict[cockpit.Key, tuple[str, float | None]]:
    again = {}
    for key, session in among:
        if (name := digest(key)) in before and before[name] == [_mark(text := guess.in_text(session, about(session))), session.question_at]:
            again[key] = (text, session.question_at)
            del before[name]
    return again


def restore(carried: Carried, view: cockpit.View, tasks: person_page.Tasks, mice: mouse.Mouse) -> bool:
    for name in TOGGLES:
        setattr(view, name, carried["view"][name])
    mice.on = carried["mouse"]
    tasks.put_back(carried["tasks"])
    return carried["reading"]


def arrived() -> Carried | None:
    place = os.environ.pop(VARIABLE, "")
    if not place:
        return None
    try:
        carried = json.loads(Path(place).read_text(encoding="ascii"))
        good = carried["format"] == FORMAT and all(isinstance(carried[name], str) for name in ("runs", "chosen")) and all(isinstance(flag, bool) for flag in (carried["reading"], carried["mouse"], *(carried["view"][name] for name in TOGGLES)))
        if not good or not isinstance(carried["looked"], dict):
            raise ValueError
        person_page.Tasks().put_back(carried["tasks"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        raise ValueError(NOT_READ) from error
    carried["place"] = place
    return carried


def told(carried: Carried | None) -> str:
    if not carried:
        return ""
    loaded = LOADED.format(here=version.running(), runs=engine.printable(str(carried["runs"])))
    return BY.format(told=loaded, who=carried["who"]) if carried.get("who") in (cockpit_log.PERSON, cockpit_log.LEAD) else loaded


def shows(carried: Carried, hosting: engine.Engine) -> None:
    if place := carried.pop("place", ""):
        hosting.lay_keys()
        Path(str(place)).unlink(missing_ok=True)


def load(hosting: engine.Engine, start: Callable[..., list[str]], carried: Carried) -> str:
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with hosting.turn():
            why = _loaded(hosting, start, carried)
    except (engine.EngineError, OSError, subprocess.SubprocessError) as error:
        why = str(error) or type(error).__name__
    finally:
        signal.signal(signal.SIGINT, before)
    return STAYS.format(runs=carried["runs"], why=_plain(why)) if why else ""


def _plain(why: str) -> str:
    return "".join(letter if letter.isprintable() else " " for letter in why)[:LONGEST_REASON].strip()


def _loaded(hosting: engine.Engine, start: Callable[..., list[str]], carried: Carried) -> str:
    found = version_notice.newer()
    if found is None:
        return NOT_NEWER
    behind, swapped = None, False
    place = hosting.hand_over(NAME, json.dumps(carried))
    try:
        behind = hosting.start_behind(start(f"{VARIABLE}={place}", found.interpreter))
        if why := _waits(hosting, behind, place):
            return why
        taken = hosting.take_over(behind, engine.printable(found.version))
        swapped = taken is not None
        if taken is None:
            return _last_line(hosting, behind) or NOT_SWAPPED
        swapped = hosting.proves(behind, taken)
        return "" if swapped else _last_line(hosting, behind) or ENDED_SOON
    finally:
        place.unlink(missing_ok=True)
        swapped = swapped or behind is not None and hosting.took_over(behind)
        hosting.end_behind(None if swapped else behind)
        if not swapped:
            with contextlib.suppress(engine.EngineError):
                hosting.lay_keys()


def _last_line(hosting: engine.Engine, behind: engine.Behind) -> str:
    return next((line.strip() for line in reversed(hosting.tail_behind(behind)) if line.strip()), "")


def _waits(hosting: engine.Engine, behind: engine.Behind, place: Path) -> str:
    until = time.monotonic() + STARTS_WITHIN
    while place.exists():
        if not hosting.lives_behind(behind):
            return _last_line(hosting, behind) or ENDED
        if time.monotonic() > until:
            return NO_SIGN.format(seconds=STARTS_WITHIN)
        time.sleep(LOOK_EVERY)
    return ""
