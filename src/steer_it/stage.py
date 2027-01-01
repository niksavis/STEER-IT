from dataclasses import dataclass
from functools import cached_property

from steer_it import cockpit, guess, live
from steer_it.cockpit import Row, View
from steer_it.cells import coloured
from steer_it.frames import HOT, NOW, SOFT, strong
from steer_it.lanes import KEPT
from steer_it.needs import visible
from steer_it.session import Group, Kind, quiet

LIST, READ, TYPE = "list", "read", "type"
TINTS = ((111, 61), (80, 30), (177, 97), (148, 64), (218, 132), (146, 60), (187, 101), (109, 66))
PLAIN = (247, 241)


@dataclass(frozen=True)
class Stage:
    view: View
    feed: live.Feed
    now: float
    columns: int
    rows: int
    mode: str = LIST
    typed: str = ""
    wrong: str = ""
    note: str = ""
    low: bool = False

    @property
    def small(self) -> bool:
        return self.rows < 34 or self.columns < 110

    @property
    def large(self) -> bool:
        return self.rows >= 46 and self.columns >= 150

    @property
    def chosen(self) -> Row | None:
        return self.view.selected()

    @property
    def waiting(self) -> list[Row]:
        return sorted((row for row in self.view.rows if row.waits), key=cockpit.waited_longest)

    @property
    def last(self) -> int:
        return max((cockpit.number_of(row) for row in self.view.rows), default=0)

    @cached_property
    def oldest(self) -> float:
        starts = [float("inf")]
        for row in self.view.rows:
            if lane := self.feed.lanes.lanes.get(row.key):
                changes = lane.settled(self.now)
                starts += [at for (at, state), (until, _) in zip(changes, [*changes[1:], (self.now, None)], strict=False) if state in (Group.WORKING, "waits") and until > self.now - KEPT]
        return min(starts)

    def still(self, row: Row) -> float | None:
        helped = any(one.session.kind is Kind.STARTED and one.session.group is Group.WORKING and one.session.parent == row.name for one in [*self.view.rows, *self.view.hidden] if row.name)
        return None if helped or row.waits else quiet(row.session, self.now)

    def asks_for(self, row: Row) -> float | None:
        at = guess.asked_at(row.session, row.told)
        return None if at is None else max(self.now - at, 0.0)

    def lasted(self, row: Row) -> float | None:
        if row.session.question_at is not None and cockpit.asked(row) and (at := guess.asked_at(row.session, row.told)) is not None:
            return max(self.now - at, 0.0)
        began = self.feed.lanes.began(row)
        return None if began is None else max(self.now - began, 0.0)


def number(row: Row) -> int:
    return cockpit.number_of(row)


def tone_of(row: Row) -> str:
    return HOT if row.waits else cockpit.GUESSED if cockpit.asked(row) else cockpit.ASKED if row.session.fault else NOW if row.session.group is Group.WORKING else SOFT


def named(row: Row) -> str:
    tone = tone_of(row)
    return tone if tone in (SOFT, cockpit.GUESSED) else strong(tone)


def beside_name(stage: Stage, row: Row) -> tuple[str, str]:
    if coloured():
        return "▌", tint_of(stage, row)[0]
    return cockpit.state_of(row)[0] if tone_of(row) in (HOT, cockpit.ASKED, cockpit.GUESSED) else "", ""


def box_of(row: Row) -> str:
    return "ended" if row.session.group is Group.STOPPED else visible(row.project)


def project_tint(stage: Stage, project: str) -> tuple[str, str]:
    place = stage.view.tints.get(project)
    bright, dark = PLAIN if place is None or project == "ended" else TINTS[place % len(TINTS)]
    return f"38;5;{bright}", f"38;5;{dark}"


def tint_of(stage: Stage, row: Row) -> tuple[str, str]:
    return project_tint(stage, box_of(row))


def span(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    minutes = int(seconds) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes // 1440}d"
