import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass

from steer_it import bring, consent, pace, privacy, room
from steer_it.session import SourceError

KEY = "r"
YES = "y"
REFUSED = "only the person gives a session room for more messages, and this cockpit runs inside a coding agent"
NOTHING = "nothing changed: no session got room and no room ended"
NORMAL = f"the limit of {bring.MOST_FROM_ONE} messages from one sender holds again"


@dataclass(frozen=True)
class Ended:
    room: room.Room


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def told(tools: dict[str, str]) -> tuple[str, Ended | None]:
    held, now = room.read(), time.time()
    if held is None:
        return "", None
    name, used = privacy.name_with(tools.get(held.holder, ""), held.holder), f"{held.used} of {held.most} messages used"
    if why := room.why_over(held, now):
        return f"The room of {name} ended{f' at {clock(held.until)}' if why == room.TIME else ''}, {why}: {used}", Ended(held)
    percent, fresh = pace.five_hour(now)
    if room.rests(percent):
        return f"{name} has room until {clock(held.until)}, but it rests: {percent:.0f}% of the 5-hour window is used. {used}", None
    return f"{name} has room until {clock(held.until)}: {used}{'' if fresh else ', usage unknown'}", None


def given(held: room.Room) -> str:
    return f"{held.holder} has room for {held.most} messages until {clock(held.until)}. To end it before: steer mail room {shlex.quote(held.holder)} --end, or press {KEY} in the cockpit"


def running() -> room.Room | None:
    held = room.read()
    return None if held is None or room.why_over(held, time.time()) else held


def asks(name: str, hours: int, messages: int) -> str:
    held = running()
    other = f" This ends the room of {held.holder}." if held and held.holder != name else ""
    return f"Give {name} room for {hours} hours and {messages} messages above the limit of {bring.MOST_FROM_ONE} from one sender?{other}"


class Asking:
    def __init__(self, seen_for: float) -> None:
        self.seen_for = seen_for
        self.pressed_at: Callable[[], float] = time.monotonic
        self.close()

    def close(self) -> None:
        self.name, self.size, self.ends = "", 0, False
        self.text = self.asked = ""
        self.keys: list[tuple[str, str]] = []
        self.seen_at: float | None = None

    def open(self, name: str) -> str:
        if consent.by_an_agent():
            return REFUSED
        try:
            room.entry_of(name)
        except (SourceError, OSError, ValueError) as error:
            return str(error)
        held = running()
        self.name, self.ends = name, held is not None and held.holder == name
        self._ask()
        return ""

    def _ask(self) -> None:
        self.seen_at = None
        if self.ends:
            self.asked, self.keys = f"End the room of {self.name} now?", [(YES, "yes"), ("n", "no")]
        else:
            self.asked = asks(self.name, room.HOURS[self.size], room.MESSAGES[self.size])
            self.keys = [(YES, "yes"), (KEY, "another size"), ("n", "no")]
        self.text = f"{self.asked} {'  '.join(f'[{key}] {words}' for key, words in self.keys)}"

    def drawn(self) -> None:
        if self.seen_at is None:
            self.seen_at = time.monotonic()

    def covered(self) -> None:
        self.seen_at = None

    def press(self, key: str) -> str:
        if key == KEY and not self.ends:
            self.size = (self.size + 1) % len(room.HOURS)
            self._ask()
            return ""
        if key != YES:
            self.close()
            return NOTHING
        if self.seen_at is None or self.pressed_at() - self.seen_at < self.seen_for:
            return ""
        name, size, ends = self.name, self.size, self.ends
        self.close()
        try:
            if ends:
                return f"the room of {name} ended: {NORMAL}" if room.end(name) else NOTHING
            return given(room.give(name, room.HOURS[size], room.MESSAGES[size]))
        except (SourceError, OSError, ValueError) as error:
            return str(error)
