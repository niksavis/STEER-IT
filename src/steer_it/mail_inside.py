import contextlib
import os
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from steer_it import copilot_list, mail, seen, wall
from steer_it.session import SourceError

WRITES = "out"
MARK = f"~{mail.DELIVERED}~"
NO_WITHDRAW = "this session cannot take a message back, because the wall of a Copilot session opens only its own box. Send a new message that says what changed"


@dataclass(frozen=True)
class Inside:
    name: str
    number: int
    last: int

    def knows(self, name: str) -> bool:
        return True

    def send(self, to: str, kind: str, text: str, may_go: Callable[[str | None], None], **more: str | None) -> tuple[str, bool]:
        asked = more.get("of")
        may_go(mail._copy(self.name, asked).get("tool") if asked else None)
        return mail.send(self.name, to, kind, text, last=self.last, **more)

    def carry(self) -> list[str]:
        return []

    def holds(self, to: str) -> str:
        return ""

    def rows(self) -> list[tuple[dict, str, str]]:
        return mail.rows(self.name)

    def withdraw(self, code: str) -> tuple[str, list[str]]:
        raise SourceError(NO_WITHDRAW)

    def take(self) -> tuple[list[mail.Handed], list[str], list[mail.Handed]]:
        wrong: mail.Wrong = {}
        found: list[dict] = []
        for key in mail._in_order(self.name):
            mail._try(wrong, self.name, key, lambda key=key: found.append(mail._copy(self.name, key)))
        shown = self._shown()
        handed: list[mail.Handed] = []
        left: list[mail.Handed] = []
        for one in self._by_turn(found, shown):
            if left or handed and not mail._fits([*handed, one]):
                left.append(one)
            else:
                handed.append(one)
        for one in handed:
            event = f"{mail.DELIVERED}~{self.number}-{self.name}"
            mail.tell(self.name, one.message["id"], event)
            now = time.time()
            with contextlib.suppress(OSError):
                os.utime(mail._part(self.name, WRITES) / f"{one.message['id']}~{event}", (now, now))
        return sorted(handed, key=mail._place), mail._told(wrong), left

    def read(self, handed: list[mail.Handed]) -> None:
        for one in handed:
            if not one.was_read:
                mail.tell(self.name, one.message["id"], mail.READ)

    def _shown(self) -> dict[str, dict[int, int]]:
        found: dict[str, dict[int, int]] = {}
        given, out = mail._part(self.name, "given"), mail._part(self.name, WRITES)
        for place, entry, mark in (*((out, each, each.replace(MARK, "~")) for each in mail._out(self.name) if MARK in each), *((given, each, each) for each in mail._names(given))):
            if mail.GIVEN.fullmatch(mark):
                key, _, start = mark.rpartition("~")
                number, times = int(start.partition("-")[0]), found.setdefault(key, {})
                times[number] = max(times.get(number, 0), mail._changed(place / entry))
        return found

    def _by_turn(self, found: list[dict], shown: dict[str, dict[int, int]]) -> list[mail.Handed]:
        served: dict[str, int] = {}
        for key, times in shown.items():
            sender = _sender(key)
            served[sender] = max(served.get(sender, 0), *times.values())
        turns: Counter[tuple[int, str]] = Counter()
        order = []
        for message in found:
            key, times = message["id"], shown.get(message["id"], {})
            if not self._waits(message, bool(times)):
                continue
            was_read, sender = self._has_read(message), _sender(key)
            group = 0 if not was_read else 2 if self.number in times else 1
            turns[group, sender] += 1
            place = (group, 0, times[self.number], key) if group == 2 else (group, turns[group, sender], served.get(sender, 0), mail._changed(mail._part(self.name, "in") / key), key)
            how = mail.STILL_OPEN if self.number in times else mail.NEW if not times else mail.IS_IT_DONE if message["kind"] == mail.ORDER else mail.AGAIN
            order.append((place, mail.Handed(message, how, was_read)))
        return [one for _, one in sorted(order, key=lambda each: each[0])]

    def _has_read(self, message: dict) -> bool:
        event = f"{message['id']}~{mail.READ}"
        return message["kind"] != mail.NOTICE and any(mail._exists(mail._part(self.name, part) / event) for part in (WRITES, "given"))

    def _waits(self, message: dict, was_shown: bool) -> bool:
        if mail._was_read(self.name, message) or message["kind"] == mail.NOTICE and mail._is_late(self.name, message):
            return False
        return not was_shown or mail._left(self.name, message["id"]) != mail.WAITS


def find() -> Inside | None:
    root = os.path.realpath(mail._boxes())
    places = {place: is_open for place, is_open in _mounted() if place.startswith(f"{root}/")}
    names = {Path(place).relative_to(root).parts[0] for place in places}
    if len(names) != 1:
        return None
    name = names.pop()
    if places != {f"{root}/{name}/{part}": part == WRITES for part in mail.PARTS} or not mail.MESSAGE.fullmatch(f"00000000-{name}"):
        return None
    begun, nearest = mail.start(name), seen.vendor_process(os.getppid())
    if not begun or not nearest or nearest[2] != copilot_list.TOOL:
        return None
    return Inside(name, begun.number, begun.last)


def _mounted() -> list[tuple[str, bool]]:
    try:
        lines = wall.MOUNTS.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return []
    return [(wall.unescaped(parts[4]), "rw" in parts[5].split(",")) for line in lines if len(parts := line.split()) > 5]


def _sender(key: str) -> str:
    return key.partition("~")[0][9:]
